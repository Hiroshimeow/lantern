"""Cross-platform filesystem watcher hints for Lantern search indexing.

Raw watchdog events differ across Windows, Linux, and macOS.  This module
normalizes them into three product-level hints: upsert a path, remove a logical
path, or move one logical path to another filesystem path.  Periodic index
reconciliation remains the source of truth when an operating system drops or
coalesces native events.
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable, Optional, Sequence


_INTERNAL_PREFIXES = (
    ".lantern-uploading-",
    ".lantern-password-",
    ".lantern-op-",
)


class SearchIndexWatcher:
    """Normalize and debounce filesystem events before updating the index."""

    def __init__(
        self,
        root: Path,
        *,
        on_upsert: Callable[[Path], None],
        on_remove: Callable[[str], None],
        on_move: Callable[[str, Path], None],
        excluded_roots: Sequence[Path] = (),
        debounce_seconds: float = 0.15,
        on_error: Optional[Callable[[BaseException], None]] = None,
    ) -> None:
        self.root = Path(root).resolve(strict=False)
        self.excluded_roots = tuple(
            Path(path).resolve(strict=False) for path in excluded_roots
        )
        self.on_upsert = on_upsert
        self.on_remove = on_remove
        self.on_move = on_move
        self.on_error = on_error
        self.debounce_seconds = max(0.0, float(debounce_seconds))

        self._lock = threading.RLock()
        self._timer: Optional[threading.Timer] = None
        self._observer = None
        self._stopped = False
        self._upserts: dict[str, Path] = {}
        self._removes: set[str] = set()
        self._moves: dict[tuple[str, str], tuple[str, Path]] = {}

    @property
    def running(self) -> bool:
        with self._lock:
            observer = self._observer
        return bool(observer is not None and observer.is_alive())

    @staticmethod
    def _is_internal_component(name: str) -> bool:
        folded = str(name).casefold()
        return any(folded.startswith(prefix.casefold()) for prefix in _INTERNAL_PREFIXES)

    def _canonical(self, path: Path) -> Optional[tuple[Path, str]]:
        candidate = Path(path)
        if not candidate.is_absolute():
            candidate = self.root / candidate
        try:
            resolved = candidate.resolve(strict=False)
            relative = resolved.relative_to(self.root)
        except (OSError, ValueError):
            return None
        if any(self._is_internal_component(part) for part in relative.parts):
            return None
        for excluded in self.excluded_roots:
            try:
                resolved.relative_to(excluded)
                return None
            except ValueError:
                continue
        logical = relative.as_posix()
        if logical in {"", "."}:
            return None
        return resolved, logical

    def _schedule_flush_locked(self) -> None:
        if self._stopped:
            return
        if self._timer is not None:
            self._timer.cancel()
        timer = threading.Timer(self.debounce_seconds, self.flush)
        timer.daemon = True
        self._timer = timer
        timer.start()

    def record_created(self, path: Path) -> None:
        self._record_upsert(path)

    def record_modified(self, path: Path) -> None:
        self._record_upsert(path)

    def _record_upsert(self, path: Path) -> None:
        canonical = self._canonical(path)
        if canonical is None:
            return
        resolved, logical = canonical
        with self._lock:
            if self._stopped:
                return
            self._removes.discard(logical)
            self._upserts[logical] = resolved
            self._schedule_flush_locked()

    def record_deleted(self, path: Path) -> None:
        canonical = self._canonical(path)
        if canonical is None:
            return
        _resolved, logical = canonical
        with self._lock:
            if self._stopped:
                return
            self._upserts.pop(logical, None)
            self._removes.add(logical)
            self._schedule_flush_locked()

    def record_moved(self, source: Path, destination: Path) -> None:
        source_value = self._canonical(source)
        destination_value = self._canonical(destination)
        with self._lock:
            if self._stopped:
                return
            if source_value is not None and destination_value is not None:
                _source_path, source_logical = source_value
                destination_path, destination_logical = destination_value
                self._upserts.pop(source_logical, None)
                self._removes.discard(source_logical)
                self._removes.discard(destination_logical)
                self._moves[(source_logical, destination_logical)] = (
                    source_logical,
                    destination_path,
                )
            elif source_value is not None:
                _source_path, source_logical = source_value
                self._upserts.pop(source_logical, None)
                self._removes.add(source_logical)
            elif destination_value is not None:
                destination_path, destination_logical = destination_value
                self._removes.discard(destination_logical)
                self._upserts[destination_logical] = destination_path
            else:
                return
            self._schedule_flush_locked()

    def flush(self) -> None:
        """Deliver one deterministic batch; callback failures remain isolated."""
        with self._lock:
            timer = self._timer
            self._timer = None
            if timer is not None and timer is not threading.current_thread():
                timer.cancel()
            moves = list(self._moves.values())
            removes = sorted(self._removes)
            upserts = [self._upserts[key] for key in sorted(self._upserts)]
            self._moves.clear()
            self._removes.clear()
            self._upserts.clear()

        for source_logical, destination in moves:
            self._call(self.on_move, source_logical, destination)
        for logical in removes:
            self._call(self.on_remove, logical)
        for path in upserts:
            self._call(self.on_upsert, path)

    def _call(self, callback: Callable, *args) -> None:
        try:
            callback(*args)
        except BaseException as exc:
            if self.on_error is not None:
                try:
                    self.on_error(exc)
                except BaseException:
                    pass

    def start(self) -> bool:
        """Start watchdog observation; return False when unavailable."""
        with self._lock:
            if self._stopped:
                return False
            if self._observer is not None and self._observer.is_alive():
                return True
        try:
            from watchdog.events import FileSystemEventHandler
            from watchdog.observers import Observer

            watcher = self

            class Handler(FileSystemEventHandler):
                def on_created(self, event) -> None:
                    watcher.record_created(Path(event.src_path))

                def on_modified(self, event) -> None:
                    if not event.is_directory:
                        watcher.record_modified(Path(event.src_path))

                def on_deleted(self, event) -> None:
                    watcher.record_deleted(Path(event.src_path))

                def on_moved(self, event) -> None:
                    watcher.record_moved(Path(event.src_path), Path(event.dest_path))

            observer = Observer()
            observer.schedule(Handler(), str(self.root), recursive=True)
            observer.daemon = True
            observer.start()
        except BaseException as exc:
            if self.on_error is not None:
                self._call(self.on_error, exc)
            return False

        with self._lock:
            if self._stopped:
                observer.stop()
                observer.join(timeout=2.0)
                return False
            self._observer = observer
        return True

    def stop(self, *, flush: bool = True) -> None:
        with self._lock:
            if self._stopped:
                return
            self._stopped = True
            observer = self._observer
            self._observer = None
            timer = self._timer
            self._timer = None
        if observer is not None:
            try:
                observer.stop()
                observer.join(timeout=3.0)
            except BaseException as exc:
                if self.on_error is not None:
                    self._call(self.on_error, exc)
        if timer is not None and timer is not threading.current_thread():
            timer.cancel()
        if flush:
            self.flush()
