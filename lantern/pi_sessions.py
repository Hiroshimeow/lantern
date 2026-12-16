from __future__ import annotations

from copy import deepcopy
import os
import shutil
from pathlib import Path
from string import ascii_letters, digits
from typing import Any, Callable, Mapping, Optional, Sequence
from uuid import uuid4


class PiSessionRegistry:
    """Server-internal ownership for native Pi sessions above TerminalManager."""

    def __init__(
        self,
        root: str | Path,
        state_dir: str | Path,
        terminal,
        pi_argv: Sequence[str],
        *,
        env: Optional[Mapping[str, str]] = None,
        id_factory: Optional[Callable[[], str]] = None,
    ) -> None:
        if not pi_argv or isinstance(pi_argv, (str, bytes)):
            raise ValueError("pi_argv must be a non-empty sequence")
        self.root = Path(root).resolve()
        # Merely enabling the optional native backend must not write to the
        # configured work directory; allocate on an actual approved create.
        self.state_dir = Path(state_dir).resolve()
        self.terminal = terminal
        self.pi_argv = tuple(pi_argv)
        self.env = dict(env or {})
        self.id_factory = id_factory or (lambda: uuid4().hex)
        self._sessions: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _validate_session_id(session_id: str) -> None:
        allowed = set(ascii_letters + digits + "-_")
        if not isinstance(session_id, str) or not session_id or any(
            char not in allowed for char in session_id
        ):
            raise ValueError("Pi session id must be opaque ASCII letters/numbers/-/_")

    def _terminal_status(self, session: Mapping[str, Any]) -> Optional[dict[str, Any]]:
        terminal_id = session["terminalId"]
        generation = session["generation"]
        for item in self.terminal.list():
            if item.get("id") == terminal_id and item.get("generation") == generation:
                return item
        return None

    def _view(self, session: Mapping[str, Any]) -> dict[str, Any]:
        terminal = self._terminal_status(session)
        return {
            "sessionId": session["sessionId"],
            "terminalId": session["terminalId"],
            "generation": session["generation"],
            "cwd": session["cwd"],
            "contextRef": deepcopy(session["contextRef"]),
            "running": bool(terminal and terminal.get("running")),
            "exitCode": terminal.get("exitCode") if terminal else None,
            "cols": int(terminal.get("cols", session["cols"])) if terminal else session["cols"],
            "rows": int(terminal.get("rows", session["rows"])) if terminal else session["rows"],
            "sessionDir": session["sessionDir"],
            "title": session["title"],
        }

    def create(
        self,
        *,
        cwd: str | Path,
        context_ref: Mapping[str, Any],
        cols: int = 80,
        rows: int = 24,
        title: str = "Pi",
    ) -> dict[str, Any]:
        context_snapshot = deepcopy(context_ref)
        # Resolve and validate the project directory before allocating any Pi
        # state on disk. Native Pi must never start outside Lantern's root.
        requested_cwd = Path(cwd)
        resolved_cwd = (requested_cwd if requested_cwd.is_absolute()
                        else self.root / requested_cwd).resolve()
        if not resolved_cwd.is_relative_to(self.root):
            raise ValueError("Native Pi cwd must be inside the configured root")
        if not resolved_cwd.is_dir():
            raise ValueError("Native Pi cwd must be an existing directory")
        session_id = self.id_factory()
        self._validate_session_id(session_id)
        terminal_id = f"pi:{session_id}"
        session_dir = self.state_dir / session_id

        if session_id in self._sessions or session_dir.exists():
            raise ValueError(f"Pi session id collision: {session_id}")
        if any(item.get("id") == terminal_id for item in self.terminal.list()):
            raise ValueError(f"Pi terminal id collision: {terminal_id}")

        self.state_dir.mkdir(parents=True, exist_ok=True)
        session_dir.mkdir()
        argv = [
            *self.pi_argv,
            "--session-id",
            session_id,
            "--session-dir",
            str(session_dir),
            "--tui-mode",
            "regular",
        ]
        try:
            info = self.terminal.create_argv(
                terminal_id,
                resolved_cwd,
                argv,
                cols,
                rows,
                title,
                env=self.env,
                control_owner="pi",
            )
        except Exception:
            try:
                session_dir.rmdir()
            except OSError:
                pass
            raise

        session = {
            "sessionId": session_id,
            "terminalId": terminal_id,
            "generation": info["generation"],
            "cwd": info["cwd"],
            "contextRef": context_snapshot,
            "cols": int(info["cols"]),
            "rows": int(info["rows"]),
            "sessionDir": str(session_dir),
            "title": title,
        }
        self._sessions[session_id] = session
        return self._view(session)

    def get(self, session_id: str) -> dict[str, Any]:
        try:
            session = self._sessions[session_id]
        except KeyError:
            raise KeyError(f"Unknown Pi session: {session_id}") from None
        return self._view(session)

    def list(self) -> list[dict[str, Any]]:
        return [self._view(session) for session in self._sessions.values()]

    def stop(self, session_id: str) -> dict[str, Any]:
        session = self._sessions.get(session_id)
        if session is None:
            raise KeyError(f"Unknown Pi session: {session_id}")
        self.terminal.kill_if_generation(session["terminalId"], session["generation"])
        return self._view(session)

    def close(self) -> None:
        for session in list(self._sessions.values()):
            self.terminal.kill_if_generation(session["terminalId"], session["generation"])
