from __future__ import annotations

import unittest
from types import SimpleNamespace

from lantern.http.server import Handler
from lantern.ws import host_authority_allowed, same_origin


class HostAuthorityTests(unittest.TestCase):
    def test_loopback_peer_rejects_dns_names_and_accepts_local_or_ip_authorities(self):
        rejected = ("evil.example", "localhost.evil.example", "host.local")
        allowed = ("localhost", "localhost.", "LOCALHOST", "127.0.0.1",
                   "127.1.2.3", "[::1]", "192.168.1.5")
        for host in rejected:
            with self.subTest(host=host):
                self.assertFalse(host_authority_allowed(host, "127.0.0.1"))
        for host in allowed:
            for authority in (host, f"{host}:8080"):
                with self.subTest(authority=authority):
                    self.assertTrue(host_authority_allowed(authority, "127.0.0.1"))
        self.assertFalse(host_authority_allowed("evil.example", "::1"))
        self.assertTrue(host_authority_allowed("localhost:8080", "::1"))

    def test_rejects_invalid_ports_and_authority_syntax(self):
        invalid = ("localhost:0", "localhost:65536", "localhost:abc",
                   "localhost:", "user@localhost", "localhost name",
                   "localhost/path", "::1", ":8080", "[not-ipv6]",
                   "localhost?x", "localhost#x", "localhost\\path",
                   "local\nhost", "l\u00f6calhost")
        for host in invalid:
            with self.subTest(host=host):
                self.assertFalse(host_authority_allowed(host, "127.0.0.1"))

    def test_non_loopback_peer_allows_clean_dns_and_rejects_malformed_authorities(self):
        self.assertTrue(host_authority_allowed("lantern.tailnet.example:8443", "192.0.2.44"))
        for host in ("lantern.tailnet.example:0", "bad host", "user@host", "host/path", "[::1"):
            with self.subTest(host=host):
                self.assertFalse(host_authority_allowed(host, "192.0.2.44"))

    def test_missing_or_empty_host_is_allowed_and_invalid_client_ip_fails_closed(self):
        for host in (None, ""):
            self.assertTrue(host_authority_allowed(host, "127.0.0.1"))
        self.assertFalse(host_authority_allowed("localhost", "not-an-ip"))

    def test_same_origin_rejects_rebinding_and_accepts_loopback_ip(self):
        def handler(host):
            return SimpleNamespace(
                headers={"Host": host, "Origin": f"http://{host}"},
                client_address=("127.0.0.1", 12345),
            )
        self.assertFalse(same_origin(handler("evil.example")))
        self.assertTrue(same_origin(handler("127.0.0.1")))

    def test_get_and_post_gate_before_routing_for_loopback_dns_host(self):
        for method in ("do_GET", "do_POST"):
            calls = []
            handler = SimpleNamespace(
                headers={"Host": "evil.example"},
                client_address=("127.0.0.1", 12345),
                path="/api/info",
                send_error=lambda code, message=None: calls.append(("error", code, message)),
                api_info=lambda: calls.append(("route", "api_info")),
            )
            getattr(Handler, method)(handler)
            self.assertEqual(calls[0][0:2], ("error", 403))
            self.assertEqual(len(calls), 1)

    def test_get_and_post_allow_loopback_ip_host_through_gate(self):
        for method in ("do_GET", "do_POST"):
            calls = []
            handler = SimpleNamespace(
                headers={"Host": "127.0.0.1"},
                client_address=("127.0.0.1", 12345),
                path="/api/info" if method == "do_GET" else "/api/terminal/login",
                send_error=lambda code, message=None: calls.append(("error", code, message)),
                api_info=lambda: calls.append(("route", "api_info")),
                api_terminal_login=lambda: calls.append(("route", "api_terminal_login")),
                # Access enforcement has its own REG suite; this fake
                # isolates the host-authority gate before routing.
                _access_gate=lambda method, path: True,
            )
            getattr(Handler, method)(handler)
            self.assertEqual(calls, [("route", "api_info" if method == "do_GET" else "api_terminal_login")])


if __name__ == "__main__":
    unittest.main()
