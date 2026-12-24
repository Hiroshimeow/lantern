"""Real-browser regressions for every Duong panel bug (2026-12-16).

Coordinated case list: add a case here for every new Duong bug; never
delete/weaken a case to make the suite pass (no degrade). Run:
  LANTERN_E2E=1 python -m unittest tests.test_panel_regressions_e2e -v
"""
from __future__ import annotations
import os, socket, subprocess, sys, tempfile, time, unittest, urllib.request
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent

CASES = [
    {"id": "md-opens-full-page", "bug": "Markdown opens full page, not in focused panel"},
    {"id": "duplicated-md-toolbar", "bug": "Each MD side duplicates Back/Terminal/Preview/Edit/Source/split/Wrap/Version toolbar"},
    {"id": "centered-floating-card", "bug": "MD content floats centered with margins wasting space"},
    {"id": "panel-ab-and-overflow-rows", "bug": "Panel A/B row and ... row waste vertical space"},
    {"id": "small-screen-two-panels", "bug": "Small screen 2 panels must stay side by side edge-to-edge"},
    {"id": "right-side-space-used", "bug": "Dual panels must use available browser width without a large unused right gap"},
    {"id": "split-pane-independent-scroll", "bug": "Wheel, touch and keyboard scrolling must remain isolated to the targeted pane"},
    {"id": "git-button-removed-terminal-git-available", "bug": "Remove the top Git button while keeping Git available inside Terminal"},
    {"id": "file-types-inside-panel", "bug": "Image/video/edit/file must display inside that panel"},
    {"id": "pane-b-folder-becomes-tab", "bug": "Panel B opening a folder turns folder into tab"},
    {"id": "shared-toolbar-focused-panel", "bug": "Shared toolbar must act on focused panel only"},
    {"id": "per-panel-independence", "bug": "Per-panel content/state independent (path/sort/search/selection/scroll/md)"},
    {"id": "no-markdown-panes-concept", "bug": "No Markdown panes/workspace concept; panel is panel"},
    {"id": "shared-toolbar-one-row", "bug": "Toolbar duplicated across 4 rows; consolidate ONE compact row with overflow"},
    {"id": "selection-focus-delete", "bug": "Select text in preview/edit focuses line/cell; Delete selection directly without click first"},
    {"id": "panel-width-resize", "bug": "No panel width resize mode: draggable divider, persist ratio, min widths, double-click reset 50/50"},
    {"id": "panel-a-nav-parent", "bug": "Panel A has no parent/back arrows; Panel B has back/forward/up + Parent folder"},
    {"id": "split-tree-visible-focused", "bug": "Panel/split mode shows no Explorer tree; focused-panel tree must show, space-efficient"},
    {"id": "panel-image-centered-in-panel", "bug": "Image in panel centers on screen, not within the panel"},
    {"id": "md-preview-clean-no-edit-tools", "bug": "MD preview mode contains edit tools; preview clean, edit tools only in edit mode"},
    {"id": "pane-b-new-tab-repeat", "bug": "Panel B + new-tab works once then no response"},
]

