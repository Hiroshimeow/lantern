"""Spec005 same-file pane draft isolation and strict source CAS."""
from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from lantern.live_markdown import LiveMarkdownStore
from lantern.working_copy import WorkingCopyError

PANE_A = "11111111-1111-4111-8111-111111111111"
PANE_B = "22222222-2222-4222-8222-222222222222"
PANE_C = "33333333-3333-4333-8333-333333333333"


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
        self.assertIsNone(self.store.get("doc.md", pane_instance_id=PANE_C).get("userDraft"))   # a third pane sees no draft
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
        # Owner decision (Dec 2026): Save merges and never refuses because the file moved on.
        # Owner 2026-12-20: it also never overwrites newer accepted text.  B typed on the old
        # heading, A has since saved a different heading there: that is a conflict, so the file
        # keeps A's text, B's text stays in its draft, and the conflict is reported.
        merged = self.store.save("doc.md",expect_hash=b_write["hash"],
                                 expect_saved_version=b["saved"]["version"],pane_instance_id=PANE_B)
        self.assertEqual(merged["state"], "pending")
        self.assertEqual(len(merged["conflicts"]), 1)
        self.assertEqual(self.target.read_text(encoding="utf-8"), "# A\n\nStable\n")
        self.assertEqual(self.store.get("doc.md",pane_instance_id=PANE_B)["userDraft"]["content"], "# B\n\nStable\n")
        # The file as it was before either save stays recoverable from the first (initial) version.
        kept = [e["version"] for e in self.store._load_version_index(self.store._resolve("doc.md")[2])]
        self.assertIn(hashlib.sha256(self.original).hexdigest(), kept)
        restarted = LiveMarkdownStore(self.root, self.work, {".md"})
        self.assertEqual(restarted.get("doc.md",pane_instance_id=PANE_B)["userDraft"]["content"], "# B\n\nStable\n")
        restarted.discard("doc.md",expect_hash=restarted.get("doc.md",pane_instance_id=PANE_B)["userDraft"]["hash"],
                          pane_instance_id=PANE_B)
        # Discarding B's draft drops B's text only; the file is not touched.
        self.assertEqual(self.target.read_text(encoding="utf-8"), "# A\n\nStable\n")

    def test_pane_draft_patch_cas_and_no_unchecked_real_write(self):
        # Keep the pre-existing source-patch CAS REG. The owner's new
        # merge-on-save rule reports a conflict rather than the old blanket 409.
        original = self.store.get("doc.md", pane_instance_id=PANE_A)["realVersion"]
        stage = self.store.write("doc.md", "# One\n\nStable\n", expect_hash=None,
                                 base_version=original, user_draft=True, pane_instance_id=PANE_A)
        with self.assertRaises(WorkingCopyError) as ctx:
            self.store.write("doc.md", "# Wrong\n", expect_hash="0"*64, base_version=original,
                             user_draft=True, pane_instance_id=PANE_A)
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(self.store.get("doc.md", pane_instance_id=PANE_A)["userDraft"]["content"],
                         "# One\n\nStable\n")
        patch = [{"from":{"line":1,"column":2},"to":{"line":1,"column":5},
                  "insert":"Two","expected":"One"}]
        patched = self.store.patch("doc.md", patch, expect_hash=stage["hash"],
                                   base_version=original, user_draft=True, pane_instance_id=PANE_A)
        with self.assertRaises(WorkingCopyError) as ctx:
            self.store.patch("doc.md", patch, expect_hash=stage["hash"],
                             base_version=original, user_draft=True, pane_instance_id=PANE_A)
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(self.store.get("doc.md", pane_instance_id=PANE_A)["userDraft"]["content"],
                         "# Two\n\nStable\n")
        self.assertEqual(self.target.read_bytes(), self.original)
        outside = b"# EXTERNAL\n\nStable\n"
        self.target.write_bytes(outside)
        out = self.store.save("doc.md", expect_hash=patched["hash"],
                              expect_saved_version=original, pane_instance_id=PANE_A)
        self.assertEqual(len(out["conflicts"]), 1)
        self.assertEqual(self.target.read_bytes(), outside)
        self.assertEqual(self.store.get("doc.md", pane_instance_id=PANE_A)["userDraft"]["content"],
                         "# Two\n\nStable\n")

    def test_pane_partial_hunk_accept_is_exact_cas_and_keeps_other_draft(self):
        # Owner 2026-12-20: per-chunk save is the scoped save (accept-hunk is gone).
        self.target.write_bytes(b"l1\nl2\nl3\nl4\n")
        state = self.store.get("doc.md", pane_instance_id=PANE_A)
        rev = state["realVersion"]
        a = self.store.write("doc.md", "A1\nl2\nl3\nA4\n", expect_hash=None,
                             base_version=rev, user_draft=True, pane_instance_id=PANE_A)
        self.store.write("doc.md", "l1\nB2\nl3\nl4\n", expect_hash=None,
                         base_version=rev, user_draft=True, pane_instance_id=PANE_B)
        ids = [c["id"] for c in self.store.get("doc.md", pane_instance_id=PANE_A)["merge"]]
        self.assertEqual(len(ids), 2)
        changed = self.store.save("doc.md", expect_hash=a["hash"], expect_saved_version="",
                                  pane_instance_id=PANE_A, scope=[ids[0]])
        self.assertEqual(self.target.read_text(encoding="utf-8"), "A1\nl2\nl3\nl4\n")   # only the chosen chunk
        got = self.store.get("doc.md", pane_instance_id=PANE_A)
        self.assertEqual(got["saved"]["content"], "A1\nl2\nl3\nl4\n")
        self.assertEqual(got["userDraft"]["content"], "A1\nl2\nl3\nA4\n")             # the other chunk is still the draft
        self.assertEqual(changed["state"], "pending")
        self.assertEqual(self.store.get("doc.md", pane_instance_id=PANE_B)["userDraft"]["content"], "l1\nB2\nl3\nl4\n")
        # B saves later: its chunk merges with A's accepted chunk; nothing is rejected, nothing is lost.
        self.store.save("doc.md", expect_hash=None, expect_saved_version="", pane_instance_id=PANE_B)
        self.assertEqual(self.target.read_text(encoding="utf-8"), "A1\nB2\nl3\nl4\n")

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
