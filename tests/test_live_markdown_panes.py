"""Spec005 same-file pane draft isolation and strict source CAS."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from lantern.live_markdown import LiveMarkdownStore
from lantern.working_copy import WorkingCopyError

PANE_A = "11111111-1111-4111-8111-111111111111"
PANE_B = "22222222-2222-4222-8222-222222222222"


class LiveMarkdownPaneTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.root = base / "files"
        self.root.mkdir()
        self.target = self.root / "doc.md"
        self.original = b"# Original\n\nStable\n"
        self.target.write_bytes(self.original)
        self.work = base / "work"
        self.store = LiveMarkdownStore(self.root, self.work, {".md"})

    def test_two_drafts_one_file_are_independent_and_stale_save_keeps_both(self):
        a = self.store.get("doc.md", pane_instance_id=PANE_A)
        b = self.store.get("doc.md", pane_instance_id=PANE_B)
        self.assertEqual(a["realVersion"], b["realVersion"])
        self.assertIsNone(a["userDraft"])
        a_write = self.store.write("doc.md", "# A\n\nStable\n", expect_hash=None,
                                   base_version=a["realVersion"], user_draft=True,
                                   pane_instance_id=PANE_A)
        b_write = self.store.write("doc.md", "# B\n\nStable\n", expect_hash=None,
                                   base_version=b["realVersion"], user_draft=True,
                                   pane_instance_id=PANE_B)
        self.assertEqual(self.target.read_bytes(), self.original)
        self.assertEqual(self.store.get("doc.md",pane_instance_id=PANE_A)["userDraft"]["content"], "# A\n\nStable\n")
        self.assertEqual(self.store.get("doc.md",pane_instance_id=PANE_B)["userDraft"]["content"], "# B\n\nStable\n")
        self.assertIsNone(self.store.get("doc.md").get("userDraft"))
        self.assertNotEqual(a_write["hash"], b_write["hash"])
        result = self.store.save("doc.md",expect_hash=a_write["hash"],
                                 expect_saved_version=a["saved"]["version"],pane_instance_id=PANE_A)
        self.assertEqual(result["state"], "clean")
        self.assertEqual(self.target.read_text(encoding="utf-8"), "# A\n\nStable\n")
        after_a = self.store.get("doc.md",pane_instance_id=PANE_A)
        after_b = self.store.get("doc.md",pane_instance_id=PANE_B)
        self.assertEqual(after_a["userDraft"]["content"], "# A\n\nStable\n")
        self.assertEqual(after_b["userDraft"]["content"], "# B\n\nStable\n")
        self.assertTrue(after_b["work"]["hasConflict"])
        with self.assertRaises(WorkingCopyError) as ctx:
            self.store.save("doc.md",expect_hash=b_write["hash"],
                            expect_saved_version=b["saved"]["version"],pane_instance_id=PANE_B)
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(ctx.exception.details["reason"], "stale")
        self.assertEqual(self.target.read_text(encoding="utf-8"), "# A\n\nStable\n")
        restarted = LiveMarkdownStore(self.root, self.work, {".md"})
        self.assertEqual(restarted.get("doc.md",pane_instance_id=PANE_B)["userDraft"]["content"], "# B\n\nStable\n")
        restarted.discard("doc.md",expect_hash=b_write["hash"],pane_instance_id=PANE_B)
        self.assertIsNone(restarted.get("doc.md",pane_instance_id=PANE_B)["userDraft"])
        self.assertEqual(restarted.get("doc.md",pane_instance_id=PANE_A)["userDraft"]["content"], "# A\n\nStable\n")
        self.assertEqual(self.target.read_text(encoding="utf-8"), "# A\n\nStable\n")

    def test_pane_draft_patch_cas_and_no_unchecked_real_write(self):
        original = self.store.get("doc.md",pane_instance_id=PANE_A)["realVersion"]
        stage = self.store.write("doc.md", "# One\n\nStable\n",expect_hash=None,base_version=original,
                                 user_draft=True,pane_instance_id=PANE_A)
        with self.assertRaises(WorkingCopyError) as ctx:
            self.store.write("doc.md", "# Wrong\n",expect_hash="0"*64,base_version=original,
                             user_draft=True,pane_instance_id=PANE_A)
        self.assertEqual(ctx.exception.status,409)
        self.assertEqual(self.store.get("doc.md",pane_instance_id=PANE_A)["userDraft"]["content"], "# One\n\nStable\n")
        patched = self.store.patch("doc.md",[
            {"from":{"line":1,"column":2},"to":{"line":1,"column":5},"insert":"Two","expected":"One"}],
            expect_hash=stage["hash"],base_version=original,user_draft=True,pane_instance_id=PANE_A)
        self.assertEqual(self.store.get("doc.md",pane_instance_id=PANE_A)["userDraft"]["content"], "# Two\n\nStable\n")
        self.assertEqual(self.target.read_bytes(),self.original)
        self.target.write_text("# EXTERNAL\n",encoding="utf-8")
        with self.assertRaises(WorkingCopyError) as ctx:
            self.store.save("doc.md",expect_hash=patched["hash"],
                            expect_saved_version=original,pane_instance_id=PANE_A)
        self.assertEqual(ctx.exception.status,409)
        self.assertEqual(self.target.read_text(encoding="utf-8"),"# EXTERNAL\n")
        self.assertEqual(self.store.get("doc.md",pane_instance_id=PANE_A)["userDraft"]["content"], "# Two\n\nStable\n")

    def test_pane_partial_hunk_accept_is_exact_cas_and_keeps_other_draft(self):
        state = self.store.get("doc.md", pane_instance_id=PANE_A)
        rev = state["realVersion"]
        a = self.store.write("doc.md", "# Staged A\n", expect_hash=None,
                             base_version=rev, user_draft=True, pane_instance_id=PANE_A)
        b = self.store.write("doc.md", "# Staged B\n", expect_hash=None,
                             base_version=rev, user_draft=True, pane_instance_id=PANE_B)
        changed = self.store.accept_partial(
            "doc.md", "# Accepted\n", pane_instance_id=PANE_A,
            expect_hash=a["hash"], expect_saved_version=state["saved"]["version"],
            expect_current_version=rev, next_real_content="# Accepted\n",
            next_user_content="# Unaccepted A\n",
        )
        self.assertEqual(changed["saved"]["content"], "# Accepted\n")
        self.assertEqual(changed["userDraft"]["content"], "# Unaccepted A\n")
        self.assertEqual(self.store.get("doc.md", pane_instance_id=PANE_B)["userDraft"]["content"], "# Staged B\n")
        self.assertEqual(self.target.read_text(encoding="utf-8"), "# Accepted\n")
        with self.assertRaises(WorkingCopyError) as error:
            self.store.accept_partial(
                "doc.md", "# Stale accept\n", pane_instance_id=PANE_B,
                expect_hash=b["hash"], expect_saved_version=rev,
                expect_current_version=rev, next_real_content="# Stale accept\n",
                next_user_content=None,
            )
        self.assertEqual(error.exception.status, 409)
        self.assertEqual(error.exception.details["reason"], "stale")
        self.assertEqual(self.target.read_text(encoding="utf-8"), "# Accepted\n")
        self.assertEqual(self.store.get("doc.md", pane_instance_id=PANE_B)["userDraft"]["content"], "# Staged B\n")

    def test_rejects_invalid_uuid_and_requires_explicit_pane_draft(self):
        for value in ["../outside","not-a-uuid","aaaaaaaa-aaaa-1aaa-8aaa-aaaaaaaaaaaa", PANE_A.upper() + "/../x"]:
            with self.subTest(value=value),self.assertRaises(WorkingCopyError) as ctx:
                self.store.get("doc.md",pane_instance_id=value)
            self.assertEqual(ctx.exception.status,400)
        version = self.store.get("doc.md",pane_instance_id=PANE_A)["realVersion"]
        with self.assertRaises(WorkingCopyError) as ctx:
            self.store.write("doc.md","# Unsafe\n",expect_hash=None,base_version=version,
                             user_draft=False,pane_instance_id=PANE_A)
        self.assertEqual(ctx.exception.status,400)
        self.assertEqual(self.target.read_bytes(),self.original)


if __name__ == "__main__":
    unittest.main()
