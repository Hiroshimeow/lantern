from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from lantern.config import AppConfig
from lantern.filesystem import FileService
from lantern.http.server import Handler, LanternHTTPServer


class _WorkRecorder:
    def __init__(self) -> None:
        self.moves: list[tuple[str, str]] = []

    def notify_moved(self, old_path: str, new_path: str) -> None:
        self.moves.append((old_path, new_path))


class _MutationApp:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.files = FileService(config, None)
        self.work = _WorkRecorder()
        self.terminal = None
        self.scm = None
        self.terminal_access = None
        self.bot = None
        self.ws = None
        self.static_dir = Path(__file__).resolve().parents[1] / "static"
        self._closed = False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.files.close()


class FileMutationHTTPTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="lantern-mutation-http-")
        base = Path(self.temp.name)
        self.root = base / "root"
        self.root.mkdir()
        self.config = AppConfig(
            root=self.root,
            port=0,
            host="127.0.0.1",
            title="Mutation HTTP Test",
            cache_dir=base / "cache",
            config_path=base / "config.yaml",
            terminal_enabled=False,
        )
        self.app = _MutationApp(self.config)
        self.server = LanternHTTPServer(("127.0.0.1", 0), Handler, self.app)
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            name="lantern-mutation-http",
            daemon=True,
        )
        self.thread.start()
        host, port = self.server.server_address[:2]
        self.base_url = f"http://{host}:{port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.temp.cleanup()

    def post_json(self, route: str, payload: dict[str, object]) -> tuple[int, dict[str, object]]:
        request = urllib.request.Request(
            self.base_url + route,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            response = urllib.request.urlopen(request, timeout=5)
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, json.loads(exc.read().decode("utf-8"))
        with response:
            return response.status, json.loads(response.read().decode("utf-8"))

    @staticmethod
    def encoded_path(path: str) -> str:
        return urllib.parse.quote(path, safe="/")

    def test_unicode_create_revision_save_case_rename_and_conflict(self) -> None:
        folder_name = "Thu muc \u65e5\u672c"
        file_name = "Bao Cao \U0001f4dd.TXT"
        renamed_name = "bao cao \U0001f4dd.txt"

        status, _ = self.post_json(
            "/api/mkdir",
            {"path": "", "name": folder_name},
        )
        self.assertEqual(status, 200)
        status, _ = self.post_json(
            "/api/newfile",
            {"path": folder_name, "name": file_name},
        )
        self.assertEqual(status, 200)

        logical = f"{folder_name}/{file_name}"
        status, saved = self.post_json(
            "/api/save",
            {"path": logical, "content": "alpha\nbeta\n"},
        )
        self.assertEqual(status, 200)
        self.assertRegex(str(saved.get("version")), r"^[0-9a-f]{64}$")
        old_version = str(saved["version"])
        target = self.root / folder_name / file_name
        self.assertEqual(target.read_text(encoding="utf-8"), "alpha\nbeta\n")

        target.write_text("external\n", encoding="utf-8")
        status, stale = self.post_json(
            "/api/save",
            {
                "path": logical,
                "content": "must-not-win\n",
                "version": old_version,
            },
        )
        self.assertEqual(status, 409)
        self.assertRegex(str(stale.get("current_version")), r"^[0-9a-f]{64}$")
        self.assertEqual(target.read_text(encoding="utf-8"), "external\n")

        status, compatibility = self.post_json(
            "/api/save",
            {"path": logical, "content": "legacy-compatible\n"},
        )
        self.assertEqual(status, 200)
        self.assertRegex(str(compatibility.get("version")), r"^[0-9a-f]{64}$")
        self.assertEqual(target.read_text(encoding="utf-8"), "legacy-compatible\n")

        status, renamed = self.post_json(
            "/api/rename",
            {"path": logical, "name": renamed_name},
        )
        self.assertEqual(status, 200)
        expected_logical = f"{folder_name}/{renamed_name}"
        self.assertEqual(
            urllib.parse.unquote(str(renamed["path"]).lstrip("/")),
            expected_logical,
        )
        renamed_path = self.root / folder_name / renamed_name
        self.assertEqual(renamed_path.read_text(encoding="utf-8"), "legacy-compatible\n")
        self.assertIn(renamed_name, [entry.name for entry in renamed_path.parent.iterdir()])

        conflict = renamed_path.parent / "existing.txt"
        conflict.write_text("keep", encoding="utf-8")
        status, body = self.post_json(
            "/api/rename",
            {"path": expected_logical, "name": conflict.name},
        )
        self.assertEqual(status, 409)
        self.assertIn("target exists", str(body.get("error")))
        self.assertEqual(conflict.read_text(encoding="utf-8"), "keep")
        self.assertEqual(renamed_path.read_text(encoding="utf-8"), "legacy-compatible\n")

    def test_batch_swap_is_transactional_and_protected_destination_is_forbidden(self) -> None:
        first = self.root / "first.txt"
        second = self.root / "second.txt"
        first.write_text("FIRST", encoding="utf-8")
        second.write_text("SECOND", encoding="utf-8")

        status, body = self.post_json(
            "/api/batch_rename",
            {
                "items": [
                    {"path": "first.txt", "name": "second.txt"},
                    {"path": "second.txt", "name": "first.txt"},
                ]
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(body.get("renamed", [])), 2)
        self.assertEqual(first.read_text(encoding="utf-8"), "SECOND")
        self.assertEqual(second.read_text(encoding="utf-8"), "FIRST")
        self.assertFalse(
            any(entry.name.startswith(".lantern-op-rename-") for entry in self.root.iterdir())
        )

        source = self.root / "safe.txt"
        source.write_text("safe", encoding="utf-8")
        status, forbidden = self.post_json(
            "/api/rename",
            {"path": source.name, "name": "lan_drive_config.yaml"},
        )
        self.assertEqual(status, 403)
        self.assertIn("local-only", str(forbidden.get("error")))
        self.assertEqual(source.read_text(encoding="utf-8"), "safe")


if __name__ == "__main__":
    unittest.main()
