"""REG-LANBOT-PUSH-LAYOUT: Lantern bot push vs Auto hide (Duong 2026-12-18).

Default (Auto hide OFF): clicking the lantern icon pushes/shifts the
Lantern UI aside — app and drawer sit side by side with no overlap.
Only Auto hide mode overlays the drawer on a fullscreen app and
hide/show-collapses it to the edge. Scripted real-user pass on
desktop (1440x900) and phone (390x844 touch).
Run: LANTERN_E2E=1 python -m unittest tests.test_lanbot_push_layout_e2e -v
"""
from __future__ import annotations
import os, socket, subprocess, sys, tempfile, time, unittest, urllib.request
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent

MEASURE = """() => {
  const r = s => { const e = document.querySelector(s);
    if (!e) return null; const b = e.getBoundingClientRect();
    return {left:b.left, right:b.right, top:b.top, bottom:b.bottom,
            width:b.width, height:b.height}; };
  return {inner: innerWidth, innerH: innerHeight,
    app: r('.app.explorer-app'), drawer: r('.lantern-chat-drawer'),
    fab: r('.lantern-chat-fab'),
    body: document.body.className,
    drawerClass: document.querySelector('.lantern-chat-drawer')?.className || '',
    dock: document.body.dataset.chatDock || ''};
}"""


