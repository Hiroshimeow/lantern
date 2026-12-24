"""The working-copy rules of the Markdown store, through the one pane path.

Typing goes to a pane draft; the file changes only on Save (or Lock); outside changes
are merged, never overwritten; the bot's turn defers saves.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from lantern.live_markdown import LiveMarkdownStore
from lantern.working_copy import WorkingCopyError

PANE = "11111111-1111-4111-8111-111111111111"


class WorkingCopyStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "root"
        self.root.mkdir()
        self.work = Path(self.tmp.name) / "work"
        self.store = LiveMarkdownStore(
            self.root,
            self.work,
            {".md", ".markdown", ".txt", ".py", ".json"},
        )

    def tearDown(self):
        self.tmp.cleanup()

    def get(self, rel="doc.md"):
        return self.store.get(rel, pane_instance_id=PANE)

    def stage(self, text, *, base, expect_hash=None, rel="doc.md"):
        return self.store.write(rel, text, expect_hash=expect_hash, base_version=base,
                                user_draft=True, pane_instance_id=PANE)

    def test_write_save_preserves_real_file_until_explicit_save(self):
        path = self.root / "doc.md"
        path.write_bytes(b"\xef\xbb\xbf# Saved\r\n\r\nold\r\n")
        clean = self.get()
        self.assertEqual(clean["state"], "clean")
        base = clean["saved"]["version"]

        written = self.stage("# Saved\n\nnew\n", base=base)
        self.assertEqual(written["state"], "pending")
        self.assertEqual(path.read_bytes(), b"\xef\xbb\xbf# Saved\r\n\r\nold\r\n")

        pending = self.get()
        self.assertEqual(pending["work"]["content"].replace("\r\n", "\n"), "# Saved\n\nnew\n")
        saved = self.store.save("doc.md", expect_hash=pending["work"]["hash"],
                                expect_saved_version=base, pane_instance_id=PANE)
        self.assertEqual(saved["state"], "clean")
        self.assertEqual(path.read_bytes(), b"\xef\xbb\xbf# Saved\r\n\r\nnew\r\n")
        self.assertIsNone(self.get()["work"])

    def test_stale_write_and_discard_are_cas_guarded(self):
        path = self.root / "doc.md"
        path.write_text("saved\n", encoding="utf-8")
        base = self.get()["saved"]["version"]
        first = self.stage("draft 1\n", base=base)

        with self.assertRaises(WorkingCopyError) as caught:
            self.stage("draft 2\n", base=base, expect_hash="0" * 64)
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.details["reason"], "stale")

        with self.assertRaises(WorkingCopyError):
            self.store.discard("doc.md", expect_hash="0" * 64, pane_instance_id=PANE)
        self.assertEqual(path.read_text(encoding="utf-8"), "saved\n")

        self.store.discard("doc.md", expect_hash=first["hash"], pane_instance_id=PANE)
        self.assertEqual(self.get()["state"], "clean")
        self.assertEqual(path.read_text(encoding="utf-8"), "saved\n")

    def test_external_change_on_the_same_line_is_not_overwritten_and_the_draft_is_kept(self):
        path = self.root / "doc.md"
        path.write_text("saved\n", encoding="utf-8")
        base = self.get()["saved"]["version"]
        written = self.stage("draft\n", base=base)
        path.write_text("external\n", encoding="utf-8")

        out = self.store.save("doc.md", expect_hash=written["hash"], expect_saved_version=base,
                              pane_instance_id=PANE)
        self.assertEqual(len(out["conflicts"]), 1)
        self.assertEqual(path.read_text(encoding="utf-8"), "external\n")
        self.assertEqual(self.get()["work"]["content"].replace("\r\n", "\n"), "draft\n")

    def test_bot_turn_defers_saves_and_they_run_after_it_ended(self):
        path = self.root / "doc.md"
        path.write_text("one\ntwo\n", encoding="utf-8")
        base = self.get()["saved"]["version"]
        draft = self.stage("ONE\ntwo\n", base=base)

        turn = self.store.begin_turn("doc.md", draft["hash"])
        self.assertTrue(Path(turn["workingPath"]).samefile(path))
        self.assertTrue(self.get()["turnActive"])
        with self.assertRaises(WorkingCopyError) as caught:
            self.store.begin_turn("doc.md", None)                      # one bot turn per file
        self.assertEqual(caught.exception.details["reason"], "pi_turn")
        out = self.store.save("doc.md", expect_hash=draft["hash"], expect_saved_version=base,
                              pane_instance_id=PANE)
        self.assertEqual(out["state"], "deferred")
        self.assertEqual(path.read_text(encoding="utf-8"), "one\ntwo\n")

        path.write_text("one\nTWO\n", encoding="utf-8")                 # the bot edits the file itself
        ended = self.store.end_turn("doc.md")
        self.assertTrue(ended["realTouched"])
        self.assertEqual(path.read_text(encoding="utf-8"), "ONE\nTWO\n")  # the saved draft joins the bot's edit

    def test_guard_file_tracks_the_roots_and_scope(self):
        self.store.set_runtime_scope("lan", ["read", "grep"])
        guard = json.loads(self.store.guard_path.read_text(encoding="utf-8"))
        self.assertEqual(guard["activeScope"], "lan")
        self.assertEqual(guard["allowedTools"], ["read", "grep"])
        self.assertEqual(guard["rootDir"], str(self.store.root))

    def test_clean_document_can_have_a_bot_turn_without_a_private_copy(self):
        path = self.root / "doc.md"
        path.write_text("saved\n", encoding="utf-8")
        turn = self.store.begin_turn("doc.md", None)
        self.assertTrue(Path(turn["workingPath"]).samefile(path))
        self.assertTrue(self.get()["turnActive"])
        self.store.end_turn("doc.md")
        self.assertEqual(self.get()["state"], "clean")                  # the bot changed nothing

    def test_generic_store_accepts_text_suffixes_and_rejects_unconfigured_binary(self):
        text = self.root / "notes.txt"
        py = self.root / "app.py"
        png = self.root / "image.png"
        text.write_text("one\n", encoding="utf-8")
        py.write_text("x = 1\n", encoding="utf-8")
        png.write_bytes(b"PNG")

        for rel in ("notes.txt", "app.py"):
            state = self.get(rel)
            result = self.stage(state["saved"]["content"] + "changed\n",
                                base=state["saved"]["version"], rel=rel)
            self.assertIsNotNone(result["hash"])

        with self.assertRaises(WorkingCopyError) as caught:
            self.get("image.png")
        self.assertEqual(caught.exception.status, 415)


if __name__ == "__main__":
    unittest.main()
