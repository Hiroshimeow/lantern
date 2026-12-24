"""REG-SAVE-ALL/PART/CONFLICT/BOT, REG-LOCK-WRITE/200/REBASE/GREEN at the store level.

T = accepted baseline, I = file on disk, U = the pane draft.
"""
from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path

from lantern.live_markdown import LiveMarkdownStore
from lantern.working_copy import WorkingCopyError

PANE = "11111111-1111-4111-8111-111111111111"
PANE2 = "22222222-2222-4222-8222-222222222222"


def L(*lines):
    return "".join(x + "\n" for x in lines).encode()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self.tmp.name)
        self.root = base / "docs"
        self.root.mkdir()
        self.f = self.root / "doc.md"
        self.f.write_bytes(L("a", "b", "c", "d"))
        self.store = LiveMarkdownStore(self.root, base / "work", {".md"})
        self.store.get("doc.md", pane_instance_id=PANE)             # T = (a,b,c,d)

    def tearDown(self):
        for timer in list(self.store._lock_timers.values()):
            timer.cancel()
        self.tmp.cleanup()

    def state(self, pane=PANE):
        return self.store.get("doc.md", pane_instance_id=pane)

    def stage(self, data: bytes, pane=PANE):
        st = self.state(pane)
        ud = st["userDraft"] or {}
        return self.store.write("doc.md", data.decode(), expect_hash=ud.get("hash"),
                                base_version=ud.get("baseVersion") or st["realVersion"],
                                user_draft=True, pane_instance_id=pane)

    def T(self):
        return Path(self.state()["tempPath"]).read_bytes()

    def U(self, pane=PANE):
        return self.state(pane)["userDraft"]["content"].encode()

    def scenario(self):
        self.f.write_bytes(L("A", "b", "C", "d"))                    # outside change (green)
        self.stage(L("a", "B", "D", "e"))                            # user typing (blue)


