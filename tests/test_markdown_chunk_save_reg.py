"""REG-CHUNK-SAVE: per-chunk Save and Undo are the one scoped save (/api/work/save with scope+choices).

T = accepted text, I = file, U = pane draft.  File: a b c d.  Outside change on lines 1 and 3 (green),
user typed lines 2 and 3 and added a 5th (blue / conflict).
"""
from __future__ import annotations

import unittest

from lantern.working_copy import WorkingCopyError
from tests.test_markdown_save_lock_reg import Base, L, PANE


class ChunkSaveTests(Base):
    def setUp(self):
        super().setUp()
        self.scenario()                                              # I: A b C d   U: a B D e
        self.by_text = {c["tText"].strip() or "end": c for c in self.state()["merge"]}

    def save(self, **kw):
        return self.store.save("doc.md", expect_hash=None, expect_saved_version="", pane_instance_id=PANE, **kw)

    def test_reg_chunk_save_green_only_accepts_the_outside_text(self):
        out = self.save(scope=[self.by_text["a"]["id"]])
        self.assertEqual(self.f.read_bytes(), L("A", "b", "C", "d"))               # disk untouched
        self.assertEqual(self.T(), L("A", "b", "c", "d"))                          # that chunk is accepted
        self.assertEqual(out["state"], "pending")

    def test_reg_chunk_save_blue_writes_only_that_chunk_first(self):
        self.save(scope=[self.by_text["b"]["id"]])
        self.assertEqual(self.f.read_bytes(), L("A", "B", "C", "d"))
        self.assertEqual(self.T(), L("a", "B", "c", "d"))
        self.assertIn(b"D", self.U())                                              # nothing else was dropped

    def test_reg_chunk_save_conflict_without_a_choice_is_never_written(self):
        out = self.save(scope=[self.by_text["c"]["id"]])
        self.assertEqual(self.f.read_bytes(), L("A", "b", "C", "d"))
        self.assertEqual(self.T(), L("a", "b", "c", "d"))
        self.assertEqual(len(out["conflicts"]), 1)
        self.assertIn(b"D", self.U())                                              # the typed text is kept

    def test_reg_chunk_save_conflict_choice_blue_then_green(self):
        cid = self.by_text["c"]["id"]
        self.save(scope=[cid], choices={cid: "U"})
        self.assertEqual(self.f.read_bytes(), L("A", "b", "D", "d"))
        self.assertEqual(self.T(), L("a", "b", "D", "d"))

    def test_reg_chunk_save_conflict_choice_green_keeps_the_disk(self):
        cid = self.by_text["c"]["id"]
        self.save(scope=[cid], choices={cid: "I"})
        self.assertEqual(self.f.read_bytes(), L("A", "b", "C", "d"))
        self.assertEqual(self.T(), L("a", "b", "C", "d"))
        self.assertNotIn(b"D", self.U())                                           # the user chose the file's text

    def test_reg_chunk_undo_green_restores_the_accepted_text_on_disk(self):
        cid = self.by_text["a"]["id"]
        self.save(scope=[cid], choices={cid: "T"})
        self.assertEqual(self.f.read_bytes(), L("a", "b", "C", "d"))               # outside change undone, rest untouched

    def test_reg_chunk_undo_blue_drops_only_that_chunk_from_the_draft(self):
        cid = self.by_text["b"]["id"]
        self.save(scope=[cid], choices={cid: "T"})
        self.assertEqual(self.f.read_bytes(), L("A", "b", "C", "d"))               # disk unchanged
        self.assertNotIn(b"B", self.U())
        self.assertIn(b"D", self.U())

    def test_reg_chunk_save_ids_that_no_longer_exist_change_nothing(self):
        before, draft = self.f.read_bytes(), self.U()
        with self.assertRaises(WorkingCopyError) as caught:     # a stale chunk is refused, never guessed
            self.save(scope=["9-9:deadbeef"])
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.details.get("reason"), "stale_hunk")
        self.assertEqual(self.f.read_bytes(), before)
        self.assertEqual(self.T(), L("a", "b", "c", "d"))
        self.assertEqual(self.U(), draft)


if __name__ == "__main__":
    unittest.main()
