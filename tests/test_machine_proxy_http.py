"""Proxy through machine A to a fake machine B: isolation, streaming, rewriting."""
from __future__ import annotations

import gzip
import hashlib
import http.client
import json
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from lantern.config import AppConfig
from lantern.http.server import Handler, LanternHTTPServer
from lantern.machines import outbound
from lantern.machines.registry import MachineRegistry
from tests.test_file_mutation_http import _MutationApp

BIG = (b"0123456789abcdef" * 4096) * 80      # ~5 MB


class _B(BaseHTTPRequestHandler):
    seen = {}

    def log_message(self, *a):
        pass

    def do_GET(self):
        _B.seen = {k.lower(): v for k, v in self.headers.items()}
        if self.path == "/":
            body = b'<html><head></head><body><script src="/static/a.js"></script></body></html>'
            return self._ok(body, "text/html; charset=utf-8")
        if self.path == "/api/echo":
            return self._ok(json.dumps(_B.seen).encode(), "application/json")
        if self.path == "/login":
            self.send_response(200); self.send_header("Set-Cookie", "lantern_device=B-DEV; Path=/; HttpOnly")
            self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"ok"); return
        if self.path == "/redir":
            self.send_response(302); self.send_header("Location", "/target"); self.send_header("Content-Length", "0"); self.end_headers(); return
        if self.path == "/redir-out":
            self.send_response(302); self.send_header("Location", "http://evil.example/x"); self.send_header("Content-Length", "0"); self.end_headers(); return
        if self.path == "/bomb":
            return self._ok(b" " * (9 * 1024 * 1024), "text/html")
        if self.path == "/big":
            return self._ok(BIG, "application/octet-stream")
        if self.path == "/nolen":
            self.send_response(200); self.send_header("Content-Type", "text/plain"); self.end_headers()
            for i in range(5):
                self.wfile.write(b"line%d\n" % i)
            return
        self.send_response(404); self.send_header("Content-Length", "0"); self.end_headers()

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        data = self.rfile.read(n)
        _B.seen = {k.lower(): v for k, v in self.headers.items()}
        self._ok(json.dumps({"len": len(data), "sha": hashlib.sha256(data).hexdigest()}).encode(), "application/json")

    def _ok(self, body, ctype):
        self.send_response(200); self.send_header("Content-Type", ctype)
        if self.headers.get("Accept-Encoding") == "gzip" and not ctype.startswith("application/octet"):
            body = gzip.compress(body); self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)


