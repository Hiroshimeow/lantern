"""REG-MD-TOOLBAR-*: compact two-row shared Markdown toolbar (owner, 2026-12-20).

Row 1 (always): Folder, file, Preview/Edit/Source, Lock, Save, Terminal, Version, Image, Wrap.
Row 2 (formatting): Edit mode only; hides while scrolling down, returns on a small scroll up.
Removed: Change nav, Other panel, Download; the duplicate-tab button in both panes.
Run: LANTERN_E2E=1 python -m unittest tests.test_md_toolbar_compact_e2e -v
Mutations only inside the temp fixture root.
"""
from __future__ import annotations
import os, socket, subprocess, sys, tempfile, time, unittest, urllib.request
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
REMOVED = ("↑ Change", "↓ Change", "Other panel", "Download")


def long_doc(title):
    return f"# {title}\n\n" + "\n\n".join(f"paragraph {i} " + "lorem ipsum dolor sit amet " * 8 for i in range(120)) + "\n"


@unittest.skipUnless(os.environ.get("LANTERN_E2E") == "1", "set LANTERN_E2E=1")
class MdToolbarCompactE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.tmp = tempfile.TemporaryDirectory(prefix="lantern-toolbar-e2e-", ignore_cleanup_errors=True)
        cls.root = Path(cls.tmp.name) / "files"; cls.root.mkdir()
        for name in ("one", "two"):
            (cls.root / f"{name}.md").write_text(long_doc(name.title()), encoding="utf-8")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0)); cls.port = s.getsockname()[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ); env["LANTERN_WORK_DIR"] = str(Path(cls.tmp.name) / "work")
        env.pop("PYTHONHOME", None); env.pop("PYTHONPATH", None)
        py = ROOT / ".venv" / "Scripts" / "python.exe"
        cls.proc = subprocess.Popen(
            [str(py) if py.exists() else sys.executable, str(ROOT / "main.py"), "--root", str(cls.root),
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
        for fn in (lambda: cls.browser.close(), lambda: cls.play.stop(), lambda: cls.proc.kill(),
                   lambda: cls.tmp.cleanup()):
            try: fn()
            except Exception: pass

    def page(self, w=1400, h=900):
        ctx = self.browser.new_context(viewport={"width": w, "height": h})
        self.addCleanup(ctx.close)
        p = ctx.new_page(); p.set_default_timeout(15000)
        p.goto(self.base + "/", wait_until="domcontentloaded")
        p.wait_for_function("() => Boolean(window.LanternPanes?.openInPanel && window.LanternSplitPanes?.snapshot)")
        p.wait_for_selector('.card[data-rel="one.md"]', timeout=20000)
        return p

    def open_md(self, p, name="one.md", panel="A", mode="preview"):
        p.evaluate("([panel, name, mode]) => LanternPanes.openInPanel(panel, name, {kind:'markdown', mode})",
                   [panel, name, mode])
        sel = "#paneAContainer" if panel == "A" else "#splitPaneB"
        p.wait_for_selector(f"{sel} .panel-content:not([hidden]) iframe", timeout=20000)
        fl = p.frame_locator(f"{sel} .panel-content iframe")
        fl.locator("article.md-preview:visible, .md-docx-surface:visible, .cm-editor:visible").first.wait_for(timeout=20000)
        p.wait_for_timeout(600)
        return fl

    def test_reg_ep_request_targets_new_file_not_outgoing_iframe(self):
        p = self.page()
        first = self.open_md(p, "one.md")
        first.locator("article.md-preview").wait_for(state="visible")
        # The application's open action in an occupied panel switches document.
        p.evaluate("() => LanternPanes.openMarkdown('two.md','editor-preview')")
        frame = p.frame_locator("#paneAContainer .panel-content iframe")
        p.wait_for_function("""() => {
          const f=document.querySelector('#paneAContainer .panel-content iframe');
          return f && new URL(f.contentWindow.location.href).searchParams.get('p') === 'two.md';
        }""")
        frame.locator(".content.md-split-active").wait_for(state="visible")
        self.assertFalse(p.evaluate("() => window.LanternSplitPanes.snapshot().open"))
        frame.locator("#mdSplitCloseBtn").click()
        frame.locator(".content.md-split-active").wait_for(state="hidden")

    def frame_of(self, p, panel="A"):
        host = "#paneAContainer" if panel == "A" else "#splitPaneB"
        frame = p.locator(f"{host} .panel-content:not([hidden]) iframe").element_handle().content_frame()
        self.assertIsNotNone(frame)
        return frame

    def visible_labels(self, p):
        return p.evaluate("""() => [...document.querySelectorAll('#panelSharedToolbar button')]
            .filter(b => b.getClientRects().length && getComputedStyle(b).visibility !== 'hidden')
            .map(b => (b.textContent || '').trim())""")

    def row2_state(self, p):
        return p.evaluate("""() => { const r = document.querySelector('#panelSharedFormatRow');
            if (!r) return {exists: false};
            const b = r.getBoundingClientRect(), cs = getComputedStyle(r);
            return {exists: true, h: b.height, visible: !r.hidden && b.height > 8 && cs.visibility !== 'hidden'}; }""")

    def wait_row2(self, p, visible, timeout=3000):
        p.wait_for_function("(v) => { const r = document.querySelector('#panelSharedFormatRow');"
                            " if (!r) return false; const b = r.getBoundingClientRect();"
                            " return (!r.hidden && b.height > 8 && getComputedStyle(r).visibility !== 'hidden') === v; }",
                            arg=visible, timeout=timeout)

    def wheel_over_frame(self, p, dy, panel="A"):
        box = p.locator("#paneAContainer .panel-content iframe" if panel == "A"
                        else "#splitPaneB .panel-content iframe").bounding_box()
        p.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        p.mouse.wheel(0, dy)

    # REG-MD-TOOLBAR-REMOVED
    def test_reg_removed_buttons_are_gone(self):
        p = self.page(); self.open_md(p)
        for mode in ("preview", "visual", "source"):
            p.evaluate("(m) => LanternPanes.openInPanel('A','one.md',{kind:'markdown',mode:m})", mode)
            p.wait_for_timeout(900)
            texts = self.visible_labels(p)
            for bad in REMOVED:
                self.assertFalse(any(bad in t for t in texts), f"{bad!r} still in toolbar ({mode}): {texts}")
        # The editor+preview split stays available; since the owner's Dec 2026 decision it splits
        # the one pane (Preview | Source) instead of opening a second gallery pane.
        p.locator("[data-shared-md-split]").click()
        p.wait_for_function(
            "() => [...document.querySelectorAll('.panel-content iframe')].some(f => f.contentDocument?.querySelector('.content.md-split-active'))",
            timeout=15000)
        self.assertFalse(p.evaluate("() => window.LanternSplitPanes.snapshot().open"))

    def test_reg_ep_real_button_swap_close_in_one_pane(self):
        # REG-EP-ONE-PANE: exercise the user-visible entry and controls.
        for w in (1400, 900, 390):
            p = self.page(w=w,h=900)
            frame = self.open_md(p)
            p.locator("[data-shared-md-split]").click()
            content = frame.locator(".content.md-split-active")
            content.wait_for(state="visible")
            frame.locator('[data-pane-role="primary"] .cm-editor:visible').wait_for()
            frame.locator('article.md-preview[data-pane-role="secondary"]:visible').wait_for()
            self.assertEqual(content.get_attribute("data-split-swap"), "true")
            self.assertFalse(p.evaluate("() => window.LanternSplitPanes.snapshot().open"))
            self.assertEqual(p.locator(".panel-content:not([hidden]) iframe").count(), 1)
            primary = frame.locator('[data-pane-role="primary"]:visible')
            secondary = frame.locator('[data-pane-role="secondary"]:visible')
            self.assertLess(secondary.bounding_box()["x"], primary.bounding_box()["x"])
            swap = frame.locator("#mdSplitSwapBtn")
            close = frame.locator("#mdSplitCloseBtn")
            self.assertTrue(swap.is_visible() and close.is_visible())
            out = os.environ.get("LANTERN_TOOLBAR_SHOTS")
            if out:
                Path(out).mkdir(parents=True, exist_ok=True)
                p.screenshot(path=str(Path(out) / f"ep-{w}.png"))
            swap.click()
            self.assertEqual(content.get_attribute("data-split-swap"), "false")
            self.assertLess(primary.bounding_box()["x"], secondary.bounding_box()["x"])
            if out:
                p.screenshot(path=str(Path(out) / f"ep-swapped-{w}.png"))
            close.click()
            content.wait_for(state="detached")
            self.assertFalse(p.evaluate("() => window.LanternSplitPanes.snapshot().open"))
            self.assertEqual(p.locator(".panel-content:not([hidden]) iframe").count(), 1)

    # REG-MD-TOOLBAR-TAB-ADD
    def test_reg_one_tab_add_button_per_pane(self):
        p = self.page()
        p.locator("#splitPaneBtn").click()
        p.wait_for_function("() => window.LanternSplitPanes.snapshot().open")
        p.wait_for_selector("#paneBTabNewBtn")
        self.assertEqual(p.locator("#explorerTabDuplicateBtn").count(), 0)
        self.assertEqual(p.locator("#paneBTabDuplicateBtn").count(), 0)
        for sel, strip in (("#explorerTabNewBtn", "#explorerTabsBar"), ("#paneBTabNewBtn", "#paneBTabStrip")):
            self.assertEqual(p.locator(sel).count(), 1)
            self.assertEqual(p.locator(f"{strip} .explorer-tab-actions button:has-text('⧉')").count(), 0, strip)
            before = p.locator(f"{strip} .explorer-tab:not(.panel-file-tab), {strip} .pane-tab:not(.pane-tab-add)").count()
            p.locator(sel).click()
            p.wait_for_function("([s, n]) => document.querySelectorAll(s).length === n",
                                arg=[f"{strip} .explorer-tab:not(.panel-file-tab), {strip} .pane-tab:not(.pane-tab-add)", before + 1])

    # REG-MD-TOOLBAR-PREVIEW-ROW1
    def test_reg_row1_complete_in_preview_and_ordered(self):
        p = self.page(); self.open_md(p)
        order = p.evaluate("""() => { const want = ['Folder','Preview','Edit','Source','Lock','Save','Terminal','Version','Image'];
            const bs = [...document.querySelectorAll('#panelSharedToolbar .panel-shared-row1 button')]
              .filter(b => b.getClientRects().length);
            return want.map(w => { const i = bs.findIndex(b => w === 'Image' ? b.hasAttribute('data-shared-md-images') : b.textContent.includes(w)); return [w, i, i < 0 ? -1 : Math.round(bs[i].getBoundingClientRect().x)]; }); }""")
        self.assertTrue(all(i >= 0 for _, i, _ in order), order)
        self.assertEqual([i for _, i, _ in order], sorted(i for _, i, _ in order), order)
        xs = [x for _, _, x in order]; self.assertEqual(xs, sorted(xs), order)
        # Wrap only acts on Source: hidden elsewhere, present in Source.
        self.assertFalse(any("Wrap" in t for t in self.visible_labels(p)))
        self.assertFalse(self.row2_state(p).get("visible"), "format row must not show in Preview")

    # REG-MD-TOOLBAR-COMPACT
    def test_reg_row1_is_compact_and_phone_targets_stay_44(self):
        p = self.page(); self.open_md(p)
        h = p.locator("#panelSharedToolbar .panel-shared-row1").bounding_box()["height"]
        self.assertLessEqual(h, 38, f"row 1 height {h}")
        self.assertGreaterEqual(h, 30)
        for w in (900, 390):
            p.set_viewport_size({"width": w, "height": 800}); p.wait_for_timeout(500)
            row = p.locator("#panelSharedToolbar .panel-shared-row1")
            self.assertTrue(row.is_visible(), w)
            ys = p.evaluate("""() => [...document.querySelectorAll('#panelSharedToolbar .panel-shared-row1 button')]
                .filter(b => b.getClientRects().length).map(b => Math.round(b.getBoundingClientRect().y))""")
            self.assertEqual(len(set(ys)), 1, f"row 1 must stay one line at {w}: {ys}")
            if w == 390:
                hs = p.evaluate("""() => [...document.querySelectorAll('#panelSharedToolbar .panel-shared-row1 button')]
                    .filter(b => b.getClientRects().length).map(b => Math.round(b.getBoundingClientRect().height))""")
                self.assertTrue(all(x >= 44 for x in hs), hs)
            sb = p.locator("#statusBar, .status-bar").first.bounding_box()
            if sb:
                self.assertGreaterEqual(sb["y"] + sb["height"], 0)
                ib = p.locator("#paneAContainer .panel-content iframe").bounding_box()
                self.assertLessEqual(ib["y"] + ib["height"], sb["y"] + 1, f"iframe covers status bar at {w}")

    # REG-MD-TOOLBAR-ROW2-MODES
    def test_reg_format_row_only_in_edit(self):
        p = self.page(); self.open_md(p, mode="visual")
        self.wait_row2(p, True)
        p.locator("#panelSharedToolbar [data-shared-md-mode='source']").click()
        self.wait_row2(p, False)
        p.locator("#panelSharedToolbar [data-shared-md-mode='preview']").click()
        self.wait_row2(p, False)
        p.locator("#panelSharedToolbar [data-shared-md-mode='visual']").click()
        self.wait_row2(p, True)
        # Source: Wrap acts there, so it shows; buttons really work (click toggles the stored flag).
        p.locator("#panelSharedToolbar [data-shared-md-mode='source']").click()
        p.wait_for_function("() => [...document.querySelectorAll('#panelSharedToolbar button')].some(b => b.textContent.includes('Wrap') && b.getClientRects().length)")
        before = p.evaluate("() => localStorage.getItem('lantern-md-source-wrap')")
        p.locator("#panelSharedToolbar [data-shared-md-wrap]").click()
        p.wait_for_timeout(200)
        self.assertNotEqual(before, p.evaluate("() => localStorage.getItem('lantern-md-source-wrap')"))

    # REG-MD-TOOLBAR-SCROLL
    def test_reg_format_row_hides_on_scroll_down_returns_on_small_up(self):
        p = self.page(); self.open_md(p, mode="visual")
        self.wait_row2(p, True)
        row1 = p.locator("#panelSharedToolbar .panel-shared-row1")
        self.wheel_over_frame(p, 300)
        self.wait_row2(p, False)
        self.assertTrue(row1.is_visible(), "row 1 never hides")
        p.wait_for_timeout(400)
        self.wheel_over_frame(p, -40)
        self.wait_row2(p, True)
        self.assertTrue(row1.is_visible())
        p.wait_for_timeout(400)  # scroll events right after a toggle are ignored by design
        self.wheel_over_frame(p, 400)
        self.wait_row2(p, False)
        p.wait_for_timeout(400)
        self.wheel_over_frame(p, -4000)
        self.wait_row2(p, True)

    def test_reg_format_row_returns_on_real_up_wheel_after_layout_resets_top(self):
        p = self.page()
        self.open_md(p, mode="visual")
        self.wait_row2(p, True)
        # Reproduce the observed iframe relayout: the scroll is reset as the
        # toolbar collapses, before its ignore window has expired.
        p.evaluate("""() => {
          const r = document.getElementById('panelSharedFormatRow');
          const frame = document.querySelector('#paneAContainer .panel-content iframe');
          const observer = new MutationObserver(() => {
            if (!r.classList.contains('is-collapsed')) return;
            observer.disconnect();
            frame.contentWindow.scrollTo(0, 0);
          });
          observer.observe(r, {attributes: true, attributeFilter: ['class']});
        }""")
        self.wheel_over_frame(p, 300)
        self.wait_row2(p, False)
        p.wait_for_function("""() => {
          const frame = document.querySelector('#paneAContainer .panel-content iframe');
          return frame.contentDocument.scrollingElement.scrollTop <= 4;
        }""")
        self.assertFalse(self.row2_state(p)["visible"])
        self.wheel_over_frame(p, -40)
        self.wait_row2(p, True)

    # REG-MD-TOOLBAR-NO-OSCILLATION
    def test_reg_format_row_does_not_oscillate_at_document_bottom(self):
        p = self.page(); self.open_md(p, mode="visual")
        self.wait_row2(p, True)
        p.evaluate("""() => { window.__r2log = []; let last = null; const f = () => {
            const r = document.querySelector('#panelSharedFormatRow'); const b = r && r.getBoundingClientRect();
            const v = !!r && !r.hidden && b.height > 8; if (v !== last) { window.__r2log.push(v); last = v; }
            requestAnimationFrame(f); }; f(); }""")
        for _ in range(6):
            self.wheel_over_frame(p, 5000); p.wait_for_timeout(120)
        p.wait_for_timeout(1500)
        log = p.evaluate("() => window.__r2log")
        self.assertLessEqual(len(log), 2, f"row 2 flickered: {log}")
        self.assertEqual(log[-1], False, log)
        at_bottom = p.evaluate("""() => { const f = document.querySelector('#paneAContainer .panel-content iframe');
            const d = f.contentDocument.scrollingElement; return d.scrollHeight - d.clientHeight - d.scrollTop; }""")
        self.assertLessEqual(at_bottom, 4, "document is at the bottom")

    # REG-MD-TOOLBAR-SYMMETRIC
    def test_reg_pane_b_has_the_same_toolbar_behaviour(self):
        p = self.page()
        p.locator("#splitPaneBtn").click()
        p.wait_for_function("() => window.LanternSplitPanes.snapshot().open")
        self.open_md(p, "one.md", "A", "preview")
        self.open_md(p, "two.md", "B", "visual")
        p.mouse.click(*self._center(p, "#splitPaneB .panel-content iframe"))
        self.wait_row2(p, True)
        self.wheel_over_frame(p, 300, "B")
        self.wait_row2(p, False)
        p.wait_for_timeout(400)
        self.wheel_over_frame(p, -40, "B")
        self.wait_row2(p, True)
        self.assertEqual(p.locator("#panelSharedToolbar").count(), 1)
        for t in ("Save", "Version"):
            self.assertTrue(any(t in x for x in self.visible_labels(p)), t)
        self.assertTrue(p.locator("#panelSharedToolbar [data-shared-md-images]").is_visible())

    def _center(self, p, sel):
        b = p.locator(sel).bounding_box()
        return b["x"] + b["width"] / 2, b["y"] + 60

    # REG-MD-TOOLBAR-IMAGES: wait for the real toolbar interface; fail if it never mounts.
    def test_reg_image_button_reports_state(self):
        p = self.page(); self.open_md(p)
        fr = self.frame_of(p)
        fr.wait_for_function("() => typeof window.__lanternMdVisual?.toolbarState === 'function'")
        p.wait_for_function("() => /\\u{1F5BC}/u.test(document.querySelector('[data-shared-md-images]')?.textContent || '')")
        btn = p.locator("#panelSharedToolbar [data-shared-md-images]")
        self.assertTrue(btn.is_visible())
        self.assertTrue((btn.get_attribute("title") or "").strip())

    # REG-MD-TOOLBAR-POPOVERS: real clicks; the popovers live in this page, right under their button.
    def test_reg_version_and_image_popovers_open_under_their_buttons(self):
        p = self.page(); self.open_md(p)
        fr = self.frame_of(p)
        fr.wait_for_function("() => typeof window.__lanternMdVisual?.toggleToolPopover === 'function'")
        for sel in ("[data-shared-tool-pop='version']", "[data-shared-tool-pop='images']"):
            btn = p.locator("#panelSharedToolbar " + sel)
            btn.click()
            pop = p.locator(".md-tool-popover:visible").first
            pop.wait_for(timeout=4000)
            bb, pb = btn.bounding_box(), pop.bounding_box()
            self.assertGreaterEqual(pb["y"], bb["y"] + bb["height"] - 2, f"{sel} popover must sit below its button")
            self.assertLessEqual(abs(pb["x"] - bb["x"]), max(bb["width"], 260), sel)
            p.mouse.click(700, 500)  # outside press closes it
            p.wait_for_function("() => ![...document.querySelectorAll('.md-tool-popover')].some(e => e.getClientRects().length)")
        p.locator("#panelSharedToolbar [data-shared-tool-pop='version']").click()
        p.locator(".md-tool-popover:visible").first.wait_for(timeout=4000)
        p.keyboard.press("Escape")
        p.wait_for_function("() => ![...document.querySelectorAll('.md-tool-popover')].some(e => e.getClientRects().length)")
        self.assertTrue(p.locator("#panelSharedToolbar").is_visible(), "Esc closes the popover, not the file")

    # Screen check (owner's release gate): only writes files when LANTERN_TOOLBAR_SHOTS is set.
    def test_screenshots(self):
        out = os.environ.get("LANTERN_TOOLBAR_SHOTS")
        if not out:
            self.skipTest("set LANTERN_TOOLBAR_SHOTS=<dir> to write screenshots")
        Path(out).mkdir(parents=True, exist_ok=True)
        for w, h in ((1400, 850), (900, 800), (390, 800)):
            p = self.page(w, h); self.open_md(p, mode="preview")
            p.screenshot(path=f"{out}/preview-{w}.png")
            p.evaluate("() => LanternPanes.openInPanel('A','one.md',{kind:'markdown',mode:'visual'})")
            p.wait_for_timeout(1500); self.wait_row2(p, True)
            p.screenshot(path=f"{out}/edit-top-{w}.png")
            self.wheel_over_frame(p, 600); self.wait_row2(p, False); p.wait_for_timeout(500)
            p.screenshot(path=f"{out}/edit-scrolled-{w}.png")
            p.evaluate("() => LanternPanes.openInPanel('A','one.md',{kind:'markdown',mode:'source'})")
            p.wait_for_timeout(1800)
            p.screenshot(path=f"{out}/source-{w}.png")


if __name__ == "__main__":
    unittest.main()
