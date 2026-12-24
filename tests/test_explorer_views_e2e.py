"""Owner round 2026-12-19: Windows-like views, no Gallery mode, and Delete that works.

Native dialogs are always dismissed here, the way an embedded browser suppresses
them: every question must be asked inside the page.
"""
import os
import time
import unittest

import tests.test_click_controls_reg_e2e as fixtures

DAY = 86400


@unittest.skipUnless(os.environ.get("LANTERN_E2E") == "1", "set LANTERN_E2E=1")
class ExplorerViewsE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ClickControlsRegE2E.setUpClass.__func__(cls)
        cls.addClassCleanup(fixtures.ClickControlsRegE2E.tearDownClass.__func__, cls)

    def page(self, width=1280, height=800, path="/", init=None):
        context = self.browser.new_context(viewport={"width": width, "height": height}, service_workers="block")
        self.addCleanup(context.close)
        page = context.new_page()
        page.set_default_timeout(10000)
        page.native, page.errors = [], []
        page.on("dialog", lambda d: (page.native.append(d.message), d.dismiss()))
        page.on("pageerror", lambda e: page.errors.append(str(e)))
        if init:
            context.add_init_script(init)
        page.goto(self.base + path, wait_until="domcontentloaded")
        page.wait_for_selector("#grid .card[data-rel]")
        return page

    def tick(self, page, rel):
        card = page.locator(f'#grid .card[data-rel="{rel}"]')
        card.hover()
        card.locator(".check").click()

    def test_reg_delete_button_works_without_native_dialogs(self):
        for width, height in ((1280, 800), (900, 800), (390, 844)):
            with self.subTest(width=width):
                victim = self.root / f"delete-{width}.txt"
                victim.write_text("x")
                page = self.page(width, height)
                self.tick(page, victim.name)
                button = page.locator("button:visible", has_text="Delete").first
                button.click()
                dialog = page.locator("dialog.ask-dialog")
                self.assertIn(victim.name, dialog.inner_text())
                dialog.get_by_role("button", name="Cancel").click()
                dialog.wait_for(state="detached")
                self.assertTrue(victim.exists(), "Cancel keeps the file")
                button.click()
                dialog.locator(".btn.danger").click()
                page.locator(f'.card[data-rel="{victim.name}"]').wait_for(state="detached")
                self.assertFalse(victim.exists())
                self.assertEqual((page.native, page.errors), ([], []))

    def test_reg_delete_key_works_in_the_right_pane(self):
        victim = self.root / "delete-right.txt"
        victim.write_text("x")
        page = self.page()
        page.locator("#splitPaneBtn").click()
        item = page.locator(f'#splitPaneGrid .split-item[data-rel="{victim.name}"]')
        item.hover()
        item.locator(".split-check").click()
        page.keyboard.press("Delete")
        page.locator("dialog.ask-dialog .btn.danger").click()
        item.wait_for(state="detached")
        self.assertFalse(victim.exists())
        self.assertEqual(page.native, [])

    def test_reg_rename_in_page(self):
        (self.root / "old name.txt").write_text("x")
        page = self.page()
        self.tick(page, "old name.txt")
        page.locator("#renameBtn").click()
        field = page.locator("dialog.ask-dialog input")
        self.assertEqual(field.input_value(), "old name.txt")
        field.fill("new name.txt")
        field.press("Enter")
        page.wait_for_selector('.card[data-rel="new name.txt"]')
        self.assertTrue((self.root / "new name.txt").exists())
        self.assertFalse((self.root / "old name.txt").exists())
        self.assertEqual(page.native, [])

    def test_reg_view_three_in_both_panes_and_no_gallery(self):
        page = self.page()
        self.assertEqual(page.locator(".mode-toggle, #galleryFilterBar").count(), 0)
        self.assertEqual(page.get_by_role("button", name="Gallery", exact=True).count(), 0)
        page.locator("#splitPaneBtn").click()
        page.locator("#splitPaneGrid .split-item").first.wait_for()
        width = "s => document.querySelector(s).getBoundingClientRect().width"
        for pane, grid, icon in (("#paneAContainer", "#grid", ".fileicon"), ("#splitPaneB", "#splitPaneGrid", ".split-fileicon")):
            for view, size in (("details", 22), ("grid", 48), ("large", 104)):
                with self.subTest(pane=pane, view=view):
                    button = page.locator(f'{pane} .view-toggle button[data-view="{view}"]')
                    button.click()
                    page.wait_for_function("([g, v]) => document.querySelector(g).classList.contains('view-details') === (v === 'details')", arg=[grid, view])
                    self.assertAlmostEqual(page.evaluate(width, f"{grid} {icon}"), size, delta=1)
                    self.assertIn("active", button.get_attribute("class"))
        self.assertEqual(page.errors, [])

    def test_reg_old_saved_gallery_state_still_opens(self):
        page = self.page(init="""
          for (const k of ['lanDrive:appMode', 'lanDrive:mode']) localStorage.setItem(k, 'gallery');
          localStorage.setItem('lanDrive:view', 'list'); localStorage.setItem('lanDrive:mediaFilter', 'video');""")
        self.assertEqual(page.locator('#grid .card[data-rel="alpha.md"]').count(), 1)
        self.assertEqual(page.errors, [])

    def test_reg_details_groups_by_date_like_windows(self):
        folder = self.root / "dated"
        folder.mkdir()
        now = time.time()
        for name, age in (("today.txt", 0), ("yesterday.txt", 1), ("long ago.txt", 800)):
            (folder / name).write_text(name)
            os.utime(folder / name, (now - age * DAY,) * 2)
        page = self.page(path="/dated/")
        heads = page.locator("#grid .group-head:visible")
        page.locator('#subToolbar .view-toggle button[data-view="details"]').click()
        self.assertEqual(heads.count(), 0, "sorted by name: no date groups")
        page.locator("#sortSelect").select_option("mtime-desc")
        heads.first.wait_for()
        texts = heads.all_inner_texts()
        self.assertEqual(texts[:2], ["Today", "Yesterday"])
        self.assertEqual(len(texts), 3)
        page.locator('#subToolbar .view-toggle button[data-view="large"]').click()
        self.assertEqual(heads.count(), 0, "only Details shows the groups")
        self.assertEqual(page.errors, [])

    def test_reg_move_asks_before_it_moves(self):
        """Owner 2026-12-20: a move (even a touch drag) is confirmed; Cancel keeps the file."""
        (self.root / "ask-move.txt").write_text("x")
        page = self.page()
        self.tick(page, "ask-move.txt")
        page.locator("#moveBtn").click()
        ask = page.locator("dialog.ask-dialog")
        ask.locator("input").fill("sub-b")
        ask.locator(".btn.primary").click()
        ask.wait_for(state="visible")
        self.assertIn("Move 1 item to sub-b?", ask.inner_text())
        ask.get_by_role("button", name="Cancel").click()
        ask.wait_for(state="detached")
        time.sleep(0.5)
        self.assertTrue((self.root / "ask-move.txt").exists(), "Cancel keeps the file where it was")
        page.locator("#moveBtn").click()
        ask = page.locator("dialog.ask-dialog")
        ask.locator("input").fill("sub-b")
        ask.locator(".btn.primary").click()
        ask.locator(".btn.primary").click()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not (self.root / "sub-b" / "ask-move.txt").exists():
            time.sleep(0.1)
        self.assertTrue((self.root / "sub-b" / "ask-move.txt").exists())
        self.assertEqual(page.native, [])

    def test_reg_preview_on_shows_the_file_on_the_right_and_keeps_the_list(self):
        """Owner 2026-12-20: Preview is for looking. A picture or video goes to the right; the pane keeps its folder."""
        page = self.page()
        page.evaluate("togglePreviewPane()")
        page.locator('#grid .card[data-rel="pic.png"] .card-main').click()
        page.wait_for_selector("#sidePreview .side-fit-bg, #sidePreview img, #sidePreview video")
        self.assertEqual(page.locator("#paneAContainer.panel-showing-file").count(), 0,
                         "the pane still shows the folder, not the picture")
        self.assertGreater(page.locator("#grid .card[data-rel]").count(), 0)
        self.assertEqual(page.errors, [])

    def test_reg_preview_shows_markdown_and_code_as_text(self):
        """Owner 2026-12-20: .md and .txt previews used to show nothing."""
        page = self.page()
        page.evaluate("togglePreviewPane()")
        page.locator('#grid .card[data-rel="alpha.md"] .card-main').click()
        pre = page.locator("#sidePreview pre.side-text")
        pre.wait_for()
        page.wait_for_function("() => document.querySelector('#sidePreview pre.side-text').textContent.includes('hello')")
        self.assertIn("# Alpha", pre.inner_text())
        self.assertEqual(page.errors, [])

    def test_reg_phone_back_lives_in_the_tab_row(self):
        """Owner 2026-12-20: the breadcrumb 'Back' goes. (Later the same day: the tab-row ← goes
        too and Back becomes the first tile of the file grid, as large as a folder tile.)"""
        page = self.page(390, 844)
        page.evaluate("navigateToFolder('sub-a')")
        page.wait_for_function("() => currentPath() === 'sub-a'")
        self.assertEqual(page.locator(".crumbs a.crumb-back").count(), 0)
        self.assertEqual(page.locator("#paneAHeadBackBtn").count(), 0)
        tile = page.locator("#grid .card").first
        self.assertTrue(tile.evaluate("e => e.classList.contains('special-back')"))
        box = tile.bounding_box()
        self.assertGreaterEqual(min(box["width"], box["height"]), 44, box)
        page.locator('#grid .card[data-rel="sub-a/shot.png"] .card-main').click()
        page.wait_for_selector(".lantern-pane-head .panel-file-tab")
        tab = page.locator(".lantern-pane-head .panel-file-tab .explorer-tab-main").first.bounding_box()
        self.assertLessEqual(tab["height"], 36, f"tabs are compact on a phone: {tab}")

    def _paste_into(self, page, folder, key):
        page.keyboard.press(key)
        page.evaluate(f"navigateToFolder('{folder}')")
        page.wait_for_function(f"() => currentPath() === '{folder}'")
        page.keyboard.press("Control+V")

    def test_reg_touch_drag_move_asks_first(self):
        """Owner 2026-12-20: the drag path (submitTransfer) asks too; Cancel submits nothing."""
        victim = self.root / "drag-ask.txt"
        victim.write_text("x")
        page = self.page()
        page.evaluate("""() => { window.__submitted = 0; const o = window.LanternOperations; const s = o.submit.bind(o);
            o.submit = (...a) => { window.__submitted++; return s(...a); }; }""")
        page.evaluate("""() => { void window.LanternDragDrop.submitTransfer(
            { mode: 'move', paths: ['drag-ask.txt'], destination: 'sub-b' }); }""")
        ask = page.locator("dialog.ask-dialog")
        ask.wait_for(state="visible")
        self.assertIn("Move 1 item to sub-b?", ask.inner_text())
        ask.get_by_role("button", name="Cancel").click()
        ask.wait_for(state="detached")
        time.sleep(0.5)
        self.assertEqual(page.evaluate("window.__submitted"), 0)
        self.assertTrue(victim.exists())
        page.evaluate("""() => { void window.LanternDragDrop.submitTransfer(
            { mode: 'copy', paths: ['drag-ask.txt'], destination: 'sub-b' }); }""")
        time.sleep(0.5)
        self.assertEqual(page.locator("dialog.ask-dialog").count(), 0, "copy never asks")
        self.assertEqual(page.errors, [])

    def test_reg_cut_paste_move_asks_first(self):
        victim = self.root / "cut-ask.txt"
        victim.write_text("x")
        page = self.page()
        self.tick(page, victim.name)
        self._paste_into(page, "sub-b", "Control+X")
        ask = page.locator("dialog.ask-dialog")
        ask.wait_for(state="visible")
        self.assertEqual(page.locator("dialog.ask-dialog").count(), 1, "one dialog per move")
        ask.get_by_role("button", name="Cancel").click()
        ask.wait_for(state="detached")
        time.sleep(0.5)
        self.assertTrue(victim.exists(), "Cancel keeps the file")
        self.assertFalse((self.root / "sub-b" / victim.name).exists())

    def test_reg_copy_does_not_ask(self):
        victim = self.root / "copy-noask.txt"
        victim.write_text("x")
        page = self.page()
        self.tick(page, victim.name)
        self._paste_into(page, "sub-b", "Control+C")
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not (self.root / "sub-b" / victim.name).exists():
            self.assertEqual(page.locator("dialog.ask-dialog").count(), 0)
            time.sleep(0.1)
        self.assertTrue((self.root / "sub-b" / victim.name).exists())
        self.assertTrue(victim.exists())

    DROP_JS = """([sel, paths]) => {
        const dt = new DataTransfer();
        dt.setData('application/x-lantern-paths', window.LanternDragDrop.encodePayload(paths));
        const el = document.querySelector(sel);
        const fire = type => el.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: dt }));
        fire('dragenter'); fire('dragover');
        const hint = el.classList.contains('drop-open-tab');
        fire('drop');
        return hint;
    }"""

    def test_reg_drop_folder_on_tab_opens_a_tab_and_moves_nothing(self):
        page = self.page()
        before = page.locator(".explorer-tab").count()
        hint = page.evaluate(self.DROP_JS, ["#explorerTabsBar", [{"path": "sub-b", "isDir": True}]])
        self.assertTrue(hint, "the strip shows it opens, not moves")
        page.wait_for_function("n => document.querySelectorAll('.explorer-tab').length > n", arg=before)
        time.sleep(0.5)
        self.assertTrue((self.root / "sub-b").is_dir())
        self.assertEqual(page.locator("dialog.ask-dialog").count(), 0, "no move question: nothing moves")
        self.assertEqual(page.errors, [])

    def test_reg_pane_b_tab_strip_does_not_open_in_pane_a(self):
        page = self.page()
        page.locator("#splitPaneBtn").click()
        page.wait_for_selector("#paneBTabStrip")
        tabs_a = page.evaluate("window.LanternExplorerTabs.activeTab().path")
        count_a = page.locator("#explorerTabsList .explorer-tab").count()
        page.evaluate(self.DROP_JS, ["#paneBTabStrip", [{"path": "sub-b", "isDir": True}]])
        time.sleep(1)
        self.assertEqual(page.evaluate("window.LanternExplorerTabs.activeTab().path"), tabs_a)
        self.assertEqual(page.locator("#explorerTabsList .explorer-tab").count(), count_a)
        self.assertTrue((self.root / "sub-b").is_dir())
        self.assertEqual(page.errors, [])

    def test_reg_desktop_tab_height_unchanged(self):
        page = self.page()
        box = page.locator(".explorer-tab-main:visible").first.bounding_box()
        self.assertEqual(round(box["height"]), 26)

    def test_reg_list_cache_is_used_again(self):
        """A leftover call once made every cached listing fail silently."""
        page = self.page()
        page.wait_for_function("() => Object.keys(sessionStorage).some(k => k.startsWith('lanDrive:list:/:'))")


if __name__ == "__main__":
    unittest.main()
