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
        self._start_server(_NonLoopbackServer)

    def _start_server(self, server_type):
        self.server = server_type(("127.0.0.1", 0), Handler, self.app)
        self.port = self.server.server_address[1]
        self.app.config.port = self.port
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def _switch_to_loopback_peer(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self._start_server(LanternHTTPServer)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.temp.cleanup()

    def request(self, route, *, origin_marker="same", token=None, cookie=None,
                forwarded_proto=None, forwarded_headers=None, method="POST",
                host_override=None):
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
        if host_override is not None:
            headers["Host"] = host_override
        if token is not None:
            headers["X-Lantern-Update-Token"] = token
        if cookie is not None:
            headers["Cookie"] = cookie
        if forwarded_proto is not None:
            headers["X-Forwarded-Proto"] = forwarded_proto
        if forwarded_headers:
            headers.update(forwarded_headers)
        req = urllib.request.Request(
            self.base + route, data=b"" if method == "POST" else None,
            headers=headers, method=method)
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


    def test_loopback_with_forwarded_for_denies_check_apply_and_status(self):
        self._switch_to_loopback_peer()
        with patch.dict(os.environ, {"LANTERN_UPDATE_TOKEN": ""}), \
             patch("lantern.updater.status", return_value={"head": "current", "state": {}}), \
             patch("lantern.updater.apply_update") as apply_update:
            for route in ("/api/update/check", "/api/update/apply"):
                code, payload = self.request(
                    route, forwarded_headers={"X-Forwarded-For": "198.51.100.10"})
                self.assertEqual(code, 403, payload)
                self.assertRegex(payload["error"], "(?i)(proxy|forwarded)")
            code, payload = self.request(
                "/api/update/status", method="GET",
                forwarded_headers={"X-Forwarded-For": "198.51.100.10"})
        self.assertEqual(code, 200, payload)
        self.assertFalse(payload["can_update"])
        self.assertRegex(payload["update_auth_reason"], "(?i)(proxy|forwarded)")
        apply_update.assert_not_called()

    def test_loopback_with_forwarded_or_x_real_ip_is_denied(self):
        self._switch_to_loopback_peer()
        with patch.dict(os.environ, {"LANTERN_UPDATE_TOKEN": ""}):
            for header in ("Forwarded", "X-Real-IP"):
                with self.subTest(header=header):
                    code, payload = self.request(
                        "/api/update/check", forwarded_headers={header: "198.51.100.10"})
                    self.assertEqual(code, 403, payload)

    def test_forwarded_header_presence_is_fail_closed_even_when_empty(self):
        self._switch_to_loopback_peer()
        with patch.dict(os.environ, {"LANTERN_UPDATE_TOKEN": ""}):
            for header in ("X-Forwarded-For", "X-Real-IP", "Forwarded",
                           "X-Forwarded-Host", "X-Forwarded-Proto", "X-Forwarded-Port"):
                with self.subTest(header=header):
                    code, payload = self.request(
                        "/api/update/check", forwarded_headers={header: "   "})
                    self.assertEqual(code, 403, payload)

    def test_loopback_with_forwarded_header_and_valid_token_is_allowed(self):
        self._switch_to_loopback_peer()
        with patch.dict(os.environ, {"LANTERN_UPDATE_TOKEN": "route-secret"}), \
             patch("lantern.updater.status", return_value={"head": "current", "state": {}}) as status, \
             patch("lantern.updater.apply_update", return_value={"ok": True}) as apply_update:
            headers = {"X-Forwarded-For": "198.51.100.10"}
            code, payload = self.request("/api/update/check", token="route-secret",
                                         forwarded_headers=headers)
            self.assertEqual(code, 200, payload)
            code, payload = self.request("/api/update/apply", token="route-secret",
                                         forwarded_headers=headers)
            self.assertEqual(code, 200, payload)
        status.assert_called_once_with(fetch=True)
        apply_update.assert_called_once()

    def test_loopback_with_forwarded_header_and_valid_terminal_session_is_allowed(self):
        self._switch_to_loopback_peer()
        code, token = self.access.login("127.0.0.1", "correct-horse")
        self.assertEqual(code, 200)
        cookie = self.access.cookie_header(token, secure=False)
        with patch.dict(os.environ, {"LANTERN_UPDATE_TOKEN": ""}), \
             patch("lantern.updater.status", return_value={"head": "current", "state": {}}):
            code, payload = self.request(
                "/api/update/check", cookie=cookie,
                forwarded_headers={"Forwarded": "for=198.51.100.10"})
        self.assertEqual(code, 200, payload)

    def test_direct_loopback_without_forwarded_headers_stays_allowed(self):
        self._switch_to_loopback_peer()
        with patch.dict(os.environ, {"LANTERN_UPDATE_TOKEN": ""}), \
             patch("lantern.updater.status", return_value={"head": "current", "state": {}}) as status:
            code, payload = self.request("/api/update/check")
        self.assertEqual(code, 200, payload)
        status.assert_called_once_with(fetch=True)

    def test_loopback_rebinding_host_denies_check_apply_and_status(self):
        self._switch_to_loopback_peer()
        with patch.dict(os.environ, {"LANTERN_UPDATE_TOKEN": ""}), \
             patch("lantern.updater.status", return_value={"head": "current", "state": {}}) as status, \
             patch("lantern.updater.apply_update") as apply_update:
            for route, method in (("/api/update/check", "POST"), ("/api/update/apply", "POST"),
                                  ("/api/update/status", "GET")):
                code, payload = self.request(
                    route, method=method, origin_marker="http://evil.example",
                    host_override="evil.example")
                self.assertEqual(code, 403, payload)
            code, empty_host_payload = self.request(
                "/api/update/status", method="GET", origin_marker=None, host_override="")
        self.assertEqual(code, 200, empty_host_payload)
        self.assertFalse(empty_host_payload["can_update"])
        status.assert_called_once_with(fetch=False)
        apply_update.assert_not_called()

    def test_loopback_host_authority_accepts_only_loopback_literals_and_localhost(self):
        self._switch_to_loopback_peer()
        with patch.dict(os.environ, {"LANTERN_UPDATE_TOKEN": ""}), \
             patch("lantern.updater.status", return_value={"head": "current", "state": {}}) as status:
            for host in ("localhost:9999", "127.0.0.1:9999", "[::1]:9999"):
                with self.subTest(host=host):
                    code, payload = self.request("/api/update/check", origin_marker=f"http://{host}", host_override=host)
                    self.assertEqual(code, 200, payload)
            for host in ("192.168.1.10", "100.64.0.1", "", "evil.example"):
                with self.subTest(host=host):
                    code, payload = self.request("/api/update/check", origin_marker=f"http://{host}", host_override=host)
                    self.assertEqual(code, 403, payload)
        self.assertEqual(status.call_count, 3)

    def test_loopback_rebinding_host_still_accepts_valid_token(self):
        self._switch_to_loopback_peer()
        with patch.dict(os.environ, {"LANTERN_UPDATE_TOKEN": "route-secret"}), \
             patch("lantern.updater.status", return_value={"head": "current", "state": {}}) as status:
            code, payload = self.request(
                "/api/update/check", origin_marker="http://evil.example",
                host_override="evil.example", token="route-secret")
            self.assertEqual(code, 403, payload)
            status.assert_not_called()
            valid_host = f"localhost:{self.port}"
            code, payload = self.request(
                "/api/update/check", origin_marker=f"http://{valid_host}",
                host_override=valid_host, token="route-secret")
        self.assertEqual(code, 200, payload)
        status.assert_called_once_with(fetch=True)

    def test_loopback_host_parser_rejects_malformed_authorities(self):
        for host in (None, "", " evil.example", "evil.example ", "user@localhost", "localhost..", "localhost:bad", "[::1", "::1", "localhost/path", "localhost\\@evil"):
            with self.subTest(host=host):
                self.assertFalse(updater.is_loopback_host_authority(host))
        self.assertTrue(updater.is_loopback_host_authority("LOCALHOST."))
        self.assertTrue(updater.is_loopback_host_authority("localhost"))
        self.assertTrue(updater.is_loopback_host_authority("127.0.0.1"))
        self.assertTrue(updater.is_loopback_host_authority("[::1]"))
        self.assertTrue(updater.is_loopback_host_authority("[::1]:9999"))
        self.assertFalse(updater.is_loopback_host_authority("[::1]:99999"))
        self.assertFalse(updater.is_loopback_host_authority("localhost:" + "9" * 5000))

    def test_loopback_rebinding_host_still_accepts_valid_terminal_session(self):
        code, token = self.access.login("127.0.0.1", "correct-horse")
        self.assertEqual(code, 200)
        cookie = self.access.cookie_header(token, secure=False)
        with patch.dict(os.environ, {"LANTERN_UPDATE_TOKEN": ""}):
            self.assertTrue(updater.authorized_update(
                "127.0.0.1", self.access, cookie,
                loopback_host_authority=False)[0])


if __name__ == "__main__":
    unittest.main()
