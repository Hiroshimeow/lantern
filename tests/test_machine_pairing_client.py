"""Outbound pairing against a fake peer that speaks the real pair protocol."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from lantern.machines.pairing_client import PairingError, PairingSessions, connect, finish_connect
from lantern.machines.registry import MachineRegistry, RegistryError


class _Peer(BaseHTTPRequestHandler):
    state = {}

    def log_message(self, *a):
        pass

    def _send(self, status, obj):
        body = json.dumps(obj).encode()
        self.send_response(status); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/identity":
            return self._send(200, {"device_id": "dev-b", "fingerprint": "AB12-CD34", "name": "Machine B",
                                    "role": type(self).state.get("role", "unpaired")})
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


class ConnectTests(unittest.TestCase):
    def setUp(self):
        _Peer.state = {"code": "ABCD-1234"}
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Peer)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]
        self.tmp = tempfile.TemporaryDirectory()
        self.reg = MachineRegistry(Path(self.tmp.name) / "m.json", allow_loopback=True)
        self.sessions = PairingSessions()

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.tmp.cleanup()

    def connect(self, **kw):
        return connect(self.reg, self.sessions, kw.pop("url", self.url), kw.pop("name", ""), kw.pop("code", ""), **kw)

    def test_reg_wrong_code_saves_nothing(self):
        """REG-PAIR-WRONG-CODE: a wrong code used to leave a usable machine behind."""
        with self.assertRaises(PairingError):
            self.connect(code="WRONG")
        self.assertEqual(self.reg.list(), [])

    def test_untrusted_network_without_a_code_asks_for_one_and_saves_nothing(self):
        self.assertEqual(self.connect(), {"status": "code_required", "remote_name": "Machine B"})
        self.assertEqual(self.reg.list(), [])

    def test_trusted_network_needs_no_code(self):
        _Peer.state["role"] = "admin"
        out = self.connect()
        self.assertEqual(out["status"], "added")
        self.assertEqual((out["machine"]["name"], out["machine"]["device_id"]), ("Machine B", "dev-b"))
        self.assertEqual(self.reg.token_for(out["machine"]["id"]), "")
        with self.assertRaises(PairingError):
            self.connect()                       # the same machine once only
        self.assertEqual(len(self.reg.list()), 1)

    def test_trusted_network_still_refuses_a_wrong_code(self):
        _Peer.state["role"] = "admin"
        with self.assertRaises(PairingError):
            self.connect(code="WRONG")
        self.assertEqual(self.reg.list(), [])

    def test_correct_code_is_saved_only_after_approval(self):
        started = self.connect(code="ABCD-1234", name="Box")
        self.assertEqual((started["status"], started["fingerprint"]), ("pending", "AB12-CD34"))
        pid = started["pairing_id"]
        self.assertEqual(finish_connect(self.reg, self.sessions, pid), {"status": "pending"})
        self.assertEqual(self.reg.list(), [])
        _Peer.state["approved"] = True
        done = finish_connect(self.reg, self.sessions, pid)
        self.assertEqual((done["status"], done["machine"]["name"], done["machine"]["paired"]), ("paired", "Box", True))
        self.assertEqual(self.reg.token_for(done["machine"]["id"]), "tok.secret")
        self.assertNotIn("tok.secret", json.dumps([started, done, self.reg.list()]))
        self.assertEqual(finish_connect(self.reg, self.sessions, pid), {"status": "expired"})   # once only

    def test_an_entry_saved_without_pairing_can_be_paired_later(self):
        mid = self.reg.add("Old", self.url)["id"]
        pid = self.connect(code="ABCD-1234")["pairing_id"]
        _Peer.state["approved"] = True
        self.assertEqual(finish_connect(self.reg, self.sessions, pid)["machine"]["id"], mid)
        self.assertEqual(len(self.reg.list()), 1)

    def test_a_machine_whose_token_was_revoked_can_be_paired_again(self):
        mid = self.reg.add("Old", self.url)["id"]
        self.reg.mark_paired(mid, token="stale", fingerprint="f", device_id="dev-b")
        self.assertEqual(self.connect()["status"], "code_required")
        pid = self.connect(code="ABCD-1234")["pairing_id"]
        _Peer.state["approved"] = True
        self.assertEqual(finish_connect(self.reg, self.sessions, pid)["machine"]["id"], mid)
        self.assertEqual(self.reg.token_for(mid), "tok.secret")

    def test_this_machine_cannot_add_itself(self):
        _Peer.state["role"] = "admin"
        with self.assertRaises(PairingError):
            self.connect(own_device_id="dev-b")
        self.assertEqual(self.reg.list(), [])

    def test_unreachable_or_bad_address_is_a_clean_error(self):
        for url in ("http://127.0.0.1:1", "ftp://b", ""):
            with self.assertRaises(RegistryError):
                self.connect(url=url)
        self.assertEqual(self.reg.list(), [])


if __name__ == "__main__":
    unittest.main()
