from __future__ import annotations

import os
import sqlite3
import tempfile
import threading
import time
import unicodedata
import unittest
from pathlib import Path

from lantern.search.index import SQLiteMetadataIndex, normalize_search_text


class SQLiteMetadataIndexTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="lantern-search-index-")
        self.base = Path(self.tmp.name)
        self.root = self.base / "root"
        self.root.mkdir()
        self.db = self.base / "cache" / "search.sqlite3"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _index(self, **kwargs) -> SQLiteMetadataIndex:
        return SQLiteMetadataIndex(self.root, self.db, **kwargs)

    def test_normalization_uses_nfc_and_casefold_without_changing_identity(self) -> None:
        decomposed = "Cafe\u0301 Report.TXT"
        (self.root / decomposed).write_text("hello", encoding="utf-8")
        index = self._index()
        try:
            result = index.reconcile()
            self.assertTrue(result.completed)
            page = index.search("CAF\u00c9 report")
            self.assertEqual(page.total, 1)
            self.assertEqual(page.items[0]["logical_path"], decomposed)
            self.assertEqual(normalize_search_text(decomposed), unicodedata.normalize("NFC", decomposed).casefold())
        finally:
            index.close()

    def test_scope_depth_pagination_and_sorting(self) -> None:
        (self.root / "A" / "B").mkdir(parents=True)
        (self.root / "A" / "alpha.txt").write_text("a", encoding="utf-8")
        (self.root / "A" / "B" / "beta.txt").write_text("bb", encoding="utf-8")
        (self.root / "root.txt").write_text("root", encoding="utf-8")
        index = self._index()
        try:
            index.reconcile()
            current = index.search("", scope_path="A", scope="current")
            self.assertEqual({item["name"] for item in current.items}, {"B", "alpha.txt"})
            shallow = index.search("", scope_path="A", scope="subtree", recursive_depth=0)
            self.assertEqual({item["name"] for item in shallow.items}, {"B", "alpha.txt"})
            deep = index.search("", scope_path="A", scope="subtree", recursive_depth=None)
            self.assertIn("A/B/beta.txt", {item["logical_path"] for item in deep.items})
            first = index.search("", scope="root", limit=2, sort_mode="name-asc")
            second = index.search("", scope="root", offset=2, limit=2, sort_mode="name-asc")
            self.assertEqual(first.total, 5)
            self.assertEqual(len(first.items), 2)
            self.assertTrue(first.has_more)
            self.assertEqual(second.offset, 2)
            self.assertFalse({x["logical_path"] for x in first.items} & {x["logical_path"] for x in second.items})
        finally:
            index.close()

    def test_filters_extension_type_size_mtime_and_prefix(self) -> None:
        (self.root / "Docs").mkdir()
        small = self.root / "Docs" / "small.TXT"
        large = self.root / "Docs" / "large.bin"
        small.write_text("abc", encoding="utf-8")
        large.write_bytes(b"x" * 32)
        old_ns = time.time_ns() - 10_000_000_000
        os.utime(small, ns=(old_ns, old_ns))
        index = self._index()
        try:
            index.reconcile()
            txt = index.search("", extension="txt")
            self.assertEqual([item["name"] for item in txt.items], ["small.TXT"])
            folders = index.search("", file_type="folder")
            self.assertEqual([item["name"] for item in folders.items], ["Docs"])
            sized = index.search("", file_type="file", min_size=10, max_size=100)
            self.assertEqual([item["name"] for item in sized.items], ["large.bin"])
            newer = index.search("", modified_after_ns=old_ns + 1)
            self.assertIn("large.bin", {item["name"] for item in newer.items})
            prefixed = index.search("", path_prefix="Docs/")
            self.assertEqual({item["name"] for item in prefixed.items}, {"small.TXT", "large.bin"})
        finally:
            index.close()

    def test_incremental_create_rename_move_and_delete(self) -> None:
        (self.root / "one").mkdir()
        (self.root / "two").mkdir()
        index = self._index()
        try:
            index.reconcile()
            created = self.root / "one" / "created.txt"
            created.write_text("created", encoding="utf-8")
            index.upsert_path(created)
            self.assertEqual(index.search("created").total, 1)

            moved = self.root / "two" / "renamed.txt"
            created.rename(moved)
            index.move_path(created, moved)
            self.assertEqual(index.search("created").total, 0)
            self.assertEqual(index.search("renamed").items[0]["logical_path"], "two/renamed.txt")

            moved.unlink()
            index.remove_path(moved)
            self.assertEqual(index.search("renamed").total, 0)
        finally:
            index.close()

    def test_directory_move_updates_descendants(self) -> None:
        source = self.root / "old" / "nested"
        source.mkdir(parents=True)
        (source / "needle.txt").write_text("x", encoding="utf-8")
        index = self._index()
        try:
            index.reconcile()
            old_root = self.root / "old"
            new_root = self.root / "new"
            old_root.rename(new_root)
            index.move_path(old_root, new_root)
            page = index.search("needle")
            self.assertEqual(page.total, 1)
            self.assertEqual(page.items[0]["logical_path"], "new/nested/needle.txt")
        finally:
            index.close()

    def test_cancelled_reconciliation_does_not_prune_previous_generation(self) -> None:
        stale = self.root / "stale.txt"
        stale.write_text("x", encoding="utf-8")
        index = self._index()
        try:
            index.reconcile()
            stale.unlink()
            cancel = threading.Event()
            cancel.set()
            result = index.reconcile(cancel_event=cancel)
            self.assertTrue(result.cancelled)
            self.assertFalse(result.completed)
            self.assertEqual(index.search("stale").total, 1)
        finally:
            index.close()

    def test_hidden_system_heavy_and_literal_wildcard_filters(self) -> None:
        (self.root / ".private").mkdir()
        (self.root / ".private" / "secret.txt").write_text("s", encoding="utf-8")
        (self.root / "node_modules" / "pkg").mkdir(parents=True)
        (self.root / "node_modules" / "pkg" / "needle.txt").write_text("n", encoding="utf-8")
        (self.root / "$RECYCLE.BIN").mkdir()
        (self.root / "$RECYCLE.BIN" / "trash.txt").write_text("t", encoding="utf-8")
        (self.root / "100%_literal.txt").write_text("p", encoding="utf-8")
        index = self._index()
        try:
            index.reconcile()
            self.assertEqual(index.search("secret").total, 0)
            self.assertEqual(index.search("needle").total, 0)
            self.assertEqual(index.search("trash").total, 0)
            self.assertEqual(index.search("secret", show_hidden=True).total, 1)
            self.assertEqual(index.search("needle", show_hidden=True).total, 1)
            self.assertEqual(index.search("trash", show_system=True).total, 1)
            self.assertEqual(index.search("100%_literal").total, 1)
        finally:
            index.close()

    def test_persistence_reopens_without_recrawl(self) -> None:
        (self.root / "persisted.txt").write_text("p", encoding="utf-8")
        first = self._index()
        first.reconcile()
        first.close()

        second = self._index()
        try:
            self.assertTrue(second.ready)
            self.assertEqual(second.search("persisted").total, 1)
        finally:
            second.close()

    def test_corruption_is_quarantined_and_rebuilt(self) -> None:
        self.db.parent.mkdir(parents=True)
        self.db.write_bytes(b"not a sqlite database")
        (self.root / "after-corruption.txt").write_text("ok", encoding="utf-8")
        index = self._index()
        try:
            self.assertTrue(index.recovered_from_corruption)
            self.assertTrue(list(self.db.parent.glob("search.sqlite3.corrupt-*")))
            index.reconcile()
            self.assertEqual(index.search("after-corruption").total, 1)
        finally:
            index.close()

    def test_schema_version_mismatch_rebuilds_cleanly(self) -> None:
        (self.root / "old.txt").write_text("old", encoding="utf-8")
        first = self._index()
        first.reconcile()
        first.close()
        conn = sqlite3.connect(self.db)
        try:
            conn.execute("UPDATE metadata SET value='999' WHERE key='schema_version'")
            conn.commit()
        finally:
            conn.close()
        second = self._index()
        try:
            self.assertFalse(second.ready)
            self.assertEqual(second.search("old").total, 0)
            second.reconcile()
            self.assertEqual(second.search("old").total, 1)
        finally:
            second.close()

    def test_excluded_root_is_never_indexed(self) -> None:
        excluded = self.root / ".cache"
        excluded.mkdir()
        (excluded / "do-not-index.txt").write_text("x", encoding="utf-8")
        (self.root / "visible.txt").write_text("x", encoding="utf-8")
        index = self._index(excluded_roots=[excluded])
        try:
            index.reconcile()
            self.assertEqual(index.search("do-not-index", show_hidden=True).total, 0)
            self.assertEqual(index.search("visible").total, 1)
        finally:
            index.close()

    def test_query_cancellation_interrupts_sqlite_scan(self) -> None:
        index = self._index()
        try:
            rows = []
            for number in range(12000):
                name = f"item-{number:05d}.txt"
                logical = f"bulk/{name}"
                rows.append((
                    logical, "bulk", name, name.casefold(), logical.casefold(),
                    "txt", 0, number, number, number, f"0:{number}", 2,
                    0, 0, 1, 1,
                ))
            index._upsert_rows(rows)

            class ProgressCancellation:
                def __init__(self) -> None:
                    self.calls = 0

                def is_set(self) -> bool:
                    self.calls += 1
                    return self.calls >= 3

            cancellation = ProgressCancellation()
            page = index.search("not-present", cancel_event=cancellation)
            self.assertTrue(page.cancelled)
            self.assertEqual(page.items, [])
            self.assertGreaterEqual(cancellation.calls, 3)
        finally:
            index.close()


if __name__ == "__main__":
    unittest.main()
