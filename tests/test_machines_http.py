"""/api/machines: admin-only mutation, public list without tokens (HTTP + scopes)."""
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
from lantern.relay_access import READ, SECURITY_ADMIN, required_scope
from tests.test_file_mutation_http import _MutationApp


class MachinesScopeTests(unittest.TestCase):
    def test_scopes(self):
        self.assertEqual(required_scope("GET", "/api/machines"), READ)
        for method, path in (("GET", "/api/machines/export"), ("POST", "/api/machines/add"),
                             ("POST", "/api/machines/update"), ("POST", "/api/machines/remove"),
                             ("POST", "/api/machines/import")):
            self.assertEqual(required_scope(method, path), SECURITY_ADMIN, (method, path))


class MachinesHTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="lantern-machines-http-")
        base = Path(self.temp.name)
        (base / "root").mkdir()
        cfg = AppConfig(root=base / "root", port=0, host="127.0.0.1", title="M",
                        cache_dir=base / "cache", config_path=base / "config.yaml", terminal_enabled=False)
        self.app = _MutationApp(cfg)
        self.app.machines = MachineRegistry(base / ".lantern-machines.json")
        self.server = LanternHTTPServer(("127.0.0.1", 0), Handler, self.app)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(timeout=5)
        self.temp.cleanup()

    def call(self, method, path, payload=None):
        data = None if payload is None else json.dumps(payload).encode()
        req = urllib.request.Request(self.url + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, json.loads(exc.read().decode())

    def test_crud_roundtrip_never_returns_a_token(self):
        status, body = self.call("POST", "/api/machines/add", {"name": "B", "url": "b:9999"})
        self.assertEqual(status, 200, body)
        mid = body["machine"]["id"]
        self.app.machines.mark_paired(mid, token="TOP-SECRET", fingerprint="f", device_id="d")
        status, body = self.call("GET", "/api/machines")
        self.assertEqual(status, 200)
        self.assertEqual([m["id"] for m in body["machines"]], [mid])
        self.assertNotIn("TOP-SECRET", json.dumps(body))
        status, body = self.call("GET", "/api/machines/export")
        self.assertNotIn("TOP-SECRET", json.dumps(body))
        status, body = self.call("POST", "/api/machines/update", {"id": mid, "name": "B2"})
        self.assertEqual(body["machine"]["name"], "B2")
        status, body = self.call("POST", "/api/machines/remove", {"id": mid})
        self.assertTrue(body["ok"])
        self.assertEqual(self.call("GET", "/api/machines")[1]["machines"], [])

    def test_bad_input_is_400_and_registry_unchanged(self):
        for payload in ({"name": "x", "url": "http://127.0.0.1:9999"}, {"name": "", "url": "b:9999"},
                        {"name": "x", "url": "http://169.254.169.254"}, {"name": "x", "url": "ftp://b"}):
            status, body = self.call("POST", "/api/machines/add", payload)
            self.assertEqual(status, 400, (payload, body))
        self.assertEqual(self.app.machines.list(), [])

    def test_import_export(self):
        self.call("POST", "/api/machines/add", {"name": "B", "url": "b:9999"})
        exported = self.call("GET", "/api/machines/export")[1]
        status, body = self.call("POST", "/api/machines/import", exported)
        self.assertEqual((status, body["added"], body["skipped"]), (200, 0, 1))


if __name__ == "__main__":
    unittest.main()


class HealthRoutesTests(MachinesHTTPTests):
    """Reuses the server fixture (inherits the CRUD tests too, which is fine)."""

    def test_scopes_for_health(self):
        self.assertEqual(required_scope("GET", "/api/health"), READ)
        self.assertEqual(required_scope("GET", "/api/machines/health"), READ)

    def test_local_health_endpoint(self):
        status, body = self.call("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertIn("cpu", body); self.assertIn("ram", body)

    def test_dashboard_health_is_empty_without_machines_and_hides_tokens(self):
        self.assertEqual(self.call("GET", "/api/machines/health")[1]["machines"], [])
        # a registered but unreachable machine reports offline and leaks no token
        mid = self.app.machines.add("B", "http://203.0.113.9:9")["id"]
        self.app.machines.mark_paired(mid, token="TOP-SECRET", fingerprint="f", device_id="d")
        status, body = self.call("GET", "/api/machines/health?ids=" + mid)
        self.assertEqual(status, 200)
        self.assertEqual(body["machines"][0]["id"], mid)
        self.assertNotEqual(body["machines"][0]["state"], "online")
        self.assertNotIn("TOP-SECRET", json.dumps(body))


class PairRoutesTests(MachinesHTTPTests):
    def test_pair_routes_are_admin_only_scope_and_validate(self):
        self.assertEqual(required_scope("POST", "/api/machines/pair/start"), SECURITY_ADMIN)
        self.assertEqual(required_scope("POST", "/api/machines/pair/finish"), SECURITY_ADMIN)
        status, body = self.call("POST", "/api/machines/pair/start", {"id": "nope", "code": "x"})
        self.assertEqual(status, 400, body)
        status, body = self.call("POST", "/api/machines/pair/finish", {"id": "nope"})
        self.assertEqual(status, 400, body)
