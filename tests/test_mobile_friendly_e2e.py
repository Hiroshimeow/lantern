"""REG-MOBILE-FRIENDLY: scripted phone real-user pass (390x844 touch).

Duong 2026-12-17: mobile UI unfriendly. Asserts view/sort/terminal are
reachable on phone, primary targets >=44px, no horizontal overflow,
search + markdown Lock reachable, FAB safe-area offset. Icon size and
Grid-vs-Large semantics deliberately not asserted/changed here.
Run: LANTERN_E2E=1 python -m unittest tests.test_mobile_friendly_e2e -v
"""
from __future__ import annotations
import os, socket, subprocess, sys, tempfile, time, unittest, urllib.request
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent

@unittest.skipUnless(os.environ.get("LANTERN_E2E") == "1", "set LANTERN_E2E=1")
class MobileFriendlyE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.tmp = tempfile.TemporaryDirectory(prefix="lantern-mobile-", ignore_cleanup_errors=True)
        cls.root = Path(cls.tmp.name) / "files"; cls.root.mkdir()
        (cls.root / "doc.md").write_text("# Doc\n\nhello mobile\n\n" + "para\n\n" * 30)
        for i in range(40):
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

    def phone(self):
        ctx = self.browser.new_context(viewport={"width": 390, "height": 844},
                                       is_mobile=True, has_touch=True)
        self.addCleanup(ctx.close)
        p = ctx.new_page(); p.set_default_timeout(15000)
        p.goto(self.base + "/", wait_until="domcontentloaded")
        p.wait_for_selector('.card[data-rel="doc.md"]', timeout=20000)
        return p

    def test_reg_mobile_friendly(self):
        p = self.phone()
        m = p.evaluate("""() => {
          const vis = e => { const r=e.getBoundingClientRect(), s=getComputedStyle(e);
            return r.width>0 && r.height>0 && s.display!=='none' && s.visibility!=='hidden'; };
          const q = s => document.querySelector(s);
          const h = s => { const e=q(s); return e && vis(e) ? e.getBoundingClientRect().height : 0; };
          return {docW: document.documentElement.scrollWidth, inner: innerWidth,
            viewToggle: !!q('.view-toggle') && vis(q('.view-toggle')),
            sort: h('#sortSelect'), refresh: h('#refreshBtn'), previewPane: h('#previewPaneBtn'),
            terminal: h('.terminal-btn'),
            viewBtn: h('#subToolbar .view-toggle button'),
            tabSelect: h('#explorerTabSelect'),
            gridPadBottom: parseFloat(getComputedStyle(q('#grid')).paddingBottom)};
        }""")
        self.assertLessEqual(m["docW"], m["inner"] + 1, "no horizontal overflow")
        self.assertTrue(m["viewToggle"], "view switch reachable on phone")
        # Owner decision 2026-12-19: Preview/Refresh/Sort moved into the Options menu on phones.
        for k in ("sort", "refresh", "previewPane"):
            self.assertEqual(m[k], 0, f"{k} is in the Options menu on phone, not the toolbar")
        for k in ("terminal", "viewBtn", "tabSelect"):
            self.assertGreaterEqual(m[k], 44, f"{k} touch target >=44px, got {m[k]}")
        self.assertGreaterEqual(m["gridPadBottom"], 80, "FAB clearance at grid bottom")
        p.locator("#optionsBtn").tap()
        for sel in ("#optSortSelect", "#optionsRefreshBtn"):
            box = p.locator(sel).bounding_box()
            self.assertTrue(box and box["height"] >= 44, f"{sel} reachable in Options with a 44px target: {box}")
        p.locator("#optionsBtn").tap()
        # Owner 2026-12-19: Details, Medium icons and Large icons, like Windows; no Gallery button.
        views = p.locator('#subToolbar .view-toggle button').evaluate_all(
            "(els) => els.map(e => e.dataset.view)")
        self.assertEqual(views, ["details", "grid", "large"], f"REG-VIEW-THREE {views}")
        self.assertEqual(p.locator(".mode-toggle").count(), 0)
        # Real taps: switch to Details and back to Grid.
        p.locator('#subToolbar .view-toggle button[data-view="details"]').tap()
        p.wait_for_function("() => document.querySelector('#grid').classList.contains('view-details')")
        p.locator('#subToolbar .view-toggle button[data-view="grid"]').tap()
        p.wait_for_function("() => !document.querySelector('#grid').classList.contains('view-details')")
        # Search mode on phone.
        p.locator("#mobileSearchBtn").tap()
        p.locator("#mobileQ").fill("file-1")
        p.wait_for_timeout(700)
        self.assertGreaterEqual(p.evaluate("() => parseFloat(getComputedStyle(document.querySelector('#mobileQ')).fontSize)"), 16)
        p.keyboard.press("Escape"); p.wait_for_timeout(400)
        p.locator("#mobileSearchBtn").tap(); p.locator("#mobileSearchBar .btn").tap(); p.wait_for_timeout(400)
        p.wait_for_selector('.card[data-rel="doc.md"] .card-main', state="visible", timeout=10000)
        p = self.phone()
        # Markdown: Lock reachable by scrolling shared toolbar.
        p.locator('.card[data-rel="doc.md"] .card-main').dblclick()
        p.wait_for_selector("#panelSharedToolbar .md-lock-btn", timeout=20000)
        lock = p.locator("#panelSharedToolbar .md-lock-btn").first
        lock.scroll_into_view_if_needed()
        box = lock.bounding_box()
        self.assertIsNotNone(box)
        self.assertGreaterEqual(box["height"], 44)
        self.assertLessEqual(box["x"] + box["width"], 391, "Lock fully on screen after scroll")

if __name__ == "__main__":
    unittest.main()
