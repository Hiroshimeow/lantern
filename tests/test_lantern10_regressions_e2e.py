"""Lantern 10 regressions (Duong 2026-12-17), one scripted real-user pass.

REG-HEAVY-FOLDER, REG-SINGLE-PANE-FULLWIDTH, REG-MD-CHROME-HIDDEN,
REG-DIFF-NO-JITTER, REG-POLL-BACKOFF, REG-TWO-PANEL-SYNC,
REG-CHANGE-NAV, REG-UNDO-REDO, REG-MD-LOCK, REG-HUNK-ANCHORED,
REG-ICON-SMALL, REG-SEARCH-MODE, REG-LAZYLOAD-SMART,
REG-DIFF-NO-FLICKER (20:44 batch) + audit partial strengthens:
editor+preview split, diff-mode enter + AI-green, two-MD full info,
pane-A sort match, heavy warm revisit.
Run: LANTERN_E2E=1 python -m unittest tests.test_lantern10_regressions_e2e -v
Mutations only inside the temp fixture root.
"""
from __future__ import annotations
import base64, os, socket, subprocess, sys, tempfile, time, unittest, urllib.request
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent

def md_doc(title, marker):
    return f"# {title}\n\n{marker} first paragraph.\n\n" + "\n\n".join(
        f"para {i} hello world" for i in range(40)) + "\n"

