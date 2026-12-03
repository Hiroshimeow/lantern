"""Bounded directory change notifications for the file explorer.

The watcher is intentionally a hint, not a source of truth. Clients re-list through
/api/list after a generation changes, so dropped/coalesced native events cannot
corrupt explorer state.
"""
from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer
from watchdog.observers.polling import PollingObserver


@dataclass
class _Entry:
    generation: int
    condition: threading.Condition
    watch: object
    last_used: float


class _Handler(FileSystemEventHandler):
    def __init__(self, service: "DirectoryWatchService", key: str):
        self.service = service
        self.key = key

    def on_any_event(self, event: FileSystemEvent) -> None:
        self.service._changed(self.key)


class DirectoryWatchService:
    """Share non-recursive watchdog subscriptions across browser long-polls."""

    def __init__(
        self,
        root: Path,
        *,
        max_watches: int = 8,
        idle_seconds: float = 30.0,
        on_change=None,
    ):
        self.root = root.resolve()
        self.on_change = on_change
        self.max_watches = max(1, int(max_watches))
        self.idle_seconds = max(10.0, float(idle_seconds))
        self._lock = threading.RLock()
        # watchdog's native Windows observer can crash CPython 3.14 during
        # shutdown (ReleaseSemaphore / parking_lot). Poll only the bounded set
        # of recently active folders on Windows; keep native events elsewhere.
        self._observer = PollingObserver(timeout=0.75) if os.name == "nt" else Observer()
        self._observer.daemon = True
        self._observer.start()
        self._entries: dict[str, _Entry] = {}
        self._closed = False

    def _key(self, path: Path) -> str:
        resolved = path.resolve()
        resolved.relative_to(self.root)
        if not resolved.is_dir():
            raise NotADirectoryError(str(resolved))
        return str(resolved)

    def _changed(self, key: str) -> None:
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return
            with entry.condition:
                entry.generation += 1
                entry.condition.notify_all()
        if self.on_change is not None:
            try:
                self.on_change()
            except Exception:
                pass

    def _prune_locked(self, now: float) -> None:
        stale = [
            key for key, entry in self._entries.items()
            if now - entry.last_used >= self.idle_seconds
        ]
        if len(self._entries) - len(stale) >= self.max_watches:
            remaining = sorted(
                ((entry.last_used, key) for key, entry in self._entries.items() if key not in stale)
            )
            need = len(self._entries) - len(stale) - self.max_watches + 1
            stale.extend(key for _last, key in remaining[:max(0, need)])
        for key in stale:
            entry = self._entries.pop(key, None)
            if entry is not None:
                try:
                    self._observer.unschedule(entry.watch)
                except Exception:
                    pass

    def generation(self, path: Path) -> int:
        key = self._key(path)
        now = time.monotonic()
        with self._lock:
            if self._closed:
                return 0
            entry = self._entries.get(key)
            if entry is None:
                self._prune_locked(now)
                condition = threading.Condition()
                handler = _Handler(self, key)
                watch = self._observer.schedule(handler, key, recursive=False)
                entry = _Entry(0, condition, watch, now)
                self._entries[key] = entry
            else:
                entry.last_used = now
            return entry.generation

    def wait(self, path: Path, since: int, timeout: float = 20.0) -> int:
        key = self._key(path)
        current = self.generation(path)
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return current
        if current != since:
            return current
        with entry.condition:
            if entry.generation == since:
                entry.condition.wait(timeout=max(0.0, min(float(timeout), 25.0)))
            current = entry.generation
        with self._lock:
            live = self._entries.get(key)
            if live is entry:
                live.last_used = time.monotonic()
        return current

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._entries.clear()
        self._observer.stop()
        self._observer.join(timeout=2)
