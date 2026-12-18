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
    """relay.tunnel.hosts: the public hostname works, and is never admin."""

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

    def get(self, host, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.putrequest("GET", path, skip_host=True)
            conn.putheader("Host", host); conn.endheaders()
            r = conn.getresponse()
            return r.status, r.read()
        finally:
            conn.close()

    def test_config_parsing(self):
        from lantern.relay_access import RelayAccessConfig
        cfg = RelayAccessConfig.from_dict({"relay": {"tunnel": {"hosts": ["Lantern.HCU-lab.me.", "bad host", "x", 5]}}})
        self.assertEqual(cfg.tunnel_hosts, ("lantern.hcu-lab.me",))
        self.assertEqual(RelayAccessConfig.from_dict({}).tunnel_hosts, ())

    def test_configured_public_host_is_served_but_not_admin(self):
        status, body = self.get("lantern.hcu-lab.me", "/api/identity")
        self.assertEqual(status, 200)
        info = json.loads(body)
        self.assertNotEqual(info["role"], "admin")
        self.assertTrue(info["pair_required"])

    def test_admin_data_is_unreachable_through_the_public_host(self):
        status, body = self.get("lantern.hcu-lab.me", "/api/machines/export")
        self.assertIn(status, (401, 403), body[:80])
        status, body = self.get("lantern.hcu-lab.me", "/api/list?path=")
        self.assertIn(status, (401, 403))

    def test_other_names_and_localhost_unchanged(self):
        self.assertEqual(self.get("evil.example", "/api/identity")[0], 403)
        self.assertEqual(self.get("lantern.hcu-lab.me.evil.example", "/api/identity")[0], 403)
        status, body = self.get("localhost", "/api/identity")
        self.assertEqual((status, json.loads(body)["role"]), (200, "admin"))


if __name__ == "__main__":
    unittest.main()
