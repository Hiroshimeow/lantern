"""REG-TEMP-STATUS (Duong 2026-12-18): temperature never disappears.

Pill was display:none at <=900px and temp part omitted when sensor null.
Scripted pass desktop/half/phone with mocked sysstats temp, assert pill
visible inside viewport and text carries degC.
Run: LANTERN_E2E=1 python -m unittest tests.test_temp_status_e2e -v
"""
from __future__ import annotations
import json, os, socket, subprocess, sys, tempfile, time, unittest, urllib.request
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
SYS = {"cpu": {"cores": 8, "loadPercent": 21, "tempC": 67},
       "ram": {"usedGb": 9.0, "totalGb": 32.0, "percent": 28},
       "gpu": {"available": False}, "hasGpu": False, "tempC": 67}

@unittest.skipUnless(os.environ.get("LANTERN_E2E") == "1", "set LANTERN_E2E=1")
class TempStatusE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.tmp = tempfile.TemporaryDirectory(prefix="lantern-temp-", ignore_cleanup_errors=True)
        cls.root = Path(cls.tmp.name) / "files"; cls.root.mkdir()
        (cls.root / "alpha.txt").write_text("alpha\n")
        with socket.socket() as sk:
            sk.bind(("127.0.0.1", 0)); cls.port = sk.getsockname()[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ); env.pop("PYTHONHOME", None); env.pop("PYTHONPATH", None)
        server_py = os.environ.get("LANTERN_SERVER_PYTHON") or (
            str(ROOT / ".venv" / "Scripts" / "python.exe")
            if (ROOT / ".venv" / "Scripts" / "python.exe").exists() else sys.executable)
        cls.proc = subprocess.Popen(
            [server_py, str(ROOT / "main.py"), "--root", str(cls.root),
             "--host", "127.0.0.1", "--port", str(cls.port),
             "--cache-dir", str(Path(cls.tmp.name) / "cache"),
             "--config", str(Path(cls.tmp.name) / "machine.yaml")],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                with urllib.request.urlopen(cls.base + "/api/info", timeout=.5): break
            except OSError: time.sleep(.1)
        else: raise RuntimeError("fixture server did not start")
        cls.play = sync_playwright().start()
        try:
            cls.browser = cls.play.chromium.launch(headless=True, channel=os.environ.get("LANTERN_E2E_CHANNEL", "msedge"))
        except Exception:
            cls.browser = cls.play.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        for fn in (getattr(cls, "browser", None), getattr(cls, "play", None)):
            try: fn.close() if hasattr(fn, "close") else fn.stop()
            except Exception: pass
        cls.proc.kill()
        try: cls.tmp.cleanup()
        except Exception: pass

    def check(self, width, height, label):
        ctx = self.browser.new_context(viewport={"width": width, "height": height})
        self.addCleanup(ctx.close)
        p = ctx.new_page(); p.set_default_timeout(15000)
        p.route("**/api/sysstats", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(SYS)))
        p.goto(self.base + "/", wait_until="domcontentloaded")
        p.wait_for_selector("#sysTelemetryPill", state="visible", timeout=20000)
        p.wait_for_function("document.getElementById('sysTelemetryPill').textContent.includes('67')", timeout=20000)
        geo = p.evaluate("""() => { const el=document.getElementById('sysTelemetryPill');
          const r=el.getBoundingClientRect(); const cs=getComputedStyle(el);
          return {text:el.textContent, display:cs.display, left:r.left, right:r.right,
                  top:r.top, bottom:r.bottom, iw:innerWidth, ih:innerHeight}; }""")
        self.assertIn("67°C", geo["text"], f"{label}: {geo}")
        self.assertNotEqual(geo["display"], "none", f"{label}: {geo}")
        self.assertGreaterEqual(geo["left"], 0, f"{label}: {geo}")
        self.assertLessEqual(geo["right"], geo["iw"] + 1, f"{label}: {geo}")
        self.assertLessEqual(geo["bottom"], geo["ih"] + 1, f"{label}: {geo}")

    def test_temp_visible_desktop_half_phone(self):
        self.check(1600, 950, "desktop")
        self.check(900, 900, "half")
        self.check(390, 844, "phone")

if __name__ == "__main__":
    unittest.main()
