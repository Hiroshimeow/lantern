from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from lantern.agent.context import ContextBuilder


class ContextBuilderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="lantern-context-")
        self.root = Path(self.temp.name) / "project"
        self.root.mkdir()
        self.builder = ContextBuilder(
            self.root,
            markdown_suffixes={".md", ".markdown"},
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_normalize_preserves_unicode_paths_and_bounds_turn_specific_fields(self) -> None:
        folder = self.root / "t\u00e0i li\u1ec7u" / "\u65e5\u672c"
        folder.mkdir(parents=True)
        attachment = folder / "notes #1.txt"
        attachment.write_text("context", encoding="utf-8")

        normalized = self.builder.normalize(
            {
                "kind": "files",
                "folder": "t\u00e0i li\u1ec7u/\u65e5\u672c",
                "markdownMode": "paged",
                "line": 99_999_999,
                "selectedText": "x" * 9000,
                "attachments": [
                    {"path": "t\u00e0i li\u1ec7u/\u65e5\u672c/notes #1.txt"},
                    str(attachment),
                ],
            }
        )

        self.assertEqual(normalized["kind"], "folder")
        self.assertEqual(Path(normalized["folder"]), folder.resolve())
        self.assertEqual(normalized["markdownMode"], "visual")
        self.assertEqual(normalized["line"], 10_000_000)
        self.assertEqual(len(normalized["selectedText"]), 8000)
        self.assertEqual(normalized["attachments"], [str(attachment.resolve())])

    def test_normalize_rejects_escape_and_uploaded_markdown_copy(self) -> None:
        with self.assertRaisesRegex(ValueError, "inside the configured root"):
            self.builder.normalize({"kind": "file", "path": "../outside.txt"})

        upload = self.root / ".lantern_uploads" / "drop" / "copy.md"
        upload.parent.mkdir(parents=True)
        upload.write_text("# copied", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Markdown"):
            self.builder.normalize(
                {
                    "kind": "folder",
                    "folder": ".",
                    "attachments": [{"path": str(upload), "source": "drop"}],
                }
            )

    def test_build_prompt_preserves_protocol_and_slash_command_bypass(self) -> None:
        context = {
            "kind": "markdown",
            "logicalPath": "docs/spec.md",
            "workingPath": str(self.root / "docs" / "spec.md"),
            "line": 42,
            "selectedText": "selected",
            "attachments": ["a.py", {"path": "b.txt"}],
            "customSystemPrompt": "Be exact",
            "skillPaths": ["skills/a", "skills/b"],
        }
        self.assertEqual(ContextBuilder.build_prompt("  /mcp list  ", context), "/mcp list")

        prompt = ContextBuilder.build_prompt("Explain this section", context)
        self.assertIn("logicalPath: docs/spec.md", prompt)
        self.assertIn("selectedText:\nselected", prompt)
        self.assertIn("attachments:\n- a.py\n- b.txt", prompt)
        self.assertIn("customSystemPrompt:\nBe exact", prompt)
        self.assertIn("skillPaths:\n- skills/a\n- skills/b", prompt)
        self.assertTrue(prompt.endswith("<user_request>\nExplain this section\n</user_request>"))

    def test_build_prompt_rejects_empty_and_oversized_messages(self) -> None:
        with self.assertRaisesRegex(ValueError, "empty"):
            ContextBuilder.build_prompt("   ")
        with self.assertRaisesRegex(ValueError, "too large"):
            ContextBuilder.build_prompt("x" * 200_001)

    def test_history_hydration_is_bounded_and_extracts_open_file(self) -> None:
        messages = [
            {
                "role": "user",
                "content": (
                    "<lantern_context>\nlogicalPath: docs/\u65e5\u672c.md\n</lantern_context>"
                    "\n\n<user_request>\nQuestion 0\n</user_request>"
                ),
            },
            {"role": "assistant", "content": "Answer 0"},
        ]
        messages.extend(
            {"role": "user", "content": f"Question {index}"}
            for index in range(1, 18)
        )

        block = ContextBuilder.build_history_hydration_block(messages)

        self.assertTrue(block.startswith("<conversation_history>"))
        self.assertTrue(block.endswith("</conversation_history>"))
        self.assertNotIn("Question 0", block)
        self.assertIn("Question 17", block)
        self.assertEqual(block.count("[Turn "), 16)

        first_two = ContextBuilder.build_history_hydration_block(messages[:2])
        self.assertIn("file open during this turn: docs/\u65e5\u672c.md", first_two)
        self.assertIn("Question 0", first_two)
        self.assertIn("Answer 0", first_two)


if __name__ == "__main__":
    unittest.main()
