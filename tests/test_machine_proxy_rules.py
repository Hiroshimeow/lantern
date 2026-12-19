"""Proxy rules (pure): path safety, header/cookie isolation, redirects, HTML."""
from __future__ import annotations

import unittest

from lantern.machines import proxy as p


class PathTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(p.parse_proxy_path("/m/b/api/list?path=x"), ("b", "/api/list?path=x"))
        self.assertEqual(p.parse_proxy_path("/m/b"), ("b", "/"))
        self.assertEqual(p.parse_proxy_path("/m/b/"), ("b", "/"))
        self.assertEqual(p.parse_proxy_path("/m/b?x=1"), ("b", "/?x=1"))
        self.assertIsNone(p.parse_proxy_path("/api/list"))
        self.assertIsNone(p.parse_proxy_path("/mx/b/"))

    def test_refused(self):
        for bad in ("/m/B/x", "/m//x", "/m/b//evil.com/x", "/m/b/../etc", "/m/b/%2e%2e/x",
                    "/m/b/a\\b", "/m/b/a\x00b", "/m/-x/y", "/m/" + "a" * 40 + "/x"):
            with self.subTest(path=bad):
                with self.assertRaises(p.ProxyPathError):
                    p.parse_proxy_path(bad)


class HeaderTests(unittest.TestCase):
    def test_user_credentials_never_forwarded(self):
        client = {"Authorization": "Bearer USER-A-TOKEN", "Cookie": "lantern_device=A", "Host": "a:9999",
                  "Origin": "https://lantern.hcu-lab.me", "Content-Type": "application/json",
                  "X-Forwarded-For": "1.2.3.4", "Range": "bytes=0-9", "Accept-Encoding": "gzip"}
        out = p.request_headers(client, token="B-TOKEN", via="a1", cookies="lantern_access_session=S", gzip=False)
        self.assertEqual(out["Authorization"], "Bearer B-TOKEN")
        self.assertEqual(out["X-Lantern-Via"], "a1")
        self.assertEqual(out["Cookie"], "lantern_access_session=S")
        self.assertEqual(out["Accept-Encoding"], "identity")
        low = {k.lower() for k in out}
        for banned in ("host", "origin", "x-forwarded-for"):
            self.assertNotIn(banned, low)
        self.assertNotIn("USER-A-TOKEN", " ".join(out.values()))
        self.assertEqual(out["Range"], "bytes=0-9")

    def test_dashboard_assets_come_from_the_hub(self):
        html = (b'<head></head><script src="/static/dashboard.js?v=1"></script>'
                b'<link href="/static/gallery_workspace.css?v=2"><script src="/static/gallery_app.js?v=3"></script>')
        out = p.rewrite_html(html, "b")
        self.assertIn(b'src="/static/dashboard.js"', out)
        self.assertIn(b'href="/static/gallery_workspace.css"', out)
        self.assertIn(b'src="/m/b/static/gallery_app.js?v=3"', out)

    def test_via_cannot_be_spoofed_by_client(self):
        out = p.request_headers({"X-Lantern-Via": "evil"}, token="t", via="a1", cookies="", gzip=True)
        self.assertEqual(out["Accept-Encoding"], "gzip")
        self.assertEqual(out["X-Lantern-Via"], "a1")


class CookieTests(unittest.TestCase):
    def test_only_target_cookies_are_sent_and_renamed(self):
        header = "lantern_device=A; m_b__lantern_access_session=SB; m_c__lantern_access_session=SC; x=1"
        self.assertEqual(p.map_request_cookies(header, "b"), "lantern_access_session=SB")
        self.assertEqual(p.map_request_cookies(header, "zz"), "")
        self.assertEqual(p.map_request_cookies("", "b"), "")

    def test_set_cookie_is_namespaced_and_path_scoped(self):
        out = p.rewrite_set_cookie("lantern_device=T; Path=/; Max-Age=100; HttpOnly; SameSite=Lax; Domain=b", "b")
        self.assertTrue(out.startswith("m_b__lantern_device=T"))
        self.assertIn("Path=/m/b/", out)
        self.assertNotIn("Domain", out)
        self.assertEqual(out.count("Path="), 1)
        self.assertIn("HttpOnly", out)
        self.assertEqual(p.rewrite_set_cookie("garbage", "b"), "")


class RedirectTests(unittest.TestCase):
    def test_redirects_stay_inside(self):
        o = "http://b:9999"
        self.assertEqual(p.rewrite_location("/pair", "b", o), "/m/b/pair")
        self.assertEqual(p.rewrite_location("http://b:9999/x?y=1", "b", o), "/m/b/x?y=1")
        self.assertEqual(p.rewrite_location("sub/page", "b", o), "sub/page")
        for foreign in ("http://evil.example/x", "//evil.example/x", "https://b:9999/x", "javascript:alert(1)", ""):
            with self.subTest(loc=foreign):
                self.assertIsNone(p.rewrite_location(foreign, "b", o))


class ResponseHeaderTests(unittest.TestCase):
    def test_filtering(self):
        up = {"Content-Type": "text/plain", "Content-Length": "5", "Set-Cookie": "ignored", "Connection": "close",
              "Transfer-Encoding": "chunked", "Content-Security-Policy": "default-src 'none'", "Server": "x",
              "Location": "/y"}
        out = dict(p.response_headers(up, machine_id="b", upstream_origin="http://b:9999",
                                      set_cookies=["a=1; Path=/"]))
        self.assertEqual(out["Location"], "/m/b/y")
        self.assertEqual(out["Set-Cookie"], "m_b__a=1; Path=/m/b/")
        for dropped in ("Connection", "Transfer-Encoding", "Content-Security-Policy", "Server"):
            self.assertNotIn(dropped, out)
        self.assertEqual(out["Content-Type"], "text/plain")


class HtmlTests(unittest.TestCase):
    def test_prefix_and_shim(self):
        html = (b'<html><head><meta charset="utf-8"><link href="/static/a.css" rel="stylesheet"></head>'
                b'<body><script src="/static/a.js"></script><a href="//cdn.x/y">x</a>'
                b'<a href="rel/page">r</a><form action="/api/save"></form><img src="/thumb?p=1"></body></html>')
        out = p.rewrite_html(html, "b")
        self.assertIn(b'href="/m/b/static/a.css"', out)
        self.assertIn(b'src="/m/b/static/a.js"', out)
        self.assertIn(b'action="/m/b/api/save"', out)
        self.assertIn(b'src="/m/b/thumb?p=1"', out)
        self.assertIn(b'href="//cdn.x/y"', out)        # scheme-relative untouched
        self.assertIn(b'href="rel/page"', out)
        head = out.index(b"<head>")
        self.assertLess(head, out.index(b'window.__LANTERN_PROXY_BASE="/m/b"'))
        self.assertLess(out.index(b"__LANTERN_PROXY_BASE"), out.index(b'src="/static/machine_base.js"'))
        self.assertLess(out.index(b'src="/static/machine_base.js"'), out.index(b'href="/m/b/static/a.css"'))

    def test_no_head_still_gets_shim(self):
        self.assertTrue(p.rewrite_html(b"<p>x</p>", "b").startswith(b"<script>window.__LANTERN_PROXY_BASE"))


if __name__ == "__main__":
    unittest.main()
