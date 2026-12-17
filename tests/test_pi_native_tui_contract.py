"""Local-only native Pi WebSocket creation and identity contract (no live service)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from lantern.pi_sessions import PiSessionRegistry
from lantern.terminal import TerminalManager
from lantern.ws import WebSocketHub, dispatch


class _Peer:
    def __init__(self, ip):
        self.client_ip = ip
        self.messages = []
        self.protocol = "v2"
        self.subscriptions = set()

    def can_terminal(self):
        return True

    def send(self, message):
        self.messages.append(message)


class _FakePty:
    def __init__(self):
        self.closed = False

    def write(self, data):
        pass

    def resize(self, cols, rows):
        pass

    def close(self, graceful=True):
        self.closed = True


class NativePiLocalContractTests(unittest.TestCase):
    def test_create_list_stop_and_lan_denial(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "root"
            root.mkdir()
            hub = WebSocketHub()
            spawned = []

            def factory(term_id, cwd, cols, rows, on_data, on_exit, command=None, **kwargs):
                spawned.append({"id": term_id, "cwd": cwd, "argv": kwargs.get("argv")})
                return _FakePty()

            terminal = TerminalManager(root, hub.broadcast, pty_factory=factory, flush_ms=0)
            registry = PiSessionRegistry(root, Path(tmp) / "state", terminal,
                                         ["node", "pi.js"], id_factory=lambda: "nativeA")
            local = _Peer("127.0.0.1")
            remote = _Peer("192.0.2.4")
            self.assertFalse((Path(tmp) / "state").exists(), "idle app must not write native session state")

            def send(peer, message):
                dispatch(peer, message, terminal, None, hub, pi=registry)

            request = {"type": "pi_session_create", "cwd": ".", "contextRef": {"kind": "file", "path": "a.md"}}
            with self.assertRaises(PermissionError):
                send(remote, request)
            self.assertEqual(spawned, [])
            with self.assertRaises(ValueError):
                send(local, {**request, "cwd": ".."})
            self.assertEqual(spawned, [])
            self.assertFalse((Path(tmp) / "state").exists())
            send(local, request)
            self.assertTrue((Path(tmp) / "state" / "nativeA").is_dir())
            created = local.messages[-1]["session"]
            self.assertEqual(created["sessionId"], "nativeA")
            self.assertTrue(created["running"])
            self.assertEqual(spawned[0]["cwd"], root.resolve())
            self.assertIn("--tui-mode", spawned[0]["argv"])
            self.assertEqual([item["id"] for item in terminal.list()], ["pi:nativeA"])
            send(local, {"type": "pi_session_list"})
            self.assertEqual(len(local.messages[-1]["sessions"]), 1)
            with self.assertRaises(PermissionError):
                send(remote, {"type": "pi_session_stop", "sessionId": "nativeA",
                              "generation": created["generation"]})
            self.assertTrue(registry.get("nativeA")["running"])
            send(local, {"type": "pi_session_stop", "sessionId": "nativeA",
                         "generation": created["generation"]})
            self.assertFalse(registry.get("nativeA")["running"])
            self.assertEqual(local.messages[-1]["type"], "pi_session_stopped")


if __name__ == "__main__":
    unittest.main()
