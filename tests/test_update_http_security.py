from __future__ import annotations

import json
import os
import tempfile
import threading
import urllib.error
import urllib.request
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from lantern import updater
from lantern.http.server import Handler, LanternHTTPServer
from lantern.terminal_auth import TerminalAccess, hash_password


class _NonLoopbackServer(LanternHTTPServer):
    """Use a documentation-only LAN client address while serving local HTTP."""

    def get_request(self):
        request, client_address = super().get_request()
        return request, ("192.0.2.44", client_address[1])


class UpdateHttpSecurityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.access = TerminalAccess(hash_password("correct-horse"))
        self.app = SimpleNamespace(
            terminal_access=self.access,
            config=SimpleNamespace(cache_dir=self.root / "cache", port=0),
            files=SimpleNamespace(json_dumps=lambda value: json.dumps(value)),
        )
        self.server = _NonLoopbackServer(("127.0.0.1", 0), Handler, self.app)
        self.port = self.server.server_address[1]
        self.app.config.port = self.port
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.temp.cleanup()

    def request(self, route, *, origin_marker="same", token=None, cookie=None, forwarded_proto=None):
        headers = {}
        if origin_marker == "same":
            headers["Origin"] = self.base
        elif origin_marker == "wrong-scheme":
            headers["Origin"] = self.base.replace("http://", "https://", 1)
        elif origin_marker == "wrong-host":
            headers["Origin"] = f"http://evil.example:{self.port}"
        elif origin_marker == "wrong-port":
            headers["Origin"] = f"http://127.0.0.1:{self.port + 1}"
        elif origin_marker is not None:
            headers["Origin"] = origin_marker
        if token is not None:
            headers["X-Lantern-Update-Token"] = token
        if cookie is not None:
            headers["Cookie"] = cookie
        if forwarded_proto is not None:
            headers["X-Forwarded-Proto"] = forwarded_proto
        req = urllib.request.Request(self.base + route, data=b"", headers=headers, method="POST")
        try:
            response = urllib.request.urlopen(req, timeout=3)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            body = response.read()
            if "application/json" in response.headers.get("Content-Type", ""):
                payload = json.loads(body or b"{}")
            else:
                payload = {"body": body.decode("utf-8", "replace")}
            return response.status, payload

    def test_missing_host_and_port_origin_reject_both_routes_before_update_work(self):
        cases = (
            ("missing", None),
            ("wrong host", "wrong-host"),
            ("wrong port", "wrong-port"),
        )
        with patch.dict(os.environ, {"LANTERN_UPDATE_TOKEN": "route-secret"}), \
             patch("lantern.updater.status", return_value={"head": "current", "state": {}}) as status, \
             patch("lantern.updater.apply_update", return_value={"ok": True}) as apply_update:
            for label, origin in cases:
                for route in ("/api/update/check", "/api/update/apply"):
                    with self.subTest(origin=label, route=route):
                        code, payload = self.request(route, origin_marker=origin, token="route-secret")
                        self.assertEqual(code, 403, payload)
            status.assert_not_called()
            apply_update.assert_not_called()

    def test_wrong_origin_scheme_rejects_both_routes_before_update_work(self):
        with patch.dict(os.environ, {"LANTERN_UPDATE_TOKEN": "route-secret"}), \
             patch("lantern.updater.status", return_value={"head": "current", "state": {}}) as status, \
             patch("lantern.updater.apply_update", return_value={"ok": True}) as apply_update:
            for route in ("/api/update/check", "/api/update/apply"):
                with self.subTest(route=route):
                    code, payload = self.request(
                        route, origin_marker="wrong-scheme", token="route-secret",
                        forwarded_proto="https")
                    self.assertEqual(code, 403, payload)
            status.assert_not_called()
            apply_update.assert_not_called()

    def test_same_origin_authenticated_check_reaches_status_fetch_boundary_only(self):
        with patch.dict(os.environ, {"LANTERN_UPDATE_TOKEN": "route-secret"}), \
             patch("lantern.updater.status", return_value={"head": "current", "state": {}}) as status, \
             patch("lantern.updater.apply_update") as apply_update:
            code, payload = self.request("/api/update/check", token="route-secret")
        self.assertEqual(code, 200, payload)
        status.assert_called_once_with(fetch=True)
        apply_update.assert_not_called()

    def test_forwarded_proto_does_not_override_direct_http_transport(self):
        with patch.dict(os.environ, {"LANTERN_UPDATE_TOKEN": "route-secret"}), \
             patch("lantern.updater.status", return_value={"head": "current", "state": {}}) as status, \
             patch("lantern.updater.apply_update") as apply_update:
            code, payload = self.request(
                "/api/update/check", token="route-secret", forwarded_proto="https")
        self.assertEqual(code, 200, payload)
        status.assert_called_once_with(fetch=True)
        apply_update.assert_not_called()

    def test_same_origin_authenticated_apply_reaches_mocked_apply_boundary_only(self):
        with patch.dict(os.environ, {"LANTERN_UPDATE_TOKEN": "route-secret"}), \
             patch("lantern.updater.repo_dir", return_value=self.root), \
             patch("lantern.updater.apply_update", return_value={"ok": True}) as apply_update, \
             patch("lantern.updater.status") as status:
            code, payload = self.request("/api/update/apply", token="route-secret")
        self.assertEqual(code, 200, payload)
        self.assertEqual(payload, {"ok": True})
        apply_update.assert_called_once()
        status.assert_not_called()

    def test_non_loopback_auth_rejects_missing_wrong_token_and_unauthenticated_lan(self):
        with patch.dict(os.environ, {"LANTERN_UPDATE_TOKEN": "expected-secret"}):
            self.assertFalse(updater.authorized_update("192.0.2.44")[0])
            self.assertFalse(updater.authorized_update("192.0.2.44", self.access)[0])
            self.assertFalse(updater.authorized_update(
                "192.0.2.44", self.access, token_header="wrong-secret")[0])

    def test_non_loopback_auth_accepts_configured_token_and_terminal_session_bound_to_ip(self):
        with patch.dict(os.environ, {"LANTERN_UPDATE_TOKEN": "expected-secret"}):
            self.assertTrue(updater.authorized_update(
                "192.0.2.44", token_header="expected-secret")[0])

        code, token = self.access.login("192.0.2.44", "correct-horse")
        self.assertEqual(code, 200)
        cookie = self.access.cookie_header(token, secure=False)
        with patch.dict(os.environ, {"LANTERN_UPDATE_TOKEN": ""}):
            self.assertTrue(updater.authorized_update("192.0.2.44", self.access, cookie)[0])
            self.assertFalse(updater.authorized_update("192.0.2.45", self.access, cookie)[0])

    def test_loopback_bypass_is_separate_from_lan_authentication(self):
        with patch.dict(os.environ, {"LANTERN_UPDATE_TOKEN": ""}):
            self.assertTrue(updater.authorized_update("127.0.0.1")[0])
            self.assertFalse(updater.authorized_update("192.0.2.44")[0])


if __name__ == "__main__":
    unittest.main()
