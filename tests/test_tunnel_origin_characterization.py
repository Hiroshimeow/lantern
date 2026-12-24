"""REG-TUNNEL-ORIGIN (T-TUN): what a cloudflared tunnel looks like to Lantern.

cloudflared connects to localhost:9999, so the TCP peer is loopback.  Origin
is classified from that peer only (``relay_access.classify_origin``), so a
tunnelled request that reaches the handler as loopback would be admin-local.
The only thing standing between the public hostname and admin is the Host
authority gate (``ws.host_authority_allowed``): a DNS-name Host from a loopback
peer is refused.  These tests pin that behaviour so a change that weakens it
fails loudly, and document the one configuration that defeats it (the tunnel
rewriting Host to localhost / an IP literal).
"""
from __future__ import annotations

import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from lantern.config import AppConfig
from lantern.http.server import Handler, LanternHTTPServer
from lantern.relay_access import ORIGIN_ADMIN_LOCAL, classify_origin
from lantern.ws import host_authority_allowed
from tests.test_file_mutation_http import _MutationApp


class TunnelOriginTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="lantern-tunnel-origin-")
        base = Path(self.temp.name)
        root = base / "root"
        root.mkdir()
        cfg = AppConfig(
            root=root, port=0, host="127.0.0.1", title="Tunnel",
            cache_dir=base / "cache", config_path=base / "config.yaml",
            terminal_enabled=False,
        )
        self.app = _MutationApp(cfg)
        self.server = LanternHTTPServer(("127.0.0.1", 0), Handler, self.app)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.temp.cleanup()

    def status(self, host: str, path: str = "/api/identity", **headers: str) -> int:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.putrequest("GET", path, skip_host=True)
            conn.putheader("Host", host)
            for key, value in headers.items():
                conn.putheader(key.replace("_", "-"), value)
            conn.endheaders()
            return conn.getresponse().status
        finally:
            conn.close()

    def test_public_hostname_from_loopback_peer_is_refused(self) -> None:
        for host in ("lantern.hcu-lab.me", "lantern.hcu-lab.me:443", "evil.example"):
            with self.subTest(host=host):
                self.assertEqual(self.status(host), 403)

    def test_forwarding_headers_never_lift_a_dns_host(self) -> None:
        self.assertEqual(
            self.status(
                "lantern.hcu-lab.me",
                X_Forwarded_For="203.0.113.7",
                Cf_Connecting_Ip="203.0.113.7",
                X_Forwarded_Proto="https",
            ),
            403,
        )

    def test_loopback_hosts_stay_allowed_for_the_local_admin(self) -> None:
        for host in ("localhost", "localhost:9999", "127.0.0.1", "[::1]:9999"):
            with self.subTest(host=host):
                self.assertTrue(host_authority_allowed(host, "127.0.0.1"))

    def test_known_limit_tunnel_rewriting_host_to_loopback_is_admin(self) -> None:
        # Documented, not endorsed: if cloudflared is configured with
        # originRequest.httpHostHeader = "localhost" the request is
        # indistinguishable from a local one.  Use relay.tunnel.hosts instead
        # (TunnelHostModeTests): the public hostname is served but never admin.
        self.assertTrue(host_authority_allowed("localhost", "127.0.0.1"))
        self.assertEqual(classify_origin("127.0.0.1"), ORIGIN_ADMIN_LOCAL)


