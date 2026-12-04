from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from lantern.agent.session import SessionRepository, SessionService


class SessionServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="lantern-session-service-")
        self.base = Path(self.temp.name) / "sessions"
        self.repository = SessionRepository()
        self.service = SessionService(self.base, repository=self.repository)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _session(self, scope: str, filename: str, session_id: str) -> Path:
        folder = self.service.scope_dir(scope)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / filename
        path.write_text(
            json.dumps({"type": "session", "id": session_id, "version": 3}) + "\n",
            encoding="utf-8",
        )
        return path

    def test_scope_directories_are_shared_and_normalized(self) -> None:
        self.assertEqual(self.service.normalize_scope("LAN"), "lan")
        self.assertEqual(self.service.normalize_scope("unknown", default="lan"), "lan")
        self.assertEqual(self.service.scope_dir("local"), self.base.resolve())
        self.assertEqual(self.service.scope_dir("lan"), (self.base / "lan").resolve())

    def test_infer_scope_prefers_explicit_then_contained_path_then_unique_id(self) -> None:
        local = self._session("local", "local.jsonl", "local-id")
        lan = self._session("lan", "lan.jsonl", "lan-id")

        self.assertEqual(
            self.service.infer_scope(
                requested_scope="local",
                session_id="lan-id",
                session_path=str(lan),
                default_scope="lan",
            ),
            "local",
        )
        self.assertEqual(
            self.service.infer_scope(session_path=str(lan), default_scope="local"),
            "lan",
        )
        self.assertEqual(
            self.service.infer_scope(session_id="lan-id", default_scope="local"),
            "lan",
        )
        self.assertEqual(
            self.service.infer_scope(session_id="local-id", default_scope="lan"),
            "local",
        )
        self.assertEqual(
            self.service.infer_scope(session_id="missing", default_scope="lan"),
            "lan",
        )
        self.assertTrue(local.is_file())

    def test_find_file_accepts_direct_suffix_header_id_and_ignores_outside_hint(self) -> None:
        direct = self._session("local", "direct-id.jsonl", "direct-id")
        suffix = self._session("local", "2026_suffix-id.jsonl", "suffix-id")
        header = self._session("local", "opaque.jsonl", "header-id")
        outside = Path(self.temp.name) / "outside.jsonl"
        outside.write_text("{}\n", encoding="utf-8")

        self.assertEqual(self.service.find_file("local", session_id="direct-id"), direct.resolve())
        self.assertEqual(self.service.find_file("local", session_id="suffix-id"), suffix.resolve())
        self.assertEqual(self.service.find_file("local", session_id="header-id"), header.resolve())
        self.assertEqual(
            self.service.find_file(
                "local",
                session_id="header-id",
                session_path=str(outside),
            ),
            header.resolve(),
        )

    def test_rename_metadata_is_atomic_unicode_safe_and_clears_aliases(self) -> None:
        path = self._session("lan", "opaque-file.jsonl", "session-id")
        updated = self.service.rename_metadata(
            "lan",
            session_id="session-id",
            name="  [Lan]-Đặc biệt 日本語  ",
            session_path=str(path),
        )
        self.assertEqual(updated.name, "Đặc biệt 日本語")
        self.assertEqual(updated.names["session-id"], "Đặc biệt 日本語")
        self.assertEqual(updated.names["opaque-file"], "Đặc biệt 日本語")
        self.assertEqual(
            self.repository.load_names(self.service.scope_dir("lan")),
            updated.names,
        )

        remaining = self.service.remove_metadata(
            "lan",
            {"session-id", "opaque-file", "missing"},
        )
        self.assertEqual(remaining, {})
        self.assertEqual(
            self.repository.load_names(self.service.scope_dir("lan")),
            {},
        )


if __name__ == "__main__":
    unittest.main()
