"""Owner bugs 2026-12-20: Save, Version, Image and typing inside a Markdown panel.

Run: LANTERN_E2E=1 python -m unittest tests.test_md_pane_save_version_e2e -v
"""
from __future__ import annotations

import os
import time
import unittest

from tests import test_lantern10_regressions_e2e as _l10

STATE = """() => { const v = window.__lanternMdVisual, s = v.state; return {
  mode: s.mode, hunks: (s.hunks || []).length, dirty: s.dirty, saving: s.saving,
  conflict: s.conflict, loading: s.loading, text: s.ackedText, ...v.toolbarState() }; }"""


@unittest.skipUnless(os.environ.get("LANTERN_E2E") == "1", "set LANTERN_E2E=1")
class MarkdownPaneSaveVersionE2E(unittest.TestCase):
    setUpClass = classmethod(_l10.Lantern10RegressionsE2E.setUpClass.__func__)
    tearDownClass = classmethod(_l10.Lantern10RegressionsE2E.tearDownClass.__func__)
    page = _l10.Lantern10RegressionsE2E.page
    frame_of = _l10.Lantern10RegressionsE2E.frame_of

    def open(self, name, text, *, panel="A", width=1400, lock="on"):
        """Open a document whose accepted baseline is `text`."""
        import urllib.request
        self.file = self.root / name
        self.file.write_bytes(text.encode())
        urllib.request.urlopen(f"{self.base}/api/work?p={name}&paneInstanceId=11111111-1111-4111-8111-111111111111").read()
        p = self.page(width, 850)
        self.errors = []
        p.on("pageerror", lambda e: self.errors.append(str(e)))
        p.evaluate("(v) => sessionStorage.setItem('lantern-md-lock', v)", lock)
        return p

    def show(self, p, name, panel="A"):
        p.evaluate("([panel, name]) => LanternPanes.openInPanel(panel, name, {kind:'markdown'})", [panel, name])
        deadline = time.time() + 20
        while time.time() < deadline:
            f = next((f for f in p.frames if "embedded=1" in f.url and name in f.url), None)
            if f and f.evaluate("() => Boolean(window.__lanternMdVisual?.toolbarState)"):
                f.wait_for_function("() => window.__lanternMdVisual.state.version")
                return f
            p.wait_for_timeout(100)
        self.fail("document did not open")

    def until(self, f, what, check, seconds=6):
        deadline = time.time() + seconds
        while time.time() < deadline:
            state = f.evaluate(STATE)
            if check(state):
                return state
            time.sleep(.05)
        self.fail(f"{what}: {f.evaluate(STATE)}")

    def button(self, p, text):
        return p.locator("#panelSharedToolbar button", has_text=text).first

    def mode(self, p, f, mode):
        p.locator(f'#panelSharedToolbar [data-shared-md-mode="{mode}"]').click()
        self.until(f, mode, lambda s: s["mode"] == mode and not s["loading"])

    def test_reg_save_accepts_a_change_made_outside_the_panel(self):
        p = self.open("ext.md", "# Ext\n\nalpha\n\nbeta\n")
        self.file.write_bytes(b"# Ext\n\nalpha by bot\n\nbeta\n")
        f = self.show(p, "ext.md")
        self.until(f, "diff", lambda s: s["hunks"] == 1)
        p.wait_for_timeout(1500)  # Lock must not accept somebody else's change by itself
        self.assertEqual(f.evaluate(STATE)["hunks"], 1)
        self.button(p, "Save").click()
        self.until(f, "saved", lambda s: not s["hunks"] and not s["dirty"] and not s["saving"], 8)

    def test_reg_lock_toggle_does_not_accept_outside_diff(self):
        name = "toggle.md"
        p = self.open(name, "# Toggle\n\nalpha\n\nmiddle\n\nomega\n", lock="off")
        f = self.show(p, name)
        self.mode(p, f, "source")
        outside = b"# Toggle\n\nalpha by outside\n\nmiddle\n\nomega\n"
        self.file.write_bytes(outside)
        self.until(f, "outside diff", lambda s: s["hunks"] == 1)
        lock = p.locator("#panelSharedToolbar .md-lock-btn")
        lock.click()
        self.assertEqual(lock.get_attribute("aria-pressed"), "true")
        p.wait_for_timeout(1800)
        self.assertEqual(f.evaluate(STATE)["hunks"], 1,
                         "Lock toggle alone must not accept green outside changes")
        self.assertEqual(self.file.read_bytes(), outside)

        f.locator(".cm-content").click()
        p.keyboard.press("Control+End")
        p.keyboard.type("MINE")
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and self.file.read_bytes() == outside:
            p.wait_for_timeout(100)
        self.assertEqual(self.file.read_bytes(), outside + b"MINE")
        self.until(f, "green diff retained after Lock-on typing", lambda s: s["hunks"] == 1)
        self.button(p, "Save").click()
        self.until(f, "explicitly accepted", lambda s: not s["hunks"] and not s["dirty"])
        self.assertEqual(self.file.read_bytes(), outside + b"MINE")
        self.assertEqual(self.errors, [])

    def test_reg_undo_all_reverts_a_change_made_outside_the_panel(self):
        # Owner decision (Dec 2026): "Undo All" is gone. The outside change stays a pending
        # diff, nothing on disk is reverted behind the user's back, and Version keeps history.
        p = self.open("undoext.md", "# Ext\n\nalpha\n")
        self.file.write_bytes(b"# Ext\n\nalpha by bot\n")
        f = self.show(p, "undoext.md")
        self.until(f, "diff", lambda s: s["hunks"] == 1)
        self.assertEqual(f.locator("#mdStickyDiffBar button", has_text="Undo All").count(), 0)
        self.assertEqual(f.locator("#mdStickyDiffBar button", has_text="Accept All").count(), 1)
        p.wait_for_timeout(500)
        self.assertEqual(f.evaluate(STATE)["hunks"], 1)
        self.assertEqual(self.file.read_bytes(), b"# Ext\n\nalpha by bot\n")

    def test_reg_source_typing_after_a_save_is_saved_again(self):
        p = self.open("again.md", "# Again\n\nalpha\n")
        f = self.show(p, "again.md")
        self.mode(p, f, "source")
        for word in ("first", "second"):
            f.locator(".cm-content").click()
            p.keyboard.press("Control+End")
            p.keyboard.type(word + " ")
            self.until(f, word, lambda s, w=word: w in s["text"])
            self.until(f, word + " autosynced", lambda s: not s["hunks"] and not s["dirty"])
            self.assertIn(word, self.file.read_text())
        self.assertFalse(f.evaluate(STATE)["conflict"])
        self.assertEqual(self.errors, [])  # every key used to throw in the Source editor

    def test_reg_typing_merges_with_an_outside_change_elsewhere(self):
        p = self.open("merge.md", "# Merge\n\nalpha\n\n" + "filler\n\n" * 5 + "omega\n", lock="off")
        f = self.show(p, "merge.md")
        self.mode(p, f, "source")
        f.locator(".cm-content").click()
        p.keyboard.press("Control+End")
        p.keyboard.type("mine")
        self.until(f, "staged", lambda s: "mine" in s["text"])
        self.file.write_bytes(self.file.read_bytes().replace(b"alpha", b"alpha by bot"))
        self.button(p, "Save").click()
        self.until(f, "saved", lambda s: not s["hunks"] and not s["dirty"] and not s["saving"])
        text = self.file.read_text()
        self.assertIn("alpha by bot", text)
        self.assertIn("mine", text)

    def test_reg_first_key_after_an_unseen_outside_change_is_written_once(self):
        p = self.open("unseen.md", "# Unseen\n\nalpha\n\nmiddle\n\nomega\n", lock="off")
        f = self.show(p, "unseen.md")
        self.mode(p, f, "source")
        self.file.write_bytes(b"# Unseen\n\nalpha by bot\n\nmiddle\n\nomega\n")
        f.locator(".cm-content").click()
        p.keyboard.press("Control+End")
        p.keyboard.type("mine")
        self.until(f, "merged", lambda s: "mine" in s["text"] and "by bot" in s["text"])
        self.button(p, "Save").click()
        self.until(f, "saved", lambda s: not s["hunks"] and not s["dirty"] and not s["saving"])
        self.assertEqual(self.file.read_text(), "# Unseen\n\nalpha by bot\n\nmiddle\n\nomega\nmine")

    def test_reg_unknown_stale_base_keeps_source_recovery_and_external_bytes(self):
        import hashlib
        import json
        import urllib.request
        name = "stale-unknown.md"
        p = self.open(name, "# Stale\n\nalpha original\n", lock="on")
        observer = f"{self.base}/api/work?p={name}&paneInstanceId=22222222-2222-4222-8222-222222222222"
        b = b"# Stale\n\nalpha observed\n"
        c = b"# Stale\n\nalpha external\n"
        self.file.write_bytes(b)
        with urllib.request.urlopen(observer) as response:
            self.assertEqual(json.load(response)["realVersion"], hashlib.sha256(b).hexdigest())
        f = self.show(p, name)
        self.mode(p, f, "source")
        self.until(f, "observed base", lambda s: "alpha observed" in s["text"])
        requests = []
        responses = []
        p.on("response", lambda res: responses.append(res.status)
             if "/api/work/patch" in res.url else None)

        # Interpose the file change immediately before the first real editor
        # patch, not by sleeping or changing the app. An independent observer
        # makes the version window coalesce B into C before the stale patch.
        def outside_edit(route):
            if not requests:
                requests.append(route.request.post_data_json)
                self.file.write_bytes(c)
                with urllib.request.urlopen(observer) as response:
                    self.assertEqual(json.load(response)["realVersion"], hashlib.sha256(c).hexdigest())
            route.continue_()

        p.route("**/api/work/patch", outside_edit)
        try:
            f.locator(".cm-content").click()
            p.keyboard.press("Control+End")
            p.keyboard.press("ArrowUp")
            p.keyboard.press("End")
            p.keyboard.insert_text(" mine")
            self.until(f, "conflict reported", lambda s: s["conflict"], 12)
            self.assertEqual(requests[0]["baseVersion"], hashlib.sha256(b).hexdigest())
            self.assertIn(409, responses)
            self.assertEqual(self.file.read_bytes(), c)
            self.assertIn("alpha observed mine", f.locator(".cm-content").inner_text())
            recovered = f.evaluate("""() => new Promise((resolve, reject) => {
              const request = indexedDB.open('lantern-md-drafts', 1);
              request.onerror = () => reject(request.error);
              request.onsuccess = () => {
                const db = request.result;
                const tx = db.transaction('drafts','readonly');
                const get = tx.objectStore('drafts').getAll();
                get.onsuccess = () => { db.close(); resolve(get.result); };
                get.onerror = () => reject(get.error);
              };
            })""")
            self.assertTrue(any("alpha observed mine" in row.get("content", "") for row in recovered))
            self.assertEqual(self.errors, [])
        finally:
            p.unroute("**/api/work/patch", outside_edit)

    def test_reg_overlapping_edits_are_kept_and_reported(self):
        p = self.open("over.md", "# Over\n\nalpha\n", lock="off")
        f = self.show(p, "over.md")
        self.mode(p, f, "source")
        f.locator(".cm-content").click()
        p.keyboard.press("Control+End")
        p.keyboard.press("ArrowUp")
        p.keyboard.press("End")
        p.keyboard.type(" mine")
        self.until(f, "staged", lambda s: "alpha mine" in s["text"])
        self.file.write_bytes(b"# Over\n\nalpha bot\n")
        self.button(p, "Save").click()
        state = self.until(f, "reported", lambda s: s["status"]["kind"] == "error")
        self.assertIn("same lines", state["status"]["text"])
        self.assertEqual(self.file.read_bytes(), b"# Over\n\nalpha bot\n")
        self.assertIn("alpha mine", f.evaluate("() => window.__lanternMdVisual.state.ackedText"))

    def check_version(self, width, panel):
        name = f"ver{width}{panel}.md"
        p = self.open(name, "# Ver\n\nold text\n", width=width)
        if panel == "B":
            p.evaluate("() => window.LanternSplitPanes.open('')")
        f = self.show(p, name, panel)
        self.file.write_bytes(b"# Ver\n\nnew text\n")
        self.until(f, "external", lambda s: s["hunks"] == 1, 15)
        self.button(p, "Save").click()
        self.until(f, "saved", lambda s: not s["hunks"] and not s["dirty"])
        button = self.button(p, "Version")
        button.scroll_into_view_if_needed()
        button.click()
        item = p.locator(".md-tool-popover .md-version-time-btn:not(.is-current)").first
        item.wait_for(state="visible")
        b, menu = button.bounding_box(), p.locator("#mdVersionDiffMenu:visible").bounding_box()
        self.assertLess(menu["y"] - (b["y"] + b["height"]), 16, "popup sits right under its button")
        self.assertGreaterEqual(menu["y"], b["y"] + b["height"])
        self.assertTrue(abs(menu["x"] - b["x"]) < 12 or menu["x"] + menu["width"] >= width - 320, (b, menu))
        box = item.bounding_box()
        self.assertGreaterEqual(box["x"], 0)
        self.assertLessEqual(box["x"] + box["width"], width)
        item.click()
        self.until(f, "old version", lambda s: "old text" in s["text"])
        self.assertEqual(self.file.read_bytes(), b"# Ver\n\nold text\n")
        self.assertTrue(p.locator("#mdVersionDiffMenu").is_hidden())

    def test_reg_version_popup_under_button_and_restores(self):
        for width, panel in ((1400, "A"), (1400, "B"), (900, "A"), (390, "A")):
            with self.subTest(width=width, panel=panel):
                self.check_version(width, panel)

    def test_reg_image_button_reports_missing_and_unused(self):
        (self.root / "assets").mkdir(exist_ok=True)
        pixel = (self.root / "imgs" / "img000.png").read_bytes()
        (self.root / "assets" / "ok.png").write_bytes(pixel)
        (self.root / "assets" / "unused.png").write_bytes(pixel)
        p = self.open("img.md", "# Img\n\n![ok](assets/ok.png)\n\n![gone](assets/gone.png)\n")
        f = self.show(p, "img.md")
        state = self.until(f, "audit", lambda s: s["images"])
        self.assertEqual(state["images"]["missing"], 1)
        p.evaluate("""() => { const f = [...document.querySelectorAll('iframe')].find(x => x.src.includes('img.md'));
            f.contentWindow.__lanternMdVisual.toggleToolPopover('images', {left: 300, right: 360, top: -40, bottom: -10}); }""")
        p.locator("#mdImageAuditPopover .is-missing", has_text="gone.png").first.wait_for(state="visible")

    def test_reg_visual_edit_of_a_long_document_does_not_block(self):
        body = "".join(f"## Part {i}\n\nText {i} with **bold**, `code` and [link](x{i}.md).\n\n"
                       f"| a | b |\n| --- | --- |\n| {i} | y{i} |\n\n" for i in range(220))
        p = self.open("long.md", "# Long\n\nstart here\n\n" + body)
        f = self.show(p, "long.md")
        self.mode(p, f, "visual")
        ms = f.evaluate("""() => {
            const s = window.__lanternMdVisual.state, real = s.instance.getMarkdown();
            s.instance = Object.assign(Object.create(s.instance), {
                isCleanFromMount: () => false, getMarkdown: () => real.replace('start here', 'start now') });
            const t = performance.now();
            for (let i = 0; i < 6; i++) window.__lanternMdVisual.jumpToDiffHunk, window.__lanternMdVisual.reconcileVisualMarkdown(
                s.instance.getMarkdown(), s.ackedText);
            return (performance.now() - t) / 6; }""")
        print(f"REG visual reconcile {ms:.0f} ms")
        self.assertLess(ms, 60, "each edit re-reads the document several times")


if __name__ == "__main__":
    unittest.main()
