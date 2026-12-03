from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from lantern.application import make_application
from lantern.config import AppConfig
from lantern.file_operations import FileOperationManager
from lantern.filesystem import FileService
from lantern.http.server import Handler, LanternHTTPServer


def config_for(root: Path, temp: Path) -> AppConfig:
    return AppConfig(
        root=root,
        port=0,
        host="127.0.0.1",
        title="operation manager test",
        cache_dir=temp / "cache",
        config_path=temp / "config.yaml",
        terminal_enabled=False,
    )


def wait_job(manager: FileOperationManager, job_id: str, timeout: float = 4.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        jobs = {j["id"]: j for j in manager.snapshot()["jobs"]}
        job = jobs[job_id]
        if job["state"] in {"completed", "failed", "cancelled", "interrupted", "undone"}:
            return job
        time.sleep(0.02)
    raise AssertionError(f"operation did not finish: {manager.snapshot()}")


class FileOperationManagerTests(unittest.TestCase):
    def test_recycle_restore_survives_manager_restart(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-recycle-") as raw:
            temp = Path(raw)
            root = temp / "root"
            root.mkdir()
            target = root / "日本 # 100%20.txt"
            target.write_text("payload", encoding="utf-8")
            cfg = config_for(root, temp)
            files = FileService(cfg, None)
            manager = FileOperationManager(cfg, files)
            records = manager.recycle(["日本 # 100%20.txt"])
            recycle_id = records[0]["id"]
            self.assertFalse(target.exists())
            self.assertEqual(manager.recycle_snapshot()[0]["original"], "日本 # 100%20.txt")
            manager.close()

            manager2 = FileOperationManager(cfg, files)
            try:
                self.assertEqual(manager2.recycle_snapshot()[0]["id"], recycle_id)
                restored = manager2.restore(recycle_id)
                self.assertEqual(restored["restored_to"], "日本 # 100%20.txt")
                self.assertEqual(target.read_text(encoding="utf-8"), "payload")
                self.assertEqual(manager2.recycle_snapshot(), [])
            finally:
                manager2.close()

    def test_restore_rename_conflict_preserves_existing_file(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-recycle-conflict-") as raw:
            temp = Path(raw)
            root = temp / "root"
            root.mkdir()
            target = root / "same.txt"
            target.write_text("old", encoding="utf-8")
            cfg = config_for(root, temp)
            files = FileService(cfg, None)
            manager = FileOperationManager(cfg, files)
            try:
                recycle_id = manager.recycle(["same.txt"])[0]["id"]
                target.write_text("new", encoding="utf-8")
                restored = manager.restore(recycle_id, "rename")
                self.assertEqual(target.read_text(encoding="utf-8"), "new")
                restored_path = root / restored["restored_to"]
                self.assertNotEqual(restored_path, target)
                self.assertEqual(restored_path.read_text(encoding="utf-8"), "old")
            finally:
                manager.close()

    def test_paused_queue_can_cancel_before_copy_starts(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-op-pause-") as raw:
            temp = Path(raw)
            root = temp / "root"
            root.mkdir()
            (root / "src.txt").write_text("data", encoding="utf-8")
            (root / "dest").mkdir()
            cfg = config_for(root, temp)
            manager = FileOperationManager(cfg, FileService(cfg, None))
            try:
                manager.set_paused(True)
                job = manager.start("copy", ["src.txt"], "dest", "rename")
                self.assertEqual(job["state"], "queued")
                time.sleep(0.1)
                self.assertFalse((root / "dest" / "src.txt").exists())
                cancelled = manager.cancel(job["id"])
                self.assertEqual(cancelled["state"], "cancelled")
                manager.set_paused(False)
                time.sleep(0.1)
                self.assertFalse((root / "dest" / "src.txt").exists())
            finally:
                manager.close()

    def test_conflict_waits_for_resolution_then_skips(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-op-conflict-") as raw:
            temp = Path(raw)
            root = temp / "root"
            root.mkdir()
            (root / "src.txt").write_text("source", encoding="utf-8")
            (root / "dest").mkdir()
            (root / "dest" / "src.txt").write_text("existing", encoding="utf-8")
            cfg = config_for(root, temp)
            manager = FileOperationManager(cfg, FileService(cfg, None))
            try:
                job = manager.start("copy", ["src.txt"], "dest", "ask")
                self.assertEqual(job["state"], "waiting_conflict")
                self.assertEqual(len(job["conflicts"]), 1)
                manager.resolve_conflict(job["id"], "skip")
                done = wait_job(manager, job["id"])
                self.assertEqual(done["state"], "completed")
                self.assertEqual(done["results"], [])
                self.assertEqual((root / "dest" / "src.txt").read_text(encoding="utf-8"), "existing")
            finally:
                manager.close()

    def test_copy_job_reports_progress_and_can_be_undone(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-op-copy-") as raw:
            temp = Path(raw)
            root = temp / "root"
            root.mkdir()
            (root / "a.txt").write_text("a", encoding="utf-8")
            (root / "b.txt").write_text("b", encoding="utf-8")
            (root / "dest").mkdir()
            cfg = config_for(root, temp)
            manager = FileOperationManager(cfg, FileService(cfg, None))
            try:
                job = manager.start("copy", ["a.txt", "b.txt"], "dest", "rename")
                done = wait_job(manager, job["id"])
                self.assertEqual(done["state"], "completed")
                self.assertEqual(done["completed_items"], 2)
                self.assertEqual(done["total_items"], 2)
                self.assertTrue(done["undoable"])
                self.assertEqual((root / "dest" / "a.txt").read_text(encoding="utf-8"), "a")
                undone = manager.undo(job["id"])
                self.assertEqual(undone["state"], "undone")
                self.assertTrue(undone["redoable"])
                self.assertFalse((root / "dest" / "a.txt").exists())
                self.assertFalse((root / "dest" / "b.txt").exists())

                redone = manager.redo(job["id"])
                redone_done = wait_job(manager, redone["id"])
                self.assertEqual(redone_done["state"], "completed")
                self.assertEqual((root / "dest" / "a.txt").read_text(encoding="utf-8"), "a")
                self.assertEqual((root / "dest" / "b.txt").read_text(encoding="utf-8"), "b")
            finally:
                manager.close()

    def test_copy_overwrite_undo_restores_previous_destination(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-op-overwrite-") as raw:
            temp = Path(raw)
            root = temp / "root"
            root.mkdir()
            (root / "src.txt").write_text("new", encoding="utf-8")
            (root / "dest").mkdir()
            target = root / "dest" / "src.txt"
            target.write_text("old", encoding="utf-8")
            cfg = config_for(root, temp)
            manager = FileOperationManager(cfg, FileService(cfg, None))
            try:
                job = manager.start("copy", ["src.txt"], "dest", "overwrite")
                done = wait_job(manager, job["id"])
                self.assertEqual(done["state"], "completed")
                self.assertTrue(done["undoable"])
                self.assertEqual(target.read_text(encoding="utf-8"), "new")
                manager.undo(job["id"])
                self.assertEqual(target.read_text(encoding="utf-8"), "old")
                self.assertEqual(list((root / "dest").glob(".lantern-op-*")), [])
            finally:
                manager.close()

    def test_move_overwrite_undo_restores_source_and_previous_destination(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-op-overwrite-") as raw:
            temp = Path(raw)
            root = temp / "root"
            root.mkdir()
            src = root / "src.txt"
            src.write_text("new", encoding="utf-8")
            (root / "dest").mkdir()
            target = root / "dest" / "src.txt"
            target.write_text("old", encoding="utf-8")
            cfg = config_for(root, temp)
            manager = FileOperationManager(cfg, FileService(cfg, None))
            try:
                job = manager.start("move", ["src.txt"], "dest", "overwrite")
                done = wait_job(manager, job["id"])
                self.assertEqual(done["state"], "completed")
                self.assertFalse(src.exists())
                self.assertEqual(target.read_text(encoding="utf-8"), "new")
                manager.undo(job["id"])
                self.assertEqual(src.read_text(encoding="utf-8"), "new")
                self.assertEqual(target.read_text(encoding="utf-8"), "old")
                self.assertEqual(list((root / "dest").glob(".lantern-op-*")), [])
            finally:
                manager.close()

    def test_running_cancel_stops_before_next_item(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-op-running-cancel-") as raw:
            temp = Path(raw)
            root = temp / "root"
            root.mkdir()
            for name in ("a.txt", "b.txt", "c.txt"):
                (root / name).write_text(name, encoding="utf-8")
            (root / "dest").mkdir()
            cfg = config_for(root, temp)
            files = FileService(cfg, None)
            original_copy = files.copy_item
            first_started = __import__("threading").Event()

            def slow_copy(*args, **kwargs):
                first_started.set()
                time.sleep(0.2)
                return original_copy(*args, **kwargs)

            files.copy_item = slow_copy  # type: ignore[method-assign]
            manager = FileOperationManager(cfg, files)
            try:
                job = manager.start("copy", ["a.txt", "b.txt", "c.txt"], "dest", "rename")
                self.assertTrue(first_started.wait(2))
                manager.cancel(job["id"])
                done = wait_job(manager, job["id"])
                self.assertEqual(done["state"], "cancelled")
                self.assertEqual(done["completed_items"], 1)
                self.assertTrue((root / "dest" / "a.txt").exists())
                self.assertFalse((root / "dest" / "b.txt").exists())
                self.assertTrue(done["undoable"])
            finally:
                manager.close()

    def test_move_job_can_be_undone(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-op-move-") as raw:
            temp = Path(raw)
            root = temp / "root"
            root.mkdir()
            src = root / "a.txt"
            src.write_text("a", encoding="utf-8")
            (root / "dest").mkdir()
            cfg = config_for(root, temp)
            manager = FileOperationManager(cfg, FileService(cfg, None))
            try:
                job = manager.start("move", ["a.txt"], "dest", "rename")
                done = wait_job(manager, job["id"])
                self.assertEqual(done["state"], "completed")
                self.assertFalse(src.exists())
                self.assertTrue((root / "dest" / "a.txt").exists())
                manager.undo(job["id"])
                self.assertEqual(src.read_text(encoding="utf-8"), "a")
                self.assertFalse((root / "dest" / "a.txt").exists())
            finally:
                manager.close()

    def test_running_job_is_recovered_as_interrupted_after_restart(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-op-recovery-") as raw:
            temp = Path(raw)
            root = temp / "root"
            root.mkdir()
            cfg = config_for(root, temp)
            files = FileService(cfg, None)
            seed = FileOperationManager(cfg, files)
            state_path = seed.state_path
            state_dir = seed.state_dir
            seed.close()
            state_dir.mkdir(parents=True, exist_ok=True)
            state_path.write_text(json.dumps({
                "version": 1,
                "root": str(root),
                "paused": False,
                "jobs": [{
                    "id": "crashed-job",
                    "kind": "copy",
                    "paths": ["a.txt"],
                    "dest": "dest",
                    "conflict": "rename",
                    "state": "running",
                    "created_at": time.time(),
                    "total_items": 1,
                    "completed_items": 0,
                    "results": [],
                    "errors": [],
                    "undo": [],
                }],
                "recycle": [],
            }), encoding="utf-8")

            recovered = FileOperationManager(cfg, files)
            try:
                job = {j["id"]: j for j in recovered.snapshot()["jobs"]}["crashed-job"]
                self.assertEqual(job["state"], "interrupted")
                self.assertTrue(job["recoverable"])
                self.assertIn("stopped", job["error"].lower())
            finally:
                recovered.close()


class FileOperationHttpTests(unittest.TestCase):
    def test_operation_and_recycle_http_contract(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-op-http-") as raw:
            temp = Path(raw)
            root = temp / "root"
            root.mkdir()
            (root / "src.txt").write_text("payload", encoding="utf-8")
            (root / "dest").mkdir()
            app = make_application(config_for(root, temp), plugin=None)
            server = LanternHTTPServer(("127.0.0.1", 0), Handler, app)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_address[1]}"

            def post(path: str, payload: dict) -> tuple[int, dict]:
                req = urllib.request.Request(
                    base + path,
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                try:
                    with urllib.request.urlopen(req, timeout=5) as response:
                        return response.status, json.load(response)
                except urllib.error.HTTPError as exc:
                    try:
                        return exc.code, json.load(exc)
                    finally:
                        exc.close()

            def get(path: str) -> tuple[int, dict]:
                with urllib.request.urlopen(base + path, timeout=5) as response:
                    return response.status, json.load(response)

            try:
                status, started = post("/api/operations/start", {
                    "kind": "copy",
                    "paths": ["src.txt"],
                    "dest": "dest",
                    "conflict": "ask",
                })
                self.assertEqual(status, 202)
                job_id = started["job"]["id"]
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    _status, snapshot = get("/api/operations")
                    job = next(j for j in snapshot["jobs"] if j["id"] == job_id)
                    if job["state"] == "completed":
                        break
                    time.sleep(0.02)
                else:
                    self.fail("copy operation did not complete")
                self.assertEqual((root / "dest" / "src.txt").read_text(encoding="utf-8"), "payload")

                status, undone = post("/api/operations/control", {
                    "id": job_id, "action": "undo",
                })
                self.assertEqual(status, 200)
                self.assertEqual(undone["result"]["state"], "undone")
                self.assertFalse((root / "dest" / "src.txt").exists())

                status, deleted = post("/api/delete", {
                    "paths": ["src.txt"], "permanent": False,
                })
                self.assertEqual(status, 200)
                recycle_id = deleted["recycle"][0]["id"]
                self.assertFalse((root / "src.txt").exists())
                _status, recycle = get("/api/recycle")
                self.assertEqual(recycle["items"][0]["id"], recycle_id)

                status, restored = post("/api/recycle/restore", {
                    "id": recycle_id, "conflict": "rename",
                })
                self.assertEqual(status, 200)
                self.assertEqual(restored["item"]["restored_to"], "src.txt")
                self.assertEqual((root / "src.txt").read_text(encoding="utf-8"), "payload")
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)
                app.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
