"""REG-BOT-STATUS-BAR (Duong 2026-12-18): Lantern bot above CPU/RAM line.

Scripted real-user pass: click the lantern FAB to open the bot in push
mode, toggle Auto-Hide, and assert with live geometry that the drawer
(and FAB / edge strip) never overlap #statusBar, on desktop and phone.
Also grows the status bar at runtime to prove the inset is measured,
not a fixed pixel guess.

Run: LANTERN_E2E=1 python -m unittest tests.test_bot_status_bar_e2e -v
Mutations only inside the temp fixture root.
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

ROOT = Path(__file__).resolve().parent.parent

GEOMETRY_JS = """() => {
  const rect = (el) => {
    if (!el) return null;
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    return {top: r.top, bottom: r.bottom, left: r.left, right: r.right,
            width: r.width, height: r.height,
            display: cs.display, visibility: cs.visibility,
            opacity: Number(cs.opacity)};
  };
  return {
    innerHeight: window.innerHeight,
    innerWidth: window.innerWidth,
    status: rect(document.getElementById('statusBar')),
    drawer: rect(document.getElementById('lanternChatDrawer')),
    fab: rect(document.querySelector('.lantern-chat-fab')),
    edge: rect(document.querySelector('.lantern-chat-edge-strip')),
    workspace: rect(document.getElementById('workspaceDock')),
    bodyClass: document.body.className,
    drawerClass: document.getElementById('lanternChatDrawer')?.className || '',
    insetVar: getComputedStyle(document.documentElement)
      .getPropertyValue('--lantern-status-bar-height').trim(),
    telemetry: document.getElementById('sysTelemetryPill')?.textContent || '',
  };
}"""


@unittest.skipUnless(os.environ.get("LANTERN_E2E") == "1", "set LANTERN_E2E=1")
class BotStatusBarE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright

        cls.tmp = tempfile.TemporaryDirectory(prefix="lantern-botstatus-",
                                             ignore_cleanup_errors=True)
        cls.root = Path(cls.tmp.name) / "files"
        cls.root.mkdir()
        (cls.root / "alpha.txt").write_text("alpha\n")
        with socket.socket() as sk:
            sk.bind(("127.0.0.1", 0))
            cls.port = sk.getsockname()[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ)
        env.pop("PYTHONHOME", None)
        env.pop("PYTHONPATH", None)
        # Run the app with its own project interpreter, not the caller's
        # automation interpreter (which may be CDPA's Python and lack PyYAML).
        server_python = ROOT / ".venv" / "Scripts" / "python.exe"
        if not server_python.is_file():
            server_python = Path(sys.executable)
        cls.proc = subprocess.Popen(
            [str(server_python), str(ROOT / "main.py"), "--root", str(cls.root),
             "--host", "127.0.0.1", "--port", str(cls.port),
             "--cache-dir", str(Path(cls.tmp.name) / "cache"),
             "--config", str(Path(cls.tmp.name) / "machine.yaml")],
            cwd=ROOT, env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                with urllib.request.urlopen(cls.base + "/api/info", timeout=.5):
                    break
            except OSError:
                time.sleep(.1)
        else:
            raise RuntimeError("lantern fixture server did not start")
        cls.play = sync_playwright().start()
        try:
            cls.browser = cls.play.chromium.launch(
                headless=True,
                channel=os.environ.get("LANTERN_E2E_CHANNEL", "msedge"))
        except Exception:
            cls.browser = cls.play.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.browser.close()
        except Exception:
            pass
        try:
            cls.play.stop()
        except Exception:
            pass
        cls.proc.kill()
        try:
            cls.tmp.cleanup()
        except Exception:
            pass

    def page(self, width, height):
        ctx = self.browser.new_context(viewport={"width": width, "height": height})
        self.addCleanup(ctx.close)
        p = ctx.new_page()
        p.set_default_timeout(15000)
        p.goto(self.base + "/", wait_until="domcontentloaded")
        p.wait_for_selector("#statusBar", timeout=20000)
        p.wait_for_selector(".lantern-chat-fab", timeout=20000)
        return p

    def assert_no_overlap(self, geo, label):
        status = geo["status"]
        self.assertIsNotNone(status, f"{label}: status bar missing {geo}")
        self.assertGreater(status["height"], 0, f"{label}: status hidden {geo}")
        # Status line stays pinned to the viewport bottom.
        self.assertAlmostEqual(status["bottom"], geo["innerHeight"], delta=1.5,
                               msg=f"{label}: status not at bottom {geo}")
        for name in ("drawer", "fab", "edge", "workspace"):
            box = geo[name]
            if not box or box["display"] == "none" or box["visibility"] == "hidden":
                continue
            if box["opacity"] == 0:
                continue
            # Only boxes horizontally intersecting the status bar can cover it.
            if box["right"] <= status["left"] or box["left"] >= status["right"]:
                continue
            self.assertLessEqual(
                box["bottom"], status["top"] + 1,
                f"{label}: {name} covers CPU/RAM status line {geo}")

    def exercise(self, width, height, label):
        p = self.page(width, height)
        # Closed: FAB alone must not cover the status line.
        self.assert_no_overlap(p.evaluate(GEOMETRY_JS), f"{label} closed")

        # Push mode (default): real click on the lantern FAB.
        p.locator(".lantern-chat-fab").click()
        p.wait_for_selector("#lanternChatDrawer.open", timeout=10000)
        p.wait_for_timeout(350)  # drawer transition
        geo = p.evaluate(GEOMETRY_JS)
        self.assertIn("lantern-chat-open", geo["bodyClass"], geo)
        self.assertNotIn("lantern-chat-autohide", geo["bodyClass"], geo)
        self.assert_no_overlap(geo, f"{label} push")

        # Auto-hide mode: real click on the pin toggle inside the drawer.
        p.locator("#lcAutoHideBtn").click()
        p.wait_for_function(
            "() => document.body.classList.contains('lantern-chat-autohide')")
        p.wait_for_timeout(350)
        geo = p.evaluate(GEOMETRY_JS)
        self.assert_no_overlap(geo, f"{label} auto-hide")

        # Measured inset, not fixed pixels: grow the status bar and the
        # drawer bottom must follow it up.
        p.evaluate("""() => {
          const bar = document.getElementById('statusBar');
          bar.style.flex = '0 0 56px';
          bar.style.height = '56px';
        }""")
        p.wait_for_function(
            """() => {
              const bar = document.getElementById('statusBar');
              const drawer = document.getElementById('lanternChatDrawer');
              return bar && drawer &&
                drawer.getBoundingClientRect().bottom <=
                  bar.getBoundingClientRect().top + 1 &&
                getComputedStyle(document.documentElement)
                  .getPropertyValue('--lantern-status-bar-height').trim() === '56px';
            }""", timeout=10000)
        geo = p.evaluate(GEOMETRY_JS)
        self.assertEqual(geo["insetVar"], "56px", geo)
        self.assert_no_overlap(geo, f"{label} grown status")

        # Back to push mode, still clear of the line.
        p.locator("#lcAutoHideBtn").click()
        p.wait_for_function(
            "() => !document.body.classList.contains('lantern-chat-autohide')")
        p.wait_for_timeout(350)
        self.assert_no_overlap(p.evaluate(GEOMETRY_JS), f"{label} push again")

    def test_bot_above_status_bar_desktop(self):
        self.exercise(1600, 950, "desktop")

    def test_bot_above_status_bar_phone(self):
        self.exercise(390, 844, "phone")


if __name__ == "__main__":
    unittest.main()
