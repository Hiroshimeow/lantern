"""Isolated real-browser workspace/auto-route regression (spec 13.1/13.3).

REG-WORKSPACE-SWITCH / REG-AUTOROUTE-PRIORITY / REG-AUTOROUTE-HYSTERESIS /
REG-AUTOROUTE-SESSION / REG-AUTOROUTE-TERMINAL / REG-AUTOROUTE-SCOPE.
Opt-in (LANTERN_E2E=1); never touches a live Lantern.
"""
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
class WorkspaceAutoRouteE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from playwright.sync_api import sync_playwright
        cls.temp = tempfile.TemporaryDirectory(prefix="lantern-workspace-e2e-")
        cls.addClassCleanup(cls.temp.cleanup)
        tmp = Path(cls.temp.name)
        cls.shared = tmp / "shared"
        cls.shared.mkdir()
        (cls.shared / "hello.txt").write_text("workspace e2e", encoding="utf-8")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        cls.base = f"http://127.0.0.1:{port}"
        config = tmp / "config.yaml"
        config.write_text("\n".join([
            f'root: "{cls.shared.as_posix()}"', f"port: {port}",
            'host: "127.0.0.1"', 'title: "Workspace isolated E2E"',
            f'cache_dir: "{(tmp / "cache").as_posix()}"',
            "terminal_enabled: false", "folder_preview_enabled: false",
        ]) + "\n", encoding="utf-8")
        cls.server_log = open(tmp / "server.log", "w", encoding="utf-8")
        cls.addClassCleanup(cls.server_log.close)
        # Server needs Lantern deps (yaml) from the worktree venv; the test
        # runner may be a different venv that carries Playwright.
        server_python = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        cls.server = subprocess.Popen(
            [str(server_python) if server_python.exists() else sys.executable,
             str(ROOT / "main.py"), "--config", str(config)],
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
                    raise RuntimeError(
                        "isolated server failed: "
                        + (tmp / "server.log").read_text(encoding="utf-8"))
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
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           check=False)
        else:
            cls.server.terminate()
        try:
            cls.server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            cls.server.kill()
            cls.server.wait(timeout=5)

    def test_reg_workspace_switch_and_autoroute(self) -> None:
        context = self.browser.new_context(viewport={"width": 390, "height": 844})
        self.addCleanup(context.close)
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(self.base + "/", wait_until="domcontentloaded")
        page.wait_for_selector("#workspaceBtn", timeout=10000)

        # REG-WORKSPACE-SWITCH: defaults, one-tap switch, per-workspace UI.
        names = page.evaluate(
            "() => window.LanternWorkspace.store.list().map(w => w.name)")
        self.assertEqual(names, ["G6", "G8", "A5", "FJP"])
        page.locator("#workspaceBtn").click()
        page.wait_for_selector("#workspacePanel:not([hidden])")
        page.locator('.workspace-row[data-workspace-id="g8"] .workspace-switch').click()
        page.wait_for_function(
            "() => window.LanternWorkspace.store.activeId === 'g8'")
        badge = page.locator("#workspaceBtn").inner_text()
        self.assertIn("G8", badge)
        state = page.evaluate("""() => {
          const s = window.LanternWorkspace.store;
          const back = s.switchTo('g6', {path: '/docs/', query: 'relay', scrollY: 33});
          const again = s.switchTo('g8', {path: '/', query: '', scrollY: 0});
          return {g8query: again.ui.query, g8scroll: again.ui.scrollY,
                  g6paired: s.get('g6').paired, g8paired: s.get('g8').paired};
        }""")
        self.assertEqual(state["g8query"], "relay")
        self.assertEqual(state["g8scroll"], 33)

        # REG-AUTOROUTE-PRIORITY + HYSTERESIS + TERMINAL + SCOPE (engine in
        # the real page; scope note must say route never grants privilege).
        result = page.evaluate("""() => {
          const { AutoRouteEngine } = window.LanternWorkspace;
          let clock = 100000;
          const e = new AutoRouteEngine({stableNeeded: 2, failNeeded: 2,
            cooldownMs: 1000, now: () => clock});
          const seq = [];
          seq.push(e.observe({lan: true, tailscale: true, relay: true}).route);
          e.observe({lan: false, tailscale: true, relay: true});
          seq.push(e.observe({lan: false, tailscale: true, relay: true}).route);
          e.observe({lan: false, tailscale: false, relay: true});
          seq.push(e.observe({lan: false, tailscale: false, relay: true}).route);
          seq.push(e.observe({lan: true, tailscale: false, relay: true}).route);
          clock += 2000;
          seq.push(e.observe({lan: true, tailscale: false, relay: true}).route);
          const term = new AutoRouteEngine({stableNeeded: 1, failNeeded: 1, cooldownMs: 0});
          term.observe({lan: false, tailscale: false, relay: true});
          const deferred = term.observe({lan: true, tailscale: false, relay: true},
            {terminalActive: true});
          return {seq, deferredRoute: deferred.route, deferred: deferred.deferred,
                  badgeTitle: document.getElementById('workspaceBtn').title};
        }""")
        self.assertEqual(result["seq"], ["lan", "tailscale", "relay", "relay", "lan"])
        self.assertEqual(result["deferredRoute"], "relay")
        self.assertTrue(result["deferred"])
        self.assertIn("never changes privilege", result["badgeTitle"])

        # REG-AUTOROUTE-SESSION: reload restores last workspace (PWA reopen
        # behaviour) without re-entering IP/token.
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector("#workspaceBtn", timeout=10000)
        active = page.evaluate("() => window.LanternWorkspace.store.activeId")
        self.assertEqual(active, "g8")
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
