"""A document of several thousand lines through the one save path, in a real browser.

Open, type, Save, an outside edit, Save again, Lock on and off.  Screenshots go to
LANTERN_E2E_ARTIFACTS when set.

Run: LANTERN_E2E=1 python -m unittest tests.test_md_large_doc_e2e -v
"""
from __future__ import annotations

import os
import unittest
from pathlib import Path

from tests import test_md_pane_save_version_e2e as _suite

LINES = 6000


def big_text() -> str:
    parts = ["# Big\n\nfirst paragraph\n\n"]
    for i in range(LINES // 3):
        parts.append(f"## Part {i}\n\nline {i} of the big document\n\n")
    parts.append("last paragraph\n")
    return "".join(parts)


@unittest.skipUnless(os.environ.get("LANTERN_E2E") == "1", "set LANTERN_E2E=1")
class MarkdownLargeDocE2E(unittest.TestCase):
    # The helpers of the Save/Version suite, without re-running its tests.
    setUpClass = _suite.MarkdownPaneSaveVersionE2E.__dict__["setUpClass"]
    tearDownClass = _suite.MarkdownPaneSaveVersionE2E.__dict__["tearDownClass"]
    page = _suite.MarkdownPaneSaveVersionE2E.page
    frame_of = _suite.MarkdownPaneSaveVersionE2E.frame_of
    open = _suite.MarkdownPaneSaveVersionE2E.open
    show = _suite.MarkdownPaneSaveVersionE2E.show
    until = _suite.MarkdownPaneSaveVersionE2E.until
    button = _suite.MarkdownPaneSaveVersionE2E.button
    mode = _suite.MarkdownPaneSaveVersionE2E.mode

    def shot(self, p, name):
        out = os.environ.get("LANTERN_E2E_ARTIFACTS")
        if out:
            Path(out).mkdir(parents=True, exist_ok=True)
            p.screenshot(path=str(Path(out) / f"large_{name}.png"))

    def test_reg_large_document_open_type_save_outside_edit_save_lock(self):
        text = big_text()
        self.assertGreater(text.count("\n"), 5000)
        p = self.open("large.md", text, lock="off")
        f = self.show(p, "large.md")
        self.mode(p, f, "source")
        self.shot(p, "1_opened")

        # type, then Save with a real click: the file gets the text only now
        f.locator(".cm-content").click()
        p.keyboard.press("Control+Home")
        p.keyboard.type("MINE ")
        self.until(f, "staged", lambda s: "MINE " in s["text"])
        self.assertNotIn(b"MINE ", self.file.read_bytes())
        self.button(p, "Save").click()
        self.until(f, "saved", lambda s: not s["hunks"] and not s["dirty"] and not s["saving"], 15)
        self.assertTrue(self.file.read_text().startswith("MINE # Big"))
        self.shot(p, "2_saved")

        # an outside edit far away, then Save again: both survive
        self.file.write_bytes(self.file.read_bytes().replace(b"last paragraph", b"last paragraph by bot"))
        self.until(f, "outside change seen", lambda s: s["hunks"] == 1, 15)
        self.button(p, "Save").click()
        self.until(f, "saved again", lambda s: not s["hunks"] and not s["dirty"] and not s["saving"], 15)
        now = self.file.read_text()
        self.assertIn("MINE # Big", now)
        self.assertIn("last paragraph by bot", now)
        self.shot(p, "3_outside_saved")

        # Lock on: typed text reaches the file by itself; Lock off: it waits for Save
        lock = p.locator("#panelSharedToolbar .md-lock-btn")
        lock.click()
        self.assertEqual(lock.get_attribute("aria-pressed"), "true")
        f.locator(".cm-content").click()
        p.keyboard.press("Control+Home")
        p.keyboard.type("LOCKED ")
        for _ in range(60):
            if b"LOCKED " in self.file.read_bytes():
                break
            p.wait_for_timeout(100)
        self.assertIn(b"LOCKED ", self.file.read_bytes())
        self.shot(p, "4_lock_on")
        lock.click()
        self.assertEqual(lock.get_attribute("aria-pressed"), "false")
        f.locator(".cm-content").click()                       # the click on Lock moved focus to the button
        p.keyboard.press("Control+Home")
        p.keyboard.type("HELD ")
        p.wait_for_timeout(1200)
        self.assertNotIn(b"HELD ", self.file.read_bytes())
        self.button(p, "Save").click()
        for _ in range(100):                                  # the request is in flight after the click
            if b"HELD " in self.file.read_bytes():
                break
            p.wait_for_timeout(100)
        self.assertIn(b"HELD ", self.file.read_bytes())
        self.until(f, "saved held", lambda s: not s["dirty"] and not s["saving"], 15)
        self.shot(p, "5_lock_off_saved")
        self.assertEqual(self.errors, [])


if __name__ == "__main__":
    unittest.main()
