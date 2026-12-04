"""Persistent registry and runtime ownership for shared Lantern Pi sessions."""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Mapping, Optional

from .service import SessionService


class SessionSharingService:
    """Own shared-session persistence, owners, and viewer bindings.

    Session materialization and runtime creation remain orchestration concerns of
    ``LanternBotManager``. This service keeps the durable registry constrained to
    localhost session files and gives every child manager one synchronized view
    of runtime owners and viewer bindings.
    """

    def __init__(self, sessions: SessionService) -> None:
        self.sessions = sessions
        self.repository = sessions.repository
        self.registry_path = sessions.base_session_dir / "lantern-shared.json"
        self._lock = threading.RLock()
        self._owners: dict[str, Any] = {}
        self._bindings: dict[str, str] = {}

    @property
    def owners(self) -> dict[str, Any]:
        """Compatibility mapping shared by root and child managers."""
        return self._owners

    @property
    def bindings(self) -> dict[str, str]:
        """Compatibility mapping shared by root and child managers."""
        return self._bindings

    def _safe_local_file(self, value: Path) -> Optional[Path]:
        try:
            candidate = Path(value).expanduser().resolve(strict=False)
            local_dir = self.sessions.scope_dir("local")
            if (
                candidate.parent == local_dir
                and candidate.suffix.lower() == ".jsonl"
                and candidate.is_file()
            ):
                return candidate
        except (OSError, RuntimeError, ValueError):
            pass
        return None

    def load_registry(self) -> dict[str, str]:
        """Load only existing top-level localhost session files.

        A stale or unsafe stored path may fall back to ``<local>/<sessionId>.jsonl``
        for backward compatibility, but outside-root and LAN-session paths are
        never accepted.
        """
        with self._lock:
            try:
                raw = json.loads(self.registry_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError, TypeError):
                return {}
            if not isinstance(raw, dict):
                return {}

            local_dir = self.sessions.scope_dir("local")
            loaded: dict[str, str] = {}
            for raw_id, raw_path in raw.items():
                session_id = str(raw_id or "").strip()
                if not session_id:
                    continue
                stored = str(raw_path or "").strip()
                candidate = self._safe_local_file(Path(stored)) if stored else None
                if candidate is None:
                    candidate = self._safe_local_file(
                        local_dir / f"{session_id}.jsonl"
                    )
                if candidate is not None:
                    loaded[session_id] = str(candidate)
            return loaded

    def save_registry(self, mapping: Mapping[str, str]) -> dict[str, str]:
        """Atomically persist a sanitized registry and return what was written."""
        clean: dict[str, str] = {}
        for raw_id, raw_path in mapping.items():
            session_id = str(raw_id or "").strip()
            if not session_id:
                continue
            candidate = self._safe_local_file(Path(str(raw_path or "")))
            if candidate is not None:
                clean[session_id] = str(candidate)
        with self._lock:
            self.repository.atomic_write_text(
                self.registry_path,
                json.dumps(clean, ensure_ascii=False, indent=2) + "\n",
            )
        return clean

    def set_shared(
        self,
        session_id: str,
        session_path: Optional[Path],
        shared: bool,
    ) -> dict[str, str]:
        """Add or remove one localhost session from the durable registry."""
        clean_id = str(session_id or "").strip()
        if not clean_id:
            raise ValueError("sessionId is required to share or unshare a session")
        with self._lock:
            registry = self.load_registry()
            if shared:
                if session_path is None:
                    raise ValueError("session path is required to share a session")
                candidate = self._safe_local_file(Path(session_path))
                if candidate is None:
                    raise ValueError("only localhost session files can be shared")
                registry[clean_id] = str(candidate)
            else:
                registry.pop(clean_id, None)
                if session_path is not None:
                    registry.pop(Path(session_path).stem, None)
            return self.save_registry(registry)

    def set_owner(self, session_id: str, owner: Any) -> None:
        clean_id = str(session_id or "").strip()
        if not clean_id:
            raise ValueError("sessionId is required")
        with self._lock:
            self._owners[clean_id] = owner

    def owner(self, session_id: str) -> Any:
        with self._lock:
            return self._owners.get(str(session_id or "").strip())

    def remove_owner(self, session_id: str) -> Any:
        with self._lock:
            return self._owners.pop(str(session_id or "").strip(), None)

    def bind(self, binding_key: str, session_id: str) -> None:
        clean_key = str(binding_key or "").strip()
        clean_id = str(session_id or "").strip()
        if not clean_key or not clean_id:
            raise ValueError("binding key and sessionId are required")
        with self._lock:
            self._bindings[clean_key] = clean_id

    def binding(self, binding_key: str) -> Optional[str]:
        with self._lock:
            return self._bindings.get(str(binding_key or "").strip())

    def unbind(self, binding_key: str) -> Optional[str]:
        with self._lock:
            return self._bindings.pop(str(binding_key or "").strip(), None)

    def unbind_session(
        self,
        session_id: str,
        *,
        key_prefix: Optional[str] = None,
    ) -> set[str]:
        clean_id = str(session_id or "").strip()
        prefix = None if key_prefix is None else str(key_prefix)
        removed: set[str] = set()
        with self._lock:
            for key, bound_id in list(self._bindings.items()):
                if bound_id != clean_id:
                    continue
                if prefix is not None and not key.startswith(prefix):
                    continue
                self._bindings.pop(key, None)
                removed.add(key)
        return removed

    def has_binding_for_session(self, session_id: str) -> bool:
        clean_id = str(session_id or "").strip()
        with self._lock:
            return clean_id in self._bindings.values()

    def remove_runtime_session(self, session_id: str) -> set[str]:
        removed = self.unbind_session(session_id)
        self.remove_owner(session_id)
        return removed
