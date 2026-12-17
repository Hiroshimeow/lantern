"""Thread-safe correlation of Pi RPC requests and responses."""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class PendingRequest:
    """One in-flight Pi RPC request waiting for a terminal outcome."""

    event: threading.Event = field(default_factory=threading.Event)
    response: Optional[dict[str, Any]] = None
    error: Optional[BaseException] = None


class PendingRequestRegistry:
    """Owns pending-request lifecycle independently from process supervision.

    Removing a request from the registry transfers exclusive completion
    ownership to the caller. This makes response-vs-shutdown races complete a
    waiter exactly once.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._pending: dict[str, PendingRequest] = {}

    def __len__(self) -> int:
        with self._lock:
            return len(self._pending)

    def register(self, request_id: str) -> PendingRequest:
        key = str(request_id or "")
        if not key:
            raise ValueError("request id is required")
        item = PendingRequest()
        with self._lock:
            if key in self._pending:
                raise ValueError(f"duplicate pending request id: {key}")
            self._pending[key] = item
        return item

    def discard(self, request_id: str) -> Optional[PendingRequest]:
        """Remove a request without completing its waiter."""
        with self._lock:
            return self._pending.pop(str(request_id or ""), None)

    def expire(self, request_id: str, item: PendingRequest) -> bool:
        """Claim timeout ownership only if ``item`` is still registered."""
        key = str(request_id or "")
        with self._lock:
            if self._pending.get(key) is not item:
                return False
            del self._pending[key]
            return True

    def resolve(self, request_id: str, response: dict[str, Any]) -> bool:
        """Complete one request with a response, returning whether it existed."""
        key = str(request_id or "")
        with self._lock:
            item = self._pending.pop(key, None)
            if item is None:
                return False
            item.response = response
            item.event.set()
            return True

    def fail(self, request_id: str, error: BaseException) -> bool:
        """Complete one request with an error, returning whether it existed."""
        key = str(request_id or "")
        with self._lock:
            item = self._pending.pop(key, None)
            if item is None:
                return False
            item.error = error
            item.event.set()
            return True

    def fail_all(self, error: BaseException) -> int:
        """Atomically detach and fail every current waiter."""
        with self._lock:
            waiting = list(self._pending.values())
            self._pending.clear()
            for item in waiting:
                item.error = error
                item.event.set()
            return len(waiting)
