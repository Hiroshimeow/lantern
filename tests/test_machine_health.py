"""Machine health: local snapshot honesty and bounded, SSRF-safe probes."""
from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from lantern.machines import health


class _Fake(BaseHTTPRequestHandler):
    mode = "ok"
    seen_auth: list = []

    def log_message(self, *a):  # quiet
        pass

    def do_GET(self):
        type(self).seen_auth.append(self.headers.get("Authorization"))
        mode = type(self).mode
        if mode == "slow":
            time.sleep(3)
        if mode == "auth" and self.headers.get("Authorization") != "Bearer good":
            self.send_response(401); self.end_headers(); return
        if mode == "redirect":
            self.send_response(302); self.send_header("Location", "http://169.254.169.254/"); self.end_headers(); return
        if mode == "html":
            body = b"<html>router login</html>"
            self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body); return
        payload = {"ok": True, "name": "fake"}
        if mode == "old-gpu":      # a build from before /api/health listed every GPU
            payload["gpu"] = {"name": "X"}
            if self.path == "/api/sysstats":
                payload = {"gpus": [{"index": i, "name": "X", "utilPercent": 5.0, "vramUsedGb": 1.0,
                                     "vramTotalGb": 11.0, "vramPercent": 9.1, "tempC": 30.0} for i in range(4)]}
        body = json.dumps(payload).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)


class LocalHealthTests(unittest.TestCase):
    def test_shape_and_no_invented_numbers(self):
        with tempfile.TemporaryDirectory() as td:
            snap = health.local_health(name="A", device_id="dev", fingerprint="fp", root=Path(td))
        self.assertTrue(snap["ok"])
        for key in ("cpu", "ram", "gpu", "tempC", "disk", "net", "uptimeSec", "ts"):
            self.assertIn(key, snap)
        self.assertGreater(snap["disk"]["totalGb"], 0)
        self.assertTrue(snap["gpu"] is None or isinstance(snap["gpu"], dict))
        json.dumps(snap)   # serialisable

    def test_missing_root_yields_none_disk_not_a_guess(self):
        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "gone" / "deeper"
        snap = health.local_health(name="A", device_id="d", fingerprint="f", root=missing)
        self.assertIsNone(snap["disk"])


class ProbeTests(unittest.TestCase):
    def setUp(self):
        _Fake.mode = "ok"; _Fake.seen_auth = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Fake)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]
        health._probe_cache.clear()

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(timeout=5)

    def test_online_sends_bearer_and_reports_latency(self):
        r = health.probe(self.url, "good", allow_loopback=True)
        self.assertEqual(r["state"], "online")
        self.assertEqual(r["data"]["name"], "fake")
        self.assertIsInstance(r["latencyMs"], int)
        self.assertEqual(_Fake.seen_auth[-1], "Bearer good")

    def test_loopback_target_refused_by_default(self):
        r = health.probe(self.url, "good")
        self.assertEqual(r["state"], "offline")
        self.assertEqual(_Fake.seen_auth, [], "must not even connect")

    def test_auth_state(self):
        _Fake.mode = "auth"
        self.assertEqual(health.probe(self.url, "bad", allow_loopback=True)["state"], "auth")
        self.assertEqual(health.probe(self.url, "good", allow_loopback=True)["state"], "online")

    def test_redirect_is_not_followed(self):
        _Fake.mode = "redirect"
        r = health.probe(self.url, "", allow_loopback=True)
        self.assertEqual(r["state"], "error")
        self.assertEqual(len(_Fake.seen_auth), 1)

    def test_non_lantern_200_is_an_error(self):
        _Fake.mode = "html"
        self.assertEqual(health.probe(self.url, "", allow_loopback=True)["state"], "error")

    def test_timeout_is_bounded(self):
        _Fake.mode = "slow"
        t = time.monotonic()
        r = health.probe(self.url, "", timeout=0.4, allow_loopback=True)
        self.assertEqual(r["state"], "offline")
        self.assertLess(time.monotonic() - t, 1.5)

    def test_closed_port_is_offline_fast(self):
        t = time.monotonic()
        r = health.probe("http://127.0.0.1:1", "", timeout=1, allow_loopback=True)
        self.assertEqual(r["state"], "offline")
        self.assertLess(time.monotonic() - t, 2)

    def test_probe_all_is_parallel_and_isolated(self):
        _Fake.mode = "slow"
        machines = [{"id": f"m{i}", "url": self.url} for i in range(3)]
        machines.append({"id": "dead", "url": "http://127.0.0.1:1"})
        t = time.monotonic()
        out = health.probe_all(machines, lambda _id: "", timeout=0.5, allow_loopback=True)
        self.assertLess(time.monotonic() - t, 1.6, "3 slow machines must not take 3x")
        self.assertEqual([o["id"] for o in out], ["m0", "m1", "m2", "dead"])
        self.assertTrue(all(o["state"] == "offline" for o in out))

    def test_reg_every_gpu_is_reported_even_by_an_older_build(self):
        """REG-MULTI-GPU: four GPUs used to show as one, without VRAM."""
        _Fake.mode = "old-gpu"
        r = health.probe_cached("g", self.url, "", allow_loopback=True)
        self.assertEqual([g["index"] for g in r["data"]["gpus"]], [0, 1, 2, 3])
        self.assertEqual((r["data"]["gpus"][3]["vramTotalGb"], r["data"]["gpus"][3]["percent"]), (11.0, 5.0))

    def test_access_says_how_the_machine_lets_us_in(self):
        self.assertEqual(health.probe_cached("a", self.url, "", allow_loopback=True)["access"], "trusted")
        self.assertEqual(health.probe_cached("b", self.url, "good", allow_loopback=True)["access"], "paired")
        _Fake.mode = "auth"
        self.assertEqual(health.probe_cached("c", self.url, "", allow_loopback=True)["access"], "none")

    def test_probe_cache_shares_results(self):
        a = health.probe_cached("k", self.url, "good", allow_loopback=True)
        n = len(_Fake.seen_auth)
        b = health.probe_cached("k", self.url, "good", allow_loopback=True)
        self.assertIs(a, b)
        self.assertEqual(len(_Fake.seen_auth), n)


if __name__ == "__main__":
    unittest.main()
