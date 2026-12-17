from __future__ import annotations

import copy
import unittest

from lantern.agent.session.transcript import (
    TranscriptPipeline,
    extract_message_structured,
)


class TranscriptPipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.pipeline = TranscriptPipeline()

    def test_extract_preserves_unicode_thinking_and_tool_blocks(self) -> None:
        message = {
            "id": "m-1",
            "role": "assistant",
            "content": [
                {"type": "thinking", "thinking": "ph\u00e2n t\u00edch \ud83e\udde0"},
                {"type": "text", "text": "xin ch\u00e0o \u65e5\u672c\u8a9e"},
                {
                    "type": "toolCall",
                    "id": "tc-1",
                    "name": "read",
                    "arguments": {"path": "t\u00e0i li\u1ec7u/a b.md"},
                },
                {
                    "type": "toolResult",
                    "toolUseId": "tc-1",
                    "toolName": "read",
                    "content": [{"type": "text", "text": "k\u1ebft qu\u1ea3"}],
                },
            ],
        }

        parsed = extract_message_structured(message)

        self.assertEqual(parsed["text"], "xin ch\u00e0o \u65e5\u672c\u8a9e")
        self.assertEqual(parsed["thinking"], "ph\u00e2n t\u00edch \ud83e\udde0")
        self.assertEqual([tool["id"] for tool in parsed["tools"]], ["tc-1", "tc-1"])
        self.assertEqual(parsed["tools"][1]["result"], "k\u1ebft qu\u1ea3")

    def test_coalesce_preserves_tool_call_result_and_final_text_order(self) -> None:
        raw = [
            {"role": "user", "content": "run"},
            {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "inspect"},
                    {"type": "toolCall", "id": "tc", "name": "read", "arguments": {}},
                ],
            },
            {
                "role": "toolResult",
                "toolCallId": "tc",
                "toolName": "read",
                "content": "data",
            },
            {"role": "assistant", "content": [{"type": "text", "text": "done"}]},
            {"role": "assistant", "content": ""},
        ]

        merged = self.pipeline.coalesce(raw)

        self.assertEqual([item["role"] for item in merged], ["user", "assistant"])
        self.assertEqual(
            [block["type"] for block in merged[1]["content"]],
            ["thinking", "toolCall", "toolResult", "text"],
        )
        self.assertEqual(merged[1]["content"][2]["content"], "data")

    def test_reconcile_prefers_the_more_complete_source_deterministically(self) -> None:
        rpc = [
            {"role": "user", "content": "one"},
            {"role": "assistant", "content": "rpc answer"},
        ]
        local = rpc + [
            {"role": "user", "content": "two"},
            {"role": "assistant", "content": "local answer"},
        ]

        self.assertEqual(self.pipeline.reconcile(rpc, local), self.pipeline.coalesce(local))
        self.assertEqual(self.pipeline.reconcile(local, rpc), self.pipeline.coalesce(local))
        self.assertEqual(self.pipeline.reconcile(rpc, copy.deepcopy(rpc)), self.pipeline.coalesce(rpc))

    def test_paginate_is_bounded_unicode_safe_and_non_destructive(self) -> None:
        messages = [
            {"role": "user", "content": f"prompt {index}"}
            for index in range(5)
        ]
        messages.append(
            {
                "role": "assistant",
                "content": [
                    {"type": "toolCall", "id": "tc", "name": "bash", "arguments": {"cmd": "cat"}},
                    {
                        "type": "toolResult",
                        "toolUseId": "tc",
                        "toolName": "bash",
                        "content": "\u0111\ud83d\ude00" * 300,
                    },
                    {"type": "text", "text": "summary"},
                ],
            }
        )
        original = copy.deepcopy(messages)

        page = self.pipeline.paginate(
            messages,
            limit_messages=3,
            max_bytes=512_000,
            tool_preview_chars=200,
        )

        self.assertEqual(page["totalMessages"], 6)
        self.assertEqual(page["oldestIndex"], 3)
        self.assertTrue(page["hasMoreOlder"])
        self.assertEqual(len(page["messages"]), 3)
        tool_result = [
            tool
            for tool in page["messages"][-1]["toolCalls"]
            if "result" in tool
        ][0]
        self.assertTrue(tool_result["truncated"])
        self.assertEqual(
            tool_result["fullLength"],
            len(messages[-1]["content"][1]["content"]),
        )
        self.assertEqual(tool_result["msgIndex"], 5)
        self.assertEqual(messages, original)

    def test_paginate_honors_before_index_and_byte_budget(self) -> None:
        messages = [
            {"role": "assistant", "content": "x" * 20_000},
            {"role": "assistant", "content": "y" * 20_000},
            {"role": "assistant", "content": "z" * 20_000},
        ]

        page = self.pipeline.paginate(
            messages,
            before_index=2,
            limit_messages=100,
            max_bytes=32_000,
        )

        self.assertEqual(page["endIndex"], 2)
        self.assertEqual(len(page["messages"]), 1)
        self.assertEqual(page["oldestIndex"], 1)
        self.assertTrue(page["hasMoreOlder"])

    def test_full_output_returns_exact_tool_result_or_message_text(self) -> None:
        messages = [
            {
                "role": "assistant",
                "content": [
                    {"type": "toolResult", "toolUseId": "tc", "toolName": "read", "content": "full\noutput"},
                    {"type": "text", "text": "answer"},
                ],
            },
            {"role": "user", "content": "plain"},
        ]

        tool = self.pipeline.full_output(messages, 0, 0)
        text = self.pipeline.full_output(messages, 1, 99)

        self.assertEqual(tool["content"], "full\noutput")
        self.assertEqual(text["text"], "plain")
        with self.assertRaises(IndexError):
            self.pipeline.full_output(messages, 3, 0)


if __name__ == "__main__":
    unittest.main()
