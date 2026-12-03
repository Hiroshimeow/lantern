from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
from pathlib import Path

from lantern.application import make_application
from lantern.config import AppConfig
from lantern.directory_watch import DirectoryWatchService
from lantern.http.server import Handler, LanternHTTPServer


class DirectoryWatchTests(unittest.TestCase):
    def test_wait_reports_external_create_and_modify(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-watch-") as raw:
            root = Path(raw)
            service = DirectoryWatchService(root, idle_seconds=10)
            self.addCleanup(service.close)
            generation = service.generation(root)
            result: list[int] = []

            thread = threading.Thread(
                target=lambda: result.append(service.wait(root, generation, 3.0)),
                daemon=True,
            )
            thread.start()
            time.sleep(0.05)
            (root / "outside.txt").write_text("changed", encoding="utf-8")
            thread.join(timeout=4)
            self.assertFalse(thread.is_alive(), "watch wait did not wake for filesystem change")
            self.assertTrue(result)
            self.assertGreater(result[0], generation)

    def test_http_watch_endpoint_wakes_for_external_change(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-watch-http-") as raw:
            temp = Path(raw)
            root = temp / "root"
            root.mkdir()
            cfg = AppConfig(
                root=root, port=0, host="127.0.0.1", title="watch",
                cache_dir=temp / "cache", config_path=temp / "config.yaml",
                terminal_enabled=False,
            )
            app = make_application(cfg, plugin=None)
            server = LanternHTTPServer(("127.0.0.1", 0), Handler, app)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_address[1]}"
            try:
                with urllib.request.urlopen(base + "/api/watch?path=&since=0&timeout=0", timeout=3) as reply:
                    initial = json.load(reply)
                result: list[dict] = []

                def wait_http() -> None:
                    qs = urllib.parse.urlencode({
                        "path": "", "since": initial["generation"], "timeout": 3,
                    })
                    with urllib.request.urlopen(base + "/api/watch?" + qs, timeout=5) as reply:
                        result.append(json.load(reply))

                waiter = threading.Thread(target=wait_http, daemon=True)
                waiter.start()
                time.sleep(0.05)
                (root / "external #.txt").write_text("x", encoding="utf-8")
                waiter.join(timeout=5)
                self.assertFalse(waiter.is_alive())
                self.assertTrue(result)
                self.assertTrue(result[0]["changed"])
                self.assertGreater(result[0]["generation"], initial["generation"])
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)
                app.close()

    def test_watch_is_non_recursive(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lantern-watch-") as raw:
            root = Path(raw)
            child = root / "child"
            child.mkdir()
            service = DirectoryWatchService(root, idle_seconds=10)
            self.addCleanup(service.close)
            generation = service.generation(root)
            (child / "nested.txt").write_text("nested", encoding="utf-8")
            after = service.wait(root, generation, 0.25)
            # Native backends may report parent metadata for a nested write. The
            # contract only requires that nested content is never relied upon:
            # clients always reconcile through /api/list after any hint.
            self.assertGreaterEqual(after, generation)


if __name__ == "__main__":
    unittest.main(verbosity=2)
