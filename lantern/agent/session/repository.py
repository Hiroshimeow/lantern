"""Durable cross-platform storage for Lantern Pi sessions."""
from __future__ import annotations

import copy
import json
import os
import tempfile
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, Optional


_ALLOWED_SESSION_RECORD_TYPES = frozenset(
    {
        "model_change",
        "thinking_level_change",
        "usage",
        "compaction",
        "context_edit",
        "branch_summary",
        "custom",
        "custom_message",
        "label",
        "session_info",
    }
)
_MESSAGE_ROLES = frozenset({"user", "assistant", "toolResult", "tool"})


class SessionRepository:
    """Own atomic text writes and low-level Pi session JSON/JSONL storage.

    All paths are provided by the caller. This keeps discovery roots explicit in
    tests and prevents persistence code from silently depending on ``~/.pi``.
    """

    def __init__(
        self,
        *,
        cache_limit: int = 128,
        replace: Callable[[os.PathLike[str] | str, os.PathLike[str] | str], None] = os.replace,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.cache_limit = max(1, int(cache_limit))
        self._replace = replace
        self._sleep = sleep
        self._cache_lock = threading.RLock()
        self._message_cache: OrderedDict[
            tuple[str, int, int], list[dict[str, Any]]
        ] = OrderedDict()

    @staticmethod
    def _normalize_newlines(content: str) -> str:
        return str(content).replace("\r\n", "\n").replace("\r", "\n")

    @staticmethod
    def _resolved_key(path: Path) -> str:
        return str(Path(path).resolve(strict=False))

    def invalidate(self, path: Path) -> None:
        """Remove all cached versions of one path."""
        key = self._resolved_key(path)
        with self._cache_lock:
            stale = [cache_key for cache_key in self._message_cache if cache_key[0] == key]
            for cache_key in stale:
                self._message_cache.pop(cache_key, None)

    def atomic_write_text(self, target: Path, content: str) -> None:
        """Atomically replace one UTF-8 text file using explicit LF newlines."""
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(
            prefix=f".{target.stem}-",
            suffix=".tmp",
            dir=str(target.parent),
        )
        tmp_path: Optional[Path] = Path(tmp)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(self._normalize_newlines(content))
                handle.flush()
                try:
                    os.fsync(handle.fileno())
                except OSError:
                    pass
            for attempt in range(8):
                try:
                    self._replace(tmp_path, target)
                    tmp_path = None
                    self.invalidate(target)
                    break
                except (PermissionError, OSError):
                    if attempt == 7:
                        raise
                    self._sleep(0.025 * (attempt + 1))
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    @staticmethod
    def _names_path(session_dir: Path) -> Path:
        return Path(session_dir) / "lantern-session-names.json"

    def load_names(self, session_dir: Path) -> dict[str, str]:
        path = self._names_path(session_dir)
        if not path.is_file():
            return {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError, TypeError):
            return {}
        if not isinstance(raw, dict):
            return {}
        return {
            str(key): str(value)
            for key, value in raw.items()
            if str(value).strip()
        }

    def save_names(self, session_dir: Path, mapping: dict[str, str]) -> None:
        clean = {
            str(key): str(value)
            for key, value in mapping.items()
            if str(value).strip()
        }
        self.atomic_write_text(
            self._names_path(session_dir),
            json.dumps(clean, ensure_ascii=False, indent=2) + "\n",
        )

    def extract_session_id(self, path: Path, *, max_lines: int = 11) -> str:
        path = Path(path)
        fallback = path.stem
        try:
            if not path.is_file():
                return fallback
            with path.open("r", encoding="utf-8", errors="replace", newline=None) as handle:
                for index, raw_line in enumerate(handle):
                    if index >= max(1, int(max_lines)):
                        break
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except (json.JSONDecodeError, TypeError):
                        continue
                    if not isinstance(obj, dict):
                        continue
                    if obj.get("type") == "session" and obj.get("id"):
                        return str(obj["id"]).strip() or fallback
                    if obj.get("sessionId"):
                        return str(obj["sessionId"]).strip() or fallback
        except (OSError, UnicodeError):
            return fallback
        return fallback

    @staticmethod
    def _cache_key(path: Path) -> Optional[tuple[str, int, int]]:
        try:
            stat = path.stat()
            return (
                str(path.resolve(strict=False)),
                int(stat.st_mtime_ns),
                int(stat.st_size),
            )
        except OSError:
            return None

    def load_messages(self, jsonl_path: Optional[Path]) -> list[dict[str, Any]]:
        if jsonl_path is None:
            return []
        path = Path(jsonl_path)
        if not path.is_file():
            return []
        cache_key = self._cache_key(path)
        if cache_key is not None:
            with self._cache_lock:
                cached = self._message_cache.get(cache_key)
                if cached is not None:
                    self._message_cache.move_to_end(cache_key)
                    return copy.deepcopy(cached)

        loaded: list[dict[str, Any]] = []
        try:
            with path.open("r", encoding="utf-8", errors="replace", newline=None) as handle:
                for raw_line in handle:
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except (json.JSONDecodeError, TypeError):
                        continue
                    if not isinstance(obj, dict):
                        continue
                    message = obj.get("message") if isinstance(obj.get("message"), dict) else obj
                    role = str(message.get("role") or "")
                    if role in _MESSAGE_ROLES:
                        loaded.append(copy.deepcopy(message))
        except (OSError, UnicodeError):
            return []

        if cache_key is not None:
            with self._cache_lock:
                self.invalidate(path)
                self._message_cache[cache_key] = copy.deepcopy(loaded)
                while len(self._message_cache) > self.cache_limit:
                    self._message_cache.popitem(last=False)
        return copy.deepcopy(loaded)

    def repair_session_file(self, path: Path) -> bool:
        """Promote the first session header and remove invalid JSONL records."""
        path = Path(path)
        try:
            if not path.is_file() or path.stat().st_size == 0:
                return False
            raw_bytes = path.read_bytes()
            raw_text = raw_bytes.decode("utf-8", errors="replace")
            raw_lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
        except (OSError, UnicodeError):
            return False
        if not raw_lines:
            return False

        header_index = -1
        for index, line in enumerate(raw_lines):
            try:
                obj = json.loads(line)
            except (json.JSONDecodeError, TypeError):
                continue
            if isinstance(obj, dict) and obj.get("type") == "session":
                header_index = index
                break
        if header_index < 0:
            return False

        valid_lines = [raw_lines[header_index]]
        modified = (
            header_index != 0
            or b"\r" in raw_bytes
            or not raw_bytes.endswith(b"\n")
        )
        for index, line in enumerate(raw_lines):
            if index == header_index:
                continue
            try:
                obj = json.loads(line)
            except (json.JSONDecodeError, TypeError):
                modified = True
                continue
            if not isinstance(obj, dict):
                modified = True
                continue
            record_type = obj.get("type")
            if record_type == "session":
                modified = True
                continue
            if record_type == "message":
                if "id" not in obj and "parentId" not in obj:
                    modified = True
                    continue
            elif record_type not in _ALLOWED_SESSION_RECORD_TYPES:
                modified = True
                continue
            valid_lines.append(line)

        if modified:
            self.atomic_write_text(path, "\n".join(valid_lines) + "\n")
        return True