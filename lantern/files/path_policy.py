"""Cross-platform path conversion and validation for Lantern File Manager.

The browser speaks URL paths, while File Manager services use decoded logical
paths and pathlib objects.  This module is the only place that converts between
those representations or applies platform filename rules.
"""
from __future__ import annotations

import os
import sys
import urllib.parse
from pathlib import Path
from typing import Callable, Optional, Union

from ..roots import RootSet


class InvalidPath(ValueError):
    """The supplied path cannot be represented safely by Lantern."""


_WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_WINDOWS_INVALID_CHARS = frozenset('<>:"/\\|?*')
_DEFAULT_INTERNAL_PREFIXES = (
    ".lantern-uploading-",
    ".lantern-password-",
    ".lantern-op-",
)


class PathPolicy:
    """Own root containment, URL conversion, and platform filename semantics."""

    def __init__(
        self,
        root: Union[Path, RootSet],
        *,
        platform: Optional[str] = None,
        is_protected: Optional[Callable[[Path], bool]] = None,
        internal_prefixes: tuple[str, ...] = _DEFAULT_INTERNAL_PREFIXES,
    ) -> None:
        self.roots = root if isinstance(root, RootSet) else RootSet([root])
        self.root = self.roots.primary
        self.platform = self._normalize_platform(platform)
        self._is_protected = is_protected
        self._internal_prefixes = tuple(str(item) for item in internal_prefixes)

    @staticmethod
    def _normalize_platform(value: Optional[str]) -> str:
        raw = str(value or "").strip().lower()
        if raw in {"win", "win32", "windows", "nt"}:
            return "windows"
        if raw in {"darwin", "mac", "macos", "osx"}:
            return "macos"
        if raw in {"linux", "posix"}:
            return "linux"
        if raw:
            raise ValueError(f"unsupported platform: {value}")
        if os.name == "nt":
            return "windows"
        if sys.platform == "darwin":
            return "macos"
        return "linux"

    @property
    def case_sensitive(self) -> bool:
        return self.platform != "windows"

    def comparison_key(self, value: str) -> str:
        text = str(value)
        return text if self.case_sensitive else text.casefold()

    @staticmethod
    def _reject_nul(value: str) -> None:
        if "\x00" in value:
            raise InvalidPath("path contains a null byte")

    def _is_internal_component(self, component: str) -> bool:
        key = self.comparison_key(component)
        return any(key.startswith(self.comparison_key(prefix)) for prefix in self._internal_prefixes)

    def logical_parts(self, logical_path: str) -> tuple[str, ...]:
        """Split a decoded logical path without URL-decoding it again."""
        raw = str(logical_path or "")
        self._reject_nul(raw)
        raw = raw.replace("\\", "/")
        parts: list[str] = []
        for component in raw.split("/"):
            if not component or component == ".":
                continue
            if component == "..":
                raise PermissionError("parent traversal is not allowed")
            if self._is_internal_component(component):
                raise PermissionError("internal staging files are not published")
            parts.append(component)
        return tuple(parts)

    def decode_url_path(self, url_path: str) -> str:
        """Decode one URL-path layer, ignoring a query or fragment if present."""
        raw = str(url_path or "")
        raw = raw.split("?", 1)[0].split("#", 1)[0]
        try:
            decoded = urllib.parse.unquote(raw, encoding="utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise InvalidPath("path is not valid UTF-8") from exc
        self._reject_nul(decoded)
        return decoded

    def from_url_path(self, url_path: str) -> Path:
        return self.from_logical_path(self.decode_url_path(url_path))

    def from_logical_path(self, logical_path: str) -> Path:
        root, rest = self.roots.root_for_parts(self.logical_parts(logical_path))
        resolved = self.ensure_under_root(root.joinpath(*rest))
        if resolved != root and root not in resolved.parents:
            raise PermissionError("path is outside its selected root")
        return resolved

    def ensure_under_root(self, path: Path) -> Path:
        """Resolve symlinks and reject any path that escapes the configured root."""
        raw = str(path)
        self._reject_nul(raw)
        resolved = Path(path).resolve(strict=False)
        if not self.roots.contains(resolved):
            raise PermissionError("path is outside root")
        if self._is_protected is not None and self._is_protected(resolved):
            raise PermissionError("Lantern configuration is local-only")
        return resolved

    def ensure_entry_under_root(self, path: Path) -> Path:
        """Validate a directory *entry* without following a symlink leaf.

        Mutations (delete, rename, move, duplicate, copy source) act on the
        entry the user sees.  A symlink is that entry; its target may lie
        anywhere.  Only the parent directory is resolved and contained, so
        ``rm link`` never touches ``link``'s target.
        """
        raw = str(path)
        self._reject_nul(raw)
        candidate = Path(path)
        if not candidate.is_symlink():
            at = candidate.resolve(strict=False)
            if at == self.root or at in self.roots.roots or self.roots.is_virtual(at):
                return at
        parent = self.ensure_under_root(candidate.parent)
        entry = parent / candidate.name
        if self._is_protected is not None and not entry.is_symlink() and self._is_protected(entry):
            raise PermissionError("Lantern configuration is local-only")
        return entry

    def entry_from_logical_path(self, logical_path: str) -> Path:
        parts = self.logical_parts(logical_path)
        root, rest = self.roots.root_for_parts(parts)
        if not rest:
            return root
        entry = self.ensure_entry_under_root(root.joinpath(*rest))
        if entry != root and root not in entry.parents:
            raise PermissionError("entry is outside its selected root")
        return entry

    def entry_from_url_path(self, url_path: str) -> Path:
        return self.entry_from_logical_path(self.decode_url_path(url_path))

    def _logical_of(self, resolved: Path) -> str:
        try:
            return self.roots.logical(resolved)
        except ValueError as exc:
            raise PermissionError("path is outside root") from exc

    def entry_relative_path(self, path: Path) -> str:
        return self._logical_of(self.ensure_entry_under_root(path))

    def entry_url_path(self, path: Path) -> str:
        rel = self.entry_relative_path(path)
        return "/" if not rel else "/" + self.quote_logical_path(rel)

    def relative_path(self, path: Path) -> str:
        """Return a decoded logical path; outside-root paths are never guessed."""
        return self._logical_of(self.ensure_under_root(path))

    @staticmethod
    def quote_logical_path(logical_path: str) -> str:
        """Encode each logical component exactly once for use in a URL path."""
        raw = str(logical_path or "")
        if "\x00" in raw:
            raise InvalidPath("path contains a null byte")
        normalized = raw.replace("\\", "/")
        return "/".join(urllib.parse.quote(component, safe="") for component in normalized.split("/"))

    def url_path(self, path: Path) -> str:
        rel = self.relative_path(path)
        return "/" if not rel else "/" + self.quote_logical_path(rel)

    def validate_component(self, name: str, *, fallback: Optional[str] = None) -> str:
        """Validate one destination filename without silently renaming it."""
        raw = str(name)
        if raw == "" and fallback is not None:
            raw = str(fallback)
        self._reject_nul(raw)
        if not raw or raw in {".", ".."}:
            raise InvalidPath("bad filename component")
        if "/" in raw or "\\" in raw:
            raise InvalidPath("filename component contains a path separator")
        if any(ord(char) < 32 or ord(char) == 127 for char in raw):
            raise InvalidPath("filename component contains a control character")
        if self._is_internal_component(raw):
            raise PermissionError("internal staging files are reserved")
        if self.platform == "windows":
            if raw[-1] in {" ", "."}:
                raise InvalidPath("Windows filenames cannot end with a space or dot")
            if any(char in _WINDOWS_INVALID_CHARS for char in raw):
                raise InvalidPath("filename contains a character reserved by Windows")
            base = raw.split(".", 1)[0].rstrip(" .").upper()
            if base in _WINDOWS_RESERVED_NAMES:
                raise InvalidPath("filename is reserved by Windows")
        return raw

    def destination(self, parent: Path, name: str, *, fallback: Optional[str] = None) -> Path:
        parent_resolved = self.ensure_under_root(parent)
        component = self.validate_component(name, fallback=fallback)
        candidate = parent_resolved / component
        # Validate containment and protected-path policy through the resolved
        # target, but preserve the requested lexical spelling. Resolving the
        # return value loses case-only rename destinations on Windows and on
        # case-insensitive macOS volumes.
        self.ensure_under_root(candidate)
        return candidate
