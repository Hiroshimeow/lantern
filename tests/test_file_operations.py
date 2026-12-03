from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

from lantern.application import make_application
from lantern.config import AppConfig
from lantern.filesystem import FileService
from lantern.http.server import Handler, LanternHTTPServer
from lantern.text_file import read_text_snapshot


def config_for(root: Path, temp: Path) -> AppConfig:
    return AppConfig(
        root=root,
        port=0,
        host="127.0.0.1",
        title="File operation test",
        cache_dir=temp / "cache",
        config_path=temp / "config.yaml",
        terminal_enabled=False,
    )


class FileServiceOperationTests(unittest.TestCase):
    def test_copy_overwrite_failure_keeps_existing_destination(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-file-op-") as raw:
            temp = Path(raw)
            root = temp / "root"
            root.mkdir()
            src = root / "source.txt"
            dest_dir = root / "dest"
            dest_dir.mkdir()
            dest = dest_dir / src.name
            src.write_text("new", encoding="utf-8")
            dest.write_text("old", encoding="utf-8")
            files = FileService(config_for(root, temp), None)

            with mock.patch("lantern.filesystem.shutil.copy2", side_effect=OSError("copy failed")):
                with self.assertRaisesRegex(OSError, "copy failed"):
                    files.copy_item(src, dest_dir, conflict="overwrite")

            self.assertEqual(dest.read_text(encoding="utf-8"), "old")
            self.assertEqual(src.read_text(encoding="utf-8"), "new")
            self.assertEqual(list(dest_dir.glob(".lantern-op-*")), [])

    def test_copy_overwrite_success_publishes_complete_replacement(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-file-op-") as raw:
            temp = Path(raw)
            root = temp / "root"
            root.mkdir()
            src = root / "source.txt"
            dest_dir = root / "dest"
            dest_dir.mkdir()
            dest = dest_dir / src.name
            src.write_text("new", encoding="utf-8")
            dest.write_text("old", encoding="utf-8")
            files = FileService(config_for(root, temp), None)

            result = files.copy_item(src, dest_dir, conflict="overwrite")

            self.assertEqual(result, dest)
            self.assertEqual(dest.read_text(encoding="utf-8"), "new")
            self.assertEqual(src.read_text(encoding="utf-8"), "new")
            self.assertEqual(list(dest_dir.glob(".lantern-op-*")), [])

    def test_move_overwrite_success_publishes_then_removes_source(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-file-op-") as raw:
            temp = Path(raw)
            root = temp / "root"
            root.mkdir()
            src = root / "source.txt"
            dest_dir = root / "dest"
            dest_dir.mkdir()
            dest = dest_dir / src.name
            src.write_text("new", encoding="utf-8")
            dest.write_text("old", encoding="utf-8")
            files = FileService(config_for(root, temp), None)

            result = files.move_item(src, dest_dir, conflict="overwrite")

            self.assertEqual(result, dest)
            self.assertEqual(dest.read_text(encoding="utf-8"), "new")
            self.assertFalse(src.exists())
            self.assertEqual(list(dest_dir.glob(".lantern-op-*")), [])

    @unittest.skipUnless(__import__("os").name == "nt", "case-only rename regression is Windows-specific")
    def test_case_only_rename_uses_staging_on_windows(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-case-rename-") as raw:
            temp = Path(raw)
            root = temp / "root"
            root.mkdir()
            src = root / "CaseName.txt"
            src.write_text("case", encoding="utf-8")
            files = FileService(config_for(root, temp), None)
            dest = files.rename_item(src, "casename.txt")
            self.assertEqual(dest.name, "casename.txt")
            self.assertEqual(dest.read_text(encoding="utf-8"), "case")
            self.assertEqual(list(root.glob(".lantern-op-*")), [])

    def test_move_overwrite_failure_keeps_source_and_destination(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-file-op-") as raw:
            temp = Path(raw)
            root = temp / "root"
            root.mkdir()
            src = root / "source.txt"
            dest_dir = root / "dest"
            dest_dir.mkdir()
            dest = dest_dir / src.name
            src.write_text("new", encoding="utf-8")
            dest.write_text("old", encoding="utf-8")
            files = FileService(config_for(root, temp), None)

            with mock.patch("lantern.filesystem.shutil.copy2", side_effect=OSError("copy failed")):
                with self.assertRaisesRegex(OSError, "copy failed"):
                    files.move_item(src, dest_dir, conflict="overwrite")

            self.assertEqual(dest.read_text(encoding="utf-8"), "old")
            self.assertEqual(src.read_text(encoding="utf-8"), "new")
            self.assertEqual(list(dest_dir.glob(".lantern-op-*")), [])

    def test_relative_path_is_raw_while_href_is_encoded(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-paths-") as raw:
            temp = Path(raw)
            root = temp / "root"
            root.mkdir()
            target = root / "日本 # 100%20.txt"
            target.write_text("x", encoding="utf-8")
            files = FileService(config_for(root, temp), None)
            logical = "日本 # 100%20.txt"
            self.assertEqual(files.rel_path_for_path(target), logical)
            self.assertEqual(files.resolve_existing(logical), target)
            href = files.rel_url_for_path(target)
            self.assertIn("%E6%97%A5", href)
            self.assertIn("%23", href)
            self.assertIn("%2520", href)
            self.assertEqual(files.safe_join(href), target)
            with self.assertRaises(PermissionError):
                files.safe_join_rel("../outside.txt")

    def test_rename_item_preserves_unicode_and_rejects_collision(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-rename-") as raw:
            temp = Path(raw)
            root = temp / "root"
            root.mkdir()
            src = root / "old name.txt"
            src.write_text("data", encoding="utf-8")
            files = FileService(config_for(root, temp), None)
            renamed = files.rename_item(src, "日本 語.txt")
            self.assertEqual(files.rel_path_for_path(renamed), "日本 語.txt")
            self.assertEqual(renamed.read_text(encoding="utf-8"), "data")
            other = root / "other.txt"
            other.write_text("other", encoding="utf-8")
            with self.assertRaisesRegex(Exception, "target exists"):
                files.rename_item(renamed, "other.txt")
            self.assertTrue(renamed.exists())
            self.assertEqual(other.read_text(encoding="utf-8"), "other")

    def test_listing_pages_reuse_snapshot_until_explicit_invalidation(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-list-cache-") as raw:
            temp = Path(raw)
            root = temp / "root"
            root.mkdir()
            for index in range(100):
                (root / f"file{index:03d}.txt").write_text(str(index), encoding="utf-8")
            files = FileService(config_for(root, temp), None)
            original_scandir = __import__("os").scandir
            with mock.patch("lantern.filesystem.os.scandir", wraps=original_scandir) as scan:
                first = files.list_entries_page(root, 0, 20, "name-asc", "", True, 0)
                second = files.list_entries_page(root, 20, 20, "name-asc", "", True, 0)
                self.assertEqual(scan.call_count, 1)
                self.assertEqual(first[4], 100)
                self.assertEqual(second[4], 100)

                (root / "file100.txt").write_text("100", encoding="utf-8")
                changed = files.list_entries_page(root, 40, 20, "name-asc", "", True, 0)
                self.assertEqual(changed[4], 101)
                self.assertEqual(scan.call_count, 2, "directory signature change must invalidate the snapshot")

                reused = files.list_entries_page(root, 60, 20, "name-asc", "", True, 0)
                self.assertEqual(reused[4], 101)
                self.assertEqual(scan.call_count, 2, "unchanged next page must reuse the refreshed snapshot")

                files.invalidate_listing_cache()
                refreshed = files.list_entries_page(root, 0, 20, "name-asc", "", True, 0)
                self.assertEqual(refreshed[4], 101)
                self.assertEqual(scan.call_count, 3)

    def test_whole_root_recursive_search_reuses_index_until_invalidation(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-search-index-") as raw:
            temp = Path(raw)
            root = temp / "root"
            root.mkdir()
            for folder_name in ("alpha", "beta", "gamma"):
                folder = root / folder_name
                folder.mkdir()
                for index in range(8):
                    (folder / f"{folder_name}-{index:02d}.txt").write_text(
                        f"{folder_name}-{index}",
                        encoding="utf-8",
                    )
            files = FileService(config_for(root, temp), None)
            original_scandir = __import__("os").scandir
            with mock.patch("lantern.filesystem.os.scandir", wraps=original_scandir) as scan:
                first = files.list_entries_page(
                    root, 0, 100, "name-asc", "alpha-03", True, None
                )
                first_scans = scan.call_count
                self.assertGreaterEqual(first_scans, 4)
                self.assertEqual([item["rel"] for item in first[0]], ["alpha/alpha-03.txt"])

                second = files.list_entries_page(
                    root, 0, 100, "name-asc", "beta-04", True, None
                )
                self.assertEqual(
                    scan.call_count,
                    first_scans,
                    "second whole-root query must reuse the in-memory index",
                )
                self.assertEqual([item["rel"] for item in second[0]], ["beta/beta-04.txt"])

                added = root / "gamma" / "needle-new.txt"
                added.write_text("new", encoding="utf-8")
                files.invalidate_listing_cache()
                third = files.list_entries_page(
                    root, 0, 100, "name-asc", "needle-new", True, None
                )
                self.assertGreater(scan.call_count, first_scans)
                self.assertEqual([item["rel"] for item in third[0]], ["gamma/needle-new.txt"])

    def test_pagination_cursor_advances_past_entry_that_disappears(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-list-cursor-") as raw:
            temp = Path(raw)
            root = temp / "root"
            root.mkdir()
            for index in range(25):
                (root / f"file{index:02d}.txt").write_text(str(index), encoding="utf-8")
            files = FileService(config_for(root, temp), None)
            original = files.entry_to_json
            failed = False

            def flaky(path, name, st, is_dir, base_path=None):
                nonlocal failed
                if not failed:
                    failed = True
                    raise OSError("simulated disappearance")
                return original(path, name, st, is_dir, base_path)

            files.entry_to_json = flaky  # type: ignore[method-assign]
            first, cursor, more, errors, total = files.list_entries_page(
                root, 0, 20, "name-asc", "", True, 0,
            )
            second, cursor2, more2, errors2, total2 = files.list_entries_page(
                root, cursor, 20, "name-asc", "", True, 0,
            )

            self.assertEqual(cursor, 20)
            self.assertEqual(cursor2, 25)
            self.assertTrue(more)
            self.assertFalse(more2)
            self.assertEqual(total, 25)
            self.assertEqual(total2, 25)
            self.assertEqual(errors, 1)
            self.assertEqual(errors2, 0)
            names = [item["name"] for item in first + second]
            self.assertEqual(len(names), 24)
            self.assertEqual(len(set(names)), 24)


class GenericTextSaveHttpTests(unittest.TestCase):
    def test_http_create_rename_copy_move_delete_with_raw_special_paths(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-http-file-ops-") as raw:
            temp = Path(raw)
            root = temp / "root"
            root.mkdir()
            app = make_application(config_for(root, temp), plugin=None)
            server = LanternHTTPServer(("127.0.0.1", 0), Handler, app)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_address[1]}"

            def post(endpoint: str, payload: dict) -> tuple[int, dict]:
                request = urllib.request.Request(
                    base + endpoint,
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                try:
                    with urllib.request.urlopen(request, timeout=5) as reply:
                        return reply.status, json.load(reply)
                except urllib.error.HTTPError as exc:
                    try:
                        return exc.code, json.load(exc)
                    finally:
                        exc.close()

            try:
                folder = "日本 # 100%20"
                status, made = post("/api/mkdir", {"path": "", "name": folder})
                self.assertEqual(status, 200)
                self.assertTrue((root / folder).is_dir())

                filename = "draft # 100%20.txt"
                status, created = post("/api/newfile", {"path": folder, "name": filename})
                self.assertEqual(status, 200)
                original = root / folder / filename
                self.assertTrue(original.is_file())

                snap = read_text_snapshot(original)
                status, saved = post("/api/save", {
                    "path": f"{folder}/{filename}",
                    "content": "hello\n",
                    "version": snap["version"],
                })
                self.assertEqual(status, 200)
                self.assertEqual(original.read_text(encoding="utf-8"), "hello\n")

                renamed_name = "renamed # 100%20.txt"
                status, renamed = post("/api/rename", {
                    "path": f"{folder}/{filename}", "name": renamed_name,
                })
                self.assertEqual(status, 200)
                renamed_rel = f"{folder}/{renamed_name}"
                self.assertEqual(renamed["path"], renamed_rel)
                renamed_path = root / folder / renamed_name
                self.assertTrue(renamed_path.is_file())

                for dest_name in ("copy target", "move target"):
                    status, _ = post("/api/mkdir", {"path": "", "name": dest_name})
                    self.assertEqual(status, 200)

                status, copied = post("/api/copy", {
                    "paths": [renamed_rel], "dest": "copy target", "conflict": "overwrite",
                })
                self.assertEqual(status, 200)
                copied_rel = f"copy target/{renamed_name}"
                self.assertEqual(copied["copied"], [copied_rel])
                self.assertEqual((root / copied_rel).read_text(encoding="utf-8"), "hello\n")

                status, moved = post("/api/move", {
                    "paths": [copied_rel], "dest": "move target", "conflict": "overwrite",
                })
                self.assertEqual(status, 200)
                moved_rel = f"move target/{renamed_name}"
                self.assertEqual(moved["moved"], [moved_rel])
                self.assertFalse((root / copied_rel).exists())
                self.assertTrue((root / moved_rel).is_file())

                status, deleted = post("/api/delete", {
                    "paths": [moved_rel], "permanent": True,
                })
                self.assertEqual(status, 200)
                self.assertEqual(deleted["deleted"], 1)
                self.assertFalse((root / moved_rel).exists())
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)
                app.close()

    def test_properties_and_whole_root_search_http_contract(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-search-properties-") as raw:
            temp = Path(raw)
            root = temp / "root"
            root.mkdir()
            current = root / "current"
            current.mkdir()
            elsewhere = root / "elsewhere"
            elsewhere.mkdir()
            (current / "local.txt").write_text("local", encoding="utf-8")
            remote = elsewhere / "needle-global.txt"
            remote.write_text("remote", encoding="utf-8")
            app = make_application(config_for(root, temp), plugin=None)
            server = LanternHTTPServer(("127.0.0.1", 0), Handler, app)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_address[1]}"
            try:
                query = urllib.parse.urlencode({
                    "path": "current",
                    "q": "needle-global",
                    "recursive_depth": "all",
                    "search_root": "1",
                    "sort": "name-asc",
                    "limit": "100",
                    "fresh": "1",
                })
                with urllib.request.urlopen(base + "/api/list?" + query, timeout=5) as reply:
                    listing = json.load(reply)
                matches = [item for item in listing["items"] if not item.get("special")]
                self.assertEqual([item["rel"] for item in matches], ["elsewhere/needle-global.txt"])

                prop_query = urllib.parse.urlencode({"p": "elsewhere/needle-global.txt"})
                with urllib.request.urlopen(base + "/api/properties?" + prop_query, timeout=5) as reply:
                    props = json.load(reply)
                self.assertEqual(props["path"], "elsewhere/needle-global.txt")
                self.assertEqual(props["kind"], "text")
                self.assertEqual(props["size"], len("remote"))
                self.assertTrue(props["readable"])

                folder_query = urllib.parse.urlencode({"p": "elsewhere"})
                with urllib.request.urlopen(base + "/api/properties?" + folder_query, timeout=5) as reply:
                    folder_props = json.load(reply)
                self.assertTrue(folder_props["is_dir"])
                self.assertEqual(folder_props["files"], 1)
                self.assertEqual(folder_props["folders"], 0)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)
                app.close()

    def test_save_requires_version_and_rejects_stale_writer(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-text-save-") as raw:
            temp = Path(raw)
            root = temp / "root"
            root.mkdir()
            target = root / "notes.txt"
            target.write_text("before\n", encoding="utf-8")
            app = make_application(config_for(root, temp), plugin=None)
            server = LanternHTTPServer(("127.0.0.1", 0), Handler, app)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_address[1]}"
            self.addCleanup(app.close)
            self.addCleanup(thread.join, 5)
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

            def post(payload: dict) -> tuple[int, dict]:
                request = urllib.request.Request(
                    base + "/api/save",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                try:
                    with urllib.request.urlopen(request, timeout=5) as reply:
                        return reply.status, json.load(reply)
                except urllib.error.HTTPError as exc:
                    try:
                        return exc.code, json.load(exc)
                    finally:
                        exc.close()

            before = read_text_snapshot(target)
            status, missing = post({"path": "notes.txt", "content": "missing version\n"})
            self.assertEqual(status, 428)
            self.assertIn("version", missing["error"].lower())
            self.assertEqual(target.read_text(encoding="utf-8"), "before\n")

            status, saved = post({
                "path": "notes.txt", "content": "saved\n", "version": before["version"],
            })
            self.assertEqual(status, 200)
            self.assertNotEqual(saved["version"], before["version"])
            self.assertEqual(target.read_text(encoding="utf-8"), "saved\n")

            status, stale = post({
                "path": "notes.txt", "content": "stale\n", "version": before["version"],
            })
            self.assertEqual(status, 409)
            self.assertIn("current_version", stale)
            self.assertEqual(target.read_text(encoding="utf-8"), "saved\n")


if __name__ == "__main__":
    unittest.main(verbosity=2)
