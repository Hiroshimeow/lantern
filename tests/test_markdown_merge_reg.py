"""REG-MERGE-RANGES / REG-MERGE-IDENTICAL / REG-MERGE-STALE / REG-SAVE-ALL / REG-SAVE-PART /
REG-SAVE-CONFLICT: the pure three-way region merge behind the single Save."""
from __future__ import annotations

import unittest

from lantern import markdown_merge as mm


def L(*lines):
    return "".join(x + "\n" for x in lines)


T = L("a", "b", "c", "d")
I = L("A", "b", "C", "d")
U = L("a", "B", "D", "e")


class MergeTests(unittest.TestCase):
    def kinds(self, t, i, u):
        return [(c.kind, c.t_start, c.t_end) for c in mm.analyse(t, i, u)]

    def test_clusters_classify_green_blue_conflict(self):
        self.assertEqual(self.kinds(T, I, U), [
            (mm.GREEN, 0, 1), (mm.BLUE, 1, 2), (mm.CONFLICT, 2, 3), (mm.BLUE, 3, 4)])

    def test_save_all_writes_non_conflicting_and_keeps_the_conflict_unwritten(self):
        r = mm.merge(T, I, U)
        self.assertEqual(r.new_i, L("A", "B", "C", "e"))       # I = (A,B,C,e)
        self.assertEqual(r.new_t, L("A", "B", "c", "e"))       # T = (A,B,c,e)
        self.assertEqual(r.new_u, L("A", "B", "D", "e"))       # U = (A,B,D,e): the typed D is kept
        self.assertEqual(len(r.conflicts), 1)
        self.assertEqual(len(r.pending), 1)

    def test_save_part_only_touches_the_chosen_line(self):
        line2 = [c.id for c in mm.analyse(T, I, U) if c.t_start == 1]
        r = mm.merge(T, I, U, scope=line2)
        self.assertEqual(r.new_i, L("A", "B", "C", "d"))
        self.assertEqual(r.new_t, L("a", "B", "c", "d"))
        self.assertEqual(r.new_u, U)                            # nothing else of U changes
        self.assertEqual(r.written, line2)

    def test_conflict_choice_blue_then_green(self):
        cid = [c.id for c in mm.analyse(T, I, U) if c.kind == mm.CONFLICT][0]
        blue = mm.merge(T, I, U, scope=[cid], choices={cid: mm.CHOICE_U})
        self.assertEqual(blue.new_i, L("A", "b", "D", "d"))
        self.assertEqual(blue.new_t, L("a", "b", "D", "d"))
        green = mm.merge(T, I, U, scope=[cid], choices={cid: mm.CHOICE_I})
        self.assertEqual(green.new_i, I)                        # disk untouched
        self.assertEqual(green.new_t, L("a", "b", "C", "d"))
        self.assertEqual(green.new_u, L("a", "B", "C", "e"))

    def test_conflict_without_choice_is_not_written_and_never_loses_user_text(self):
        for scope in (None,):
            r = mm.merge(T, I, U, scope=scope, kinds=[mm.CONFLICT])
            self.assertEqual(r.new_i, I)
            self.assertEqual(r.new_u, U)
            self.assertEqual(r.new_t, T)

    def test_identical_change_is_applied_once(self):
        t, i, u = L("x", "y"), L("x", "Z"), L("x", "Z")
        self.assertEqual(self.kinds(t, i, u), [(mm.SAME, 1, 2)])
        r = mm.merge(t, i, u)
        self.assertEqual((r.new_i, r.new_t, r.new_u), (i, i, i))
        self.assertEqual(r.written, [])

    def test_insert_at_same_point_is_a_conflict_unless_equal(self):
        t = L("a", "b")
        self.assertEqual(self.kinds(t, L("a", "I1", "b"), L("a", "U1", "b"))[0][0], mm.CONFLICT)
        self.assertEqual(self.kinds(t, L("a", "same", "b"), L("a", "same", "b"))[0][0], mm.SAME)

    def test_delete_versus_edit_is_a_conflict(self):
        self.assertEqual(self.kinds(L("a", "b", "c"), L("a", "c"), L("a", "B", "c"))[0][0], mm.CONFLICT)

    def test_repeated_lines_map_by_position_not_by_text(self):
        t = L("x", "x", "x", "x")
        i = L("x", "x", "I", "x")
        u = L("U", "x", "x", "x")
        r = mm.merge(t, i, u)
        # Both sides dropped the same repeated line (counted once), U prepended, I inserted.
        self.assertEqual(r.new_i, L("U", "x", "x", "I", "x"))
        self.assertEqual(r.new_t, r.new_i)

    def test_stale_cluster_id_does_not_match_moved_hunk(self):
        ids = [c.id for c in mm.analyse(T, I, U)]
        moved_t = L("z") + T
        moved_i = L("z") + I
        moved_u = L("z") + U
        moved = [c.id for c in mm.analyse(moved_t, moved_i, moved_u)]
        self.assertFalse(set(ids) & set(moved))
        # An old id applied to the new text decides nothing (and so writes nothing).
        r = mm.merge(moved_t, moved_i, moved_u, scope=ids)
        self.assertEqual(r.new_i, moved_i)
        self.assertEqual(r.written, [])

    def test_crlf_disk_keeps_crlf_and_untouched_bytes(self):
        t = "a\r\nb\r\nc\r\n"
        i = "a\r\nb\r\nC\r\n"
        u = "a\nB\nc\n"                                        # browser draft uses LF
        r = mm.merge(t, i, u)
        self.assertEqual(r.new_i, "a\r\nB\r\nC\r\n")

    def test_unicode_outside_bmp_and_no_trailing_newline(self):
        t, i, u = "😀 one\ntwo", "😀 ONE\ntwo", "😀 one\ntwo three"
        r = mm.merge(t, i, u)
        self.assertEqual(r.new_i, "😀 ONE\ntwo three")

    def test_empty_and_identical_inputs(self):
        self.assertEqual(mm.analyse("", "", ""), [])
        r = mm.merge("same\n", "same\n", "same\n")
        self.assertEqual((r.new_i, r.new_t, r.new_u), ("same\n",) * 3)

    def test_bom_is_text_not_structure(self):
        t = "\ufeffa\nb\n"
        r = mm.merge(t, t, "\ufeffa\nB\n")
        self.assertEqual(r.new_i, "\ufeffa\nB\n")


if __name__ == "__main__":
    unittest.main()
