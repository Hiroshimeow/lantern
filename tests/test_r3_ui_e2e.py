"""R3 owner decisions in a real browser: REG-BACK-FIRST, REG-BACK-ONCE, REG-DOT-LAZY,
REG-SNAPSHOT-FILE-DIR, REG-SEARCH-GALLERY, REG-NATIVE-FIND, REG-HUNK-PICKER, REG-HUNK-ANCHORED.

Run in a clean copy: LANTERN_E2E=1 python -m unittest tests.test_r3_ui_e2e -v
Mutations only inside the temp fixture root.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@unittest.skipUnless(os.environ.get("LANTERN_E2E") == "1", "set LANTERN_E2E=1")
class R3UiE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.tmp = tempfile.TemporaryDirectory(prefix="lantern-r3-ui-", ignore_cleanup_errors=True)
        cls.root = Path(cls.tmp.name) / "files"
        (cls.root / "docs").mkdir(parents=True)
        (cls.root / "empty").mkdir()
        for n in "abc":
            (cls.root / "docs" / f"{n}.md").write_text(
                f"# {n}\n\n" + "\n\n".join(f"{n} para {i}" for i in range(40)) + "\n", encoding="utf-8")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0)); cls.port = s.getsockname()[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ, LANTERN_WORK_DIR=str(Path(cls.tmp.name) / "work"))
        env.pop("PYTHONHOME", None); env.pop("PYTHONPATH", None)
        py = ROOT / ".venv" / "Scripts" / "python.exe"
        cls.proc = subprocess.Popen(
            [str(py) if py.exists() else sys.executable, str(ROOT / "main.py"), "--root", str(cls.root),
             "--host", "127.0.0.1", "--port", str(cls.port), "--config", str(Path(cls.tmp.name) / "c.yaml"),
             "--cache-dir", str(Path(cls.tmp.name) / "cache")],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(150):
            try:
                with urllib.request.urlopen(cls.base + "/api/info", timeout=.5):
                    break
            except OSError:
                time.sleep(.1)
        else:
            raise RuntimeError("server did not start")
        cls.play = sync_playwright().start()
        try:
            cls.browser = cls.play.chromium.launch(headless=True, channel=os.environ.get("LANTERN_E2E_CHANNEL", "msedge"))
        except Exception:
            cls.browser = cls.play.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        for fn in (lambda: cls.browser.close(), lambda: cls.play.stop(), lambda: cls.proc.kill(),
                   lambda: cls.tmp.cleanup()):
            try:
                fn()
            except Exception:
                pass

    def page(self, url="/", w=1400, h=900):
        ctx = self.browser.new_context(viewport={"width": w, "height": h})
        self.addCleanup(ctx.close)
        p = ctx.new_page(); p.set_default_timeout(20000)
        p.errors = []
        p.on("pageerror", lambda e: p.errors.append(str(e)))
        p.goto(self.base + url, wait_until="domcontentloaded")
        return p

    def assert_tile_parity(self, page, back_selector, other_selector, width_delta, height_delta):
        # Measure both rendered tiles in the same layout epoch. Offscreen-size
        # placeholders and the natural row can legitimately have different heights.
        # Check every sample, including the first; no retries or relaxed tolerance.
        frames = page.evaluate("""async ([a,b]) => {
            const pair = () => [a,b].map(s => {
                const r = document.querySelector(s).getBoundingClientRect();
                return [r.width,r.height];
            });
            const result = [pair()];
            for (let i=0; i<3; i++) {
                await new Promise(resolve => requestAnimationFrame(resolve));
                result.push(pair());
            }
            return result;
        }""", [back_selector, other_selector])
        for a,b in frames:
            self.assertGreater(min(*a, *b), 0)
            self.assertAlmostEqual(a[0], b[0], delta=width_delta)
            self.assertAlmostEqual(a[1], b[1], delta=height_delta)

    def post(self, route, data):
        req = urllib.request.Request(self.base + route, data=json.dumps(data).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req) as r:
            return json.loads(r.read())

    def test_reg_back_first_tile_same_size_hidden_at_root_and_shown_when_empty(self):
        for w in (1400, 900, 390):
            p = self.page("/docs/", w, 800)
            p.wait_for_selector('#grid .card[data-rel="docs/a.md"]')
            first = p.locator("#grid .card").first
            self.assertTrue(first.evaluate("e => e.classList.contains('special-back')"))
            self.assert_tile_parity(p, "#grid .special-back", '#grid .card[data-rel="docs/a.md"]', 2, 2)
            self.assertEqual(p.locator("#navBackBtn, #paneAHeadBackBtn, #paneABackBtn").count(), 0)
            self.assertEqual(p.locator("#grid .special-back").count(), 1)       # REG-BACK-ONCE
            first.click()
            p.wait_for_function("() => window.currentPath?.() === ''")
            p.wait_for_timeout(300)
            self.assertEqual(p.locator("#grid .special-back").count(), 0)       # hidden at the root
            self.assertEqual(p.url.rstrip("/"), self.base)                      # navigated exactly once
            p.goto(self.base + "/empty/", wait_until="domcontentloaded")
            p.wait_for_selector("#grid .special-back")
            self.assertEqual(p.locator("#grid .special-back").count(), 1)

    def test_reg_dot_red_green_none_and_snapshot_never_overwrites(self):
        folder = self.root / "docs"
        p = self.page("/docs/")
        p.wait_for_selector('#grid .card[data-rel="docs/a.md"]')
        p.wait_for_function("() => document.querySelectorAll('#grid .md-status-dot').length === 3")
        self.assertEqual(p.evaluate("() => [...document.querySelectorAll('#grid .md-status-dot')].map(d => d.className)"),
                         ["md-status-dot md-status-new"] * 3)
        out = self.post("/api/md/cache", {"path": "docs/a.md"})                    # Snapshot on a file -> its folder
        self.assertEqual((out["dir"], out["created"]), ("docs", 3))
        before = (folder / "a.md").read_text(encoding="utf-8")
        (folder / "a.md").write_text(before.replace("a para 3\n", "a para THREE\n"), encoding="utf-8")
        again = self.post("/api/md/cache", {"path": "docs"})
        self.assertEqual((again["created"], again["existing"]), (0, 3))             # baseline kept
        p.reload()
        p.wait_for_function("() => document.querySelectorAll('#grid .md-status-dot').length === 1")
        self.assertEqual(p.evaluate("() => document.querySelector('#grid .md-status-dot').className"),
                         "md-status-dot md-status-diff")
        self.assertEqual(p.locator('#grid .card[data-rel="docs/b.md"] .md-status-dot').count(), 0)
        (folder / "a.md").write_text(before, encoding="utf-8")

    def test_reg_snapshot_menu_item_on_folder_and_file(self):
        p = self.page("/")
        p.wait_for_selector('#grid .card[data-rel="docs"]')
        p.locator('#grid .card[data-rel="docs"]').click(button="right")
        self.assertTrue(p.locator('#ctxMenu [data-act="snapshot"]').is_visible())
        p.locator('#ctxMenu [data-act="snapshot"]').click()
        p.wait_for_function("() => /Snapshot:/.test(document.querySelector('#toast')?.textContent || '')")

    def test_reg_search_gallery_only_and_native_find_untouched(self):
        p = self.page("/")
        p.wait_for_selector('#grid .card[data-rel="docs"]')
        p.mouse.click(700, 600)
        p.keyboard.press("Control+Shift+F")
        p.wait_for_function("() => document.activeElement?.id === 'q'")
        p.keyboard.press("Escape")
        # Ctrl+F and Ctrl+K are never default-prevented anywhere in the gallery.
        p.evaluate("""() => { window.__prevented = []; addEventListener('keydown', e => {
            if ((e.ctrlKey) && ['f','k'].includes(e.key.toLowerCase()) && !e.shiftKey)
              queueMicrotask(() => window.__prevented.push([e.key, e.defaultPrevented])); }, false); }""")
        p.keyboard.press("Control+F"); p.keyboard.press("Control+K")
        p.wait_for_timeout(100)
        self.assertEqual([x[1] for x in p.evaluate("() => window.__prevented")], [False] * 2)
        # Inside a Markdown viewer the shortcut does nothing to the gallery search box.
        p.evaluate("() => LanternPanes.openInPanel('A', 'docs/b.md', {kind:'markdown', mode:'preview'})")
        p.wait_for_selector(".panel-content:not([hidden]) iframe")
        frame = [f for f in p.frames if f != p.main_frame][0]
        frame.locator("body").click()
        p.keyboard.press("Control+Shift+F")
        p.wait_for_timeout(300)
        self.assertNotEqual(p.evaluate("() => document.activeElement?.id"), "q")
        self.assertEqual(p.evaluate("() => document.getElementById('q')?.value || ''"), "")

    def test_reg_hunk_picker_opens_under_the_badge_and_jumps(self):
        (self.root / "docs" / "c.md").write_text(
            "# c\n\n" + "\n\n".join(f"c para {i}" for i in range(40)) + "\n", encoding="utf-8")
        self.post("/api/md/cache", {"path": "docs"})
        p = self.page("/")
        p.wait_for_function("() => Boolean(window.LanternPanes?.openInPanel)")
        p.evaluate("() => LanternPanes.openInPanel('A', 'docs/c.md', {kind:'markdown', mode:'preview'})")
        p.wait_for_selector(".panel-content:not([hidden]) iframe")
        p.wait_for_timeout(2000)
        text = (self.root / "docs" / "c.md").read_text(encoding="utf-8")
        (self.root / "docs" / "c.md").write_text(
            text.replace("c para 2\n", "c para TWO\n").replace("c para 35\n", "c para THIRTYFIVE\n"), encoding="utf-8")
        frame = [f for f in p.frames if f != p.main_frame][0]
        frame.wait_for_selector("#mdDiffHunkPickerBtn")
        badge = frame.locator("#mdDiffHunkPickerBtn")
        self.assertTrue(badge.inner_text().startswith("1/2"))
        badge.click()
        info = frame.evaluate("""() => { const d = document.querySelector('.md-diff-hunk-dropdown');
            const b = document.getElementById('mdDiffHunkPickerBtn').getBoundingClientRect(); const r = d.getBoundingClientRect();
            const o = d.querySelector('.md-diff-hunk-option:nth-child(2)').getBoundingClientRect();
            const hit = document.elementFromPoint(o.left + o.width / 2, o.top + o.height / 2);
            return { body: d.parentElement === document.body, gap: r.top - b.bottom, leftGap: Math.abs(r.left - b.left),
                     hit: !!hit?.closest('.md-diff-hunk-option'), n: d.querySelectorAll('.md-diff-hunk-option').length }; }""")
        self.assertTrue(info["body"] and info["hit"], info)
        self.assertEqual(info["n"], 2)
        self.assertLess(info["gap"], 16); self.assertLess(info["leftGap"], 2)
        frame.locator(".md-diff-hunk-option").nth(1).click()
        self.assertTrue(frame.locator("#mdDiffHunkPickerBtn").inner_text().startswith("2/2"))
        self.assertEqual(frame.locator(".md-diff-hunk-dropdown").count(), 0)
        self.assertEqual(frame.locator("#mdStickyDiffBar button", has_text="Undo All").count(), 0)

    def hunk_click(self, frame, label):
        """Real mouse click on the first pending chunk's button: hover its text, then click the pill."""
        para = frame.locator("[data-diff-hunk-index]").first
        para.evaluate("e => e.scrollIntoView({block: 'center'})")
        para.hover()
        button = frame.locator(".md-hunk-button", has_text=label).first
        button.wait_for(state="visible")
        box = button.bounding_box()
        frame.page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)

    def test_reg_pane_b_back_tile_click_enter_and_alt_left(self):
        p = self.page("/", 1400, 900)
        p.wait_for_selector('#grid .card[data-rel="docs"]')
        p.locator("#splitPaneBtn").click()
        p.wait_for_selector('#splitPaneGrid .split-item[data-rel="docs"]')
        self.assertEqual(p.locator("#splitPaneGrid .split-parent").count(), 0)           # hidden at the root
        p.locator('#splitPaneGrid .split-item[data-rel="docs"]').click()
        p.keyboard.press("Enter")                                                         # Enter opens the folder
        p.wait_for_selector('#splitPaneGrid .split-item[data-rel="docs/a.md"]')
        first = p.locator("#splitPaneGrid > article").first
        self.assertTrue(first.evaluate("e => e.classList.contains('split-parent')"))
        self.assertEqual(p.locator("#splitPaneGrid .split-parent").count(), 1)
        self.assert_tile_parity(p, "#splitPaneGrid .split-parent", '#splitPaneGrid .split-item[data-rel="docs/a.md"]', 3, 3)
        first.focus()
        p.keyboard.press("Enter")                                                         # Enter on the Back tile goes back
        p.wait_for_selector('#splitPaneGrid .split-item[data-rel="docs"]')
        self.assertEqual(p.locator("#splitPaneGrid .split-parent").count(), 0)
        self.assertTrue(p.locator('#grid .card[data-rel="docs"]').is_visible())          # pane A did not move
        p.locator('#splitPaneGrid .split-item[data-rel="docs"]').click()
        p.keyboard.press("Enter")
        p.wait_for_selector('#splitPaneGrid .split-parent')
        p.locator("#splitPaneGrid .split-parent").click()                                 # a real click on the tile
        p.wait_for_selector('#splitPaneGrid .split-item[data-rel="docs"]')
        self.assertEqual(p.locator("#splitPaneGrid .split-parent").count(), 0)
        self.assertEqual(p.locator("#splitPaneBackBtn").count(), 0)

    def test_reg_chunk_buttons_save_and_undo_use_the_one_scoped_save(self):
        text = "# c\n\n" + "\n\n".join(f"c para {i}" for i in range(40)) + "\n"
        folder = self.root / "chunks"; folder.mkdir(exist_ok=True)   # own folder: other tests count docs/ dots
        target = folder / "b.md"
        target.write_text(text, encoding="utf-8")
        self.post("/api/md/cache", {"path": "chunks"})
        p = self.page("/")
        p.wait_for_function("() => Boolean(window.LanternPanes?.openInPanel)")
        p.evaluate("() => LanternPanes.openInPanel('A', 'chunks/b.md', {kind:'markdown', mode:'preview'})")
        p.wait_for_selector(".panel-content:not([hidden]) iframe")
        frame = [f for f in p.frames if f != p.main_frame][0]
        frame.wait_for_selector("article.md-preview")
        p.wait_for_timeout(1500)
        edited = text.replace("c para 2\n", "c para TWO\n").replace("c para 35\n", "c para THIRTYFIVE\n")
        target.write_text(edited, encoding="utf-8")
        frame.wait_for_selector("#mdDiffHunkPickerBtn")
        frame.wait_for_function("() => (document.querySelector('#mdDiffHunkPickerBtn')?.innerText || '').startsWith('1/2')")
        seen = []
        p.on("request", lambda r: seen.append(r.url.split("127.0.0.1:")[1][5:]) if "/api/work/" in r.url and r.method == "POST" else None)
        # Undo the first outside chunk: the file goes back to the accepted text for that chunk only.
        self.hunk_click(frame, "Undo")
        for _ in range(60):                                                                # poll: the save is async
            now = target.read_text(encoding="utf-8")
            if "c para 2\n" in now: break
            p.wait_for_timeout(150)
        self.assertIn("c para 2\n", now); self.assertIn("c para THIRTYFIVE\n", now)
        # Save the other chunk: accepted, the file keeps it.
        frame.wait_for_function("() => (document.querySelector('#mdDiffHunkPickerBtn')?.innerText || '').startsWith('1/1')")   # the undo has settled
        frame.page.wait_for_timeout(600)
        self.hunk_click(frame, "Save")
        frame.wait_for_selector("#mdDiffHunkPickerBtn", state="detached", timeout=8000)
        self.assertIn("c para THIRTYFIVE\n", target.read_text(encoding="utf-8"))
        self.assertTrue(seen and all(u.endswith("/api/work/save") for u in seen), seen)       # only the one save route
        self.assertNotIn("accept-hunk", " ".join(seen))
        frame.wait_for_selector("#mdDiffHunkPickerBtn", state="detached", timeout=8000)



