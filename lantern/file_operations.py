"""Persistent file-operation queue and reversible recycle vault.

This module is intentionally independent from the browser UI.  The filesystem is
always the source of truth; persisted jobs are only coordination/history state.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional
from uuid import uuid4

from .config import AppConfig, normalize_conflict
from .filesystem import BadRequest, FileService


class FileOperationError(RuntimeError):
    pass


def _now() -> float:
    return time.time()


class FileOperationManager:
    """Single-worker queue for copy/move plus persistent recycle/undo state."""

    MAX_JOBS = 120
    MAX_RECYCLE = 300

    def __init__(
        self,
        config: AppConfig,
        files: FileService,
        notify: Optional[Callable[[dict[str, Any]], None]] = None,
        on_moved: Optional[Callable[[str, str], None]] = None,
        on_deleted: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.config = config
        self.files = files
        self.notify = notify
        self.on_moved = on_moved
        self.on_deleted = on_deleted
        root_key = hashlib.sha256(str(config.root.resolve()).encode("utf-8")).hexdigest()[:16]
        self.state_dir = (config.cache_dir / "file-manager" / root_key).resolve()
        self.trash_dir = self.state_dir / "recycle"
        self.state_path = self.state_dir / "operations.json"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.trash_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._condition = threading.Condition(self._lock)
        self._closed = False
        self._paused = False
        self._jobs: list[dict[str, Any]] = []
        self._recycle: list[dict[str, Any]] = []
        self._load()
        self._worker = threading.Thread(
            target=self._worker_loop,
            name="lantern-file-operations",
            daemon=True,
        )
        self._worker.start()

    # ---------- persistence ----------

    def _load(self) -> None:
        if not self.state_path.is_file():
            return
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception:
            return
        self._paused = bool(raw.get("paused", False))
        jobs = raw.get("jobs")
        recycle = raw.get("recycle")
        if isinstance(jobs, list):
            for job in jobs[-self.MAX_JOBS :]:
                if not isinstance(job, dict) or not job.get("id"):
                    continue
                item = dict(job)
                if item.get("state") == "running":
                    item["state"] = "interrupted"
                    item["error"] = "Lantern stopped while this operation was running"
                    item["recoverable"] = True
                    item["finished_at"] = _now()
                self._jobs.append(item)
        if isinstance(recycle, list):
            for entry in recycle[-self.MAX_RECYCLE :]:
                if not isinstance(entry, dict) or not entry.get("id"):
                    continue
                stored = self._stored_path(entry)
                if entry.get("restored_at") or stored.exists() or stored.is_symlink():
                    self._recycle.append(dict(entry))
        self._prune_locked()
        self._persist_locked()

    def _persist_locked(self) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.trash_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "root": str(self.config.root.resolve()),
            "paused": self._paused,
            "jobs": self._jobs[-self.MAX_JOBS :],
            "recycle": self._recycle[-self.MAX_RECYCLE :],
        }
        tmp = self.state_path.with_name(
            self.state_path.name + f".{os.getpid()}.{threading.get_ident()}.tmp"
        )
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.state_path)

    def _cleanup_job_backups_locked(self, job: dict[str, Any]) -> None:
        for action in job.get("undo") or []:
            backup_raw = str(action.get("backup") or "")
            if not backup_raw:
                continue
            backup = Path(backup_raw)
            try:
                if backup.exists() or backup.is_symlink():
                    self.files.remove_existing_target(backup)
            except OSError:
                pass

    def _prune_locked(self) -> None:
        if len(self._jobs) > self.MAX_JOBS:
            removable = [
                j for j in self._jobs
                if j.get("state") in {"completed", "failed", "cancelled", "undone", "interrupted"}
            ]
            remove_ids = {j["id"] for j in removable[: max(0, len(self._jobs) - self.MAX_JOBS)]}
            for job in self._jobs:
                if job.get("id") in remove_ids:
                    self._cleanup_job_backups_locked(job)
            self._jobs = [j for j in self._jobs if j.get("id") not in remove_ids]
        if len(self._recycle) > self.MAX_RECYCLE:
            restored = [e for e in self._recycle if e.get("restored_at")]
            remove_ids = {e["id"] for e in restored[: max(0, len(self._recycle) - self.MAX_RECYCLE)]}
            self._recycle = [e for e in self._recycle if e.get("id") not in remove_ids]

    def _emit(self) -> None:
        if self.notify is None:
            return
        try:
            self.notify({"type": "file_operations_changed"})
        except Exception:
            pass

    # ---------- snapshots ----------

    @staticmethod
    def _public_job(job: dict[str, Any]) -> dict[str, Any]:
        hidden = {"undo"}
        return {k: v for k, v in job.items() if k not in hidden}

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "paused": self._paused,
                "jobs": [self._public_job(dict(j)) for j in reversed(self._jobs)],
                "running": sum(1 for j in self._jobs if j.get("state") == "running"),
                "queued": sum(1 for j in self._jobs if j.get("state") == "queued"),
            }

    def recycle_snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                dict(e)
                for e in reversed(self._recycle)
                if not e.get("restored_at") and (self._stored_path(e).exists() or self._stored_path(e).is_symlink())
            ]

    # ---------- queue controls ----------

    def start(self, kind: str, paths: list[str], dest: str, conflict: str = "ask") -> dict[str, Any]:
        kind = str(kind or "").strip().lower()
        if kind not in {"copy", "move"}:
            raise BadRequest("operation kind must be copy or move")
        clean_paths = [str(p or "").replace("\\", "/").lstrip("/") for p in paths if str(p or "").strip()]
        if not clean_paths:
            raise BadRequest("no paths")
        sources = [self.files.resolve_existing(p) for p in clean_paths]
        dest_dir = self.files.safe_join_rel(str(dest or ""))
        if not dest_dir.is_dir():
            raise BadRequest("destination is not a folder")
        for src in sources:
            target = dest_dir / src.name
            self.files.reject_self_nesting(src, target)
            if kind == "move" and os.path.normcase(os.path.abspath(str(src))) == os.path.normcase(os.path.abspath(str(target))):
                raise BadRequest(f"source is already in destination: {src.name}")
        mode = str(conflict or "ask").strip().lower()
        if mode not in {"ask", "rename", "skip", "overwrite"}:
            raise BadRequest("invalid conflict policy")
        conflicts = []
        for rel, src in zip(clean_paths, sources):
            target = dest_dir / src.name
            if target.exists() or target.is_symlink():
                conflicts.append({
                    "path": rel,
                    "name": src.name,
                    "destination": self.files.rel_path_for_path(target),
                })
        state = "waiting_conflict" if mode == "ask" and conflicts else "queued"
        job = {
            "id": uuid4().hex,
            "kind": kind,
            "paths": clean_paths,
            "dest": self.files.rel_path_for_path(dest_dir),
            "conflict": mode if mode != "ask" else "rename",
            "state": state,
            "conflicts": conflicts,
            "created_at": _now(),
            "started_at": None,
            "finished_at": None,
            "total_items": len(clean_paths),
            "completed_items": 0,
            "current": "",
            "results": [],
            "errors": [],
            "error": "",
            "cancel_requested": False,
            "recoverable": False,
            "undoable": False,
            "redoable": False,
            "undo": [],
        }
        with self._condition:
            self._jobs.append(job)
            self._prune_locked()
            self._persist_locked()
            self._condition.notify_all()
        self._emit()
        return self._public_job(dict(job))

    def resolve_conflict(self, job_id: str, conflict: str) -> dict[str, Any]:
        mode = normalize_conflict(conflict)
        with self._condition:
            job = self._require_job_locked(job_id)
            if job.get("state") != "waiting_conflict":
                raise FileOperationError("operation is not waiting for conflict resolution")
            job["conflict"] = mode
            job["state"] = "queued"
            job["conflicts"] = []
            self._persist_locked()
            self._condition.notify_all()
            result = self._public_job(dict(job))
        self._emit()
        return result

    def set_paused(self, paused: bool) -> dict[str, Any]:
        with self._condition:
            self._paused = bool(paused)
            self._persist_locked()
            self._condition.notify_all()
        self._emit()
        return self.snapshot()

    def cancel(self, job_id: str) -> dict[str, Any]:
        with self._condition:
            job = self._require_job_locked(job_id)
            state = job.get("state")
            if state in {"completed", "failed", "cancelled", "undone"}:
                return self._public_job(dict(job))
            job["cancel_requested"] = True
            if state in {"queued", "waiting_conflict", "interrupted"}:
                job["state"] = "cancelled"
                job["finished_at"] = _now()
                job["recoverable"] = bool(job.get("completed_items"))
                job["undoable"] = bool(job.get("undo"))
            self._persist_locked()
            self._condition.notify_all()
            result = self._public_job(dict(job))
        self._emit()
        return result

    def retry(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            old = self._require_job_locked(job_id)
            if old.get("state") not in {"failed", "cancelled", "interrupted"}:
                raise FileOperationError("operation is not retryable")
            kind = str(old.get("kind"))
            completed = max(0, int(old.get("completed_items") or 0))
            paths = list(old.get("paths") or [])[completed:]
            if not paths:
                raise FileOperationError("operation has no remaining items to recover")
            dest = str(old.get("dest") or "")
            conflict = str(old.get("conflict") or "rename")
        return self.start(kind, paths, dest, conflict)

    def redo(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            old = self._require_job_locked(job_id)
            if old.get("state") != "undone" or not old.get("redoable"):
                raise FileOperationError("operation is not redoable")
            kind = str(old.get("kind") or "")
            paths = list(old.get("paths") or [])
            dest = str(old.get("dest") or "")
            conflict = str(old.get("conflict") or "rename")
            old["redoable"] = False
            self._persist_locked()
        try:
            result = self.start(kind, paths, dest, conflict)
        except Exception:
            with self._lock:
                old["redoable"] = True
                self._persist_locked()
            raise
        return result

    def _require_job_locked(self, job_id: str) -> dict[str, Any]:
        for job in self._jobs:
            if job.get("id") == job_id:
                return job
        raise FileOperationError("operation not found")

    # ---------- worker ----------

    def _worker_loop(self) -> None:
        while True:
            with self._condition:
                while True:
                    if self._closed:
                        return
                    if not self._paused:
                        job = next((j for j in self._jobs if j.get("state") == "queued"), None)
                        if job is not None:
                            job["state"] = "running"
                            job["started_at"] = _now()
                            job["error"] = ""
                            self._persist_locked()
                            break
                    self._condition.wait(timeout=0.5)
            self._emit()
            self._run_job(job)

    def _run_job(self, job: dict[str, Any]) -> None:
        try:
            dest_dir = self.files.safe_join_rel(str(job.get("dest") or ""))
            if not dest_dir.is_dir():
                raise FileOperationError("destination folder no longer exists")
            for rel in list(job.get("paths") or []):
                with self._lock:
                    if job.get("cancel_requested"):
                        break
                    job["current"] = rel
                    self._persist_locked()
                src = self.files.resolve_existing(rel)
                original_rel = self.files.rel_path_for_path(src)
                mode = str(job.get("conflict") or "rename")
                target = dest_dir / src.name
                overwrite_backup: Optional[Path] = None
                if mode == "overwrite" and (target.exists() or target.is_symlink()):
                    self.files.protect_config_mutation(src)
                    self.files.reject_self_nesting(src, target)
                    stage = self.files._copy_to_stage(src, target)
                    try:
                        overwrite_backup = self.files._publish_overwrite(
                            stage, target, keep_backup=True
                        )
                    finally:
                        if stage.exists() or stage.is_symlink():
                            self.files.remove_existing_target(stage)
                    if job["kind"] == "move":
                        try:
                            self.files.remove_existing_target(src)
                        except Exception:
                            if target.exists() or target.is_symlink():
                                self.files.remove_existing_target(target)
                            if overwrite_backup is not None and (overwrite_backup.exists() or overwrite_backup.is_symlink()):
                                os.replace(overwrite_backup, target)
                            raise
                    result = target
                elif job["kind"] == "copy":
                    result = self.files.copy_item(src, dest_dir, conflict=mode)
                else:
                    result = self.files.move_item(src, dest_dir, conflict=mode)
                undo_kind = "delete_created" if job["kind"] == "copy" else "move_back"
                if result is not None:
                    result_rel = self.files.rel_path_for_path(result)
                    if job["kind"] == "move" and self.on_moved is not None:
                        try:
                            self.on_moved(original_rel, result_rel)
                        except Exception:
                            pass
                    undo = {
                        "kind": undo_kind,
                        "path": result_rel,
                        "original": original_rel,
                        "signature": self._tree_signature(result),
                        "backup": str(overwrite_backup) if overwrite_backup is not None else "",
                    }
                    with self._lock:
                        job["results"].append(result_rel)
                        job["undo"].append(undo)
                with self._lock:
                    job["completed_items"] = int(job.get("completed_items") or 0) + 1
                    job["current"] = ""
                    job["undoable"] = bool(job.get("undo"))
                    self._persist_locked()
                self._emit()
            with self._lock:
                if job.get("cancel_requested"):
                    job["state"] = "cancelled"
                    job["recoverable"] = int(job.get("completed_items") or 0) < int(job.get("total_items") or 0)
                else:
                    job["state"] = "completed"
                job["finished_at"] = _now()
                job["current"] = ""
                job["undoable"] = bool(job.get("undo"))
                self._persist_locked()
        except Exception as exc:
            with self._lock:
                job["state"] = "failed"
                job["error"] = str(exc)
                job["errors"].append(str(exc))
                job["finished_at"] = _now()
                job["current"] = ""
                job["recoverable"] = True
                job["undoable"] = bool(job.get("undo"))
                self._persist_locked()
        self.files.invalidate_listing_cache()
        self._emit()

    # ---------- undo ----------

    def _tree_signature(self, path: Path) -> str:
        h = hashlib.sha256()
        if path.is_dir() and not path.is_symlink():
            for item in sorted(path.rglob("*"), key=lambda p: p.as_posix().lower()):
                try:
                    st = item.lstat()
                except OSError:
                    continue
                rel = item.relative_to(path).as_posix()
                h.update(rel.encode("utf-8", errors="surrogatepass"))
                h.update(str((item.is_dir(), st.st_size, st.st_mtime_ns)).encode("ascii"))
        else:
            st = path.lstat()
            h.update(str((False, st.st_size, st.st_mtime_ns)).encode("ascii"))
        return h.hexdigest()

    def undo(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._require_job_locked(job_id)
            actions = list(job.get("undo") or [])
            if not actions or not job.get("undoable"):
                raise FileOperationError("operation is not undoable")
            if job.get("state") == "undone":
                return self._public_job(dict(job))
        for action in reversed(actions):
            kind = action.get("kind")
            current = self.files.safe_join_rel(str(action.get("path") or ""))
            if not current.exists() and not current.is_symlink():
                raise FileOperationError(f"cannot undo; path is missing: {action.get('path')}")
            expected_sig = str(action.get("signature") or "")
            if expected_sig and self._tree_signature(current) != expected_sig:
                raise FileOperationError(f"cannot undo; path changed after operation: {action.get('path')}")
            backup_raw = str(action.get("backup") or "")
            backup = Path(backup_raw) if backup_raw else None
            if kind == "delete_created":
                current_rel = self.files.rel_path_for_path(current)
                self.files.remove_existing_target(current)
                if backup is not None and (backup.exists() or backup.is_symlink()):
                    os.replace(backup, current)
                elif self.on_deleted is not None:
                    try:
                        self.on_deleted(current_rel)
                    except Exception:
                        pass
            elif kind == "move_back":
                original_rel = str(action.get("original") or "")
                original = self.files.safe_join_rel(original_rel)
                if original.exists() or original.is_symlink():
                    raise FileOperationError(f"cannot undo move; original path exists: {original_rel}")
                current_rel = self.files.rel_path_for_path(current)
                original.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(current), str(original))
                if backup is not None and (backup.exists() or backup.is_symlink()):
                    current.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(backup, current)
                if self.on_moved is not None:
                    try:
                        self.on_moved(current_rel, original_rel)
                    except Exception:
                        pass
            else:
                raise FileOperationError("unknown undo action")
        with self._lock:
            job["state"] = "undone"
            job["undoable"] = False
            job["redoable"] = True
            job["finished_at"] = _now()
            self._persist_locked()
            result = self._public_job(dict(job))
        self.files.invalidate_listing_cache()
        self._emit()
        return result

    # ---------- recycle / restore ----------

    def _stored_path(self, entry: dict[str, Any]) -> Path:
        return self.trash_dir / str(entry.get("stored") or "")

    def recycle(self, paths: list[str]) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        for raw in paths:
            rel = str(raw or "").replace("\\", "/").lstrip("/")
            src = self.files.resolve_existing(rel)
            if src.resolve() == self.config.root.resolve():
                raise BadRequest("cannot delete root")
            self.files.protect_config_mutation(src)
            entry_id = uuid4().hex
            bucket = self.trash_dir / entry_id
            bucket.mkdir(parents=True, exist_ok=False)
            stored = bucket / src.name
            try:
                shutil.move(str(src), str(stored))
            except Exception:
                shutil.rmtree(bucket, ignore_errors=True)
                raise
            record = {
                "id": entry_id,
                "original": self.files.rel_path_for_path(src),
                "name": src.name,
                "stored": f"{entry_id}/{src.name}",
                "deleted_at": _now(),
                "restored_at": None,
                "is_dir": stored.is_dir() and not stored.is_symlink(),
                "size": stored.stat().st_size if stored.exists() and stored.is_file() else 0,
            }
            if self.on_deleted is not None:
                try:
                    self.on_deleted(record["original"])
                except Exception:
                    pass
            with self._lock:
                self._recycle.append(record)
                self._prune_locked()
                self._persist_locked()
            records.append(dict(record))
        self.files.invalidate_listing_cache()
        self._emit()
        return records

    def restore(self, recycle_id: str, conflict: str = "rename") -> dict[str, Any]:
        mode = normalize_conflict(conflict)
        with self._lock:
            entry = next((e for e in self._recycle if e.get("id") == recycle_id), None)
            if entry is None:
                raise FileOperationError("recycle item not found")
            if entry.get("restored_at"):
                raise FileOperationError("recycle item is already restored")
            stored = self._stored_path(entry)
            original_rel = str(entry.get("original") or "")
        if not stored.exists() and not stored.is_symlink():
            raise FileOperationError("recycle payload is missing")
        target = self.files.safe_join_rel(original_rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() or target.is_symlink():
            if mode == "skip":
                raise FileOperationError("restore skipped because destination exists")
            if mode == "rename":
                target = self.files.unique_path(target)
            elif mode == "overwrite":
                stage = self.files._copy_to_stage(stored, target)
                try:
                    self.files._publish_overwrite(stage, target)
                finally:
                    if stage.exists() or stage.is_symlink():
                        self.files.remove_existing_target(stage)
                self._remove_stored_payload(stored)
            else:
                raise FileOperationError("restore destination exists")
        if not target.exists() and not target.is_symlink():
            shutil.move(str(stored), str(target))
        self._cleanup_bucket(stored.parent)
        with self._lock:
            entry["restored_at"] = _now()
            entry["restored_to"] = self.files.rel_path_for_path(target)
            self._persist_locked()
            result = dict(entry)
        self.files.invalidate_listing_cache()
        self._emit()
        return result

    @staticmethod
    def _remove_stored_payload(path: Path) -> None:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        elif path.exists() or path.is_symlink():
            path.unlink()

    @staticmethod
    def _cleanup_bucket(bucket: Path) -> None:
        try:
            bucket.rmdir()
        except OSError:
            pass

    def purge_recycle(self, recycle_id: str) -> None:
        with self._lock:
            entry = next((e for e in self._recycle if e.get("id") == recycle_id), None)
            if entry is None:
                raise FileOperationError("recycle item not found")
            stored = self._stored_path(entry)
        self._remove_stored_payload(stored)
        self._cleanup_bucket(stored.parent)
        with self._lock:
            self._recycle = [e for e in self._recycle if e.get("id") != recycle_id]
            self._persist_locked()
        self._emit()

    # ---------- lifecycle ----------

    def close(self) -> None:
        with self._condition:
            if self._closed:
                return
            self._closed = True
            self._condition.notify_all()
        self._worker.join(timeout=2)
        with self._lock:
            self._persist_locked()
