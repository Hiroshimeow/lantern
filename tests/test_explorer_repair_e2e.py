"""REG-EXPLORER-REPAIR (owner 2026-12-19): header, split toggle, identical pane rows, file tabs,
image previous/next in both panes, same-folder move refused. Real clicks and key presses.
Run: LANTERN_E2E=1 python -m unittest tests.test_explorer_repair_e2e -v
"""
from __future__ import annotations

import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _png(shade: int) -> bytes:
    raw = b"".join(b"\x00" + bytes([shade, 255 - shade, 90]) * 32 for _ in range(24))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 32, 24, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


@unittest.skipUnless(os.environ.get("LANTERN_E2E") == "1", "set LANTERN_E2E=1")
class ExplorerRepairE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.tmp = tempfile.TemporaryDirectory(prefix="lantern-repair-", ignore_cleanup_errors=True)
        cls.root = Path(cls.tmp.name) / "files"
        (cls.root / "Photos").mkdir(parents=True)
        (cls.root / "zip-review-vi").mkdir()
        for i in range(12):
            (cls.root / "Photos" / f"img_{i:02d}.png").write_bytes(_png(i * 20))
        (cls.root / "alpha.txt").write_text("alpha\n")
        with socket.socket() as sk:
            sk.bind(("127.0.0.1", 0))
            cls.port = sk.getsockname()[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ)
        env.pop("PYTHONHOME", None)
        env.pop("PYTHONPATH", None)
        exe = ROOT / ".venv" / "Scripts" / "python.exe"
        cls.proc = subprocess.Popen(
            [str(exe) if exe.exists() else sys.executable, str(ROOT / "main.py"), "--root", str(cls.root),
             "--host", "127.0.0.1", "--port", str(cls.port), "--cache-dir", str(Path(cls.tmp.name) / "cache"),
             "--config", str(Path(cls.tmp.name) / "machine.yaml")],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                with urllib.request.urlopen(cls.base + "/api/info", timeout=.5):
                    break
            except Exception:
                time.sleep(.1)
        else:
            raise RuntimeError("server did not start")
        cls.play = sync_playwright().start()
        try:
            cls.browser = cls.play.chromium.launch(headless=True, channel=os.environ.get("LANTERN_E2E_CHANNEL", "msedge"))
        except Exception:
            cls.browser = cls.play.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        for stop in (cls.browser.close, cls.play.stop):
            try:
                stop()
            except Exception:
                pass
        cls.proc.kill()
        try:
            cls.tmp.cleanup()
        except Exception:
            pass

    def page(self, width=1600, height=900, path="/Photos/"):
        ctx = self.browser.new_context(viewport={"width": width, "height": height})
        self.addCleanup(ctx.close)
        p = ctx.new_page()
        p.set_default_timeout(15000)
        p.goto(self.base + path, wait_until="domcontentloaded")
        p.wait_for_selector("#statusBar")
        p.wait_for_function("() => document.querySelectorAll('#grid .card').length > 1")
        return p

    def open_split(self, p):
        p.click("#splitPaneBtn")
        p.wait_for_selector("#splitPaneB:not(.hidden)")
        p.wait_for_function("() => document.querySelectorAll('#splitPaneGrid .split-item').length > 3")

    # REG-E1 / REG-E2
    def test_header_is_quiet_and_compact(self):
        p = self.page()
        h = p.evaluate("""() => {
          const r = s => { const e = document.querySelector(s); if (!e) return null; const b = e.getBoundingClientRect(); return {w: b.width, h: b.height, right: b.right}; };
          const kids = [...document.querySelectorAll('.top-inner .actions > button:not(.hidden)')].filter(e => e.offsetParent);
          return {logo: !!document.querySelector('.logo'), headerDash: !!document.querySelector('#topHeader #dashboardOpenBtn'),
            treeDash: !!document.querySelector('#treePane .tree-head #dashboardOpenBtn'),
            title: !!document.querySelector('#machinePill, .brand-title'), search: r('#searchCluster'), upload: r('#uploadBtn'),
            uploadClass: document.getElementById('uploadBtn')?.className, last: kids[kids.length - 1]?.id,
            heights: kids.map(e => Math.round(e.getBoundingClientRect().height)), fav: r('#favoritesBtn'), opt: r('#optionsBtn'),
            favText: document.getElementById('favoritesBtn').textContent.trim().length}
        }""")
        self.assertFalse(h["logo"], h)
        self.assertFalse(h["headerDash"], h)
        self.assertTrue(h["treeDash"], h)
        self.assertFalse(h["title"], h)
        self.assertNotIn("primary", h["uploadClass"], h)
        self.assertLess(h["search"]["w"], 160, h)
        self.assertEqual(h["last"], "optionsBtn", h)
        self.assertEqual(len(set(h["heights"])), 1, h)
        self.assertLessEqual(h["fav"]["w"], 36, h)
        p.focus("#q")
        p.wait_for_timeout(300)
        self.assertGreater(p.evaluate("document.getElementById('searchCluster').getBoundingClientRect().width"), 200)
        self.assertEqual(p.get_attribute("#sysTelemetryPill", "aria-label"), "Machines")

    # REG-E3
    def test_split_is_one_toggle(self):
        p = self.page()
        self.assertEqual(p.locator("#splitPaneCloseBtn").count(), 0)
        for _ in range(2):
            p.click("#splitPaneBtn")
            p.wait_for_selector("#splitPaneB:not(.hidden)")
            self.assertEqual(p.get_attribute("#splitPaneBtn", "aria-pressed"), "true")
            p.click("#splitPaneBtn")
            p.wait_for_selector("#splitPaneB", state="hidden")
            self.assertEqual(p.get_attribute("#splitPaneBtn", "aria-pressed"), "false")

    # REG-E4 / REG-E5
    def test_both_pane_rows_match_and_tab_actions_are_small(self):
        p = self.page()
        self.assertFalse(p.locator("#paneANav").is_visible(), "single mode has no second row")
        self.assertTrue(p.locator("#subToolbar > .view-toggle").is_visible())
        self.open_split(p)
        self.assertFalse(p.locator("#subToolbar > .view-toggle").is_visible())
        self.assertFalse(p.locator("#sortSelect").is_visible())
        rows = p.evaluate("""() => ['#paneANav', '#splitPaneB .split-pane-head'].map(s => {
          const row = document.querySelector(s);
          return [...row.querySelectorAll('button, input, select')].map(e => { const b = e.getBoundingClientRect();
            return {label: e.getAttribute('aria-label') || e.textContent.trim(), w: Math.round(b.width), h: Math.round(b.height),
                    clipped: e.tagName === 'SELECT' && e.scrollWidth > e.clientWidth + 2}; }); })""")
        a, b = rows
        self.assertEqual([c["label"] for c in a], [c["label"] for c in b])
        self.assertTrue(all(not c["clipped"] for c in a + b), rows)
        for x, y in zip(a, b):
            self.assertAlmostEqual(x["h"], y["h"], delta=1)
        self.assertEqual(p.locator("text=Parent folder").count(), 0)
        for sel in ("#explorerTabDuplicateBtn", "#explorerTabNewBtn", "#paneBTabDuplicateBtn", "#paneBTabNewBtn"):
            box = p.locator(sel).bounding_box()
            self.assertLessEqual(box["width"], 26, sel)
            self.assertLessEqual(box["height"], 26, sel)
        # Sort in each pane acts on that pane only.
        p.select_option("#paneASort", "name-desc")
        p.wait_for_function("() => document.querySelector('#grid .card:not(.special-back) .name')?.textContent.startsWith('img_11')")
        self.assertEqual(p.input_value("#splitPaneSort"), "name-asc")

    # REG-E6 / REG-E7
    def test_image_previous_next_and_file_tab_in_both_panes(self):
        p = self.page()
        self.open_split(p)
        for pane, box in (("A", "#paneAContainer"), ("B", "#splitPaneB")):
            p.evaluate(f"LanternPanes.openInPanel('{pane}', 'Photos/img_03.png', {{kind: 'image'}})")
            tab = p.locator(f"{box} .panel-file-tab")
            tab.wait_for(state="visible")
            # the file tab sits right after the folder tab(s), before the action buttons
            order = p.evaluate(f"""() => {{ const strip = document.querySelector('{box} .explorer-tabs-bar');
              const xs = s => strip.querySelector(s).getBoundingClientRect().left;
              return [xs('.explorer-tab:not(.panel-file-tab)'), xs('.panel-file-tab'), xs('.explorer-tab-actions')]; }}""")
            self.assertEqual(order, sorted(order), order)
            counter = p.locator(f"{box} .pane-media-count")
            self.assertEqual(counter.inner_text(), "4 / 12")
            before = p.evaluate("history.length")
            p.locator(f"{box} .pane-media-next").click()
            self.assertEqual(counter.inner_text(), "5 / 12")
            self.assertIn("img_04.png", p.locator(f"{box} .panel-file-tab-main").inner_text())
            p.locator(f"{box} .pane-media-prev").click()
            p.locator(f"{box} .pane-media-prev").click()
            self.assertEqual(counter.inner_text(), "3 / 12")
            self.assertEqual(p.evaluate("history.length"), before, "stepping adds no history entry")
            p.keyboard.press("ArrowRight")
            p.wait_for_function(f"() => document.querySelector('{box} .pane-media-count').textContent === '4 / 12'")
        # closing the file by its own x keeps the folder tab and shows the folder again
        p.locator("#splitPaneB .panel-file-tab-close").click()
        self.assertFalse(p.locator("#splitPaneB .panel-file-tab").is_visible())
        self.assertGreaterEqual(p.locator("#splitPaneB .explorer-tab:not(.panel-file-tab)").count(), 1)
        self.assertTrue(p.locator("#splitPaneGrid").is_visible())
        self.assertTrue(p.locator("#paneAContainer .panel-file-tab").is_visible(), "the other pane is untouched")
        p.locator("#paneAContainer .panel-file-tab").click(button="middle")
        self.assertFalse(p.locator("#paneAContainer .panel-file-tab").is_visible())

    # REG-E8
    def test_same_folder_move_is_refused(self):
        req = urllib.request.Request(self.base + "/api/operations/move", method="POST",
                                     data=json.dumps({"paths": ["zip-review-vi"], "dest": ""}).encode(),
                                     headers={"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(ctx.exception.code, 400)
        self.assertIn("already in /", json.loads(ctx.exception.read())["error"])
        p = self.page(path="/")
        p.locator('#grid .card[data-rel="alpha.txt"]').click(modifiers=['Control'])
        p.keyboard.press("Control+x")
        p.keyboard.press("Control+v")
        p.get_by_text("is already in /").first.wait_for()
        p.wait_for_timeout(1500)
        self.assertTrue((self.root / "alpha.txt").exists())
        self.assertFalse(p.locator("#operationsPanel:not(.hidden)").count(), "a refused move opens no panel")

    def test_finished_copy_does_not_force_the_panel_open(self):
        p = self.page(path="/")
        p.evaluate("LanternOperations.submit('copy', ['alpha.txt'], 'Photos', 'ask', {open: true})")
        p.get_by_text("Copied alpha.txt to /Photos").first.wait_for()
        p.wait_for_timeout(1500)
        self.assertEqual(p.locator("#operationsPanel:not(.hidden)").count(), 0)
        p.click("#optionsBtn")
        p.click("#optionsOperationsBtn")
        self.assertIn("Copy alpha.txt", p.inner_text("#operationsList"))
        self.assertIn("To: /Photos", p.inner_text("#operationsList"))


if __name__ == "__main__":
    unittest.main()
