from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path

from lantern.files.operations import (
    CopyOperationExecutor,
    MoveOperationExecutor,
    OperationCommand,
    OperationManager,
    OperationRepository,
    OperationState,
)
from lantern.files.path_policy import PathPolicy


_TERMINAL = {
    OperationState.CANCELLED.value,
    OperationState.COMPLETED.value,
    OperationState.FAILED.value,
    OperationState.INTERRUPTED.value,
    OperationState.WAITING_CONFLICT.value,
}


class _ControlledExecutor:
    def __init__(self) -> None:
        self.started: list[str] = []
        self.release = threading.Event()
        self.fail_once = False
        self._failed = False

    def recover(self, _record) -> None:
        return

    def execute(self, record, context):
        self.started.append(record.id)
        context.set_totals(items_total=1, bytes_total=1)
        while not self.release.wait(0.01):
            context.checkpoint()
        context.checkpoint()
        if self.fail_once and not self._failed:
            self._failed = True
            raise OSError("injected copy failure")
        context.advance(items=1, bytes_count=1, current_item="item")
        context.record_completed("item", "item-copy")
        return {"copied": ["item-copy"], "skipped": []}


class _FinalizingExecutor(_ControlledExecutor):
    def __init__(self) -> None:
        super().__init__()
        self.finalize_failures: set[str] = set()
        self.finalize_attempts: list[str] = []

    def finalize(self, record) -> None:
        self.finalize_attempts.append(record.id)
        if record.id in self.finalize_failures:
            raise OSError("injected finalization failure")


class OperationQueueTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="lantern-operation-queue-")
        self.base = Path(self.temp.name)
        self.root = self.base / "root"
        self.root.mkdir()
        self.db = self.base / "operations.sqlite3"
        self.managers: list[OperationManager] = []
        self.repositories: list[OperationRepository] = []

    def tearDown(self) -> None:
        for manager in reversed(self.managers):
            manager.close()
        for repository in reversed(self.repositories):
            repository.close()
        self.temp.cleanup()

    def repository(self, *, max_history: int = 100) -> OperationRepository:
        repository = OperationRepository(self.db, max_history=max_history)
        self.repositories.append(repository)
        return repository

    def manager(
        self,
        repository: OperationRepository,
        executor,
        *,
        workers: int = 1,
        kind: str = "copy",
    ) -> OperationManager:
        manager = OperationManager(
            repository,
            executors={kind: executor},
            workers=workers,
        )
        self.managers.append(manager)
        return manager

    @staticmethod
    def wait_state(
        manager: OperationManager,
        operation_id: str,
        expected: set[str],
        *,
        timeout: float = 5.0,
    ):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            record = manager.get(operation_id)
            if record.state in expected:
                return record
            time.sleep(0.01)
        record = manager.get(operation_id)
        raise AssertionError(
            f"operation {operation_id} remained {record.state}; expected {expected}"
        )

    def test_fifo_queue_order_and_progress_are_persistent(self) -> None:
        repository = self.repository()
        executor = _ControlledExecutor()
        manager = self.manager(repository, executor)
        first = manager.submit(
            OperationCommand.copy(["first.txt"], "dest", conflict="rename")
        )
        second = manager.submit(
            OperationCommand.copy(["second.txt"], "dest", conflict="rename")
        )
        manager.start()

        deadline = time.monotonic() + 2
        while not executor.started and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(executor.started, [first.id])
        self.assertEqual(manager.get(second.id).state, OperationState.QUEUED.value)

        executor.release.set()
        first_done = self.wait_state(
            manager, first.id, {OperationState.COMPLETED.value}
        )
        second_done = self.wait_state(
            manager, second.id, {OperationState.COMPLETED.value}
        )
        self.assertEqual(executor.started, [first.id, second.id])
        self.assertEqual(first_done.progress.items_done, 1)
        self.assertEqual(first_done.progress.bytes_done, 1)
        self.assertEqual(second_done.result["copied"], ["item-copy"])

        reopened = OperationRepository(self.db)
        try:
            self.assertEqual(
                reopened.get(first.id).state,
                OperationState.COMPLETED.value,
            )
        finally:
            reopened.close()

    def test_running_operation_can_pause_resume_and_cancel_at_checkpoint(self) -> None:
        repository = self.repository()
        source = self.root / "large.bin"
        source.write_bytes(b"x" * (256 * 1024))
        destination = self.root / "dest"
        destination.mkdir()
        first_chunk = threading.Event()
        release_chunk = threading.Event()

        def chunk_hook(_path: Path, _bytes_done: int) -> None:
            if not first_chunk.is_set():
                first_chunk.set()
                release_chunk.wait(3)

        executor = CopyOperationExecutor(
            self.root,
            PathPolicy(self.root),
            chunk_size=1024,
            chunk_hook=chunk_hook,
        )
        manager = self.manager(repository, executor)
        operation = manager.submit(
            OperationCommand.copy([source.name], destination.name, conflict="ask")
        )
        manager.start()
        self.assertTrue(first_chunk.wait(2))
        manager.pause(operation.id)
        release_chunk.set()
        paused = self.wait_state(manager, operation.id, {OperationState.PAUSED.value})
        self.assertGreater(paused.progress.bytes_done, 0)
        self.assertFalse((destination / source.name).exists())

        manager.resume(operation.id)
        completed = self.wait_state(
            manager, operation.id, {OperationState.COMPLETED.value}
        )
        self.assertEqual(completed.progress.bytes_done, source.stat().st_size)
        self.assertEqual((destination / source.name).read_bytes(), source.read_bytes())

        cancel_source = self.root / "cancel.bin"
        cancel_source.write_bytes(b"y" * (256 * 1024))
        cancel_started = threading.Event()
        cancel_release = threading.Event()

        def cancel_hook(path: Path, _bytes_done: int) -> None:
            if path.name == cancel_source.name and not cancel_started.is_set():
                cancel_started.set()
                cancel_release.wait(3)

        executor.chunk_hook = cancel_hook
        cancelled_operation = manager.submit(
            OperationCommand.copy(
                [cancel_source.name],
                destination.name,
                conflict="ask",
            )
        )
        self.assertTrue(cancel_started.wait(2))
        manager.cancel(cancelled_operation.id)
        cancel_release.set()
        cancelled = self.wait_state(
            manager,
            cancelled_operation.id,
            {OperationState.CANCELLED.value},
        )
        self.assertEqual(cancelled.state, OperationState.CANCELLED.value)
        self.assertFalse((destination / cancel_source.name).exists())
        self.assertFalse(
            any(entry.name.startswith(".lantern-op-") for entry in destination.iterdir())
        )

    def test_conflict_waits_before_publication_then_resolves_overwrite(self) -> None:
        repository = self.repository()
        source = self.root / "report.txt"
        source.write_text("new", encoding="utf-8")
        destination = self.root / "dest"
        destination.mkdir()
        existing = destination / source.name
        existing.write_text("old", encoding="utf-8")
        manager = self.manager(
            repository,
            CopyOperationExecutor(self.root, PathPolicy(self.root)),
        )
        operation = manager.submit(
            OperationCommand.copy([source.name], destination.name, conflict="ask")
        )
        manager.start()

        waiting = self.wait_state(
            manager,
            operation.id,
            {OperationState.WAITING_CONFLICT.value},
        )
        self.assertEqual(existing.read_text(encoding="utf-8"), "old")
        self.assertEqual(waiting.conflict["target"], "dest/report.txt")

        manager.resolve_conflict(operation.id, "overwrite")
        completed = self.wait_state(
            manager,
            operation.id,
            {OperationState.COMPLETED.value},
        )
        self.assertEqual(existing.read_text(encoding="utf-8"), "new")
        self.assertEqual(completed.result["copied"], ["dest/report.txt"])
        self.assertFalse(
            any(entry.name.startswith(".lantern-op-") for entry in destination.iterdir())
        )

    def test_failed_operation_retries_with_same_persistent_id(self) -> None:
        repository = self.repository()
        executor = _ControlledExecutor()
        executor.fail_once = True
        executor.release.set()
        manager = self.manager(repository, executor)
        operation = manager.submit(
            OperationCommand.copy(["source"], "dest", conflict="rename")
        )
        manager.start()

        failed = self.wait_state(
            manager, operation.id, {OperationState.FAILED.value}
        )
        self.assertIn("injected copy failure", failed.error)
        retried = manager.retry(operation.id)
        self.assertEqual(retried.id, operation.id)
        self.assertEqual(retried.retry_count, 1)
        completed = self.wait_state(
            manager,
            operation.id,
            {OperationState.COMPLETED.value},
        )
        self.assertEqual(completed.id, operation.id)
        self.assertEqual(executor.started, [operation.id, operation.id])

    def test_restart_marks_running_interrupted_and_explicit_retry_resumes(self) -> None:
        repository = self.repository()
        operation = repository.create(
            OperationCommand.copy(["source"], "dest", conflict="rename")
        )
        claimed = repository.claim_next()
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed.id, operation.id)
        repository.close()
        self.repositories.remove(repository)

        reopened = self.repository()
        interrupted = reopened.get(operation.id)
        self.assertEqual(interrupted.state, OperationState.INTERRUPTED.value)
        self.assertIn("interrupted", interrupted.error.lower())

        executor = _ControlledExecutor()
        executor.release.set()
        manager = self.manager(reopened, executor)
        manager.start()
        manager.retry(operation.id)
        completed = self.wait_state(
            manager,
            operation.id,
            {OperationState.COMPLETED.value},
        )
        self.assertEqual(completed.retry_count, 1)

    def test_unicode_special_paths_are_copied_losslessly(self) -> None:
        repository = self.repository()
        source = self.root / "\u0110\u1eb7c bi\u1ec7t \u65e5\u672c #[%] \U0001f4dd.txt"
        payload = "n\u1ed9i dung\n\u65e5\u672c\u8a9e\nemoji: \U0001f4dd".encode("utf-8")
        source.write_bytes(payload)
        destination = self.root / "\u0110\u00edch_\u65e5\u672c"
        destination.mkdir()
        manager = self.manager(
            repository,
            CopyOperationExecutor(self.root, PathPolicy(self.root)),
        )
        operation = manager.submit(
            OperationCommand.copy(
                [source.name],
                destination.name,
                conflict="rename",
            )
        )
        manager.start()

        completed = self.wait_state(
            manager,
            operation.id,
            {OperationState.COMPLETED.value},
        )
        copied = destination / source.name
        self.assertEqual(copied.read_bytes(), payload)
        self.assertEqual(
            completed.result["copied"],
            [f"{destination.name}/{source.name}"],
        )

    def test_recovery_manifest_restores_backup_and_removes_staging(self) -> None:
        repository = self.repository()
        source = self.root / "report.txt"
        source.write_text("source", encoding="utf-8")
        destination = self.root / "dest"
        destination.mkdir()
        operation = repository.create(
            OperationCommand.copy([source.name], destination.name, conflict="overwrite")
        )
        executor = CopyOperationExecutor(self.root, PathPolicy(self.root))
        target = destination / source.name
        backup = destination / f".lantern-op-{operation.id}-0-backup-test"
        stage = destination / f".lantern-op-{operation.id}-0-stage-test"
        backup.write_text("previous", encoding="utf-8")
        stage.write_text("replacement", encoding="utf-8")
        manifest = executor._manifest_path(destination, operation.id)
        executor._write_manifest(
            manifest,
            {
                "phase": "backed_up",
                "entries": [
                    {
                        "target": str(target),
                        "stage": str(stage),
                        "backup": str(backup),
                    }
                ],
            },
        )

        executor.recover(operation)

        self.assertEqual(target.read_text(encoding="utf-8"), "previous")
        self.assertFalse(backup.exists())
        self.assertFalse(stage.exists())
        self.assertFalse(manifest.exists())


    def test_unicode_move_removes_source_and_notifies_after_completion(self) -> None:
        repository = self.repository()
        source = self.root / "\u0110\u1eb7c bi\u1ec7t \u65e5\u672c \U0001f4e6.txt"
        payload = "move-safe\n\u65e5\u672c\u8a9e\n\U0001f4e6".encode("utf-8")
        source.write_bytes(payload)
        destination = self.root / "\u0110\u00edch \u65e5\u672c"
        destination.mkdir()
        notifications: list[tuple[str, Path]] = []
        executor = MoveOperationExecutor(
            self.root,
            PathPolicy(self.root),
            moved_callback=lambda old, new: notifications.append((old, new)),
        )
        manager = self.manager(repository, executor, kind="move")
        operation = manager.submit(
            OperationCommand.move(
                [source.name],
                destination.name,
                conflict="rename",
            )
        )
        manager.start()

        completed = self.wait_state(
            manager,
            operation.id,
            {OperationState.COMPLETED.value},
        )
        target = destination / source.name
        self.assertFalse(source.exists())
        self.assertEqual(target.read_bytes(), payload)
        self.assertEqual(
            completed.result,
            {"moved": [f"{destination.name}/{source.name}"], "skipped": []},
        )
        deadline = time.monotonic() + 2
        while not notifications and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(notifications, [(source.name, target)])
        self.assertFalse(
            any(entry.name.startswith(".lantern-op-") for entry in destination.iterdir())
        )

    def test_move_conflict_waits_without_mutation_then_overwrites(self) -> None:
        repository = self.repository()
        source = self.root / "report.txt"
        source.write_text("new", encoding="utf-8")
        destination = self.root / "dest"
        destination.mkdir()
        target = destination / source.name
        target.write_text("old", encoding="utf-8")
        manager = self.manager(
            repository,
            MoveOperationExecutor(self.root, PathPolicy(self.root)),
            kind="move",
        )
        operation = manager.submit(
            OperationCommand.move([source.name], destination.name, conflict="ask")
        )
        manager.start()

        waiting = self.wait_state(
            manager,
            operation.id,
            {OperationState.WAITING_CONFLICT.value},
        )
        self.assertEqual(waiting.conflict["target"], "dest/report.txt")
        self.assertEqual(source.read_text(encoding="utf-8"), "new")
        self.assertEqual(target.read_text(encoding="utf-8"), "old")
        self.assertFalse(
            any(entry.name.startswith(".lantern-op-") for entry in destination.iterdir())
        )

        manager.resolve_conflict(operation.id, "overwrite")
        completed = self.wait_state(
            manager,
            operation.id,
            {OperationState.COMPLETED.value},
        )
        self.assertFalse(source.exists())
        self.assertEqual(target.read_text(encoding="utf-8"), "new")
        self.assertEqual(completed.result["moved"], ["dest/report.txt"])
        cleanup_deadline = time.monotonic() + 2
        while (
            any(entry.name.startswith(".lantern-op-") for entry in destination.iterdir())
            and time.monotonic() < cleanup_deadline
        ):
            time.sleep(0.01)
        self.assertFalse(
            any(entry.name.startswith(".lantern-op-") for entry in destination.iterdir())
        )

    def _assert_same_path_overwrite_is_harmless(self, kind: str) -> None:
        # REG-OP-SAMEPATH: an already stored "Overwrite" on source == target (a move into
        # the folder the item lives in) must fail before any byte is staged, not delete it.
        folder = self.root / "keep"
        folder.mkdir()
        source = folder / "zip-review-vi.txt"
        source.write_text("precious", encoding="utf-8")
        policy = PathPolicy(self.root)
        executor = (
            MoveOperationExecutor(self.root, policy)
            if kind == "move" else CopyOperationExecutor(self.root, policy)
        )
        manager = self.manager(self.repository(), executor, kind=kind)
        build = OperationCommand.move if kind == "move" else OperationCommand.copy
        operation = manager.submit(build(["keep/" + source.name], "keep", conflict="overwrite"))
        manager.start()
        done = self.wait_state(manager, operation.id, {OperationState.FAILED.value})
        self.assertIn("same", done.error.lower())
        self.assertEqual(source.read_text(encoding="utf-8"), "precious")
        self.assertEqual([entry.name for entry in folder.iterdir()], [source.name])

    def test_move_overwrite_never_deletes_a_source_that_is_its_own_target(self) -> None:
        self._assert_same_path_overwrite_is_harmless("move")

    def test_copy_overwrite_never_deletes_a_source_that_is_its_own_target(self) -> None:
        self._assert_same_path_overwrite_is_harmless("copy")

    def test_cancelled_move_rolls_back_stage_and_preserves_source(self) -> None:
        repository = self.repository()
        source = self.root / "large-move.bin"
        payload = b"m" * (256 * 1024)
        source.write_bytes(payload)
        destination = self.root / "dest"
        destination.mkdir()
        first_chunk = threading.Event()
        release_chunk = threading.Event()

        def chunk_hook(path: Path, _bytes_done: int) -> None:
            if path.name == source.name and not first_chunk.is_set():
                first_chunk.set()
                release_chunk.wait(3)

        executor = MoveOperationExecutor(
            self.root,
            PathPolicy(self.root),
            chunk_size=1024,
            chunk_hook=chunk_hook,
        )
        manager = self.manager(repository, executor, kind="move")
        operation = manager.submit(
            OperationCommand.move([source.name], destination.name, conflict="rename")
        )
        manager.start()
        self.assertTrue(first_chunk.wait(2))
        manager.cancel(operation.id)
        release_chunk.set()

        cancelled = self.wait_state(
            manager,
            operation.id,
            {OperationState.CANCELLED.value},
        )
        self.assertEqual(cancelled.state, OperationState.CANCELLED.value)
        self.assertEqual(source.read_bytes(), payload)
        self.assertFalse((destination / source.name).exists())
        self.assertFalse(
            any(entry.name.startswith(".lantern-op-") for entry in destination.iterdir())
        )

    def test_retry_after_restart_completes_committed_move_manifest(self) -> None:
        repository = self.repository()
        source = self.root / "restart-report.txt"
        destination = self.root / "dest"
        destination.mkdir()
        target = destination / source.name
        target.write_text("moved", encoding="utf-8")
        operation = repository.create(
            OperationCommand.move([source.name], destination.name, conflict="overwrite")
        )
        claimed = repository.claim_next()
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed.id, operation.id)

        executor = MoveOperationExecutor(self.root, PathPolicy(self.root))
        stage = destination / f".lantern-op-{operation.id}-0-move-stage-test"
        backup = destination / f".lantern-op-{operation.id}-move-backup-test"
        backup.write_text("previous", encoding="utf-8")
        manifest = executor._manifest_path(destination, operation.id)
        executor._write_manifest(
            manifest,
            {
                "version": 1,
                "kind": "move",
                "operationId": operation.id,
                "entries": [
                    {
                        "source": str(source),
                        "sourceLogical": source.name,
                        "target": str(target),
                        "targetLogical": "dest/restart-report.txt",
                        "stage": str(stage),
                        "backup": str(backup),
                        "state": "committed",
                    }
                ],
                "result": {"moved": ["dest/restart-report.txt"], "skipped": []},
            },
        )
        repository.close()
        self.repositories.remove(repository)

        reopened = self.repository()
        self.assertEqual(
            reopened.get(operation.id).state,
            OperationState.INTERRUPTED.value,
        )
        notifications: list[tuple[str, Path]] = []
        recovered_executor = MoveOperationExecutor(
            self.root,
            PathPolicy(self.root),
            moved_callback=lambda old, new: notifications.append((old, new)),
        )
        manager = self.manager(reopened, recovered_executor, kind="move")
        manager.start()
        manager.retry(operation.id)
        completed = self.wait_state(
            manager,
            operation.id,
            {OperationState.COMPLETED.value},
        )

        self.assertEqual(
            completed.result,
            {"moved": ["dest/restart-report.txt"], "skipped": []},
        )
        self.assertEqual(target.read_text(encoding="utf-8"), "moved")
        deadline = time.monotonic() + 2
        while manifest.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertFalse(manifest.exists())
        self.assertFalse(backup.exists())
        self.assertEqual(notifications, [(source.name, target)])

    def test_move_recovery_rolls_back_published_target_and_backup(self) -> None:
        repository = self.repository()
        source = self.root / "report.txt"
        destination = self.root / "dest"
        destination.mkdir()
        target = destination / source.name
        target.write_text("new", encoding="utf-8")
        operation = repository.create(
            OperationCommand.move([source.name], destination.name, conflict="overwrite")
        )
        executor = MoveOperationExecutor(self.root, PathPolicy(self.root))
        stage = destination / f".lantern-op-{operation.id}-0-move-stage-test"
        backup = destination / f".lantern-op-{operation.id}-move-backup-test"
        backup.write_text("old", encoding="utf-8")
        manifest = executor._manifest_path(destination, operation.id)
        executor._write_manifest(
            manifest,
            {
                "version": 1,
                "kind": "move",
                "operationId": operation.id,
                "entries": [
                    {
                        "source": str(source),
                        "sourceLogical": source.name,
                        "target": str(target),
                        "targetLogical": "dest/report.txt",
                        "stage": str(stage),
                        "backup": str(backup),
                        "state": "published",
                    }
                ],
                "result": {"moved": [], "skipped": []},
            },
        )

        recovered = executor.recover(operation)

        self.assertIsNone(recovered)
        self.assertEqual(source.read_text(encoding="utf-8"), "new")
        self.assertEqual(target.read_text(encoding="utf-8"), "old")
        self.assertFalse(backup.exists())
        self.assertFalse(manifest.exists())
        self.assertFalse(
            any(entry.name.startswith(".lantern-op-") for entry in destination.iterdir())
        )

    def test_failed_finalization_record_survives_history_pruning_and_retries(self) -> None:
        repository = self.repository(max_history=1)
        executor = _FinalizingExecutor()
        executor.release.set()
        manager = self.manager(repository, executor)

        first = manager.submit(
            OperationCommand.copy(["first.txt"], "dest", conflict="rename")
        )
        executor.finalize_failures.add(first.id)
        manager.start()
        self.wait_state(manager, first.id, {OperationState.COMPLETED.value})

        second = manager.submit(
            OperationCommand.copy(["second.txt"], "dest", conflict="rename")
        )
        self.wait_state(manager, second.id, {OperationState.COMPLETED.value})

        # A later completion must not prune the durable recovery record while
        # its cleanup/callback finalization is still failing.
        self.assertEqual(repository.get(first.id).state, OperationState.COMPLETED.value)
        self.assertEqual(executor.finalize_attempts.count(first.id), 1)

        executor.finalize_failures.clear()
        manager._finalize_completed_records()
        self.assertEqual(executor.finalize_attempts.count(first.id), 2)
        with self.assertRaises(KeyError):
            repository.get(first.id)
        self.assertEqual(repository.get(second.id).state, OperationState.COMPLETED.value)

    def test_terminal_history_is_bounded(self) -> None:
        repository = self.repository(max_history=2)
        ids: list[str] = []
        for index in range(4):
            record = repository.create(
                OperationCommand.copy(
                    [f"source-{index}"],
                    "dest",
                    conflict="rename",
                )
            )
            ids.append(record.id)
            claimed = repository.claim_next()
            self.assertEqual(claimed.id, record.id)
            repository.complete(record.id, {"copied": [], "skipped": []})
        repository.prune_history()

        remaining = [record.id for record in repository.list(limit=20)]
        self.assertEqual(remaining, ids[-2:][::-1])


if __name__ == "__main__":
    unittest.main()
