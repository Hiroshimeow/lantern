"""Pure context normalization and Pi prompt construction."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Iterable, Optional

from ..session.transcript import extract_message_structured


class ContextBuilder:
    """Normalize browser context and build stable Pi protocol envelopes.

    Filesystem mutation, Markdown working-copy baselines, turn locking, and Pi
    transport remain outside this class.  The builder owns only deterministic,
    testable conversion of untrusted client context into canonical values.
    """

    _VALID_KINDS = frozenset({"folder", "file", "markdown"})
    _VALID_MARKDOWN_MODES = frozenset({"preview", "visual", "source"})
    _UPLOAD_SOURCES = frozenset({"upload", "paste", "drop", "picker"})

    def __init__(
        self,
        root: Path,
        *,
        markdown_suffixes: Optional[Iterable[str]] = None,
    ) -> None:
        self.root = Path(root).resolve(strict=False)
        suffixes = markdown_suffixes or {".md", ".markdown"}
        self.markdown_suffixes = frozenset(
            self._normalize_suffix(value) for value in suffixes if str(value).strip()
        )

    @staticmethod
    def _normalize_suffix(value: Any) -> str:
        suffix = str(value or "").strip().lower()
        if suffix and not suffix.startswith("."):
            suffix = "." + suffix
        return suffix

    def _canonical_path(self, value: Any) -> str:
        if isinstance(value, dict):
            value = value.get("path") or value.get("rel") or value.get("name") or ""
        raw = str(value or "").strip()
        if not raw:
            return ""
        if "\x00" in raw:
            raise ValueError("Chat context path contains a null byte")
        cleaned = raw.replace("\\", os.sep).replace("/", os.sep)
        candidate = Path(cleaned).expanduser()
        if not candidate.is_absolute():
            candidate = self.root / cleaned.lstrip("\\/")
        candidate = candidate.resolve(strict=False)
        try:
            candidate.relative_to(self.root)
        except ValueError as exc:
            raise ValueError(
                "Chat context path must stay inside the configured root"
            ) from exc
        return str(candidate)

    def _logical_path(self, absolute_path: str) -> str:
        candidate = Path(absolute_path).resolve(strict=False)
        try:
            return candidate.relative_to(self.root).as_posix()
        except ValueError as exc:
            raise ValueError(
                "Chat context path must stay inside the configured root"
            ) from exc

    @staticmethod
    def _attachment_value(item: Any) -> Any:
        if isinstance(item, dict):
            return item.get("path") or item.get("rel") or item.get("name") or ""
        return item

    def _is_uploaded_markdown(
        self,
        *,
        raw_value: Any,
        source: str,
        canonical: str,
    ) -> bool:
        raw = str(raw_value or "").strip()
        suffix = Path(raw).suffix.lower()
        if suffix not in self.markdown_suffixes:
            return False
        if source in self._UPLOAD_SOURCES:
            return True
        raw_logical = raw.replace("\\", "/").lstrip("/")
        if raw_logical == ".lantern_uploads" or raw_logical.startswith(
            ".lantern_uploads/"
        ):
            return True
        logical = self._logical_path(canonical)
        return logical == ".lantern_uploads" or logical.startswith(
            ".lantern_uploads/"
        )

    def normalize(self, context: Optional[dict[str, Any]]) -> dict[str, Any]:
        """Return contained, bounded, deduplicated context values."""
        source = context if isinstance(context, dict) else {}
        result: dict[str, Any] = {}

        kind = str(source.get("kind") or "unknown").strip().lower()
        if kind == "files":
            kind = "folder"
        result["kind"] = kind if kind in self._VALID_KINDS else "unknown"

        for key in ("path", "folder"):
            canonical = self._canonical_path(source.get(key))
            if canonical:
                result[key] = canonical

        mode = str(source.get("markdownMode") or "").strip().lower()
        if mode == "paged":
            mode = "visual"
        if mode in self._VALID_MARKDOWN_MODES:
            result["markdownMode"] = mode

        if source.get("line") not in (None, ""):
            try:
                line = int(source["line"])
            except (TypeError, ValueError) as exc:
                raise ValueError("Chat context line must be an integer") from exc
            if line > 0:
                result["line"] = min(line, 10_000_000)

        selected = str(source.get("selectedText") or "")
        if selected:
            result["selectedText"] = selected[:8000]

        raw_attachments = source.get("attachments")
        if not isinstance(raw_attachments, list):
            raw_attachments = source.get("attachmentPaths")
        if isinstance(raw_attachments, list):
            normalized: list[str] = []
            seen: set[str] = set()
            for item in raw_attachments[:32]:
                raw_value = self._attachment_value(item)
                if not str(raw_value or "").strip():
                    continue
                canonical = self._canonical_path(item)
                item_source = (
                    str(item.get("source") or "").strip().lower()
                    if isinstance(item, dict)
                    else ""
                )
                if self._is_uploaded_markdown(
                    raw_value=raw_value,
                    source=item_source,
                    canonical=canonical,
                ):
                    raise ValueError(
                        "Cannot determine the original project Markdown file for an "
                        f"upload/copy attachment: {Path(str(raw_value)).name}"
                    )
                comparison_key = os.path.normcase(canonical)
                if comparison_key in seen:
                    continue
                seen.add(comparison_key)
                normalized.append(canonical)
            if normalized:
                result["attachments"] = normalized

        return result

    @staticmethod
    def build_prompt(
        message: str,
        context: Optional[dict[str, Any]] = None,
    ) -> str:
        """Build the stable Lantern context/user-request envelope for Pi."""
        text = str(message or "").strip()
        if not text:
            raise ValueError("Chat message is empty")
        if len(text) > 200_000:
            raise ValueError("Chat message is too large")
        if text.startswith("/"):
            return text

        source = context if isinstance(context, dict) else {}
        fields: list[str] = []
        for key in (
            "kind",
            "folder",
            "path",
            "logicalPath",
            "workingPath",
            "markdownMode",
            "line",
        ):
            value = source.get(key)
            if value is not None and value != "":
                fields.append(f"{key}: {value}")

        selected = str(source.get("selectedText") or "")
        if selected:
            fields.append("selectedText:\n" + selected[:8000])

        attachments = source.get("attachments")
        if isinstance(attachments, list) and attachments:
            attachment_lines: list[str] = []
            for item in attachments:
                if isinstance(item, dict):
                    value = str(item.get("path") or item.get("name") or "").strip()
                else:
                    value = str(item or "").strip()
                if value:
                    attachment_lines.append(f"- {value}")
            if attachment_lines:
                fields.append("attachments:\n" + "\n".join(attachment_lines))

        custom_system = str(source.get("customSystemPrompt") or "").strip()
        if custom_system:
            fields.append("customSystemPrompt:\n" + custom_system[:8000])

        skill_paths = source.get("skillPaths")
        if isinstance(skill_paths, list) and skill_paths:
            clean_skill_paths = [
                str(path).strip() for path in skill_paths[:24] if str(path).strip()
            ]
            if clean_skill_paths:
                fields.append(
                    "skillPaths:\n" + "\n".join(f"- {path}" for path in clean_skill_paths)
                )

        block = "\n".join(fields) if fields else "kind: unknown"
        return (
            f"<lantern_context>\n{block}\n</lantern_context>\n\n"
            f"<user_request>\n{text}\n</user_request>"
        )

    @staticmethod
    def build_history_hydration_block(messages: list[dict[str, Any]]) -> str:
        """Build a bounded conversation-history block for a fresh Pi process."""
        if not messages:
            return ""
        lines: list[str] = []
        for index, message in enumerate(messages[-16:], 1):
            if not isinstance(message, dict):
                continue
            parsed = extract_message_structured(message)
            role = "User" if parsed.get("role") == "user" else "Assistant"
            raw_text = str(parsed.get("text") or "").strip()
            if not raw_text:
                continue

            context_match = re.search(
                r"<lantern_context>\s*([\s\S]*?)\s*</lantern_context>",
                raw_text,
            )
            context_file = ""
            if context_match:
                path_match = re.search(
                    r"(?:logicalPath|path):\s*([^\r\n]+)",
                    context_match.group(1),
                )
                if path_match:
                    context_file = path_match.group(1).strip()

            request_match = re.search(
                r"<user_request>\s*([\s\S]*?)\s*</user_request>",
                raw_text,
            )
            clean_text = (
                request_match.group(1).strip() if request_match else raw_text
            )[:2500]
            if not clean_text:
                continue
            context_tag = (
                f" (file open during this turn: {context_file})"
                if role == "User" and context_file
                else ""
            )
            lines.append(f"[Turn {index} - {role}{context_tag}]:\n{clean_text}")

        if not lines:
            return ""
        return (
            "<conversation_history>\n"
            + "\n\n".join(lines)
            + "\n</conversation_history>"
        )
