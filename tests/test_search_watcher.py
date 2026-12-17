"""Cross-platform watcher event normalization for the search index."""
from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path

from lantern.search.watcher import SearchIndexWatcher


class SearchIndexWatcherTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="lantern-search-watcher-")
        self.base = Path(self.temp.name)
        self.root = self.base / "root"
        self.root.mkdir()
        self.excluded = self.root / ".cache"
        self.excluded.mkdir()
        self.upserts: list[Path] = []
        self.removes: list[str] = []
        self.moves: list[tuple[str, Path]] = []
        self.watcher = SearchIndexWatcher(
            self.root,
            on_upsert=self.upserts.append,
            on_remove=self.removes.append,
            on_move=lambda old, new: self.moves.append((old, new)),
            excluded_roots=(self.excluded,),
            debounce_seconds=0.01,
        )

    def tearDown(self) -> None:
        self.watcher.stop()
        self.temp.cleanup()

    def test_create_and_modify_coalesce_to_one_upsert(self) -> None:
        target = self.root / "Docs" / "Caf\u00e9 report.txt"
        target.parent.mkdir()
        target.write_text("content", encoding="utf-8")

        self.watcher.record_created(target)
        self.watcher.record_modified(target)
        self.watcher.record_modified(target)
        self.watcher.flush()

        self.assertEqual(self.upserts, [target.resolve(strict=False)])
        self.assertEqual(self.removes, [])
        self.assertEqual(self.moves, [])

    def test_delete_uses_logical_path_after_target_disappears(self) -> None:
        target = self.root / "nested" / "gone.txt"
        target.parent.mkdir()
        target.write_text("gone", encoding="utf-8")
        target.unlink()

        self.watcher.record_deleted(target)
        self.watcher.flush()

        self.assertEqual(self.removes, ["nested/gone.txt"])

    def test_move_normalizes_cross_boundary_changes(self) -> None:
        source = self.root / "old" / "file.txt"
        destination = self.root / "new" / "renamed.txt"
        destination.parent.mkdir()
        destination.write_text("moved", encoding="utf-8")

        self.watcher.record_moved(source, destination)
        self.watcher.record_moved(destination, self.excluded / "ignored.txt")
        restored = self.root / "restored.txt"
        restored.write_text("restored", encoding="utf-8")
        self.watcher.record_moved(self.excluded / "ignored.txt", restored)
        self.watcher.flush()

        self.assertEqual(
            self.moves,
            [("old/file.txt", destination.resolve(strict=False))],
        )
        self.assertIn("new/renamed.txt", self.removes)
        self.assertIn(restored.resolve(strict=False), self.upserts)

    def test_outside_excluded_and_internal_staging_paths_are_ignored(self) -> None:
        outside = self.base / "outside.txt"
        outside.write_text("outside", encoding="utf-8")
        internal = self.root / ".lantern-uploading-123"
        internal.write_text("partial", encoding="utf-8")
        excluded = self.excluded / "metadata.sqlite3"
        excluded.write_text("db", encoding="utf-8")

        self.watcher.record_created(outside)
        self.watcher.record_created(internal)
        self.watcher.record_created(excluded)
        self.watcher.flush()

        self.assertEqual(self.upserts, [])
        self.assertEqual(self.removes, [])
        self.assertEqual(self.moves, [])

    def test_live_observer_converges_create_rename_delete_state(self) -> None:
        state: set[str] = set()
        lock = threading.Lock()

        def logical(path: Path) -> str:
            return path.resolve(strict=False).relative_to(self.root).as_posix()

        def upsert(path: Path) -> None:
            if path.exists():
                with lock:
                    state.add(logical(path))

        def remove(path: str) -> None:
            with lock:
                state.discard(path)

        def move(old: str, new: Path) -> None:
            with lock:
                state.discard(old)
                if new.exists():
                    state.add(logical(new))

        watcher = SearchIndexWatcher(
            self.root,
            on_upsert=upsert,
            on_remove=remove,
            on_move=move,
            excluded_roots=(self.excluded,),
            debounce_seconds=0.03,
        )
        if not watcher.start():
            self.skipTest("watchdog observer unavailable")

        def wait_for(predicate) -> bool:
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                with lock:
                    if predicate(set(state)):
                        return True
                time.sleep(0.02)
            return False

        try:
            original = self.root / "external-create.txt"
            original.write_text("one", encoding="utf-8")
            self.assertTrue(wait_for(lambda current: "external-create.txt" in current))

            renamed = self.root / "external-renamed.txt"
            original.rename(renamed)
            self.assertTrue(
                wait_for(
                    lambda current: "external-create.txt" not in current
                    and "external-renamed.txt" in current
                )
            )

            renamed.unlink()
            self.assertTrue(wait_for(lambda current: "external-renamed.txt" not in current))
        finally:
            watcher.stop()


if __name__ == "__main__":
    unittest.main()
