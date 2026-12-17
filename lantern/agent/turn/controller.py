"""Turn lifecycle state for one Lantern Pi runtime."""
from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional


@dataclass(frozen=True)
class TurnAdmission:
    """Result of checking whether a runtime may start another turn."""

    allowed: bool
    recovered: bool = False
    reason: str = ""


class TurnController:
    """Own mutable lifecycle state for exactly one Pi session runtime.

    Product orchestration, working-copy locks, prompt construction and Pi event
    interpretation remain outside this class.  This controller centralizes the
    concurrency-sensitive admission, active-turn identity and steer queue that
    were previously spread across ``LanternBotManager``.
    """

    def __init__(
        self,
        *,
        default_scope: str = "local",
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.lock = threading.RLock()
        self._clock = clock
        self._default_scope = self._normalize_scope(default_scope)
        self._in_progress = False
        self._streaming = False
        self._started_at = 0.0
        self._active_scope = self._default_scope
        self._active_session_id = ""
        self._active_session_file: Optional[Path] = None
        self.steer_queue: deque[dict[str, Any]] = deque()

    @staticmethod
    def _normalize_scope(scope: str) -> str:
        return "lan" if str(scope or "").strip().lower() == "lan" else "local"

    @property
    def default_scope(self) -> str:
        return self._default_scope

    @property
    def in_progress(self) -> bool:
        with self.lock:
            return self._in_progress

    @in_progress.setter
    def in_progress(self, value: bool) -> None:
        with self.lock:
            self._in_progress = bool(value)

    @property
    def streaming(self) -> bool:
        with self.lock:
            return self._streaming

    @streaming.setter
    def streaming(self, value: bool) -> None:
        with self.lock:
            self._streaming = bool(value)

    @property
    def started_at(self) -> float:
        with self.lock:
            return self._started_at

    @started_at.setter
    def started_at(self, value: float) -> None:
        with self.lock:
            self._started_at = max(0.0, float(value or 0.0))

    @property
    def active_scope(self) -> str:
        with self.lock:
            return self._active_scope

    @active_scope.setter
    def active_scope(self, value: str) -> None:
        with self.lock:
            self._active_scope = self._normalize_scope(value)

    @property
    def active_session_id(self) -> str:
        with self.lock:
            return self._active_session_id

    @active_session_id.setter
    def active_session_id(self, value: str) -> None:
        with self.lock:
            self._active_session_id = str(value or "").strip()

    @property
    def active_session_file(self) -> Optional[Path]:
        with self.lock:
            return self._active_session_file

    @active_session_file.setter
    def active_session_file(self, value: Optional[Path]) -> None:
        with self.lock:
            self._active_session_file = Path(value) if value is not None else None

    @property
    def busy(self) -> bool:
        with self.lock:
            return self._in_progress or self._streaming

    @property
    def queue_size(self) -> int:
        with self.lock:
            return len(self.steer_queue)

    def admit_prompt(self, *, max_age: float = 25.0) -> TurnAdmission:
        """Check admission and recover only states known to be orphaned/stale."""
        with self.lock:
            if not (self._in_progress or self._streaming):
                return TurnAdmission(True)

            age = self._clock() - self._started_at if self._started_at > 0 else 0.0
            if self._started_at > 0 and age > max(0.0, float(max_age)):
                self._in_progress = False
                self._streaming = False
                self._started_at = 0.0
                return TurnAdmission(True, True, "stale_turn")

            # Compatibility recovery for a legacy lock that has no owner time.
            # A newly admitted turn always records started_at, so live pre-stream
            # requests cannot be mistaken for orphaned state.
            if self._in_progress and not self._streaming and self._started_at <= 0:
                self._in_progress = False
                return TurnAdmission(True, True, "orphaned_lock")

            return TurnAdmission(False, False, "active_turn")

    def begin(
        self,
        *,
        scope: str,
        session_id: str,
        session_file: Optional[Path] = None,
    ) -> None:
        """Claim this runtime for one turn and pin its session identity."""
        with self.lock:
            if self._in_progress or self._streaming:
                raise RuntimeError("LanternBot is already completing a turn")
            self._in_progress = True
            self._streaming = False
            self._started_at = self._clock()
            self._active_scope = self._normalize_scope(scope)
            self._active_session_id = str(session_id or "").strip()
            self._active_session_file = (
                Path(session_file) if session_file is not None else None
            )

    def mark_streaming(self, value: bool = True) -> None:
        with self.lock:
            self._streaming = bool(value)

    def finish(self, *, clear_identity: bool = False) -> None:
        """Finalize one turn without discarding queued steer requests."""
        with self.lock:
            self._in_progress = False
            self._streaming = False
            self._started_at = 0.0
            if clear_identity:
                self._clear_identity_locked()

    def reset(
        self,
        *,
        clear_queue: bool = True,
        clear_identity: bool = True,
    ) -> None:
        """Force the controller to an idle state for abort/reset/session switch."""
        with self.lock:
            self._in_progress = False
            self._streaming = False
            self._started_at = 0.0
            if clear_queue:
                self.steer_queue.clear()
            if clear_identity:
                self._clear_identity_locked()

    def _clear_identity_locked(self) -> None:
        self._active_scope = self._default_scope
        self._active_session_id = ""
        self._active_session_file = None

    def enqueue_steer(self, item: dict[str, Any]) -> int:
        with self.lock:
            self.steer_queue.append(dict(item))
            return len(self.steer_queue)

    def claim_next_steer(self) -> Optional[dict[str, Any]]:
        """Claim the next queued prompt only after the prior turn is idle."""
        with self.lock:
            if self._in_progress or self._streaming or not self.steer_queue:
                return None
            return dict(self.steer_queue.popleft())

    def clear_steer_queue(self) -> int:
        with self.lock:
            count = len(self.steer_queue)
            self.steer_queue.clear()
            return count

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "inProgress": self._in_progress,
                "streaming": self._streaming,
                "startedAt": self._started_at,
                "activeScope": self._active_scope,
                "activeSessionId": self._active_session_id,
                "activeSessionFile": (
                    str(self._active_session_file)
                    if self._active_session_file is not None
                    else ""
                ),
                "steerQueueSize": len(self.steer_queue),
            }
