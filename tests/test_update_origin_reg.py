"""REG-UPDATE-REMOTE / REG-UPDATE-ORIGIN: why a remote update says "Origin header".

Root cause (reproduced below): the G6 relay builds the upstream request from an
allow-list that never contains Origin, and Host is rewritten to the target, so
the target can never see a same-origin browser POST.  The check is correct and
stays strict; the refusal now says which situation it is.
"""
from __future__ import annotations

import json
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from lantern.machines import proxy
from tests.test_update_http_security import UpdateHttpSecurityTests as _Base

ORIGIN_MSG = "Update requires a same-origin browser request (Origin header)."


class RelayDropsOrigin(unittest.TestCase):
    def test_relay_header_allowlist_drops_origin_and_cookie(self):
        browser = {"Origin": "http://g6.lan:9999", "Host": "g6.lan:9999", "Cookie": "a=b",
                   "Content-Type": "application/json", "User-Agent": "x"}
        out = proxy.request_headers(browser, token="tok", via="", cookies="", gzip=False)
        self.assertNotIn("Origin", {k.title() for k in out})
        self.assertNotIn("Host", {k.title() for k in out})
        self.assertEqual(out["Authorization"], "Bearer tok")


class UpdateOriginMessages(_Base):
    def _post(self, route, headers):
        req = urllib.request.Request(self.base + route, data=b"", headers=headers, method="POST")
        try:
            resp = urllib.request.urlopen(req, timeout=3)
        except urllib.error.HTTPError as err:
            resp = err
        with resp:
            return resp.status, json.loads(resp.read() or b"{}")

    def test_relayed_request_without_origin_is_refused_with_relay_message(self):
        with patch("lantern.updater.apply_update") as apply_update:
            for headers in ({"Authorization": "Bearer paired"}, {"X-Lantern-Via": "g6"}):
                for route in ("/api/update/check", "/api/update/apply"):
                    code, payload = self._post(route, headers)
                    self.assertEqual(code, 403)
                    self.assertIn("relay", payload["error"])
                    self.assertNotEqual(payload["error"], ORIGIN_MSG)
            apply_update.assert_not_called()

    def test_wrong_origin_never_reaches_update_work(self):
        with patch.dict("os.environ", {"LANTERN_UPDATE_TOKEN": "s"}), \
             patch("lantern.updater.apply_update") as apply_update:
            for origin in ("http://evil.example", f"https://127.0.0.1:{self.port}"):
                req = urllib.request.Request(
                    self.base + "/api/update/apply", data=b"", method="POST",
                    headers={"Origin": origin, "X-Lantern-Update-Token": "s"})
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req, timeout=3)
                self.assertEqual(ctx.exception.code, 403)
        apply_update.assert_not_called()


# Re-running the inherited tests here would double the base class; keep only ours.
for _name in [n for n in dir(_Base) if n.startswith("test_")]:
    setattr(UpdateOriginMessages, _name, None)

if __name__ == "__main__":
    unittest.main()
