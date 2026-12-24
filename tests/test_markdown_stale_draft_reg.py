"""REG-STALE-DRAFT: a draft written on an older revision must never overwrite newer accepted text.

Pane A types on revision v0 and waits.  Pane B edits another part and saves, so the file
and the accepted text move on to v1.  Saving A afterwards must keep B's text and add A's.
"""
from __future__ import annotations

import unittest

from tests.test_markdown_save_lock_reg import Base, L, PANE, PANE2


class StaleDraftTests(Base):
    def _b_saves_line_c(self):
        st = self.state(PANE2)
        self.store.write("doc.md", L("a", "b", "C-from-B", "d").decode(), expect_hash=None,
                         base_version=st["realVersion"], user_draft=True, pane_instance_id=PANE2)
        self.store.save("doc.md", expect_hash=None, expect_saved_version="", pane_instance_id=PANE2)
        self.assertEqual(self.f.read_bytes(), L("a", "b", "C-from-B", "d"))

    def test_reg_stale_draft_save_keeps_the_newer_accepted_text(self):
        self.stage(L("A-from-A", "b", "c", "d"))                     # A types line 1 on revision v0
        self._b_saves_line_c()                                       # B saves line 3: v1 on disk and in T
        self.store.save("doc.md", expect_hash=None, expect_saved_version="", pane_instance_id=PANE)
        self.assertEqual(self.f.read_bytes(), L("A-from-A", "b", "C-from-B", "d"))
        self.assertEqual(self.T(), L("A-from-A", "b", "C-from-B", "d"))

    def test_reg_stale_draft_lock_flush_keeps_the_newer_text(self):
        self.stage(L("A-from-A", "b", "c", "d"))
        self._b_saves_line_c()
        self.store.flush_lock("doc.md", PANE)
        self.assertEqual(self.f.read_bytes(), L("A-from-A", "b", "C-from-B", "d"))

    def test_reg_stale_draft_same_line_stays_a_conflict_and_is_not_written(self):
        self.stage(L("a", "b", "C-from-A", "d"))
        self._b_saves_line_c()
        out = self.store.save("doc.md", expect_hash=None, expect_saved_version="", pane_instance_id=PANE)
        self.assertEqual(self.f.read_bytes(), L("a", "b", "C-from-B", "d"))      # B's text is not overwritten
        self.assertEqual(len(out["conflicts"]), 1)
        self.assertIn(b"C-from-A", self.U())                                      # A's text is kept in the draft


class LockStaleFirstDraftTests(Base):
    """REG-LOCK-STALE-FIRST: the first Lock chunk typed on an older file is never a 409."""

    def test_reg_lock_stale_first_chunk_is_rebased_not_refused(self):
        v0 = self.state()["realVersion"]
        self.f.write_bytes(L("a", "b", "C-outside", "d"))                  # outside write after the editor loaded v0
        out = self.store.write("doc.md", L("A-typed", "b", "c", "d").decode(), expect_hash=None,
                               base_version=v0, user_draft=True, pane_instance_id=PANE, lock=True)
        self.assertEqual(out["state"], "pending")                          # accepted, no 409
        self.store.flush_lock("doc.md", PANE)
        self.assertEqual(self.f.read_bytes(), L("A-typed", "b", "C-outside", "d"))

    def test_reg_lock_stale_first_chunk_on_the_same_line_keeps_text_and_reports_conflict(self):
        v0 = self.state()["realVersion"]
        self.f.write_bytes(L("a", "b", "C-outside", "d"))
        self.store.write("doc.md", L("a", "b", "C-typed", "d").decode(), expect_hash=None,
                         base_version=v0, user_draft=True, pane_instance_id=PANE, lock=True)
        out = self.store.flush_lock("doc.md", PANE)
        self.assertEqual(self.f.read_bytes(), L("a", "b", "C-outside", "d"))   # the outside text is not overwritten
        self.assertIn(b"C-typed", self.U())                                    # the typed text stays in the draft
        self.assertEqual(len(out["conflicts"]), 1)

    def test_without_lock_a_stale_first_chunk_is_still_refused(self):
        from lantern.working_copy import WorkingCopyError
        v0 = self.state()["realVersion"]
        self.f.write_bytes(L("a", "b", "C-outside", "d"))
        with self.assertRaises(WorkingCopyError) as ctx:
            self.store.write("doc.md", "x\n", expect_hash=None, base_version=v0,
                             user_draft=True, pane_instance_id=PANE)
        self.assertEqual(ctx.exception.status, 409)


if __name__ == "__main__":
    unittest.main()
