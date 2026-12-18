"""Outbound pairing against a fake peer that speaks the real pair protocol."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from lantern.machines.pairing_client import PairingError, PairingSessions, finish_pairing, start_pairing
from lantern.machines.registry import MachineRegistry


class _Peer(BaseHTTPRequestHandler):
    state = {}

    def log_message(self, *a):
        pass

    def _send(self, status, obj):
        body = json.dumps(obj).encode()
        self.send_response(status); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/identity":
            return self._send(200, {"device_id": "dev-b", "fingerprint": "AB12-CD34", "name": "Machine B"})
        self._send(404, {"error": "nope"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        st = type(self).state
        if self.path == "/api/access/pair/request":
            if body.get("code") != st["code"]:
                return self._send(403, {"error": "pairing code rejected"})
            return self._send(200, {"pending_id": "p1", "status": "pending"})
        if self.path == "/api/access/pair/status":
            if body.get("pending_id") != "p1":
                return self._send(200, {"status": "unknown"})
            if st.get("approved") and not st.get("claimed"):
                st["claimed"] = True
                return self._send(200, {"status": "approved", "device_token": "tok.secret"})
            return self._send(200, {"status": "claimed" if st.get("claimed") else "pending"})
        self._send(404, {"error": "nope"})


class PairingClientTests(unittest.TestCase):
    def setUp(self):
        _Peer.state = {"code": "ABCD-1234"}
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Peer)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.tmp = tempfile.TemporaryDirectory()
        self.reg = MachineRegistry(Path(self.tmp.name) / "m.json", allow_loopback=True)
        self.mid = self.reg.add("B", "http://127.0.0.1:%d" % self.server.server_address[1])["id"]
        self.sessions = PairingSessions()

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.tmp.cleanup()

    def test_full_flow_stores_token_server_side(self):
        started = start_pairing(self.reg, self.sessions, self.mid, "ABCD-1234")
        self.assertEqual(started["fingerprint"], "AB12-CD34")
        self.assertEqual(finish_pairing(self.reg, self.sessions, self.mid), {"status": "pending"})
        _Peer.state["approved"] = True
        done = finish_pairing(self.reg, self.sessions, self.mid)
        self.assertEqual(done["status"], "paired")
        self.assertEqual(self.reg.token_for(self.mid), "tok.secret")
        public = self.reg.get(self.mid)
        self.assertTrue(public["paired"]); self.assertEqual(public["fingerprint"], "AB12-CD34")
        self.assertNotIn("tok.secret", json.dumps([public, started, done]))

    def test_wrong_code_is_an_error_and_pairs_nothing(self):
        with self.assertRaises(PairingError):
            start_pairing(self.reg, self.sessions, self.mid, "WRONG")
        self.assertFalse(self.reg.get(self.mid)["paired"])
        with self.assertRaises(PairingError):
            finish_pairing(self.reg, self.sessions, self.mid)

    def test_empty_code_and_unknown_machine(self):
        with self.assertRaises(PairingError):
            start_pairing(self.reg, self.sessions, self.mid, "  ")
        with self.assertRaises(PairingError):
            start_pairing(self.reg, self.sessions, "nope", "x")

    def test_token_is_claimed_once(self):
        start_pairing(self.reg, self.sessions, self.mid, "ABCD-1234")
        _Peer.state["approved"] = True
        finish_pairing(self.reg, self.sessions, self.mid)
        with self.assertRaises(PairingError):   # session dropped after success
            finish_pairing(self.reg, self.sessions, self.mid)

    def test_unreachable_machine_is_a_clean_error(self):
        other = self.reg.add("Dead", "http://127.0.0.1:1")["id"]
        with self.assertRaises(PairingError):
            start_pairing(self.reg, self.sessions, other, "ABCD-1234")


if __name__ == "__main__":
    unittest.main()
