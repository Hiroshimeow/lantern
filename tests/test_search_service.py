from __future__ import annotations

import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace

from lantern.config import AppConfig
from lantern.filesystem import FileService


class FileServiceSearchIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="lantern-search-service-")
        self.base = Path(self.temp.name)
        self.root = self.base / "root"
        self.root.mkdir()
        self.config = AppConfig(
            root=self.root,
            port=0,
            host="127.0.0.1",
            title="Search Test",
            cache_dir=self.base / "cache",
            config_path=self.base / "lantern.yaml",
        )
        self.files = FileService(self.config, None)

    def tearDown(self) -> None:
        self.files.close()
        self.temp.cleanup()

    def test_reconcile_serves_unicode_recursive_search_and_visibility(self) -> None:
        docs = self.root / "Docs"
        docs.mkdir()
        decomposed_name = "Cafe\u0301 report.txt"
        target = docs / decomposed_name
        target.write_text("unicode", encoding="utf-8")
        hidden = self.root / ".private"
        hidden.mkdir()
        (hidden / "secret-caf\u00e9.txt").write_text("hidden", encoding="utf-8")
        heavy = self.root / "node_modules" / "pkg"
        heavy.mkdir(parents=True)
        (heavy / "dependency-caf\u00e9.txt").write_text("heavy", encoding="utf-8")

        result = self.files.reconcile_search_index()
        self.assertTrue(result.completed)
        self.assertTrue(self.files.search_index_status()["ready"])
        self.assertTrue(self.files._search_database_path.is_file())

        items, next_offset, has_more, errors, total = self.files.list_entries_page(
            self.root,
            0,
            20,
            "name-asc",
            "CAF\u00c9",
            recursive_depth=None,
            show_hidden=False,
            show_system=False,
        )
        self.assertEqual(errors, 0)
        self.assertFalse(has_more)
        self.assertEqual(total, 1)
        self.assertEqual(next_offset, 1)
        self.assertEqual(items[0]["rel"], f"Docs/{decomposed_name}")
        self.assertEqual(items[0]["searchPathText"], "Docs")

        hidden_items, _, _, _, hidden_total = self.files.list_entries_page(
            self.root,
            0,
            20,
            "name-asc",
            "secret-caf\u00e9",
            recursive_depth=None,
            show_hidden=True,
            show_system=False,
        )
        self.assertEqual(hidden_total, 1)
        self.assertEqual(hidden_items[0]["rel"], ".private/secret-caf\u00e9.txt")

        default_heavy = self.files.search_index.search("dependency-caf\u00e9")
        self.assertEqual(default_heavy.total, 0)
        visible_heavy = self.files.search_index.search(
            "dependency-caf\u00e9", show_hidden=True
        )
        self.assertEqual(visible_heavy.total, 1)

    def test_copy_move_and_remove_update_ready_index_incrementally(self) -> None:
        source = self.root / "source.txt"
        source.write_text("source", encoding="utf-8")
        destination = self.root / "destination"
        destination.mkdir()
        self.files.reconcile_search_index()

        copied_name = "copied-special-\u00df.txt"
        copied = self.files.copy_item(
            source,
            self.root,
            name=copied_name,
            conflict="rename",
        )
        self.assertIsNotNone(copied)
        self.assertEqual(self.files.search_index.search("COPIED-SPECIAL-SS").total, 1)

        moved_name = "moved-special-\u00df.txt"
        moved = self.files.move_item(
            copied,
            destination,
            name=moved_name,
            conflict="rename",
        )
        self.assertIsNotNone(moved)
        self.assertEqual(self.files.search_index.search("copied-special").total, 0)
        moved_page = self.files.search_index.search("MOVED-SPECIAL-SS")
        self.assertEqual(moved_page.total, 1)
        self.assertEqual(
            moved_page.items[0]["logical_path"],
            f"destination/{moved_name}",
        )

        moved.unlink()
        self.files.notify_search_remove(f"destination/{moved_name}")
        self.assertEqual(self.files.search_index.search("moved-special").total, 0)

    def test_background_worker_reconciles_updates_and_stops_cleanly(self) -> None:
        initial = self.root / "initial.txt"
        initial.write_text("initial", encoding="utf-8")
        self.assertTrue(self.files.start_search_index(reconcile_interval_sec=5.0))

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if self.files.search_index_status()["ready"]:
                break
            time.sleep(0.02)
        self.assertTrue(self.files.search_index_status()["ready"])

        created = self.root / "queued-\u66f4\u65b0.txt"
        created.write_text("queued", encoding="utf-8")
        self.files.notify_search_upsert(created)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if self.files.search_index.search("queued-\u66f4\u65b0").total == 1:
                break
            time.sleep(0.02)
        self.assertEqual(self.files.search_index.search("queued-\u66f4\u65b0").total, 1)

        worker = self.files._search_thread
        self.files.close()
        self.assertIsNotNone(worker)
        self.assertFalse(worker.is_alive())
        self.assertFalse(self.files.start_search_index())

    def test_indexed_miss_does_not_fall_back_to_full_filesystem_walk(self) -> None:
        (self.root / "known.txt").write_text("known", encoding="utf-8")
        self.files.reconcile_search_index()

        with patch(
            "lantern.filesystem.os.scandir",
            side_effect=AssertionError("indexed miss must not rescan the tree"),
        ):
            first = self.files.list_entries_page(
                self.root,
                0,
                20,
                "name-asc",
                "definitely-missing",
                recursive_depth=None,
            )
            second = self.files.list_entries_page(
                self.root,
                0,
                20,
                "name-asc",
                "definitely-missing",
                recursive_depth=None,
            )

        self.assertEqual(first, ([], 0, False, 0, 0))
        self.assertEqual(second, first)

    def test_changed_scope_refreshes_once_then_repeated_misses_stay_index_only(self) -> None:
        self.files.reconcile_search_index()
        hidden_dir = self.root / ".git"
        hidden_dir.mkdir()
        target = hidden_dir / "fresh-hidden-needle.txt"
        target.write_text("fresh", encoding="utf-8")
        index = self.files.search_index
        self.assertIsNotNone(index)

        with patch.object(index, "upsert_path", wraps=index.upsert_path) as refresh:
            hidden_off = self.files.list_entries_page(
                self.root,
                0,
                20,
                "name-asc",
                "fresh-hidden-needle",
                recursive_depth=None,
                show_hidden=False,
                show_system=False,
            )
            hidden_on = self.files.list_entries_page(
                self.root,
                0,
                20,
                "name-asc",
                "fresh-hidden-needle",
                recursive_depth=None,
                show_hidden=True,
                show_system=True,
            )
            missing_first = self.files.list_entries_page(
                self.root,
                0,
                20,
                "name-asc",
                "still-missing",
                recursive_depth=None,
            )
            missing_second = self.files.list_entries_page(
                self.root,
                0,
                20,
                "name-asc",
                "still-missing",
                recursive_depth=None,
            )

        self.assertEqual(hidden_off[4], 0)
        self.assertEqual(hidden_on[4], 1)
        self.assertEqual(hidden_on[0][0]["rel"], ".git/fresh-hidden-needle.txt")
        self.assertEqual(missing_first, ([], 0, False, 0, 0))
        self.assertEqual(missing_second, missing_first)
        self.assertEqual(refresh.call_count, 1)

    def test_reconcile_does_not_certify_scope_changed_during_scan(self) -> None:
        service = self.files._search_service
        (self.root / "before.txt").write_text("before", encoding="utf-8")
        with patch.object(
            service,
            "_scope_token",
            side_effect=[(1, 1, 1), (2, 2, 2)],
        ):
            result = service.reconcile()
        self.assertTrue(result.completed)
        self.assertNotIn(str(self.root.resolve()), service._scope_tokens)

        index = service.ensure_index()
        with patch.object(index, "upsert_path", wraps=index.upsert_path) as refresh:
            with patch.object(service, "_scope_token", return_value=(2, 2, 2)):
                self.assertTrue(service.refresh_scope_if_changed(self.root))
        refresh.assert_called_once_with(self.root.resolve())

    def test_incremental_hint_invalidates_containing_scope_token(self) -> None:
        service = self.files._search_service
        self.files.reconcile_search_index()
        root_key = str(self.root.resolve())
        self.assertIn(root_key, service._scope_tokens)

        created = self.root / "hinted.txt"
        created.write_text("hint", encoding="utf-8")
        self.files.notify_search_upsert(created)

        self.assertEqual(self.files.search_index.search("hinted").total, 1)
        self.assertNotIn(root_key, service._scope_tokens)

    def test_changed_scope_refreshes_once_then_repeated_misses_stay_index_only(self) -> None:
        self.files.reconcile_search_index()
        hidden_dir = self.root / ".git"
        hidden_dir.mkdir()
        target = hidden_dir / "fresh-hidden-needle.txt"
        target.write_text("fresh", encoding="utf-8")
        index = self.files.search_index
        self.assertIsNotNone(index)

        with patch.object(index, "upsert_path", wraps=index.upsert_path) as refresh:
            hidden_off = self.files.list_entries_page(
                self.root,
                0,
                20,
                "name-asc",
                "fresh-hidden-needle",
                recursive_depth=None,
                show_hidden=False,
                show_system=False,
            )
            hidden_on = self.files.list_entries_page(
                self.root,
                0,
                20,
                "name-asc",
                "fresh-hidden-needle",
                recursive_depth=None,
                show_hidden=True,
                show_system=True,
            )
            missing_first = self.files.list_entries_page(
                self.root,
                0,
                20,
                "name-asc",
                "still-missing",
                recursive_depth=None,
            )
            missing_second = self.files.list_entries_page(
                self.root,
                0,
                20,
                "name-asc",
                "still-missing",
                recursive_depth=None,
            )

        self.assertEqual(hidden_off[4], 0)
        self.assertEqual(hidden_on[4], 1)
        self.assertEqual(hidden_on[0][0]["rel"], ".git/fresh-hidden-needle.txt")
        self.assertEqual(missing_first, ([], 0, False, 0, 0))
        self.assertEqual(missing_second, missing_first)
        self.assertEqual(refresh.call_count, 1)

    def test_changed_scope_refreshes_once_then_repeated_misses_stay_index_only(self) -> None:
        self.files.reconcile_search_index()
        hidden_dir = self.root / ".git"
        hidden_dir.mkdir()
        target = hidden_dir / "fresh-hidden-needle.txt"
        target.write_text("fresh", encoding="utf-8")
        index = self.files.search_index
        self.assertIsNotNone(index)

        with patch.object(index, "upsert_path", wraps=index.upsert_path) as refresh:
            hidden_off = self.files.list_entries_page(
                self.root,
                0,
                20,
                "name-asc",
                "fresh-hidden-needle",
                recursive_depth=None,
                show_hidden=False,
                show_system=False,
            )
            hidden_on = self.files.list_entries_page(
                self.root,
                0,
                20,
                "name-asc",
                "fresh-hidden-needle",
                recursive_depth=None,
                show_hidden=True,
                show_system=True,
            )
            missing_first = self.files.list_entries_page(
                self.root,
                0,
                20,
                "name-asc",
                "still-missing",
                recursive_depth=None,
            )
            missing_second = self.files.list_entries_page(
                self.root,
                0,
                20,
                "name-asc",
                "still-missing",
                recursive_depth=None,
            )

        self.assertEqual(hidden_off[4], 0)
        self.assertEqual(hidden_on[4], 1)
        self.assertEqual(hidden_on[0][0]["rel"], ".git/fresh-hidden-needle.txt")
        self.assertEqual(missing_first, ([], 0, False, 0, 0))
        self.assertEqual(missing_second, missing_first)
        self.assertEqual(refresh.call_count, 1)

    def test_missed_watcher_event_converges_on_reconciliation(self) -> None:
        self.files.reconcile_search_index()
        external = self.root / "missed-event.txt"
        external.write_text("created outside Lantern", encoding="utf-8")
        self.assertEqual(self.files.search_index.search("missed-event").total, 0)

        created = self.files.reconcile_search_index()
        self.assertTrue(created.completed)
        self.assertEqual(self.files.search_index.search("missed-event").total, 1)

        external.unlink()
        self.assertEqual(self.files.search_index.search("missed-event").total, 1)
        removed = self.files.reconcile_search_index()
        self.assertTrue(removed.completed)
        self.assertEqual(self.files.search_index.search("missed-event").total, 0)

    def test_search_remains_safe_during_copy_and_move_updates(self) -> None:
        source = self.root / "concurrent-source.txt"
        source.write_text("payload", encoding="utf-8")
        destination = self.root / "target"
        destination.mkdir()
        self.files.reconcile_search_index()
        stop = threading.Event()
        failures: list[BaseException] = []

        def query_loop() -> None:
            while not stop.is_set():
                try:
                    self.files.search_index.search("concurrent")
                    self.files.search_index.search("moved-concurrent")
                except BaseException as exc:
                    failures.append(exc)
                    stop.set()

        worker = threading.Thread(target=query_loop, daemon=True)
        worker.start()
        try:
            copied = self.files.copy_item(
                source,
                self.root,
                name="concurrent-copy.txt",
                conflict="rename",
            )
            self.assertIsNotNone(copied)
            moved = self.files.move_item(
                copied,
                destination,
                name="moved-concurrent.txt",
                conflict="rename",
            )
            self.assertIsNotNone(moved)
        finally:
            stop.set()
            worker.join(timeout=3.0)
        self.assertFalse(worker.is_alive())
        self.assertEqual(failures, [])
        self.assertEqual(self.files.search_index.search("concurrent-copy").total, 0)
        self.assertEqual(self.files.search_index.search("moved-concurrent").total, 1)

    def test_minimal_legacy_config_constructs_without_cache_fields(self) -> None:
        files = FileService(
            SimpleNamespace(root=self.root, show_hidden=False, show_system=False),
            None,
        )
        try:
            self.assertTrue(str(files._search_database_path).endswith("metadata.sqlite3"))
            self.assertFalse(files.search_index_status()["ready"])
        finally:
            files.close()


if __name__ == "__main__":
    unittest.main()
