"""Panes must accept, follow, merge and restore when the .md changed outside the pane."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from lantern.live_markdown import LiveMarkdownStore
from lantern.working_copy import WorkingCopyError

PANE = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"


class PaneExternalChangeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        (base / "files").mkdir()
        self.target = base / "files" / "doc.md"
        self.target.write_bytes(b"# One\n\nalpha\n\nbeta\n")
        self.store = LiveMarkdownStore(base / "files", base / "work", {".md"})
        self.store.get("doc.md", pane_instance_id=PANE)  # records the baseline

    def get(self, pane=PANE):
        return self.store.get("doc.md", pane_instance_id=pane)

    def stage(self, text, pane=PANE):
        state = self.get(pane)
        return self.store.write(
            "doc.md", text, expect_hash=(state["userDraft"] or {}).get("hash"),
            base_version=(state["userDraft"] or {}).get("baseVersion") or state["realVersion"],
            user_draft=True, pane_instance_id=pane)

    def save(self, pane=PANE):
        state = self.get(pane)
        expected = (state["work"] or state["userDraft"])["hash"]
        return self.store.save("doc.md", expect_hash=expected,
                               expect_saved_version=state["saved"]["version"],
                               pane_instance_id=pane)

    def test_reg_pane_save_accepts_external_change_without_a_draft(self):
        self.target.write_bytes(b"# One\n\nalpha by bot\n\nbeta\n")
        self.assertEqual(self.get()["state"], "pending")
        self.assertEqual(self.save()["state"], "clean")
        after = self.get()
        self.assertEqual(after["state"], "clean")
        self.assertIsNone(after["work"])
        self.assertEqual(after["saved"]["content"], "# One\n\nalpha by bot\n\nbeta\n")

    def test_reg_pane_save_without_draft_still_refuses_an_unseen_revision(self):
        self.target.write_bytes(b"# seen\n")
        seen = self.get()
        self.target.write_bytes(b"# newer, unseen\n")
        with self.assertRaises(WorkingCopyError) as ctx:
            self.store.save("doc.md", expect_hash=seen["work"]["hash"],
                            expect_saved_version=seen["saved"]["version"], pane_instance_id=PANE)
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(self.get()["saved"]["content"], "# One\n\nalpha\n\nbeta\n")

    def test_reg_pane_accepts_one_external_hunk_without_a_draft(self):
        self.target.write_bytes(b"# One\n\nalpha bot\n\nbeta bot\n")
        state = self.get()
        first = [c for c in state["merge"] if c["tText"].strip() == "alpha"][0]
        result = self.store.save("doc.md", expect_hash=state["work"]["hash"], expect_saved_version="",
                                 pane_instance_id=PANE, scope=[first["id"]])
        self.assertEqual(result["saved"]["content"], "# One\n\nalpha bot\n\nbeta\n")
        self.assertEqual(self.get()["work"]["content"], "# One\n\nalpha bot\n\nbeta bot\n")
        self.assertEqual(self.target.read_bytes(), b"# One\n\nalpha bot\n\nbeta bot\n")

    def test_reg_saved_pane_follows_later_external_change(self):
        self.stage("# One\n\nalpha mine\n\nbeta\n")
        self.save()
        self.target.write_bytes(b"# One\n\nalpha mine\n\nbeta bot\n")
        state = self.get()
        self.assertFalse(state["work"]["hasConflict"])
        self.assertEqual(state["work"]["content"], "# One\n\nalpha mine\n\nbeta bot\n")
        self.assertEqual(self.save()["state"], "clean")

    def test_reg_first_edit_after_save_is_not_refused(self):
        self.stage("# One\n\nalpha mine\n\nbeta\n")
        self.save()
        state = self.get()
        self.assertIsNone(state["work"])  # saved: the editor holds no pending hash
        result = self.store.write("doc.md", "# One\n\nalpha again\n\nbeta\n", expect_hash=None,
                                  base_version=state["realVersion"], user_draft=True,
                                  pane_instance_id=PANE)
        with self.assertRaises(WorkingCopyError):  # a draft with edits still needs its hash
            self.store.write("doc.md", "# lost update\n", expect_hash=None,
                             base_version=state["realVersion"], user_draft=True,
                             pane_instance_id=PANE)
        self.assertEqual(self.get()["userDraft"]["hash"], result["hash"])

    def test_reg_stale_pane_draft_reports_the_text_it_was_based_on(self):
        self.stage("# One\n\nalpha mine\n\nbeta\n")
        self.target.write_bytes(b"# One\n\nalpha\n\nbeta bot\n")
        work = self.get()["work"]
        self.assertTrue(work["hasConflict"])
        self.assertEqual(work["baseContent"], "# One\n\nalpha\n\nbeta\n")

    def test_reg_version_restore_works_inside_a_pane_and_loses_nothing(self):
        original = self.get()["saved"]["version"]
        self.stage("# One\n\nsaved v2\n\nbeta\n")
        self.save()
        self.stage("# One\n\nunsaved typing\n\nbeta\n")
        self.store.write("doc.md", "# other draft\n", expect_hash=None,
                         base_version=self.get(OTHER)["realVersion"], user_draft=True,
                         pane_instance_id=OTHER)
        result = self.store.restore_version("doc.md", version_hash=original, pane_instance_id=PANE)
        self.assertEqual(self.target.read_bytes(), b"# One\n\nalpha\n\nbeta\n")
        self.assertEqual(result["work"]["content"], "# One\n\nalpha\n\nbeta\n")
        self.assertIsNone(result["userDraft"])
        self.assertEqual(result["saved"]["content"], "# One\n\nsaved v2\n\nbeta\n")
        self.assertEqual(self.get(OTHER)["userDraft"]["content"], "# other draft\n")
        contents = []
        for item in self.store.list_versions("doc.md")["versions"]:
            self.store.restore_version("doc.md", version_hash=item["version"], pane_instance_id=PANE)
            contents.append(self.target.read_text(encoding="utf-8"))
        self.assertIn("# One\n\nunsaved typing\n\nbeta\n", contents)
        self.assertIn("# One\n\nsaved v2\n\nbeta\n", contents)

    def test_reg_version_restore_keeps_an_unaccepted_external_edit_in_history(self):
        original = self.get()["saved"]["version"]
        self.target.write_bytes(b"# bot text nobody accepted yet\n")
        self.store.restore_version("doc.md", version_hash=original, pane_instance_id=PANE)
        sizes = [v["bytes"] for v in self.store.list_versions("doc.md")["versions"]]
        self.assertIn(len(b"# bot text nobody accepted yet\n"), sizes)

    def test_reg_pane_discard_undoes_external_change_and_keeps_it_in_history(self):
        self.target.write_bytes(b"# bot text\n")
        state = self.get()
        result = self.store.discard("doc.md", expect_hash=state["work"]["hash"], pane_instance_id=PANE)
        self.assertEqual(result["state"], "clean")
        self.assertEqual(self.target.read_bytes(), b"# One\n\nalpha\n\nbeta\n")
        sizes = [v["bytes"] for v in self.store.list_versions("doc.md")["versions"]]
        self.assertIn(len(b"# bot text\n"), sizes)

    def test_reg_pane_discard_with_own_draft_leaves_the_file_alone(self):
        self.target.write_bytes(b"# bot text\n")
        self.stage("# bot text\n\nmine\n")
        draft = self.get()["userDraft"]["hash"]
        result = self.store.discard("doc.md", expect_hash=draft, pane_instance_id=PANE)
        self.assertEqual(result["state"], "pending")
        self.assertEqual(self.target.read_bytes(), b"# bot text\n")


if __name__ == "__main__":
    unittest.main()