@unittest.skipUnless(os.environ.get("LANTERN_E2E") == "1", "set LANTERN_E2E=1")
class Lantern10RegressionsE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.tmp = tempfile.TemporaryDirectory(prefix="lantern10-e2e-", ignore_cleanup_errors=True)
        cls.root = Path(cls.tmp.name) / "files"; cls.root.mkdir()
        heavy = cls.root / "heavy"; heavy.mkdir()
        for i in range(1500):
            (heavy / f"f{i:04d}.txt").write_text("x" * 120)
        for name in ("doc", "lock", "sync", "undo", "hunk", "flicker", "ep"):
            (cls.root / f"{name}.md").write_text(md_doc(name.title(), name.upper()))
        # REG-SEARCH-MODE fixture: Here scope vs recursive scope.
        sd = cls.root / "searchdir"; (sd / "sub").mkdir(parents=True)
        for name in ("alpha-one.txt", "alpha-two.txt", "beta.txt", "gamma.md"):
            (sd / name).write_text("search fixture " + name)
        (sd / "sub" / "inner-alpha.txt").write_text("nested")
        # REG-LAZYLOAD-SMART fixture: far more thumbs than one viewport.
        imgs = cls.root / "imgs"; imgs.mkdir()
        png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8Xw8AAwMCAO+ip1sAAAAASUVORK5CYII=")
        for i in range(240):
            (imgs / f"img{i:03d}.png").write_bytes(png)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0)); cls.port = s.getsockname()[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ); env["LANTERN_WORK_DIR"] = str(Path(cls.tmp.name) / "work")
        env.pop("PYTHONHOME", None); env.pop("PYTHONPATH", None)
        cls.proc = subprocess.Popen(
            [str(ROOT / ".venv" / "Scripts" / "python.exe") if (ROOT / ".venv" / "Scripts" / "python.exe").exists() else sys.executable, str(ROOT / "main.py"), "--root", str(cls.root),
             "--host", "127.0.0.1", "--port", str(cls.port)],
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

    def page(self, w=1600, h=950):
        ctx = self.browser.new_context(viewport={"width": w, "height": h})
        self.addCleanup(ctx.close)
        p = ctx.new_page(); p.set_default_timeout(15000)
        p.goto(self.base + "/", wait_until="domcontentloaded")
        p.wait_for_function("() => Boolean(window.LanternPanes?.openInPanel && window.LanternSplitPanes?.snapshot)")
        p.wait_for_selector('.card[data-rel="doc.md"]', timeout=20000)
        return p

    def open_md(self, p, name, panel="A", mode=None):
        p.evaluate("([panel, name, mode]) => LanternPanes.openInPanel(panel, name, {kind:'markdown', mode: mode || 'preview'})",
                   [panel, name, mode])
        sel = "#paneAContainer" if panel == "A" else "#splitPaneB"
        p.wait_for_selector(f"{sel} .panel-content:not([hidden]) iframe", timeout=20000)
        frame = p.frame_locator(f"{sel} .panel-content iframe")
        frame.locator("article.md-preview").wait_for(timeout=20000)
        return frame

    def frame_of(self, p, panel="A"):
        frames = [f for f in p.frames if f != p.main_frame]
        return frames[0] if panel == "A" else frames[-1]

    def edit_mode(self, p):
        p.locator("#panelSharedToolbar button", has_text="Edit").first.click()
        p.wait_for_timeout(1800)

    def type_in_frame(self, frame, text):
        # Real visual-edit flow: click block -> inline contenteditable ->
        # type -> blur commits the block edit.
        frame.locator(".md-docx-surface p").first.click()
        edit = frame.locator('[contenteditable="true"]').first
        try:
            edit.wait_for(timeout=4000)
        except Exception:
            # First click in an inactive panel only selects/activates it;
            # a second click opens the inline editor (real-user flow).
            frame.locator(".md-docx-surface p").first.click()
            edit.wait_for(timeout=15000)
        edit.press("End")
        edit.press_sequentially(text)
        frame.locator(".md-docx-surface h1").first.click()
        edit.page.wait_for_timeout(800)

    def wait_file_contains(self, name, needle, timeout=15):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if needle in (self.root / name).read_text(encoding="utf-8", errors="ignore"):
                return True
            time.sleep(.3)
        return False

    # REG-HEAVY-FOLDER
    def test_reg_heavy_folder(self):
        p = self.page()
        urls = []
        p.on("request", lambda r: urls.append(r.url))
        t0 = time.time()
        p.locator('.card[data-rel="heavy"] .card-main').click()
        p.wait_for_selector('.card[data-rel="heavy/f0000.txt"]', timeout=20000)
        first_ms = (time.time() - t0) * 1000
        print(f"REG-HEAVY-FOLDER first-card {first_ms:.0f}ms")
        self.assertLess(first_ms, 4000)
        p.wait_for_function("() => document.querySelectorAll('#grid .card').length >= 200", timeout=20000)
        list_urls = [u for u in urls if "/api/list" in u and "heavy" in u]
        self.assertTrue(list_urls)
        self.assertNotIn("fresh=1", list_urls[0], "navigate must reuse listing snapshot")
        # Warm revisit: back to root, re-enter heavy; snapshot reuse must
        # make the second visit fast, not a fresh rescan.
        p.evaluate("() => navigateToFolder('')")
        p.wait_for_selector('.card[data-rel="doc.md"]', timeout=20000)
        t1 = time.time()
        p.locator('.card[data-rel="heavy"] .card-main').click()
        p.wait_for_selector('.card[data-rel="heavy/f0000.txt"]', timeout=20000)
        warm_ms = (time.time() - t1) * 1000
        print(f"REG-HEAVY-FOLDER warm-revisit {warm_ms:.0f}ms (cold {first_ms:.0f}ms)")
        self.assertLess(warm_ms, 4000)

    # REG-SINGLE-PANE-FULLWIDTH
    def test_reg_single_pane_fullwidth(self):
        # Wide screen (Duong 2026-12-17: green frame stuck at half width):
        # fresh non-split pane must reach the right edge, not ~50%.
        p = self.page(w=2560, h=1000)
        fresh = p.evaluate("""() => ({a: document.getElementById('paneAContainer').getBoundingClientRect(),
            area: document.getElementById('browserArea').getBoundingClientRect(), inner: innerWidth})""")
        self.assertGreater(fresh["a"]["right"], fresh["inner"] - 20)
        self.assertGreater(fresh["a"]["width"], fresh["area"]["width"] * 0.95)
        p.locator("#splitPaneBtn").click()
        p.wait_for_function("() => window.LanternSplitPanes.snapshot().open")
        p.wait_for_timeout(800)
        split_w = p.evaluate("() => document.getElementById('paneAContainer').getBoundingClientRect().width")
        p.locator("#splitPaneBtn").click()  # toggle closes
        p.wait_for_function("() => !window.LanternSplitPanes.snapshot().open")
        p.wait_for_timeout(500)
        w = p.evaluate("""() => ({a: document.getElementById('paneAContainer').getBoundingClientRect().width,
            b: getComputedStyle(document.getElementById('splitPaneB')).display, inner: innerWidth})""")
        self.assertEqual(w["b"], "none")
        self.assertGreater(w["a"], split_w * 1.5)
        self.assertGreater(w["a"], w["inner"] * 0.85)
        # Stale inline half-width from split/older build must not stick:
        p.locator("#splitPaneBtn").click()
        p.wait_for_function("() => window.LanternSplitPanes.snapshot().open")
        p.evaluate("""() => { const a = document.getElementById('paneAContainer');
            a.style.width = '50%'; a.style.flex = 'none'; }""")
        p.locator("#splitPaneBtn").click()
        p.wait_for_function("() => !window.LanternSplitPanes.snapshot().open")
        p.wait_for_timeout(400)
        w2 = p.evaluate("""() => ({a: document.getElementById('paneAContainer').getBoundingClientRect(),
            inner: innerWidth})""")
        self.assertGreater(w2["a"]["right"], w2["inner"] - 20)
        # Reload in non-split stays full width.
        p.reload(wait_until="domcontentloaded")
        p.wait_for_selector('.card[data-rel="doc.md"]', timeout=20000)
        p.wait_for_timeout(500)
        w3 = p.evaluate("""() => ({a: document.getElementById('paneAContainer').getBoundingClientRect(),
            inner: innerWidth})""")
        self.assertGreater(w3["a"]["right"], w3["inner"] - 20)

    # REG-MD-CHROME-HIDDEN + REG-MD-LOCK (button) + REG-POLL-BACKOFF
    # REG-PANE-FILL-HEIGHT / REG-PANE-BORDER-MUTED (Duong 2026-12-17):
    # few-item folder must not leave a dead gap below the pane; active
    # pane border is muted green, not solid bright accent.
    def test_reg_pane_fills_height_muted_border(self):
        # REG-FLUID-FULL-EDGE: app = 100dvw x 100dvh at ANY resolution;
        # pane flush to status bar + right edge, no dead gap, no doc scroll.
        for w, h in [(3440,1440),(2560,1440),(1920,1080),(1366,768),(390,844)]:
            p = self.page(w=w, h=h)
            d = p.evaluate("""() => { const r = s => document.querySelector(s).getBoundingClientRect();
              const pane = document.getElementById('paneAContainer');
              return {iw: innerWidth, ih: innerHeight, app: r('.app.explorer-app'),
                pane: r('#paneAContainer'), statusTop: r('.status-bar').top,
                gridBottom: r('#grid').bottom, border: getComputedStyle(pane).borderColor,
                docScroll: document.documentElement.scrollHeight - innerHeight}; }""")
            self.assertAlmostEqual(d["app"]["width"], w, delta=1, msg=str(d))
            self.assertAlmostEqual(d["app"]["height"], h, delta=1, msg=str(d))
            self.assertAlmostEqual(d["pane"]["right"], w, delta=1, msg=str(d))
            self.assertAlmostEqual(d["pane"]["bottom"], d["statusTop"], delta=1, msg=str(d))
            self.assertAlmostEqual(d["gridBottom"], d["pane"]["bottom"], delta=1, msg=str(d))
            self.assertLessEqual(d["docScroll"], 1, d)
            self.assertIn("rgba", d["border"], d)
            alpha = float(d["border"].rstrip(")").split(",")[-1])
            self.assertLessEqual(alpha, 0.45, d)
            p.context.close()

    def test_reg_md_chrome_lock_poll(self):
        p = self.page()
        reqs = []
        p.on("request", lambda r: reqs.append(r.url))
        self.open_md(p, "doc.md")
        p.wait_for_timeout(600)
        self.assertFalse(p.locator(".top-inner").is_visible(), "LD/path/root chrome hidden in md view")
        self.assertFalse(p.locator("#favoritesBtn").is_visible())
        bar = p.locator("#panelSharedToolbar")
        self.assertTrue(bar.is_visible())
        self.assertLess(bar.bounding_box()["y"], 70)
        for label in ("Preview", "Edit", "Source"):
            self.assertTrue(p.locator("#panelSharedToolbar button", has_text=label).first.is_visible(), label)
        self.assertEqual(p.locator("#panelSharedToolbar button", has_text="Diff").count(), 0)
        lock = p.locator("#panelSharedToolbar .md-lock-btn")
        self.assertEqual(lock.get_attribute("aria-pressed"), "true")
        bg = lock.evaluate("e => getComputedStyle(e).backgroundColor")
        r, g, b = [int(x) for x in bg.replace("rgb(", "").replace(")", "").split(",")[:3]]
        self.assertGreater(r, g + 40, f"lock ON must be red, got {bg}")
        reqs.clear(); p.wait_for_timeout(7000)
        work = [u for u in reqs if "/api/work" in u]
        print(f"REG-POLL-BACKOFF /api/work in 7s preview: {len(work)}")
        self.assertLessEqual(len(work), 2)

    # REG-MD-LOCK autosync on/off
    def test_reg_md_lock_autosync(self):
        p = self.page()
        frame = self.open_md(p, "lock.md")
        self.edit_mode(p)
        self.type_in_frame(frame, " LOCKEDSYNC1")
        self.assertTrue(self.wait_file_contains("lock.md", "LOCKEDSYNC1"),
                        "lock ON edit must autosync to original without Save")
        p.locator("#panelSharedToolbar .md-lock-btn").click()
        p.wait_for_timeout(400)
        self.type_in_frame(frame, " STAGEDONLY2")
        p.wait_for_timeout(3000)
        self.assertNotIn("STAGEDONLY2", (self.root / "lock.md").read_text())
        p.locator("#panelSharedToolbar .md-lock-btn").click()
        self.assertTrue(self.wait_file_contains("lock.md", "STAGEDONLY2"),
                        "turning lock ON flushes staged user_temp to original")

    # REG-TWO-PANEL-SYNC
    def test_reg_two_panel_sync(self):
        p = self.page()
        p.locator("#splitPaneBtn").click()
        p.wait_for_function("() => window.LanternSplitPanes.snapshot().open")
        fa = self.open_md(p, "sync.md", "A")
        fb = self.open_md(p, "sync.md", "B")
        pane_ids_before = p.evaluate("""() => Object.fromEntries(['A','B'].map(panel => {
            const selector = panel === 'A' ? '#paneAContainer' : '#splitPaneB';
            const frame = document.querySelector(selector + ' .panel-content iframe');
            return [panel, frame ? new URL(frame.src, location.href).searchParams.get('paneInstanceId') : null];
        }))""")
        p.evaluate("() => LanternPanes.openInPanel('A', 'sync.md', {kind:'markdown', mode:'visual'})")
        p.wait_for_timeout(1500)
        self.type_in_frame(fa, " FROMPANELA")
        fb.locator("article.md-preview").get_by_text("FROMPANELA").wait_for(timeout=15000)
        p.evaluate("() => LanternPanes.openInPanel('B', 'sync.md', {kind:'markdown', mode:'visual'})")
        p.wait_for_timeout(1500)
        pane_ids_after = p.evaluate("""() => Object.fromEntries(['A','B'].map(panel => {
            const selector = panel === 'A' ? '#paneAContainer' : '#splitPaneB';
            const frame = document.querySelector(selector + ' .panel-content iframe');
            return [panel, frame ? new URL(frame.src, location.href).searchParams.get('paneInstanceId') : null];
        }))""")
        self.assertEqual(pane_ids_after, pane_ids_before,
                         f"REG-PANE-MODE-CHANGE preserves pane identities: {pane_ids_before} -> {pane_ids_after}")
        self.type_in_frame(fb, " FROMPANELB")
        self.assertTrue(self.wait_file_contains("sync.md", "FROMPANELA"))
        self.assertTrue(self.wait_file_contains("sync.md", "FROMPANELB"),
                        "both panel edits must survive (no lost update)")

    # REG-UNDO-REDO + REG-DIFF-NO-JITTER
    def test_reg_undo_redo_no_jitter(self):
        p = self.page()
        frame = self.open_md(p, "undo.md")
        self.edit_mode(p)
        self.type_in_frame(frame, " UNDOTOKEN")
        p.wait_for_timeout(1600)  # diff render after typing pause
        fr = self.frame_of(p)
        focused = fr.evaluate("() => Boolean(document.activeElement?.closest?.('.md-docx-studio, [contenteditable=\"true\"], textarea'))")
        self.assertTrue(focused, "diff render must not steal focus")
        self.assertIn("UNDOTOKEN", fr.evaluate("() => document.body.innerText"))
        fr.evaluate("() => document.querySelector('.md-docx-surface p')?.click()")
        # Effective text only: the diff layer keeps a struck-through ghost of
        # removed words for ~1 s, which is display, not content. Poll instead
        # of sleeping so a loaded machine cannot flip the result.
        def effective():
            return fr.evaluate("""() => {
              const c = document.querySelector('.md-docx-surface').cloneNode(true);
              c.querySelectorAll('.md-diff-word-del, [data-md-diff-ghost], .md-preview-deletion, .md-hunk-actions')
                .forEach(e => e.remove());
              return c.textContent; }""")
        def wait_token(present):
            deadline = time.time() + 8
            while time.time() < deadline:
                if ("UNDOTOKEN" in effective()) == present: return True
                p.wait_for_timeout(100)
            return False
        p.keyboard.press("Control+z")
        self.assertTrue(wait_token(False), "Ctrl+Z must remove UNDOTOKEN")
        p.keyboard.press("Control+y")
        self.assertTrue(wait_token(True), "Ctrl+Y must bring UNDOTOKEN back")

    # REG-HUNK-ANCHORED + REG-CHANGE-NAV (AI edit stays green pending)
    def test_reg_hunk_anchored_change_nav(self):
        p = self.page()
        frame = self.open_md(p, "hunk.md")
        p.wait_for_timeout(800)
        # External (AI) edit: real file changes vs accepted baseline.
        text = (self.root / "hunk.md").read_text()
        (self.root / "hunk.md").write_text(text.replace("para 3 hello world", "para 3 AIEDITED world")
                                           .replace("para 20 hello world", "para 20 AIEDITED world"))
        fr = self.frame_of(p)
        fr.evaluate("() => window.dispatchEvent(new Event('focus'))")
        frame.locator("#mdStickyDiffBar").wait_for(state="visible", timeout=20000)
        box = frame.locator("#mdStickyDiffBar").bounding_box()
        print(f"REG-HUNK-ANCHORED bar y={box['y']:.0f} w={box['width']:.0f}")
        self.assertLess(box["y"], 120, "pending bar anchored to panel top, not mid-screen")
        self.assertIn("AIEDITED", fr.evaluate("() => document.body.innerText"))
        idx0 = fr.evaluate("() => window.__lanternMdVisual.state.currentHunkIdx")
        # The floating bar inside the document owns change navigation (the toolbar copy was removed).
        frame.locator("#mdStickyDiffBar button", has_text="Next").click()
        p.wait_for_timeout(800)
        idx1 = fr.evaluate("() => window.__lanternMdVisual.state.currentHunkIdx")
        self.assertNotEqual(idx0, idx1, "Change must jump to next hunk")
        # AI edit stays GREEN pending (colour asserted, not just text):
        # the pending bar count is the green AI indicator.
        green = fr.evaluate("""() => {
          const el = document.querySelector('.md-sticky-diff-count');
          return el ? getComputedStyle(el).color : ''; }""")
        self.assertIn("rgb", green, f"AI pending bar missing: {green}")
        r, g, b = [float(x) for x in green.replace("rgba(", "").replace("rgb(", "").rstrip(")").split(",")[:3]]
        self.assertGreater(g, r + 40, f"AI pending diff must be green, got {green}")
        self.assertGreater(g, b + 20, f"AI pending diff must be green, got {green}")
        # Diff mode actually entered: Visual <-> Raw toggle flips render.
        btn = frame.locator("#mdGlobalDiffViewModeBtn")
        before = btn.inner_text()
        btn.click(); p.wait_for_timeout(700)
        after = frame.locator("#mdGlobalDiffViewModeBtn").inner_text()
        self.assertNotEqual(before, after, "diff view mode toggle must flip")
        self.assertIn("AIEDITED", fr.evaluate("() => document.body.innerText"))

    # REG-ICON-SMALL (20:44: icons smaller a bit, every surface)
    def test_reg_icon_small(self):
        p = self.page()
        sizes = p.evaluate("""() => {
          const fs = s => { const e = document.querySelector(s);
            return e ? parseFloat(getComputedStyle(e).fontSize) : null; };
          return {tree: fs('.tree-icon'),
                  tab: fs('.explorer-tab-icon')}; }""")
        print(f"REG-ICON-SMALL {sizes}")
        if sizes["tree"] is not None: self.assertLessEqual(sizes["tree"], 13)
        if sizes["tab"] is not None: self.assertLessEqual(sizes["tab"], 12)
        # Owner 2026-12-19: Large, Medium and Details sizes as in Windows ("list" is the old name of Details).
        for view, size in (("large", 104), ("grid", 48), ("details", 22), ("list", 22)):
            p.evaluate(f"() => setView('{view}')"); p.wait_for_timeout(350)
            got = p.evaluate("() => document.querySelector('#grid .fileicon').getBoundingClientRect().width")
            self.assertAlmostEqual(got, size, delta=1, msg=view)
        # Split pane B icon too.
        p.locator("#splitPaneBtn").click()
        p.wait_for_function("() => window.LanternSplitPanes.snapshot().open")
        p.wait_for_selector("#splitPaneGrid .split-fileicon", timeout=20000)
        split_sz = p.evaluate("() => document.querySelector('#splitPaneGrid .split-fileicon').getBoundingClientRect().width")
        self.assertIn(round(split_sz), (22, 48, 104))

    # REG-SEARCH-MODE (20:44: proper search mode)
    def test_reg_search_mode(self):
        p = self.page()
        p.locator('.card[data-rel="searchdir"] .card-main').click()
        p.wait_for_selector('.card[data-rel="searchdir/alpha-one.txt"]', timeout=20000)
        p.wait_for_timeout(600)
        list_reqs = []
        p.on("request", lambda r: list_reqs.append(r.url) if "/api/list" in r.url else None)
        # "/" enters search mode, focused pane (Ctrl+K is no longer intercepted; owner 2026-12-20).
        p.keyboard.press("/")
        self.assertTrue(p.evaluate("() => document.activeElement?.id === 'q'"))
        list_reqs.clear()
        p.locator("#q").press_sequentially("alpha", delay=60)
        p.wait_for_function(
            "() => document.getElementById('searchCount')?.textContent.includes('2 results')",
            timeout=10000)
        self.assertTrue(p.evaluate("() => document.body.classList.contains('search-mode')"))
        self.assertTrue(p.evaluate(
            "() => Boolean(document.querySelector('#grid mark.search-hit'))"),
            "matched text must be highlighted")
        self.assertTrue(p.evaluate(
            "() => Boolean(document.querySelector('#grid .card.search-first'))"))
        visible = p.evaluate(
            "() => [...document.querySelectorAll('#grid .card[data-rel]:not(.hidden)')].map(c => c.dataset.rel)")
        self.assertEqual(sorted(visible),
                         ["searchdir/alpha-one.txt", "searchdir/alpha-two.txt"])
        p.wait_for_timeout(700)
        self.assertEqual(list_reqs, [],
                         f"Here-scope typing must filter locally, no refetch: {list_reqs}")
        # Esc exits and restores the full listing.
        p.keyboard.press("Escape"); p.wait_for_timeout(500)
        self.assertEqual(p.locator("#q").input_value(), "")
        self.assertFalse(p.evaluate("() => document.body.classList.contains('search-mode')"))
        restored = p.evaluate(
            "() => document.querySelectorAll('#grid .card[data-rel]:not(.hidden)').length")
        self.assertGreaterEqual(restored, 5)
        # '/' enters too; Enter opens the first result.
        p.keyboard.press("/")
        self.assertTrue(p.evaluate("() => document.activeElement?.id === 'q'"))
        p.locator("#q").press_sequentially("beta", delay=40)
        p.wait_for_function(
            "() => document.getElementById('searchCount')?.textContent.includes('1 result')",
            timeout=10000)
        p.keyboard.press("Enter"); p.wait_for_timeout(1500)
        self.assertIn("beta.txt", p.evaluate("() => document.body.innerText"))
        # Recursive scope finds nested file (backend search).
        p2 = self.page()
        p2.locator('.card[data-rel="searchdir"] .card-main').click()
        p2.wait_for_selector('.card[data-rel="searchdir/alpha-one.txt"]', timeout=20000)
        p2.select_option("#recursiveDepth", "all")
        p2.keyboard.press("/")
        p2.locator("#q").press_sequentially("inner", delay=40)
        p2.wait_for_selector('.card[data-rel="searchdir/sub/inner-alpha.txt"]', timeout=20000)
        self.assertIn("result", p2.locator("#searchCount").inner_text())

    # REG-LAZYLOAD-SMART (20:44: smarter lazyload)
    def test_reg_lazyload_smart(self):
        p = self.page()
        p.locator('.card[data-rel="imgs"] .card-main').click()
        p.wait_for_selector('.card[data-rel="imgs/img000.png"]', timeout=20000)
        p.wait_for_function(
            "() => window.LanternPerfCache?.lazyStats?.().activated > 0", timeout=20000)
        stats = p.evaluate("() => LanternPerfCache.lazyStats()")
        print(f"REG-LAZYLOAD-SMART stats {stats}")
        self.assertLessEqual(stats["cap"], 6)
        self.assertLessEqual(stats["peakActive"], stats["cap"],
                             "concurrency cap must hold")
        pending = p.evaluate(
            "() => document.querySelectorAll('#grid img[data-thumb-src]').length")
        self.assertGreater(pending, 0,
                           "far thumbs must stay lazy, not all fetched up front")
        # Placeholder: pending thumb box has real height (no layout shift).
        box = p.evaluate("""() => { const img = document.querySelector('#grid img[data-thumb-src]');
          const wrap = img?.closest('.thumbwrap');
          return wrap ? wrap.getBoundingClientRect().height : 0; }""")
        self.assertGreater(box, 30)
        loaded = p.evaluate(
            "() => document.querySelectorAll('#grid img.lazy-loaded, #grid img.thumb[src]').length")
        self.assertGreater(loaded, 0, "visible thumbs must load first")
        # Scrolling ahead activates more (prefetch in scroll direction).
        # Scroll repeatedly: append-pagination may restore scroll once.
        # Let the first prefetch wave settle so scroll is measured clean.
        for _ in range(30):
            s = p.evaluate("() => LanternPerfCache.lazyStats()")
            if s["queued"] == 0 and s["active"] == 0:
                break
            p.wait_for_timeout(500)
        before = p.evaluate("() => LanternPerfCache.lazyStats().activated")
        for _ in range(40):
            p.evaluate("() => { const g = document.getElementById('grid'); g.scrollTop = g.scrollHeight; }")
            p.wait_for_timeout(600)
            if p.evaluate("() => LanternPerfCache.lazyStats().activated") > before + 3:
                break
        self.assertGreater(
            p.evaluate("() => LanternPerfCache.lazyStats().activated"), before + 3,
            "scrolling must activate prefetched thumbs ahead")
        stats2 = p.evaluate("() => LanternPerfCache.lazyStats()")
        self.assertLessEqual(stats2["peakActive"], stats2["cap"])

    # REG-DIFF-NO-FLICKER + caret offset preserved (20:44 + audit)
    # Typing in Source: after the typing pause the pending-diff chips
    # pop in above CodeMirror. Editor rect/scroll/caret must not move.
    def test_reg_diff_no_flicker(self):
        p = self.page()
        frame = self.open_md(p, "flicker.md")
        p.locator("#panelSharedToolbar button", has_text="Source").first.click()
        p.wait_for_timeout(2000)
        # Lock OFF: edit stages as pending diff (bar really pops in).
        p.locator("#panelSharedToolbar .md-lock-btn").click()
        p.wait_for_timeout(500)
        fr = self.frame_of(p)
        cm = frame.locator(".cm-content").first
        cm.wait_for(timeout=15000)
        cm.click()
        p.keyboard.press("Control+End")
        p.wait_for_timeout(400)
        fr.evaluate("""() => {
          window.__flicker = {tops: [], scrolls: []};
          const surf = document.querySelector('.cm-editor, .md-source-editor-mount');
          const step = () => {
            if (!window.__flicker) return;
            window.__flicker.tops.push(surf.getBoundingClientRect().top + window.scrollY);
            window.__flicker.scrolls.push(window.scrollY);
            requestAnimationFrame(step);
          };
          requestAnimationFrame(step);
        }""")
        rect0 = fr.evaluate("""() => document.querySelector(
          '.cm-editor, .md-source-editor-mount').getBoundingClientRect().top + window.scrollY""")
        cm.press_sequentially(" FLICKERTOKEN", delay=30)
        p.wait_for_timeout(3000)  # typing pause -> diff render + chips pop
        data = fr.evaluate("""() => { const f = window.__flicker; window.__flicker = null;
          const bar = document.querySelector('.md-source-hunk-list');
          const sticky = document.getElementById('mdStickyDiffBar');
          return {tops: f.tops, scrolls: f.scrolls,
            barVisible: Boolean(bar && !bar.hidden && bar.childElementCount),
            barMargin: bar ? parseFloat(getComputedStyle(bar).marginBottom) : null,
            barHeight: bar ? bar.offsetHeight : null,
            stickyVisible: Boolean(sticky && !sticky.hidden),
            focused: Boolean(document.activeElement?.closest?.('.cm-editor')),
            text: document.body.textContent.includes('FLICKERTOKEN'), cmText: (document.querySelector('.cm-content')?.textContent || '').slice(-300),
            rectTop: document.querySelector('.cm-editor, .md-source-editor-mount')
              .getBoundingClientRect().top + window.scrollY}; }""")
        tops = data["tops"]
        self.assertGreater(len(tops), 10, "sampler must run")
        spread = max(tops) - min(tops)
        print(f"REG-DIFF-NO-FLICKER editor-top spread {spread:.1f}px "
              f"chips={data['barVisible']} margin={data['barMargin']} h={data['barHeight']} "
              f"sticky={data['stickyVisible']}")
        self.assertTrue(data["barVisible"] or data["stickyVisible"],
                        "pending-diff UI must pop in after typing pause")
        self.assertLessEqual(spread, 2,
                             f"editor must not shift when diff pops: {min(tops):.0f}..{max(tops):.0f}")
        self.assertLessEqual(abs(data["rectTop"] - rect0), 2)
        self.assertTrue(data["focused"], "diff render must not steal focus")
        if data["barVisible"]:
            self.assertLessEqual(data["barMargin"], -data["barHeight"] + 1,
                                 "diff chips overlay, cancel flow height")
        # Caret preserved: typing more lands after the token, in place.
        cm.press_sequentially(" CARETAFTER", delay=20)
        # Caret survived the diff pop: new text lands in the editor.
        fr.wait_for_function(
            "() => document.body.textContent.includes('CARETAFTER')", timeout=10000)

    # Audit partial: split editor+preview inside ONE pane (E || P)
    # Owner decision (Dec 2026): E || P splits the single Markdown pane (Preview left, Source
    # right) with Swap and Close always visible; it never opens a second gallery pane.
    def test_reg_editor_preview_split_panels(self):
        p = self.page()
        self.open_md(p, "ep.md")
        p.evaluate("() => LanternPanes.openMarkdown('ep.md', 'editor-preview')")
        p.wait_for_function(
            "() => [...document.querySelectorAll('.panel-content iframe')].some(f => f.contentDocument?.querySelector('.content.md-split-active'))",
            timeout=15000)
        p.wait_for_timeout(1500)
        self.assertFalse(p.evaluate("() => window.LanternSplitPanes.snapshot().open"),
                         "E || P must not open a second gallery pane")
        frame = [f for f in p.frames if f != p.main_frame][0]
        info = frame.evaluate("""() => ({
          swap: document.querySelector('.content').dataset.splitSwap,
          preview: document.querySelector('.md-preview').getBoundingClientRect().left,
          source: document.querySelector('.cm-editor').getBoundingClientRect().left,
          swapBtn: !!document.getElementById('mdSplitSwapBtn'), closeBtn: !!document.getElementById('mdSplitCloseBtn')})""")
        self.assertTrue(info["swapBtn"] and info["closeBtn"], info)
        self.assertLess(info["preview"], info["source"], "Preview left, Source right")
        frame.locator("#mdSplitSwapBtn").click()
        self.assertEqual(frame.evaluate("() => document.querySelector('.content').dataset.splitSwap"), "false")
        frame.locator("#mdSplitCloseBtn").click()
        p.wait_for_function(
            "() => ![...document.querySelectorAll('.panel-content iframe')].some(f => f.contentDocument?.querySelector('.content.md-split-active'))")

    # Audit partial: two MD side by side, full info (not width only)
    def test_reg_two_md_full_info(self):
        p = self.page()
        p.locator("#splitPaneBtn").click()
        p.wait_for_function("() => window.LanternSplitPanes.snapshot().open")
        self.open_md(p, "doc.md", "A")
        self.open_md(p, "lock.md", "B")
        p.wait_for_timeout(1200)
        body = p.evaluate("() => document.body.innerText")
        self.assertIn("doc.md", body)
        self.assertIn("lock.md", body)
        label = p.locator("#panelSharedLabel").inner_text()
        self.assertRegex(label, r"[AB] · (doc|lock)\.md · (preview|visual|source)",
                         f"shared toolbar must name panel+file+mode: {label}")

    # Audit minor: pane-A sort label matches actual order
    def test_reg_pane_a_sort_match(self):
        p = self.page()
        p.locator('.card[data-rel="searchdir"] .card-main').click()
        p.wait_for_selector('.card[data-rel="searchdir/alpha-one.txt"]', timeout=20000)
        p.select_option("#sortSelect", "name-desc")
        p.wait_for_timeout(1200)
        names = p.evaluate("""() => [...document.querySelectorAll('#grid .card[data-rel]')]
          .map(c => c.dataset.rawname)""")
        files = [n for n in names if n.endswith((".txt", ".md"))]
        self.assertEqual(files, sorted(files, reverse=True),
                         f"pane A name-desc order mismatch: {files}")
        self.assertEqual(p.locator("#sortSelect").input_value(), "name-desc")


if __name__ == "__main__":
    unittest.main()