class TunnelHostModeTests(unittest.TestCase):
    """relay.tunnel.hosts: the public hostname is this machine, exactly like localhost.

    Owner decision 2026-12-24: access control sits in front of the tunnel
    (Cloudflare Zero Trust); Lantern adds none for it.  Hostnames that are not
    configured stay refused, and a request proxied by another Lantern
    (X-Lantern-Via) is still demoted to relay.
    """

    def setUp(self) -> None:
        from lantern.relay_access import RelayAccessConfig
        from tests.test_relay_access import make_controller
        self.temp = tempfile.TemporaryDirectory(prefix="lantern-tunnel-mode-")
        base = Path(self.temp.name)
        (base / "root").mkdir()
        cfg = AppConfig(root=base / "root", port=0, host="127.0.0.1", title="T",
                        cache_dir=base / "cache", config_path=base / "config.yaml", terminal_enabled=False)
        self.app = _MutationApp(cfg)
        self.ctrl = make_controller(tunnel_hosts=("lantern.hcu-lab.me",))
        self.app.access = self.ctrl
        self.server = LanternHTTPServer(("127.0.0.1", 0), Handler, self.app)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]

    def tearDown(self) -> None:
        self.server.shutdown(); self.server.server_close(); self.thread.join(timeout=5)
        self.temp.cleanup()

    def get(self, host, path, method="GET", body=b"", **headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.putrequest(method, path, skip_host=True)
            conn.putheader("Host", host)
            for key, value in headers.items():
                conn.putheader(key.replace("_", "-"), value)
            if method == "POST":
                conn.putheader("Content-Type", "application/json")
                conn.putheader("Content-Length", str(len(body)))
            conn.endheaders(body if method == "POST" else None)
            r = conn.getresponse()
            return r.status, r.read()
        finally:
            conn.close()

    # What cloudflared actually sends to the origin.
    CF = {"X_Forwarded_For": "203.0.113.7", "X_Forwarded_Proto": "https",
          "Cf_Connecting_Ip": "203.0.113.7"}

    def test_config_parsing(self):
        from lantern.relay_access import RelayAccessConfig
        cfg = RelayAccessConfig.from_dict({"relay": {"tunnel": {"hosts": ["Lantern.HCU-lab.me.", "bad host", "x", 5]}}})
        self.assertEqual(cfg.tunnel_hosts, ("lantern.hcu-lab.me",))
        self.assertEqual(RelayAccessConfig.from_dict({}).tunnel_hosts, ())

    def test_reg_tunnel_host_is_admin_like_localhost(self):
        status, body = self.get("lantern.hcu-lab.me", "/api/identity", **self.CF)
        self.assertEqual(status, 200)
        info = json.loads(body)
        self.assertEqual(info["role"], "admin")
        self.assertFalse(info.get("pair_required"))

    def test_reg_tunnel_host_reaches_admin_data(self):
        self.assertEqual(self.get("lantern.hcu-lab.me", "/api/list?path=", **self.CF)[0], 200)

    def test_reg_tunnel_https_origin_is_same_origin(self):
        # The browser page is https://lantern.hcu-lab.me (TLS ends at Cloudflare).
        status, _ = self.get("lantern.hcu-lab.me", "/api/mkdir", method="POST",
                             body=b'{"path":"", "name":"via-tunnel"}',
                             Origin="https://lantern.hcu-lab.me", **self.CF)
        self.assertNotEqual(status, 403)
        status, body = self.get("lantern.hcu-lab.me", "/api/mkdir", method="POST",
                                Origin="https://evil.example", **self.CF)
        self.assertEqual(status, 403, body[:80])

    def test_reg_https_origin_still_refused_without_tunnel_host(self):
        status, _ = self.get("localhost", "/api/mkdir", method="POST", Origin="https://localhost")
        self.assertEqual(status, 403)

    def test_proxied_lantern_through_tunnel_is_still_relay(self):
        status, body = self.get("lantern.hcu-lab.me", "/api/identity", X_Lantern_Via="r28", **self.CF)
        self.assertEqual(status, 200)
        self.assertNotEqual(json.loads(body)["role"], "admin")

    def test_other_names_and_localhost_unchanged(self):
        self.assertEqual(self.get("evil.example", "/api/identity")[0], 403)
        self.assertEqual(self.get("lantern.hcu-lab.me.evil.example", "/api/identity")[0], 403)
        status, body = self.get("localhost", "/api/identity")
        self.assertEqual((status, json.loads(body)["role"]), (200, "admin"))


if __name__ == "__main__":
    unittest.main()
