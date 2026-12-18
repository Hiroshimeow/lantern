"""Persistent File Manager operation queue and safe copy executor.

The HTTP layer submits commands and observes records.  Worker threads, durable
state transitions, checkpoints, conflict decisions, and recovery remain in this
module so browser disconnects do not own operation lifetime.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import stat
import threading
import time
import uuid
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from .path_policy import PathPolicy


class OperationState(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    WAITING_CONFLICT = "waiting_conflict"
    RETRYING = "retrying"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


_TERMINAL_STATES = {
    OperationState.COMPLETED.value,
    OperationState.FAILED.value,
    OperationState.CANCELLED.value,
    OperationState.INTERRUPTED.value,
}
_RECOVER_ON_OPEN_STATES = {
    OperationState.RUNNING.value,
    OperationState.PAUSED.value,
    OperationState.RETRYING.value,
}
_ALLOWED_CONFLICTS = {"ask", "overwrite", "skip", "rename"}


@dataclass(frozen=True)
class OperationCommand:
    kind: str
    sources: tuple[str, ...]
    destination: str
    conflict: str = "ask"
    options: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        kind = str(self.kind or "").strip().lower()
        if not kind:
            raise ValueError("operation kind is required")
        sources = tuple(str(item or "").replace("\\", "/").strip("/") for item in self.sources)
        if not sources or any(not item for item in sources):
            raise ValueError("operation sources are required")
        destination = str(self.destination or "").replace("\\", "/").strip("/")
        conflict = str(self.conflict or "ask").strip().lower()
        if conflict == "keep-both":
            conflict = "rename"
        if conflict not in _ALLOWED_CONFLICTS:
            raise ValueError(f"unsupported conflict policy: {conflict}")
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "sources", sources)
        object.__setattr__(self, "destination", destination)
        object.__setattr__(self, "conflict", conflict)
        object.__setattr__(self, "options", dict(self.options or {}))

    @classmethod
    def copy(
        cls,
        sources: Sequence[str],
        destination: str,
        *,
        conflict: str = "ask",
        **options: Any,
    ) -> "OperationCommand":
        return cls(
            kind="copy",
            sources=tuple(sources),
            destination=destination,
            conflict=conflict,
            options=options,
        )

    @classmethod
    def move(
        cls,
        sources: Sequence[str],
        destination: str,
        *,
        conflict: str = "ask",
        **options: Any,
    ) -> "OperationCommand":
        return cls(
            kind="move",
            sources=tuple(sources),
            destination=destination,
            conflict=conflict,
            options=options,
        )

    def with_conflict(self, conflict: str) -> "OperationCommand":
        return replace(self, conflict=conflict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "sources": list(self.sources),
            "destination": self.destination,
            "conflict": self.conflict,
            "options": dict(self.options),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "OperationCommand":
        sources = value.get("sources")
        if not isinstance(sources, (list, tuple)):
            raise ValueError("operation sources must be a list")
        options = value.get("options")
        return cls(
            kind=str(value.get("kind") or ""),
            sources=tuple(str(item) for item in sources),
            destination=str(value.get("destination") or ""),
            conflict=str(value.get("conflict") or "ask"),
            options=dict(options) if isinstance(options, Mapping) else {},
        )


@dataclass(frozen=True)
class OperationProgress:
    items_total: int = 0
    items_done: int = 0
    bytes_total: int = 0
    bytes_done: int = 0
    current_item: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "itemsTotal": max(0, int(self.items_total)),
            "itemsDone": max(0, int(self.items_done)),
            "bytesTotal": max(0, int(self.bytes_total)),
            "bytesDone": max(0, int(self.bytes_done)),
            "currentItem": str(self.current_item or ""),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "OperationProgress":
        return cls(
            items_total=max(0, int(value.get("itemsTotal") or 0)),
            items_done=max(0, int(value.get("itemsDone") or 0)),
            bytes_total=max(0, int(value.get("bytesTotal") or 0)),
            bytes_done=max(0, int(value.get("bytesDone") or 0)),
            current_item=str(value.get("currentItem") or ""),
        )


@dataclass(frozen=True)
class OperationRecord:
    id: str
    sequence: int
    command: OperationCommand
    state: str
    progress: OperationProgress
    result: Mapping[str, Any]
    conflict: Mapping[str, Any]
    error: str
    retry_count: int
    created_at: float
    updated_at: float
    started_at: Optional[float] = None
    finished_at: Optional[float] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "sequence": self.sequence,
            "command": self.command.to_dict(),
            "state": self.state,
            "progress": self.progress.to_dict(),
            "result": dict(self.result),
            "conflict": dict(self.conflict),
            "error": self.error,
            "retryCount": self.retry_count,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
            "startedAt": self.started_at,
            "finishedAt": self.finished_at,
        }


class OperationRepository:
    """SQLite repository for commands, progress, decisions, and history."""

    _SCHEMA_VERSION = "1"

    def __init__(self, database_path: Path, *, max_history: int = 200) -> None:
        self.database_path = Path(database_path).resolve(strict=False)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.max_history = max(1, int(max_history))
        self._lock = threading.RLock()
        self._closed = False
        self._conn = sqlite3.connect(
            str(self.database_path),
            timeout=10.0,
            isolation_level=None,
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA busy_timeout=10000")
            self._create_schema()
            self._recover_open_records()

    def _create_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS operation_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS operations (
                sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                id TEXT NOT NULL UNIQUE,
                command_json TEXT NOT NULL,
                state TEXT NOT NULL,
                progress_json TEXT NOT NULL,
                result_json TEXT NOT NULL,
                conflict_json TEXT NOT NULL,
                error TEXT NOT NULL,
                retry_count INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                started_at REAL,
                finished_at REAL
            );
            CREATE INDEX IF NOT EXISTS idx_operations_state_sequence
                ON operations(state, sequence);
            CREATE INDEX IF NOT EXISTS idx_operations_updated
                ON operations(updated_at DESC);
            """
        )
        self._conn.execute(
            "INSERT INTO operation_meta(key, value) VALUES('schema_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (self._SCHEMA_VERSION,),
        )

    def _recover_open_records(self) -> None:
        now = time.time()
        placeholders = ",".join("?" for _ in _RECOVER_ON_OPEN_STATES)
        self._conn.execute(
            f"UPDATE operations SET state = ?, error = ?, updated_at = ?, "
            f"finished_at = ? WHERE state IN ({placeholders})",
            (
                OperationState.INTERRUPTED.value,
                "Operation interrupted by process restart",
                now,
                now,
                *sorted(_RECOVER_ON_OPEN_STATES),
            ),
        )

    @staticmethod
    def _json(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    @staticmethod
    def _parse_json(raw: Any, fallback: Any) -> Any:
        try:
            parsed = json.loads(str(raw or ""))
        except (TypeError, ValueError, json.JSONDecodeError):
            return fallback
        return parsed

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("operation repository is closed")

    def _row_to_record(self, row: sqlite3.Row) -> OperationRecord:
        command_raw = self._parse_json(row["command_json"], {})
        progress_raw = self._parse_json(row["progress_json"], {})
        result_raw = self._parse_json(row["result_json"], {})
        conflict_raw = self._parse_json(row["conflict_json"], {})
        return OperationRecord(
            id=str(row["id"]),
            sequence=int(row["sequence"]),
            command=OperationCommand.from_dict(
                command_raw if isinstance(command_raw, Mapping) else {}
            ),
            state=str(row["state"]),
            progress=OperationProgress.from_dict(
                progress_raw if isinstance(progress_raw, Mapping) else {}
            ),
            result=dict(result_raw) if isinstance(result_raw, Mapping) else {},
            conflict=(
                dict(conflict_raw) if isinstance(conflict_raw, Mapping) else {}
            ),
            error=str(row["error"] or ""),
            retry_count=max(0, int(row["retry_count"] or 0)),
            created_at=float(row["created_at"]),
            updated_at=float(row["updated_at"]),
            started_at=(
                float(row["started_at"])
                if row["started_at"] is not None
                else None
            ),
            finished_at=(
                float(row["finished_at"])
                if row["finished_at"] is not None
                else None
            ),
        )

    def create(self, command: OperationCommand) -> OperationRecord:
        if not isinstance(command, OperationCommand):
            raise TypeError("command must be an OperationCommand")
        operation_id = uuid.uuid4().hex
        now = time.time()
        with self._lock:
            self._ensure_open()
            self._conn.execute(
                "INSERT INTO operations("
                "id, command_json, state, progress_json, result_json, "
                "conflict_json, error, retry_count, created_at, updated_at"
                ") VALUES(?, ?, ?, ?, ?, ?, '', 0, ?, ?)",
                (
                    operation_id,
                    self._json(command.to_dict()),
                    OperationState.QUEUED.value,
                    self._json(OperationProgress().to_dict()),
                    self._json({}),
                    self._json({}),
                    now,
                    now,
                ),
            )
            return self.get(operation_id)

    def get(self, operation_id: str) -> OperationRecord:
        with self._lock:
            self._ensure_open()
            row = self._conn.execute(
                "SELECT * FROM operations WHERE id = ?",
                (str(operation_id),),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown operation: {operation_id}")
            return self._row_to_record(row)

    def list(self, *, limit: int = 100) -> list[OperationRecord]:
        with self._lock:
            self._ensure_open()
            rows = self._conn.execute(
                "SELECT * FROM operations ORDER BY sequence DESC LIMIT ?",
                (max(1, min(int(limit), 1000)),),
            ).fetchall()
            return [self._row_to_record(row) for row in rows]

    def claim_next(self) -> Optional[OperationRecord]:
        with self._lock:
            self._ensure_open()
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._conn.execute(
                    "SELECT id FROM operations WHERE state = ? "
                    "ORDER BY sequence ASC LIMIT 1",
                    (OperationState.QUEUED.value,),
                ).fetchone()
                if row is None:
                    self._conn.execute("COMMIT")
                    return None
                operation_id = str(row["id"])
                now = time.time()
                self._conn.execute(
                    "UPDATE operations SET state = ?, error = '', conflict_json = ?, "
                    "updated_at = ?, started_at = COALESCE(started_at, ?), "
                    "finished_at = NULL WHERE id = ? AND state = ?",
                    (
                        OperationState.RUNNING.value,
                        self._json({}),
                        now,
                        now,
                        operation_id,
                        OperationState.QUEUED.value,
                    ),
                )
                self._conn.execute("COMMIT")
                return self.get(operation_id)
            except BaseException:
                try:
                    self._conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise

    def update_progress(
        self,
        operation_id: str,
        progress: OperationProgress,
    ) -> OperationRecord:
        with self._lock:
            self._ensure_open()
            self._conn.execute(
                "UPDATE operations SET progress_json = ?, updated_at = ? "
                "WHERE id = ?",
                (self._json(progress.to_dict()), time.time(), str(operation_id)),
            )
            return self.get(operation_id)

    def set_running(self, operation_id: str) -> OperationRecord:
        return self._set_state(
            operation_id,
            OperationState.RUNNING.value,
            finished=False,
        )

    def set_paused(self, operation_id: str) -> OperationRecord:
        return self._set_state(
            operation_id,
            OperationState.PAUSED.value,
            finished=False,
        )

    def queue(self, operation_id: str) -> OperationRecord:
        return self._set_state(
            operation_id,
            OperationState.QUEUED.value,
            error="",
            conflict={},
            finished=False,
        )

    def waiting_conflict(
        self,
        operation_id: str,
        conflict: Mapping[str, Any],
    ) -> OperationRecord:
        return self._set_state(
            operation_id,
            OperationState.WAITING_CONFLICT.value,
            conflict=dict(conflict),
            finished=False,
        )

    def complete(
        self,
        operation_id: str,
        result: Mapping[str, Any],
        *,
        prune: bool = True,
    ) -> OperationRecord:
        record = self._set_state(
            operation_id,
            OperationState.COMPLETED.value,
            result=dict(result),
            conflict={},
            error="",
            finished=True,
        )
        if prune:
            self.prune_history()
        return record

    def fail(self, operation_id: str, error: BaseException | str) -> OperationRecord:
        return self._set_state(
            operation_id,
            OperationState.FAILED.value,
            error=str(error),
            finished=True,
        )

    def cancel(self, operation_id: str, error: str = "Operation cancelled") -> OperationRecord:
        return self._set_state(
            operation_id,
            OperationState.CANCELLED.value,
            error=error,
            conflict={},
            finished=True,
        )

    def interrupt(
        self,
        operation_id: str,
        error: str = "Operation interrupted",
    ) -> OperationRecord:
        return self._set_state(
            operation_id,
            OperationState.INTERRUPTED.value,
            error=error,
            finished=True,
        )

    def resolve_conflict(self, operation_id: str, decision: str) -> OperationRecord:
        decision = str(decision or "").strip().lower()
        if decision == "keep-both":
            decision = "rename"
        if decision not in {"overwrite", "skip", "rename"}:
            raise ValueError(f"unsupported conflict decision: {decision}")
        with self._lock:
            record = self.get(operation_id)
            if record.state != OperationState.WAITING_CONFLICT.value:
                raise ValueError("operation is not waiting for a conflict decision")
            command = record.command.with_conflict(decision)
            self._conn.execute(
                "UPDATE operations SET command_json = ?, state = ?, "
                "conflict_json = ?, error = '', updated_at = ?, "
                "finished_at = NULL WHERE id = ?",
                (
                    self._json(command.to_dict()),
                    OperationState.QUEUED.value,
                    self._json({}),
                    time.time(),
                    str(operation_id),
                ),
            )
            return self.get(operation_id)

    def retry(self, operation_id: str) -> OperationRecord:
        with self._lock:
            record = self.get(operation_id)
            if record.state not in {
                OperationState.FAILED.value,
                OperationState.INTERRUPTED.value,
                OperationState.CANCELLED.value,
            }:
                raise ValueError(f"operation cannot be retried from {record.state}")
            self._conn.execute(
                "UPDATE operations SET state = ?, progress_json = ?, result_json = ?, "
                "conflict_json = ?, error = '', retry_count = retry_count + 1, "
                "updated_at = ?, started_at = NULL, finished_at = NULL WHERE id = ?",
                (
                    OperationState.QUEUED.value,
                    self._json(OperationProgress().to_dict()),
                    self._json({}),
                    self._json({}),
                    time.time(),
                    str(operation_id),
                ),
            )
            return self.get(operation_id)

    def _set_state(
        self,
        operation_id: str,
        state: str,
        *,
        result: Optional[Mapping[str, Any]] = None,
        conflict: Optional[Mapping[str, Any]] = None,
        error: Optional[str] = None,
        finished: Optional[bool] = None,
    ) -> OperationRecord:
        assignments = ["state = ?", "updated_at = ?"]
        values: list[Any] = [str(state), time.time()]
        if result is not None:
            assignments.append("result_json = ?")
            values.append(self._json(dict(result)))
        if conflict is not None:
            assignments.append("conflict_json = ?")
            values.append(self._json(dict(conflict)))
        if error is not None:
            assignments.append("error = ?")
            values.append(str(error))
        if finished is True:
            assignments.append("finished_at = ?")
            values.append(time.time())
        elif finished is False:
            assignments.append("finished_at = NULL")
        values.append(str(operation_id))
        with self._lock:
            self._ensure_open()
            cursor = self._conn.execute(
                f"UPDATE operations SET {', '.join(assignments)} WHERE id = ?",
                tuple(values),
            )
            if int(cursor.rowcount or 0) != 1:
                raise KeyError(f"unknown operation: {operation_id}")
            return self.get(operation_id)

    def prune_history(self, *, exclude_ids: Iterable[str] = ()) -> int:
        excluded = tuple(
            dict.fromkeys(str(item) for item in exclude_ids if str(item))
        )
        with self._lock:
            self._ensure_open()
            placeholders = ",".join("?" for _ in _TERMINAL_STATES)
            where = f"state IN ({placeholders})"
            parameters: list[Any] = list(sorted(_TERMINAL_STATES))
            if excluded:
                excluded_marks = ",".join("?" for _ in excluded)
                where += f" AND id NOT IN ({excluded_marks})"
                parameters.extend(excluded)
            parameters.append(self.max_history)
            rows = self._conn.execute(
                f"SELECT sequence FROM operations WHERE {where} "
                "ORDER BY sequence DESC LIMIT -1 OFFSET ?",
                tuple(parameters),
            ).fetchall()
            if not rows:
                return 0
            sequences = [int(row["sequence"]) for row in rows]
            delete_marks = ",".join("?" for _ in sequences)
            cursor = self._conn.execute(
                f"DELETE FROM operations WHERE sequence IN ({delete_marks})",
                tuple(sequences),
            )
            return max(0, int(cursor.rowcount or 0))

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._conn.close()


class OperationCancelled(RuntimeError):
    pass


class OperationInterrupted(RuntimeError):
    pass


class OperationConflict(RuntimeError):
    def __init__(self, details: Mapping[str, Any]) -> None:
        self.details = dict(details)
        super().__init__(str(self.details.get("message") or "Operation conflict"))


@dataclass
class _OperationControl:
    pause_requested: threading.Event = field(default_factory=threading.Event)
    cancel_requested: threading.Event = field(default_factory=threading.Event)
    interrupt_requested: threading.Event = field(default_factory=threading.Event)


class OperationContext:
    """Checkpoint/progress API supplied to one executing command."""

    def __init__(
        self,
        repository: OperationRepository,
        operation_id: str,
        control: _OperationControl,
        condition: threading.Condition,
        stop_event: threading.Event,
    ) -> None:
        self.repository = repository
        self.operation_id = operation_id
        self.control = control
        self.condition = condition
        self.stop_event = stop_event
        self._progress_lock = threading.RLock()
        self._progress = repository.get(operation_id).progress
        self._completed: dict[str, str] = {}

    @property
    def progress(self) -> OperationProgress:
        with self._progress_lock:
            return self._progress

    def checkpoint(self) -> None:
        if self.control.cancel_requested.is_set():
            raise OperationCancelled("Operation cancelled")
        if self.stop_event.is_set() or self.control.interrupt_requested.is_set():
            raise OperationInterrupted("Operation interrupted during shutdown")
        if not self.control.pause_requested.is_set():
            return

        self.repository.set_paused(self.operation_id)
        with self.condition:
            while self.control.pause_requested.is_set():
                if self.control.cancel_requested.is_set():
                    raise OperationCancelled("Operation cancelled")
                if self.stop_event.is_set() or self.control.interrupt_requested.is_set():
                    raise OperationInterrupted("Operation interrupted during shutdown")
                self.condition.wait(timeout=0.1)
        self.repository.set_running(self.operation_id)

    def set_totals(self, *, items_total: int, bytes_total: int) -> None:
        with self._progress_lock:
            self._progress = replace(
                self._progress,
                items_total=max(0, int(items_total)),
                bytes_total=max(0, int(bytes_total)),
            )
            self.repository.update_progress(self.operation_id, self._progress)

    def advance(
        self,
        *,
        items: int = 0,
        bytes_count: int = 0,
        current_item: Optional[str] = None,
    ) -> None:
        with self._progress_lock:
            self._progress = replace(
                self._progress,
                items_done=max(0, self._progress.items_done + int(items)),
                bytes_done=max(0, self._progress.bytes_done + int(bytes_count)),
                current_item=(
                    self._progress.current_item
                    if current_item is None
                    else str(current_item)
                ),
            )
            self.repository.update_progress(self.operation_id, self._progress)

    def record_completed(self, source: str, destination: str) -> None:
        self._completed[str(source)] = str(destination)

    def wait_for_conflict(self, details: Mapping[str, Any]) -> None:
        raise OperationConflict(details)


class OperationManager:
    """Bounded worker pool coordinating durable operations and controls."""

    def __init__(
        self,
        repository: OperationRepository,
        *,
        executors: Mapping[str, Any],
        workers: int = 1,
    ) -> None:
        self.repository = repository
        self.executors = dict(executors)
        self.workers = max(1, min(int(workers), 8))
        self._condition = threading.Condition(threading.RLock())
        self._stop = threading.Event()
        self._started = False
        self._threads: list[threading.Thread] = []
        self._controls: dict[str, _OperationControl] = {}
        self._active: dict[str, OperationContext] = {}
        self._completion_lock = threading.RLock()
        self._pending_finalization: set[str] = set()

    def start(self) -> None:
        with self._condition:
            if self._started:
                return
            self._started = True
            self._stop.clear()
            self._finalize_completed_records()
            for index in range(self.workers):
                thread = threading.Thread(
                    target=self._worker_loop,
                    name=f"lantern-operation-{index + 1}",
                    daemon=True,
                )
                self._threads.append(thread)
                thread.start()
            self._condition.notify_all()

    def submit(self, command: OperationCommand) -> OperationRecord:
        record = self.repository.create(command)
        with self._condition:
            self._controls.setdefault(record.id, _OperationControl())
            self._condition.notify_all()
        return record

    def get(self, operation_id: str) -> OperationRecord:
        return self.repository.get(operation_id)

    def list(self, *, limit: int = 100) -> list[OperationRecord]:
        return self.repository.list(limit=limit)

    def pause(self, operation_id: str) -> OperationRecord:
        with self._condition:
            record = self.repository.get(operation_id)
            control = self._controls.setdefault(operation_id, _OperationControl())
            if record.state == OperationState.QUEUED.value:
                control.pause_requested.set()
                return self.repository.set_paused(operation_id)
            if record.state == OperationState.RUNNING.value:
                control.pause_requested.set()
                self._condition.notify_all()
                return self.repository.get(operation_id)
            if record.state == OperationState.PAUSED.value:
                return record
            raise ValueError(f"operation cannot pause from {record.state}")

    def resume(self, operation_id: str) -> OperationRecord:
        with self._condition:
            record = self.repository.get(operation_id)
            control = self._controls.setdefault(operation_id, _OperationControl())
            if record.state != OperationState.PAUSED.value:
                raise ValueError(f"operation cannot resume from {record.state}")
            control.pause_requested.clear()
            if operation_id not in self._active:
                record = self.repository.queue(operation_id)
            self._condition.notify_all()
            return record

    def cancel(self, operation_id: str) -> OperationRecord:
        with self._condition:
            record = self.repository.get(operation_id)
            if record.state in _TERMINAL_STATES:
                return record
            control = self._controls.setdefault(operation_id, _OperationControl())
            control.cancel_requested.set()
            control.pause_requested.clear()
            self._condition.notify_all()
            if operation_id not in self._active:
                return self.repository.cancel(operation_id)
            return self.repository.get(operation_id)

    def retry(self, operation_id: str) -> OperationRecord:
        with self._condition:
            control = self._controls.setdefault(operation_id, _OperationControl())
            control.pause_requested.clear()
            control.cancel_requested.clear()
            control.interrupt_requested.clear()
            record = self.repository.retry(operation_id)
            self._condition.notify_all()
            return record

    def resolve_conflict(self, operation_id: str, decision: str) -> OperationRecord:
        with self._condition:
            record = self.repository.resolve_conflict(operation_id, decision)
            control = self._controls.setdefault(operation_id, _OperationControl())
            control.cancel_requested.clear()
            self._condition.notify_all()
            return record

    @staticmethod
    def _attempt_recovery(
        executor: Any,
        record: OperationRecord,
    ) -> tuple[Optional[dict[str, Any]], Optional[BaseException]]:
        recover = getattr(executor, "recover", None)
        if not callable(recover):
            return None, None
        try:
            value = recover(record)
        except BaseException as exc:
            return None, exc
        if isinstance(value, Mapping):
            return dict(value), None
        return None, None

    def _finalize_record(
        self,
        executor: Any,
        record: OperationRecord,
    ) -> bool:
        finalize = getattr(executor, "finalize", None)
        if not callable(finalize):
            self._pending_finalization.discard(record.id)
            return True
        try:
            finalize(record)
        except Exception:
            self._pending_finalization.add(record.id)
            return False
        self._pending_finalization.discard(record.id)
        return True

    def _complete_and_finalize(
        self,
        executor: Any,
        record: OperationRecord,
        result: Mapping[str, Any],
    ) -> OperationRecord:
        # Completion becomes durable before callbacks/cleanup, but history
        # pruning is serialized and excludes any record whose finalization
        # failed. This preserves the recovery record across later completions.
        with self._completion_lock:
            completed = self.repository.complete(
                record.id,
                dict(result),
                prune=False,
            )
            self._finalize_record(executor, completed)
            self.repository.prune_history(
                exclude_ids=self._pending_finalization,
            )
            return completed

    def _finalize_completed_records(self) -> None:
        limit = max(1000, int(getattr(self.repository, "max_history", 200)) * 2)
        with self._completion_lock:
            try:
                records = self.repository.list(limit=limit)
            except Exception:
                return
            for record in records:
                if record.state != OperationState.COMPLETED.value:
                    continue
                executor = self.executors.get(record.command.kind)
                self._finalize_record(executor, record)
            self.repository.prune_history(
                exclude_ids=self._pending_finalization,
            )

    def _worker_loop(self) -> None:
        while not self._stop.is_set():
            record = self.repository.claim_next()
            if record is None:
                with self._condition:
                    self._condition.wait(timeout=0.2)
                continue

            with self._condition:
                control = self._controls.setdefault(record.id, _OperationControl())
                context = OperationContext(
                    self.repository,
                    record.id,
                    control,
                    self._condition,
                    self._stop,
                )
                self._active[record.id] = context

            executor = self.executors.get(record.command.kind)
            try:
                if executor is None:
                    raise ValueError(
                        f"no executor for operation kind: {record.command.kind}"
                    )
                recovered, recovery_error = self._attempt_recovery(executor, record)
                if recovery_error is not None:
                    raise recovery_error
                if recovered is not None:
                    self._complete_and_finalize(executor, record, recovered)
                else:
                    result = executor.execute(record, context)
                    context.checkpoint()
                    self._complete_and_finalize(executor, record, dict(result or {}))
            except OperationConflict as exc:
                recovered, recovery_error = self._attempt_recovery(executor, record)
                if recovered is not None:
                    self._complete_and_finalize(executor, record, recovered)
                elif recovery_error is not None:
                    self.repository.fail(record.id, recovery_error)
                else:
                    self.repository.waiting_conflict(record.id, exc.details)
            except OperationCancelled as exc:
                recovered, recovery_error = self._attempt_recovery(executor, record)
                if recovered is not None:
                    self._complete_and_finalize(executor, record, recovered)
                elif recovery_error is not None:
                    self.repository.fail(record.id, recovery_error)
                else:
                    self.repository.cancel(record.id, str(exc))
            except OperationInterrupted as exc:
                recovered, recovery_error = self._attempt_recovery(executor, record)
                if recovered is not None:
                    self._complete_and_finalize(executor, record, recovered)
                elif recovery_error is not None:
                    self.repository.fail(record.id, recovery_error)
                else:
                    self.repository.interrupt(record.id, str(exc))
            except BaseException as exc:
                recovered, recovery_error = self._attempt_recovery(executor, record)
                if recovered is not None:
                    self._complete_and_finalize(executor, record, recovered)
                elif recovery_error is not None:
                    self.repository.fail(record.id, recovery_error)
                else:
                    self.repository.fail(record.id, exc)
            finally:
                with self._condition:
                    self._active.pop(record.id, None)
                    current = self.repository.get(record.id)
                    if current.state in _TERMINAL_STATES:
                        self._controls.pop(record.id, None)
                    self._condition.notify_all()

    def close(self) -> None:
        with self._condition:
            if self._stop.is_set():
                return
            self._stop.set()
            for control in self._controls.values():
                control.interrupt_requested.set()
                control.pause_requested.clear()
            self._condition.notify_all()
        for thread in self._threads:
            if thread is not threading.current_thread():
                thread.join(timeout=5.0)
        self._threads.clear()


class CopyOperationExecutor:
    """Checkpoint-aware staged copy executor with conflict recovery."""

    def __init__(
        self,
        root: Path,
        path_policy: PathPolicy,
        *,
        chunk_size: int = 1024 * 1024,
        chunk_hook: Optional[Callable[[Path, int], None]] = None,
        published_callback: Optional[Callable[[Path], None]] = None,
    ) -> None:
        self.root = Path(root).resolve(strict=False)
        self.path_policy = path_policy
        self.chunk_size = max(1024, int(chunk_size))
        self.chunk_hook = chunk_hook
        self.published_callback = published_callback

    def _lexical_path(self, logical: str) -> Path:
        parts = self.path_policy.logical_parts(logical)
        candidate = self.root.joinpath(*parts)
        # Entry semantics: a symlink leaf is validated by its parent only.
        self.path_policy.ensure_entry_under_root(candidate)
        return candidate

    def _logical(self, path: Path) -> str:
        absolute = Path(path).absolute()
        try:
            relative = absolute.relative_to(self.root)
        except ValueError as exc:
            raise PermissionError("path is outside operation root") from exc
        value = relative.as_posix()
        return "" if value == "." else value

    @staticmethod
    def _remove_path(path: Path) -> None:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        elif path.exists() or path.is_symlink():
            path.unlink()

    def _manifest_path(self, destination: Path, operation_id: str) -> Path:
        return destination / f".lantern-op-{operation_id}-manifest.json"

    @staticmethod
    def _write_manifest(path: Path, payload: Mapping[str, Any]) -> None:
        temp = path.with_name(path.name + ".tmp")
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
        with open(temp, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(raw)
            stream.flush()
            try:
                os.fsync(stream.fileno())
            except OSError:
                pass
        os.replace(temp, path)

    def recover(self, record: OperationRecord) -> None:
        try:
            destination = self._lexical_path(record.command.destination)
        except Exception:
            return
        if not destination.exists() or not destination.is_dir():
            return
        prefix = f".lantern-op-{record.id}-"
        manifest = self._manifest_path(destination, record.id)
        if manifest.is_file():
            try:
                payload = json.loads(manifest.read_text(encoding="utf-8"))
            except Exception:
                payload = {}
            entries = payload.get("entries") if isinstance(payload, Mapping) else []
            if isinstance(entries, list):
                for entry in entries:
                    if not isinstance(entry, Mapping):
                        continue
                    target_raw = entry.get("target")
                    stage_raw = entry.get("stage")
                    backup_raw = entry.get("backup")
                    try:
                        target = Path(str(target_raw)) if target_raw else None
                        stage = Path(str(stage_raw)) if stage_raw else None
                        backup = Path(str(backup_raw)) if backup_raw else None
                        if target is not None:
                            self.path_policy.ensure_under_root(target)
                        if stage is not None:
                            self.path_policy.ensure_under_root(stage)
                        if backup is not None:
                            self.path_policy.ensure_under_root(backup)
                    except Exception:
                        continue
                    if backup is not None and backup.exists():
                        if target is not None and not target.exists():
                            os.replace(backup, target)
                        else:
                            self._remove_path(backup)
                    if stage is not None and stage.exists():
                        self._remove_path(stage)
            try:
                manifest.unlink()
            except FileNotFoundError:
                pass

        for child in list(destination.iterdir()):
            if child.name.startswith(prefix):
                try:
                    self._remove_path(child)
                except OSError:
                    pass

    def _measure(self, source: Path) -> int:
        if source.is_dir() and not source.is_symlink():
            total = 0
            for folder, directories, files in os.walk(source, followlinks=False):
                directories[:] = [
                    name
                    for name in directories
                    if not (Path(folder) / name).is_symlink()
                ]
                for name in files:
                    candidate = Path(folder) / name
                    if candidate.is_symlink():
                        continue
                    try:
                        total += candidate.stat().st_size
                    except OSError:
                        continue
            return total
        return source.lstat().st_size

    @staticmethod
    def _copy_link(source: Path, stage: Path) -> None:
        """Recreate the link itself; its target is never read or followed."""
        stage.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(
            os.readlink(source), stage, target_is_directory=source.is_dir()
        )

    def _unique_target(self, candidate: Path) -> Path:
        if not candidate.exists():
            return candidate
        stem = candidate.stem
        suffix = candidate.suffix
        for index in range(1, 10000):
            alternative = candidate.with_name(f"{stem} ({index}){suffix}")
            if not alternative.exists():
                return alternative
        raise FileExistsError(f"cannot allocate destination for {candidate.name}")

    @staticmethod
    def _reject_self_nesting(source: Path, target: Path) -> None:
        source_resolved = source.resolve(strict=False)
        target_resolved = target.resolve(strict=False)
        if source_resolved == target_resolved:
            raise ValueError("source and destination are the same")
        if source.is_dir() and not source.is_symlink():
            try:
                target_resolved.relative_to(source_resolved)
            except ValueError:
                return
            raise ValueError("cannot place a folder inside itself")

    def _plan_targets(
        self,
        record: OperationRecord,
        sources: Sequence[tuple[str, Path]],
        destination_dir: Path,
    ) -> tuple[list[tuple[str, Path, Path]], list[str]]:
        """Resolve all conflicts before any source bytes are published.

        This prevents a later conflict from turning a resumed multi-source
        operation into a duplicate of items that were already committed.
        """
        planned: list[tuple[str, Path, Path]] = []
        skipped: list[str] = []
        reserved: set[str] = set()
        policy = record.command.conflict

        for logical_source, source in sources:
            candidate = destination_dir / source.name
            self.path_policy.ensure_under_root(candidate)
            key = self.path_policy.comparison_key(candidate.name)
            exists = candidate.exists() or candidate.is_symlink()
            collides_with_plan = key in reserved

            if exists or collides_with_plan:
                if policy == "ask":
                    reason = "already exists" if exists else "is used by another source"
                    raise OperationConflict(
                        {
                            "source": logical_source,
                            "target": self._logical(candidate),
                            "message": f"Target {reason}: {candidate.name}",
                            "choices": ["overwrite", "rename", "skip"],
                        }
                    )
                if policy == "skip":
                    skipped.append(logical_source)
                    continue
                if policy == "rename":
                    index = 1
                    target = candidate
                    stem = candidate.stem
                    suffix = candidate.suffix
                    while (
                        target.exists()
                        or target.is_symlink()
                        or self.path_policy.comparison_key(target.name) in reserved
                    ):
                        target = candidate.with_name(f"{stem} ({index}){suffix}")
                        index += 1
                        if index > 10000:
                            raise FileExistsError(
                                f"cannot allocate destination for {candidate.name}"
                            )
                    candidate = target
                    key = self.path_policy.comparison_key(candidate.name)
                elif policy == "overwrite":
                    if collides_with_plan:
                        raise ValueError(
                            "multiple sources resolve to the same destination; "
                            "use keep-both or rename the sources"
                        )
                else:
                    raise ValueError(f"unsupported conflict policy: {policy}")

            self._reject_self_nesting(source, candidate)
            reserved.add(key)
            planned.append((logical_source, source, candidate))

        return planned, skipped

    def _copy_file(
        self,
        source: Path,
        stage: Path,
        context: OperationContext,
        *,
        logical_source: str,
    ) -> None:
        if source.is_symlink():
            self._copy_link(source, stage)
            return
        stage.parent.mkdir(parents=True, exist_ok=True)
        item_done = 0
        with open(source, "rb") as input_stream, open(stage, "xb") as output_stream:
            while True:
                context.checkpoint()
                chunk = input_stream.read(self.chunk_size)
                if not chunk:
                    break
                output_stream.write(chunk)
                item_done += len(chunk)
                context.advance(
                    bytes_count=len(chunk),
                    current_item=logical_source,
                )
                if self.chunk_hook is not None:
                    self.chunk_hook(source, item_done)
                context.checkpoint()
            output_stream.flush()
            try:
                os.fsync(output_stream.fileno())
            except OSError:
                pass
        try:
            shutil.copystat(source, stage, follow_symlinks=False)
        except OSError:
            pass

    def _copy_directory(
        self,
        source: Path,
        stage: Path,
        context: OperationContext,
        *,
        logical_source: str,
    ) -> None:
        stage.mkdir(parents=True, exist_ok=False)
        for folder, directories, files in os.walk(source, followlinks=False):
            context.checkpoint()
            folder_path = Path(folder)
            relative = folder_path.relative_to(source)
            stage_folder = stage / relative
            stage_folder.mkdir(parents=True, exist_ok=True)
            safe_directories: list[str] = []
            for name in directories:
                child = folder_path / name
                if child.is_symlink():
                    self._copy_link(child, stage_folder / name)
                    continue
                safe_directories.append(name)
                (stage_folder / name).mkdir(parents=True, exist_ok=True)
            directories[:] = safe_directories
            for name in files:
                child = folder_path / name
                mode = child.lstat().st_mode
                if not (stat.S_ISREG(mode) or stat.S_ISLNK(mode)):
                    # A socket/FIFO/device has no content to copy; opening it
                    # fails (Errno 6) or blocks forever.
                    continue
                self._copy_file(
                    child,
                    stage_folder / name,
                    context,
                    logical_source=logical_source,
                )
        try:
            shutil.copystat(source, stage, follow_symlinks=False)
        except OSError:
            pass

    def _publish(
        self,
        record: OperationRecord,
        destination_dir: Path,
        stage: Path,
        target: Path,
        *,
        overwrite: bool,
        index: int,
    ) -> None:
        backup: Optional[Path] = None
        manifest = self._manifest_path(destination_dir, record.id)
        if overwrite and (target.exists() or target.is_symlink()):
            backup = destination_dir / (
                f".lantern-op-{record.id}-{index}-backup-{uuid.uuid4().hex}"
            )
        entry = {
            "target": str(target),
            "stage": str(stage),
            "backup": str(backup) if backup is not None else "",
        }
        self._write_manifest(manifest, {"entries": [entry], "phase": "prepared"})
        try:
            if backup is not None:
                os.replace(target, backup)
                self._write_manifest(
                    manifest,
                    {"entries": [entry], "phase": "backed_up"},
                )
            elif target.exists() or target.is_symlink():
                raise FileExistsError(target)
            os.replace(stage, target)
            self._write_manifest(
                manifest,
                {"entries": [entry], "phase": "published"},
            )
            if backup is not None and backup.exists():
                self._remove_path(backup)
            try:
                manifest.unlink()
            except FileNotFoundError:
                pass
        except BaseException:
            if backup is not None and backup.exists() and not target.exists():
                os.replace(backup, target)
            raise

    def execute(
        self,
        record: OperationRecord,
        context: OperationContext,
    ) -> dict[str, list[str]]:
        if record.command.kind != "copy":
            raise ValueError(f"unsupported copy executor command: {record.command.kind}")
        destination_dir = self._lexical_path(record.command.destination)
        if not destination_dir.is_dir():
            raise NotADirectoryError(destination_dir)

        sources: list[tuple[str, Path]] = []
        for logical in record.command.sources:
            source = self._lexical_path(logical)
            if not source.exists() and not source.is_symlink():
                raise FileNotFoundError(source)
            sources.append((logical, source))

        planned, skipped = self._plan_targets(record, sources, destination_dir)
        bytes_total = sum(self._measure(source) for _logical, source, _target in planned)
        context.set_totals(items_total=len(sources), bytes_total=bytes_total)
        for logical_source in skipped:
            context.advance(items=1, current_item=logical_source)

        copied: list[str] = []
        policy = record.command.conflict
        for index, (logical_source, source, target) in enumerate(planned):
            context.checkpoint()
            stage = destination_dir / (
                f".lantern-op-{record.id}-{index}-stage-{uuid.uuid4().hex}"
            )
            try:
                if source.is_dir() and not source.is_symlink():
                    self._copy_directory(
                        source,
                        stage,
                        context,
                        logical_source=logical_source,
                    )
                else:
                    self._copy_file(
                        source,
                        stage,
                        context,
                        logical_source=logical_source,
                    )
                context.checkpoint()
                self._publish(
                    record,
                    destination_dir,
                    stage,
                    target,
                    overwrite=(policy == "overwrite"),
                    index=index,
                )
            except BaseException:
                if stage.exists() or stage.is_symlink():
                    self._remove_path(stage)
                raise
            logical_target = self._logical(target)
            copied.append(logical_target)
            context.advance(items=1, current_item=logical_source)
            context.record_completed(logical_source, logical_target)
            if self.published_callback is not None:
                self.published_callback(target)

        return {"copied": copied, "skipped": skipped}


class MoveOperationExecutor(CopyOperationExecutor):
    """Transactional staged move with durable rollback and completion recovery."""

    def __init__(
        self,
        root: Path,
        path_policy: PathPolicy,
        *,
        chunk_size: int = 1024 * 1024,
        chunk_hook: Optional[Callable[[Path, int], None]] = None,
        moved_callback: Optional[Callable[[str, Path], None]] = None,
    ) -> None:
        super().__init__(
            root,
            path_policy,
            chunk_size=chunk_size,
            chunk_hook=chunk_hook,
        )
        self.moved_callback = moved_callback

    def _validate_move_source(self, source: Path) -> None:
        """Reject special files rather than dropping them while moving.

        Links are moved as links: the link is recreated and its target is
        neither read, followed nor touched.
        """
        try:
            mode = source.lstat().st_mode
        except OSError:
            raise FileNotFoundError(source)
        if stat.S_ISLNK(mode) or stat.S_ISREG(mode):
            return
        if not stat.S_ISDIR(mode):
            raise ValueError("queued move supports regular files and folders only")
        for folder, directories, files in os.walk(source, followlinks=False):
            folder_path = Path(folder)
            for name in [*directories, *files]:
                child = folder_path / name
                child_mode = child.lstat().st_mode
                if not (
                    stat.S_ISDIR(child_mode)
                    or stat.S_ISREG(child_mode)
                    or stat.S_ISLNK(child_mode)
                ):
                    raise ValueError(
                        f"queued move supports regular files and folders only: "
                        f"{child.name}"
                    )

    @staticmethod
    def _validate_non_overlapping_sources(
        sources: Sequence[tuple[str, Path]],
    ) -> None:
        # A link is its own item: compare where the link lives, not its target.
        resolved = [
            (
                logical,
                source.parent.resolve(strict=False) / source.name
                if source.is_symlink()
                else source.resolve(strict=False),
            )
            for logical, source in sources
        ]
        for index, (logical, candidate) in enumerate(resolved):
            for other_logical, other in resolved[index + 1 :]:
                if candidate == other:
                    raise ValueError(f"duplicate move source: {logical}")
                try:
                    other.relative_to(candidate)
                except ValueError:
                    pass
                else:
                    raise ValueError(
                        f"overlapping move sources: {logical} and {other_logical}"
                    )
                try:
                    candidate.relative_to(other)
                except ValueError:
                    pass
                else:
                    raise ValueError(
                        f"overlapping move sources: {logical} and {other_logical}"
                    )

    def _read_move_manifest(
        self,
        record: OperationRecord,
    ) -> tuple[Path, Optional[dict[str, Any]]]:
        destination = self._lexical_path(record.command.destination)
        manifest = self._manifest_path(destination, record.id)
        if not manifest.is_file():
            return manifest, None
        try:
            payload = json.loads(manifest.read_text(encoding="utf-8"))
        except Exception as exc:
            raise RuntimeError(f"invalid move recovery manifest: {manifest.name}") from exc
        if not isinstance(payload, dict) or payload.get("kind") != "move":
            raise RuntimeError(f"unexpected move recovery manifest: {manifest.name}")
        entries = payload.get("entries")
        if not isinstance(entries, list):
            raise RuntimeError(f"invalid move recovery entries: {manifest.name}")
        return manifest, payload

    def _move_entry_paths(
        self,
        entry: Mapping[str, Any],
    ) -> tuple[Path, Path, Path, Optional[Path]]:
        source_raw = str(entry.get("source") or "")
        target_raw = str(entry.get("target") or "")
        stage_raw = str(entry.get("stage") or "")
        backup_raw = str(entry.get("backup") or "")
        if not source_raw or not target_raw or not stage_raw:
            raise RuntimeError("move recovery entry is missing a path")
        source = Path(source_raw)
        target = Path(target_raw)
        stage = Path(stage_raw)
        self.path_policy.ensure_under_root(source)
        self.path_policy.ensure_under_root(target)
        self.path_policy.ensure_under_root(stage)
        backup = Path(backup_raw) if backup_raw else None
        if backup is not None:
            self.path_policy.ensure_under_root(backup)
        return source, target, stage, backup

    def _cleanup_operation_artifacts(
        self,
        destination: Path,
        operation_id: str,
        *,
        keep_manifest: bool = False,
    ) -> None:
        prefix = f".lantern-op-{operation_id}-"
        manifest_name = self._manifest_path(destination, operation_id).name
        try:
            children = list(destination.iterdir())
        except OSError:
            return
        for child in children:
            if not child.name.startswith(prefix):
                continue
            if keep_manifest and child.name == manifest_name:
                continue
            try:
                self._remove_path(child)
            except OSError:
                continue

    def recover(self, record: OperationRecord) -> Optional[dict[str, Any]]:
        """Return a committed result, or roll an incomplete move back fully."""
        try:
            destination = self._lexical_path(record.command.destination)
        except Exception:
            return None
        if not destination.is_dir():
            return None
        manifest, payload = self._read_move_manifest(record)
        if payload is None:
            prefix = f".lantern-op-{record.id}-"
            try:
                orphaned = [
                    child.name
                    for child in destination.iterdir()
                    if child.name.startswith(prefix)
                ]
            except OSError:
                orphaned = []
            if orphaned:
                raise RuntimeError(
                    "move recovery manifest is missing for operation artifacts: "
                    + ", ".join(sorted(orphaned))
                )
            return None
        entries = payload.get("entries", [])
        parsed: list[tuple[dict[str, Any], Path, Path, Path, Optional[Path]]] = []
        for raw_entry in entries:
            if not isinstance(raw_entry, dict):
                raise RuntimeError("invalid move recovery entry")
            source, target, stage, backup = self._move_entry_paths(raw_entry)
            parsed.append((raw_entry, source, target, stage, backup))

        all_committed = bool(parsed) and all(
            str(entry.get("state") or "") == "committed"
            for entry, _source, _target, _stage, _backup in parsed
        )
        if all_committed:
            for _entry, source, target, _stage, _backup in parsed:
                if source.exists() or source.is_symlink() or not target.exists():
                    raise RuntimeError(
                        "committed move manifest does not match filesystem state"
                    )
            result = payload.get("result")
            if isinstance(result, Mapping):
                return dict(result)
            return {
                "moved": [
                    str(entry.get("targetLogical") or "")
                    for entry, _source, _target, _stage, _backup in parsed
                ],
                "skipped": [],
            }

        for entry, source, target, stage, backup in reversed(parsed):
            state = str(entry.get("state") or "pending")
            if state in {"published", "committed"} and (
                target.exists() or target.is_symlink()
            ):
                if source.exists() or source.is_symlink():
                    self._remove_path(target)
                else:
                    source.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(target), str(source))
            if backup is not None and (backup.exists() or backup.is_symlink()):
                if target.exists() or target.is_symlink():
                    self._remove_path(target)
                os.replace(backup, target)
            if stage.exists() or stage.is_symlink():
                self._remove_path(stage)

        try:
            manifest.unlink()
        except FileNotFoundError:
            pass
        self._cleanup_operation_artifacts(destination, record.id)
        return None

    def finalize(self, record: OperationRecord) -> None:
        """Release backups only after the durable operation state is completed."""
        try:
            destination = self._lexical_path(record.command.destination)
        except Exception:
            return
        if not destination.is_dir():
            return
        manifest, payload = self._read_move_manifest(record)
        if payload is None:
            prefix = f".lantern-op-{record.id}-"
            try:
                orphaned = [
                    child.name
                    for child in destination.iterdir()
                    if child.name.startswith(prefix)
                ]
            except OSError:
                orphaned = []
            if orphaned:
                raise RuntimeError(
                    "move finalization manifest is missing for operation artifacts: "
                    + ", ".join(sorted(orphaned))
                )
            return
        entries = payload.get("entries", [])
        for raw_entry in entries:
            if not isinstance(raw_entry, dict):
                raise RuntimeError("invalid move finalization entry")
            if str(raw_entry.get("state") or "") != "committed":
                return
        for raw_entry in entries:
            source, target, stage, backup = self._move_entry_paths(raw_entry)
            if backup is not None and (backup.exists() or backup.is_symlink()):
                self._remove_path(backup)
            if stage.exists() or stage.is_symlink():
                self._remove_path(stage)
            if self.moved_callback is not None:
                self.moved_callback(
                    str(raw_entry.get("sourceLogical") or self._logical(source)),
                    target,
                )
        try:
            manifest.unlink()
        except FileNotFoundError:
            pass
        self._cleanup_operation_artifacts(destination, record.id)

    def _write_move_payload(self, manifest: Path, payload: dict[str, Any]) -> None:
        payload["updatedAt"] = time.time()
        self._write_manifest(manifest, payload)

    def execute(
        self,
        record: OperationRecord,
        context: OperationContext,
    ) -> dict[str, list[str]]:
        if record.command.kind != "move":
            raise ValueError(f"unsupported move executor command: {record.command.kind}")
        destination_dir = self._lexical_path(record.command.destination)
        if not destination_dir.is_dir():
            raise NotADirectoryError(destination_dir)

        sources: list[tuple[str, Path]] = []
        for logical in record.command.sources:
            source = self._lexical_path(logical)
            if not source.exists() and not source.is_symlink():
                raise FileNotFoundError(source)
            self._validate_move_source(source)
            sources.append((logical, source))
        self._validate_non_overlapping_sources(sources)

        planned, skipped = self._plan_targets(record, sources, destination_dir)
        bytes_total = sum(
            self._measure(source) for _logical, source, _target in planned
        )
        context.set_totals(items_total=len(sources), bytes_total=bytes_total)
        for logical_source in skipped:
            context.advance(items=1, current_item=logical_source)

        entries: list[dict[str, Any]] = []
        for index, (logical_source, source, target) in enumerate(planned):
            stage = destination_dir / (
                f".lantern-op-{record.id}-{index}-move-stage-{uuid.uuid4().hex}"
            )
            entries.append(
                {
                    "source": str(source),
                    "sourceLogical": logical_source,
                    "target": str(target),
                    "targetLogical": self._logical(target),
                    "stage": str(stage),
                    "backup": "",
                    "state": "pending",
                }
            )
        manifest = self._manifest_path(destination_dir, record.id)
        payload: dict[str, Any] = {
            "version": 1,
            "kind": "move",
            "operationId": record.id,
            "entries": entries,
            "result": {"moved": [], "skipped": list(skipped)},
        }
        self._write_move_payload(manifest, payload)

        moved: list[str] = []
        policy = record.command.conflict
        for entry in entries:
            context.checkpoint()
            source, target, stage, _backup = self._move_entry_paths(entry)
            logical_source = str(entry["sourceLogical"])
            if source.is_dir() and not source.is_symlink():
                self._copy_directory(
                    source,
                    stage,
                    context,
                    logical_source=logical_source,
                )
            else:
                self._copy_file(
                    source,
                    stage,
                    context,
                    logical_source=logical_source,
                )
            entry["state"] = "staged"
            self._write_move_payload(manifest, payload)
            context.checkpoint()

            if target.exists() or target.is_symlink():
                if policy != "overwrite":
                    raise OperationConflict(
                        {
                            "source": logical_source,
                            "target": str(entry["targetLogical"]),
                            "message": f"Target appeared during move: {target.name}",
                            "choices": ["overwrite", "rename", "skip"],
                        }
                    )
                backup = destination_dir / (
                    f".lantern-op-{record.id}-move-backup-{uuid.uuid4().hex}"
                )
                entry["backup"] = str(backup)
                self._write_move_payload(manifest, payload)
                os.replace(target, backup)
                entry["state"] = "backed_up"
                self._write_move_payload(manifest, payload)

            os.replace(stage, target)
            entry["state"] = "published"
            self._write_move_payload(manifest, payload)

            # There is intentionally no cancellation checkpoint between target
            # publication and source removal. Recovery can roll either phase
            # back transactionally if the process exits unexpectedly.
            self._remove_path(source)
            entry["state"] = "committed"
            moved.append(str(entry["targetLogical"]))
            payload["result"] = {"moved": list(moved), "skipped": list(skipped)}
            self._write_move_payload(manifest, payload)
            context.advance(items=1, current_item=logical_source)
            context.record_completed(logical_source, str(entry["targetLogical"]))

        return {"moved": moved, "skipped": skipped}
