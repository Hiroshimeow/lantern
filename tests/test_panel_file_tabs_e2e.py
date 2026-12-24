"""REG-file-tabs (owner 2026-12-20): several files open as tabs in each pane.

Real clicks only: files are opened by clicking their cards, tabs by clicking their
chips, and the close buttons are pressed. Native dialogs are dismissed, so every
question must be answered in the page (LanternDialog).
"""
import os
import unittest

import tests.test_click_controls_reg_e2e as fixtures

CHIPS_A = "#paneAContainer .panel-file-tab"
CHIP_LABELS_JS = "(sel) => [...document.querySelectorAll(sel)].filter(c => !c.hidden).map(c => c.querySelector('.explorer-tab-label').textContent)"


@unittest.skipUnless(os.environ.get("LANTERN_E2E") == "1", "set LANTERN_E2E=1")
class PanelFileTabsE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ClickControlsRegE2E.setUpClass.__func__(cls)
        cls.addClassCleanup(fixtures.ClickControlsRegE2E.tearDownClass.__func__, cls)
        for n in range(1, 10):
            (cls.root / f"tab-{n:02d}.txt").write_text(f"file {n}\n")
        (cls.root / "tabs-one.txt").write_text("one\n")
        (cls.root / "tabs-two.txt").write_text("two\n")
        (cls.root / "tabs-three.txt").write_text("three\n")

    def page(self, width=1280, height=800):
        context = self.browser.new_context(viewport={"width": width, "height": height}, service_workers="block")
        self.addCleanup(context.close)
        page = context.new_page()
        page.set_default_timeout(10000)
        page.native, page.errors = [], []
        page.on("dialog", lambda d: (page.native.append(d.message), d.dismiss()))
        page.on("pageerror", lambda e: page.errors.append(str(e)))
        page.goto(self.base + "/", wait_until="domcontentloaded")
        page.wait_for_selector("#grid .card[data-rel]")
        return page

    def open_file(self, page, name):
        # While a file is shown the folder listing is hidden: go back to the folder.
        if not page.locator("#grid").is_visible():
            back = page.locator("#paneAHeadBackBtn")
            if back.is_visible():
                back.click()  # the ← in the tab row (phones and narrow screens)
            else:
                page.locator('#paneAContainer .explorer-tab.active:not(.panel-file-tab) [data-tab-switch]').first.click()
            page.wait_for_selector("#grid .card[data-rel]")
        page.locator(f'#grid .card[data-rel="{name}"] .card-main').click()
        page.wait_for_function(
            "(name) => [...document.querySelectorAll('#paneAContainer .panel-file-tab')]"
            ".some(c => !c.hidden && c.querySelector('.panel-file-tab-main').getAttribute('aria-label') === 'File ' + name)",
            arg=name,
        )

    def labels(self, page, pane="#paneAContainer"):
        return page.evaluate(CHIP_LABELS_JS, f"{pane} .panel-file-tab")

    def active_label(self, page, pane="#paneAContainer"):
        return page.evaluate(
            "(pane) => { const c = document.querySelector(pane + ' .panel-file-tab.active');"
            " return c ? c.querySelector('.explorer-tab-label').textContent : null; }",
            pane,
        )

    def test_reg_open_reuse_and_swap_between_file_tabs(self):
        page = self.page()
        self.open_file(page, "tabs-one.txt")
        self.open_file(page, "tabs-two.txt")
        self.assertEqual(self.labels(page), ["tabs-one.txt", "tabs-two.txt"])
        self.assertEqual(self.active_label(page), "tabs-two.txt")
        # Opening a file that is already a tab reuses that tab.
        self.open_file(page, "tabs-one.txt")
        self.assertEqual(self.labels(page), ["tabs-one.txt", "tabs-two.txt"])
        self.assertEqual(self.active_label(page), "tabs-one.txt")
        # Swapping by clicking the other chip shows that file in the viewer.
        page.locator(f'{CHIPS_A}:has-text("tabs-two.txt") .panel-file-tab-main').click()
        self.assertEqual(self.active_label(page), "tabs-two.txt")
        src = page.locator("#paneAContainer .panel-content iframe:not([hidden])").get_attribute("data-src")
        self.assertIn("tabs-two.txt", src)
        self.assertEqual(page.errors, [])
        self.assertEqual(page.native, [])

    def test_reg_ninth_file_evicts_the_least_recently_used_clean_tab(self):
        page = self.page()
        for n in range(1, 9):
            self.open_file(page, f"tab-{n:02d}.txt")
        self.assertEqual(len(self.labels(page)), 8)
        # Use tab-01 again so that tab-02 becomes the least recently used.
        page.locator(f'{CHIPS_A}:has-text("tab-01.txt") .panel-file-tab-main').click()
        self.open_file(page, "tab-09.txt")
        labels = self.labels(page)
        self.assertEqual(len(labels), 8, labels)
        self.assertNotIn("tab-02.txt", labels)
        self.assertIn("tab-01.txt", labels)
        self.assertEqual(self.active_label(page), "tab-09.txt")
        self.assertEqual(page.native, [])

    def test_reg_close_moves_to_the_neighbour_then_back_to_the_listing(self):
        page = self.page()
        for name in ("tabs-one.txt", "tabs-two.txt", "tabs-three.txt"):
            self.open_file(page, name)
        page.locator(f'{CHIPS_A}:has-text("tabs-two.txt") .panel-file-tab-close').click()
        self.assertEqual(self.labels(page), ["tabs-one.txt", "tabs-three.txt"])
        self.assertEqual(self.active_label(page), "tabs-three.txt", "right neighbour takes over")
        page.locator(f'{CHIPS_A}:has-text("tabs-three.txt") .panel-file-tab-close').click()
        self.assertEqual(self.active_label(page), "tabs-one.txt", "left neighbour when no right one")
        # Middle click closes too.
        page.locator(f'{CHIPS_A}:has-text("tabs-one.txt") .panel-file-tab-main').click(button="middle")
        page.wait_for_function("() => document.querySelectorAll('#paneAContainer .panel-file-tab:not([hidden])').length === 0")
        self.assertEqual(self.labels(page), [])
        self.assertTrue(page.locator("#grid").is_visible(), "the folder listing comes back")
        self.assertEqual(page.errors, [])

    def test_reg_close_clean_tab_while_previous_editor_navigation_is_pending(self):
        page = self.page()
        self.open_file(page, "tabs-one.txt")
        editor = "#paneAContainer .panel-content iframe"
        ready = "(v) => document.querySelector('#paneAContainer .panel-content iframe')?.contentDocument?.getElementById('editarea')?.value === v"
        page.wait_for_function(ready, arg="one\n")
        self.open_file(page, "tabs-two.txt")
        page.wait_for_function(ready, arg="two\n")
        target = "**/tabs-one.txt?edit=1&embedded=1"
        held = []
        def hold(route):
            held.append(route)
        page.route(target, hold)
        try:
            page.locator(f'{CHIPS_A}:has-text("tabs-two.txt") .panel-file-tab-close').click()
            self.assertEqual(self.active_label(page), "tabs-one.txt")
            # Playwright dispatches the held navigation while the old document remains.
            page.wait_for_function("(sel) => document.querySelector(sel)?.dataset.src.includes('tabs-one.txt')", arg=editor)
            page.locator(f'{CHIPS_A}:has-text("tabs-one.txt") .panel-file-tab-main').click(button="middle")
            state = page.evaluate("""(sel) => {
                const frame = document.querySelector(sel), doc = frame?.contentDocument;
                return {src:frame?.dataset.src, loadedSrc:frame?.dataset.loadedSrc,
                    url:doc?.URL, text:doc?.getElementById('editarea')?.value,
                    prompt:document.querySelector('dialog.ask-dialog')?.textContent};
            }""", editor)
            self.assertTrue(held, {"navigation_not_intercepted":state})
            self.assertEqual(self.labels(page), [], state)
            self.assertTrue(page.locator("#grid").is_visible(), state)
            self.assertEqual(page.locator("dialog.ask-dialog").count(), 0, state)
            self.assertEqual((self.root/"tabs-one.txt").read_text(), "one\n")
            self.assertEqual((self.root/"tabs-two.txt").read_text(), "two\n")
            self.assertEqual(page.errors, [])
            self.assertEqual(page.native, [])
        finally:
            for route in held:
                try: route.continue_()
                except Exception: pass
            page.unroute(target, hold)

    def test_reg_unsaved_text_survives_a_swap_and_is_asked_before_it_closes(self):
        page = self.page()
        self.open_file(page, "tabs-one.txt")
        editor = page.frame_locator("#paneAContainer .panel-content iframe").locator("#editarea")
        editor.wait_for()
        editor.fill("typed but not saved\n")
        self.open_file(page, "tabs-two.txt")
        self.assertEqual(self.labels(page), ["tabs-one.txt", "tabs-two.txt"])
        page.locator(f'{CHIPS_A}:has-text("tabs-one.txt") .panel-file-tab-main').click()
        editor = page.frame_locator("#paneAContainer .panel-content iframe").locator("#editarea")
        editor.wait_for()
        page.wait_for_function(
            "() => document.querySelector('#paneAContainer .panel-content iframe')"
            "?.contentDocument?.getElementById('editarea')?.value === 'typed but not saved\\n'"
        )
        # Closing the dirty tab asks first; Cancel keeps it.
        page.locator(f'{CHIPS_A}:has-text("tabs-one.txt") .panel-file-tab-close').click()
        dialog = page.locator("dialog.ask-dialog")
        dialog.wait_for()
        self.assertIn("unsaved", dialog.inner_text())
        dialog.get_by_role("button", name="Cancel").click()
        dialog.wait_for(state="detached")
        self.assertEqual(self.labels(page), ["tabs-one.txt", "tabs-two.txt"])
        # Discard closes it.
        page.locator(f'{CHIPS_A}:has-text("tabs-one.txt") .panel-file-tab-close').click()
        page.locator("dialog.ask-dialog").wait_for()
        page.locator("dialog.ask-dialog").get_by_role("button", name="Discard").click()
        page.locator("dialog.ask-dialog").wait_for(state="detached")
        self.assertEqual(self.labels(page), ["tabs-two.txt"])
        self.assertEqual(page.native, [])
        self.assertEqual(page.errors, [])

    DROP_JS = """([sel, paths]) => {
        const dt = new DataTransfer();
        dt.setData('application/x-lantern-paths', window.LanternDragDrop.encodePayload(paths));
        const el = document.querySelector(sel);
        const fire = type => el.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: dt }));
        fire('dragenter'); fire('dragover');
        fire('drop');
    }"""

    def test_reg_drop_file_on_the_tab_strip_opens_a_file_tab_and_moves_nothing(self):
        page = self.page()
        page.evaluate(self.DROP_JS, ["#explorerTabsBar", [{"path": "tabs-two.txt", "isDir": False}]])
        page.wait_for_function(
            "() => [...document.querySelectorAll('#paneAContainer .panel-file-tab')]"
            ".some(c => !c.hidden && c.querySelector('.panel-file-tab-main').getAttribute('aria-label') === 'File tabs-two.txt')"
        )
        self.assertTrue((self.root / "tabs-two.txt").is_file(), "a drop on a tab strip never moves the file")
        self.assertEqual(page.locator("dialog.ask-dialog").count(), 0)
        self.assertEqual(page.errors, [])

    def test_reg_file_tabs_are_per_pane(self):
        page = self.page()
        page.locator("#splitPaneBtn").click()
        page.wait_for_selector("#splitPaneGrid .split-item")
        self.open_file(page, "tabs-one.txt")
        page.locator('#splitPaneGrid .split-item[data-rel="tabs-two.txt"]').click()
        page.wait_for_function(
            "() => [...document.querySelectorAll('#splitPaneB .panel-file-tab')].some(c => !c.hidden)"
        )
        self.assertEqual(self.labels(page, "#splitPaneB"), ["tabs-two.txt"])
        self.assertEqual(self.labels(page), ["tabs-one.txt"], "pane A keeps its own tabs")
        self.assertEqual(page.errors, [])

    def test_reg_preview_on_in_pane_b_shows_the_picture_on_the_right_and_keeps_the_listing(self):
        page = self.page()
        page.locator("#splitPaneBtn").click()
        page.wait_for_selector('#splitPaneGrid .split-item[data-rel="pic.png"]')
        page.locator("#previewPaneBtn").click()
        page.locator('#splitPaneGrid .split-item[data-rel="pic.png"]').click()
        page.wait_for_selector("#sidePreviewBody .side-fit-bg")
        self.assertTrue(page.locator("#sidePreview").is_visible())
        self.assertTrue(page.locator("#splitPaneGrid").is_visible(), "pane B keeps its listing")
        self.assertEqual(page.locator("#splitPaneB .panel-file-tab:not([hidden])").count(), 0,
                         "preview does not open a file tab in pane B")
        self.assertEqual(page.errors, [])

    def test_reg_file_tabs_survive_a_reload(self):
        page = self.page()
        self.open_file(page, "tabs-one.txt")
        self.open_file(page, "tabs-two.txt")
        page.reload(wait_until="domcontentloaded")
        page.wait_for_function("() => document.querySelectorAll('#paneAContainer .panel-file-tab').length === 2")
        self.assertEqual(self.labels(page), ["tabs-one.txt", "tabs-two.txt"])
        self.assertEqual(self.active_label(page), "tabs-two.txt")
        self.assertEqual(page.errors, [])

    def test_reg_one_file_session_from_the_old_format_becomes_one_tab(self):
        page = self.page()
        page.evaluate(
            """() => {
              sessionStorage.removeItem('lantern:panel-tabs:v2');
              sessionStorage.setItem('lantern:panel-content:v1', JSON.stringify({
                A: { path: 'tabs-three.txt', kind: 'text', mode: 'preview', showing: true },
                B: null }));
            }"""
        )
        page.reload(wait_until="domcontentloaded")
        page.wait_for_function("() => document.querySelectorAll('#paneAContainer .panel-file-tab').length === 1")
        self.assertEqual(self.labels(page), ["tabs-three.txt"])
        stored = page.evaluate("() => ({ v2: sessionStorage.getItem('lantern:panel-tabs:v2'), v1: sessionStorage.getItem('lantern:panel-content:v1') })")
        self.assertIsNotNone(stored["v2"])
        self.assertIsNone(stored["v1"], "the old record is retired once the new one is written")


if __name__ == "__main__":
    unittest.main()
