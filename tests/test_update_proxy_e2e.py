from __future__ import annotations

import http.client
import http.server
import json
import os
import socket
import tempfile
import threading
import urllib.error
import urllib.request
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from lantern.http.server import Handler, LanternHTTPServer
from lantern.terminal_auth import TerminalAccess, hash_password


class _PeerRecordingServer(LanternHTTPServer):
    def __init__(self, *args, **kwargs):
        self.peer_addresses = []
        super().__init__(*args, **kwargs)

    def get_request(self):
        request, address = super().get_request()
        self.peer_addresses.append(address[0])
        return request, address


class _ReverseProxyHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    backend = None

    def log_message(self, *_args):
        pass

    def _forward(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length) if length else None
        connection = http.client.HTTPConnection(*self.backend, timeout=3)
        headers = {key: value for key, value in self.headers.items()
                   if key.lower() not in ("connection", "proxy-connection", "keep-alive")}
        headers["X-Forwarded-For"] = self.client_address[0]
        headers["X-Forwarded-Proto"] = "https"
        headers["X-Forwarded-Host"] = self.headers.get("Host", "")
        headers["Connection"] = "close"
        try:
            connection.request(self.command, self.path, body=body, headers=headers)
            response = connection.getresponse()
            payload = response.read()
            self.send_response(response.status)
            for key, value in response.getheaders():
                if key.lower() not in ("connection", "transfer-encoding", "content-length", "keep-alive"):
                    self.send_header(key, value)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)
        finally:
            connection.close()

    do_GET = _forward
    do_POST = _forward


class UpdateProxyE2ETests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.access = TerminalAccess(hash_password("test-only-password"))
        self.app = SimpleNamespace(
            terminal_access=self.access,
            config=SimpleNamespace(cache_dir=self.root / "cache", port=0),
            files=SimpleNamespace(json_dumps=lambda value: json.dumps(value)),
        )
        self.backend = _PeerRecordingServer(("127.0.0.1", 0), Handler, self.app)
        self.backend_port = self.backend.server_address[1]
        self.app.config.port = self.backend_port
        self.backend_thread = threading.Thread(target=self.backend.serve_forever, daemon=True)
        self.backend_thread.start()
        _ReverseProxyHandler.backend = ("127.0.0.1", self.backend_port)
        self.proxy = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _ReverseProxyHandler)
        self.proxy.timeout = 3
        self.proxy_thread = threading.Thread(target=self.proxy.serve_forever, daemon=True)
        self.proxy_thread.start()
        self.proxy_base = f"http://127.0.0.1:{self.proxy.server_address[1]}"
        self.direct_base = f"http://127.0.0.1:{self.backend_port}"
        self._wait_ready(self.proxy.server_address)
        self._wait_ready(self.backend.server_address)

    def _wait_ready(self, address):
        deadline = __import__("time").monotonic() + 2
        while __import__("time").monotonic() < deadline:
            try:
                with socket.create_connection(address, timeout=0.2):
                    return
            except OSError:
                __import__("time").sleep(0.01)
        self.fail(f"server did not become ready: {address!r}")

    def tearDown(self):
        self.proxy.shutdown()
        self.proxy.server_close()
        self.proxy_thread.join(timeout=3)
        self.backend.shutdown()
        self.backend.server_close()
        self.backend_thread.join(timeout=3)
        self.temp.cleanup()

    def request(self, base, route, *, scheme="http", token=None, method="POST", forwarded=False):
        host = f"127.0.0.1:{self.backend_port}"
        headers = {"Host": host, "Origin": f"{scheme}://{host}"}
        if token is not None:
            headers["X-Lantern-Update-Token"] = token
        if forwarded:
            headers.update({"X-Forwarded-Proto": "https", "X-Forwarded-For": "198.51.100.8",
                            "X-Forwarded-Host": host})
        data = b"{}" if method == "POST" else None
        req = urllib.request.Request(base + route, data=data, headers=headers, method=method)
        try:
            response = urllib.request.urlopen(req, timeout=3)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            raw = response.read()
            try:
                payload = json.loads(raw or b"{}")
            except json.JSONDecodeError:
                payload = {"body": raw.decode("utf-8", "replace")}
            if base == self.proxy_base:
                self.assertIn("127.0.0.1", self.backend.peer_addresses, "backend peer must be the local proxy")
            return response.status, payload

    def test_proxy_without_credentials_denies_check_apply_and_status(self):
        with patch.dict(os.environ, {"LANTERN_UPDATE_TOKEN": ""}), \
             patch("lantern.updater.status", return_value={"head": "current", "state": {}}) as status, \
             patch("lantern.updater.apply_update") as apply_update:
            for route in ("/api/update/check", "/api/update/apply"):
                code, payload = self.request(self.proxy_base, route, scheme="https")
                self.assertEqual(code, 403, payload)
            code, payload = self.request(self.proxy_base, "/api/update/status", method="GET")
        self.assertEqual(code, 200, payload)
        self.assertFalse(payload["can_update"])
        status.assert_called_once_with(fetch=False)
        apply_update.assert_not_called()

    def test_proxy_valid_token_https_origin_characterizes_known_tls_trusted_proxy_limitation(self):
        with patch.dict(os.environ, {"LANTERN_UPDATE_TOKEN": "route-secret"}), \
             patch("lantern.updater.status") as status, \
             patch("lantern.updater.apply_update") as apply_update:
            for route in ("/api/update/check", "/api/update/apply"):
                code, payload = self.request(self.proxy_base, route, scheme="https", token="route-secret")
                self.assertEqual(code, 403, payload)
        status.assert_not_called()
        apply_update.assert_not_called()

    def test_proxy_valid_token_http_origin_reaches_mocked_boundaries(self):
        with patch.dict(os.environ, {"LANTERN_UPDATE_TOKEN": "route-secret"}), \
             patch("lantern.updater.status", return_value={"head": "current", "state": {}}) as status, \
             patch("lantern.updater.apply_update", return_value={"ok": True}) as apply_update:
            code, payload = self.request(self.proxy_base, "/api/update/check", token="route-secret")
            self.assertEqual(code, 200, payload)
            code, payload = self.request(self.proxy_base, "/api/update/apply", token="route-secret")
            self.assertEqual(code, 200, payload)
        status.assert_called_once_with(fetch=True)
        apply_update.assert_called_once()

    def test_direct_loopback_without_forwarded_headers_remains_allowed(self):
        with patch.dict(os.environ, {"LANTERN_UPDATE_TOKEN": ""}), \
             patch("lantern.updater.status", return_value={"head": "current", "state": {}}) as status:
            code, payload = self.request(self.direct_base, "/api/update/check")
        self.assertEqual(code, 200, payload)
        status.assert_called_once_with(fetch=True)

    def test_direct_spoofed_forwarded_proto_does_not_trust_https(self):
        with patch.dict(os.environ, {"LANTERN_UPDATE_TOKEN": "route-secret"}), \
             patch("lantern.updater.status") as status, \
             patch("lantern.updater.apply_update") as apply_update:
            code, payload = self.request(self.direct_base, "/api/update/check", scheme="https",
                                         token="route-secret", forwarded=True)
        self.assertEqual(code, 403, payload)
        status.assert_not_called()
        apply_update.assert_not_called()


if __name__ == "__main__":
    unittest.main()