class SaveTests(Base):
    def test_reg_save_all_merges_and_never_writes_the_conflict(self):
        self.scenario()
        out = self.store.save("doc.md", expect_hash=None, expect_saved_version="", pane_instance_id=PANE)
        self.assertEqual(self.f.read_bytes(), L("A", "B", "C", "e"))
        self.assertEqual(self.T(), L("A", "B", "c", "e"))
        self.assertEqual(self.U(), L("A", "B", "D", "e"))           # the typed D is still there
        self.assertEqual(out["state"], "pending")
        self.assertEqual(len(out["conflicts"]), 1)

    def test_reg_save_part_changes_only_the_chosen_hunk(self):
        self.scenario()
        merge = self.state()["merge"]
        line2 = [c["id"] for c in merge if c["tStart"] == 1]
        self.store.save("doc.md", expect_hash=None, expect_saved_version="",
                        pane_instance_id=PANE, scope=line2)
        self.assertEqual(self.f.read_bytes(), L("A", "B", "C", "d"))
        self.assertEqual(self.T(), L("a", "B", "c", "d"))
        self.assertEqual(self.U(), L("a", "B", "D", "e"))

    def test_reg_save_conflict_choice_blue_and_green(self):
        self.scenario()
        cid = [c["id"] for c in self.state()["merge"] if c["kind"] == "conflict"][0]
        self.store.save("doc.md", expect_hash=None, expect_saved_version="", pane_instance_id=PANE,
                        scope=[cid], choices={cid: "U"})
        self.assertEqual(self.f.read_bytes(), L("A", "b", "D", "d"))
        self.assertEqual(self.T(), L("a", "b", "D", "d"))

    def test_reg_save_conflict_choice_green_keeps_disk_and_replaces_the_draft_chunk(self):
        self.scenario()
        cid = [c["id"] for c in self.state()["merge"] if c["kind"] == "conflict"][0]
        self.store.save("doc.md", expect_hash=None, expect_saved_version="", pane_instance_id=PANE,
                        scope=[cid], choices={cid: "I"})
        self.assertEqual(self.f.read_bytes(), L("A", "b", "C", "d"))
        self.assertEqual(self.T(), L("a", "b", "C", "d"))
        self.assertEqual(self.U(), L("a", "B", "C", "e"))

    def test_stale_selected_hunk_keeps_i_t_u_and_requires_fresh_choice(self):
        self.stage(L('a','b','c','my tail'))
        self.f.write_bytes(L('shown A','b','c','d'))
        offered = self.state()
        selected = next(c['id'] for c in offered['merge'] if c['tStart'] == 0)
        self.f.write_bytes(L('newer A','b','c','d'))
        prior = self.f.read_bytes(), self.T(), self.U()
        with self.assertRaises(WorkingCopyError) as cm:
            self.store.save('doc.md', expect_hash=offered['userDraft']['hash'],
                            expect_saved_version=offered['saved']['version'], pane_instance_id=PANE, scope=[selected])
        self.assertEqual(cm.exception.status, 409)
        self.assertEqual(cm.exception.details['reason'], 'stale_hunk')
        self.assertEqual((self.f.read_bytes(), self.T(), self.U()), prior)
        fresh = self.state()
        newer = next(c['id'] for c in fresh['merge'] if c['tStart'] == 0)
        self.assertNotEqual(selected, newer)
        self.store.save('doc.md', expect_hash=fresh['userDraft']['hash'],
                        expect_saved_version=fresh['saved']['version'], pane_instance_id=PANE, scope=[newer])
        self.assertEqual(self.f.read_bytes(), L('newer A','b','c','d'))
        self.assertEqual(self.T(), self.f.read_bytes())
        self.assertEqual(self.U(), L('newer A','b','c','my tail'))

    def test_obsolete_deferred_scope_is_not_replayed_on_future_bot_turn(self):
        self.f.write_bytes(L('first A','b','c','d'))
        selected=next(c['id'] for c in self.state()['merge'] if c['tStart']==0)
        self.store.begin_turn('doc.md',None)
        outcome=self.store.save('doc.md',expect_hash=None,expect_saved_version='',pane_instance_id=PANE,scope=[selected])
        self.assertEqual(outcome['state'],'deferred')
        self.f.write_bytes(L('second A','b','c','d'))
        self.store.end_turn('doc.md')
        self.assertEqual(self.T(), L('a','b','c','d'))
        self.assertEqual(self.f.read_bytes(), L('second A','b','c','d'))
        # Even if the old content returns, a stale human choice is not a
        # standing instruction that can approve it on a different bot completion.
        self.f.write_bytes(L('first A','b','c','d'))
        self.store.begin_turn('doc.md',None);self.store.end_turn('doc.md')
        self.assertEqual(self.T(),L('a','b','c','d'))

    def test_bad_choice_or_scope_is_rejected_before_anything_is_written(self):
        self.scenario()
        before = self.f.read_bytes()
        for kw in ({"scope": "x"}, {"choices": {"a": "maybe"}}):
            with self.assertRaises(WorkingCopyError):
                self.store.save("doc.md", expect_hash=None, expect_saved_version="",
                                pane_instance_id=PANE, **kw)
        self.assertEqual(self.f.read_bytes(), before)

    def test_reg_save_outside_change_while_saving_is_merged_not_rejected(self):
        self.stage(L("a", "B", "c", "d"))
        real_cas = __import__("lantern.live_markdown", fromlist=["x"]).save_text_cas
        calls = {"n": 0}
        def racing(path, content, expected, max_bytes=None):
            if calls["n"] == 0 and path == self.f:
                calls["n"] = 1
                self.f.write_bytes(L("a", "b", "c", "OUTSIDE"))     # another program wins the race
            return real_cas(path, content, expected, max_bytes) if max_bytes else real_cas(path, content, expected)
        import lantern.live_markdown as lm
        lm.save_text_cas = racing
        try:
            self.store.save("doc.md", expect_hash=None, expect_saved_version="", pane_instance_id=PANE)
        finally:
            lm.save_text_cas = real_cas
        self.assertEqual(self.f.read_bytes(), L("a", "B", "c", "OUTSIDE"))

    def test_reg_save_bot_turn_defers_and_flushes_after_end(self):
        self.stage(L("a", "B", "c", "d"))
        self.store.begin_turn("doc.md", None)
        out = self.store.save("doc.md", expect_hash=None, expect_saved_version="", pane_instance_id=PANE)
        self.assertEqual(out["state"], "deferred")
        self.assertEqual(self.f.read_bytes(), L("a", "b", "c", "d"))     # not written during the turn
        self.assertEqual(self.U(), L("a", "B", "c", "d"))                # text kept in the draft
        self.store.end_turn("doc.md")
        self.assertEqual(self.f.read_bytes(), L("a", "B", "c", "d"))
        self.assertEqual(self.T(), L("a", "B", "c", "d"))

    def test_other_files_and_outside_programs_are_not_gated(self):
        (self.root / "other.md").write_bytes(L("x"))
        self.store.begin_turn("other.md", None)
        self.stage(L("a", "B", "c", "d"))
        self.store.save("doc.md", expect_hash=None, expect_saved_version="", pane_instance_id=PANE)
        self.assertEqual(self.f.read_bytes(), L("a", "B", "c", "d"))
        self.store.end_turn("other.md")


