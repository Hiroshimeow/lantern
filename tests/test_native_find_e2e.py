"""REG-native-find (owner 2026-12-20): Ctrl+F and Ctrl+K belong to the browser.

The gallery used to call preventDefault on Ctrl/Cmd+F and Ctrl/Cmd+K and open its own
search, so the browser's find bar never appeared in the gallery or in .md/.txt files.
A window bubble listener runs after the page's own handlers, so it reports whether any
app handler cancelled the key. The browser find must stay available: defaultPrevented
must be false and the app's search must not open.
"""
import os
import unittest

import tests.test_click_controls_reg_e2e as fixtures

# Capture at window runs first; the final defaultPrevented is read after dispatch ends.
RECORD_JS = """() => {
  window.__findProbe = null;
  window.addEventListener('keydown', (e) => {
    if (!(e.ctrlKey || e.metaKey)) return;
    setTimeout(() => { window.__findProbe = { key: e.key, prevented: e.defaultPrevented }; }, 0);
  }, true);
}"""


@unittest.skipUnless(os.environ.get("LANTERN_E2E") == "1", "set LANTERN_E2E=1")
class NativeFindE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ClickControlsRegE2E.setUpClass.__func__(cls)
        cls.addClassCleanup(fixtures.ClickControlsRegE2E.tearDownClass.__func__, cls)

    def page(self, path="/", width=1280, height=800):
        context = self.browser.new_context(viewport={"width": width, "height": height}, service_workers="block")
        self.addCleanup(context.close)
        page = context.new_page()
        page.set_default_timeout(10000)
        page.native, page.errors = [], []
        page.on("dialog", lambda d: (page.native.append(d.message), d.dismiss()))
        page.on("pageerror", lambda e: page.errors.append(str(e)))
        page.goto(self.base + path, wait_until="domcontentloaded")
        return page

    def probe_after(self, page, keys, frame=None):
        target = frame or page
        target.evaluate(RECORD_JS)
        page.keyboard.press(keys)
        page.wait_for_timeout(100)
        return target.evaluate("() => window.__findProbe")

    def test_reg_gallery_ctrl_f_and_ctrl_k_reach_the_browser(self):
        (self.root / "findme.txt").write_text("hello")
        page = self.page("/")
        page.wait_for_selector("#grid .card[data-rel]")
        for key in ("Control+f", "Control+k", "Meta+f"):
            with self.subTest(key=key):
                probe = self.probe_after(page, key)
                self.assertIsNotNone(probe, "the key event reached the window")
                self.assertFalse(probe["prevented"], f"{key} must not be cancelled by the app")
                self.assertFalse(page.evaluate("() => document.body.classList.contains('search-mode')"))
        self.assertEqual(page.native, [])
        self.assertEqual(page.errors, [])

    def test_reg_slash_still_opens_the_app_search(self):
        page = self.page("/")
        page.wait_for_selector("#grid .card[data-rel]")
        page.locator("body").click(position={"x": 5, "y": 5})
        page.keyboard.press("/")
        self.assertTrue(page.evaluate("() => document.activeElement?.id === 'q'"))

    def test_reg_txt_editor_ctrl_f_reaches_the_browser(self):
        (self.root / "notes.txt").write_text("alpha\nbeta\n")
        page = self.page("/notes.txt?edit=1")
        page.wait_for_selector("#editarea")
        page.locator("#editarea").click()
        probe = self.probe_after(page, "Control+f")
        self.assertIsNotNone(probe, "the key event reached the window")
        self.assertFalse(probe["prevented"], "the TXT editor must not cancel Ctrl+F")
        self.assertEqual(page.errors, [])

    def test_reg_markdown_source_ctrl_f_reaches_the_browser(self):
        page = self.page("/")
        page.locator('#grid .card[data-rel="alpha.md"] .card-main').click()
        page.wait_for_selector("#paneAContainer .panel-content iframe:not([hidden])")
        frame = page.frame_locator("#paneAContainer .panel-content iframe")
        frame.locator("article.md-preview, .md-docx-surface").first.wait_for()
        page.locator("#panelSharedToolbar button", has_text="Source").first.click()
        editor = frame.locator(".cm-content").first
        editor.wait_for()
        editor.click()
        doc = next(f for f in page.frames if "plugin/preview" in f.url)
        probe = self.probe_after(page, "Control+f", frame=doc)
        self.assertIsNotNone(probe, "the key event reached the window")
        self.assertFalse(probe["prevented"], "the Markdown source editor must not cancel Ctrl+F")
        self.assertEqual(doc.locator(".cm-search").count(), 0, "CodeMirror's own search panel must not open")
        self.assertEqual(page.errors, [])


if __name__ == "__main__":
    unittest.main()
