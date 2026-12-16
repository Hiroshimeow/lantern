"""Lifecycle coordinator for persistent File Manager search.

This service owns SQLite startup, periodic reconciliation, mutation hints, the
native watcher, and deterministic shutdown. FileService delegates to it instead
of owning long-lived search infrastructure directly.
"""
from __future__ import annotations

import hashlib
import queue
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from .index import ReconcileResult, SQLiteMetadataIndex
from .watcher import SearchIndexWatcher


class SearchIndexService:
    """Coordinate persistent indexing without blocking ordinary file browsing."""

    def __init__(
        self,
        root: Path,
        *,
        cache_dir: Optional[Path] = None,
        config_path: Optional[Path] = None,
        on_upsert_hint: Optional[Callable[[Path], None]] = None,
        on_remove_hint: Optional[Callable[[str], None]] = None,
        on_move_hint: Optional[Callable[[str, Path], None]] = None,
    ) -> None:
        self.root = Path(root).resolve(strict=False)
        root_key = hashlib.sha256(
            str(self.root).encode("utf-8", "surrogatepass")
        ).hexdigest()[:16]
        resolved_cache = (
            Path(cache_dir).resolve(strict=False)
            if cache_dir is not None
            else (Path(tempfile.gettempdir()) / "lantern-search-index").resolve(
                strict=False
            )
        )
        self.database_path = (
            resolved_cache / "search" / root_key / "metadata.sqlite3"
        ).resolve(strict=False)
        excluded_roots = [resolved_cache]
        if config_path is not None:
            excluded_roots.append(Path(config_path).resolve(strict=False))
        self.excluded_roots = tuple(excluded_roots)

        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._updates: queue.Queue[tuple[str, str, str]] = queue.Queue()
        self._worker: Optional[threading.Thread] = None
        self._watcher: Optional[SearchIndexWatcher] = None
        self._reconcile_interval_sec = 300.0
        self._closed = False
        self._last_error = ""
        self._last_result: Optional[ReconcileResult] = None
        self._scope_tokens: dict[str, tuple[int, int, int]] = {}
        self._refreshing_scopes: set[str] = set()
        self._on_upsert_hint = on_upsert_hint
        self._on_remove_hint = on_remove_hint
        self._on_move_hint = on_move_hint
        self.index: Optional[SQLiteMetadataIndex] = None

    @property
    def worker_thread(self) -> Optional[threading.Thread]:
        with self._lock:
            return self._worker

    @property
    def watcher(self) -> Optional[SearchIndexWatcher]:
        with self._lock:
            return self._watcher

    def ensure_index(self) -> SQLiteMetadataIndex:
        with self._lock:
            if self._closed:
                raise RuntimeError("file search index is closed")
            if self.index is None:
                self.index = SQLiteMetadataIndex(
                    self.root,
                    self.database_path,
                    excluded_roots=self.excluded_roots,
                )
            return self.index

    def start(self, *, reconcile_interval_sec: float = 300.0) -> bool:
        """Start reconciliation and best-effort native watcher hints."""
        worker_to_start: Optional[threading.Thread] = None
        watcher: Optional[SearchIndexWatcher] = None
        with self._lock:
            if self._closed:
                return False
            self._reconcile_interval_sec = max(
                5.0, float(reconcile_interval_sec)
            )
            self._stop.clear()
            try:
                self.ensure_index()
            except Exception as exc:
                self._last_error = str(exc)
                return False
            if self._worker is None or not self._worker.is_alive():
                worker_to_start = threading.Thread(
                    target=self._worker_loop,
                    name="lantern-search-reconcile",
                    daemon=True,
                )
                self._worker = worker_to_start
            if self._watcher is None:
                self._watcher = SearchIndexWatcher(
                    self.root,
                    on_upsert=self.notify_upsert,
                    on_remove=self.notify_remove,
                    on_move=self.notify_move,
                    excluded_roots=self.excluded_roots,
                    on_error=self.record_error,
                )
            watcher = self._watcher
        if worker_to_start is not None:
            worker_to_start.start()
        # Watcher support is a latency optimization. Periodic reconciliation
        # remains active when watchdog cannot start on a host/filesystem.
        if watcher is not None and not watcher.running:
            watcher.start()
        return True

    def record_error(self, exc: BaseException) -> None:
        with self._lock:
            self._last_error = str(exc)

    @staticmethod
    def _scope_token(path: Path) -> tuple[int, int, int]:
        stat_result = Path(path).stat()
        return (
            int(stat_result.st_mtime_ns),
            int(stat_result.st_ctime_ns),
            int(stat_result.st_size),
        )

    def _remember_scope_token(self, path: Path) -> None:
        candidate = Path(path).resolve(strict=False)
        try:
            if not candidate.is_dir():
                candidate = candidate.parent
            token = self._scope_token(candidate)
        except OSError:
            return
        with self._lock:
            self._scope_tokens[str(candidate)] = token

    def _invalidate_scope_tokens_for(self, path: Path) -> None:
        """Forget scanned scopes that contain a filesystem mutation.

        A watcher hint proves only that one path was updated; it must not mark an
        entire parent tree as synchronized because another concurrent event may
        still be queued or lost. The next indexed miss refreshes a containing
        scope once, while ordinary positive queries continue to use the index.
        """
        candidate = Path(path).resolve(strict=False)
        with self._lock:
            for key in list(self._scope_tokens):
                scope = Path(key)
                try:
                    candidate.relative_to(scope)
                except ValueError:
                    continue
                self._scope_tokens.pop(key, None)

    def refresh_scope_if_changed(self, path: Path) -> bool:
        """Refresh one scope once after its directory metadata changes.

        This closes the short watcher-delivery race without turning every
        zero-result query into a recursive filesystem walk. A stable scope
        token makes repeated misses index-only; periodic reconciliation remains
        the authoritative fallback for changes that do not update the scope
        directory metadata on a particular filesystem.
        """
        candidate = Path(path).resolve(strict=False)
        try:
            if not candidate.is_dir():
                return False
            token = self._scope_token(candidate)
        except OSError:
            return False
        key = str(candidate)
        with self._lock:
            previous = self._scope_tokens.get(key)
            if previous == token or key in self._refreshing_scopes:
                return False
            self._refreshing_scopes.add(key)
        try:
            self.ensure_index().upsert_path(candidate)
            try:
                after = self._scope_token(candidate)
            except OSError:
                after = None
            with self._lock:
                # Only a stable before/after token may certify the subtree scan.
                # If the directory changed during traversal, leave it invalidated
                # so the next miss performs another bounded refresh.
                if after == token:
                    self._scope_tokens[key] = token
                else:
                    self._scope_tokens.pop(key, None)
            return True
        except Exception as exc:
            with self._lock:
                if previous is None:
                    self._scope_tokens.pop(key, None)
                else:
                    self._scope_tokens[key] = previous
            self.record_error(exc)
            return False
        finally:
            with self._lock:
                self._refreshing_scopes.discard(key)

    def _apply_update(self, update: tuple[str, str, str]) -> None:
        action, first, second = update
        index = self.ensure_index()
        affected_paths: list[Path] = []
        if action == "upsert":
            target = Path(first)
            index.upsert_path(target)
            affected_paths.append(target)
        elif action == "remove":
            target = self.root / Path(first)
            index.remove_logical_path(first)
            affected_paths.append(target)
        elif action == "move":
            old_target = self.root / Path(first)
            target = Path(second)
            index.remove_logical_path(first)
            index.upsert_path(target)
            affected_paths.extend([old_target, target])
        else:
            raise ValueError(f"unsupported search update: {action}")
        for affected in affected_paths:
            self._invalidate_scope_tokens_for(affected)

    def _drain_updates(self, first: tuple[str, str, str]) -> None:
        update: Optional[tuple[str, str, str]] = first
        for _ in range(256):
            if update is None:
                try:
                    update = self._updates.get_nowait()
                except queue.Empty:
                    return
            try:
                self._apply_update(update)
            except Exception as exc:
                self.record_error(exc)
            finally:
                self._updates.task_done()
            update = None

    def _worker_loop(self) -> None:
        next_reconcile = 0.0
        while not self._stop.is_set():
            now = time.monotonic()
            if now >= next_reconcile:
                try:
                    self.reconcile(cancel_event=self._stop)
                except Exception as exc:
                    self.record_error(exc)
                next_reconcile = time.monotonic() + self._reconcile_interval_sec
                if self._stop.is_set():
                    break

            timeout = max(
                0.05,
                min(0.5, next_reconcile - time.monotonic()),
            )
            try:
                update = self._updates.get(timeout=timeout)
            except queue.Empty:
                continue
            self._drain_updates(update)

    def _enqueue(self, update: tuple[str, str, str]) -> None:
        with self._lock:
            if self._closed:
                return
            worker = self._worker
            index = self.index
        if worker is not None and worker.is_alive():
            self._updates.put(update)
            return
        if index is not None:
            try:
                self._apply_update(update)
            except Exception as exc:
                self.record_error(exc)

    def _call_hint(self, callback: Optional[Callable], *args: Any) -> None:
        if callback is None:
            return
        try:
            callback(*args)
        except BaseException as exc:
            self.record_error(exc)

    def notify_upsert(self, path: Path) -> None:
        candidate = Path(path)
        self._call_hint(self._on_upsert_hint, candidate)
        self._enqueue(("upsert", str(candidate), ""))

    def notify_remove(self, logical_path: str) -> None:
        logical = str(logical_path or "").replace("\\", "/").strip("/")
        if logical:
            self._call_hint(self._on_remove_hint, logical)
            self._enqueue(("remove", logical, ""))

    def notify_move(self, old_logical_path: str, new_path: Path) -> None:
        old_logical = str(old_logical_path or "").replace("\\", "/").strip("/")
        candidate = Path(new_path)
        if old_logical:
            self._call_hint(self._on_move_hint, old_logical, candidate)
            self._enqueue(("move", old_logical, str(candidate)))
        else:
            self.notify_upsert(candidate)

    def reconcile(
        self,
        *,
        cancel_event: Optional[threading.Event] = None,
    ) -> ReconcileResult:
        try:
            before = self._scope_token(self.root)
        except OSError:
            before = None
        result = self.ensure_index().reconcile(cancel_event=cancel_event)
        try:
            after = self._scope_token(self.root)
        except OSError:
            after = None
        root_key = str(self.root)
        with self._lock:
            # A tree modified while reconciliation was walking may have changed
            # after its parent was already scanned. Do not certify that token;
            # the next miss will run a bounded scope refresh.
            if result.completed and before is not None and before == after:
                self._scope_tokens[root_key] = before
            else:
                self._scope_tokens.pop(root_key, None)
            self._last_result = result
            self._last_error = ""
        return result

    def status(self) -> dict[str, Any]:
        with self._lock:
            index = self.index
            result = self._last_result
            watcher = self._watcher
            return {
                "ready": bool(index is not None and index.ready),
                "running": bool(
                    self._worker is not None and self._worker.is_alive()
                ),
                "watching": bool(watcher is not None and watcher.running),
                "database": str(self.database_path),
                "lastError": self._last_error,
                "pendingUpdates": self._updates.qsize(),
                "lastResult": None
                if result is None
                else {
                    "completed": result.completed,
                    "cancelled": result.cancelled,
                    "scanned": result.scanned,
                    "indexed": result.indexed,
                    "removed": result.removed,
                    "errors": result.errors,
                    "generation": result.generation,
                    "durationMs": result.duration_ms,
                },
            }

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            watcher = self._watcher
            self._watcher = None
            self._stop.set()
            worker = self._worker
            index = self.index
        # Do not flush watcher hints after the service is marked closed. The
        # next startup reconciliation restores any final filesystem changes.
        if watcher is not None:
            watcher.stop(flush=False)
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=10.0)
        if worker is not None and worker.is_alive():
            self.record_error(
                RuntimeError("search worker did not stop cleanly")
            )
            return
        if index is not None:
            index.close()
