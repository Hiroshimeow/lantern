"""The error type of the Markdown working-copy store (see live_markdown.LiveMarkdownStore)."""
from __future__ import annotations

from typing import Any



class WorkingCopyError(Exception):
    def __init__(self, status: int, message: str, *, reason: str | None = None, **details: Any):
        super().__init__(message)
        self.status = status
        self.details = dict(details)
        if reason:
            self.details["reason"] = reason
