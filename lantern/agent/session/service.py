"""Session discovery and metadata orchestration for Lantern Pi."""
from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

from .repository import SessionRepository


@dataclass(frozen=True)
class SessionRenameResult:
    scope: str
    session_id: str
    name: str
    names: dict[str, str]


class SessionService:
    """Own session scope resolution, discovery, and display-name metadata.

    Runtime switching, process policy, UI events, and session-list presentation
    remain outside this service. The shared service gives root and child managers
    one consistent view of local and LAN session storage.
    """

    def __init__(
        self,
        base_session_dir: Path,
        *,
        repository: Optional[SessionRepository] = None,
    ) -> None:
        self.base_session_dir = Path(base_session_dir).resolve(strict=False)
        self.repository = repository or SessionRepository()
        self._metadata_lock = threading.RLock()

    @staticmethod
    def normalize_scope(scope: Optional[str], *, default: str = "local") -> str:
        raw = str(scope or "").strip().lower()
        if raw in {"local", "lan"}:
            return raw
        fallback = str(default or "local").strip().lower()
        return "lan" if fallback == "lan" else "local"

    def scope_dir(self, scope: Optional[str], *, default: str = "local") -> Path:
        normalized = self.normalize_scope(scope, default=default)
        if normalized == "lan":
            return (self.base_session_dir / "lan").resolve(strict=False)
        return self.base_session_dir

    @staticmethod
    def _inside(path: Path, root: Path) -> bool:
        try:
            path.relative_to(root)
            return True
        except ValueError:
            return False

    def infer_scope(
        self,
        *,
        requested_scope: Optional[str] = None,
        session_id: str = "",
        session_path: str = "",
        default_scope: str = "local",
    ) -> str:
        explicit = str(requested_scope or "").strip().lower()
        if explicit in {"local", "lan"}:
            return explicit

        if session_path:
            try:
                candidate = Path(session_path).expanduser().resolve(strict=False)
                lan_dir = self.scope_dir("lan")
                if self._inside(candidate, lan_dir):
                    return "lan"
                if self._inside(candidate, self.scope_dir("local")):
                    return "local"
            except (OSError, RuntimeError, ValueError):
                pass

        clean_id = str(session_id or "").strip()
        if clean_id:
            lan_match = self.find_file("lan", session_id=clean_id, session_path=session_path)
            local_match = self.find_file(
                "local",
                session_id=clean_id,
                session_path=session_path,
            )
            if lan_match is not None and local_match is None:
                return "lan"
            if local_match is not None and lan_match is None:
                return "local"
        return self.normalize_scope(default_scope)

    def find_file(
        self,
        scope: Optional[str],
        *,
        session_id: str = "",
        session_path: str = "",
    ) -> Optional[Path]:
        session_dir = self.scope_dir(scope)
        if session_path:
            try:
                candidate = Path(session_path).expanduser().resolve(strict=False)
                if candidate.is_file() and candidate.parent == session_dir:
                    return candidate
            except (OSError, RuntimeError, ValueError):
                pass

        clean_id = str(session_id or "").strip()
        if not clean_id and session_path:
            clean_id = Path(session_path).stem
        if not clean_id or not session_dir.is_dir():
            return None

        direct = (session_dir / f"{clean_id}.jsonl").resolve(strict=False)
        if direct.is_file():
            return direct

        def modified(path: Path) -> int:
            try:
                return path.stat().st_mtime_ns
            except OSError:
                return 0

        for path in sorted(session_dir.glob("*.jsonl"), key=modified, reverse=True):
            if path.stem == clean_id or path.stem.endswith(f"_{clean_id}"):
                return path.resolve(strict=False)
            if self.repository.extract_session_id(path) == clean_id:
                return path.resolve(strict=False)
        return None

    def load_names(self, scope: Optional[str]) -> dict[str, str]:
        return self.repository.load_names(self.scope_dir(scope))

    def save_names(self, scope: Optional[str], names: dict[str, str]) -> None:
        with self._metadata_lock:
            self.repository.save_names(self.scope_dir(scope), names)

    def remove_metadata(
        self,
        scope: Optional[str],
        aliases: Iterable[str],
    ) -> dict[str, str]:
        normalized_scope = self.normalize_scope(scope)
        clean_aliases = {str(alias).strip() for alias in aliases if str(alias).strip()}
        with self._metadata_lock:
            names = self.repository.load_names(self.scope_dir(normalized_scope))
            changed = False
            for alias in clean_aliases:
                if alias in names:
                    names.pop(alias, None)
                    changed = True
            if changed:
                self.repository.save_names(self.scope_dir(normalized_scope), names)
        return dict(names)

    @staticmethod
    def normalize_name(name: str) -> str:
        clean = str(name or "").strip()[:120]
        if clean.startswith("[Lan]-"):
            clean = clean[len("[Lan]-"):].strip()
        return clean

    def rename_metadata(
        self,
        scope: Optional[str],
        *,
        session_id: str,
        name: str,
        session_path: str = "",
    ) -> SessionRenameResult:
        normalized_scope = self.normalize_scope(scope)
        clean_id = str(session_id or "").strip()
        clean_name = self.normalize_name(name)
        with self._metadata_lock:
            names = self.repository.load_names(self.scope_dir(normalized_scope))
            aliases = {clean_id} if clean_id else set()
            if session_path:
                aliases.add(Path(session_path).stem)
            for alias in aliases:
                if clean_name:
                    names[alias] = clean_name
                else:
                    names.pop(alias, None)
            self.repository.save_names(self.scope_dir(normalized_scope), names)
        return SessionRenameResult(
            scope=normalized_scope,
            session_id=clean_id,
            name=clean_name,
            names=dict(names),
        )
