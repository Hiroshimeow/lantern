"""Real Edge regression for fast Preview / Edit Visually / Source switching.

All tests run with a temporary loopback Lantern server and disposable files.
"""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parent.parent


@unittest.skipUnless(os.environ.get("LANTERN_E2E") == "1", "set LANTERN_E2E=1")
class MarkdownModesE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        import urllib.request
        cls.tmp = tempfile.TemporaryDirectory(prefix="lantern-mode-p01-")
        cls.root = Path(cls.tmp.name) / "files"
        cls.root.mkdir()
        cls.work_dir = Path(cls.tmp.name) / ".lantern-work"
        cls.cache_dir = Path(cls.tmp.name) / ".cache"
        cls.pi_session_dir = Path(cls.tmp.name) / ".pi-sessions"
        for directory in (cls.work_dir, cls.cache_dir, cls.pi_session_dir):
            directory.mkdir()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            cls.port = sock.getsockname()[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ)
        env.update({
            "LANTERN_WORK_DIR": str(cls.work_dir),
            "LANTERN_CACHE_DIR": str(cls.cache_dir),
            "LANTERN_PI_SESSION_DIR": str(cls.pi_session_dir),
            "LANTERN_TEST_ROOT": str(cls.root),
            "LANTERN_TEST_PORT": str(cls.port),
            "LANTERN_TEST_SHA": os.environ["LANTERN_TEST_SHA"],
            "LANTERN_TEST_WORKTREE_FINGERPRINT": os.environ["LANTERN_TEST_WORKTREE_FINGERPRINT"],
        })
        env.pop("LANTERN_PI_TUI_E2E", None)
        env.pop("LANTERN_PI_REPLAY_E2E", None)
        cls.server_log_path = Path(cls.tmp.name) / "server.log"
        cls.server_log = cls.server_log_path.open("w", encoding="utf-8")
        cls.proc = subprocess.Popen(
            [sys.executable, str(ROOT / "main.py"),
             "--root", str(cls.root), "--host", "127.0.0.1", "--port", str(cls.port)],
            cwd=ROOT, env=env, stdout=cls.server_log, stderr=subprocess.STDOUT,
        )
        for _ in range(130):
            try:
                with urllib.request.urlopen(cls.base + "/api/info", timeout=.5):
                    break
            except OSError:
                if cls.proc.poll() is not None:
                    raise RuntimeError("Disposable server exited: " + cls.server_log_path.read_text(encoding="utf-8"))
                time.sleep(.1)
        else:
            raise RuntimeError("Disposable server did not start: " + cls.server_log_path.read_text(encoding="utf-8"))
        cls.play = sync_playwright().start()
        options = {"headless": True}
        cls.channel = os.environ.get("LANTERN_E2E_CHANNEL", "msedge")
        if cls.channel:
            options["channel"] = cls.channel
        cls.browser = cls.play.chromium.launch(**options)
        cls.artifacts = Path(os.environ["LANTERN_E2E_ARTIFACTS"])
        cls.artifacts.mkdir(parents=True, exist_ok=True)
        cls.source_sha = os.environ["LANTERN_TEST_SHA"]
        cls.worktree_fingerprint = os.environ["LANTERN_TEST_WORKTREE_FINGERPRINT"]
        if cls.source_sha == "UNSET" or cls.worktree_fingerprint == "UNSET":
            raise RuntimeError("Test source SHA and worktree fingerprint must be supplied")
        cls.cleanup_path = cls.artifacts / f"process-cleanup-{Path(cls.tmp.name).name}.json"

    @classmethod
    def _isolated_pi_pids(cls):
        if os.name != "nt":
            return []
        needle = str(cls.pi_session_dir).replace("'", "''")
        script = (
            f"$needle = '{needle}'; Get-CimInstance Win32_Process | "
            "Where-Object { $_.Name -ieq 'node.exe' -and $_.CommandLine "
            "-and $_.CommandLine.Contains($needle) } | ForEach-Object { $_.ProcessId }"
        )
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=10, check=False,
        )
        if result.returncode:
            raise RuntimeError("Cannot verify isolated Pi process cleanup: " + result.stderr)
        return [int(line.strip()) for line in result.stdout.splitlines() if line.strip().isdigit()]

    @classmethod
    def tearDownClass(cls):
        server_pid = getattr(getattr(cls, "proc", None), "pid", None)
        killed_pi_pids = []
        try:
            if hasattr(cls, "browser"):
                cls.browser.close()
            if hasattr(cls, "play"):
                cls.play.stop()
        finally:
            if getattr(cls, "proc", None) is not None:
                if os.name == "nt" and server_pid:
                    subprocess.run(
                        ["taskkill", "/PID", str(server_pid), "/T", "/F"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
                    )
                if cls.proc.poll() is None:
                    cls.proc.terminate()
                try:
                    cls.proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    cls.proc.kill()
                    cls.proc.wait(timeout=5)
            deadline = time.monotonic() + 5
            remaining = cls._isolated_pi_pids() if hasattr(cls, "pi_session_dir") else []
            while remaining and time.monotonic() < deadline:
                for pid in remaining:
                    killed_pi_pids.append(pid)
                    subprocess.run(
                        ["taskkill", "/PID", str(pid), "/T", "/F"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
                    )
                time.sleep(0.1)
                remaining = cls._isolated_pi_pids()
            server_returncode = cls.proc.poll() if getattr(cls, "proc", None) else None
            if getattr(cls, "server_log", None):
                cls.server_log.close()
            try:
                cls.tmp.cleanup()
            except Exception:
                pass
            cleanup = {
                "server_pid": server_pid,
                "server_returncode": server_returncode,
                "pi_session_dir": str(getattr(cls, "pi_session_dir", "")),
                "pi_pids_killed": sorted(set(killed_pi_pids)),
                "remaining_pi_pids": remaining,
                "temp_root": str(getattr(cls, "tmp", None).name) if getattr(cls, "tmp", None) else None,
                "temp_root_removed": not Path(cls.tmp.name).exists() if getattr(cls, "tmp", None) else False,
            }
            cleanup["cleanup_verified"] = (
                server_returncode is not None and not remaining and cleanup["temp_root_removed"]
            )
            if hasattr(cls, "cleanup_path"):
                cls.cleanup_path.write_text(json.dumps(cleanup, indent=2), encoding="utf-8")
            if not cleanup["cleanup_verified"]:
                raise RuntimeError("Scoped Lantern fixture cleanup failed: " + json.dumps(cleanup))

    @classmethod
    def start_observation(cls, test_id, viewport):
        from datetime import datetime, timezone
        context = cls.browser.new_context(viewport=viewport)
        trace_path = cls.artifacts / f"{test_id}.trace.zip"
        context.tracing.start(screenshots=True, snapshots=True, sources=True)
        page = context.new_page()
        observations = {"page_errors": [], "console_errors": [], "failed_requests": [], "bad_responses": []}
        page.on("pageerror", lambda error: observations["page_errors"].append(str(error)))
        page.on("console", lambda message: observations["console_errors"].append(message.text)
                if message.type == "error" else None)
        page.on("requestfailed", lambda request: observations["failed_requests"].append({
            "url": request.url, "failure": request.failure,
        }))
        page.on("response", lambda response: observations["bad_responses"].append({
            "url": response.url, "status": response.status,
        }) if response.status >= 400 else None)
        metadata = {
            "test_id": test_id,
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "temp_root": str(cls.tmp.name),
            "file_root": str(cls.root),
            "port": cls.port,
            "base_url": cls.base,
            "server_pid": cls.proc.pid,
            "work_dir": str(cls.work_dir),
            "cache_dir": str(cls.cache_dir),
            "pi_session_dir": str(cls.pi_session_dir),
            "browser_channel": cls.channel,
            "browser_version": cls.browser.version,
            "viewport": viewport,
            "source_sha": cls.source_sha,
            "test_module_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "worktree_fingerprint": cls.worktree_fingerprint,
            "trace": str(trace_path),
        }
        return context, page, observations, metadata, trace_path

    @classmethod
    def finish_observation(cls, context, page, observations, metadata, trace_path):
        test_id = metadata["test_id"]
        screenshot_path = cls.artifacts / f"{test_id}.png"
        try:
            page.screenshot(path=str(screenshot_path), full_page=True)
        finally:
            context.tracing.stop(path=str(trace_path))
            metadata.update(observations)
            metadata["screenshot"] = str(screenshot_path)
            (cls.artifacts / f"{test_id}.json").write_text(
                json.dumps(metadata, indent=2), encoding="utf-8"
            )
            context.close()
        for key in ("page_errors", "console_errors", "failed_requests", "bad_responses"):
            if observations[key]:
                raise AssertionError(f"{key}: {observations[key]}")

    @staticmethod
    def source_text(page):
        return page.evaluate(
            "() => window.__lanternMdVisual.state.instance.getMarkdown()"
        )

    @staticmethod
    def source_position(page):
        return page.evaluate("""() => {
          const instance=window.__lanternMdVisual.state.instance;
          const bookmark=instance.sourceBookmark();
          const metrics=instance.debugMetrics();
          const scroller=document.querySelector('.md-source-editor .cm-scroller');
          const editor=document.querySelector('.md-source-editor');
          return {
            line:bookmark.line,
            column:bookmark.column,
            innerScroll:scroller?.scrollTop || 0,
            visible:editor?.getBoundingClientRect().top || 0,
            pageScroll:scrollY,
            viewportFrom:metrics.viewportFrom,
            viewportTo:metrics.viewportTo,
            selection:metrics.selection,
          };
        }""")

    def test_preview_underscores_comments_and_escapes_without_source_mutation(self):
        original = (
            "# Long_file_name_2026\n\n"
            "Identifiers: foo_bar_baz, module__name__suffix, data_set_01.csv.\n\n"
            "Escaped: \\*literal\\* and \\_underscored\\_.\n\n"
            "Normal: _italic_ and __strong__.\n\n"
            "<!-- private note that remains editable in Source -->\n\n"
            "Example: !<--not an HTML comment--> and plain \\*.\n"
        )
        path = self.root / "preview-escaping-regression.md"
        path.write_text(original, encoding="utf-8")
        context = self.browser.new_context(viewport={"width": 1250, "height": 800})
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            page.goto(self.base + "/api/plugin/preview?p=preview-escaping-regression.md",
                      wait_until="domcontentloaded")
            preview = page.locator("article.md-preview")
            self.assertEqual(page.get_by_role("heading", level=1).inner_text(),
                             "Long_file_name_2026")
            self.assertIn("foo_bar_baz", preview.inner_text())
            self.assertIn("module__name__suffix", preview.inner_text())
            self.assertIn("data_set_01.csv", preview.inner_text())
            self.assertIn("Escaped: *literal* and _underscored_.",
                          preview.inner_text())
            self.assertIn("<em>italic</em>", preview.inner_html())
            self.assertIn("<strong>strong</strong>", preview.inner_html())
            self.assertNotIn("private note", preview.inner_text())
            self.assertIn("!<--not an HTML comment-->", preview.inner_text())
            page.get_by_role("button", name="Source", exact=True).click()
            source = page.get_by_role("textbox", name="Markdown source")
            source.wait_for()
            self.assertEqual(self.source_text(page), original)
            page.get_by_role("button", name="Preview", exact=True).click()
            preview.wait_for(state="visible")
            self.assertEqual(path.read_text(encoding="utf-8"), original)
            self.assertEqual(errors, [])
        finally:
            context.close()

    def test_three_modes_preserve_exact_source_and_render_mermaid(self):
        initial = (
            "# Three modes\n\n"
            "| Name | Value |\n| - | :-: |\n| escape \\| pipe | `x|y` |\n\n"
            "<!-- invisible comment -->\n\n"
            "```mermaid\nflowchart LR\n  A[Start] --> B[End]\n```\n\n"
            "```markdown\n<!-- literal code example -->\n```\n"
        )
        path = self.root / "modes.md"
        path.write_text(initial, encoding="utf-8")
        context = self.browser.new_context(viewport={"width": 1200, "height": 850})
        page = context.new_page()
        errors, navs, requests = [], [], []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("framenavigated", lambda frame: navs.append(frame.url) if frame == page.main_frame else None)
        page.on("request", lambda request: requests.append(request.url))
        try:
            page.goto(self.base + "/api/plugin/preview?p=modes.md", wait_until="domcontentloaded", timeout=18000)
            preview = page.locator("article.md-preview")
            self.assertEqual(preview.locator("table").count(), 1)
            self.assertNotIn("invisible comment", preview.inner_text())
            self.assertIn("literal code example", preview.inner_text())
            page.locator(".mermaid-output svg").first.wait_for(timeout=15000)
            page.get_by_role("button", name="Source", exact=True).click()
            area = page.get_by_role("textbox", name="Markdown source")
            area.wait_for(timeout=11000)
            self.assertEqual(self.source_text(page), initial)
            self.assertFalse(any("lantern-crepe.min.js" in url for url in requests))
            area.fill(initial.replace("Three modes", "Three modes updated"))
            page.keyboard.press("Control+s")
            page.wait_for_function("() => window.__lanternMdVisual?.state?.baseline.includes('Three modes updated') && document.documentElement.dataset.mdPendingHunks === '0'", timeout=18000)
            saved = path.read_text(encoding="utf-8")
            self.assertIn("Three modes updated", saved)
            self.assertIn("<!-- invisible comment -->", saved)
            page.get_by_role("button", name="Preview", exact=True).click()
            preview.wait_for(state="visible", timeout=15000)
            page.get_by_role("heading", name="Three modes updated").wait_for(timeout=15000)
            self.assertNotIn("invisible comment", preview.inner_text())
            page.locator(".mermaid-output svg").first.wait_for(timeout=15000)
            navigations = len(navs)

            page.get_by_role("button", name="Edit visually", exact=True).click()
            editor = page.locator(".md-visual-host .ProseMirror[contenteditable=true]")
            editor.wait_for(timeout=24000)
            self.assertIn("flowchart LR", editor.inner_text())
            self.assertIn("invisible comment", editor.inner_text())
            page.get_by_role("button", name="Source", exact=True).click()
            area.wait_for(timeout=12000)
            self.assertEqual(self.source_text(page), saved)
            page.get_by_role("button", name="Preview", exact=True).click()
            preview.wait_for(state="visible", timeout=12000)
            self.assertEqual(len(navs), navigations, "clean mode switching should not reload")
            self.assertEqual(path.read_text(encoding="utf-8"), saved)
            self.assertEqual(errors, [], errors)
        finally:
            context.close()

    def test_fixed_mode_bar_and_source_mapping_from_deep_preview_scroll(self):
        original = "# Navigation\n\n" + "\n\n".join(
            f"Block {i} content for source editing." for i in range(170)) + "\n"
        target = self.root / "deep-source-navigation.md"
        target.write_text(original, encoding="utf-8")
        context = self.browser.new_context(viewport={"width": 960, "height": 650})
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            page.goto(self.base + "/api/plugin/preview?p=deep-source-navigation.md",
                      wait_until="domcontentloaded")
            marker = page.locator(".md-preview p").nth(120)
            marker.scroll_into_view_if_needed()
            page.evaluate("""() => {
                const node = document.querySelectorAll('.md-preview p')[120];
                const range = document.createRange();
                range.selectNodeContents(node);
                const selection = getSelection();
                selection.removeAllRanges();
                selection.addRange(range);
            }""")
            self.assertGreater(page.evaluate("scrollY"), 400)
            self.assertLessEqual(abs(page.locator(".md-bar").bounding_box()["y"]), 2)
            page.get_by_role("button", name="Source", exact=True).click()
            area = page.get_by_role("textbox", name="Markdown source")
            area.wait_for(timeout=12000)
            self.assertFalse(page.locator('.content > .note').is_visible())
            self.assertFalse(page.locator('.content > .muted').is_visible())
            position = self.source_position(page)
            self.assertEqual(position["line"], 243)
            self.assertLessEqual(
                position["viewportFrom"], position["selection"]["head"], position
            )
            self.assertGreaterEqual(
                position["viewportTo"], position["selection"]["head"], position
            )
            self.assertLessEqual(abs(page.locator(".md-bar").bounding_box()["y"]), 2)
            self.assertTrue(page.locator('[data-action="md-save"]').is_visible())
            self.assertTrue(page.locator('[data-action="md-download-draft"]').is_visible())
            self.assertTrue(page.locator('[data-action="md-back-preview"]').is_visible())
            self.assertTrue(page.get_by_role("button", name="Preview", exact=True).is_visible())
            page.get_by_role("button", name="Preview", exact=True).click()
            marker.wait_for(state="visible", timeout=12000)
            rect = marker.bounding_box()
            header = page.locator(".md-bar").bounding_box()
            self.assertGreater(rect["y"], header["height"] - 25)
            self.assertLess(rect["y"], 650)

            # A stale DOM selection from an older Preview visit must not win
            # over the block actually visible when switching modes again.
            page.evaluate("""() => {
                const stale = document.querySelector('.md-preview p:last-of-type');
                const range = document.createRange();
                range.selectNodeContents(stale);
                const selection = getSelection();
                selection.removeAllRanges();
                selection.addRange(range);
                document.querySelectorAll('.md-preview p')[120].scrollIntoView({block:'center'});
            }""")
            self.assertLess(page.locator(".md-preview p").nth(120).bounding_box()["y"], 650)
            expected_line = page.evaluate("""() => {
                const toolbar = document.querySelector('.md-bar').getBoundingClientRect().bottom;
                for (const el of document.querySelectorAll('.md-preview [data-l]')) {
                    const r = el.getBoundingClientRect();
                    if (r.bottom > toolbar && r.top < innerHeight) return Number(el.dataset.l);
                }
                return 1;
            }""")
            page.get_by_role("button", name="Source", exact=True).click()
            area.wait_for(timeout=12000)
            repeated = self.source_position(page)["line"]
            self.assertEqual(repeated, expected_line)
            page.get_by_role("button", name="Preview", exact=True).click()
            marker.wait_for(state="visible", timeout=12000)
            rect2 = marker.bounding_box()
            self.assertGreater(rect2["y"], header["height"] - 25)
            self.assertLess(rect2["y"], 650)
            self.assertEqual(errors, [])
        finally:
            context.close()

    def test_visual_scroll_with_stale_caret_preserves_visible_block(self):
        original = "# Visual scroll\n\n" + "\n\n".join(
            f"Viewport paragraph {i} is unique." for i in range(180)
        ) + "\n"
        path = self.root / "visual-stale-caret-scroll.md"
        path.write_text(original, encoding="utf-8")
        context = self.browser.new_context(viewport={"width": 1100, "height": 820})
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            page.goto(self.base + "/api/plugin/preview?p=" + path.name,
                      wait_until="domcontentloaded")
            page.get_by_role("button", name="Edit visually", exact=True).click()
            editor = page.locator(".md-visual-host .ProseMirror[contenteditable=true]")
            editor.wait_for(timeout=24000)
            editor.get_by_text("Viewport paragraph 0 is unique.", exact=True).click()
            target = editor.get_by_text("Viewport paragraph 130 is unique.", exact=True)
            target.scroll_into_view_if_needed()
            self.assertGreater(page.evaluate("scrollY"), 1000)
            # Scrolling does not move the caret, so it must not take priority
            # over the visibly scrolled block when switching editing modes.
            bookmark = page.evaluate("() => window.LanternAnchorBridge.capture('visual')")
            self.assertGreater(bookmark["line"], 200, bookmark)

            page.get_by_role("button", name="Preview", exact=True).click()
            match = page.locator("article.md-preview").get_by_text(
                "Viewport paragraph 130 is unique.", exact=True)
            match.wait_for(state="visible", timeout=12000)
            box = match.bounding_box()
            self.assertIsNotNone(box)
            self.assertGreater(page.evaluate("scrollY"), 1000)
            self.assertLess(box["y"], 820)
            self.assertGreater(box["y"], 30)
            self.assertEqual(errors, [])
        finally:
            context.close()


    def test_edited_visual_caret_anchors_to_current_source_line(self):
        original = "# Visual edits\n\n" + "\n\n".join(
            f"Editor paragraph {i} unique content." for i in range(155)
        ) + "\n"
        path = self.root / "visual-edited-anchor.md"
        path.write_text(original, encoding="utf-8")
        context = self.browser.new_context(viewport={"width": 1100, "height": 820})
        page = context.new_page()
        try:
            page.goto(self.base + "/api/plugin/preview?p=" + path.name,
                      wait_until="domcontentloaded")
            page.get_by_role("button", name="Edit visually", exact=True).click()
            editor = page.locator(".md-visual-host .ProseMirror[contenteditable=true]")
            editor.wait_for(timeout=24000)
            editor.get_by_text("Editor paragraph 100 unique content.", exact=True).click()
            page.keyboard.press("End")
            page.keyboard.type(" UPDATED")
            editor.get_by_text("Editor paragraph 100 unique content. UPDATED",
                               exact=True).wait_for()
            page.wait_for_function(
                "() => document.documentElement.dataset.mdVisualDiff === 'mapped'",
                timeout=10000,
            )
            bookmark = page.evaluate("() => window.LanternAnchorBridge.capture('visual')")
            self.assertIsNotNone(bookmark)
            self.assertEqual(bookmark["line"], 203, bookmark)
            page.get_by_role("button", name="Source", exact=True).click()
            page.get_by_role("textbox", name="Markdown source").wait_for(timeout=12000)
            line = self.source_position(page)["line"]
            self.assertEqual(line, 203)
            self.assertIn("Editor paragraph 100 unique content. UPDATED", path.read_text(encoding="utf-8"))
        finally:
            context.close()


    def test_source_pending_edit_restores_changed_block_in_visual(self):
        original = "# Source navigation\n\n" + "\n\n".join(
            f"Source paragraph {i} unique content." for i in range(155)
        ) + "\n"
        path = self.root / "source-visual-pending-anchor.md"
        path.write_text(original, encoding="utf-8")
        context = self.browser.new_context(viewport={"width": 1100, "height": 820})
        page = context.new_page()
        try:
            page.goto(self.base + "/api/plugin/preview?p=" + path.name,
                      wait_until="domcontentloaded")
            page.get_by_role("button", name="Source", exact=True).click()
            area = page.get_by_role("textbox", name="Markdown source")
            area.wait_for(timeout=12000)
            area.fill(original.replace(
                "Source paragraph 100 unique content.",
                "Source paragraph 100 changed by user.",
            ))
            page.evaluate(
                "() => window.__lanternMdVisual.state.instance.restoreBookmark({line:203})"
            )
            page.get_by_role("button", name="Edit visually", exact=True).click()
            editor = page.locator(".md-visual-host .ProseMirror[contenteditable=true]")
            editor.wait_for(timeout=24000)
            target = editor.get_by_text("Source paragraph 100 changed by user.", exact=True)
            target.wait_for()
            box = target.bounding_box()
            self.assertIsNotNone(box)
            self.assertGreater(page.evaluate("scrollY"), 1000)
            self.assertLess(box["y"], 820)
            self.assertGreater(box["y"], 30)
            self.assertIn("Source paragraph 100 changed by user.", path.read_text(encoding="utf-8"))
        finally:
            context.close()


    def test_pending_diff_repeated_mode_switch_keeps_deep_location(self):
        original = "# Pending navigation\n\n" + "\n\n".join(
            f"Pending block {i} unique content." for i in range(190)
        ) + "\n"
        target = self.root / "pending-mode-anchor.md"
        target.write_text(original, encoding="utf-8")
        context = self.browser.new_context(viewport={"width": 1100, "height": 820})
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            page.goto(self.base + "/api/plugin/preview?p=pending-mode-anchor.md",
                      wait_until="domcontentloaded")
            marker_node = page.locator(".md-preview p").nth(126)
            marker_node.scroll_into_view_if_needed()
            page.evaluate("getSelection().removeAllRanges()")
            expected = page.evaluate(
                "() => window.LanternAnchorBridge.capture('preview').line")
            self.assertGreater(expected, 200)

            page.get_by_role("button", name="Source", exact=True).click()
            area = page.get_by_role("textbox", name="Markdown source")
            area.wait_for(timeout=12000)
            source = self.source_text(page)
            source = source.replace(
                "Pending block 126 unique content.",
                "Pending block 126 changed pending content.",
                1,
            )
            area.fill(source)
            page.wait_for_function(
                "() => !!window.__lanternMdVisual?.state?.workHash",
                timeout=10000,
            )
            self.assertEqual(target.read_text(encoding="utf-8"), source)

            # Put the Source viewport/caret back at the changed block before the
            # repeated mode switches.
            page.evaluate(
                "line => window.__lanternMdVisual.state.instance.restoreBookmark({line})",
                expected,
            )

            for cycle in range(3):
                page.get_by_role("button", name="Preview", exact=True).click()
                preview = page.locator("article.md-preview")
                preview.wait_for(state="visible", timeout=12000)
                changed = preview.get_by_text(
                    "Pending block 126 changed pending content.", exact=True)
                changed.wait_for(timeout=12000)
                rect = changed.bounding_box()
                self.assertGreater(page.evaluate("scrollY"), 400,
                                   f"Preview jumped to top on cycle {cycle}")
                self.assertIsNotNone(rect)
                self.assertGreater(rect["y"], 40)
                self.assertLess(rect["y"], 820)

                page.get_by_role("button", name="Edit visually", exact=True).click()
                editor = page.locator(".md-visual-host .ProseMirror[contenteditable=true]")
                editor.wait_for(timeout=24000)
                changed_visual = editor.get_by_text(
                    "Pending block 126 changed pending content.", exact=True)
                changed_visual.wait_for(timeout=12000)
                vrect = changed_visual.bounding_box()
                self.assertIsNotNone(vrect)
                self.assertGreater(page.evaluate("scrollY"), 400,
                                   f"Visual jumped to top on cycle {cycle}")
                self.assertLess(vrect["y"], 820)

                page.get_by_role("button", name="Source", exact=True).click()
                area.wait_for(timeout=12000)
                pos = self.source_position(page)
                self.assertGreater(pos["line"], 200)
                self.assertLessEqual(
                    pos["viewportFrom"], pos["selection"]["head"], pos
                )
                self.assertGreaterEqual(
                    pos["viewportTo"], pos["selection"]["head"], pos
                )

            self.assertEqual(target.read_text(encoding="utf-8"), source)
            self.assertEqual(errors, [])
        finally:
            context.close()

    def test_repeated_mode_roundtrip_keeps_same_preview_anchor(self):
        original = "# Roundtrip\n\n" + "\n\n".join(
            f"Unique block {i} for repeated mode navigation." for i in range(180)) + "\n"
        target = self.root / "repeated-mode-anchor.md"
        target.write_text(original, encoding="utf-8")
        context = self.browser.new_context(viewport={"width": 1100, "height": 820})
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            page.goto(self.base + "/api/plugin/preview?p=repeated-mode-anchor.md",
                      wait_until="domcontentloaded")
            marker = page.locator(".md-preview p").nth(118)
            marker.scroll_into_view_if_needed()
            page.evaluate("getSelection().removeAllRanges()")
            expected = page.evaluate(
                "() => window.LanternAnchorBridge.capture('preview').line")
            self.assertGreater(expected, 100)

            for cycle in range(3):
                page.get_by_role("button", name="Source", exact=True).click()
                page.get_by_role("textbox", name="Markdown source").wait_for(timeout=12000)
                page.get_by_role("button", name="Preview", exact=True).click()
                page.locator("article.md-preview").wait_for(state="visible", timeout=12000)
                after_source = page.evaluate(
                    "() => window.LanternAnchorBridge.capture('preview').line")
                self.assertEqual(after_source, expected, f"Source roundtrip drifted on cycle {cycle}")

                page.get_by_role("button", name="Edit visually", exact=True).click()
                page.locator(".md-visual-host .ProseMirror").wait_for(timeout=24000)
                page.get_by_role("button", name="Preview", exact=True).click()
                page.locator("article.md-preview").wait_for(state="visible", timeout=12000)
                after_visual = page.evaluate(
                    "() => window.LanternAnchorBridge.capture('preview').line")
                self.assertEqual(after_visual, expected, f"Visual roundtrip drifted on cycle {cycle}")
            self.assertEqual(errors, [])
        finally:
            context.close()

    def test_preview_long_table_continuation_is_structured_in_real_edge(self):
        # The 160-row Markdown Preview budget must not spill subsequent rows
        # into a paragraph. This fixture also exceeds the separate 64 KiB
        # *visual editor* threshold, which must not affect Preview rendering.
        path = self.root / "preview-long-table.md"
        original = (
            "# Detailed table\n\n"
            "| Number | Key | Value |\n"
            "| --- | --- | --- |\n"
            + "".join(
                f"| {i} | ROW-{i:03d} | " + ("a" * 190) + " |\n"
                for i in range(1, 361)
            )
            + "\n## Following section\n\nStill readable.\n"
        )
        self.assertGreater(len(original.encode("utf-8")), 64 * 1024)
        path.write_text(original, encoding="utf-8")
        context = self.browser.new_context(viewport={"width": 1366, "height": 900})
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            page.goto(self.base + "/api/plugin/preview?p=preview-long-table.md",
                      wait_until="domcontentloaded", timeout=20000)
            tables = page.locator("article.md-preview table")
            self.assertEqual(tables.count(), 3)
            self.assertEqual(tables.nth(0).locator("tbody tr").count(), 160)
            self.assertEqual(tables.nth(1).locator("tbody tr").count(), 160)
            self.assertEqual(tables.nth(2).locator("tbody tr").count(), 40)
            self.assertEqual(tables.nth(1).locator("thead th").first.inner_text(), "Number")
            self.assertEqual(tables.nth(2).locator("tbody tr").last.locator("td").nth(1).inner_text(), "ROW-360")
            self.assertTrue(page.get_by_role("heading", name="Following section").is_visible())
            paragraphs = page.locator("article.md-preview p").all_inner_texts()
            self.assertFalse(any("| 161 |" in text or "| 321 |" in text for text in paragraphs))
            self.assertIn("Still readable.", paragraphs)
            self.assertEqual(path.read_text(encoding="utf-8"), original)
            self.assertEqual(errors, [])
        finally:
            context.close()

    def test_dirty_visual_to_source_retains_unsaved_edits(self):
        path = self.root / "visual-dirty.md"
        original = "# Visual draft\n\nOriginal text.\n"
        path.write_text(original, encoding="utf-8")
        context = self.browser.new_context()
        page = context.new_page()
        try:
            page.goto(self.base + "/api/plugin/preview?p=visual-dirty.md", wait_until="domcontentloaded")
            page.get_by_role("button", name="Edit visually", exact=True).click()
            editor = page.locator(".md-visual-host .ProseMirror[contenteditable=true]")
            editor.wait_for(timeout=23000)
            paragraph = editor.locator("p").first
            paragraph.click()
            page.keyboard.press("End")
            page.keyboard.type(" appended")
            self.assertIn("appended", page.evaluate(
                "() => window.__lanternMdVisual.state.instance.getMarkdown()"))
            # Switch before the 2.4-second autosave delay. It must be a local
            # mode transition, not a write or a guessed reconstruction.
            page.get_by_role("button", name="Source", exact=True).click()
            area = page.get_by_role("textbox", name="Markdown source")
            area.wait_for(timeout=16000)
            self.assertIn("appended", self.source_text(page))
            self.assertTrue(page.evaluate("window.__lanternMdVisual.state.dirty"))
            self.assertIn("appended", path.read_text(encoding="utf-8"))
            page.keyboard.press("Control+s")
            page.locator(".md-visual-status").filter(has_text=re.compile(r"^Saved")).wait_for(timeout=13000)
            self.assertIn("appended", path.read_text(encoding="utf-8"))
        finally:
            context.close()

    @unittest.skip('Old B-overwrites-A policy removed; replaced by live-CAS coverage.')
    def test_source_two_clients_explicit_second_save_rebases_and_wins(self):
        path = self.root / "conflict.md"
        path.write_text("# Clients\n\nOriginal\n", encoding="utf-8")
        context = self.browser.new_context()
        a, b = context.new_page(), context.new_page()
        try:
            for page in (a, b):
                page.goto(self.base + "/api/plugin/preview?p=conflict.md", wait_until="domcontentloaded")
                page.get_by_role("button", name="Source", exact=True).click()
                page.get_by_role("textbox", name="Markdown source").wait_for(timeout=10000)

            a.get_by_role("textbox", name="Markdown source").fill("# Clients\n\nClient A\n")
            a.keyboard.press("Control+s")
            a.locator(".md-visual-status").filter(has_text=re.compile(r"^Saved")).wait_for(timeout=13000)
            self.assertEqual(path.read_text(encoding="utf-8"), "# Clients\n\nClient A\n")

            b.get_by_role("textbox", name="Markdown source").fill("# Clients\n\nClient B\n")
            b.keyboard.press("Control+s")
            b.locator(".md-visual-status").filter(has_text=re.compile(r"^Saved")).wait_for(timeout=13000)
            self.assertEqual(path.read_text(encoding="utf-8"), "# Clients\n\nClient B\n")
            self.assertFalse(b.evaluate("window.__lanternMdVisual.state.conflict"))
            self.assertEqual(
                b.evaluate("window.__lanternMdVisual.state.baseline"),
                "# Clients\n\nClient B\n",
            )
        finally:
            context.close()


    @unittest.skip('Old disk-rebase/Saved-baseline policy removed; replaced by live VS Code E2E.')
    def test_external_disk_edit_rebases_then_save_and_undo_becomes_pending_diff(self):
        path = self.root / "external-rebase.md"
        original = "# External\n\nOriginal disk text.\n"
        draft = "# External\n\nLantern draft.\n"
        external = "# External\n\nVS Code edit.\n"
        path.write_text(original, encoding="utf-8")

        context = self.browser.new_context(viewport={"width": 1100, "height": 820})
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            page.goto(self.base + "/api/plugin/preview?p=external-rebase.md",
                      wait_until="domcontentloaded")
            page.get_by_role("button", name="Source", exact=True).click()
            area = page.get_by_role("textbox", name="Markdown source")
            area.wait_for(timeout=12000)
            area.fill(draft)
            page.wait_for_function(
                "() => !!window.__lanternMdVisual?.state?.workHash",
                timeout=10000,
            )
            self.assertEqual(path.read_text(encoding="utf-8"), original)

            # Simulate VS Code or another external editor writing the real file.
            path.write_text(external, encoding="utf-8")
            page.evaluate("() => window.dispatchEvent(new Event('focus'))")
            page.wait_for_function(
                """() => window.__lanternMdVisual?.state?.baseline?.includes('VS Code edit.')""",
                timeout=10000,
            )
            self.assertEqual(self.source_text(page), draft)
            self.assertFalse(page.evaluate("() => window.__lanternMdVisual.state.conflict"))
            page.locator(".md-visual-status").filter(
                has_text="File changed outside Lantern"
            ).wait_for(timeout=10000)
            self.assertIn(
                "VS Code edit.",
                "\n".join(page.locator(".cm-lantern-deletion").all_inner_texts()),
            )

            # Explicit Save means the current working copy wins, but still through
            # a versioned CAS against the just-observed disk state.
            page.keyboard.press("Control+s")
            page.locator(".md-visual-status").filter(
                has_text=re.compile(r"^Saved")
            ).wait_for(timeout=13000)
            self.assertEqual(path.read_text(encoding="utf-8"), draft)
            self.assertEqual(
                page.evaluate("() => document.documentElement.dataset.mdPendingHunks"),
                "0",
            )
            self.assertFalse(page.evaluate("() => window.__lanternMdVisual.state.conflict"))

            # Saving must not destroy editor history. A later undo is simply a new
            # pending edit and must not mutate disk until the next explicit Save.
            area.click()
            page.keyboard.press("Control+End")
            page.keyboard.type("EXTRA")
            page.wait_for_function(
                "() => Number(document.documentElement.dataset.mdPendingHunks || '0') > 0",
                timeout=8000,
            )
            page.keyboard.press("Control+s")
            page.locator(".md-visual-status").filter(
                has_text=re.compile(r"^Saved")
            ).wait_for(timeout=13000)
            saved_with_extra = path.read_text(encoding="utf-8")
            self.assertIn("EXTRA", saved_with_extra)
            self.assertEqual(
                page.evaluate("() => document.documentElement.dataset.mdPendingHunks"),
                "0",
            )

            page.keyboard.press("Control+z")
            page.wait_for_function(
                "() => Number(document.documentElement.dataset.mdPendingHunks || '0') > 0",
                timeout=8000,
            )
            self.assertNotIn("EXTRA", self.source_text(page))
            self.assertEqual(path.read_text(encoding="utf-8"), saved_with_extra)
            self.assertTrue(page.evaluate("() => window.__lanternMdVisual.state.dirty"))
            self.assertEqual(errors, [])
        finally:
            context.close()

    def test_unsaved_source_moves_across_visual_preview_without_saving(self):
        path = self.root / "draft.md"
        original = "# Draft\n\nOriginal\n"
        draft = "# Draft\n\nUncommitted draft\n"
        path.write_text(original, encoding="utf-8")
        context = self.browser.new_context()
        page = context.new_page()
        navs = []
        page.on("framenavigated", lambda frame: navs.append(frame.url) if frame == page.main_frame else None)
        try:
            page.goto(self.base + "/api/plugin/preview?p=draft.md", wait_until="domcontentloaded")
            page.get_by_role("button", name="Source", exact=True).click()
            area = page.get_by_role("textbox", name="Markdown source")
            area.wait_for(timeout=12000)
            area.fill(draft)
            page.wait_for_function("() => !!window.__lanternMdVisual?.state?.workHash", timeout=10000)

            page.get_by_role("button", name="Edit visually", exact=True).click()
            editor = page.locator(".md-visual-host .ProseMirror[contenteditable=true]")
            editor.wait_for(timeout=24000)
            self.assertIn("Uncommitted draft", editor.inner_text())
            self.assertEqual(path.read_text(encoding="utf-8"), draft)

            page.get_by_role("button", name="Preview", exact=True).click()
            page.locator("article.md-preview").wait_for(state="visible", timeout=13000)
            self.assertIn("Uncommitted draft", page.locator("article.md-preview").inner_text())
            self.assertEqual(len(navs), 1)
            self.assertEqual(path.read_text(encoding="utf-8"), draft)

            page.get_by_role("button", name="Source", exact=True).click()
            area.wait_for(timeout=14000)
            self.assertEqual(self.source_text(page), draft)
            self.assertTrue(page.evaluate("() => window.__lanternMdVisual.state.dirty"))
        finally:
            context.close()
    def test_large_source_to_paged_visual_and_back(self):
        path = self.root / "large-switch.md"
        original = "# Large switch\n\n" + "".join(
            "## Section " + str(i) + "\n\n" + ("A" * 450) + "\n\n" for i in range(170)
        )
        self.assertGreater(len(original), 64 * 1024)
        path.write_text(original, encoding="utf-8")
        context = self.browser.new_context()
        page = context.new_page()
        navs = []
        page.on("framenavigated", lambda frame: navs.append(frame.url)
                if frame == page.main_frame else None)
        try:
            page.goto(self.base + "/api/plugin/preview?p=large-switch.md", wait_until="domcontentloaded")
            page.get_by_role("button", name="Source", exact=True).click()
            area = page.get_by_role("textbox", name="Markdown source")
            area.wait_for(timeout=17000)
            self.assertEqual(self.source_text(page), original)
            page.get_by_role("button", name="Edit visually", exact=True).click()
            page.wait_for_function(
                "() => !!window.__lanternMdPaged?.active", timeout=33000)
            self.assertEqual(page.evaluate("window.__lanternMdVisual.state.mode"), "paged")
            page.get_by_role("button", name="Source", exact=True).click()
            area.wait_for(timeout=20000)
            self.assertEqual(self.source_text(page), original)
            self.assertEqual(page.evaluate("window.__lanternMdVisual.state.mode"), "source")
            page.get_by_role("button", name="Preview", exact=True).click()
            page.locator("article.md-preview").wait_for(state="visible", timeout=15000)
            self.assertEqual(len(navs), 1)
            self.assertEqual(path.read_text(encoding="utf-8"), original)
        finally:
            context.close()

    def test_paged_unsaved_section_cannot_disappear_into_source(self):
        path = self.root / "paged-dirty-switch.md"
        original = "# Paged switch\n\nFirst paragraph.\n\n" + "".join(
            "## Section " + str(i) + "\n\n" + ("A" * 450) + "\n\n" for i in range(170)
        )
        path.write_text(original, encoding="utf-8")
        context = self.browser.new_context()
        page = context.new_page()
        try:
            page.goto(self.base + "/api/plugin/preview?p=paged-dirty-switch.md",
                      wait_until="domcontentloaded")
            page.get_by_role("button", name="Edit visually", exact=True).click()
            page.wait_for_function("() => !!window.__lanternMdPaged?.active", timeout=32000)
            paragraph = page.locator(".md-visual-host .ProseMirror p").first
            paragraph.click()
            page.keyboard.press("End")
            page.keyboard.type(" DRAFT")
            page.wait_for_function(
                "() => !!window.__lanternMdPaged && "
                "window.__lanternMdPaged.source.includes('DRAFT') && "
                "!window.__lanternMdPaged.saving", timeout=18000)
            self.assertIn("DRAFT", path.read_text(encoding="utf-8"))
            # Dirty edits are already on the original: no Save gate or draft loss.
            page.get_by_role("button", name="Source", exact=True).click()
            page.get_by_role("textbox", name="Markdown source").wait_for(timeout=17000)
            self.assertIn("DRAFT", self.source_text(page))
        finally:
            context.close()

    def test_41_kib_document_opens_entire_visual_not_section_editor(self):
        path = self.root / "41k-complete.md"
        parts = ["# Complete visual file\n\n"]
        for i in range(400):
            part = f"## Section {i}\n\nParagraph {i}: " + (
                "mixed **bold** normal text and Unicode tiếng Việt. " * 3) + "\n\n"
            if len("".join(parts + [part]).encode("utf-8")) >= 41*1024:
                break
            parts.append(part)
        original = "".join(parts) + "\nEND-OF-41K-DOCUMENT\n"
        self.assertGreater(len(original.encode("utf-8")), 40*1024)
        self.assertLess(len(original.encode("utf-8")), 43*1024)
        path.write_text(original, encoding="utf-8")
        context = self.browser.new_context(viewport={"width": 1200, "height": 850})
        page = context.new_page()
        saves = []
        page.on("request", lambda request: saves.append(request.url)
                if request.url.endswith(("/api/work/save","/api/work/write","/api/work/patch")) else None)
        try:
            page.goto(self.base + "/api/plugin/preview?p=41k-complete.md", wait_until="domcontentloaded")
            self.assertIn("END-OF-41K-DOCUMENT",page.locator("article.md-preview").inner_text())
            page.get_by_role("button",name="Edit visually",exact=True).click()
            page.wait_for_function("""() => window.__lanternMdVisual.state.mode !== 'preview'
                && !window.__lanternMdVisual.state.loading""",timeout=30000)
            self.assertEqual(page.evaluate("window.__lanternMdVisual.state.mode"), "visual")
            self.assertFalse(page.evaluate("!!window.__lanternMdPaged?.active"))
            editor=page.locator(".md-visual-host .ProseMirror[contenteditable=true]")
            editor.wait_for(timeout=18000)
            self.assertIn("END-OF-41K-DOCUMENT", editor.inner_text())
            self.assertIn("Section 0",editor.inner_text())
            # Read-only visual mounting must not write even after autosave idle.
            page.wait_for_timeout(2850)
            self.assertEqual(path.read_text(encoding="utf-8"),original)
            self.assertEqual(saves,[])
            print("MD_41K_FULL_VISUAL_LOAD_MS",page.evaluate(
                "window.__lanternMdMetrics.loadMs"),flush=True)
        finally:
            context.close()

    def test_41_kib_visual_conversion_review_shows_complete_end(self):
        path=self.root/"41k-review.md"
        parts=["# Conversion review\n\n| Name | Value |\n| - | :-: |\n| a | b |\n\n"]
        for i in range(400):
            part=f"## Heading {i}\n\nText with **bold** {i} " + (
                "and regular text words with links [here](#anchor). " * 3) + "\n\n"
            if len("".join(parts+[part]).encode("utf-8"))>=41*1024:
                break
            parts.append(part)
        original="".join(parts)+"\nREVIEW-FILE-END-MARKER\n"
        self.assertGreater(len(original.encode()),40*1024)
        self.assertLess(len(original.encode()),43*1024)
        path.write_text(original,encoding="utf-8")
        context=self.browser.new_context()
        page=context.new_page()
        try:
            page.goto(self.base+"/api/plugin/preview?p=41k-review.md",wait_until="domcontentloaded")
            page.get_by_role("button",name="Edit visually",exact=True).click()
            page.wait_for_function(
                "() => window.__lanternMdVisual.state.mode === 'visual' && !window.__lanternMdVisual.state.loading",
                timeout=30000)
            self.assertFalse(page.evaluate("window.__lanternMdVisual.state.roundtripSafe"))
            para=page.locator(".md-visual-host .ProseMirror p").first
            para.click()
            page.keyboard.press("End")
            page.keyboard.type(" EDIT")
            page.wait_for_function(
                "() => window.__lanternMdVisual.state.instance.getMarkdown() !== window.__lanternMdVisual.state.lastSaved",
                timeout=5000)
            page.get_by_role("button",name="Save",exact=True).click()
            review=page.locator("dialog.md-format-review")
            review.wait_for(timeout=15000)
            panels=review.locator("pre")
            self.assertEqual(panels.count(),2)
            self.assertIn("REVIEW-FILE-END-MARKER",panels.nth(0).inner_text())
            self.assertIn("REVIEW-FILE-END-MARKER",panels.nth(1).inner_text())
            review.get_by_role("button",name="Keep original / Cancel save").click()
            self.assertEqual(path.read_text(encoding="utf-8"),original)
        finally:
            context.close()


    def test_preview_keeps_source_working_copy_without_restore_prompt(self):
        path = self.root / "discard-source.md"
        original = "# Source draft\n\nKept disk version.\n"
        draft = "# Source draft\n\nUNSAVED-CACHE-MARKER\n"
        path.write_text(original, encoding="utf-8")
        context = self.browser.new_context()
        page = context.new_page()
        prompts = []
        page.on("dialog", lambda dlg: (prompts.append(dlg.message), dlg.dismiss()))
        try:
            page.goto(self.base + "/api/plugin/preview?p=discard-source.md")
            page.get_by_role("button", name="Source", exact=True).click()
            area = page.get_by_role("textbox", name="Markdown source")
            area.fill(draft)
            page.wait_for_function("() => !!window.__lanternMdVisual?.state?.workHash", timeout=10000)

            page.get_by_role("button", name="Preview", exact=True).click()
            page.locator("article.md-preview").wait_for(state="visible", timeout=12000)
            self.assertIn("UNSAVED-CACHE-MARKER", page.locator("article.md-preview").inner_text())
            self.assertEqual(path.read_text(encoding="utf-8"), draft)
            self.assertEqual(prompts, [])

            work = page.evaluate("""async () => {
                const r=await fetch('/api/work?p='+encodeURIComponent('discard-source.md'),
                  {cache:'no-store'});
                return await r.json();
            }""")
            self.assertEqual(work["state"], "pending")
            self.assertEqual(work["work"]["content"].replace("\r\n", "\n"), draft)

            page.get_by_role("button", name="Source", exact=True).click()
            area.wait_for()
            self.assertEqual(self.source_text(page), draft)
            self.assertEqual(prompts, [])
        finally:
            context.close()
    def test_reg_standalone_legacy_draft_migrates_and_lock_off_preserves_disk(self):
        import hashlib
        name = "legacy-recovery-pane.md"
        path = self.root / name
        original = "# Clean source\n\nReal disk content.\n"
        draft = "# Clean source\n\nRECOVERED-CACHE-CONTENT\n"
        path.write_bytes(original.encode())
        context = self.browser.new_context()
        page = context.new_page()
        page.add_init_script("sessionStorage.setItem('lantern-md-lock','off')")
        prompts = []
        page.on("dialog", lambda dialog: (prompts.append(dialog.message), dialog.accept()))
        try:
            page.goto(self.base + "/api/plugin/preview?p=" + name)
            legacy_key = self.base + ":" + name
            page.evaluate("""([key, content, version]) => new Promise((resolve,reject)=>{
                const req=indexedDB.open('lantern-md-drafts',1);
                req.onupgradeneeded=()=>req.result.createObjectStore('drafts');
                req.onerror=()=>reject(req.error);
                req.onsuccess=()=>{
                  const db=req.result;
                  const tx=db.transaction('drafts','readwrite');
                  tx.objectStore('drafts').put({content,version,at:Date.now()},key);
                  tx.oncomplete=()=>{db.close();resolve();};
                  tx.onerror=()=>reject(tx.error);
                };
            })""",[legacy_key,draft,hashlib.sha256(original.encode()).hexdigest()])
            page.get_by_role("button",name="Source",exact=True).click()
            page.get_by_role("textbox",name="Markdown source").wait_for()
            self.assertEqual(self.source_text(page), draft)
            self.assertEqual(len(prompts), 1)
            page.wait_for_function("() => window.__lanternMdVisual.state.ackedText.includes('RECOVERED-CACHE-CONTENT')")
            self.assertEqual(path.read_bytes(), original.encode())
            keys=page.evaluate("""() => new Promise((resolve,reject)=>{
                const req=indexedDB.open('lantern-md-drafts',1);
                req.onerror=()=>reject(req.error);
                req.onsuccess=()=>{
                  const db=req.result;
                  const get=db.transaction('drafts','readonly').objectStore('drafts').getAllKeys();
                  get.onsuccess=()=>{db.close();resolve(get.result);};
                  get.onerror=()=>reject(get.error);
                };
            })""")
            self.assertNotIn(legacy_key, keys)
        finally:
            context.close()

    def test_declining_old_draft_restoration_forgets_it(self):
        path=self.root/"declined-old-cache.md"
        original="# Clean source\n\nReal disk content.\n"
        path.write_text(original,encoding="utf-8")
        context=self.browser.new_context()
        page=context.new_page()
        prompts=[]
        page.on("dialog",lambda dialog:(prompts.append(dialog.message),dialog.dismiss()))
        try:
            page.goto(self.base+"/api/plugin/preview?p=declined-old-cache.md")
            key=self.base+":declined-old-cache.md"
            page.evaluate("""key => new Promise((resolve,reject)=>{
                const req=indexedDB.open('lantern-md-drafts',1);
                req.onupgradeneeded=()=>req.result.createObjectStore('drafts');
                req.onerror=()=>reject(req.error);
                req.onsuccess=()=>{
                  const db=req.result;
                  const tx=db.transaction('drafts','readwrite');
                  tx.objectStore('drafts').put({
                    content:'# Clean source\\n\\nSTALE-CACHE-CONTENT\\n',
                    version:'old-version',at:Date.now()},key);
                  tx.oncomplete=()=>{db.close();resolve();};
                  tx.onerror=()=>reject(tx.error);
                };
            })""",key)
            page.get_by_role("button",name="Source",exact=True).click()
            area=page.get_by_role("textbox",name="Markdown source")
            area.wait_for()
            self.assertEqual(self.source_text(page),original)
            self.assertEqual(len(prompts),1)
            page.get_by_role("button",name="Preview",exact=True).click()
            page.locator("article.md-preview").wait_for(state="visible")
            page.get_by_role("button",name="Source",exact=True).click()
            area.wait_for()
            self.assertEqual(self.source_text(page),original)
            self.assertEqual(len(prompts),1,"Dismissed cache should not prompt again")
        finally:
            context.close()

    def test_paged_confirmed_exit_clears_draft_and_preserves_file(self):
        path=self.root/"discard-paged.md"
        original="# Paged discard\n\nFirst paragraph.\n\n" + "".join(
            f"## Part {i}\n\n" + ("Some original text. " * 32) + "\n\n"
            for i in range(150)
        )
        self.assertGreater(len(original.encode("utf-8")),64*1024)
        path.write_text(original,encoding="utf-8")
        context=self.browser.new_context()
        page=context.new_page()
        prompts=[]
        page.on("dialog",lambda dlg:(prompts.append(dlg.message),dlg.accept()))
        try:
            page.goto(self.base+"/api/plugin/preview?p=discard-paged.md",wait_until="domcontentloaded")
            # Hold backend writes so this specifically tests a dirty exit, not
            # an autosave that happened while Playwright was waiting on IndexedDB.
            page.route("**/api/work/write",lambda route: route.abort())
            page.get_by_role("button",name="Edit visually",exact=True).click()
            page.wait_for_function(
                "() => !!window.__lanternMdPaged?.active && !window.__lanternMdPaged.loadingPage && window.__lanternMdPaged.pageNumber >= 0",
                timeout=30000)
            para=page.locator(".md-visual-host .ProseMirror p").first
            para.click()
            page.keyboard.press("End")
            page.keyboard.type(" UNSAVED-PAGED-MARKER")
            key="paged:"+self.base+":discard-paged.md"
            page.wait_for_function("""key=>new Promise(resolve=>{
                const req=indexedDB.open('lantern-md-drafts',1);
                req.onsuccess=()=>{
                  const db=req.result;
                  const get=db.transaction('drafts','readonly').objectStore('drafts').get(key);
                  get.onsuccess=()=>{resolve(!!get.result?.content?.includes('UNSAVED-PAGED-MARKER'));db.close()};
                };
            })""",arg=key,timeout=7000)
            self.assertTrue(page.evaluate(
                "() => window.__lanternMdPaged.currentText() !== window.__lanternMdPaged.lastSaved"),
                "Changing editor text must be treated as unsaved even if the dirty flag races")
            # Milkdown's non-lossless conversion requires explicit review;
            # approve the format conversion, then exercise the failed write.
            review=page.locator('dialog.md-format-review')
            review.wait_for(state='visible',timeout=13000)
            review.get_by_role('button',name='Accept changes & Save').click()
            review.wait_for(state='detached',timeout=10000)
            # A failed write must not discard this section or close the editor.
            page.get_by_role("button",name="Preview",exact=True).click()
            page.wait_for_function(
                "() => !!window.__lanternMdPaged?.active && "
                "!window.__lanternMdPaged.saving",timeout=12000)
            self.assertIn("UNSAVED-PAGED-MARKER",
                          page.locator("#md-paged-edit-host").inner_text())
            self.assertEqual(path.read_text(encoding="utf-8"),original)
            # Restore the network, and prove close writes the real file and
            # clears the recovery cache instead of asking to discard work.
            page.unroute("**/api/work/write")
            page.get_by_role("button",name="Save",exact=True).click()
            page.wait_for_function(
                "() => !!window.__lanternMdPaged?.source.includes('UNSAVED-PAGED-MARKER')"
                " && !window.__lanternMdPaged.saving",timeout=17000)
            self.assertIn("UNSAVED-PAGED-MARKER",path.read_text(encoding="utf-8"))
            page.get_by_role("button",name="Preview",exact=True).click()
            page.locator("article.md-preview").wait_for(state="visible",timeout=12000)
            cached=page.evaluate("""key=>new Promise(resolve=>{
                const req=indexedDB.open('lantern-md-drafts',1);
                req.onsuccess=()=>{
                  const db=req.result;
                  const get=db.transaction('drafts','readonly').objectStore('drafts').get(key);
                  get.onsuccess=()=>{resolve(get.result||null);db.close()};
                };
            })""",arg=key)
            self.assertIsNone(cached)
            self.assertEqual(prompts,[])
        finally:
            context.close()

    def test_direct_edit_uses_pane_source_and_preserves_each_clients_text(self):
        path = self.root / "legacy.md"
        original = "# Legacy\n\nOriginal\n"
        path.write_bytes(original.encode())
        contexts = [self.browser.new_context() for _ in range(2)]
        try:
            identities = []
            pages = []
            for context, who in zip(contexts, ("Client A", "Client B")):
                # Each client stages its change before either tries to publish.
                context.add_init_script("sessionStorage.setItem('lantern-md-lock','off')")
                page = context.new_page()
                pages.append(page)
                page.goto(self.base + "/legacy.md?edit=1", wait_until="domcontentloaded")
                source = page.locator(".cm-content")
                source.wait_for(state="visible", timeout=12000)
                self.assertFalse(page.evaluate("() => window.__lanternMdVisual.lockOn"))
                self.assertEqual(page.locator("#editarea").count(), 0)
                self.assertTrue(page.get_by_role("button", name="Preview", exact=True).is_visible())
                with page.expect_response(lambda r: r.url.endswith(("/api/work/write", "/api/work/patch"))
                                          and r.request.method == "POST" and r.ok, timeout=12000) as staged:
                    source.click()
                    page.keyboard.press("Control+a")
                    page.keyboard.insert_text("# Legacy\n\n" + who + "\n")
                identities.append(staged.value.request.post_data_json["paneInstanceId"])
            self.assertNotEqual(identities[0], identities[1])
            self.assertEqual(path.read_text(encoding="utf-8"), original)
            a, b = pages
            with a.expect_response(lambda r: r.url.endswith("/api/work/save") and r.ok) as published:
                a.keyboard.press("Control+s")
            self.assertEqual(published.value.json()["conflicts"], [])
            self.assertEqual(path.read_text(encoding="utf-8"), "# Legacy\n\nClient A\n")
            with b.expect_response(lambda r: r.url.endswith("/api/work/save") and r.ok) as stale:
                b.keyboard.press("Control+s")
            self.assertTrue(stale.value.json()["conflicts"], "overlap must remain unresolved")
            self.assertEqual(path.read_text(encoding="utf-8"), "# Legacy\n\nClient A\n")
            self.assertIn("Client B", stale.value.json()["userDraft"]["content"])
        finally:
            for context in contexts:
                context.close()

    def test_source_changes_stay_off_disk_until_explicit_save(self):
        initial = "# Save only\n\nOriginal disk text.\n"
        changed = "# Save only\n\nPending browser draft.\n"
        path = self.root / "save-only-source.md"
        path.write_text(initial, encoding="utf-8")
        test_id = "source-user-draft"
        viewport = {"width": 1180, "height": 820}
        context, page, observations, metadata, trace_path = self.start_observation(test_id, viewport)
        try:
            page.goto(self.base + "/api/plugin/preview?p=save-only-source.md",
                      wait_until="domcontentloaded")
            page.get_by_role("button", name="Source", exact=True).click()
            source = page.get_by_role("textbox", name="Markdown source")
            source.wait_for(state="visible")
            with page.expect_response(
                lambda response: response.url.endswith(("/api/work/patch", "/api/work/write"))
                and response.request.method == "POST"
                and response.request.post_data_json.get("userDraft") is True,
                timeout=15000,
            ) as wrote:
                source.fill(changed)
            self.assertTrue(wrote.value.ok)
            page.wait_for_function("() => window.__lanternMdVisual?.state?.dirty === true")
            page.wait_for_timeout(3400)
            state = page.evaluate("async () => await (await fetch('/api/work?p=save-only-source.md&paneInstanceId=11111111-1111-4111-8111-111111111111')).json()")
            original_bytes = path.read_bytes()
            self.assertEqual(state["saved"]["content"].encode("utf-8"), original_bytes)
            self.assertEqual(state["userDraft"]["content"].replace("\r\n", "\n"), changed)
            draft = Path(state["tempPath"]).parent / ".user_draft.md"
            self.assertTrue(draft.is_file())
            self.assertEqual(draft.read_text(encoding="utf-8").replace("\r\n", "\n"), changed)
            self.assertEqual(path.read_bytes(), original_bytes)
            self.assertTrue(page.evaluate("() => window.__lanternMdVisual.state.dirty"))

            with page.expect_response(
                lambda response: response.url.endswith("/api/work/save")
                and response.request.method == "POST",
                timeout=15000,
            ) as saved:
                page.keyboard.press("Control+S")
            self.assertTrue(saved.value.ok)
            page.wait_for_function(
                "async () => { const s=await (await fetch('/api/work?p=save-only-source.md&paneInstanceId=11111111-1111-4111-8111-111111111111')).json(); "
                "return !s.userDraft && s.saved?.content === " + json.dumps(changed) + "; }",
                timeout=12000,
            )
            self.assertEqual(path.read_bytes().decode("utf-8").replace("\r\n", "\n"), changed)
            self.assertFalse(draft.exists())
            self.assertFalse(page.evaluate("() => window.__lanternMdVisual.state.dirty"))
        finally:
            self.finish_observation(context, page, observations, metadata, trace_path)

    def test_source_pending_diff_is_visual_only_and_clears_after_save(self):
        initial = (
            "# Diff review\n"
            "keep\n"
            "delete me\n"
            "anchor\n"
            "change me\n"
            "end\n"
        )
        changed = (
            "# Diff review\n"
            "keep\n"
            "anchor\n"
            "changed\n"
            "end\n"
            "added line\n"
        )
        path = self.root / "source-pending-diff.md"
        path.write_text(initial, encoding="utf-8")
        context = self.browser.new_context(viewport={"width": 1180, "height": 850})
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            page.goto(self.base + "/api/plugin/preview?p=source-pending-diff.md",
                      wait_until="domcontentloaded")
            page.get_by_role("button", name="Source", exact=True).click()
            source = page.get_by_role("textbox", name="Markdown source")
            source.wait_for(state="visible")
            source.fill(changed)
            page.wait_for_function(
                "() => Number(document.documentElement.dataset.mdPendingHunks || 0) >= 3",
                timeout=8000,
            )

            self.assertGreater(page.locator(".cm-lantern-diff-add").count(), 0)
            self.assertGreater(page.locator(".cm-lantern-diff-mod").count(), 0)
            deletion = page.locator(".cm-lantern-deletion")
            self.assertGreater(deletion.count(), 0)
            deletion_text = "\n".join(deletion.all_inner_texts())
            self.assertIn("delete me", deletion_text)

            # Diff chrome is outside the draft value and never serializes.
            self.assertEqual(self.source_text(page), changed)
            self.assertNotIn("Removed near line", self.source_text(page))
            self.assertEqual(path.read_text(encoding="utf-8"), changed)

            page.keyboard.press("Control+S")
            page.wait_for_function(
                "() => { const s=window.__lanternMdVisual?.state; return !!s && !s.saving && !s.dirty; }",
                timeout=8000,
            )
            page.wait_for_function(
                "() => Number(document.documentElement.dataset.mdPendingHunks || 0) === 0",
                timeout=5000,
            )
            self.assertEqual(path.read_text(encoding="utf-8"), changed)
            self.assertEqual(page.locator(".cm-lantern-deletion").count(), 0)
            self.assertEqual(errors, [])
        finally:
            context.close()

    @unittest.skip('Private Pi staging removed; replaced by native real-path bot tests.')
    def test_pi_working_copy_merges_with_human_typing_without_touching_disk(self):
        initial = "# Pi merge\nalpha\nbeta\ngamma\nomega\n"
        path = self.root / "pi-working-merge.md"
        path.write_text(initial, encoding="utf-8")
        context = self.browser.new_context(viewport={"width": 1180, "height": 850})
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            page.goto(self.base + "/api/plugin/preview?p=pi-working-merge.md",
                      wait_until="domcontentloaded")
            page.get_by_role("button", name="Source", exact=True).click()
            source = page.get_by_role("textbox", name="Markdown source")
            source.wait_for(state="visible")

            async_write = """async ({text}) => {
              const state=await (await fetch('/api/work?p='+encodeURIComponent('pi-working-merge.md'),
                {cache:'no-store'})).json();
              const response=await fetch('/api/work/write',{
                method:'POST',headers:{'Content-Type':'application/json'},
                body:JSON.stringify({
                  path:'pi-working-merge.md',
                  content:text,
                  expectHash:state.work?.hash ?? null,
                  baseVersion:state.saved.version,
                })
              });
              const data=await response.json();
              if(!response.ok)throw new Error(data.error||'work write failed');
              return data;
            }"""

            # Pi turn starts from exactly the flushed editor state.
            work_hash = page.evaluate("() => window.__lanternMdVisual.beginBotTurn()")
            self.assertIsNone(work_hash)
            human = "# Pi merge\nalpha\nHUMAN BETA\ngamma\nomega\n"
            source.fill(human)

            # Pi changes a non-overlapping line in the same working copy.
            pi_work = "# Pi merge\nalpha\nbeta\ngamma\nPI OMEGA\n"
            update = page.evaluate(async_write, {"text": pi_work})
            page.evaluate(
                """async ({hash}) => await window.__lanternMdVisual.onWorkChanged(
                     'pi-working-merge.md',hash,true)""",
                {"hash": update["hash"]},
            )
            merged = "# Pi merge\nalpha\nHUMAN BETA\ngamma\nPI OMEGA\n"
            self.assertEqual(self.source_text(page), merged)
            self.assertEqual(path.read_text(encoding="utf-8"), initial)
            working = page.evaluate("""async () =>
              await (await fetch('/api/work?p='+encodeURIComponent('pi-working-merge.md'),
                {cache:'no-store'})).json()""")
            self.assertEqual(working["work"]["content"], merged)

            # New turn: human and Pi modify the same line. Human text wins.
            page.evaluate("() => window.__lanternMdVisual.beginBotTurn()")
            human2 = "# Pi merge\nalpha\nHUMAN BETA\nHUMAN GAMMA\nPI OMEGA\n"
            source.fill(human2)
            pi2 = "# Pi merge\nalpha\nHUMAN BETA\nPI GAMMA\nPI OMEGA\n"
            update2 = page.evaluate(async_write, {"text": pi2})
            page.evaluate(
                """async ({hash}) => await window.__lanternMdVisual.onWorkChanged(
                     'pi-working-merge.md',hash,true)""",
                {"hash": update2["hash"]},
            )
            self.assertEqual(self.source_text(page), human2)
            self.assertIn("overlapping hunk", page.locator(".md-visual-status").inner_text())
            self.assertEqual(path.read_text(encoding="utf-8"), initial)

            page.keyboard.press("Control+S")
            page.wait_for_function(
                "() => { const s=window.__lanternMdVisual?.state; return !!s && !s.saving && !s.dirty; }",
                timeout=10000,
            )
            self.assertEqual(path.read_text(encoding="utf-8"), human2)
            self.assertEqual(errors, [])
        finally:
            context.close()
    def test_dirty_source_can_switch_to_visual_without_saving_real_file(self):
        initial = "# Draft mode switch\n\nOriginal paragraph.\n"
        draft = "# Draft mode switch\n\nPending paragraph.\n"
        path = self.root / "dirty-source-visual.md"
        path.write_text(initial, encoding="utf-8")
        context = self.browser.new_context(viewport={"width": 1100, "height": 820})
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            page.goto(self.base + "/api/plugin/preview?p=dirty-source-visual.md",
                      wait_until="domcontentloaded")
            page.get_by_role("button", name="Source", exact=True).click()
            source = page.get_by_role("textbox", name="Markdown source")
            source.wait_for(timeout=12000)
            source.fill(draft)
            page.wait_for_function(
                "() => !!window.__lanternMdVisual?.state?.workHash",
                timeout=10000,
            )
            self.assertEqual(path.read_text(encoding="utf-8"), draft)

            page.get_by_role("button", name="Edit visually", exact=True).click()
            editor = page.locator(".md-visual-host .ProseMirror[contenteditable=true]")
            editor.wait_for(timeout=24000)
            self.assertIn("Pending paragraph.", editor.inner_text())
            self.assertEqual(path.read_text(encoding="utf-8"), draft)
            self.assertEqual(page.evaluate("() => window.__lanternMdVisual.state.mode"), "visual")
            self.assertTrue(page.evaluate("() => !!window.__lanternMdVisual.state.workHash"))
            self.assertEqual(errors, [])
        finally:
            context.close()

    @unittest.skip('Old Save-commits-real expectation removed; replaced by live real/md_temp E2E.')
    def test_external_disk_edit_visual_save_then_undo_is_pending(self):
        original = "# External Visual\n\nOriginal text.\n"
        external = "# External Visual\n\nVS Code changed this file.\n"
        path = self.root / "external-visual-undo.md"
        path.write_text(original, encoding="utf-8")
        context = self.browser.new_context(viewport={"width": 1100, "height": 820})
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            page.goto(self.base + "/api/plugin/preview?p=" + path.name,
                      wait_until="domcontentloaded")
            page.get_by_role("button", name="Edit visually", exact=True).click()
            editor = page.locator(".md-visual-host .ProseMirror[contenteditable=true]")
            editor.wait_for(timeout=24000)
            editor.get_by_text("Original text.", exact=True).click()
            page.keyboard.press("End")
            page.keyboard.type(" LOCAL")
            page.wait_for_function(
                "() => !!window.__lanternMdVisual.state.workHash",
                timeout=9000,
            )
            path.write_text(external, encoding="utf-8")
            page.evaluate("() => window.dispatchEvent(new Event('focus'))")
            page.wait_for_function(
                "() => window.__lanternMdVisual.state.baseline.includes('VS Code changed')",
                timeout=9000,
            )
            self.assertIn("Original text. LOCAL", editor.inner_text())
            self.assertEqual(path.read_text(encoding="utf-8"), external)
            page.keyboard.press("Control+s")
            page.wait_for_function(
                "() => document.documentElement.dataset.mdPendingHunks === '0' &&"
                " !window.__lanternMdVisual.state.saving && "
                " !window.__lanternMdVisual.state.dirty",
                timeout=14000,
            )
            saved = path.read_text(encoding="utf-8")
            self.assertIn("Original text. LOCAL", saved)
            self.assertNotIn("VS Code changed", saved)
            page.keyboard.press("Control+z")
            page.wait_for_function(
                "() => Number(document.documentElement.dataset.mdPendingHunks || 0) > 0",
                timeout=9000,
            )
            current = page.evaluate(
                "() => window.__lanternMdVisual.state.instance.getMarkdown()"
            )
            self.assertNotIn("Original text. LOCAL", current)
            self.assertEqual(path.read_text(encoding="utf-8"), saved)
            self.assertEqual(errors, [])
        finally:
            context.close()


    def test_visual_save_then_undo_reopens_pending_diff_without_disk_write(self):
        source = "# Save undo\n\nStart paragraph.\n\nEditable paragraph.\n"
        path = self.root / "visual-undo-save.md"
        path.write_text(source, encoding="utf-8")
        context = self.browser.new_context(viewport={"width": 1100, "height": 820})
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            page.goto(self.base + "/api/plugin/preview?p=" + path.name,
                      wait_until="domcontentloaded")
            page.get_by_role("button", name="Edit visually", exact=True).click()
            editor = page.locator(".md-visual-host .ProseMirror[contenteditable=true]")
            editor.wait_for(timeout=24000)
            editor.get_by_text("Editable paragraph.", exact=True).click()
            page.keyboard.press("End")
            page.keyboard.type(" NEW")
            page.wait_for_function(
                "() => Number(document.documentElement.dataset.mdPendingHunks || 0) > 0",
                timeout=9000,
            )
            page.keyboard.press("Control+s")
            page.wait_for_function(
                "() => !window.__lanternMdVisual.state.saving && "
                "document.documentElement.dataset.mdPendingHunks === '0'",
                timeout=14000,
            )
            saved = path.read_text(encoding="utf-8")
            self.assertIn("Editable paragraph. NEW", saved)
            self.assertEqual(editor.locator(".md-visual-diff-add,.md-visual-diff-mod").count(), 0)
            page.keyboard.press("Control+z")
            page.wait_for_function(
                "() => Number(document.documentElement.dataset.mdPendingHunks || 0) > 0",
                timeout=9000,
            )
            current = page.evaluate("() => window.__lanternMdVisual.state.instance.getMarkdown()")
            self.assertNotIn("Editable paragraph. NEW", current)
            # The diff draws from the local transaction immediately; the real
            # file write is async and must be confirmed by the server first.
            page.wait_for_function(
                "() => !window.__lanternMdVisual.state.ackedText.includes('Editable paragraph. NEW')",
                timeout=12000,
            )
            self.assertNotIn("Editable paragraph. NEW", path.read_text(encoding="utf-8"))
            self.assertTrue(page.evaluate("() => window.__lanternMdVisual.state.dirty"))
            self.assertEqual(errors, [])
        finally:
            context.close()


    def test_visual_pending_diff_is_decorative_editable_and_not_serialized(self):
        baseline = (
            "# Visual diff\n\n"
            "Alpha block.\n\n"
            "Old value.\n\n"
            "Delete me.\n\n"
            "Tail block.\n"
        )
        draft = (
            "# Visual diff\n\n"
            "Alpha block.\n\n"
            "New value.\n\n"
            "Tail block.\n\n"
            "Added end.\n"
        )
        path = self.root / "visual-pending-diff.md"
        path.write_text(baseline, encoding="utf-8")
        context = self.browser.new_context(viewport={"width": 1100, "height": 820})
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            page.goto(self.base + "/api/plugin/preview?p=visual-pending-diff.md",
                      wait_until="domcontentloaded")
            page.get_by_role("button", name="Source", exact=True).click()
            source = page.get_by_role("textbox", name="Markdown source")
            source.wait_for(timeout=12000)
            source.fill(draft)
            page.wait_for_function(
                "() => !!window.__lanternMdVisual?.state?.workHash",
                timeout=10000,
            )
            self.assertEqual(path.read_text(encoding="utf-8"), draft)

            page.get_by_role("button", name="Edit visually", exact=True).click()
            editor = page.locator(".md-visual-host .ProseMirror[contenteditable=true]")
            editor.wait_for(timeout=24000)
            page.wait_for_function(
                "() => document.documentElement.dataset.mdVisualDiff === 'mapped'",
                timeout=12000,
            )

            mod = editor.locator(".md-visual-diff-mod")
            added = editor.locator(".md-visual-diff-add")
            ghost = editor.locator(".md-visual-deletion[data-md-diff-ghost=true]")
            self.assertGreater(mod.count(), 0)
            self.assertTrue(any("New value." in text for text in mod.all_inner_texts()))
            # Presence of a ProseMirror decoration is insufficient if theme CSS
            # renders it invisible. Assert the real Edge-computed highlight.
            page.wait_for_function("""() => {
              const node=document.querySelector('.md-visual-host .md-visual-diff-mod');
              if (!node) return false;
              const css=getComputedStyle(node);
              return css.backgroundColor !== 'rgba(0, 0, 0, 0)'
                && css.backgroundColor !== 'transparent'
                && css.boxShadow !== 'none';
            }""", timeout=8000)
            self.assertGreater(added.count(), 0)
            self.assertTrue(any("Added end." in text for text in added.all_inner_texts()))
            ghost_text = "\n".join(ghost.all_inner_texts())
            self.assertIn("Old value.", ghost_text)
            self.assertIn("Delete me.", ghost_text)
            self.assertNotIn("Replaced saved text", ghost_text)

            serialized = page.evaluate(
                "() => window.__lanternMdVisual.state.instance.getMarkdown()"
            )
            self.assertEqual(serialized, draft)
            self.assertNotIn("Old value.", serialized)
            self.assertNotIn("md-visual-diff", serialized)
            self.assertEqual(path.read_text(encoding="utf-8"), draft)

            tail = editor.locator("p").filter(has_text="Tail block.").first
            tail.click()
            page.keyboard.press("End")
            page.keyboard.type(" HUMAN")
            page.wait_for_function(
                """() => [...document.querySelectorAll('.md-visual-host .md-visual-diff-mod')]
                  .some(x => x.textContent.includes('Tail block. HUMAN'))""",
                timeout=8000,
            )
            edited = page.evaluate(
                "() => window.__lanternMdVisual.state.instance.getMarkdown()"
            )
            self.assertIn("Tail block. HUMAN", edited)
            self.assertNotIn("Old value.", edited)
            self.assertIn("Tail block. HUMAN", path.read_text(encoding="utf-8"))

            page.keyboard.press("Control+s")
            page.wait_for_function(
                "() => { const s=window.__lanternMdVisual?.state; return !!s && !s.saving && !s.dirty && !s.workHash; }",
                timeout=12000,
            )
            saved = path.read_text(encoding="utf-8")
            self.assertIn("Tail block. HUMAN", saved)
            self.assertNotIn("Old value.", saved)
            page.wait_for_function(
                "() => document.documentElement.dataset.mdPendingHunks === '0'",
                timeout=6000,
            )
            self.assertEqual(editor.locator(".md-visual-diff-add,.md-visual-diff-mod,.md-visual-deletion").count(), 0)
            self.assertEqual(errors, [])
        finally:
            context.close()

    def test_preview_pending_diff_survives_reload_and_clears_after_save(self):
        baseline = (
            "# Preview diff\n\n"
            "Keep block.\n\n"
            "Old value.\n\n"
            "Stable block.\n\n"
            "Delete me.\n\n"
            "Tail block.\n"
        )
        draft = (
            "# Preview diff\n\n"
            "Keep block.\n\n"
            "New value.\n\n"
            "Stable block.\n\n"
            "Tail block.\n\n"
            "Added end.\n"
        )
        path = self.root / "preview-pending-diff.md"
        path.write_text(baseline, encoding="utf-8")
        context = self.browser.new_context(viewport={"width": 1100, "height": 820})
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            page.goto(self.base + "/api/plugin/preview?p=preview-pending-diff.md",
                      wait_until="domcontentloaded")
            page.get_by_role("button", name="Source", exact=True).click()
            source = page.get_by_role("textbox", name="Markdown source")
            source.wait_for(timeout=12000)
            source.fill(draft)
            page.wait_for_function(
                "() => !!window.__lanternMdVisual?.state?.workHash",
                timeout=10000,
            )
            self.assertEqual(path.read_text(encoding="utf-8"), draft)

            page.get_by_role("button", name="Preview", exact=True).click()
            article = page.locator("article.md-preview")
            article.wait_for(state="visible", timeout=12000)
            article.get_by_text("New value.", exact=True).wait_for(timeout=12000)
            mod = page.locator("article.md-preview .md-preview-diff-mod")
            added = page.locator("article.md-preview .md-preview-diff-add")
            ghost = page.locator("article.md-preview .md-preview-deletion")
            self.assertGreater(mod.count(), 0)
            self.assertIn("New value.", mod.all_inner_texts())
            self.assertGreater(added.count(), 0)
            self.assertTrue(any("Added end." in text for text in added.all_inner_texts()))
            ghost_text = "\n".join(ghost.all_inner_texts())
            self.assertIn("Old value.", ghost_text)
            self.assertIn("Delete me.", ghost_text)
            self.assertEqual(ghost.locator("[data-l]").count(), 0)
            self.assertGreater(
                int(page.evaluate("() => document.documentElement.dataset.mdPendingHunks || '0'")),
                0,
            )
            self.assertEqual(path.read_text(encoding="utf-8"), draft)

            page.reload(wait_until="domcontentloaded")
            article = page.locator("article.md-preview")
            article.wait_for(state="visible", timeout=12000)
            article.get_by_text("New value.", exact=True).wait_for(timeout=12000)
            self.assertGreater(page.locator("article.md-preview .md-preview-diff-mod").count(), 0)
            self.assertIn(
                "Delete me.",
                "\n".join(page.locator("article.md-preview .md-preview-deletion").all_inner_texts()),
            )
            self.assertEqual(path.read_text(encoding="utf-8"), draft)

            page.get_by_role("button", name="Source", exact=True).click()
            source = page.get_by_role("textbox", name="Markdown source")
            source.wait_for(timeout=12000)
            self.assertEqual(self.source_text(page), draft)
            page.keyboard.press("Control+S")
            page.wait_for_function(
                "() => { const s=window.__lanternMdVisual?.state; return !!s && !s.saving && !s.dirty && !s.workHash; }",
                timeout=12000,
            )
            page.get_by_role("button", name="Preview", exact=True).click()
            article = page.locator("article.md-preview")
            article.wait_for(state="visible", timeout=12000)
            article.get_by_text("New value.", exact=True).wait_for(timeout=12000)
            self.assertEqual(page.locator("article.md-preview .md-preview-deletion").count(), 0)
            self.assertEqual(page.locator("article.md-preview .md-preview-diff-add").count(), 0)
            self.assertEqual(page.locator("article.md-preview .md-preview-diff-mod").count(), 0)
            self.assertEqual(path.read_text(encoding="utf-8"), draft)
            self.assertEqual(errors, [])
        finally:
            context.close()

    def test_working_copy_survives_preview_and_only_save_changes_real_file(self):
        initial = "# Working copy\n\nSaved body\n"
        draft = "# Working copy changed\n\nPending body\n"
        path = self.root / "working-copy-preview.md"
        path.write_text(initial, encoding="utf-8")
        context = self.browser.new_context(viewport={"width": 1100, "height": 820})
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            page.goto(self.base + "/api/plugin/preview?p=working-copy-preview.md",
                      wait_until="domcontentloaded")
            page.get_by_role("button", name="Source", exact=True).click()
            source = page.get_by_role("textbox", name="Markdown source")
            source.wait_for(timeout=12000)
            source.fill(draft)

            page.wait_for_function(
                "() => !!window.__lanternMdVisual?.state?.workHash",
                timeout=10000,
            )
            self.assertEqual(path.read_text(encoding="utf-8"), draft)
            work = page.evaluate("""async () => {
                const r=await fetch('/api/work?p='+encodeURIComponent('working-copy-preview.md'),
                  {cache:'no-store'});
                return await r.json();
            }""")
            self.assertEqual(work["state"], "pending")
            self.assertEqual(work["work"]["content"].replace("\r\n", "\n"), draft)

            page.get_by_role("button", name="Preview", exact=True).click()
            page.get_by_role("heading", name="Working copy changed").wait_for(timeout=12000)
            self.assertIn("Pending body", page.locator("article.md-preview").inner_text())
            self.assertEqual(path.read_text(encoding="utf-8"), draft)

            page.get_by_role("button", name="Source", exact=True).click()
            source.wait_for(timeout=12000)
            self.assertEqual(self.source_text(page), draft)

            page.keyboard.press("Control+S")
            page.wait_for_function(
                "() => { const s=window.__lanternMdVisual?.state; return !!s && !s.saving && !s.dirty && !s.workHash; }",
                timeout=12000,
            )
            self.assertEqual(path.read_text(encoding="utf-8"), draft)
            clean = page.evaluate("""async () => {
                const r=await fetch('/api/work?p='+encodeURIComponent('working-copy-preview.md'),
                  {cache:'no-store'});
                return await r.json();
            }""")
            self.assertEqual(clean["state"], "clean")
            self.assertIsNone(clean["work"])
            self.assertEqual(errors, [])
        finally:
            context.close()

if __name__ == "__main__":
    unittest.main()
