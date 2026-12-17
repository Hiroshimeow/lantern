from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from lantern.agent.session import (
    SessionRepository,
    SessionService,
    SessionSharingService,
)


class SessionSharingServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="lantern-session-sharing-")
        self.base = Path(self.temp.name) / "sessions"
        self.repository = SessionRepository()
        self.sessions = SessionService(self.base, repository=self.repository)
        self.sharing = SessionSharingService(self.sessions)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _session(self, scope: str, session_id: str, *, filename: str = "") -> Path:
        folder = self.sessions.scope_dir(scope)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (filename or f"{session_id}.jsonl")
        path.write_text(
            json.dumps({"type": "session", "id": session_id, "version": 3}) + "\n",
            encoding="utf-8",
        )
        return path.resolve()

    def test_registry_load_filters_outside_lan_and_stale_paths(self) -> None:
        local = self._session("local", "safe-id")
        lan = self._session("lan", "lan-id")
        outside = Path(self.temp.name) / "outside.jsonl"
        outside.write_text("{}\n", encoding="utf-8")
        self.sharing.registry_path.parent.mkdir(parents=True, exist_ok=True)
        self.sharing.registry_path.write_text(
            json.dumps(
                {
                    "safe-id": str(outside),
                    "outside-only": str(outside),
                    "lan-id": str(lan),
                    "missing": str(self.base / "missing.jsonl"),
                    "": str(local),
                }
            ),
            encoding="utf-8",
        )

        self.assertEqual(
            self.sharing.load_registry(),
            {"safe-id": str(local)},
        )

    def test_set_shared_is_unicode_safe_atomic_and_local_only(self) -> None:
        session_id = "\u0110\u1eb7c-bi\u1ec7t-\u65e5\u672c"
        local = self._session("local", session_id)
        shared = self.sharing.set_shared(session_id, local, True)

        self.assertEqual(shared, {session_id: str(local)})
        self.assertEqual(self.sharing.load_registry(), shared)
        raw = self.sharing.registry_path.read_bytes()
        self.assertIn(session_id.encode("utf-8"), raw)
        self.assertNotIn(b"\r\n", raw)
        self.assertFalse(any(self.base.glob(".lantern-shared-*.tmp")))

        self.assertEqual(self.sharing.set_shared(session_id, local, False), {})
        self.assertEqual(self.sharing.load_registry(), {})

        outside = Path(self.temp.name) / "outside.jsonl"
        outside.write_text("{}\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.sharing.set_shared("outside", outside, True)

    def test_binding_and_owner_cleanup_can_target_lan_viewers_only(self) -> None:
        owner = object()
        self.sharing.set_owner("shared-id", owner)
        self.sharing.bind("local:host", "shared-id")
        self.sharing.bind("lan:guest-a", "shared-id")
        self.sharing.bind("lan:guest-b", "other-id")

        removed = self.sharing.unbind_session("shared-id", key_prefix="lan:")
        self.assertEqual(removed, {"lan:guest-a"})
        self.assertEqual(self.sharing.binding("local:host"), "shared-id")
        self.assertIs(self.sharing.owner("shared-id"), owner)

        removed_all = self.sharing.remove_runtime_session("shared-id")
        self.assertEqual(removed_all, {"local:host"})
        self.assertIsNone(self.sharing.binding("local:host"))
        self.assertIsNone(self.sharing.owner("shared-id"))


if __name__ == "__main__":
    unittest.main()
