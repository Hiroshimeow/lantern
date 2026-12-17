from __future__ import annotations

import json
import unittest

from lantern.agent.runtime.event_decoder import PiEventDecoder


class PiEventDecoderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.decoder = PiEventDecoder()

    def test_blank_and_non_object_json_are_ignored(self) -> None:
        for raw in ("", "\r\n", "[]\n", '"text"\n', "null\n"):
            with self.subTest(raw=raw):
                decoded = self.decoder.decode_line(raw)
                self.assertIsNone(decoded.event)
                self.assertEqual(decoded.warning_line, "")

    def test_malformed_json_becomes_bounded_protocol_warning(self) -> None:
        raw = "{" + ("x" * 2500) + "\n"
        decoded = self.decoder.decode_line(raw)

        self.assertIsNone(decoded.event)
        self.assertEqual(len(decoded.warning_line), 2000)
        self.assertEqual(decoded.warning_line, raw.rstrip("\r\n")[:2000])

    def test_valid_unicode_event_is_preserved_exactly(self) -> None:
        event = {
            "type": "message_update",
            "delta": "Tiếng Việt 日本語 😀",
            "path": "Thư mục/100% #?.md",
        }
        decoded = self.decoder.decode_line(json.dumps(event, ensure_ascii=False) + "\r\n")

        self.assertEqual(decoded.event, event)
        self.assertEqual(decoded.warning_line, "")

    def test_response_id_is_returned_only_for_response_frames(self) -> None:
        self.assertEqual(
            self.decoder.response_id({"type": "response", "id": "req-1"}),
            "req-1",
        )
        self.assertEqual(self.decoder.response_id({"type": "event", "id": "req-1"}), "")
        self.assertEqual(self.decoder.response_id({"type": "response", "id": ""}), "")
        self.assertEqual(self.decoder.response_id({"type": "response"}), "")

    def test_top_level_text_and_thinking_deltas_match_existing_protocol(self) -> None:
        cases = (
            ({"type": "message_update", "delta": "hello"}, ("hello", "")),
            ({"type": "assistant_delta", "delta": " world"}, (" world", "")),
            ({"type": "thinking_delta", "delta": "reason"}, ("", "reason")),
            ({"type": "message_update", "delta": {"text": "ignored"}}, ("", "")),
        )
        for event, expected in cases:
            with self.subTest(event=event):
                self.assertEqual(self.decoder.extract_stream_deltas(event), expected)

    def test_nested_pi_delta_shapes_override_top_level_fallback(self) -> None:
        cases = (
            (
                {
                    "type": "message_update",
                    "delta": "fallback",
                    "assistantMessageEvent": {"type": "text_delta", "delta": "nested"},
                },
                ("nested", ""),
            ),
            (
                {"event": {"type": "text_delta", "text": "nested text"}},
                ("nested text", ""),
            ),
            (
                {"event": {"type": "thinking_delta", "thinking": "nested thought"}},
                ("", "nested thought"),
            ),
            (
                {"assistantMessageEvent": {"type": "reasoning_delta", "text": "reasoning"}},
                ("", "reasoning"),
            ),
        )
        for event, expected in cases:
            with self.subTest(event=event):
                self.assertEqual(self.decoder.extract_stream_deltas(event), expected)


if __name__ == "__main__":
    unittest.main()