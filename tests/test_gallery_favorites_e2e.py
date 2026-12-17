"""Isolated real-browser Favorites regression; opt-in, never touches live Lantern."""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.environ.get("LANTERN_E2E") == "1", "set LANTERN_E2E=1")
class FavoritesE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from playwright.sync_api import sync_playwright
        cls.temp = tempfile.TemporaryDirectory(prefix="lantern-favorites-e2e-")
        cls.addClassCleanup(cls.temp.cleanup)
        tmp = Path(cls.temp.name)
        cls.shared = tmp / "shared"
        cls.shared.mkdir()
        cls.file = cls.shared / "Dấu # & 100%.txt"
        cls.file.write_text("preserve contents", encoding="utf-8")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        cls.base = f"http://127.0.0.1:{port}"
        config = tmp / "config.yaml"
        cls.config_path = config
        config.write_text("\n".join([
            f'root: "{cls.shared.as_posix()}"', f'port: {port}',
            'host: "127.0.0.1"', 'title: "Favorites isolated E2E"',
            f'cache_dir: "{(tmp / "cache").as_posix()}"',
            'terminal_enabled: false', 'folder_preview_enabled: false',
        ]) + "\n", encoding="utf-8")
        cls.server_log = open(tmp / "server.log", "w", encoding="utf-8")
        cls.addClassCleanup(cls.server_log.close)
        cls.server = subprocess.Popen([sys.executable, str(ROOT / "main.py"), "--config", str(config)],
                                      cwd=ROOT, stdout=cls.server_log, stderr=subprocess.STDOUT)
        cls.addClassCleanup(cls.stop_server)
        deadline = time.monotonic() + 20
        while True:
            try:
                with urllib.request.urlopen(cls.base + "/api/info", timeout=1) as response:
                    if response.status == 200:
                        break
            except OSError:
                if cls.server.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("isolated server failed: " + (tmp / "server.log").read_text(encoding="utf-8"))
                time.sleep(0.1)
        cls.pw = sync_playwright().start()
        cls.addClassCleanup(cls.pw.stop)
        opts = {"headless": True}
        if os.environ.get("LANTERN_E2E_CHANNEL"):
            opts["channel"] = os.environ["LANTERN_E2E_CHANNEL"]
        cls.browser = cls.pw.chromium.launch(**opts)
        cls.addClassCleanup(cls.browser.close)

    @classmethod
    def stop_server(cls) -> None:
        if cls.server.poll() is not None:
            return
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(cls.server.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        else:
            cls.server.terminate()
        try:
            cls.server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            cls.server.kill()
            cls.server.wait(timeout=5)

    def test_reload_missing_remove_and_mobile_panel(self) -> None:
        context = self.browser.new_context(viewport={"width": 390, "height": 844})
        self.addCleanup(context.close)
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(self.base + "/", wait_until="domcontentloaded")
        page.wait_for_selector("#favoritesBtn")
        path = self.file.name
        self.assertTrue(page.evaluate("(p) => window.LanternFavorites.toggle(p, {kind:'file'})", path))
        page.locator("#favoritesBtn").click()
        panel = page.locator("#favoritesPanel")
        self.assertTrue(panel.is_visible())
        self.assertTrue(panel.locator(".favorite-row").count() == 1)
        width = panel.evaluate("(el) => Math.round(el.getBoundingClientRect().width)")
        self.assertLessEqual(width, 390)
        self.assertGreaterEqual(panel.locator(".favorite-row button").first.evaluate(
            "(el) => el.getBoundingClientRect().height"), 44)
        page.locator("#favoritesCloseBtn").click()
        page.reload(wait_until="domcontentloaded")
        page.locator("#favoritesBtn").click()
        self.assertEqual(page.locator(".favorite-row").count(), 1)
        # External mutation on isolated fixture, not on user files.
        self.file.unlink()
        page.locator("#favoritesCloseBtn").click()
        page.locator("#favoritesBtn").click()
        page.wait_for_function("() => document.querySelector('.favorite-row button')?.textContent.includes('missing')")
        self.assertTrue(page.locator(".favorite-row button").first.is_disabled())
        page.locator(".favorite-row button").last.click()
        self.assertEqual(page.locator(".favorite-row").count(), 0)
        self.assertFalse(errors, errors)

    def test_browser_settings_migrate_without_writing_yaml(self) -> None:
        context = self.browser.new_context(viewport={"width": 320, "height": 700})
        self.addCleanup(context.close)
        context.add_init_script("""localStorage.setItem('lanDrive:view', 'details');
            localStorage.setItem('lanDrive:page_limit', '220');""")
        page = context.new_page()
        posts = []
        page.on("request", lambda req: posts.append(req.url) if req.method == "POST" and
                req.url.endswith("/api/config") else None)
        before = self.config_path.read_bytes()
        page.goto(self.base + "/", wait_until="domcontentloaded")
        page.wait_for_selector("#optionsBtn")
        settings = page.evaluate("""() => JSON.parse(localStorage.getItem(
            'lantern:settings:v1:' + window.APP.rootId))""")
        self.assertEqual(settings["version"], 1)
        self.assertEqual(settings["values"]["page_limit"], 220)
        self.assertEqual(settings["values"]["view"], "details")
        page.locator("#optionsBtn").click()
        self.assertTrue(page.locator("#settingsStatus").is_visible())
        page.locator('#optionsMenu button[data-view="grid"]').click()
        settings = page.evaluate("""() => JSON.parse(localStorage.getItem(
            'lantern:settings:v1:' + window.APP.rootId))""")
        self.assertEqual(settings["values"]["view"], "grid")
        page.reload(wait_until="domcontentloaded")
        self.assertEqual(page.evaluate("""() => JSON.parse(localStorage.getItem(
            'lantern:settings:v1:' + window.APP.rootId)).values.view"""), "grid")
        self.assertEqual(self.config_path.read_bytes(), before)
        self.assertFalse(posts, posts)


if __name__ == "__main__":
    unittest.main()
