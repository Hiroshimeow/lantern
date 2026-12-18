"""REG-VIA-NO-ADMIN: a request relayed by another Lantern is never admin here.

Machine A reaches B over Tailscale, so B sees A's Tailscale IP and would call
it admin.  When A proxies a user it sends ``X-Lantern-Via``; B must then treat
the request as relayed: token required, token's own role applies.  The header
can only demote.
"""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from lantern.config import AppConfig
from lantern.http.server import Handler, LanternHTTPServer
from lantern.machines.registry import MachineRegistry
from tests.test_file_mutation_http import _MutationApp
from tests.test_relay_access import ADMIN, make_controller, pair_device


class ViaDemotionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="lantern-via-")
        base = Path(self.temp.name)
        (base / "root").mkdir()
        (base / "root" / "a.txt").write_text("x", encoding="utf-8")
        cfg = AppConfig(root=base / "root", port=0, host="127.0.0.1", title="B",
                        cache_dir=base / "cache", config_path=base / "config.yaml", terminal_enabled=False)
        self.app = _MutationApp(cfg)
        self.app.machines = MachineRegistry(base / "m.json")
        self.ctrl = make_controller()
        self.app.access = self.ctrl
        self.token = pair_device(self.ctrl)           # paired-read device (default)
        self.server = LanternHTTPServer(("127.0.0.1", 0), Handler, self.app)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.temp.cleanup()

    def call(self, method, path, *, via=False, token=None, payload=None):
        headers = {"Content-Type": "application/json"}
        if via:
            headers["X-Lantern-Via"] = "a1"
        if token:
            headers["Authorization"] = "Bearer " + token
        data = None if payload is None else json.dumps(payload).encode()
        req = urllib.request.Request(self.url + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status
        except urllib.error.HTTPError as exc:
            exc.close()
            return exc.code

    def test_direct_loopback_is_admin(self):
        self.assertEqual(self.call("GET", "/api/machines/export"), 200)

    def test_via_without_token_is_not_admin(self):
        self.assertIn(self.call("GET", "/api/machines/export", via=True), (401, 403))
        self.assertIn(self.call("GET", "/api/list?path=", via=True), (401, 403))

    def test_via_with_read_token_gets_read_only(self):
        self.assertEqual(self.call("GET", "/api/list?path=", via=True, token=self.token), 200)
        self.assertIn(self.call("GET", "/api/machines/export", via=True, token=self.token), (401, 403))
        self.assertIn(self.call("POST", "/api/delete", via=True, token=self.token, payload={"paths": ["a.txt"]}), (401, 403))
        self.assertTrue((Path(self.temp.name) / "root" / "a.txt").exists())

    def test_via_cannot_use_admin_pairing_routes(self):
        self.assertIn(self.call("POST", "/api/access/pair/issue", via=True, token=self.token, payload={}), (401, 403))
        self.assertIn(self.call("POST", "/api/access/pair/approve", via=True, payload={"pending_id": "x"}), (401, 403))

    def test_header_never_grants(self):
        # Same read token without the header from loopback is still just a
        # request from the admin origin; with it, strictly less.
        direct = self.call("POST", "/api/delete", payload={"paths": ["nonexistent"]})
        via = self.call("POST", "/api/delete", via=True, token=self.token, payload={"paths": ["nonexistent"]})
        self.assertEqual(direct, 200)
        self.assertIn(via, (401, 403))


if __name__ == "__main__":
    unittest.main()
