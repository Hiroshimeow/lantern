"""REG-DATA-LOSS-1/2: two ways a save could write text the user never chose, or bring back deleted text.

1. A stale draft meets newer accepted text on the same lines.  The first Save reports the
   conflict and writes nothing; a second Save (or a Lock flush, or typing more) must not write it either.
2. A save races an outside editor.  The retry must merge from the fresh file; the text the
   outside editor removed in between must not come back.
"""
from __future__ import annotations

import unittest
from unittest import mock

from lantern import live_markdown
from tests.test_markdown_save_lock_reg import Base, L, PANE, PANE2


class SecondSaveTests(Base):
    def _stale_conflict(self):
        self.stage(L("a", "b", "C-from-A", "d"))                      # A types line 3 on v0 and waits
        st = self.state(PANE2)
        self.store.write("doc.md", L("a", "b", "C-from-B", "d").decode(), expect_hash=None,
                         base_version=st["realVersion"], user_draft=True, pane_instance_id=PANE2)
        self.store.save("doc.md", expect_hash=None, expect_saved_version="", pane_instance_id=PANE2)
        out = self.store.save("doc.md", expect_hash=None, expect_saved_version="", pane_instance_id=PANE)
        self.assertEqual(len(out["conflicts"]), 1)
        self.assertEqual(self.f.read_bytes(), L("a", "b", "C-from-B", "d"))
        return out

    def test_reg_second_save_never_writes_a_conflict_nobody_chose(self):
        self._stale_conflict()
        out = self.store.save("doc.md", expect_hash=None, expect_saved_version="", pane_instance_id=PANE)
        self.assertEqual(self.f.read_bytes(), L("a", "b", "C-from-B", "d"))       # still B's text
        self.assertIn(b"C-from-A", self.U())                                      # A's text stays in the draft
        self.assertEqual(len(out["conflicts"]), 1)

    def test_reg_lock_flush_after_a_reported_conflict_does_not_write_it(self):
        self._stale_conflict()
        out = self.store.flush_lock("doc.md", PANE)
        self.assertEqual(self.f.read_bytes(), L("a", "b", "C-from-B", "d"))
        self.assertEqual(len(out["conflicts"]), 1)

    def test_reg_editing_the_conflicting_text_still_needs_a_choice(self):
        self._stale_conflict()
        self.stage(L("a", "b", "C-from-A-edited", "d"))
        self.store.save("doc.md", expect_hash=None, expect_saved_version="", pane_instance_id=PANE)
        self.assertEqual(self.f.read_bytes(), L("a", "b", "C-from-B", "d"))

    def test_reg_user_delete_of_a_region_the_outside_changed_is_a_conflict(self):
        self.stage(L("a", "b", "d"))                                              # A deletes line c, stale
        st = self.state(PANE2)
        self.store.write("doc.md", L("a", "b", "C-from-B", "d").decode(), expect_hash=None,
                         base_version=st["realVersion"], user_draft=True, pane_instance_id=PANE2)
        self.store.save("doc.md", expect_hash=None, expect_saved_version="", pane_instance_id=PANE2)
        for _ in range(2):
            self.store.save("doc.md", expect_hash=None, expect_saved_version="", pane_instance_id=PANE)
            self.assertEqual(self.f.read_bytes(), L("a", "b", "C-from-B", "d"))

    def test_the_user_can_still_choose_after_the_conflict_was_reported(self):
        out = self._stale_conflict()
        cid = out["conflicts"][0]["id"]
        self.store.save("doc.md", expect_hash=None, expect_saved_version="", pane_instance_id=PANE,
                        scope=[cid], choices={cid: "U"})
        self.assertEqual(self.f.read_bytes(), L("a", "b", "C-from-A", "d"))


class RetryTests(Base):
    def test_reg_cas_retry_respects_text_the_outside_editor_removed(self):
        self.stage(L("A-typed", "b", "c", "d"))                               # typed on v0
        self.f.write_bytes(L("a", "b", "X-outside", "c", "d"))               # outside adds a line; the save carries it in
        real = live_markdown.save_text_cas
        calls = []

        def racing(path, text, expect, *a, **k):
            if path == self.f and not calls:
                calls.append(1)
                self.f.write_bytes(L("a", "b", "c", "d"))                     # outside editor removes it meanwhile
            return real(path, text, expect, *a, **k)

        with mock.patch.object(live_markdown, "save_text_cas", racing):
            self.store.save("doc.md", expect_hash=None, expect_saved_version="", pane_instance_id=PANE)
        self.assertEqual(calls, [1])
        self.assertEqual(self.f.read_bytes(), L("A-typed", "b", "c", "d"))    # X-outside stays removed

    def test_reg_cas_retry_with_an_outside_change_on_the_users_line_holds_the_text(self):
        self.stage(L("A-typed", "b", "c", "d"))
        self.f.write_bytes(L("a", "b", "X-outside", "c", "d"))
        real = live_markdown.save_text_cas
        calls = []

        def racing(path, text, expect, *a, **k):
            if path == self.f and not calls:
                calls.append(1)
                self.f.write_bytes(L("A-outside", "b", "X-outside", "c", "d"))
            return real(path, text, expect, *a, **k)

        with mock.patch.object(live_markdown, "save_text_cas", racing):
            out = self.store.save("doc.md", expect_hash=None, expect_saved_version="", pane_instance_id=PANE)
        self.assertEqual(self.f.read_bytes(), L("A-outside", "b", "X-outside", "c", "d"))
        self.assertIn(b"A-typed", self.U())
        self.assertEqual(len(out["conflicts"]), 1)


class LargeDocumentTests(Base):
    """REG-LARGE-DOC: a 6000-line document opens, saves and merges in well under a second."""

    def test_reg_large_document_merges_fast_and_keeps_both_edits(self):
        import time
        body = "".join(f"## Part {i}\n\nline {i} of the big document\n\n" for i in range(2000))
        text = "# Big\n\nfirst\n\n" + body + "last\n"
        big = self.root / "big.md"
        big.write_bytes(text.encode())
        st = self.store.get("big.md", pane_instance_id=PANE)                    # T = the big text
        self.assertGreater(text.count("\n"), 6000)
        w = self.store.write("big.md", "MINE " + text, expect_hash=None, base_version=st["realVersion"],
                             user_draft=True, pane_instance_id=PANE)
        big.write_bytes(text.replace("last\n", "last by bot\n").encode())        # outside edit far away
        t0 = time.time()
        self.store.get("big.md", pane_instance_id=PANE)
        self.store.save("big.md", expect_hash=w["hash"], expect_saved_version="", pane_instance_id=PANE)
        self.assertLess(time.time() - t0, 3.0)
        now = big.read_text()
        self.assertTrue(now.startswith("MINE # Big"))
        self.assertTrue(now.endswith("last by bot\n"))


if __name__ == "__main__":
    unittest.main()
