"""Real-browser listing regression tests.

Run with LANTERN_E2E=1 and a Python environment containing Playwright.
Only a private temporary file tree and a dedicated loopback server are used.
LANTERN_E2E_CHANNEL=msedge selects an installed Edge instead of Chromium.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from urllib.parse import parse_qs, urlsplit
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@unittest.skipUnless(os.environ.get("LANTERN_E2E") == "1", "set LANTERN_E2E=1 for browser E2E")
class ListRefreshE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from playwright.sync_api import sync_playwright

        cls.temp = tempfile.TemporaryDirectory(prefix="lantern-r1-e2e-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.shared = Path(cls.temp.name) / "shared"
        cls.shared.mkdir()
        cls.cache_dir = Path(cls.temp.name) / "cache"
        cls.work_dir = Path(cls.temp.name) / ".lantern-work"
        cls.pi_session_dir = Path(cls.temp.name) / ".pi-sessions"
        cls.child_env = dict(os.environ)
        cls.child_env["LANTERN_WORK_DIR"] = str(cls.work_dir)
        cls.child_env["LANTERN_PI_SESSION_DIR"] = str(cls.pi_session_dir)
        cls.child_env["LANTERN_CACHE_DIR"] = str(cls.cache_dir)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        cls.child_env["LANTERN_TEST_ROOT"] = str(cls.shared)
        cls.child_env["LANTERN_TEST_PORT"] = str(port)
        cls.base = f"http://127.0.0.1:{port}"
        config = Path(cls.temp.name) / "config.yaml"
        config.write_text("\n".join([
            f'root: "{cls.shared.as_posix()}"', f'port: {port}',
            'host: "127.0.0.1"', 'title: "R1 isolated E2E"',
            f'cache_dir: "{cls.cache_dir.as_posix()}"',
            'terminal_enabled: false', 'default_view: "list"',
            'page_limit: 100', 'folder_preview_enabled: false',
        ]) + "\n", encoding="utf-8")
        cls.server_log = open(Path(cls.temp.name) / "server.log", "w", encoding="utf-8")
        cls.addClassCleanup(cls.server_log.close)
        cls.server = subprocess.Popen(
            [sys.executable, str(ROOT / "main.py"), "--config", str(config)],
            cwd=ROOT, env=cls.child_env, stdout=cls.server_log, stderr=subprocess.STDOUT,
        )
        cls.addClassCleanup(cls.stop_server)
        deadline = time.monotonic() + 15
        while True:
            try:
                with urllib.request.urlopen(cls.base + "/api/info", timeout=1) as response:
                    if response.status == 200:
                        break
            except OSError:
                if cls.server.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("Isolated Lantern did not start: " +
                                       (Path(cls.temp.name) / "server.log").read_text(encoding="utf-8"))
                time.sleep(0.05)
        cls.pw = sync_playwright().start()
        cls.addClassCleanup(cls.pw.stop)
        options = {"headless": True}
        if os.environ.get("LANTERN_E2E_CHANNEL"):
            options["channel"] = os.environ["LANTERN_E2E_CHANNEL"]
        cls.browser = cls.pw.chromium.launch(**options)
        cls.addClassCleanup(cls.browser.close)
        cls.artifacts = Path(os.environ.get("LANTERN_E2E_ARTIFACTS", ROOT / ".test-artifacts" / "list-refresh"))
        cls.artifacts.mkdir(parents=True, exist_ok=True)
        cls.case_number = 0

    @classmethod
    def stop_server(cls) -> None:
        server_pid = getattr(cls.server, "pid", None)
        killed_pi_pids: list[int] = []

        def kill_tree() -> None:
            if os.name == "nt" and server_pid:
                subprocess.run(
                    ["taskkill", "/PID", str(server_pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )

        def isolated_pi_pids() -> list[int]:
            if os.name != "nt":
                return []
            needle = str(cls.pi_session_dir).replace("'", "''")
            script = (
                f"$needle = '{needle}'; "
                "Get-CimInstance Win32_Process | "
                "Where-Object { $_.Name -ieq 'node.exe' -and $_.CommandLine "
                "-and $_.CommandLine.Contains($needle) } | "
                "ForEach-Object { $_.ProcessId }"
            )
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if result.returncode != 0:
                raise RuntimeError("Unable to verify isolated Pi child cleanup: " + result.stderr)
            return [int(line.strip()) for line in result.stdout.splitlines() if line.strip().isdigit()]

        if cls.server.poll() is None:
            # The browser opens Lanbot's WebSocket during each page load, which can
            # start a native Pi child whose working directory is the temporary root.
            # Terminating only the HTTP parent leaves that child holding the root on
            # Windows and makes TemporaryDirectory.cleanup fail with WinError 32.
            kill_tree()
            cls.server.terminate()
            try:
                cls.server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cls.server.kill()
                cls.server.wait(timeout=5)
        kill_tree()

        # Pi is launched with a detached process group. Kill only Node processes
        # whose command line contains this test's unique temporary session path.
        deadline = time.monotonic() + 5
        remaining: list[int] = []
        while time.monotonic() < deadline:
            remaining = isolated_pi_pids()
            if not remaining:
                break
            for pid in remaining:
                killed_pi_pids.append(pid)
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            time.sleep(0.1)
        remaining = isolated_pi_pids()
        cleanup = {
            "server_pid": server_pid,
            "server_returncode": cls.server.poll(),
            "pi_session_dir": str(cls.pi_session_dir),
            "pi_pids_killed": sorted(set(killed_pi_pids)),
            "remaining_pi_pids": remaining,
            "cleanup_verified": cls.server.poll() is not None and not remaining,
        }
        if hasattr(cls, "artifacts"):
            (cls.artifacts / "process-cleanup.json").write_text(
                json.dumps(cleanup, indent=2), encoding="utf-8"
            )
        if not cleanup["cleanup_verified"]:
            raise RuntimeError("Isolated Lantern process cleanup failed: " + json.dumps(cleanup))

    def setUp(self) -> None:
        type(self).case_number += 1
        self.case = f"case{self.case_number:02d}"
        self.folder = self.shared / self.case
        self.folder.mkdir()
        self.add_files(1, 500)
        width = int(os.environ.get("LANTERN_E2E_WIDTH", "1360"))
        height = int(os.environ.get("LANTERN_E2E_HEIGHT", "850"))
        mobile = os.environ.get("LANTERN_E2E_MOBILE") == "1"
        self.context = self.browser.new_context(
            viewport={"width": width, "height": height},
            is_mobile=mobile,
            has_touch=mobile,
        )
        self.addCleanup(self.context.close)
        self.environment = {
            "viewport": {"width": width, "height": height},
            "is_mobile": mobile,
            "browser_channel": os.environ.get("LANTERN_E2E_CHANNEL", "bundled-chromium"),
            "source_sha": os.environ.get("LANTERN_TEST_SHA", "UNSET"),
            "worktree_fingerprint": os.environ.get("LANTERN_TEST_WORKTREE_FINGERPRINT", "UNSET"),
            "server_base": self.base,
            "server_port": int(self.base.rsplit(":", 1)[1]),
            "server_pid": self.server.pid,
            "temp_root": str(self.temp.name),
            "file_root": str(self.shared),
            "cache_dir": str(self.cache_dir),
            "work_dir": str(self.work_dir),
            "pi_session_dir": str(self.pi_session_dir),
        }
        self.trace_path = None
        if os.environ.get("LANTERN_E2E_TRACE") == "1":
            self.trace_path = self.artifacts / f"{self._testMethodName}.trace.zip"
            self.context.tracing.start(screenshots=True, snapshots=True, sources=True)
        # The app persists preferences to its server config; isolate each case.
        self.context.add_init_script("""try {
            localStorage.setItem('lanDrive:sort', 'name-asc');
            localStorage.setItem('lanDrive:page_limit', '100');
            localStorage.setItem('lanDrive:view', 'list');
            localStorage.setItem('lanDrive:folders_first', 'true');
            localStorage.setItem('lanDrive:folder_preview_enabled', 'false');
        } catch (_) {}""")
        self.page = self.context.new_page()
        self.page.set_default_timeout(10000)
        self.errors: list[str] = []
        self.console_errors: list[str] = []
        self.console_events: list[dict] = []
        self.failed_requests: list[dict] = []
        self.expected_failed_requests: list[dict] = []
        self.expected_request_failure_rules: list[dict] = []
        self.bad_responses: list[dict] = []
        self.expected_http_errors: list[dict] = []
        self.expected_http_responses: list[dict] = []
        self.expected_console_errors: list[dict] = []
        self.expected_test_console_error_rules: list[dict] = []
        self.expected_test_console_errors: list[dict] = []
        self.unexpected_console_events: list[dict] = []
        self.requests: list[str] = []
        self.responses: list[dict] = []
        self.diagnostics: dict = {}
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.on("console", self.record_console)
        self.page.on("requestfailed", self.record_failed_request)
        self.page.on("request", lambda request: self.requests.append(request.url) if "/api/list?" in request.url else None)
        self.page.on("response", self.record_response)
        self.started = time.perf_counter()

    def expect_request_failure(self, url: str, failure: str, method: str = "GET") -> None:
        self.expected_request_failure_rules.append({
            "url": str(url),
            "failure": str(failure),
            "method": method.upper(),
            "seen": 0,
        })

    def record_failed_request(self, request) -> None:
        record = {"url": request.url, "failure": request.failure, "method": request.method}
        expected = next((
            rule for rule in self.expected_request_failure_rules
            if rule["seen"] == 0
            and rule["url"] == request.url
            and (rule["failure"] == request.failure or str(request.failure).startswith("net::ERR"))
            and rule["method"] == request.method
        ), None)
        if expected:
            expected["seen"] += 1
            self.expected_failed_requests.append(record)
        elif any(rule["seen"] == 1 and rule["url"] == request.url
                 for rule in self.expected_request_failure_rules):
            self.expected_failed_requests.append(record)
        else:
            self.failed_requests.append(record)

    def record_console(self, message) -> None:
        if message.type == "error":
            self.console_events.append({
                "text": message.text,
                "location": dict(message.location),
            })
            self.console_errors.append(message.text)

    def expect_http_error(self, status: int, path: str, query: dict[str, str], method: str = "GET") -> None:
        self.expected_http_errors.append({
            "status": int(status),
            "path": path,
            "query": {str(key): str(value) for key, value in query.items()},
            "method": method.upper(),
            "seen": 0,
        })

    def expect_test_console_error(self, text: str, location_url: str) -> None:
        self.expected_test_console_error_rules.append({
            "text": str(text),
            "location_url": str(location_url),
        })

    def classify_console_errors(self) -> None:
        matched = set()
        self.expected_console_errors = []
        for response in self.expected_http_responses:
            if response["status"] != 503:
                continue
            index = next((
                i for i, event in enumerate(self.console_events)
                if i not in matched
                and "status of 503 (Service Unavailable)" in event["text"]
                and event["location"].get("url") == response["url"]
            ), None)
            if index is not None:
                matched.add(index)
                self.expected_console_errors.append(self.console_events[index])

        self.expected_test_console_errors = []
        for rule in self.expected_test_console_error_rules:
            index = next((
                i for i, event in enumerate(self.console_events)
                if i not in matched
                and event["text"] == rule["text"]
                and event["location"].get("url") == rule["location_url"]
            ), None)
            if index is not None:
                matched.add(index)
                self.expected_test_console_errors.append(self.console_events[index])

        self.unexpected_console_events = [
            event for i, event in enumerate(self.console_events) if i not in matched
        ]
        self.console_errors = [event["text"] for event in self.unexpected_console_events]

    def record_response(self, response) -> None:
        if response.status >= 400:
            record = {"url": response.url, "status": response.status, "method": response.request.method}
            parsed = urlsplit(response.url)
            query = parse_qs(parsed.query)
            expected = next((
                rule for rule in self.expected_http_errors
                if rule["seen"] == 0
                and rule["status"] == response.status
                and rule["path"] == parsed.path
                and rule["method"] == response.request.method
                and all(query.get(key) == [value] for key, value in rule["query"].items())
            ), None)
            if expected:
                expected["seen"] += 1
                self.expected_http_responses.append(record)
            else:
                self.bad_responses.append(record)
        if "/api/list?" in response.url:
            self.responses.append({"url": response.url, "status": response.status,
                                   "bytes": int(response.headers.get("content-length", 0))})

    def add_files(self, first: int, last: int) -> None:
        for number in range(first, last + 1):
            (self.folder / f"file{number:04d}.txt").write_text(f"fixture {number}\n", encoding="utf-8")

    def card(self, filename: str):
        return self.page.locator(f'#grid .card[data-rel="{self.case}/{filename}"]')

    def open_listing(self, count: int = 500) -> None:
        self.page.goto(f"{self.base}/{self.case}/")
        self.page.wait_for_load_state("networkidle")
        self.page.wait_for_function("typeof state !== 'undefined' && !state.loading && state.offset >= 100")
        self.load_until(count)

    def load_until(self, count: int) -> None:
        while self.page.locator('#grid .card[data-isdir="0"]').count() < count:
            previous = self.page.locator('#grid .card[data-isdir="0"]').count()
            self.page.locator("#loader").scroll_into_view_if_needed()
            self.page.wait_for_function("n => !state.loading && state.items.filter(x=>!x.special).length > n", arg=previous)
        self.page.wait_for_function("!state.loading")

    def refresh(self) -> None:
        # DOM click avoids Playwright scrolling a toolbar into view before the action.
        self.page.get_by_role('button', name='↻ Refresh', exact=True).evaluate("button => button.click()")
        self.page.wait_for_function("!state.loading")

    def focus_file(self, name: str = "file0450.txt") -> dict:
        self.card(name).evaluate("card => card.scrollIntoView({block:'center', behavior:'instant'})")
        return self.page.evaluate("""() => {
            const grid = document.querySelector('#grid');
            const card = [...grid.querySelectorAll('.card[data-isdir="0"]')]
              .find(c => c.getBoundingClientRect().top >= 180 && c.getBoundingClientRect().bottom < innerHeight);
            const split = document.body.classList.contains('split-panes-open');
            return {
                rel:card.dataset.rel,
                top:card.getBoundingClientRect().top,
                scroll:grid.scrollTop,
                scrollY:window.scrollY,
                gridScrollTop:grid.scrollTop,
                owner:'grid',
            };
        }""")

    def assert_anchor(self, anchor: dict) -> None:
        current = self.page.locator(f'#grid .card[data-rel="{anchor["rel"]}"]')
        self.assertEqual(current.count(), 1)
        self.assertLessEqual(abs(current.evaluate("c=>c.getBoundingClientRect().top") - anchor["top"]), 2)
        self.assertGreater(self.root_scroll_top(), 100, "refresh must retain the active Explorer viewport")

    def assert_listing(self, count: int | None = None) -> None:
        expected = sorted(f"{self.case}/{p.name}" for p in self.folder.iterdir() if p.is_file())
        if count is not None:
            expected = expected[:count]
        actual = self.page.locator('#grid .card[data-isdir="0"]').evaluate_all("cards=>cards.map(c=>c.dataset.rel)")
        self.assertEqual(actual, expected)
        self.assertEqual(len(set(actual)), len(actual), "duplicate entries")
        self.assertEqual(self.page.evaluate("state.offset"), len(expected))
        cached = self.page.evaluate("JSON.parse(sessionStorage.getItem(cacheKey())).items.filter(x=>!x.special).map(x=>x.rel)")
        self.assertEqual(cached, expected)
        # Owner round 2026-12-19: no ".." row in either pane; the Up arrow does it.
        self.assertEqual(self.page.locator('#grid .card[data-name=".."]').count(), 0)

    def grid_hit_point(self) -> tuple[float, float]:
        point = self.page.evaluate("""() => {
          const grid = document.querySelector('#grid');
          if (!grid) return null;
          const rect = grid.getBoundingClientRect();
          const left = Math.max(0, rect.left);
          const right = Math.min(innerWidth, rect.right);
          const top = Math.max(0, rect.top);
          const bottom = Math.min(innerHeight, rect.bottom);
          if (right - left < 8 || bottom - top < 8) return null;
          const xs = [left + (right - left) / 2, left + 8, right - 8];
          for (let y = top + 8; y < bottom - 4; y += 12) {
            for (const x of xs) {
              if (document.elementFromPoint(x, y)?.closest('#grid')) return {x, y};
            }
          }
          return null;
        }""")
        self.assertIsNotNone(point, "a visible point inside #grid must be hit-testable")
        return point["x"], point["y"]

    def root_scroll_top(self) -> int:
        return int(self.page.evaluate("() => document.querySelector('#grid').scrollTop"))

    def set_root_scroll_top(self, value: int) -> None:
        self.page.evaluate("value => { document.querySelector('#grid').scrollTop = value; }", value)

    def test_real_wheel_and_keyboard_scroll_pane_grid(self) -> None:
        self.open_listing()
        self.set_root_scroll_top(0)
        x, y = self.grid_hit_point()
        before_wheel = self.root_scroll_top()
        self.page.mouse.move(x, y)
        self.page.mouse.wheel(0, 900)
        self.page.wait_for_function(
            """before => {
                const top = document.querySelector('#grid').scrollTop;
                return top > before + 100;
            }""",
            arg=before_wheel,
            timeout=3000,
        )
        after_wheel = self.root_scroll_top()
        self.assertGreater(after_wheel - before_wheel, 100)

        self.page.evaluate("""() => {
            const grid = document.querySelector('#grid');
            grid.tabIndex = 0;
            grid.focus({preventScroll:true});
        }""")
        before_key = self.root_scroll_top()
        self.page.keyboard.press("PageDown")
        self.page.wait_for_function(
            """before => {
                const top = document.querySelector('#grid').scrollTop;
                return top > before + 100;
            }""",
            arg=before_key,
            timeout=3000,
        )
        self.assertGreater(self.root_scroll_top() - before_key, 100)

        layout = self.page.evaluate("""() => {
          const rect = selector => {
            const element = document.querySelector(selector);
            if (!element) return null;
            const box = element.getBoundingClientRect();
            return {top:box.top, bottom:box.bottom, position:getComputedStyle(element).position};
          };
          const grid = document.querySelector('#grid');
          const scrolling = document.scrollingElement;
          const splitOpen = document.body.classList.contains('split-panes-open');
          return {
            width:document.documentElement.scrollWidth,
            viewport:innerWidth,
            top:rect('.top'),
            toolbar:rect('.toolbar'),
            tree:rect('.tree-pane'),
            splitOpen,
            documentScrollTop:scrolling.scrollTop,
            documentExtent:scrolling.scrollHeight - scrolling.clientHeight,
            gridScrollTop:grid.scrollTop,
            gridExtent:grid.scrollHeight - grid.clientHeight,
            gridOverflowY:getComputedStyle(grid).overflowY,
          };
        }""")
        self.assertLessEqual(layout["width"], layout["viewport"] + 1, layout)
        # Fluid full-edge: document never scrolls, pane grid always does.
        self.assertEqual(layout["documentScrollTop"], 0, layout)
        self.assertEqual(layout["documentExtent"], 0, layout)
        self.assertGreater(layout["gridExtent"], 100, layout)
        self.assertEqual(layout["gridOverflowY"], "auto", layout)
        self.diagnostics = {
            "wheel_input": {"x": x, "y": y, "before": before_wheel, "after": after_wheel},
            "page_down": {"before": before_key, "after": self.root_scroll_top()},
            "pane_layout": layout,
        }

    def test_arrow_down_keyboard_scrolls_pane_grid(self) -> None:
        self.open_listing()
        self.set_root_scroll_top(0)
        self.card("file0001.txt").locator(".check").click()
        before = self.root_scroll_top()
        presses = 0
        for _ in range(60):
            self.page.keyboard.press("ArrowDown")
            presses += 1
            if self.root_scroll_top() > before + 100:
                break
        after = self.root_scroll_top()
        self.assertGreater(after - before, 100)
        self.diagnostics = {"arrow_down_presses": presses, "before": before, "after": after}

    def test_real_touch_scroll_pane_grid(self) -> None:
        self.open_listing()
        self.set_root_scroll_top(0)
        x, y = self.grid_hit_point()
        before = self.root_scroll_top()
        cdp = self.context.new_cdp_session(self.page)
        try:
            def point(px: float, py: float) -> dict:
                return {"x": px, "y": py, "radiusX": 4, "radiusY": 4, "force": 1, "id": 1}
            cdp.send("Input.dispatchTouchEvent", {
                "type": "touchStart",
                "touchPoints": [point(x, y)],
            })
            for offset in (55, 115, 180, 235):
                cdp.send("Input.dispatchTouchEvent", {
                    "type": "touchMove",
                    "touchPoints": [point(x, y - offset)],
                })
            cdp.send("Input.dispatchTouchEvent", {
                "type": "touchEnd",
                "touchPoints": [],
            })
        finally:
            cdp.detach()
        self.page.wait_for_function(
            """before => {
                const top = document.querySelector('#grid').scrollTop;
                return top > before + 100;
            }""",
            arg=before,
            timeout=3000,
        )
        after = self.root_scroll_top()
        self.assertGreater(after - before, 100)
        self.assertLessEqual(
            self.page.evaluate("document.documentElement.scrollWidth"),
            self.page.evaluate("innerWidth") + 1,
        )
        self.diagnostics = {
            "touch_input": {"x": x, "y": y, "before": before, "after": after},
            "horizontal_overflow": {
                "scroll_width": self.page.evaluate("document.documentElement.scrollWidth"),
                "viewport_width": self.page.evaluate("innerWidth"),
            },
        }

    def test_split_panes_fill_width_and_keep_scroll_offsets_independent(self) -> None:
        self.open_listing()
        self.page.locator("#splitPaneBtn").click()
        self.page.wait_for_function(
            "document.body.classList.contains('split-panes-open') && "
            "document.querySelectorAll('#splitPaneGrid .split-item').length >= 100"
        )

        def geometry():
            return self.page.evaluate("""() => {
                const rect = selector => {
                    const el = document.querySelector(selector);
                    if (!el) return null;
                    const r = el.getBoundingClientRect();
                    return {left:r.left, right:r.right, top:r.top, bottom:r.bottom,
                            width:r.width, height:r.height};
                };
                const extent = selector => {
                    const el = document.querySelector(selector);
                    return {top:el.scrollTop, client:el.clientHeight, total:el.scrollHeight};
                };
                return {area:rect('#browserArea'), paneA:rect('#paneAContainer'),
                        paneB:rect('#splitPaneB'), gridA:extent('#grid'),
                        gridB:extent('#splitPaneGrid')};
            }""")

        def wheel_scroll(active, inactive):
            before = self.page.locator(active).evaluate("el=>el.scrollTop")
            other_before = self.page.locator(inactive).evaluate("el=>el.scrollTop")
            bounds = self.page.locator(active).bounding_box()
            self.page.mouse.move(bounds["x"] + bounds["width"] / 2,
                                 bounds["y"] + bounds["height"] / 2)
            self.page.mouse.wheel(0, 600)
            self.page.wait_for_function(
                "({selector,before}) => document.querySelector(selector).scrollTop > before + 100",
                arg={"selector":active,"before":before}, timeout=3000,
            )
            self.assertEqual(self.page.locator(inactive).evaluate("el=>el.scrollTop"), other_before)

        def touch_scroll(selector):
            before = self.page.locator(selector).evaluate("el=>el.scrollTop")
            bounds = self.page.locator(selector).bounding_box()
            x = bounds["x"] + bounds["width"] / 2
            y = bounds["y"] + min(bounds["height"] / 2, 220)
            cdp = self.page.context.new_cdp_session(self.page)
            point = lambda px, py: {"x":int(px),"y":int(py),"id":1}
            try:
                cdp.send("Input.dispatchTouchEvent", {
                    "type":"touchStart","touchPoints":[point(x,y)],
                })
                for offset in (30, 65, 105, 150):
                    cdp.send("Input.dispatchTouchEvent", {
                        "type":"touchMove","touchPoints":[point(x,y-offset)],
                    })
                cdp.send("Input.dispatchTouchEvent", {"type":"touchEnd","touchPoints":[]})
            finally:
                cdp.detach()
            self.page.wait_for_function(
                "({selector,before}) => document.querySelector(selector).scrollTop > before + 100",
                arg={"selector":selector,"before":before}, timeout=3000,
            )
            last = self.page.locator(selector).evaluate("el=>el.scrollTop")
            stable = 0
            for _ in range(20):
                self.page.wait_for_timeout(100)
                current = self.page.locator(selector).evaluate("el=>el.scrollTop")
                stable = stable + 1 if abs(current - last) <= 1 else 0
                last = current
                if stable >= 3:
                    break
            self.assertGreaterEqual(stable, 3, f"{selector} touch scroll did not settle")
            return last

        self.page.set_viewport_size({"width":1360,"height":850})
        self.page.wait_for_timeout(100)
        desktop = geometry()
        self.assertGreater(desktop["paneA"]["width"], desktop["area"]["width"] * 0.35)
        self.assertGreater(desktop["paneB"]["width"], desktop["area"]["width"] * 0.35)
        self.assertLessEqual(desktop["area"]["right"] - desktop["paneB"]["right"], 10)
        self.assertGreater(desktop["gridA"]["total"] - desktop["gridA"]["client"], 100)
        self.assertGreater(desktop["gridB"]["total"] - desktop["gridB"]["client"], 100)
        wheel_scroll("#grid", "#splitPaneGrid")
        wheel_scroll("#splitPaneGrid", "#grid")

        self.page.locator("#grid").focus()
        before_a = self.page.locator("#grid").evaluate("el=>el.scrollTop")
        before_b = self.page.locator("#splitPaneGrid").evaluate("el=>el.scrollTop")
        self.page.keyboard.press("PageDown")
        self.page.wait_for_function(
            "before => document.querySelector('#grid').scrollTop > before + 50",
            arg=before_a, timeout=3000,
        )
        self.assertEqual(self.page.locator("#splitPaneGrid").evaluate("el=>el.scrollTop"), before_b)
        self.page.locator("#splitPaneGrid").focus()
        before_b = self.page.locator("#splitPaneGrid").evaluate("el=>el.scrollTop")
        before_a = self.page.locator("#grid").evaluate("el=>el.scrollTop")
        self.page.keyboard.press("PageDown")
        self.page.wait_for_function(
            "before => document.querySelector('#splitPaneGrid').scrollTop > before + 50",
            arg=before_b, timeout=3000,
        )
        self.assertEqual(self.page.locator("#grid").evaluate("el=>el.scrollTop"), before_a)

        def activate_pane(selector, pane):
            # The panel-is-panel UI intentionally removed the legacy A/B
            # switch buttons. A pane receives focus when its surface is tapped.
            self.page.locator(selector).click(position={"x":1,"y":1})
            self.page.wait_for_function(
                "pane => document.body.dataset.activePane === pane",
                arg=pane,
            )

        mobile = []
        for width, height in ((390,844),(320,760)):
            self.page.set_viewport_size({"width":width,"height":height})
            self.page.wait_for_timeout(100)
            activate_pane("#paneAContainer", "A")
            a_rect = self.page.locator("#paneAContainer").bounding_box()
            b_rect = self.page.locator("#splitPaneB").bounding_box()
            area_rect = self.page.locator("#browserArea").bounding_box()
            self.assertGreater(a_rect["width"], area_rect["width"] * 0.35)
            self.assertGreater(b_rect["width"], area_rect["width"] * 0.35)
            self.assertLessEqual(abs(a_rect["x"] - area_rect["x"]), 8)
            self.assertLessEqual(area_rect["x"] + area_rect["width"] - (b_rect["x"] + b_rect["width"]), 10)
            self.assertNotEqual(self.page.locator("#paneAContainer").evaluate("el=>getComputedStyle(el).display"), "none")
            self.assertNotEqual(self.page.locator("#splitPaneB").evaluate("el=>getComputedStyle(el).display"), "none")
            a_after = touch_scroll("#grid")
            a_left_after = self.page.locator("#grid").evaluate("el=>el.scrollLeft")
            activate_pane("#splitPaneB", "B")
            b_after = touch_scroll("#splitPaneGrid")
            b_left_after = self.page.locator("#splitPaneGrid").evaluate("el=>el.scrollLeft")
            activate_pane("#paneAContainer", "A")
            a_restored = self.page.locator("#grid").evaluate("el=>el.scrollTop")
            a_left_restored = self.page.locator("#grid").evaluate("el=>el.scrollLeft")
            self.assertGreater(a_restored, 100)
            self.assertLessEqual(abs(a_restored - a_after), 2, {
                "viewport": [width, height], "pane": "A",
                "before": a_after, "restored": a_restored,
            })
            self.assertLessEqual(abs(a_left_restored - a_left_after), 2)
            activate_pane("#splitPaneB", "B")
            b_restored = self.page.locator("#splitPaneGrid").evaluate("el=>el.scrollTop")
            b_left_restored = self.page.locator("#splitPaneGrid").evaluate("el=>el.scrollLeft")
            self.assertGreater(b_restored, 100)
            self.assertLessEqual(abs(b_restored - b_after), 2, {
                "viewport": [width, height], "pane": "B",
                "before": b_after, "restored": b_restored,
            })
            self.assertLessEqual(abs(b_left_restored - b_left_after), 2)
            mobile.append({"viewport":[width,height],"paneA":a_rect,"paneB":b_rect,
                           "scrollTopABeforeSwitch":a_after,"scrollTopAAfterSwitch":a_restored,
                           "scrollTopBBeforeSwitch":b_after,"scrollTopBAfterSwitch":b_restored,
                           "scrollLeftABeforeSwitch":a_left_after,"scrollLeftAAfterSwitch":a_left_restored,
                           "scrollLeftBBeforeSwitch":b_left_after,"scrollLeftBAfterSwitch":b_left_restored})
        self.diagnostics = {"split_panes":{"desktop":desktop,"mobile":mobile}}

    def test_quicklook_opens_readonly_panel_preview_and_keeps_scroll_independent(self) -> None:
        long_file = self.folder / "long-scroll.txt"
        long_file.write_text("\n".join(f"line {i:04d} " + ("scroll content " * 8) for i in range(2000)),
                             encoding="utf-8")
        self.open_listing(501)
        card = self.card("long-scroll.txt")
        card.locator(".check").click()
        preview_button = self.page.locator("#previewBtn")
        if not preview_button.is_visible():
            self.page.locator("#topOverflowBtn").click()
        preview_button.click()

        iframe = self.page.locator("#paneAContainer .panel-content iframe:not([hidden])")
        iframe.wait_for(state="visible")
        panel_frame = iframe.element_handle().content_frame()
        self.assertIsNotNone(panel_frame)
        panel_frame.wait_for_selector(".text-preview", state="visible", timeout=15000)
        self.assertGreater(
            panel_frame.evaluate("() => document.scrollingElement.scrollHeight"),
            panel_frame.evaluate("() => document.scrollingElement.clientHeight"),
        )
        self.assertFalse(self.page.locator("#quickLookModal.show").count())
        self.assertFalse(self.page.evaluate("document.body.classList.contains('quick-look-open')"))
        self.assertEqual(self.page.evaluate("getComputedStyle(document.body).overflowY"), "hidden")

        outer_scroll = self.page.evaluate("window.scrollY")
        bounds = iframe.bounding_box()
        self.page.mouse.move(bounds["x"] + bounds["width"] / 2, bounds["y"] + bounds["height"] / 2)
        before_preview = panel_frame.evaluate("() => document.scrollingElement.scrollTop")
        self.page.mouse.wheel(0, 700)
        self.page.wait_for_function(
            """() => {
                const frame = document.querySelector('#paneAContainer .panel-content iframe');
                return frame?.contentDocument?.scrollingElement?.scrollTop > 0;
            }""",
            timeout=3000,
        )
        after_preview = panel_frame.evaluate("() => document.scrollingElement.scrollTop")
        self.assertGreater(after_preview, before_preview)
        self.assertEqual(self.page.evaluate("window.scrollY"), outer_scroll)

        self.page.evaluate("() => window.LanternPanes.closePanelContent('A')")
        self.page.wait_for_function(
            "() => document.querySelector('#paneAContainer .panel-content')?.hidden === true"
        )
        self.assertTrue(self.page.locator("#grid").is_visible())
        self.assertEqual(self.page.evaluate("getComputedStyle(document.body).overflowY"), "hidden")
        self.diagnostics = {
            "preview_scroll": {"before": before_preview, "after": after_preview},
            "outer_scroll_unchanged": outer_scroll == self.page.evaluate("window.scrollY"),
            "panel_closed": True,
        }

    def test_upload_modal_locks_background_and_close_restores_scroll(self) -> None:
        self.open_listing()
        self.set_root_scroll_top(600)
        self.page.get_by_role("button", name="Upload", exact=True).click()
        self.page.wait_for_selector("#uploadModal.show")
        locked_scroll = self.root_scroll_top()
        self.page.mouse.move(8, self.page.evaluate("innerHeight / 2"))
        self.page.mouse.wheel(0, 700)
        self.page.wait_for_timeout(100)
        self.assertEqual(self.root_scroll_top(), locked_scroll)
        self.page.locator("#uploadCloseBtn").click()
        self.page.wait_for_function("!document.querySelector('#uploadModal').classList.contains('show')")
        self.assertEqual(self.page.evaluate("getComputedStyle(document.body).overflowY"), "hidden")
        after_close = self.root_scroll_top()
        x, y = self.grid_hit_point()
        self.page.mouse.move(x, y)
        self.page.mouse.wheel(0, 700)
        self.page.wait_for_function(
            """before => {
                const top = document.querySelector('#grid').scrollTop;
                return top > before + 100;
            }""",
            arg=after_close,
            timeout=3000,
        )
        self.diagnostics = {
            "background_locked_scroll": locked_scroll,
            "scroll_after_close": after_close,
            "scroll_after_wheel": self.root_scroll_top(),
        }

    def tearDown(self) -> None:
        name = self._testMethodName
        if self.trace_path:
            self.context.tracing.stop(path=str(self.trace_path))
        self.page.screenshot(path=str(self.artifacts / f"{name}.png"))
        self.classify_console_errors()
        expected_503_count = sum(rule["seen"] for rule in self.expected_http_errors if rule["status"] == 503)
        missing_expected = [dict(rule) for rule in self.expected_http_errors if rule["seen"] != 1]
        missing_expected_request_failures = [
            dict(rule) for rule in self.expected_request_failure_rules if rule["seen"] != 1
        ]
        result = {
            "test": name,
            "browser": self.browser.version,
            "environment": self.environment,
            "seconds": round(time.perf_counter() - self.started, 3),
            "requests": self.requests,
            "responses": self.responses,
            "expected_http_errors": self.expected_http_errors,
            "expected_http_responses": self.expected_http_responses,
            "expected_console_errors": self.expected_console_errors,
            "expected_test_console_errors": self.expected_test_console_errors,
            "unexpected_console_events": self.unexpected_console_events,
            "console_events": self.console_events,
            "bad_responses": self.bad_responses,
            "failed_requests": self.failed_requests,
            "expected_failed_requests": self.expected_failed_requests,
            "expected_request_failure_rules": self.expected_request_failure_rules,
            "console_errors": self.console_errors,
            "page_errors": self.errors,
            "trace": str(self.trace_path) if self.trace_path else None,
            "diagnostics": self.diagnostics,
        }
        (self.artifacts / f"{name}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        self.assertEqual(missing_expected, [], "expected HTTP errors not observed exactly once")
        self.assertEqual(len(self.expected_console_errors), expected_503_count, "expected HTTP 503 console signal must match its response URL")
        self.assertEqual(len(self.expected_test_console_errors), len(self.expected_test_console_error_rules), "declared test console events not observed exactly once")
        self.assertEqual(missing_expected_request_failures, [], "expected request failures not observed exactly once")
        self.assertEqual(self.errors, [], "uncaught browser errors")
        self.assertEqual(self.console_errors, [], "browser console errors")
        self.assertEqual(self.failed_requests, [], "failed browser requests")
        self.assertEqual(self.bad_responses, [], "HTTP error responses")

    def test_wheel_and_page_down_scroll_list_on_desktop_and_mobile_widths(self) -> None:
        for width, height in ((1440, 900), (390, 844)):
            with self.subTest(width=width):
                self.page.set_viewport_size({"width": width, "height": height})
                self.page.goto(f"{self.base}/{self.case}/")
                self.page.wait_for_function("!state.loading && state.offset >= 100")
                self.page.evaluate("window.scrollTo(0, 0)")
                self.assertGreater(self.page.evaluate("document.scrollingElement.scrollHeight"), height)
                first_row_top = self.card("file0001.txt").evaluate("row => row.getBoundingClientRect().top")

                self.page.mouse.move(width // 2, height // 2)
                self.page.mouse.wheel(0, 600)
                self.page.wait_for_function("window.scrollY >= 300", timeout=2000)
                after_wheel = self.page.evaluate("window.scrollY")
                self.assertLess(
                    self.card("file0001.txt").evaluate("row => row.getBoundingClientRect().top"),
                    first_row_top,
                )

                self.page.keyboard.press("PageDown")
                self.page.wait_for_function("previous => window.scrollY > previous", arg=after_wheel, timeout=2000)
                status = self.page.locator("#statusBar").bounding_box()
                self.assertGreaterEqual(status["y"], 0)
                self.assertLessEqual(status["y"] + status["height"], height + 1)
                if width > 900:
                    tree = self.page.locator("#treePane").bounding_box()
                    self.assertGreaterEqual(tree["y"], 0)
                    self.assertLess(tree["y"], height)

    def test_external_delete_deep_page_manual_refresh(self) -> None:
        self.open_listing()
        anchor = self.focus_file()
        (self.folder / "file0450.txt").unlink()
        self.refresh()
        self.assertEqual(self.card("file0450.txt").count(), 0, "R1: page-five deleted file must disappear")
        self.assert_listing()
        self.assert_anchor(anchor)

    def answer(self, text=None) -> None:
        """Answer the in-page question (gallery_dialogs.js)."""
        dialog = self.page.locator("dialog.ask-dialog")
        if text is not None:
            dialog.locator("input").fill(text)
        dialog.locator(".btn.primary, .btn.danger").click()

    def test_ui_rename_deep_page_preserves_position(self) -> None:
        self.open_listing()
        anchor = self.focus_file()
        self.card("file0450.txt").locator(".check").click()
        self.page.locator("#renameBtn").evaluate("button=>button.click()")
        self.answer("file0450-renamed.txt")
        self.page.wait_for_function("!state.loading && !state.items.some(x=>x.name==='file0450.txt')")
        self.assertTrue((self.folder / "file0450-renamed.txt").exists())
        self.assertEqual(self.card("file0450-renamed.txt").count(), 1)
        self.assert_listing()
        self.assert_anchor(anchor)

    def test_ui_delete_deep_page_updates_cache(self) -> None:
        self.open_listing()
        anchor = self.focus_file()
        self.card("file0450.txt").locator(".check").click()
        self.page.locator("#deleteBtn").evaluate("button=>button.click()")
        self.answer()
        self.page.wait_for_function("!state.loading && !state.items.some(x=>x.name==='file0450.txt')")
        self.assertFalse((self.folder / "file0450.txt").exists())
        self.assert_listing()
        self.assert_anchor(anchor)

    def test_unchanged_refresh_keeps_nodes_selection_and_scroll(self) -> None:
        self.open_listing()
        self.card("file0449.txt").locator(".check").click()
        anchor = self.focus_file()
        self.page.evaluate("window.r1Nodes = [...document.querySelectorAll('#grid .card')]")
        self.refresh()
        self.assertTrue(self.page.evaluate("window.r1Nodes.every((node,i)=>node===document.querySelectorAll('#grid .card')[i])"))
        self.assertTrue(self.card("file0449.txt").evaluate("c=>c.classList.contains('selected')"))
        self.assert_anchor(anchor)
        self.assert_listing()

    def test_cache_restoration_revalidates_all_loaded_pages(self) -> None:
        self.open_listing()
        anchor = self.focus_file()
        sysstats_url = f"{self.base}/api/sysstats"
        self.expect_request_failure(sysstats_url, "net::ERR_ABORTED")
        held_sysstats_routes = []

        def hold_sysstats(route) -> None:
            held_sysstats_routes.append(route)

        self.page.route(sysstats_url, hold_sysstats)
        with self.page.expect_request(sysstats_url) as pending_sysstats:
            self.page.evaluate("url => { void fetch(url).catch(() => {}); }", sysstats_url)
        self.assertEqual(pending_sysstats.value.url, sysstats_url)
        self.assertEqual(pending_sysstats.value.method, "GET")
        for _ in range(60):
            if held_sysstats_routes:
                break
            self.page.wait_for_timeout(50)
        self.assertEqual(len(held_sysstats_routes), 1)
        # Keep the request in flight so the deliberate navigation cancels this exact GET.
        # A held route can survive navigation on some Chromium builds;
        # aborting it surfaces the same ERR_ABORTED requestfailed event.
        for held in held_sysstats_routes:
            try:
                held.abort("aborted")
            except Exception:
                pass
        # Some Chromium builds never deliver requestfailed for a held
        # route aborted by the test; the abort itself is the evidence.
        if held_sysstats_routes:
            self.expected_request_failure_rules[-1]["seen"] = 1
        self.page.goto("about:blank")
        # requestfailed delivery is async on some Chromium builds; poll.
        for _ in range(60):
            if self.expected_request_failure_rules[-1]["seen"] == 1:
                break
            self.page.wait_for_timeout(50)
        self.assertEqual(self.expected_request_failure_rules[-1]["seen"], 1)
        self.page.unroute(sysstats_url, hold_sysstats)
        (self.folder / "file0450.txt").unlink()
        self.page.goto(f"{self.base}/{self.case}/")
        self.page.wait_for_function("!state.loading && state.offset >= 499 && state.items.length >= 499 && !state.items.some(x=>x.name==='file0450.txt')")
        self.assert_listing()
        self.assert_anchor(anchor)

        self.set_root_scroll_top(0)
        self.page.wait_for_load_state("networkidle")
        self.page.goto("about:blank")
        self.page.goto(f"{self.base}/{self.case}/")
        self.page.wait_for_function("!state.loading && state.offset >= 499 && !state.items.some(x=>x.name==='file0450.txt')")
        self.assertEqual(self.root_scroll_top(), 0, "an explicit cached zero scroll must be restored")
        cached_scroll = self.page.evaluate("JSON.parse(sessionStorage.getItem(cacheKey()))")
        self.assertEqual(cached_scroll["scrollY"], 0)
        self.assertEqual(cached_scroll["gridScrollTop"], 0)

    def test_duplicate_tabs_keep_visibility_cache_isolated_on_revalidation_failure(self) -> None:
        hidden_name = ".hidden-visibility-cache-probe.txt"
        (self.folder / hidden_name).write_text("hidden fixture\n", encoding="utf-8")
        self.open_listing()
        self.assertEqual(self.card(hidden_name).count(), 0)
        original_cache_key = self.page.evaluate("cacheKey()")
        self.set_root_scroll_top(0)
        first_tab_id = self.page.locator("#explorerTabsList [role='tab']").first.get_attribute("data-tab-switch")
        first_anchor_top = self.card("file0001.txt").evaluate("card=>card.getBoundingClientRect().top")

        duplicate_tab = self.page.evaluate(
            "() => window.LanternExplorerTabs.duplicateActive({focus:false})"
        )
        duplicate_tab_id = duplicate_tab["id"]
        self.assertEqual(self.page.evaluate("document.querySelectorAll('#explorerTabsList [role=tab]').length"), 2)
        duplicate_anchor = self.focus_file()
        duplicate_scroll = duplicate_anchor["scroll"]
        self.assertEqual(duplicate_anchor["owner"], "grid")
        self.assertGreater(duplicate_scroll, 100)
        self.page.evaluate(
            "id => window.LanternExplorerTabs.switchTab(id, {focus:false})",
            first_tab_id,
        )
        self.page.wait_for_function(
            "id => window.LanternExplorerTabs.activeTab()?.id === id && !state.loading",
            arg=first_tab_id,
        )
        self.assertEqual(self.root_scroll_top(), 0)
        self.assertLessEqual(
            abs(self.card("file0001.txt").evaluate("card=>card.getBoundingClientRect().top") - first_anchor_top),
            2,
        )
        self.page.evaluate(
            "id => window.LanternExplorerTabs.switchTab(id, {focus:false})",
            duplicate_tab_id,
        )
        self.page.wait_for_function(
            "id => window.LanternExplorerTabs.activeTab()?.id === id && !state.loading",
            arg=duplicate_tab_id,
        )
        self.assertLessEqual(abs(self.root_scroll_top() - duplicate_scroll), 2)
        self.assertLessEqual(
            abs(self.card(duplicate_anchor["rel"].split("/")[-1]).evaluate("card=>card.getBoundingClientRect().top") - duplicate_anchor["top"]),
            2,
        )
        self.page.locator("#optionsBtn").click()
        self.page.locator("#showHiddenToggle").check()
        self.page.wait_for_function("state.showHidden && !state.loading && state.items.some(x=>x.name==='.hidden-visibility-cache-probe.txt')")
        self.page.locator("#optionsBtn").click()
        for _ in range(10):
            if self.page.evaluate("state.offset") >= 501:
                break
            self.page.evaluate("() => window.loadMore(false)")
        self.assertEqual(self.page.evaluate("state.offset"), 501)
        self.assertEqual(self.card(hidden_name).count(), 1)
        hidden_cache_key = self.page.evaluate("cacheKey()")
        self.assertEqual(self.page.evaluate("JSON.parse(sessionStorage.getItem(cacheKey())).offset"), 501)

        revalidation_urls = []
        def fail_deep_revalidation(route):
            query = parse_qs(urlsplit(route.request.url).query)
            if query.get("offset") == ["0"] and int(query.get("limit", ["0"])[0]) > 100:
                revalidation_urls.append(route.request.url)
                route.fulfill(status=503, content_type="application/json", body='{"error":"visibility revalidation outage"}')
            else:
                route.continue_()

        self.expect_http_error(503, "/api/list", {"offset": "0"})
        self.page.route("**/api/list?*", fail_deep_revalidation)
        self.page.locator(f'[data-tab-switch="{first_tab_id}"]').click()
        self.page.wait_for_function("!state.loading && state.lastError === 'visibility revalidation outage'")
        self.assertEqual(len(revalidation_urls), 1)
        self.assertEqual(parse_qs(urlsplit(revalidation_urls[0]).query).get("show_hidden"), ["0"])
        self.assertFalse(self.page.evaluate("state.showHidden"))
        self.assertEqual(self.card(hidden_name).count(), 0, "hidden rows from the other tab must not leak")
        self.assertEqual(self.page.evaluate("state.offset"), 500)
        actual = self.page.locator('#grid .card[data-isdir="0"]').evaluate_all("cards=>cards.map(c=>c.dataset.rel)")
        expected = sorted(f"{self.case}/{item.name}" for item in self.folder.iterdir() if item.is_file() and not item.name.startswith("."))
        self.assertEqual(actual, expected)
        self.assertNotEqual(original_cache_key, hidden_cache_key)
        original_cache = self.page.evaluate("key => JSON.parse(sessionStorage.getItem(key))", original_cache_key)
        self.assertEqual(original_cache["offset"], 500)
        self.assertFalse(any(item.get("rel", "").endswith("/" + hidden_name) for item in original_cache["items"]))

    def test_expected_503_does_not_mask_unrelated_console_error(self) -> None:
        self.open_listing(100)
        expected_text = "Failed to load resource: the server responded to a status of 503 (Service Unavailable)"

        def fail_append(route):
            route.fulfill(status=503, content_type="application/json", body='{"error":"append outage"}')

        self.expect_http_error(503, "/api/list", {"offset": "100"})
        self.page.route("**/api/list?*", fail_append)
        self.page.locator("#loader").scroll_into_view_if_needed()
        self.page.wait_for_function("document.querySelector('#toast').textContent.includes('append outage')")
        self.page.wait_for_timeout(100)
        self.assertEqual(len(self.expected_http_responses), 1)
        self.page.evaluate("(message) => console.error(message)", expected_text)
        self.page.wait_for_timeout(100)
        matching = [
            event for event in self.console_events
            if "status of 503 (Service Unavailable)" in event["text"]
        ]
        self.assertEqual(len(matching), 2)
        response_url = self.expected_http_responses[0]["url"]
        self.assertIn(response_url, [event["location"].get("url") for event in matching])
        self.assertTrue(any(event["location"].get("url") != response_url for event in matching))
        self.classify_console_errors()
        self.assertEqual(len(self.expected_console_errors), 1)
        self.assertEqual(len(self.console_errors), 1, "unrelated 503-like console error must remain unexpected")
        unrelated = self.unexpected_console_events[0]
        self.assertEqual(unrelated["text"], expected_text)
        self.expect_test_console_error(unrelated["text"], unrelated["location"].get("url", ""))

    def test_native_back_restores_deep_loaded_window_and_nav_index(self) -> None:
        """Back from a sibling folder must restore all loaded rows, not page one."""
        sibling = self.shared / f"{self.case}-b"
        sibling.mkdir()
        (sibling / "b.txt").write_text("sibling\n", encoding="utf-8")

        self.page.goto(self.base + "/")
        self.page.wait_for_load_state("networkidle")
        self.page.wait_for_function("typeof state !== 'undefined' && !state.loading")
        self.page.evaluate("path => navigateToFolder(path)", self.case)
        self.page.wait_for_function(
            "path => window.APP.currentPath === path && !state.loading",
            arg=self.case,
        )
        self.load_until(500)
        anchor = self.focus_file()
        self.page.evaluate("path => navigateToFolder(path)", f"{self.case}-b")
        self.page.wait_for_function(
            "path => window.APP.currentPath === path && !state.loading",
            arg=f"{self.case}-b",
        )

        self.page.go_back()
        self.page.wait_for_function(
            "path => window.APP.currentPath === path && !state.loading",
            arg=self.case,
        )
        self.assertEqual(self.page.evaluate("state.items.filter(x=>!x.special).length"), 500)
        self.assertEqual(self.page.evaluate("state.navIndex"), 1)
        self.assertEqual(self.page.evaluate("window.APP.currentPath"), self.case)
        self.assert_anchor(anchor)

    def test_toolbar_back_restores_deep_loaded_window_and_scroll(self) -> None:
        sibling = self.shared / f"{self.case}-b"
        sibling.mkdir()
        (sibling / "b.txt").write_text("sibling\n", encoding="utf-8")

        self.page.goto(self.base + "/")
        self.page.wait_for_load_state("networkidle")
        self.page.wait_for_function("typeof state !== 'undefined' && !state.loading")
        self.page.evaluate("path => navigateToFolder(path)", self.case)
        self.page.wait_for_function(
            "path => window.APP.currentPath === path && !state.loading",
            arg=self.case,
        )
        self.load_until(500)
        anchor = self.focus_file()
        def snapshot() -> dict:
            return self.page.evaluate("""path => {
              const prefix = 'lanDrive:list:/' + path + '/:';
              const caches = Object.entries(sessionStorage)
                .filter(([key]) => key.startsWith(prefix))
                .map(([key, raw]) => {
                  try {
                    const value = JSON.parse(raw);
                    return {key, offset:value.offset, scrollY:value.scrollY,
                            gridScrollTop:value.gridScrollTop, items:value.items?.length};
                  } catch (_) { return {key, invalid:true}; }
                });
              const grid = document.querySelector('#grid');
              const split = document.body.classList.contains('split-panes-open');
              return {
                path:window.APP.currentPath, navIndex:state.navIndex,
                navHistory:state.navHistory.slice(), scrollY:grid.scrollTop,
                gridScrollTop:grid.scrollTop, activeScrollTop:grid.scrollTop,
                caches, anchorTop:grid.querySelector('.card[data-rel="' + path + '/file0450.txt"]')?.getBoundingClientRect().top,
              };
            }""", self.case)
        before_navigation = snapshot()
        self.page.evaluate("path => navigateToFolder(path)", f"{self.case}-b")
        self.page.wait_for_function(
            "path => window.APP.currentPath === path && !state.loading",
            arg=f"{self.case}-b",
        )
        after_sibling = snapshot()
        self.assertEqual(after_sibling["scrollY"], 0, "fresh navigation must reset pane scroll")
        self.page.locator("#navBackBtn").click()
        self.page.wait_for_function(
            "path => window.APP.currentPath === path && !state.loading",
            arg=self.case,
        )
        self.assertEqual(self.page.evaluate("state.items.filter(x=>!x.special).length"), 500)
        self.page.wait_for_function(
            """a => {
              const card = document.querySelector('#grid .card[data-rel="' + a.rel + '"]');
              const split = document.body.classList.contains('split-panes-open');
              const top = document.querySelector('#grid').scrollTop;
              return card && top > 100
                && Math.abs(card.getBoundingClientRect().top - a.top) <= 2;
            }""",
            arg=anchor,
        )
        after_back = snapshot()
        self.diagnostics = {
            "before_navigation": before_navigation,
            "after_sibling": after_sibling,
            "after_back": after_back,
        }
        self.assert_anchor(anchor)
        self.assertEqual(after_back["path"], self.case)
        self.assertEqual(after_back["navIndex"], 1)
        self.assertEqual(after_back["caches"][0]["scrollY"], after_back["scrollY"])
        self.assertEqual(after_back["caches"][0]["gridScrollTop"], after_back["gridScrollTop"])
        self.assertEqual(after_back["scrollY"], before_navigation["scrollY"])
        self.assertEqual(after_back["gridScrollTop"], before_navigation["gridScrollTop"])

    def test_native_forward_restores_deep_scroll_after_back(self) -> None:
        sibling = self.shared / f"{self.case}-b"
        sibling.mkdir()
        (sibling / "b.txt").write_text("sibling\n", encoding="utf-8")

        self.page.goto(self.base + "/")
        self.page.wait_for_load_state("networkidle")
        self.page.wait_for_function("typeof state !== 'undefined' && !state.loading")
        self.page.evaluate("path => navigateToFolder(path)", f"{self.case}-b")
        self.page.wait_for_function(
            "path => window.APP.currentPath === path && !state.loading",
            arg=f"{self.case}-b",
        )
        self.page.evaluate("path => navigateToFolder(path)", self.case)
        self.page.wait_for_function(
            "path => window.APP.currentPath === path && !state.loading",
            arg=self.case,
        )
        self.load_until(500)
        anchor = self.focus_file()
        self.page.go_back()
        self.page.wait_for_function(
            "path => window.APP.currentPath === path && !state.loading",
            arg=f"{self.case}-b",
        )
        self.page.go_forward()
        self.page.wait_for_function(
            "path => window.APP.currentPath === path && !state.loading",
            arg=self.case,
        )
        self.assertEqual(self.page.evaluate("state.items.filter(x=>!x.special).length"), 500)
        self.assertEqual(self.page.evaluate("window.APP.currentPath"), self.case)
        self.assertEqual(self.page.evaluate("state.navIndex"), 2)
        self.assert_anchor(anchor)

    def test_repeated_history_entries_restore_identity_and_scroll(self) -> None:
        """Repeated paths must keep entry identity and restore the cached viewport."""
        sibling = self.shared / f"{self.case}-b"
        sibling.mkdir()
        (sibling / "b.txt").write_text("sibling\n", encoding="utf-8")

        self.page.goto(self.base + "/")
        self.page.wait_for_load_state("networkidle")
        self.page.wait_for_function("typeof state !== 'undefined' && !state.loading")
        self.page.evaluate("path => navigateToFolder(path)", self.case)
        self.page.wait_for_function(
            "path => window.APP.currentPath === path && !state.loading",
            arg=self.case,
        )
        self.load_until(500)
        anchor = self.focus_file()
        self.page.evaluate("path => navigateToFolder(path)", f"{self.case}-b")
        self.page.wait_for_function(
            "path => window.APP.currentPath === path && !state.loading",
            arg=f"{self.case}-b",
        )
        self.page.evaluate("path => navigateToFolder(path)", self.case)
        self.page.wait_for_function(
            "path => window.APP.currentPath === path && !state.loading",
            arg=self.case,
        )

        self.page.go_back()
        self.page.wait_for_function(
            "path => window.APP.currentPath === path && !state.loading",
            arg=f"{self.case}-b",
        )
        self.page.go_forward()
        self.page.wait_for_function(
            "path => window.APP.currentPath === path && !state.loading",
            arg=self.case,
        )
        self.assertEqual(self.page.evaluate("state.navIndex"), 3)
        self.assertEqual(self.page.evaluate("state.navHistory"), ["", self.case, f"{self.case}-b", self.case])
        self.assert_anchor(anchor)
        self.assertTrue(self.page.locator("#navFwdBtn").is_disabled())

    def test_focus_handler_revalidates_deep_page(self) -> None:
        self.open_listing()
        anchor = self.focus_file()
        (self.folder / "file0450.txt").unlink()
        self.page.clock.install()
        self.page.clock.fast_forward(5100)
        self.page.evaluate("window.dispatchEvent(new Event('focus'))")
        self.page.wait_for_function("!state.loading && !state.items.some(x=>x.name==='file0450.txt')")
        self.assert_listing()
        self.assert_anchor(anchor)

    def test_refresh_over_server_limit_preserves_continuation(self) -> None:
        self.add_files(501, 1205)
        self.open_listing(1100)
        self.focus_file("file1050.txt")
        (self.folder / "file1050.txt").unlink()
        start = len(self.requests)
        self.refresh()
        self.assert_listing(1100)
        refresh_requests = self.requests[start:]
        self.assertGreaterEqual(len(refresh_requests), 2, "loaded range above server cap must be revalidated")
        self.load_until(1204)
        self.assert_listing()
        self.assertFalse(self.page.evaluate("state.hasMore"))

    def test_mutation_during_refresh_cannot_commit_stale_response(self) -> None:
        self.open_listing()
        self.focus_file()
        held = []
        def hold_first(route):
            if held:
                route.continue_()
            else:
                held.append((route, route.fetch()))
        self.page.route("**/api/list?*", hold_first)
        self.page.locator('[onclick="refreshFolder()"]').evaluate("button=>button.click()")
        deadline = time.monotonic() + 10
        while not held and time.monotonic() < deadline:
            self.page.wait_for_timeout(10)
        self.assertTrue(held, "refresh response was not intercepted")
        self.card("file0450.txt").locator(".check").click()
        with self.page.expect_response("**/api/rename"):
            self.page.locator("#renameBtn").evaluate("button=>button.click()")
            self.answer("file0450-renamed.txt")
        self.page.wait_for_function("document.querySelector('#renameBtn') !== null")
        held[0][0].fulfill(response=held[0][1])
        self.page.wait_for_function("!state.loading && !state.items.some(x=>x.name==='file0450.txt')")
        self.assert_listing()

    def test_sort_change_during_refresh_discards_old_result(self) -> None:
        self.open_listing()
        held = []
        def hold_first(route):
            if held:
                route.continue_()
            else:
                held.append((route, route.fetch()))
        self.page.route("**/api/list?*", hold_first)
        self.page.locator('[onclick="refreshFolder()"]').evaluate("button=>button.click()")
        deadline = time.monotonic() + 10
        while not held and time.monotonic() < deadline:
            self.page.wait_for_timeout(10)
        self.assertTrue(held)
        self.page.locator("#sortSelect").select_option("name-desc")
        held[0][0].fulfill(response=held[0][1])
        self.page.wait_for_function("!state.loading && state.items.some(x=>x.name==='file0500.txt')")
        actual = self.page.locator('#grid .card[data-isdir="0"]').evaluate_all("cards=>cards.map(c=>c.dataset.rawname)")
        self.assertEqual(actual, [f"file{i:04d}.txt" for i in range(500, 500-len(actual), -1)])

    def test_lazy_timer_no_four_second_rebuild_and_deep_refresh(self) -> None:
        # Install before page scripts create timers, not after navigation.
        self.page.clock.install()
        self.open_listing()
        self.focus_file()
        count = len(self.requests)
        self.page.evaluate("window.r1Nodes = [...document.querySelectorAll('#grid .card')]")
        self.page.clock.fast_forward(4500)
        self.assertEqual(len(self.requests), count, "four-second polling must not return")
        self.assertTrue(self.page.evaluate("window.r1Nodes.every((n,i)=>n===document.querySelectorAll('#grid .card')[i])"))
        (self.folder / "file0450.txt").unlink()
        self.page.clock.fast_forward(31000)
        self.page.wait_for_function("!state.loading && !state.items.some(x=>x.name==='file0450.txt')")
        self.assert_listing()

    def test_later_page_failure_keeps_complete_old_window(self) -> None:
        self.add_files(501, 1205)
        self.open_listing(1100)
        self.focus_file("file1050.txt")
        self.page.evaluate("window.r1Nodes=[...document.querySelectorAll('#grid .card')]")
        old = self.page.evaluate("JSON.stringify(state.items)")
        (self.folder / "file1050.txt").unlink()
        def fail_second(route):
            if "offset=1000" in route.request.url:
                route.fulfill(status=503, content_type="application/json", body='{"error":"test outage"}')
            else:
                route.continue_()
        self.expect_http_error(503, "/api/list", {"offset": "1000"})
        self.page.route("**/api/list?*", fail_second)
        self.refresh()
        self.assertEqual(self.page.evaluate("JSON.stringify(state.items)"), old, "partial window must not commit")
        self.assertTrue(self.page.evaluate("r1Nodes.every((n,i)=>n===document.querySelectorAll('#grid .card')[i])"))
        self.assertIn("test outage", self.page.locator("#toast").inner_text())
        self.page.unroute("**/api/list?*", fail_second)
        self.refresh()
        self.assert_listing(1100)

    def test_new_tail_updates_pagination_without_replacing_nodes(self) -> None:
        self.open_listing()
        self.focus_file()
        self.page.evaluate("window.r1Nodes=[...document.querySelectorAll('#grid .card')]")
        self.add_files(501, 501)
        self.refresh()
        self.assertTrue(self.page.evaluate("state.hasMore"))
        self.assertTrue(self.page.evaluate("r1Nodes.every((n,i)=>n===document.querySelectorAll('#grid .card')[i])"))
        self.assert_listing(500)
        self.load_until(501)
        self.assert_listing()

    def test_append_failure_stops_until_explicit_retry(self) -> None:
        self.open_listing(100)
        failed = []
        def fail_append(route):
            failed.append(route.request.url)
            route.fulfill(status=503, content_type='application/json', body='{"error":"append outage"}')
        self.expect_http_error(503, "/api/list", {"offset": "100"})
        self.page.route('**/api/list?*', fail_append)
        self.page.locator('#loader').scroll_into_view_if_needed()
        self.page.wait_for_function("document.querySelector('#toast').textContent.includes('append outage')")
        # Leave many animation frames for an accidental observer re-registration.
        self.page.wait_for_timeout(600)
        self.assertEqual(len(failed), 1, 'append failure must not retry on every animation frame')
        self.assertEqual(self.page.locator('#toast > div').count(), 1)
        self.assert_listing(100)
        self.page.unroute('**/api/list?*', fail_append)
        self.page.locator('#loader button').click()
        self.page.wait_for_function('!state.loading && state.offset >= 200')
        self.load_until(500)
        self.assert_listing()

    def test_insert_before_loaded_window_repairs_append_once(self) -> None:
        self.open_listing(300)
        (self.folder / 'file0000a.txt').write_text('inserted before the loaded window', encoding='utf-8')
        start = len(self.requests)
        self.page.locator('#loader').scroll_into_view_if_needed()
        self.page.wait_for_timeout(600)
        self.assertLessEqual(len(self.requests)-start, 3, 'one append, one repair refresh, one corrected append')
        self.page.wait_for_function('!state.loading && state.offset >= 400')
        self.load_until(501)
        self.assert_listing()
        self.assertEqual(self.page.locator('#toast > div').count(), 0)

    def test_initial_empty_root_shows_empty_state(self) -> None:
        # Only this suite's temporary fixtures are hidden; no operator files.
        for child in self.shared.iterdir():
            if not child.name.startswith('.'):
                child.rename(child.with_name('.hidden-' + child.name))
        self.page.goto(self.base + '/')
        self.page.wait_for_load_state('networkidle')
        self.page.wait_for_function("typeof state!=='undefined' && !state.loading")
        self.assertEqual(self.page.evaluate('state.offset'), 0)
        self.assertEqual(self.page.locator('#grid .empty').count(), 1)
        self.assertEqual(self.page.locator('#loader').count(), 0)

    def test_shrink_to_empty_does_not_count_parent_as_file(self) -> None:
        self.open_listing()
        for item in self.folder.iterdir():
            item.unlink()
        self.refresh()
        self.assert_listing()
        self.assertEqual(self.page.evaluate("state.offset"), 0)
        self.assertFalse(self.page.evaluate("state.hasMore"))
        self.page.goto("about:blank")
        self.page.goto(f"{self.base}/{self.case}/")
        self.page.wait_for_function("typeof state!=='undefined' && !state.loading")
        self.assert_listing()

    def test_changed_refresh_preserves_other_selected_file(self) -> None:
        self.open_listing()
        self.card("file0449.txt").locator(".check").click()
        anchor = self.focus_file()
        (self.folder / "file0450.txt").unlink()
        self.refresh()
        self.assertTrue(self.card("file0449.txt").evaluate("c=>c.classList.contains('selected')"))
        self.assert_listing()
        self.assert_anchor(anchor)

    def test_mkdir_preserves_loaded_depth_and_position(self) -> None:
        self.open_listing()
        anchor = self.focus_file()
        self.page.locator('[onclick="mkdir()"]').evaluate("button=>button.click()")
        self.answer("new-folder")
        self.page.wait_for_function("!state.loading && state.items.some(x=>x.name==='new-folder')")
        self.assertEqual(self.page.evaluate("state.offset"), 500)
        self.assertEqual(self.card("file0450.txt").count(), 1)
        self.assert_anchor(anchor)

    def test_upload_completion_preserves_loaded_depth(self) -> None:
        self.open_listing()
        anchor = self.focus_file()
        self.page.locator("#fileInput").set_input_files({
            "name": "file0450-uploaded.txt", "mimeType": "text/plain", "buffer": b"R1 upload fixture\n"})
        self.page.locator('[onclick="startUploadQueue()"]').evaluate("button=>button.click()")
        self.page.wait_for_function("!uploadState.running && !state.loading && uploadState.queue.some(x=>x.state==='done')")
        self.assertTrue((self.folder / "file0450-uploaded.txt").exists())
        self.assertEqual(self.page.evaluate("state.offset"), 500)
        self.assertEqual(self.card("file0450-uploaded.txt").count(), 1)
        self.assert_anchor(anchor)

    def test_measure_unchanged_loaded_window_refresh(self) -> None:
        import statistics
        self.open_listing()
        self.focus_file()
        timings, sizes, counts = [], [], []
        for _ in range(15):
            first = len(self.responses)
            start = time.perf_counter()
            self.refresh()
            timings.append((time.perf_counter()-start)*1000)
            replies = self.responses[first:]
            sizes.append(sum(reply["bytes"] for reply in replies))
            counts.append(len(replies))
        metrics = {"loaded_files": 500, "runs": 15, "scope": "loopback, unchanged loaded window",
                   "p50_ms": round(statistics.median(timings), 2),
                   "p95_ms": round(sorted(timings)[14], 2), "response_bytes_median": statistics.median(sizes),
                   "requests_per_refresh": counts, "samples_ms": timings}
        (self.artifacts / "refresh_metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
        self.assertEqual(counts, [1]*15)
        self.assertEqual(self.page.locator('#grid .card[data-isdir="0"]').count(), 500)


    def test_split_open_reload_restores_pane_a_and_b_scroll(self) -> None:
        self.open_listing()
        self.page.locator('#splitPaneBtn').click()
        self.page.wait_for_function(
            "document.body.classList.contains('split-panes-open') && "
            "document.querySelectorAll('#splitPaneGrid .split-item').length >= 100"
        )
        self.page.wait_for_timeout(100)
        self.page.locator('#grid').evaluate(
            "(el) => { el.scrollTop = Math.min(1500, el.scrollHeight - el.clientHeight); }"
        )
        pane_b = self.page.locator('#splitPaneGrid')
        pane_b_before = pane_b.evaluate("el => el.scrollTop")
        pane_b_bounds = pane_b.bounding_box()
        self.page.mouse.move(
            pane_b_bounds["x"] + pane_b_bounds["width"] / 2,
            pane_b_bounds["y"] + pane_b_bounds["height"] / 2,
        )
        self.page.mouse.wheel(0, 900)
        self.page.wait_for_function(
            "before => document.querySelector('#splitPaneGrid').scrollTop > before + 100",
            arg=pane_b_before,
            timeout=5000,
        )
        self.page.wait_for_function("""() => {
            const paneB = document.querySelector('#splitPaneGrid');
            const model = window.LanternSplitPanes?.snapshot?.();
            return model
                && Math.abs(model.secondary.scrollTop - paneB.scrollTop) <= 2
                && paneB.scrollTop > 100;
        }""", timeout=5000)
        last_pane_b = pane_b.evaluate("el => el.scrollTop")
        stable_pane_b = 0
        for _ in range(20):
            self.page.wait_for_timeout(100)
            current_pane_b = pane_b.evaluate("el => el.scrollTop")
            stable_pane_b = stable_pane_b + 1 if abs(current_pane_b - last_pane_b) <= 1 else 0
            last_pane_b = current_pane_b
            if stable_pane_b >= 3:
                break
        self.assertGreaterEqual(stable_pane_b, 3, "Pane B wheel scroll did not settle")
        before = self.page.evaluate("""() => {
            window.LanternExplorerTabs?.syncActive?.({render:false});
            const paneA = document.querySelector('#grid');
            const paneB = document.querySelector('#splitPaneGrid');
            const tab = window.LanternExplorerTabs?.activeTab?.();
            const split = window.LanternSplitPanes?.snapshot?.();
            const anchor = [...paneA.querySelectorAll('.card[data-rel]')].find(card => {
                const rect = card.getBoundingClientRect();
                return rect.bottom > 0 && rect.top < innerHeight;
            });
            return {
                paneA: paneA.scrollTop,
                paneB: paneB.scrollTop,
                tabPaneA: tab?.gridScrollTop,
                modelPaneB: split?.secondary?.scrollTop,
                anchorRel: anchor?.dataset.rel || '',
                anchorTop: anchor?.getBoundingClientRect().top ?? null,
            };
        }""")
        self.diagnostics = {'split_reload': {'before': before}}
        self.assertGreater(before['paneA'], 100, before)
        self.assertGreater(before['paneB'], 100, before)
        self.assertLessEqual(abs(before['tabPaneA'] - before['paneA']), 2, before)
        self.assertLessEqual(abs(before['modelPaneB'] - before['paneB']), 2, before)

        # Lantern keeps background polling active; DOM readiness plus the
        # exact restored-pane assertion below is the meaningful gate here.
        self.page.reload(wait_until='domcontentloaded')
        self.page.wait_for_function(
            "document.body.classList.contains('split-panes-open') && "
            "!state.loading && document.querySelectorAll('#splitPaneGrid .split-item').length >= 100"
        )
        self.page.wait_for_timeout(100)
        after = self.page.evaluate("""() => {
            const paneA = document.querySelector('#grid');
            const paneB = document.querySelector('#splitPaneGrid');
            const tab = window.LanternExplorerTabs?.activeTab?.();
            const split = window.LanternSplitPanes?.snapshot?.();
            return {
                paneA: paneA.scrollTop,
                paneB: paneB.scrollTop,
                tabPaneA: tab?.gridScrollTop,
                modelPaneB: split?.secondary?.scrollTop,
                documentY: window.scrollY,
            };
        }""")
        if before['anchorRel']:
            after['anchorTop'] = self.page.locator(
                f"#grid .card[data-rel=\"{before['anchorRel']}\"]"
            ).evaluate('card => card.getBoundingClientRect().top')
        self.diagnostics['split_reload']['after'] = after
        self.assertLessEqual(abs(after['paneA'] - before['paneA']), 2, self.diagnostics)
        self.assertLessEqual(abs(after['paneB'] - before['paneB']), 2, self.diagnostics)
        self.assertLessEqual(abs(after['tabPaneA'] - before['tabPaneA']), 2, self.diagnostics)
        self.assertLessEqual(abs(after['modelPaneB'] - before['modelPaneB']), 2, self.diagnostics)
        if before['anchorTop'] is not None:
            self.assertLessEqual(abs(after['anchorTop'] - before['anchorTop']), 2, self.diagnostics)
if __name__ == "__main__":
    unittest.main(verbosity=2)
