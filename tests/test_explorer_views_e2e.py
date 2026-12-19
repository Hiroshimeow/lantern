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

    def test_reg_list_cache_is_used_again(self):
        """A leftover call once made every cached listing fail silently."""
        page = self.page()
        page.wait_for_function("() => Object.keys(sessionStorage).some(k => k.startsWith('lanDrive:list:/:'))")


if __name__ == "__main__":
    unittest.main()
