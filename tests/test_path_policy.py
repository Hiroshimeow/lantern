from __future__ import annotations

import os
import tempfile
import unittest
import unicodedata
from pathlib import Path
from types import SimpleNamespace

from lantern.files.path_policy import InvalidPath, PathPolicy
from lantern.filesystem import BadRequest, FileService


class PathPolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="lantern-path-policy-")
        self.base = Path(self.temp.name)
        self.root = self.base / "root"
        self.root.mkdir()
        self.policy = PathPolicy(self.root)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_url_path_decodes_once_and_preserves_literal_percent_encoding(self) -> None:
        self.assertEqual(
            self.policy.from_url_path("/literal%2520.txt"),
            (self.root / "literal%20.txt").resolve(),
        )
        self.assertEqual(
            self.policy.from_url_path("/space%20name.txt"),
            (self.root / "space name.txt").resolve(),
        )
        self.assertEqual(
            self.policy.from_url_path("/%252e%252e/secret.txt"),
            (self.root / "%2e%2e" / "secret.txt").resolve(),
        )

    def test_unicode_and_special_path_roundtrip_is_exact(self) -> None:
        combining = unicodedata.normalize("NFD", "é")
        name = f"Việt 日本語 🙂 {combining} 'quote' # %20 + [x] (y);.txt"
        target = self.root / name
        target.write_text("payload", encoding="utf-8")

        encoded = self.policy.url_path(target)
        self.assertEqual(self.policy.from_url_path(encoded), target.resolve())
        self.assertEqual(self.policy.relative_path(target), name)
        self.assertIn("%23", encoded)
        self.assertIn("%2520", encoded)
        self.assertIn("%2B", encoded)
        self.assertTrue(encoded.endswith(".txt"))

    def test_traversal_is_rejected_after_url_decoding(self) -> None:
        for value in (
            "/../secret.txt",
            "/%2e%2e/secret.txt",
            "/%2E%2E%2Fsecret.txt",
            "\\..\\secret.txt",
        ):
            with self.subTest(value=value):
                with self.assertRaises(PermissionError):
                    self.policy.from_url_path(value)

    def test_null_bytes_and_invalid_utf8_are_rejected(self) -> None:
        for value in ("/bad%00name", "bad\x00name"):
            with self.subTest(value=value):
                with self.assertRaises(InvalidPath):
                    if "%" in value:
                        self.policy.from_url_path(value)
                    else:
                        self.policy.from_logical_path(value)
        with self.assertRaises(InvalidPath):
            self.policy.from_url_path("/%FF.txt")

    def test_internal_staging_components_are_not_public(self) -> None:
        policy = PathPolicy(self.root, platform="windows")
        for value in (
            ".lantern-uploading-file",
            ".LANTERN-PASSWORD-token",
            "folder/.lantern-op-123/item",
        ):
            with self.subTest(value=value):
                with self.assertRaises(PermissionError):
                    policy.from_logical_path(value)

    def test_symlink_escape_is_rejected(self) -> None:
        outside = self.base / "outside"
        outside.mkdir()
        link = self.root / "escape"
        try:
            os.symlink(outside, link, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlink creation unavailable: {exc}")

        with self.assertRaises(PermissionError):
            self.policy.from_logical_path("escape/secret.txt")

    def test_outside_root_relative_path_is_rejected_not_guessed(self) -> None:
        outside = self.base / "outside.txt"
        outside.write_text("secret", encoding="utf-8")
        with self.assertRaises(PermissionError):
            self.policy.relative_path(outside)
        with self.assertRaises(PermissionError):
            self.policy.url_path(outside)

    def test_protected_path_callback_is_applied_to_reads_and_destinations(self) -> None:
        protected = (self.root / "lan_drive_config.yaml").resolve()
        policy = PathPolicy(self.root, is_protected=lambda path: path == protected)
        with self.assertRaises(PermissionError):
            policy.from_logical_path("lan_drive_config.yaml")
        with self.assertRaises(PermissionError):
            policy.destination(self.root, "lan_drive_config.yaml")

    def test_platform_filename_rules_are_centralized(self) -> None:
        windows = PathPolicy(self.root, platform="windows")
        for value in (
            "CON",
            "con.txt",
            "LPT9.log",
            "trailing.",
            "trailing ",
            "bad:name.txt",
            "bad?name.txt",
            "control\x1fname.txt",
        ):
            with self.subTest(platform="windows", value=value):
                with self.assertRaises(InvalidPath):
                    windows.validate_component(value)

        self.assertEqual(windows.validate_component("Việt_日本語🙂.txt"), "Việt_日本語🙂.txt")
        self.assertEqual(windows.comparison_key("Readme.MD"), windows.comparison_key("README.md"))

        for platform in ("linux", "macos"):
            policy = PathPolicy(self.root, platform=platform)
            with self.subTest(platform=platform):
                self.assertEqual(policy.validate_component("CON"), "CON")
                self.assertEqual(policy.validate_component("trailing."), "trailing.")
                self.assertEqual(policy.validate_component("bad:name?.txt"), "bad:name?.txt")
                self.assertNotEqual(policy.comparison_key("Readme.MD"), policy.comparison_key("README.md"))

    def test_destination_preserves_requested_case_spelling(self) -> None:
        source = self.root / "Report.TXT"
        source.write_text("content", encoding="utf-8")

        destination = self.policy.destination(self.root, "report.txt")

        self.assertEqual(destination.name, "report.txt")
        self.assertEqual(destination.parent, self.root.resolve())

    def test_destination_rejects_separators_instead_of_silently_renaming(self) -> None:
        for value in ("nested/name.txt", "nested\\name.txt", "bad\x00name.txt"):
            with self.subTest(value=value):
                with self.assertRaises(InvalidPath):
                    self.policy.destination(self.root, value)


class FileServicePathPolicyIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="lantern-file-service-path-")
        self.base = Path(self.temp.name)
        self.root = self.base / "root"
        self.root.mkdir()
        self.config_path = self.root / "lan_drive_config.yaml"
        self.config = SimpleNamespace(
            root=self.root,
            config_path=self.config_path,
            cache_dir=self.base / "cache",
            show_hidden=True,
            show_system=True,
        )
        self.files = FileService(self.config, None)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_file_service_exposes_decoded_logical_path_boundary(self) -> None:
        self.assertEqual(
            self.files.safe_join_rel("literal%20.txt"),
            (self.root / "literal%20.txt").resolve(),
        )
        self.assertEqual(
            self.files.safe_join("/literal%2520.txt"),
            (self.root / "literal%20.txt").resolve(),
        )

    def test_file_service_rejects_traversal_and_null_bytes(self) -> None:
        for value in ("/../secret.txt", "/%2e%2e/secret.txt"):
            with self.subTest(value=value):
                with self.assertRaises(PermissionError):
                    self.files.safe_join(value)
        with self.assertRaises(BadRequest):
            self.files.safe_join("/bad%00name")

    def test_file_service_does_not_publish_outside_root_path(self) -> None:
        outside = self.base / "outside.txt"
        outside.write_text("secret", encoding="utf-8")
        with self.assertRaises(PermissionError):
            self.files.rel_url_for_path(outside)

    def test_file_service_destination_component_validation_is_strict(self) -> None:
        for value in ("nested/name.txt", "nested\\name.txt", "bad\x00name.txt"):
            with self.subTest(value=value):
                with self.assertRaises(BadRequest):
                    self.files.clean_component(value)
        if os.name == "nt":
            with self.assertRaises(BadRequest):
                self.files.clean_component("CON.txt")

    def test_file_service_blocks_operation_staging_prefix(self) -> None:
        with self.assertRaises(PermissionError):
            self.files.safe_join("/.lantern-op-123")


if __name__ == "__main__":
    unittest.main()
