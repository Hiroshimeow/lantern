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
        # indistinguishable from a local one.  P2 (M10) adds an explicit
        # tunnel-host mode so this configuration is never needed.
        self.assertTrue(host_authority_allowed("localhost", "127.0.0.1"))
        self.assertEqual(classify_origin("127.0.0.1"), ORIGIN_ADMIN_LOCAL)


if __name__ == "__main__":
    unittest.main()
