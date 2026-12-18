"""REG-SYMLINK-ENTRY: a symlink is its own entry; mutations never touch its target.

Duong 2026-12-18: Move did not follow links as expected and Delete on a link
risked removing the linked folder's content.  Every mutation (delete, rename,
move, duplicate, copy, batch rename, queued copy/move) must act on the link,
whatever the link points to.  Skipped where symlink creation is not permitted
(unprivileged Windows); it runs on Linux/macOS and elevated Windows.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from lantern.config import AppConfig
from lantern.filesystem import FileService
from lantern.http.server import Handler, LanternHTTPServer
from tests.test_file_mutation_http import _MutationApp


class SymlinkEntryHTTPTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="lantern-symlink-entry-")
        base = Path(self.temp.name)
        self.base = base
        self.root = base / "root"
        self.root.mkdir()
        self.config = AppConfig(
            root=self.root, port=0, host="127.0.0.1", title="Symlink Entry",
            cache_dir=base / "cache", config_path=base / "config.yaml",
            terminal_enabled=False,
        )
        self.app = _MutationApp(self.config)
        self.server = LanternHTTPServer(("127.0.0.1", 0), Handler, self.app)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.server.server_address[:2]
        self.base_url = f"http://{host}:{port}"

        # real folder with content, a link to it, a link to an outside folder,
        # and a link to a file.
        self.real = self.root / "real"
        self.real.mkdir()
        (self.real / "keep.txt").write_text("precious", encoding="utf-8")
        self.outside = base / "outside"
        self.outside.mkdir()
        (self.outside / "secret.txt").write_text("outside", encoding="utf-8")
        (self.root / "file.txt").write_text("file", encoding="utf-8")
        try:
            os.symlink(self.real, self.root / "link", target_is_directory=True)
            os.symlink(self.outside, self.root / "outlink", target_is_directory=True)
            os.symlink(self.root / "file.txt", self.root / "flink")
        except (OSError, NotImplementedError) as exc:
            self.tearDown()
            self.skipTest(f"symlink creation unavailable: {exc}")
        (self.root / "dest").mkdir()

    def tearDown(self) -> None:
        server = getattr(self, "server", None)
        if server is not None:
            server.shutdown()
            server.server_close()
            self.thread.join(timeout=5)
        self.temp.cleanup()

    def post(self, route: str, payload: dict) -> tuple[int, dict]:
        req = urllib.request.Request(
            self.base_url + route, data=json.dumps(payload).encode("utf-8"),
            method="POST", headers={"Content-Type": "application/json"},
        )
        try:
            resp = urllib.request.urlopen(req, timeout=5)
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, json.loads(exc.read().decode("utf-8"))
        with resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def assert_target_intact(self) -> None:
        self.assertEqual((self.real / "keep.txt").read_text(encoding="utf-8"), "precious")
        self.assertEqual((self.outside / "secret.txt").read_text(encoding="utf-8"), "outside")
        self.assertEqual((self.root / "file.txt").read_text(encoding="utf-8"), "file")

    def test_delete_link_removes_only_the_link(self) -> None:
        status, body = self.post("/api/delete", {"paths": ["link", "outlink", "flink"]})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["deleted"], 3)
        for name in ("link", "outlink", "flink"):
            self.assertFalse((self.root / name).is_symlink(), name)
        self.assert_target_intact()

    def test_delete_broken_link(self) -> None:
        gone = self.base / "gone"
        gone.mkdir()
        os.symlink(gone, self.root / "broken", target_is_directory=True)
        gone.rmdir()
        status, body = self.post("/api/delete", {"paths": ["broken"]})
        self.assertEqual(status, 200, body)
        self.assertFalse((self.root / "broken").is_symlink())

    def test_rename_link_renames_the_link_not_the_target(self) -> None:
        status, body = self.post("/api/rename", {"path": "link", "name": "link2"})
        self.assertEqual(status, 200, body)
        self.assertTrue((self.root / "link2").is_symlink())
        self.assertFalse((self.root / "link").is_symlink())
        self.assertTrue(self.real.is_dir(), "target folder must keep its name")
        self.assert_target_intact()

    def test_move_link_moves_the_link_as_is(self) -> None:
        status, body = self.post("/api/move", {"paths": ["link", "outlink"], "dest": "dest"})
        self.assertEqual(status, 200, body)
        self.assertTrue((self.root / "dest" / "link").is_symlink())
        self.assertTrue((self.root / "dest" / "outlink").is_symlink())
        self.assertFalse((self.root / "link").is_symlink())
        self.assertTrue(self.real.is_dir())
        self.assert_target_intact()

    def test_duplicate_link_makes_a_second_link(self) -> None:
        status, body = self.post("/api/duplicate", {"paths": ["link"]})
        self.assertEqual(status, 200, body)
        copies = [p for p in self.root.iterdir() if p.is_symlink() and p.name.startswith("link") and p.name != "link"]
        self.assertEqual(len(copies), 1, [p.name for p in self.root.iterdir()])
        self.assertEqual(os.readlink(copies[0]), os.readlink(self.root / "link"))
        self.assert_target_intact()

    def test_copy_link_copies_the_link(self) -> None:
        status, body = self.post("/api/copy", {"paths": ["outlink"], "dest": "dest"})
        self.assertEqual(status, 200, body)
        self.assertTrue((self.root / "dest" / "outlink").is_symlink())
        self.assert_target_intact()

    def test_queued_move_and_copy_keep_links_as_links(self) -> None:
        files: FileService = self.app.files
        files.submit_move_operation(["link"], "dest", conflict="rename")
        files.submit_copy_operation(["flink"], "dest", conflict="rename")
        end = time.time() + 6
        while time.time() < end:
            if (self.root / "dest" / "link").is_symlink() and (self.root / "dest" / "flink").is_symlink():
                break
            time.sleep(0.1)
        self.assertTrue((self.root / "dest" / "link").is_symlink())
        self.assertTrue((self.root / "dest" / "flink").is_symlink())
        self.assertTrue(self.real.is_dir())
        self.assert_target_intact()

    def test_root_is_still_protected_when_a_link_points_at_it(self) -> None:
        os.symlink(self.root, self.root / "rootlink", target_is_directory=True)
        status, _ = self.post("/api/delete", {"paths": ["rootlink"]})
        self.assertEqual(status, 200)
        self.assertFalse((self.root / "rootlink").is_symlink())
        self.assertTrue(self.root.is_dir())
        self.assert_target_intact()


if __name__ == "__main__":
    unittest.main()
