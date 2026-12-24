"""Isolated real-browser Explorer move and operation-center acceptance."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.environ.get("LANTERN_E2E") == "1", "set LANTERN_E2E=1")
class GalleryOperationsE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright

        cls.temp = tempfile.TemporaryDirectory(prefix="lantern-gallery-operations-")
        cls.tmp = Path(cls.temp.name)
        cls.root = cls.tmp / "files"
        cls.dest = cls.root / "dest"
        cls.dest.mkdir(parents=True)
        cls.payload = {
            "move-success.txt": b"success\x00bytes\n",
            "cancel-me.txt": b"cancel source\n",
            "keep-both.txt": b"keep source\n",
        }
        cls.existing = {
            "cancel-me.txt": b"cancel target\n",
            "keep-both.txt": b"keep target\n",
        }
        for name, data in cls.payload.items():
            (cls.root / name).write_bytes(data)
        for name, data in cls.existing.items():
            (cls.dest / name).write_bytes(data)
        cls.cache = cls.tmp / "cache"
        cls.work = cls.tmp / ".lantern-work"
        cls.sessions = cls.tmp / ".pi-sessions"
        cls.env = dict(os.environ)
        cls.env.update(LANTERN_CACHE_DIR=str(cls.cache), LANTERN_WORK_DIR=str(cls.work),
                       LANTERN_PI_SESSION_DIR=str(cls.sessions))
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            cls.port = sock.getsockname()[1]
        cls.base = "http://127.0.0.1:" + str(cls.port)
        config = cls.tmp / "config.yaml"
        config.write_text("\n".join([
            'root: "' + cls.root.as_posix() + '"', "port: " + str(cls.port),
            'host: "127.0.0.1"', 'title: "Explorer operation E2E"',
            'cache_dir: "' + cls.cache.as_posix() + '"', "terminal_enabled: false",
            'default_view: "list"',
        ]) + "\n", encoding="utf-8")
        cls.log_path = cls.tmp / "server.log"
        cls.log = open(cls.log_path, "w", encoding="utf-8")
        cls.server = subprocess.Popen([sys.executable, str(ROOT / "main.py"), "--config", str(config)],
                                      cwd=ROOT, env=cls.env, stdout=cls.log, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 20
        while True:
            try:
                with urllib.request.urlopen(cls.base + "/api/info", timeout=1) as response:
                    if response.status == 200:
                        break
            except OSError:
                if cls.server.poll() is not None or time.monotonic() >= deadline:
                    cls.log.flush()
                    raise RuntimeError(cls.log_path.read_text(encoding="utf-8"))
                time.sleep(.1)
        cls.pw = sync_playwright().start()
        cls.channel = os.environ.get("LANTERN_E2E_CHANNEL", "bundled-chromium")
        opts = {"headless": True}
        if os.environ.get("LANTERN_E2E_CHANNEL"):
            opts["channel"] = os.environ["LANTERN_E2E_CHANNEL"]
        cls.browser = cls.pw.chromium.launch(**opts)
        cls.artifacts = Path(os.environ["LANTERN_E2E_ARTIFACTS"])
        cls.artifacts.mkdir(parents=True, exist_ok=True)

    @classmethod
    def _pi_pids(cls):
        if os.name != "nt":
            return []
        needle = str(cls.sessions).replace("'", "''")
        script = ("$n='" + needle + "'; Get-CimInstance Win32_Process | "
                  "Where-Object { $_.Name -ieq 'node.exe' -and $_.CommandLine -and $_.CommandLine.Contains($n) } | "
                  "ForEach-Object { $_.ProcessId }")
        result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                                capture_output=True, text=True, timeout=10)
        if result.returncode:
            raise RuntimeError(result.stderr)
        return [int(x) for x in result.stdout.splitlines() if x.strip().isdigit()]

    @classmethod
    def tearDownClass(cls):
        errors = []
        try:
            cls.browser.close()
            cls.pw.stop()
        except Exception as exc:
            errors.append(str(exc))
        if cls.server.poll() is None:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(cls.server.pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                cls.server.terminate()
        try:
            cls.server.wait(timeout=8)
        except subprocess.TimeoutExpired:
            cls.server.kill()
            cls.server.wait(timeout=5)
        killed, remaining = [], []
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            remaining = cls._pi_pids()
            if not remaining:
                break
            for pid in remaining:
                killed.append(pid)
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(.1)
        remaining = cls._pi_pids()
        cls.log.close()
        with socket.socket() as sock:
            port_closed = sock.connect_ex(("127.0.0.1", cls.port)) != 0
        temp_path = str(cls.tmp)
        shutil.rmtree(cls.tmp)
        cleanup = {"server_pid": cls.server.pid, "server_stopped": cls.server.poll() is not None,
                   "port": cls.port, "port_closed": port_closed, "pi_pids_killed": sorted(set(killed)),
                   "remaining_pi_pids": remaining, "temp_root": temp_path,
                   "temp_root_removed": not cls.tmp.exists(), "cleanup_errors": errors}
        cleanup["cleanup_verified"] = (cleanup["server_stopped"] and port_closed and not remaining
                                       and cleanup["temp_root_removed"] and not errors)
        (cls.artifacts / "process-cleanup.json").write_text(json.dumps(cleanup, indent=2), encoding="utf-8")
        meta_path = cls.artifacts / "explorer-move-conflict.json"
        if meta_path.exists():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["cleanup"] = cleanup
            meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        if not cleanup["cleanup_verified"]:
            raise RuntimeError(json.dumps(cleanup))

    def setUp(self):
        self.context = self.browser.new_context(viewport={"width": 1360, "height": 900})
        self.context.tracing.start(screenshots=True, snapshots=True, sources=True)
        self.page = self.context.new_page()
        self.page.set_default_timeout(10000)
        self.page_errors, self.console_errors, self.failed_requests, self.bad_responses = [], [], [], []
        self.op_requests, self.op_responses = [], []
        self.page.on("pageerror", lambda e: self.page_errors.append(str(e)))
        self.page.on("console", lambda m: self.console_errors.append(m.text) if m.type == "error" else None)
        self.page.on("requestfailed", lambda r: self.failed_requests.append({"url": r.url, "failure": str(r.failure)}))
        self.page.on("request", self.record_request)
        self.page.on("response", self.record_response)
        self.started = time.time()
        self.page.goto(self.base + "/", wait_until="domcontentloaded")
        self.page.locator("#grid .card[data-rel='dest']").wait_for(state="visible")

    def record_request(self, request):
        if "/api/operations" in request.url:
            self.op_requests.append({"method": request.method, "url": request.url, "post_data": request.post_data})

    def record_response(self, response):
        if response.status >= 400:
            self.bad_responses.append({"url": response.url, "status": response.status})
        if "/api/operations" in response.url:
            try:
                body = response.json()
            except Exception:
                body = None
            self.op_responses.append({"url": response.url, "status": response.status, "body": body})

    def tearDown(self):
        try:
            self.page.screenshot(path=str(self.artifacts / "explorer-move-conflict.png"), full_page=True)
        finally:
            self.context.tracing.stop(path=str(self.artifacts / "explorer-move-conflict.trace.zip"))
            self.context.close()
        metadata = {
            "test": self._testMethodName, "browser_channel": self.channel,
            "browser_version": self.browser.version, "viewport": {"width": 1360, "height": 900},
            "head": os.environ.get("LANTERN_TEST_HEAD", "UNSET"),
            "test_file_sha256": os.environ.get("LANTERN_TEST_SHA", "UNSET"),
            "worktree_fingerprint": os.environ.get("LANTERN_TEST_WORKTREE_FINGERPRINT", "UNSET"),
            "temp_root": str(self.tmp), "file_root": str(self.root), "work_dir": str(self.work),
            "cache_dir": str(self.cache), "pi_session_dir": str(self.sessions), "port": self.port,
            "operation_requests": self.op_requests, "operation_responses": self.op_responses,
            "page_errors": self.page_errors, "console_errors": self.console_errors,
            "failed_requests": self.failed_requests, "bad_responses": self.bad_responses,
            "assertions": getattr(self, "assertions", {}),
        }
        (self.artifacts / "explorer-move-conflict.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        self.assertEqual(self.page_errors, [])
        self.assertEqual(self.console_errors, [])
        self.assertEqual(self.failed_requests, [])
        self.assertEqual(self.bad_responses, [])

    def move_by_keyboard(self, name):
        card = self.page.locator(".card[data-rel='" + name + "']")
        card.wait_for(state="visible")
        card.locator(".check").click()
        self.page.keyboard.press("Control+x")
        self.page.locator(".card[data-rel='dest'] .card-main").click()
        self.page.wait_for_function("() => window.currentPath?.() === 'dest'")
        with self.page.expect_response(lambda r: r.url.endswith("/api/operations/move")
                                       and r.request.method == "POST") as info:
            self.page.keyboard.press("Control+v")
            # A move asks first (owner 2026-12-20): confirm it in the page.
            ask = self.page.locator("dialog.ask-dialog")
            ask.wait_for()
            ask.locator(".btn.primary").click()
        response = info.value
        self.assertEqual(response.status, 202, response.text())
        operation = response.json()["operation"]
        self.assertEqual(operation["command"]["kind"], "move")
        self.assertEqual(operation["command"]["sources"], [name])
        self.assertEqual(operation["command"]["destination"], "dest")
        self.assertEqual(operation["command"]["conflict"], "ask")
        return str(operation["id"])

    def row(self, operation_id):
        return self.page.locator("#operationsList .operation-row[data-operation-id='" + operation_id + "']")

    def wait_ui(self, operation_id, label):
        # A finished copy or move no longer forces the panel open; look at it on purpose.
        if not self.page.locator("#operationsPanel:not(.hidden)").count():
            self.page.evaluate("window.LanternOperations.open()")
        self.row(operation_id).wait_for(state="visible")
        self.page.wait_for_function(
            "({id,label}) => document.querySelector('#operationsList .operation-row[data-operation-id=\"'+id+'\"] .operation-state')?.textContent.trim().startsWith(label)",
            arg={"id": operation_id, "label": label}, timeout=15000)

    def operation(self, operation_id):
        url = self.base + "/api/operations?id=" + urllib.parse.quote(operation_id)
        deadline, last = time.monotonic() + 15, {}
        while time.monotonic() < deadline:
            with urllib.request.urlopen(url, timeout=2) as response:
                last = json.loads(response.read().decode("utf-8"))["operation"]
            if last["state"] in {"completed", "cancelled", "failed", "interrupted", "waiting_conflict"}:
                return last
            time.sleep(.05)
        self.fail("operation did not reach decision/terminal state: " + repr(last))

    def back_root(self):
        # Close the operation-center backdrop before using the visible parent breadcrumb.
        close = self.page.locator("#operationsCloseBtn")
        if close.is_visible():
            close.click()
        self.page.locator("#operationsBackdrop").wait_for(state="hidden")
        # A full reload restores the persisted active Explorer tab (still at dest).
        # Use the Back tile (first tile of the grid) so the actual SPA navigation path is tested.
        back = self.page.locator("#grid .card.special-back").first
        back.wait_for(state="visible")
        with self.page.expect_response(
            lambda response: "/api/list?" in response.url
            and urllib.parse.parse_qs(urllib.parse.urlsplit(response.url).query).get("path", [""])[0] == ""
            and response.request.method == "GET",
            timeout=10000,
        ) as response_info:
            back.click()
        response = response_info.value
        self.assertEqual(response.status, 200, response.text())
        self.page.wait_for_function("() => window.currentPath?.() === ''")
        self.page.locator("#grid .card[data-rel='dest']").wait_for(state="visible")

    def test_explorer_move_and_conflict_cancel_keep_both(self):
        self.assertions = {}
        move_id = self.move_by_keyboard("move-success.txt")
        self.wait_ui(move_id, "Completed")
        moved = self.operation(move_id)
        self.assertEqual(moved["result"]["moved"], ["dest/move-success.txt"])
        self.assertEqual(moved["result"]["skipped"], [])
        self.assertFalse((self.root / "move-success.txt").exists())
        self.assertEqual((self.dest / "move-success.txt").read_bytes(), self.payload["move-success.txt"])
        self.assertions["move"] = {"id": move_id, "state": moved["state"], "moved": moved["result"]["moved"]}

        self.back_root()
        cancel_id = self.move_by_keyboard("cancel-me.txt")
        self.wait_ui(cancel_id, "Needs a decision")
        waiting = self.operation(cancel_id)
        self.assertEqual(waiting["state"], "waiting_conflict")
        self.assertEqual(waiting["conflict"]["target"], "dest/cancel-me.txt")
        source, target = self.root / "cancel-me.txt", self.dest / "cancel-me.txt"
        self.assertEqual(source.read_bytes(), self.payload["cancel-me.txt"])
        self.assertEqual(target.read_bytes(), self.existing["cancel-me.txt"])
        with self.page.expect_response(lambda r: r.url.endswith("/api/operations/cancel")
                                       and r.request.method == "POST"):
            self.row(cancel_id).get_by_role("button", name="Cancel").click()
        self.wait_ui(cancel_id, "Cancelled")
        cancelled = self.operation(cancel_id)
        self.assertEqual(cancelled["state"], "cancelled")
        self.assertEqual(source.read_bytes(), self.payload["cancel-me.txt"])
        self.assertEqual(target.read_bytes(), self.existing["cancel-me.txt"])
        self.assertions["conflict_cancel"] = {"id": cancel_id, "state": cancelled["state"],
                                              "source_unchanged": True, "target_unchanged": True}

        self.back_root()
        keep_id = self.move_by_keyboard("keep-both.txt")
        self.wait_ui(keep_id, "Needs a decision")
        self.assertEqual(self.operation(keep_id)["state"], "waiting_conflict")
        source, target = self.root / "keep-both.txt", self.dest / "keep-both.txt"
        self.assertEqual(source.read_bytes(), self.payload["keep-both.txt"])
        self.assertEqual(target.read_bytes(), self.existing["keep-both.txt"])
        with self.page.expect_response(lambda r: r.url.endswith("/api/operations/resolve")
                                       and r.request.method == "POST"):
            self.row(keep_id).get_by_role("button", name="Keep both").click()
        self.wait_ui(keep_id, "Completed")
        kept = self.operation(keep_id)
        moved_paths = kept["result"]["moved"]
        self.assertEqual(len(moved_paths), 1)
        moved_path = moved_paths[0]
        self.assertTrue(moved_path.startswith("dest/"))
        self.assertNotEqual(moved_path, "dest/keep-both.txt")
        self.assertNotIn("%", moved_path)
        new_target = self.root.joinpath(*moved_path.split("/"))
        self.assertFalse(source.exists())
        self.assertEqual(target.read_bytes(), self.existing["keep-both.txt"])
        self.assertEqual(new_target.read_bytes(), self.payload["keep-both.txt"])
        expected = {"move-success.txt", "cancel-me.txt", "keep-both.txt", Path(moved_path).name}
        self.assertEqual({p.name for p in self.dest.iterdir()}, expected)
        staging = [str(p.relative_to(self.root)) for p in self.root.rglob("*") if p.name.startswith(".lantern-op-")]
        self.assertEqual(staging, [])
        self.assertions["keep_both"] = {"id": keep_id, "state": kept["state"], "moved": moved_paths,
                                        "source_absent": True, "old_target_unchanged": True,
                                        "new_target_matches": True, "orphan_staging": staging}


if __name__ == "__main__":
    unittest.main()