@unittest.skipUnless(os.environ.get("LANTERN_E2E") == "1", "set LANTERN_E2E=1")
class LanbotPushLayoutE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.tmp = tempfile.TemporaryDirectory(prefix="lantern-botpush-", ignore_cleanup_errors=True)
        cls.root = Path(cls.tmp.name) / "files"; cls.root.mkdir()
        for i in range(30):
            (cls.root / f"file-{i:02d}.txt").write_text("x")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0)); cls.port = s.getsockname()[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ); env["LANTERN_WORK_DIR"] = str(Path(cls.tmp.name) / "work")
        env.pop("PYTHONHOME", None); env.pop("PYTHONPATH", None)
        exe = ROOT / ".venv" / "Scripts" / "python.exe"
        cls.proc = subprocess.Popen(
            [str(exe) if exe.exists() else sys.executable, str(ROOT / "main.py"),
             "--root", str(cls.root), "--host", "127.0.0.1", "--port", str(cls.port)],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                with urllib.request.urlopen(cls.base + "/api/info", timeout=.5): break
            except OSError: time.sleep(.1)
        else: raise RuntimeError("server did not start")
        cls.play = sync_playwright().start()
        try:
            cls.browser = cls.play.chromium.launch(headless=True, channel=os.environ.get("LANTERN_E2E_CHANNEL", "msedge"))
        except Exception:
            cls.browser = cls.play.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        try: cls.browser.close()
        except Exception: pass
        try: cls.play.stop()
        except Exception: pass
        cls.proc.kill()
        try: cls.tmp.cleanup()
        except Exception: pass

    def page(self, width, height, mobile=False):
        ctx = self.browser.new_context(viewport={"width": width, "height": height},
                                       is_mobile=mobile, has_touch=mobile)
        self.addCleanup(ctx.close)
        p = ctx.new_page(); p.set_default_timeout(15000)
        p.goto(self.base + "/", wait_until="domcontentloaded")
        p.wait_for_selector('.card[data-rel="file-00.txt"]', timeout=20000)
        p.wait_for_selector(".lantern-chat-fab", timeout=20000)
        return p

    def assert_pushed(self, m, label):
        self.assertIn("lantern-chat-open", m["body"], label)
        self.assertNotIn("lantern-chat-autohide", m["body"], label)
        self.assertGreater(m["drawer"]["width"], 200, label)
        if m["dock"] == "left":
            self.assertGreaterEqual(m["app"]["left"], m["drawer"]["right"] - 1,
                                    f"{label}: app pushed right of drawer, no overlay {m}")
        else:
            self.assertLessEqual(m["app"]["right"], m["drawer"]["left"] + 1,
                                 f"{label}: app pushed left of drawer, no overlay {m}")
        self.assertGreaterEqual(m["app"]["width"], 32, f"{label}: app still visible {m}")
        self.assertLess(m["app"]["width"], m["inner"] - 100,
                        f"{label}: app shrank/shifted aside, not fullscreen {m}")

    def assert_default_open(self, m, label):
        # Owner decision 2026-12-19: on phones (<=480px) the bot is a full-screen
        # chat app (X returns to the Explorer); push-aside would leave ~62px.
        if m["inner"] <= 480:
            self.assertIn("lantern-chat-open", m["body"], label)
            self.assertNotIn("lantern-chat-autohide", m["body"], label)
            self.assertAlmostEqual(m["drawer"]["width"], m["inner"], delta=2, msg=f"{label}: phone bot full width {m}")
            self.assertAlmostEqual(m["drawer"]["left"], 0, delta=2, msg=label)
        else:
            self.assert_pushed(m, label)

    def assert_autohide_overlay(self, m, label):
        self.assertIn("lantern-chat-autohide", m["body"], label)
        self.assertAlmostEqual(m["app"]["width"], m["inner"], delta=2,
                               msg=f"{label}: Auto hide keeps app fullscreen {m}")
        self.assertAlmostEqual(m["app"]["left"], 0, delta=2, msg=label)
        # Drawer overlays the fullscreen app (overlap is the point here).
        self.assertLess(m["drawer"]["left"], m["app"]["right"] - 50, label)
        self.assertNotIn("autohide-collapsed", m["drawerClass"], label)

    def run_mode_flow(self, p, label, tap):
        click = (lambda sel: p.locator(sel).tap()) if tap else (lambda sel: p.locator(sel).click())
        m = p.evaluate(MEASURE)
        self.assertAlmostEqual(m["app"]["width"], m["inner"], delta=2, msg=f"{label} closed fullscreen")
        # 1. Click lantern icon -> push UI aside (Auto hide OFF by default).
        click(".lantern-chat-fab")
        p.wait_for_function("() => document.body.classList.contains('lantern-chat-open')")
        p.wait_for_timeout(400)
        self.assert_default_open(p.evaluate(MEASURE), f"{label} default push")
        # 2. Enable Auto hide -> overlay on fullscreen app.
        click("#lcAutoHideBtn")
        p.wait_for_function("() => document.body.classList.contains('lantern-chat-autohide')")
        p.wait_for_timeout(400)
        self.assert_autohide_overlay(p.evaluate(MEASURE), f"{label} autohide overlay")
        # 3. Tap/click outside drawer -> hide (collapse to edge).
        if tap:
            p.touchscreen.tap(18, 60)
        else:
            p.mouse.click(30, 860)
        p.wait_for_function(
            "() => document.querySelector('.lantern-chat-drawer')"
            ".classList.contains('autohide-collapsed')", timeout=5000)
        p.wait_for_timeout(400)
        m = p.evaluate(MEASURE)
        self.assertTrue(m["drawer"]["left"] >= m["inner"] - 4 or m["drawer"]["right"] <= 4,
                        f"{label}: Auto hide drawer hidden at edge {m}")
        self.assertAlmostEqual(m["app"]["width"], m["inner"], delta=2,
                               msg=f"{label}: app fullscreen while hidden")
        # 4. Show again via lantern icon (hover desktop / tap phone).
        fab = p.locator(".lantern-chat-fab").bounding_box()
        self.assertIsNotNone(fab, f"{label}: fab visible while autohide-collapsed")
        if tap:
            p.touchscreen.tap(fab["x"] + fab["width"] / 2, fab["y"] + fab["height"] / 2)
        else:
            p.mouse.move(fab["x"] + fab["width"] / 2, fab["y"] + fab["height"] / 2)
        p.wait_for_function(
            "() => !document.querySelector('.lantern-chat-drawer')"
            ".classList.contains('autohide-collapsed')", timeout=5000)
        p.wait_for_timeout(400)
        self.assert_autohide_overlay(p.evaluate(MEASURE), f"{label} autohide reshown")
        # 5. Disable Auto hide -> back to push layout, never overlay.
        click("#lcAutoHideBtn")
        p.wait_for_function("() => !document.body.classList.contains('lantern-chat-autohide')")
        p.wait_for_timeout(400)
        self.assert_default_open(p.evaluate(MEASURE), f"{label} back to push")
        # 6. Close -> app fullscreen again.
        click("#lcCloseBtn")
        p.wait_for_function("() => !document.body.classList.contains('lantern-chat-open')")
        p.wait_for_timeout(400)
        m = p.evaluate(MEASURE)
        self.assertAlmostEqual(m["app"]["width"], m["inner"], delta=2,
                               msg=f"{label}: closed app fullscreen {m}")
        self.assertAlmostEqual(m["app"]["left"], 0, delta=2, msg=label)

    def test_reg_lanbot_push_desktop(self):
        p = self.page(1440, 900)
        self.run_mode_flow(p, "desktop", tap=False)
        # Dock-left push: app shifts right, drawer on the left, no overlay.
        p.locator(".lantern-chat-fab").click()
        p.wait_for_function("() => document.body.classList.contains('lantern-chat-open')")
        p.locator("#lcDockBtn").click()
        p.wait_for_function("() => document.body.dataset.chatDock === 'left'")
        p.wait_for_timeout(400)
        self.assert_pushed(p.evaluate(MEASURE), "desktop dock-left push")

    def test_reg_lanbot_push_phone(self):
        p = self.page(390, 844, mobile=True)
        self.run_mode_flow(p, "phone", tap=True)


if __name__ == "__main__":
    unittest.main()