@unittest.skipUnless(os.environ.get("LANTERN_E2E") == "1", "set LANTERN_E2E=1")
class PanelRegressionsE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.tmp = tempfile.TemporaryDirectory(prefix="lantern-panel-e2e-", ignore_cleanup_errors=True)
        cls.root = Path(cls.tmp.name) / "files"; cls.root.mkdir()
        (cls.root / "sub-b").mkdir(); (cls.root / "sub-b" / "inner.txt").write_text("inner\n")
        (cls.root / "alpha.md").write_text("# Alpha\n\nhello **world**\n" + "\npara\n" * 30)
        (cls.root / "beta.md").write_text("# Beta\n\nsecond doc\n")
        (cls.root / "note.txt").write_text("plain text\n")
        # 1x1 png
        import base64
        (cls.root / "pic.png").write_bytes(base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8Xw8AAwMCAO+ip1sAAAAASUVORK5CYII="))
        (cls.root / "clip.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0)); cls.port = s.getsockname()[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ)
        env["LANTERN_WORK_DIR"] = str(Path(cls.tmp.name) / "work")
        cls.proc = subprocess.Popen(
            [sys.executable, str(ROOT / "main.py"), "--root", str(cls.root),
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

    def page(self, w=1280, h=800):
        ctx = self.browser.new_context(viewport={"width": w, "height": h})
        self.addCleanup(ctx.close)
        p = ctx.new_page()
        p.goto(self.base + "/", wait_until="domcontentloaded")
        p.wait_for_function("() => Boolean(window.LanternPanes?.openInPanel && window.LanternSplitPanes?.snapshot)")
        p.wait_for_selector('.card[data-rel="alpha.md"]', timeout=15000)
        return p

    def open_split(self, p):
        p.locator("#splitPaneBtn").click()
        p.wait_for_function("() => window.LanternSplitPanes.snapshot().open")
        p.wait_for_selector('#splitPaneGrid .split-item[data-rel="sub-b"]', timeout=15000)

    # ---- cases (one method per CASES entry, same order) ----
    def case_md_opens_full_page(self):
        p = self.page(); url0 = p.url
        p.locator('.card[data-rel="alpha.md"] .card-main').click()
        p.wait_for_selector('#paneAContainer .panel-content:not([hidden]) iframe', timeout=15000)
        self.assertEqual(p.url, url0)
        self.assertTrue(p.locator("#panelSharedToolbar").is_visible())
        frame = p.frame_locator('#paneAContainer .panel-content iframe')
        frame.locator("article.md-preview").wait_for(timeout=15000)
        self.assertFalse(frame.locator(".bar").is_visible())

    def case_duplicated_md_toolbar(self):
        p = self.page(); self.open_split(p)
        p.evaluate("() => { LanternPanes.openInPanel('A','alpha.md',{kind:'markdown',mode:'visual'});"
                   " LanternPanes.openInPanel('B','beta.md',{kind:'markdown'}); }")
        p.wait_for_selector('#splitPaneB .panel-content:not([hidden]) iframe')
        self.assertEqual(p.locator("#panelSharedToolbar").count(), 1)
        self.assertEqual(p.locator("#panelSharedToolbar button", has_text="Version").count(), 1)
        for sel in ['#paneAContainer .panel-content iframe', '#splitPaneB .panel-content iframe']:
            fr = p.frame_locator(sel)
            visible_preview = fr.locator("article.md-preview:visible")
            visible_preview.wait_for(timeout=15000)
            self.assertEqual(visible_preview.count(), 1, sel)
            self.assertFalse(visible_preview.locator(".bar").is_visible(), sel)

    def case_centered_floating_card(self):
        p = self.page()
        p.evaluate("() => LanternPanes.openInPanel('A','alpha.md',{kind:'markdown'})")
        fr = p.frame_locator('#paneAContainer .panel-content iframe')
        fr.locator("article.md-preview").wait_for(timeout=15000)
        geo = fr.locator("article.md-preview").evaluate(
            "e => { const s=getComputedStyle(e), r=e.getBoundingClientRect();"
            " return {ml:s.marginLeft, br:s.borderRadius, w:r.width, iw:innerWidth}; }")
        self.assertEqual(geo["ml"], "0px"); self.assertEqual(geo["br"], "0px")
        self.assertGreaterEqual(geo["w"], geo["iw"] - 2)

    def case_panel_ab_and_overflow_rows(self):
        p = self.page(); self.open_split(p)
        self.assertEqual(p.locator("#splitPaneControls").count(), 0)
        self.assertEqual(p.locator("#splitPaneAButton").count(), 0)
        self.assertFalse(p.locator("#topOverflowBtn").is_visible() if p.locator("#topOverflowBtn").count() else False)

    def case_small_screen_two_panels(self):
        p = self.page(800, 600); self.open_split(p)
        a = p.locator("#paneAContainer").bounding_box()
        b = p.locator("#splitPaneB").bounding_box()
        self.assertGreater(b["x"], a["x"] + 100)
        self.assertAlmostEqual(a["width"], b["width"], delta=40)
        self.assertLessEqual(a["width"] + b["width"], 810)

    def case_right_side_space_used(self):
        p = self.page(1360, 850); self.open_split(p)
        geo = p.evaluate("""() => {
          const r = s => { const b = document.querySelector(s).getBoundingClientRect();
            return {x:b.x, right:b.right, width:b.width}; };
          return {viewport:innerWidth, browser:r('#browserArea'),
                  a:r('#paneAContainer'), b:r('#splitPaneB')};
        }""")
        self.assertLessEqual(geo["browser"]["right"] - geo["b"]["right"], 12, geo)
        self.assertGreaterEqual(geo["b"]["width"], geo["a"]["width"] * 0.85, geo)

    def case_split_pane_independent_scroll(self):
        for i in range(200):
            (self.root / f"scroll-item-{i:03}.txt").write_text(("row %d\\n" % i) * 4)
        p = self.page(1360, 850); self.open_split(p)
        p.wait_for_selector('.card[data-rel="scroll-item-000.txt"]')
        scroll = lambda page: page.evaluate("""() => [
          document.querySelector('#paneAContainer #grid').scrollTop,
          document.querySelector('#splitPaneB .split-pane-grid').scrollTop]""")
        a_sel = "#paneAContainer #grid"
        b_sel = "#splitPaneB .split-pane-grid"

        def wait_scroll(page, index, threshold, greater=True):
            # Poll the real scroll position instead of a fixed sleep: native
            # smooth scrolling starts late under load (flaky 250ms waits).
            page.wait_for_function(
                "([index, threshold, greater]) => {"
                " const values = ["
                "  document.querySelector('#paneAContainer #grid').scrollTop,"
                "  document.querySelector('#splitPaneB .split-pane-grid').scrollTop];"
                " return greater ? values[index] > threshold"
                "                : values[index] < threshold; }",
                arg=[index, threshold, greater], timeout=10000)
            page.wait_for_timeout(300)  # settle, then isolation is asserted

        for sel, target_index, other_index in ((a_sel, 0, 1), (b_sel, 1, 0)):
            before = scroll(p)
            box = p.locator(sel).bounding_box()
            p.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            p.mouse.wheel(0, 650)
            wait_scroll(p, target_index, before[target_index])
            values = scroll(p)
            self.assertGreater(values[target_index], before[target_index], (sel, before, values))
            self.assertEqual(values[other_index], before[other_index], (sel, before, values))
        for sel, target_index, other_index in ((a_sel, 0, 1), (b_sel, 1, 0)):
            p.locator(sel).focus()
            before = scroll(p)
            p.keyboard.press("PageDown")
            wait_scroll(p, target_index, before[target_index])
            after = scroll(p)
            self.assertGreater(after[target_index], before[target_index], (sel, before, after))
            self.assertEqual(after[other_index], before[other_index], (sel, before, after))
        before = scroll(p)
        p.locator(b_sel).focus()
        p.keyboard.press("PageUp")
        wait_scroll(p, 1, before[1], greater=False)
        after = scroll(p)
        self.assertLess(after[1], before[1], ("PageUp B", before, after))
        self.assertEqual(after[0], before[0], ("PageUp B", before, after))
        p.close()

        ctx = self.browser.new_context(
            viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        self.addCleanup(ctx.close)
        touch_page = ctx.new_page()
        touch_page.goto(self.base + "/", wait_until="domcontentloaded")
        touch_page.wait_for_function(
            "() => Boolean(window.LanternPanes?.openInPanel && window.LanternSplitPanes?.snapshot)")
        touch_page.wait_for_selector('.card[data-rel="scroll-item-000.txt"]')
        touch_page.locator("#splitPaneBtn").click()
        touch_page.wait_for_function("() => window.LanternSplitPanes.snapshot().open")
        cdp = ctx.new_cdp_session(touch_page)

        def swipe(selector):
            box = touch_page.locator(selector).bounding_box()
            x = box["x"] + box["width"] / 2
            y = box["y"] + box["height"] * 0.75
            cdp.send("Input.dispatchTouchEvent", {
                "type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
            for step in range(1, 9):
                cdp.send("Input.dispatchTouchEvent", {
                    "type": "touchMove", "touchPoints": [{"x": x, "y": y - step * 25}]})
            cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
            touch_page.wait_for_timeout(1400)  # let native scroll inertia settle

        touch_values = lambda: touch_page.evaluate("""() => [
          document.querySelector('#paneAContainer #grid').scrollTop,
          document.querySelector('#splitPaneB .split-pane-grid').scrollTop]""")
        swipe(a_sel)
        a_after = touch_values()
        self.assertGreater(a_after[0], 0, a_after)
        self.assertEqual(a_after[1], 0, a_after)
        touch_page.evaluate("() => document.querySelector('#paneAContainer #grid').scrollTop = 0")
        touch_page.wait_for_timeout(250)
        swipe(b_sel)
        b_after = touch_values()
        self.assertEqual(b_after[0], 0, b_after)
        self.assertGreater(b_after[1], 0, b_after)

    def case_git_button_removed_terminal_git_available(self):
        p = self.page()
        self.assertEqual(p.locator(".git-btn").count(), 0, "top Git button must be absent")
        p.evaluate("() => window.toggleTerminal?.()")
        git_tab = p.locator("#lxViewGit")
        git_tab.wait_for(state="visible", timeout=10000)
        git_tab.click()
        p.wait_for_function(
            "() => document.querySelector('#lxScmView')?.classList.contains('hidden') === false")
        self.assertEqual(p.locator(".git-btn").count(), 0, "opening Terminal must not restore top Git UI")
        self.assertTrue(git_tab.is_visible(), "Terminal Git view remains available")
        p.locator("#lxViewTerm").click()
        terminal_input = p.locator("#lxTermStack .xterm-helper-textarea")
        terminal_input.wait_for(state="visible", timeout=10000)
        terminal_input.click()
        p.keyboard.type("git --version")
        p.keyboard.press("Enter")
        p.wait_for_function(
            "() => document.querySelector('#lxTermStack')?.innerText.includes('git version')",
            timeout=15000)

    def case_file_types_inside_panel(self):
        p = self.page(); url0 = p.url
        for path, sel in [("pic.png", '#paneAContainer .panel-content img:not([hidden])'),
                          ("clip.mp4", '#paneAContainer .panel-content video:not([hidden])'),
                          ("note.txt", '#paneAContainer .panel-content iframe:not([hidden])')]:
            p.evaluate(f"() => LanternPanes.openInPanel('A','{path}')")
            p.wait_for_selector(sel, timeout=15000)
            self.assertEqual(p.url, url0, path)
            self.assertTrue(p.locator("#panelSharedToolbar").is_visible(), path)

    def case_pane_b_folder_becomes_tab(self):
        p = self.page(); self.open_split(p)
        tabs = lambda: p.locator("#paneBTabStrip .pane-tab:not(.pane-tab-add)").count()
        before = tabs()
        p.locator('#splitPaneGrid .split-item[data-rel="sub-b"]').click()
        p.wait_for_function("() => window.LanternSplitPanes.snapshot().secondary.path === 'sub-b'")
        p.wait_for_timeout(400)
        self.assertEqual(tabs(), before, "folder navigation created a tab")
        # explicit + creates a tab; opening a file creates a file tab chip
        p.locator("#paneBTabStrip .pane-tab-add").click()
        self.assertEqual(tabs(), before + 1)
        p.evaluate("() => LanternPanes.openInPanel('B','beta.md',{kind:'markdown'})")
        self.assertTrue(p.locator("#splitPaneB .panel-file-tab").is_visible())

    def case_shared_toolbar_focused_panel(self):
        p = self.page(); self.open_split(p)
        p.evaluate("() => { LanternPanes.openInPanel('A','alpha.md',{kind:'markdown'});"
                   " LanternPanes.openInPanel('B','beta.md',{kind:'markdown'});"
                   " LanternPanes.activatePane('B'); }")
        p.locator("#panelSharedToolbar button", has_text="Edit").first.click()
        p.wait_for_function("() => LanternPanes.panelContent().B.mode === 'visual'")
        self.assertEqual(p.evaluate("() => LanternPanes.panelContent().A.mode"), "preview")

    def case_per_panel_independence(self):
        p = self.page(); self.open_split(p)
        b_before = p.evaluate("() => LanternSplitPanes.snapshot().secondary")
        p.evaluate("() => LanternPanes.openInPanel('A','alpha.md',{kind:'markdown'})")
        p.wait_for_selector('#paneAContainer .panel-content:not([hidden])')
        self.assertTrue(p.locator("#splitPaneGrid").is_visible())
        b_after = p.evaluate("() => LanternSplitPanes.snapshot().secondary")
        self.assertEqual(b_before["path"], b_after["path"])
        self.assertEqual(b_before["sort"], b_after["sort"])

    def case_no_markdown_panes_concept(self):
        p = self.page()
        self.assertEqual(p.locator("#markdownPaneWorkspace").count(), 0)
        self.assertEqual(p.locator("#openMarkdownWorkspaceBtn").count(), 0)
        self.assertEqual(p.locator("button", has_text="Markdown panes").count(), 0)


    def case_shared_toolbar_one_row(self):
        p = self.page(); self.open_split(p)
        p.evaluate("() => { LanternPanes.openInPanel('A','alpha.md',{kind:'markdown',mode:'visual'});"
                   " LanternPanes.openInPanel('B','beta.md',{kind:'markdown'}); }")
        bar = p.locator("#panelSharedToolbar .panel-shared-row1")
        bar.wait_for(state="visible")
        box = bar.bounding_box()
        self.assertLessEqual(box["height"], 44, box)
        style = bar.evaluate("e => { const s=getComputedStyle(e); return {wrap:s.flexWrap, ox:s.overflowX}; }")
        self.assertEqual(style["wrap"], "nowrap")
        self.assertIn(style["ox"], ("auto", "scroll"))
        self.assertEqual(p.locator("#panelSharedToolbar").count(), 1)

    def case_selection_focus_delete(self):
        p = self.page()
        p.evaluate("() => LanternPanes.openInPanel('A','alpha.md',{kind:'markdown'})")
        fr = p.frame_locator('#paneAContainer .panel-content iframe')
        fr.locator("article.md-preview").wait_for(timeout=15000)
        # Real mouse-drag selection of "world" in preview (no prior click
        # on the block), which focuses its line; then Delete directly.
        rect = fr.locator("article.md-preview").evaluate("""e => {
          const walker = document.createTreeWalker(e, NodeFilter.SHOW_TEXT);
          let n; while (n = walker.nextNode()) {
            const i = n.textContent.indexOf('world');
            if (i >= 0) { const r=document.createRange(); r.setStart(n,i); r.setEnd(n,i+5);
              const b=r.getBoundingClientRect();
              return {x:b.x, y:b.y, w:b.width, h:b.height}; }
          } return null; }""")
        box = p.locator('#paneAContainer .panel-content iframe').bounding_box()
        y = box["y"] + rect["y"] + rect["h"] / 2
        p.mouse.move(box["x"] + rect["x"] + 1, y)
        p.mouse.down()
        p.mouse.move(box["x"] + rect["x"] + rect["w"] - 1, y, steps=8)
        p.mouse.up()
        fr.locator(".md-selection-focus").wait_for(timeout=5000)
        p.keyboard.press("Delete")  # real keyboard into focused frame
        fr.locator("article.md-preview").filter(has_text="hello").wait_for(timeout=15000)
        # Deleted text may remain as a diff ghost; live text must not have it.
        p.wait_for_function("""() => {
          const f = document.querySelector('#paneAContainer .panel-content iframe');
          if (!f) return false;
          const clone = f.contentDocument.querySelector('article.md-preview').cloneNode(true);
          clone.querySelectorAll('.md-diff-word-del,[data-md-diff-ghost]').forEach(e => e.remove());
          return !clone.textContent.includes('world');
        }""", timeout=15000)

    def case_panel_width_resize(self):
        p = self.page(); self.open_split(p)
        widths = lambda: p.evaluate("""() => {
          const r = s => { const b = document.querySelector(s).getBoundingClientRect();
            return {x: b.x, y: b.y, w: b.width, h: b.height}; };
          const a = r('#paneAContainer'), b = r('#splitPaneB'), d = r('#splitPaneDivider');
          return {a, b, d, ratio: a.w / (a.w + b.w),
                  role: document.querySelector('#splitPaneDivider').getAttribute('role'),
                  cursor: getComputedStyle(document.querySelector('#splitPaneDivider')).cursor};
        }""")
        w0 = widths()
        self.assertEqual(w0["role"], "separator")
        self.assertEqual(w0["cursor"], "col-resize")
        self.assertAlmostEqual(w0["ratio"], 0.5, delta=0.03)
        def drag_to(frac):
            cur = widths(); d = cur["d"]
            tx = cur["a"]["x"] + (cur["a"]["w"] + cur["b"]["w"]) * frac
            p.mouse.move(d["x"] + d["w"] / 2, d["y"] + d["h"] / 2)
            p.wait_for_timeout(200); p.mouse.down(); p.wait_for_timeout(120)
            p.mouse.move(tx, d["y"] + d["h"] / 2, steps=20)
            p.wait_for_timeout(200); p.mouse.up()
            p.wait_for_timeout(350)
        drag_to(0.68)
        w1 = widths()
        self.assertGreater(w1["ratio"], 0.60, w1)
        self.assertGreater(w1["a"]["w"], w0["a"]["w"] + 60, w1)
        # min clamp both sides: neither panel below usable minimum
        drag_to(0.99); w2 = widths()
        self.assertGreaterEqual(w2["b"]["w"], 250, w2)
        drag_to(0.01); w3 = widths()
        self.assertGreaterEqual(w3["a"]["w"], 240, w3)
        # keyboard resize on the focused separator
        p.locator("#splitPaneDivider").focus()
        for _ in range(3):
            p.keyboard.press("ArrowRight")
        p.wait_for_timeout(300)
        self.assertGreater(widths()["ratio"], w3["ratio"] + 0.02)
        # persist across reload (session split state)
        drag_to(0.63); wp = widths()
        self.assertGreater(wp["ratio"], 0.55, wp)
        p.reload(wait_until="domcontentloaded")
        p.wait_for_function("() => window.LanternSplitPanes?.snapshot?.()?.open")
        p.wait_for_timeout(800)
        wl = widths()
        self.assertAlmostEqual(wl["ratio"], wp["ratio"], delta=0.03,
                               msg=f"wp={wp} wl={wl}")
        # double-click resets 50/50
        d = wl["d"]
        p.mouse.dblclick(d["x"] + d["w"] / 2, d["y"] + d["h"] / 2)
        p.wait_for_timeout(350)
        self.assertAlmostEqual(widths()["ratio"], 0.5, delta=0.03)

    def case_panel_a_nav_parent(self):
        p = self.page(); self.open_split(p)
        p.evaluate("() => window.navigateToFolder('sub-b')")
        p.wait_for_function("() => window.currentPath() === 'sub-b'")
        for sel in ["#paneAForwardBtn", "#paneAUpBtn",
                    "#paneAAddress", "#paneASort",
                    "#splitPaneUpBtn"]:
            self.assertTrue(p.locator(sel).is_visible(), sel)
        # Owner 2026-12-20: Back is the first tile of each pane's grid, not a toolbar button.
        for sel in ["#paneABackBtn", "#paneAHeadBackBtn", "#splitPaneBackBtn", "#navBackBtn"]:
            self.assertEqual(p.locator(sel).count(), 0, sel)
        self.assertTrue(p.locator("#grid .card").first.evaluate("e => e.classList.contains('special-back')"))
        self.assertTrue(p.locator("#paneAUpBtn").is_enabled())
        p.locator("#paneAUpBtn").click()
        p.wait_for_function("() => window.currentPath() === ''")
        p.keyboard.press("Alt+ArrowLeft")  # same history step the old Back button took
        p.wait_for_function("() => window.currentPath() === 'sub-b'")

    def case_split_tree_visible_focused(self):
        p = self.page(); self.open_split(p)
        tree = p.locator("#treePane")
        self.assertTrue(tree.is_visible())
        box = tree.bounding_box()
        self.assertLessEqual(box["width"], 215, box)  # narrow dock in split
        self.assertGreater(p.locator("#treeBody .tree-row").count(), 0)
        # The tree follows the focused pane; panes have no A/B labels and Gallery
        # mode is gone (owner, 2026-12-18 and 2026-12-19).
        marked = """rel => document.querySelector('#treeBody [aria-selected="true"]')?.dataset.treeRel === rel"""
        p.locator("#paneAAddress").click()
        p.evaluate("() => window.navigateToFolder('sub-b')")
        p.wait_for_function("() => window.currentPath() === 'sub-b'")
        p.locator("#splitPaneAddress").click()
        p.wait_for_function(marked, arg="")
        p.locator("#paneAAddress").click()
        p.wait_for_function(marked, arg="sub-b")
        self.assertNotIn("Panel", tree.inner_text())
        self.assertTrue(tree.is_visible(), "tree stays visible in split")

    def case_panel_image_centered_in_panel(self):
        p = self.page(); self.open_split(p)
        p.evaluate("() => LanternPanes.openInPanel('A','pic.png')")
        p.wait_for_selector('#paneAContainer .panel-content img:not([hidden])')
        p.wait_for_timeout(500)
        geo = p.evaluate("""() => {
          const r = s => { const b = document.querySelector(s).getBoundingClientRect();
            return {x: b.x, y: b.y, w: b.width, h: b.height,
                    cx: b.x + b.width / 2, cy: b.y + b.height / 2}; };
          return {pane: r('#paneAContainer'),
                  host: r('#paneAContainer .panel-content'),
                  img: r('#paneAContainer .panel-content img')};
        }""")
        self.assertGreaterEqual(geo["img"]["x"], geo["pane"]["x"] - 2, geo)
        self.assertLessEqual(geo["img"]["x"] + geo["img"]["w"],
                             geo["pane"]["x"] + geo["pane"]["w"] + 2, geo)
        self.assertAlmostEqual(geo["img"]["cx"], geo["host"]["cx"], delta=4)
        self.assertAlmostEqual(geo["img"]["cy"], geo["host"]["cy"], delta=4)

    def case_md_preview_clean_no_edit_tools(self):
        p = self.page(); self.open_split(p)
        p.evaluate("() => LanternPanes.openInPanel('A','alpha.md',{kind:'markdown'})")
        p.wait_for_selector('#paneAContainer .panel-content:not([hidden]) iframe')
        # Owner 2026-12-20: Save/Version/Lock stay in Preview; only the formatting row is Edit-only.
        fmt = p.locator("#panelSharedFormatRow")
        self.assertFalse(fmt.is_visible(), "preview shows no formatting tools")
        self.assertTrue(p.locator("#panelSharedToolbar button", has_text="Save").is_visible())
        self.assertTrue(p.locator(
            "#panelSharedToolbar [data-shared-md-mode='visual']").is_visible())
        p.locator("#panelSharedToolbar [data-shared-md-mode='visual']").click()
        p.wait_for_function("() => LanternPanes.panelContent().A.mode === 'visual'")
        fmt.wait_for(state="visible")
        p.locator("#panelSharedToolbar [data-shared-md-mode='preview']").click()
        p.wait_for_function("() => LanternPanes.panelContent().A.mode === 'preview'")
        fmt.wait_for(state="hidden")

    def case_pane_b_new_tab_repeat(self):
        p = self.page(); self.open_split(p)
        tabs = lambda: p.locator("#paneBTabStrip .pane-tab:not(.pane-tab-add)").count()
        before = tabs()
        for i in range(3):
            p.locator("#paneBTabStrip .pane-tab-add").click()
            p.wait_for_timeout(250)
            self.assertEqual(tabs(), before + i + 1, f"+ click {i + 1} created no tab")

    def test_all_duong_bug_cases(self):
        for case in CASES:
            print("CASE", case["id"], flush=True)
            with self.subTest(case=case["id"], bug=case["bug"]):
                getattr(self, "case_" + case["id"].replace("-", "_"))()
