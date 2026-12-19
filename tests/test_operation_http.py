from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from lantern.config import AppConfig
from lantern.files.operations import OperationState
from lantern.filesystem import FileService
from lantern.http.server import Handler, LanternHTTPServer


_TERMINAL_STATES = {
    OperationState.CANCELLED.value,
    OperationState.COMPLETED.value,
    OperationState.FAILED.value,
    OperationState.INTERRUPTED.value,
    OperationState.WAITING_CONFLICT.value,
}


class _OperationApp:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.moves: list[tuple[str, str]] = []
        self.files = FileService(
            config,
            None,
            moved_callback=lambda old, new: self.moves.append((old, new)),
        )
        self.work = None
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


class OperationHTTPTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="lantern-operation-http-")
        base = Path(self.temp.name)
        self.root = base / "root"
        self.root.mkdir()
        self.config = AppConfig(
            root=self.root,
            port=0,
            host="127.0.0.1",
            title="Operation HTTP Test",
            cache_dir=base / "cache",
            config_path=base / "config.yaml",
            terminal_enabled=False,
        )
        self.app = _OperationApp(self.config)
        self.server = LanternHTTPServer(("127.0.0.1", 0), Handler, self.app)
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            name="lantern-operation-http",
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

    def post_json(
        self,
        route: str,
        payload: dict[str, object],
    ) -> tuple[int, dict[str, object]]:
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

    def get_json(self, route: str) -> tuple[int, dict[str, object]]:
        request = urllib.request.Request(self.base_url + route, method="GET")
        try:
            response = urllib.request.urlopen(request, timeout=5)
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, json.loads(exc.read().decode("utf-8"))
        with response:
            return response.status, json.loads(response.read().decode("utf-8"))

    def wait_state(
        self,
        operation_id: str,
        expected: set[str],
        *,
        timeout: float = 5.0,
    ) -> dict[str, object]:
        deadline = time.monotonic() + timeout
        last: dict[str, object] = {}
        while time.monotonic() < deadline:
            status, body = self.get_json(
                "/api/operations?id=" + urllib.parse.quote(operation_id)
            )
            self.assertEqual(status, 200)
            operation = body.get("operation")
            self.assertIsInstance(operation, dict)
            last = dict(operation)
            if str(last.get("state")) in expected:
                return last
            time.sleep(0.01)
        self.fail(
            f"operation {operation_id} remained {last.get('state')}; "
            f"expected {sorted(expected)}"
        )

    def submit_copy(
        self,
        source: str,
        destination: str,
        *,
        conflict: str = "ask",
    ) -> str:
        status, body = self.post_json(
            "/api/operations/copy",
            {"paths": [source], "dest": destination, "conflict": conflict},
        )
        self.assertEqual(status, 202)
        operation = body.get("operation")
        self.assertIsInstance(operation, dict)
        return str(operation["id"])

    def submit_move(
        self,
        source: str,
        destination: str,
        *,
        conflict: str = "ask",
    ) -> str:
        status, body = self.post_json(
            "/api/operations/move",
            {"paths": [source], "dest": destination, "conflict": conflict},
        )
        self.assertEqual(status, 202)
        operation = body.get("operation")
        self.assertIsInstance(operation, dict)
        return str(operation["id"])

    def test_move_into_the_folder_it_already_lives_in_is_refused_up_front(self) -> None:
        # REG-OP-SAMEFOLDER: nothing is queued, the message names the item and the folder.
        (self.root / "zip-review-vi").mkdir()
        (self.root / "sub").mkdir()
        (self.root / "sub" / "a.txt").write_text("a", encoding="utf-8")
        for source, dest, where in (("zip-review-vi", "", "/"), ("sub/a.txt", "sub", "/sub")):
            status, body = self.post_json(
                "/api/operations/move", {"paths": [source], "dest": dest, "conflict": "ask"}
            )
            self.assertEqual(status, 400, body)
            self.assertIn(source.rsplit("/", 1)[-1], str(body["error"]))
            self.assertIn("already in " + where, str(body["error"]))
        self.assertEqual(self.get_json("/api/operations?limit=10")[1]["operations"], [])
        self.assertTrue((self.root / "zip-review-vi").is_dir())

    def test_copy_into_the_same_folder_keeps_both_by_default(self) -> None:
        (self.root / "a.txt").write_text("a", encoding="utf-8")
        operation_id = self.submit_copy("a.txt", "", conflict="ask")
        done = self.wait_state(operation_id, {OperationState.COMPLETED.value})
        self.assertEqual(done["state"], OperationState.COMPLETED.value)
        self.assertEqual((self.root / "a (1).txt").read_text(encoding="utf-8"), "a")

    def test_move_operation_commits_then_notifies_and_resolves_conflict(self) -> None:
        source = self.root / "\u0110\u1eb7c bi\u1ec7t \u65e5\u672c.txt"
        source.write_text("new", encoding="utf-8")
        destination = self.root / "dest"
        destination.mkdir()

        operation_id = self.submit_move(source.name, destination.name, conflict="rename")
        completed = self.wait_state(
            operation_id,
            {OperationState.COMPLETED.value},
        )
        target = destination / source.name
        self.assertFalse(source.exists())
        self.assertEqual(target.read_text(encoding="utf-8"), "new")
        self.assertEqual(
            completed["result"],
            {"moved": [f"{destination.name}/{source.name}"], "skipped": []},
        )
        deadline = time.monotonic() + 2
        while not self.app.moves and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(
            self.app.moves,
            [(source.name, f"{destination.name}/{source.name}")],
        )

        conflict_source = self.root / "replace.txt"
        conflict_source.write_text("replacement", encoding="utf-8")
        conflict_target = destination / conflict_source.name
        conflict_target.write_text("previous", encoding="utf-8")
        conflict_id = self.submit_move(
            conflict_source.name,
            destination.name,
            conflict="ask",
        )
        waiting = self.wait_state(
            conflict_id,
            {OperationState.WAITING_CONFLICT.value},
        )
        self.assertEqual(waiting["conflict"]["target"], "dest/replace.txt")
        self.assertEqual(conflict_source.read_text(encoding="utf-8"), "replacement")
        self.assertEqual(conflict_target.read_text(encoding="utf-8"), "previous")

        status, body = self.post_json(
            "/api/operations/resolve",
            {"id": conflict_id, "decision": "overwrite"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["operation"]["state"], OperationState.QUEUED.value)
        resolved = self.wait_state(
            conflict_id,
            {OperationState.COMPLETED.value},
        )
        self.assertEqual(resolved["result"]["moved"], ["dest/replace.txt"])
        self.assertFalse(conflict_source.exists())
        self.assertEqual(conflict_target.read_text(encoding="utf-8"), "replacement")

    def test_submit_poll_list_and_resolve_conflict(self) -> None:
        source = self.root / "report.txt"
        source.write_text("new", encoding="utf-8")
        destination = self.root / "dest"
        destination.mkdir()

        operation_id = self.submit_copy(source.name, destination.name)
        completed = self.wait_state(
            operation_id,
            {OperationState.COMPLETED.value},
        )
        self.assertEqual(
            completed["result"],
            {"copied": ["dest/report.txt"], "skipped": []},
        )
        self.assertEqual(
            (destination / source.name).read_text(encoding="utf-8"),
            "new",
        )

        status, listing = self.get_json("/api/operations?limit=10")
        self.assertEqual(status, 200)
        operations = listing.get("operations")
        self.assertIsInstance(operations, list)
        self.assertIn(operation_id, [str(item.get("id")) for item in operations])

        source.write_text("replacement", encoding="utf-8")
        conflict_id = self.submit_copy(source.name, destination.name, conflict="ask")
        waiting = self.wait_state(
            conflict_id,
            {OperationState.WAITING_CONFLICT.value},
        )
        self.assertEqual(waiting["conflict"]["target"], "dest/report.txt")
        self.assertEqual(
            (destination / source.name).read_text(encoding="utf-8"),
            "new",
        )

        status, body = self.post_json(
            "/api/operations/resolve",
            {"id": conflict_id, "decision": "overwrite"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["operation"]["state"], OperationState.QUEUED.value)
        resolved = self.wait_state(
            conflict_id,
            {OperationState.COMPLETED.value},
        )
        self.assertEqual(resolved["result"]["copied"], ["dest/report.txt"])
        self.assertEqual(
            (destination / source.name).read_text(encoding="utf-8"),
            "replacement",
        )

    def test_pause_resume_and_cancel_are_available_over_http(self) -> None:
        destination = self.root / "dest"
        destination.mkdir()
        source = self.root / "large.bin"
        source.write_bytes(b"x" * (256 * 1024))
        self.app.files.operation_executor.chunk_size = 1024
        first_chunk = threading.Event()
        release_chunk = threading.Event()

        def pause_hook(path: Path, _bytes_done: int) -> None:
            if path.name == source.name and not first_chunk.is_set():
                first_chunk.set()
                release_chunk.wait(3)

        self.app.files.operation_executor.chunk_hook = pause_hook
        operation_id = self.submit_copy(source.name, destination.name)
        self.assertTrue(first_chunk.wait(2))
        status, _body = self.post_json(
            "/api/operations/pause",
            {"id": operation_id},
        )
        self.assertEqual(status, 200)
        release_chunk.set()
        paused = self.wait_state(operation_id, {OperationState.PAUSED.value})
        self.assertGreater(int(paused["progress"]["bytesDone"]), 0)
        self.assertFalse((destination / source.name).exists())

        status, _body = self.post_json(
            "/api/operations/resume",
            {"id": operation_id},
        )
        self.assertEqual(status, 200)
        self.wait_state(operation_id, {OperationState.COMPLETED.value})
        self.assertEqual((destination / source.name).read_bytes(), source.read_bytes())

        cancel_source = self.root / "cancel.bin"
        cancel_source.write_bytes(b"y" * (256 * 1024))
        cancel_started = threading.Event()
        cancel_release = threading.Event()

        def cancel_hook(path: Path, _bytes_done: int) -> None:
            if path.name == cancel_source.name and not cancel_started.is_set():
                cancel_started.set()
                cancel_release.wait(3)

        self.app.files.operation_executor.chunk_hook = cancel_hook
        cancel_id = self.submit_copy(cancel_source.name, destination.name)
        self.assertTrue(cancel_started.wait(2))
        status, _body = self.post_json(
            "/api/operations/cancel",
            {"id": cancel_id},
        )
        self.assertEqual(status, 200)
        cancel_release.set()
        cancelled = self.wait_state(cancel_id, {OperationState.CANCELLED.value})
        self.assertEqual(cancelled["state"], OperationState.CANCELLED.value)
        self.assertFalse((destination / cancel_source.name).exists())
        self.assertFalse(
            any(entry.name.startswith(".lantern-op-") for entry in destination.iterdir())
        )

    def test_operation_errors_are_explicit(self) -> None:
        status, body = self.get_json("/api/operations?id=missing")
        self.assertEqual(status, 404)
        self.assertIn("not found", str(body.get("error")))

        status, body = self.post_json(
            "/api/operations/resolve",
            {"id": "missing", "decision": "overwrite"},
        )
        self.assertEqual(status, 404)
        self.assertIn("not found", str(body.get("error")))


if __name__ == "__main__":
    unittest.main()
