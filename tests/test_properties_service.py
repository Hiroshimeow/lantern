from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from lantern.config import AppConfig
from lantern.filesystem import FileService


class PropertiesServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="lantern-properties-")
        self.base = Path(self.temp.name)
        self.root = self.base / "root"
        self.root.mkdir()
        cfg = AppConfig(root=self.root, port=0, host="127.0.0.1",
                        title="Properties Test", cache_dir=self.base / "cache",
                        config_path=self.base / "config.yaml")
        self.files = FileService(cfg, None)

    def tearDown(self) -> None:
        self.files.close()
        self.temp.cleanup()

    def test_file_metadata_preserves_legacy_fields_and_explicit_timestamp_semantics(self) -> None:
        target = self.root / "bản # & %.txt"
        target.write_bytes(b"abc")
        props = self.files.get_item_properties(target)
        self.assertEqual(props["size"], 3)
        self.assertEqual(props["name"], target.name)
        for key in ("mtime", "mtimeText", "ctime", "ctimeText",
                    "changeTime", "changeTimeText", "birthTimeAvailable"):
            self.assertIn(key, props)
        if os.name == "nt":
            self.assertFalse(props["changeTimeAvailable"])
            self.assertIsNone(props["changeTime"])
        else:
            self.assertTrue(props["changeTimeAvailable"])
            self.assertEqual(props["changeTime"], props["ctime"])
        self.assertEqual(props["birthTimeAvailable"], "birthTime" in props)
        if os.name == "nt":
            self.assertTrue(props["birthTimeAvailable"])

    def test_scan_cap_and_partial_error_are_explicit(self) -> None:
        folder = self.root / "large"
        folder.mkdir()
        for index in range(12):
            (folder / f"{index:03}.txt").write_bytes(b"abc")
        partial = self.files.get_item_properties(folder, max_scan=5)
        self.assertEqual(partial["scanLimit"], 5)
        self.assertFalse(partial["countsExact"])
        self.assertTrue(partial["truncated"])
        self.assertEqual(partial["partialReason"], "scan_limit")
        self.assertLessEqual(partial["files"], 5)
        full = self.files.get_item_properties(folder, max_scan=30)
        self.assertEqual(full["files"], 12)
        self.assertEqual(full["size"], 36)
        self.assertTrue(full["countsExact"])
        self.assertIsNone(full["partialReason"])


if __name__ == "__main__":
    unittest.main()
