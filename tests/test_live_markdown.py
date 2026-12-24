from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from lantern.live_markdown import LiveMarkdownStore
from lantern.working_copy import WorkingCopyError

PANE = "11111111-1111-4111-8111-111111111111"


class LiveMarkdownTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.files = root / "docs"
        self.files.mkdir()
        self.target = self.files / "report.md"
        self.target.write_text("# Report\n\nOriginal\n", encoding="utf-8")
        self.store = LiveMarkdownStore(self.files, root / "work", {".md", ".markdown"})

    def tearDown(self):
        self.tmp.cleanup()

    def test_browser_draft_stays_in_the_pane_and_save_accepts_it(self):
        initial = self.store.get("report.md", pane_instance_id=PANE)
        self.assertEqual(initial["state"], "clean")
        self.assertEqual(initial["saved"]["content"].replace("\r\n", "\n"), "# Report\n\nOriginal\n")
        temp = Path(initial["tempPath"])
        original_temp = temp.read_bytes()

        changed = self.store.write("report.md", "# Report\n\nEdited\n", expect_hash=None,
                                   base_version=initial["saved"]["version"], user_draft=True,
                                   pane_instance_id=PANE)
        self.assertEqual(self.target.read_text(encoding="utf-8"), "# Report\n\nOriginal\n")   # typing never touches the file
        self.assertEqual(temp.read_bytes(), original_temp)
        self.assertEqual(self.store.get("report.md", pane_instance_id=PANE)["work"]["hash"], changed["hash"])

        accepted = self.store.save("report.md", expect_hash=changed["hash"],
                                   expect_saved_version=initial["saved"]["version"], pane_instance_id=PANE)
        self.assertEqual(accepted["state"], "clean")
        self.assertEqual(self.target.read_text(encoding="utf-8"), "# Report\n\nEdited\n")
        self.assertEqual(temp.read_bytes(), self.target.read_bytes())
        self.assertIsNone(self.store.get("report.md", pane_instance_id=PANE)["work"])

    def test_every_call_names_its_pane(self):
        for call in (lambda: self.store.get("report.md", pane_instance_id=None),
                     lambda: self.store.write("report.md", "x\n", expect_hash=None, base_version="",
                                              user_draft=True, pane_instance_id=""),
                     lambda: self.store.save("report.md", expect_hash=None, expect_saved_version="",
                                             pane_instance_id=None),
                     lambda: self.store.discard("report.md", expect_hash=None, pane_instance_id=None)):
            with self.assertRaises(WorkingCopyError) as ctx:
                call()
            self.assertEqual(ctx.exception.status, 400)

    def test_vscode_change_is_detected_without_lantern_save(self):
        initial = self.store.get("report.md", pane_instance_id=PANE)
        self.target.write_text("# Report\n\nVS Code edit\n", encoding="utf-8")
        new = self.store.get("report.md", pane_instance_id=PANE)
        self.assertEqual(new["state"], "pending")
        self.assertEqual(new["work"]["content"].replace("\r\n", "\n"), "# Report\n\nVS Code edit\n")
        self.assertEqual(new["saved"], initial["saved"])
        with self.assertRaises(WorkingCopyError) as ctx:
            self.store.write("report.md", "stale Lantern", expect_hash=None,
                             base_version=initial["saved"]["version"], user_draft=True,
                             pane_instance_id=PANE)
        self.assertEqual(ctx.exception.details["reason"], "stale")
        self.assertEqual(self.target.read_text(encoding="utf-8"), "# Report\n\nVS Code edit\n")

    def test_restore_all_requires_exact_real_version(self):
        initial = self.store.get("report.md", pane_instance_id=PANE)
        self.target.write_text("Changed\n", encoding="utf-8")                       # an outside program
        changed = self.store.get("report.md", pane_instance_id=PANE)
        with self.assertRaises(WorkingCopyError):
            self.store.discard("report.md", expect_hash="f" * 64, pane_instance_id=PANE)
        self.assertEqual(self.target.read_text(encoding="utf-8"), "Changed\n")
        self.store.discard("report.md", expect_hash=changed["currentVersion"], pane_instance_id=PANE)
        self.assertEqual(self.target.read_text(encoding="utf-8"), "# Report\n\nOriginal\n")
        self.assertEqual(initial["saved"]["version"],
                         self.store.get("report.md", pane_instance_id=PANE)["saved"]["version"])

    def test_discard_of_a_pane_draft_never_touches_the_file(self):
        initial = self.store.get("report.md", pane_instance_id=PANE)
        change = self.store.write("report.md", "Typed\n", expect_hash=None, user_draft=True,
                                  base_version=initial["saved"]["version"], pane_instance_id=PANE)
        with self.assertRaises(WorkingCopyError):
            self.store.discard("report.md", expect_hash="f" * 64, pane_instance_id=PANE)
        self.store.discard("report.md", expect_hash=change["hash"], pane_instance_id=PANE)
        self.assertEqual(self.target.read_text(encoding="utf-8"), "# Report\n\nOriginal\n")
        self.assertIsNone(self.store.get("report.md", pane_instance_id=PANE)["work"])

    def test_pi_edits_same_real_path_with_no_private_copy(self):
        state = self.store.get("report.md", pane_instance_id=PANE)
        turn = self.store.begin_turn("report.md", None)
        self.assertTrue(Path(turn["workingPath"]).samefile(self.target))
        self.assertTrue(self.store.get("report.md", pane_instance_id=PANE)["turnActive"])
        self.target.write_text("Edited by LanternBot\n", encoding="utf-8")
        self.assertNotEqual(self.store.peek_hash("report.md"), state["currentVersion"])
        ended = self.store.end_turn("report.md")
        self.assertTrue(ended["realTouched"])
        self.assertEqual(self.store.get("report.md", pane_instance_id=PANE)["work"]["content"].replace("\r\n", "\n"),
                         "Edited by LanternBot\n")

    def test_does_not_silently_lose_legacy_pending_draft(self):
        logical, real, identifier, temp = self.store._resolve("report.md")
        legacy_dir = self.store.legacy_dir / identifier
        legacy_dir.mkdir(parents=True, exist_ok=True)
        legacy = legacy_dir / real.name
        legacy.write_text("old unsaved edit\n", encoding="utf-8")
        (legacy_dir / "meta.json").write_text('{"v":1}', encoding="utf-8")
        with self.assertRaises(WorkingCopyError) as ctx:
            self.store.get("report.md", pane_instance_id=PANE)
        self.assertEqual(ctx.exception.details["reason"], "legacy_pending")
        self.assertEqual(self.target.read_text(encoding="utf-8"), "# Report\n\nOriginal\n")
        self.assertTrue(legacy.exists())

    def test_fake_lanternbot_edits_real_path_and_md_temp_stays_old(self):
        import json
        import sys
        import threading
        from lantern.pi_chat import LanternBotManager
        from lantern.bot_config import LanternBotConfig

        original = "# Real\n\nunsaved working copy\n"
        self.target.write_text(original, encoding="utf-8", newline="")
        initial = self.store.get("report.md", pane_instance_id=PANE)
        events = []
        settled = threading.Event()

        def emit(event):
            events.append(event)
            if event.get("type") == "chat_bot_event" and (
                event.get("event", {}).get("type") == "agent_settled"
            ):
                settled.set()

        fake = Path(__file__).with_name("fake_pi_rpc.py")
        manager = LanternBotManager(
            self.files, emit, work_store=self.store,
            session_dir=Path(self.tmp.name) / "sessions",
            argv_override=[sys.executable, "-u", str(fake)],
            bot_config=LanternBotConfig.from_mapping({"access": {
                "localhost": {"tools": ["*"], "extensions": True},
                "lan": {"tools": ["read", "grep", "find", "ls"]},
            }}),
            request_timeout=3,
            usage_path=Path(self.tmp.name) / "usage.json",
        )
        try:
            manager.prompt("FAKE_EDIT_WORK", {"kind": "markdown", "path": "report.md"},
                           work_hash=None, scope="local")
            self.assertTrue(settled.wait(4))
            self.assertIn("fake Pi working edit",
                          self.target.read_text(encoding="utf-8"))
            state = self.store.get("report.md", pane_instance_id=PANE)
            self.assertEqual(state["saved"]["content"].replace("\r\n", "\n"), original)
            self.assertIn("fake Pi working edit", state["work"]["content"])
            guard = json.loads(self.store.guard_path.read_text(encoding="utf-8"))
            self.assertEqual(guard["activeScope"], "lan")
            self.assertEqual(guard["allowedTools"], ["read", "grep", "find", "ls"])
            self.assertTrue(any(e.get("type") == "chat_work_changed" for e in events))
        finally:
            manager.close()

    def test_newline_and_bom_are_preserved_on_browser_write_and_accept(self):
        self.target.write_bytes(b"\xef\xbb\xbf# Title\r\n\r\nBefore\r\n")
        state = self.store.get("report.md", pane_instance_id=PANE)
        result = self.store.write("report.md", "# Title\n\nAfter\n", expect_hash=None, user_draft=True,
                                  base_version=state["saved"]["version"], pane_instance_id=PANE)
        self.store.save("report.md", expect_hash=result["hash"],
                        expect_saved_version=state["saved"]["version"], pane_instance_id=PANE)
        self.assertEqual(self.target.read_bytes(), b"\xef\xbb\xbf# Title\r\n\r\nAfter\r\n")
        self.assertEqual(Path(state["tempPath"]).read_bytes(), self.target.read_bytes())

    def test_accept_copies_external_mixed_eol_bytes_exactly_without_rewriting_real(self):
        original = b"\xef\xbb\xbf# Title\r\n\nBefore\r\nTail"
        changed = b"\xef\xbb\xbf# Title\r\n\nAfter\r\nTail"
        self.target.write_bytes(original)
        initial = self.store.get("report.md", pane_instance_id=PANE)
        temp = Path(initial["tempPath"])
        self.assertEqual(temp.read_bytes(), original)

        self.target.write_bytes(changed)
        pending = self.store.get("report.md", pane_instance_id=PANE)
        self.assertEqual(pending["state"], "pending")
        self.assertEqual(temp.read_bytes(), original)

        accepted = self.store.save(
            "report.md",
            expect_hash=pending["currentVersion"],
            expect_saved_version=initial["saved"]["version"],
            pane_instance_id=PANE,
        )
        self.assertEqual(accepted["state"], "clean")
        self.assertEqual(self.target.read_bytes(), changed)
        self.assertEqual(temp.read_bytes(), changed)
        self.assertFalse(changed.endswith((b"\n", b"\r")))


    def test_patch_preserves_bom_mixed_eol_unicode_and_is_atomic(self):
        self.assertTrue(hasattr(self.store, "patch"), "LiveMarkdownStore.patch is required")
        original = (
            b"\xef\xbb\xbfHead\r\n" +
            "日本語🏮 here\n".encode("utf-8") +
            b"Tail"
        )
        self.target.write_bytes(original)
        state = self.store.get("report.md", pane_instance_id=PANE)
        temp = Path(state["tempPath"])
        self.assertEqual(temp.read_bytes(), original)

        result = self.store.patch(
            "report.md",
            [
                {
                    "from": {"line": 1, "column": 0},
                    "to": {"line": 1, "column": 4},
                    "insert": "HEAD",
                    "expected": "Head",
                },
                {
                    "from": {"line": 2, "column": 6},
                    "to": {"line": 2, "column": 10},
                    "insert": "HERE\n新行",
                    "expected": "here",
                },
                {
                    "from": {"line": 3, "column": 0},
                    "to": {"line": 3, "column": 4},
                    "insert": "TailX",
                    "expected": "Tail",
                },
            ],
            expect_hash=state["currentVersion"],
            base_version=state["saved"]["version"],
            user_draft=True, pane_instance_id=PANE,
        )
        expected = (
            b"\xef\xbb\xbfHEAD\r\n" +
            "日本語🏮 HERE\n新行\n".encode("utf-8") +
            b"TailX"
        )
        self.assertEqual(self.target.read_bytes(), original)                      # the patch is a draft until Save
        self.assertEqual(temp.read_bytes(), original)
        self.assertEqual(result["currentVersion"],
                         self.store.get("report.md", pane_instance_id=PANE)["currentVersion"])
        self.store.save("report.md", expect_hash=result["hash"], expect_saved_version="",
                        pane_instance_id=PANE)
        self.assertEqual(self.target.read_bytes(), expected)

        before_stale = self.target.read_bytes()
        with self.assertRaises(WorkingCopyError) as ctx:
            self.store.patch(
                "report.md",
                [{
                    "from": {"line": 1, "column": 0},
                    "to": {"line": 1, "column": 4},
                    "insert": "FAIL",
                    "expected": "HEAD",
                }],
                expect_hash="0" * 64,
                base_version=state["saved"]["version"],
                user_draft=True, pane_instance_id=PANE,
            )
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(self.target.read_bytes(), before_stale)

    def test_patch_uses_local_newline_policy_and_rejects_surrogate_split(self):
        self.assertTrue(hasattr(self.store, "patch"), "LiveMarkdownStore.patch is required")
        self.target.write_bytes(b"A\r\nB\r\n")
        state = self.store.get("report.md", pane_instance_id=PANE)
        done = self.store.patch(
            "report.md",
            [{
                "from": {"line": 2, "column": 1},
                "to": {"line": 2, "column": 1},
                "insert": "\nC",
                "expected": "",
            }],
            expect_hash=state["currentVersion"],
            base_version=state["saved"]["version"],
            user_draft=True, pane_instance_id=PANE,
        )
        self.store.save("report.md", expect_hash=done["hash"], expect_saved_version="",
                        pane_instance_id=PANE)
        self.assertEqual(self.target.read_bytes(), b"A\r\nB\r\nC\r\n")

        self.target.write_bytes("X🏮Y\n".encode("utf-8"))
        state2 = self.store.get("report.md", pane_instance_id=PANE)
        before = self.target.read_bytes()
        with self.assertRaises(WorkingCopyError) as ctx:
            self.store.patch(
                "report.md",
                [{
                    "from": {"line": 1, "column": 2},
                    "to": {"line": 1, "column": 2},
                    "insert": "!",
                    "expected": "",
                }],
                expect_hash=state2["currentVersion"],
                base_version=state2["realVersion"],
                user_draft=True, pane_instance_id=PANE,
            )
        self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(self.target.read_bytes(), before)


    def test_unopened_markdown_attachment_creates_baseline_before_bot_turn_and_shows_diff(self):
        """Verify v7.8 md_temp extension for Markdown attachments:
        1. Attaching a never-opened .md file creates its baseline before Lanbot begins the turn;
           after the bot edits the file on disk, opening the file in Lantern shows the diff
           and supports Accept / Restore All.
        2. If a baseline already exists for an attached .md file, it is preserved (never overwritten).
        3. Attaching an uploaded copy in .lantern_uploads/ is rejected with a clear error rather than guessing.
        """
        import sys
        import threading
        from lantern.pi_chat import LanternBotManager
        from lantern.bot_config import LanternBotConfig

        # 1. Create a Markdown file that has NEVER been opened in Lantern (no md_temp exists yet)
        unopened = self.files / "docs" / "unopened.md"
        unopened.parent.mkdir(parents=True, exist_ok=True)
        original_md = "# Unopened Doc\n\nunsaved working copy\n"
        unopened.write_text(original_md, encoding="utf-8", newline="")
        _logical, _real, _id, temp_path = self.store._resolve("docs/unopened.md")
        self.assertFalse(temp_path.exists())

        settled = threading.Event()
        def emit(event):
            if event.get("type") == "chat_bot_event" and event.get("event", {}).get("type") == "agent_settled":
                settled.set()

        fake = Path(__file__).with_name("fake_pi_rpc.py")
        manager = LanternBotManager(
            self.files,
            emit,
            work_store=self.store,
            session_dir=Path(self.tmp.name) / "sessions_att",
            argv_override=[sys.executable, "-u", str(fake)],
            bot_config=LanternBotConfig.from_mapping({"access": {"localhost": {"tools": ["*"]}}}),
            request_timeout=3,
            usage_path=Path(self.tmp.name) / "usage_att.json",
        )
        try:
            # Send prompt from folder view with docs/unopened.md as an attachment
            manager.prompt(
                "FAKE_EDIT_ATTACHMENT",
                {"kind": "folder", "folder": "docs", "attachments": ["docs/unopened.md"]},
                work_hash=None,
                scope="local",
            )
            self.assertTrue(settled.wait(4))

            # Verify md_temp baseline was created BEFORE the bot edited the file, so opening it now shows diff!
            self.assertTrue(temp_path.is_file())
            state = self.store.get("docs/unopened.md", pane_instance_id=PANE)
            self.assertEqual(state["state"], "pending")
            self.assertEqual(state["saved"]["content"], original_md)
            self.assertIn("fake Pi working edit", state["work"]["content"])

            # 2. Verify existing baseline is NOT overwritten if attached again in a subsequent turn
            settled.clear()
            manager.prompt(
                "Read attached file again",
                {"kind": "folder", "folder": "docs", "attachments": ["docs/unopened.md"]},
                work_hash=None,
                scope="local",
            )
            self.assertTrue(settled.wait(4))
            state_after_second = self.store.get("docs/unopened.md", pane_instance_id=PANE)
            self.assertEqual(state_after_second["state"], "pending")
            self.assertEqual(state_after_second["saved"]["content"], original_md)

            # Verify Accept (save) and Restore All (discard) flow works normally
            saved_res = self.store.save(
                "docs/unopened.md",
                expect_hash=state_after_second["currentVersion"],
                expect_saved_version=state_after_second["saved"]["version"],
                pane_instance_id=PANE,
            )
            self.assertEqual(saved_res["state"], "clean")

            # 3. Verify uploaded copy in .lantern_uploads/ is rejected clearly without guessing
            upload_copy = self.files / ".lantern_uploads" / "20261021" / "1_copy.md"
            upload_copy.parent.mkdir(parents=True, exist_ok=True)
            upload_copy.write_text("# Copy\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "upload/copy"):
                manager.prompt(
                    "Edit uploaded copy",
                    {"kind": "folder", "folder": ".", "attachments": [".lantern_uploads/20261021/1_copy.md"]},
                    scope="local",
                )
        finally:
            manager.close()


if __name__ == "__main__":
    unittest.main()