class _ProxyFixture(unittest.TestCase):
    def setUp(self):
        self.b = ThreadingHTTPServer(("127.0.0.1", 0), _B)
        threading.Thread(target=self.b.serve_forever, daemon=True).start()
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name); (base / "root").mkdir()
        cfg = AppConfig(root=base / "root", port=0, host="127.0.0.1", title="A", cache_dir=base / "cache",
                        config_path=base / "config.yaml", terminal_enabled=False)
        self.app = _MutationApp(cfg)
        self.app.machines = MachineRegistry(base / "m.json", allow_loopback=True)
        self.mid = self.app.machines.add("B", "http://127.0.0.1:%d" % self.b.server_address[1])["id"]
        self.app.machines.mark_paired(self.mid, token="B-TOKEN", fingerprint="fp", device_id="dev-b")
        self.a = LanternHTTPServer(("127.0.0.1", 0), Handler, self.app)
        threading.Thread(target=self.a.serve_forever, daemon=True).start()
        self.port = self.a.server_address[1]

    def tearDown(self):
        for s in (self.a, self.b):
            s.shutdown(); s.server_close()
        self.temp.cleanup()

    def req(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            r = conn.getresponse()
            return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read(), r
        finally:
            conn.close()


class ProxyHTTPTests(_ProxyFixture):
    def test_credentials_are_isolated_and_b_token_injected(self):
        status, _, body, _ = self.req("GET", f"/m/{self.mid}/api/echo", headers={
            "Authorization": "Bearer USER-TOKEN", "Cookie": "lantern_device=USER-A; lantern_access_session=SA",
            "Origin": "https://lantern.hcu-lab.me", "X-Lantern-Via": "spoof"})
        self.assertEqual(status, 200)
        seen = json.loads(body)
        self.assertEqual(seen["authorization"], "Bearer B-TOKEN")
        self.assertNotIn("USER-TOKEN", json.dumps(seen))
        self.assertNotIn("cookie", seen)
        self.assertNotIn("x-lantern-via", seen)       # admin here: B judges this machine's own address
        self.assertNotIn("origin", seen)

    def test_html_is_rewritten_and_gets_shim(self):
        status, headers, body, _ = self.req("GET", f"/m/{self.mid}/")
        self.assertEqual(status, 200)
        self.assertIn(f'src="/m/{self.mid}/static/a.js"'.encode(), body)
        self.assertIn(b'src="/static/machine_base.js"', body)
        self.assertEqual(int(headers["content-length"]), len(body))

    def test_cookies_are_namespaced_both_ways(self):
        _, headers, _, resp = self.req("GET", f"/m/{self.mid}/login")
        cookies = resp.msg.get_all("Set-Cookie")
        self.assertTrue(any(c.startswith(f"m_{self.mid}__lantern_device=B-DEV") and f"Path=/m/{self.mid}/" in c for c in cookies), cookies)
        self.req("GET", f"/m/{self.mid}/api/echo", headers={"Cookie": f"m_{self.mid}__lantern_device=B-DEV; lantern_device=A"})
        self.assertEqual(_B.seen.get("cookie"), "lantern_device=B-DEV")

    def test_redirects_stay_in_proxy_and_never_leave(self):
        s, h, _, _ = self.req("GET", f"/m/{self.mid}/redir")
        self.assertEqual((s, h["location"]), (302, f"/m/{self.mid}/target"))
        s, h, _, _ = self.req("GET", f"/m/{self.mid}/redir-out")
        self.assertEqual(s, 302); self.assertNotIn("location", h)

    def test_large_download_streams_intact(self):
        status, headers, body, _ = self.req("GET", f"/m/{self.mid}/big")
        self.assertEqual(status, 200)
        self.assertEqual(hashlib.sha256(body).hexdigest(), hashlib.sha256(BIG).hexdigest())

    def test_response_without_length_streams_until_close(self):
        status, _, body, _ = self.req("GET", f"/m/{self.mid}/nolen")
        self.assertEqual((status, body), (200, b"line0\nline1\nline2\nline3\nline4\n"))

    def test_upload_streams_with_exact_framing(self):
        payload = BIG + b"tail"
        status, _, body, _ = self.req("POST", f"/m/{self.mid}/api/upload", body=payload,
                                      headers={"Content-Type": "application/octet-stream"})
        self.assertEqual(status, 200)
        result = json.loads(body)
        self.assertEqual((result["len"], result["sha"]), (len(payload), hashlib.sha256(payload).hexdigest()))
        self.assertEqual(_B.seen["authorization"], "Bearer B-TOKEN")

    def test_head_has_no_body(self):
        status, headers, body, _ = self.req("HEAD", f"/m/{self.mid}/big")
        self.assertEqual((status, body), (200, b""))

    def test_refusals(self):
        self.assertEqual(self.req("GET", "/m/nope/")[0], 404)
        for bad in (f"/m/{self.mid}/../x", f"/m/{self.mid}//evil.com/x", f"/m/{self.mid}/%2e%2e/x"):
            self.assertEqual(self.req("GET", bad)[0], 400, bad)
        other = self.app.machines.add("C", "http://127.0.0.1:2")["id"]
        self.assertEqual(self.req("GET", f"/m/{other}/")[0], 502)        # allowed to try; B is down
        self.assertEqual(self.req("POST", f"/m/{self.mid}/x", headers={"Transfer-Encoding": "chunked"})[0], 411)

    def test_unreachable_machine_is_502_not_a_hang(self):
        dead = self.app.machines.add("D", "http://127.0.0.1:1")["id"]
        self.app.machines.mark_paired(dead, token="t", fingerprint="f", device_id="d")
        self.assertEqual(self.req("GET", f"/m/{dead}/")[0], 502)


class ProxyAccessTests(_ProxyFixture):
    def setUp(self):
        super().setUp()
        from tests.test_relay_access import make_controller, pair_device
        self.ctrl = make_controller()
        self.app.access = self.ctrl
        self.user_token = pair_device(self.ctrl)

    def test_unpaired_user_cannot_use_the_proxy_and_b_is_not_contacted(self):
        _B.seen = {}
        # X-Lantern-Via demotes this loopback caller to "not admin", i.e. an unpaired remote.
        status, _, body, _ = self.req("GET", f"/m/{self.mid}/api/echo", headers={"X-Lantern-Via": "x"})
        # a browser navigation gets the pair screen; an API call gets 401/403 -- never B's data
        self.assertIn(status, (200, 401, 403))
        self.assertNotIn(b"authorization", body)
        self.assertEqual(_B.seen, {})
        status, *_ = self.req("POST", f"/m/{self.mid}/api/upload", body=b"x", headers={"X-Lantern-Via": "x"})
        self.assertIn(status, (401, 403))
        self.assertEqual(_B.seen, {})

    def test_reg_admin_opens_a_trusted_machine_without_a_token(self):
        """REG-OPEN-STAYS-ON-HUB: a Tailscale machine opens inside this one, with no pairing code."""
        mid = self.app.machines.add("T", "http://localhost:%d" % self.b.server_address[1])["id"]
        status, _, body, _ = self.req("GET", f"/m/{mid}/api/echo")
        self.assertEqual(status, 200)
        seen = json.loads(body)
        self.assertNotIn("authorization", seen); self.assertNotIn("x-lantern-via", seen)

    def test_only_an_admin_may_use_a_machine_that_has_no_token(self):
        mid = self.app.machines.add("T", "http://localhost:%d" % self.b.server_address[1])["id"]
        _B.seen = {}
        status, *_ = self.req("GET", f"/m/{mid}/api/echo", headers={
            "X-Lantern-Via": "x", "Authorization": "Bearer " + self.user_token})
        self.assertEqual(status, 409)
        self.assertEqual(_B.seen, {})

    def test_paired_read_user_reaches_b_but_b_still_decides(self):
        status, _, body, _ = self.req("GET", f"/m/{self.mid}/api/echo", headers={
            "X-Lantern-Via": "x", "Authorization": "Bearer " + self.user_token})
        self.assertEqual(status, 200)
        seen = json.loads(body)
        self.assertEqual(seen["authorization"], "Bearer B-TOKEN")          # B sees A's token, not the user's
        self.assertEqual(seen["x-lantern-via"], "hostdev1")                # and must not treat it as admin
        self.assertNotIn(self.user_token, json.dumps(seen))


class ProxySpeedTests(_ProxyFixture):
    """REG-PROXY-FAST: going through this machine costs neither bytes nor handshakes."""

    GZ = {"Accept-Encoding": "gzip, deflate, br"}

    def test_compressed_bodies_stay_compressed(self):
        _, headers, body, _ = self.req("GET", f"/m/{self.mid}/api/echo", headers=self.GZ)
        self.assertEqual(headers["content-encoding"], "gzip")
        self.assertEqual(json.loads(gzip.decompress(body))["accept-encoding"], "gzip")
        _, headers, body, _ = self.req("GET", f"/m/{self.mid}/api/echo")
        self.assertNotIn("content-encoding", headers)
        self.assertEqual(json.loads(body)["accept-encoding"], "identity")

    def test_compressed_page_is_still_rewritten(self):
        _, headers, body, _ = self.req("GET", f"/m/{self.mid}/", headers=self.GZ)
        self.assertEqual(int(headers["content-length"]), len(body))
        self.assertIn(f'src="/m/{self.mid}/static/a.js"'.encode(), gzip.decompress(body))

    def test_a_small_compressed_page_cannot_expand_without_bound(self):
        status, *_ = self.req("GET", f"/m/{self.mid}/bomb", headers=self.GZ)
        self.assertEqual(status, 502)

    def test_next_read_uses_a_connection_opened_in_advance(self):
        dialled = []
        original = outbound.CheckedConnection.connect
        def connect(conn):
            dialled.append(threading.current_thread().name); original(conn)
        outbound.CheckedConnection.connect = connect
        self.addCleanup(setattr, outbound.CheckedConnection, "connect", original)
        self.req("GET", f"/m/{self.mid}/api/echo")
        deadline = time.time() + 5
        while sum(n.startswith("machine-spare") for n in dialled) < outbound.SpareConnections.SPARES and time.time() < deadline:
            time.sleep(0.02)
        time.sleep(0.1)
        dialled.clear()
        for _ in range(3):
            self.assertEqual(self.req("GET", f"/m/{self.mid}/api/echo")[0], 200)
        self.assertTrue(all(name.startswith("machine-spare") for name in dialled), dialled)
        self.req("POST", f"/m/{self.mid}/api/x", body=b"abc")     # a write never rides a spare
        self.assertTrue([n for n in dialled if not n.startswith("machine-spare")], dialled)

    def test_dead_spares_fall_back_to_a_new_connection(self):
        self.req("GET", f"/m/{self.mid}/api/echo")
        time.sleep(0.3)
        for entries in outbound._spares._idle.values():
            for _, conn in entries:
                conn.sock.close()
        self.assertEqual(self.req("GET", f"/m/{self.mid}/api/echo")[0], 200)


if __name__ == "__main__":
    unittest.main()