class LockTests(Base):
    def setUp(self):
        super().setUp()
        self.store.lock_flush_delay = 0.05

    def type_at(self, line, col_from, col_to, expected, insert, pane=PANE):
        st = self.state(pane)
        ud = st["userDraft"] or {}
        return self.store.patch(
            "doc.md", [{"from": {"line": line, "column": col_from}, "to": {"line": line, "column": col_to},
                        "expected": expected, "insert": insert}],
            expect_hash=ud.get("hash") or st["realVersion"],
            base_version=ud.get("baseVersion") or st["realVersion"],
            user_draft=True, pane_instance_id=pane, lock=True)

    def test_reg_lock_write_goes_to_disk_and_baseline_without_blue_diff(self):
        self.type_at(2, 0, 1, "b", "BEE")
        self.store.flush_lock("doc.md", PANE)
        self.assertEqual(self.f.read_bytes(), L("a", "BEE", "c", "d"))
        self.assertEqual(self.T(), L("a", "BEE", "c", "d"))
        st = self.state()
        self.assertIsNone(st["work"])                                   # nothing left to review
        self.assertEqual(st["state"], "clean")

    def test_reg_lock_200_chunks_in_one_window_share_one_disk_write(self):
        writes = []
        self.store.lock_flush_delay = 1.0
        import lantern.live_markdown as lm
        real_cas = lm.save_text_cas
        def counting(path, content, expected, max_bytes=None):
            if path == self.f:
                writes.append(content)
            return real_cas(path, content, expected, max_bytes) if max_bytes else real_cas(path, content, expected)
        lm.save_text_cas = counting
        try:
            self.type_at(1, 0, 1, "a", "ab")
            self.type_at(1, 0, 2, "ab", "abc")
            self.type_at(1, 0, 3, "abc", "abcd")
            self.assertEqual(self.f.read_bytes(), L("a", "b", "c", "d"))   # still inside the window
            time.sleep(1.6)
        finally:
            lm.save_text_cas = real_cas
        self.assertEqual(len(writes), 1)
        self.assertEqual(self.f.read_bytes(), L("abcd", "b", "c", "d"))

    def test_reg_lock_rebase_keeps_an_outside_change_made_between_chunks(self):
        self.type_at(1, 0, 1, "a", "A1")
        self.store.flush_lock("doc.md", PANE)
        self.f.write_bytes(L("A1", "b", "c", "FROM-VSCODE"))             # outside program
        self.type_at(2, 0, 1, "b", "B1")                                # typed against the old view
        self.store.flush_lock("doc.md", PANE)
        self.assertEqual(self.f.read_bytes(), L("A1", "B1", "c", "FROM-VSCODE"))
        st = self.state()
        # The outside change is still the outside's: it shows as unreviewed, not as the user's.
        # (the draft carries the outside text too, so both sides agree: "same", shown as green)
        kinds = [c["kind"] for c in st["merge"]]
        self.assertEqual(kinds, ["same"])
        self.assertEqual(self.T(), L("A1", "B1", "c", "d"))

    def test_reg_lock_green_region_stays_unreviewed_until_saved(self):
        self.f.write_bytes(L("a", "b", "OUT", "d"))                      # outside edit, not approved
        self.state()
        self.type_at(1, 0, 1, "a", "ab")
        self.store.flush_lock("doc.md", PANE)
        self.assertEqual(self.f.read_bytes(), L("ab", "b", "OUT", "d"))
        self.assertEqual(self.T(), L("ab", "b", "c", "d"))               # only the typed line is accepted
        self.assertEqual([c["kind"] for c in self.state()["merge"]], ["same"])   # not typed by the user

    def test_lock_defers_while_the_bot_writes_that_file_and_flushes_after(self):
        self.store.begin_turn("doc.md", None)
        self.type_at(2, 0, 1, "b", "BEE")
        self.store.flush_lock("doc.md", PANE)
        self.assertEqual(self.f.read_bytes(), L("a", "b", "c", "d"))
        self.assertEqual(self.U(), L("a", "BEE", "c", "d"))
        self.store.end_turn("doc.md")
        self.assertEqual(self.f.read_bytes(), L("a", "BEE", "c", "d"))

    def test_without_lock_typing_stays_a_blue_draft(self):
        st = self.state()
        self.store.patch("doc.md", [{"from": {"line": 2, "column": 0}, "to": {"line": 2, "column": 1},
                                     "expected": "b", "insert": "BEE"}],
                         expect_hash=st["realVersion"], base_version=st["realVersion"],
                         user_draft=True, pane_instance_id=PANE)
        time.sleep(0.2)
        self.assertEqual(self.f.read_bytes(), L("a", "b", "c", "d"))
        self.assertEqual([c["kind"] for c in self.state()["merge"]], ["blue"])


if __name__ == "__main__":
    unittest.main()
