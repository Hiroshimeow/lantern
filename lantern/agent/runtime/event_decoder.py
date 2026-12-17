"""Decode Pi JSONL protocol lines and normalize stream delta shapes."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Optional


@dataclass(frozen=True)
class DecodedPiLine:
    """Result of decoding one line from Pi's JSONL stdout stream."""

    event: Optional[dict[str, Any]] = None
    warning_line: str = ""


class PiEventDecoder:
    """Owns JSONL framing and Pi event-shape compatibility."""

    warning_limit = 2000

    def decode_line(self, raw: str) -> DecodedPiLine:
        line = str(raw or "").rstrip("\r\n")
        if not line:
            return DecodedPiLine()
        try:
            event = json.loads(line)
        except (TypeError, ValueError):
            return DecodedPiLine(warning_line=line[: self.warning_limit])
        if not isinstance(event, dict):
            return DecodedPiLine()
        return DecodedPiLine(event=event)

    @staticmethod
    def response_id(event: dict[str, Any]) -> str:
        if str(event.get("type") or "") != "response":
            return ""
        return str(event.get("id") or "")

    @staticmethod
    def extract_stream_deltas(event: dict[str, Any]) -> tuple[str, str]:
        """Return ``(text_delta, thinking_delta)`` across supported Pi shapes."""
        text_delta = ""
        thinking_delta = ""
        event_type = str(event.get("type") or "")
        if event_type in ("message_update", "assistant_delta") and isinstance(event.get("delta"), str):
            text_delta = event["delta"]
        elif event_type == "thinking_delta" and isinstance(event.get("delta"), str):
            thinking_delta = event["delta"]

        inner = event.get("assistantMessageEvent") or event.get("event")
        if isinstance(inner, dict):
            inner_type = str(inner.get("type") or "")
            if inner_type == "text_delta":
                text_delta = str(inner.get("delta") or inner.get("text") or text_delta)
            elif inner_type in ("thinking_delta", "reasoning_delta"):
                thinking_delta = str(
                    inner.get("delta")
                    or inner.get("thinking")
                    or inner.get("text")
                    or thinking_delta
                )
        return text_delta, thinking_delta