@unittest.skipUnless(os.environ.get("LANTERN_E2E") == "1", "set LANTERN_E2E=1")
class R3MultiRootUiE2E(unittest.TestCase):
    """REG-MULTI-ROOT in the browser: the root page, opening each root, Back to the root page."""

    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.tmp = tempfile.TemporaryDirectory(prefix="lantern-r3-roots-", ignore_cleanup_errors=True)
        base = Path(cls.tmp.name)
        cls.one, cls.two = base / "Downloads", base / "Second Drive"
        (cls.one / "docs").mkdir(parents=True)
        cls.two.mkdir()
        (cls.one / "docs" / "a.md").write_text("# A\n\nalpha\n", encoding="utf-8")
        (cls.two / "b.md").write_text("# B\n\nbeta\n", encoding="utf-8")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0)); cls.port = s.getsockname()[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ, LANTERN_WORK_DIR=str(base / "work"))
        env.pop("PYTHONHOME", None); env.pop("PYTHONPATH", None)
        py = ROOT / ".venv" / "Scripts" / "python.exe"
        cls.proc = subprocess.Popen(
            [str(py) if py.exists() else sys.executable, str(ROOT / "main.py"), "--root", str(cls.one),
             "--root", str(cls.two), "--host", "127.0.0.1", "--port", str(cls.port),
             "--config", str(base / "c.yaml"), "--cache-dir", str(base / "cache")],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(150):
            try:
                with urllib.request.urlopen(cls.base + "/api/info", timeout=.5):
                    break
            except OSError:
                time.sleep(.1)
        else:
            raise RuntimeError("server did not start")
        cls.play = sync_playwright().start()
        try:
            cls.browser = cls.play.chromium.launch(headless=True, channel=os.environ.get("LANTERN_E2E_CHANNEL", "msedge"))
        except Exception:
            cls.browser = cls.play.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        for fn in (lambda: cls.browser.close(), lambda: cls.play.stop(), lambda: cls.proc.kill(),
                   lambda: cls.tmp.cleanup()):
            try:
                fn()
            except Exception:
                pass

    def page(self, url="/", w=1400, h=900):
        ctx = self.browser.new_context(viewport={"width": w, "height": h})
        self.addCleanup(ctx.close)
        p = ctx.new_page(); p.set_default_timeout(20000)
        p.errors = []
        p.on("pageerror", lambda e: p.errors.append(str(e)))
        p.goto(self.base + url, wait_until="domcontentloaded")
        return p

    def test_reg_root_page_shows_one_tile_per_root_each_opens_and_back_returns(self):
        for w in (1400, 900, 390):
            p = self.page("/", w, 800)
            p.wait_for_selector("#grid .card[data-rel]")
            self.assertEqual(p.evaluate("() => [...document.querySelectorAll('#grid .card[data-rel]')].map(c => c.dataset.rel)"),
                             ["Downloads", "Second Drive"])
            self.assertEqual(p.locator("#grid .special-back").count(), 0)                 # no Back on the root page
            p.locator('#grid .card[data-rel="Second Drive"]').dblclick()
            p.wait_for_selector('#grid .card[data-rel="Second Drive/b.md"]')
            self.assertEqual(p.locator("#grid .special-back").count(), 1)
            p.locator("#grid .special-back").click()                                      # Back from a root -> root page
            p.wait_for_selector('#grid .card[data-rel="Downloads"]')
            self.assertEqual(p.locator("#grid .special-back").count(), 0)
            p.locator('#grid .card[data-rel="Downloads"]').dblclick()
            p.wait_for_selector('#grid .card[data-rel="Downloads/docs"]')
            p.locator('#grid .card[data-rel="Downloads/docs"]').dblclick()
            p.wait_for_selector('#grid .card[data-rel="Downloads/docs/a.md"]')
            p.locator("#grid .special-back").click()
            p.wait_for_selector('#grid .card[data-rel="Downloads/docs"]')                 # one step up, not to the root page
            self.assertEqual(p.errors, [])

    def test_reg_markdown_opens_edits_and_saves_in_each_root(self):
        for rel, path in (("Downloads/docs/a.md", self.one / "docs" / "a.md"), ("Second Drive/b.md", self.two / "b.md")):
            p = self.page("/")
            p.wait_for_function("() => Boolean(window.LanternPanes?.openInPanel)")
            p.evaluate("rel => LanternPanes.openInPanel('A', rel, {kind:'markdown', mode:'source'})", rel)
            p.wait_for_selector(".panel-content:not([hidden]) iframe")
            frame = [f for f in p.frames if f != p.main_frame][0]
            frame.wait_for_selector(".cm-content")
            frame.locator(".cm-content").click()
            p.keyboard.press("Control+End")
            p.keyboard.type(f" typed-in-{path.stem}", delay=20)
            deadline = time.time() + 15
            while time.time() < deadline and f"typed-in-{path.stem}" not in path.read_text(encoding="utf-8"):
                time.sleep(.2)
            self.assertIn(f"typed-in-{path.stem}", path.read_text(encoding="utf-8"), rel)   # Lock on: written straight to that root
            self.assertEqual(p.errors, [])

    def test_reg_root_page_is_read_only_in_the_ui(self):
        p = self.page("/")
        p.wait_for_selector("#grid .card[data-rel]")
        code = p.evaluate("""async () => (await fetch('/api/mkdir', {method:'POST', headers:{'Content-Type':'application/json'},
            body: JSON.stringify({path:'', name:'nope'})})).status""")
        self.assertEqual(code, 400)
        self.assertFalse((Path(self.tmp.name) / "nope").exists() or (self.one / "nope").exists())


if __name__ == "__main__":
    unittest.main()
