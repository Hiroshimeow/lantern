"""REG-LANBOT-PHONE-DENSE (owner 2026-12-24): Lanbot on a phone was cramped.

Owner screenshot (Brave, Android, 390-ish px): header + sub-bar + "Context is
OFF" strip + drag handle + a five-line prompt box left the conversation about
half the screen, and with the keyboard open only one line of it was visible.
Run: LANTERN_E2E=1 python -m unittest tests.test_lanbot_phone_dense_e2e -v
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

FILL = r"""() => {
  const t = document.getElementById('lcTranscript');
  t.innerHTML = '';
  for (let i = 0; i < 6; i++) {
    const a = document.createElement('article'); a.className = 'lc-msg ' + (i % 2 ? 'user' : 'assistant');
    const h = document.createElement('div'); h.className = 'lc-msg-head';
    h.innerHTML = '<span class="lc-msg-more-wrap"><button class="lc-msg-more-btn">...</button></span>';
    const b = document.createElement('div'); b.className = 'lc-msg-body';
    b.innerHTML = '<p>Dòng một của tin nhắn số ' + i + ' khá dài để xuống dòng trên điện thoại.</p>';
    a.append(h, b); t.append(a);
  }
}"""

METRICS = r"""() => {
  const r = s => { const e = document.querySelector(s);
    if (!e || getComputedStyle(e).display === 'none') return null;
    const b = e.getBoundingClientRect(); return {top: b.top, height: b.height, width: b.width, right: b.right}; };
  const body = document.querySelector('#lcTranscript .lc-msg.assistant .lc-msg-body');
  const card = document.querySelector('#lcTranscript .lc-msg.assistant');
  return {vh: innerHeight, header: r('.lc-header'), transcript: r('#lcTranscript'), ctx: r('#lcContextBar'),
          composer: r('.lc-composer'), input: r('#lcInput'), resizer: r('#lcInputResizer'),
          status: r('#statusBar') || r('.status-bar'),
          bodyRightGap: card.getBoundingClientRect().right - body.getBoundingClientRect().right,
          viewport: document.querySelector('meta[name=viewport]').content};
}"""


@unittest.skipUnless(os.environ.get("LANTERN_E2E") == "1", "set LANTERN_E2E=1")
class LanbotPhoneDenseE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.tmp = tempfile.TemporaryDirectory(prefix="lantern-botdense-", ignore_cleanup_errors=True)
        cls.root = Path(cls.tmp.name) / "files"; cls.root.mkdir()
        (cls.root / "a.txt").write_text("x")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0)); cls.port = s.getsockname()[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ); env["LANTERN_WORK_DIR"] = str(Path(cls.tmp.name) / "work")
        env.pop("PYTHONHOME", None); env.pop("PYTHONPATH", None)
        exe = ROOT / ".venv" / "Scripts" / "python.exe"
        cls.proc = subprocess.Popen(
            [str(exe) if exe.exists() else sys.executable, str(ROOT / "main.py"),
             "--root", str(cls.root), "--host", "127.0.0.1", "--port", str(cls.port)],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(150):
            try:
                with urllib.request.urlopen(cls.base + "/api/info", timeout=.5): break
            except OSError: time.sleep(.1)
        else: raise RuntimeError("server did not start")
        cls.play = sync_playwright().start()
        try:
            cls.browser = cls.play.chromium.launch(headless=True, channel=os.environ.get("LANTERN_E2E_CHANNEL", "msedge"))
        except Exception:
            cls.browser = cls.play.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        try: cls.browser.close()
        except Exception: pass
        try: cls.play.stop()
        except Exception: pass
        cls.proc.kill()
        try: cls.tmp.cleanup()
        except Exception: pass

    def open_bot(self, width, height):
        ctx = self.browser.new_context(viewport={"width": width, "height": height}, is_mobile=True, has_touch=True)
        self.addCleanup(ctx.close)
        p = ctx.new_page(); p.set_default_timeout(20000)
        p.goto(self.base + "/", wait_until="domcontentloaded")
        p.wait_for_selector(".lantern-chat-fab")
        p.click(".lantern-chat-fab")
        p.wait_for_selector("#lcTranscript")
        p.wait_for_timeout(500)
        p.evaluate(FILL)
        return p

    def test_reg_phone_conversation_gets_most_of_the_screen(self):
        p = self.open_bot(390, 844)
        m = p.evaluate(METRICS)
        self.assertLessEqual(m["header"]["height"], 40, m)
        self.assertIsNone(m["resizer"], "no drag handle on a phone")
        self.assertLessEqual(m["composer"]["height"], 110, m)
        self.assertLessEqual(m["input"]["height"], 60, "prompt box starts small")
        self.assertGreaterEqual(m["transcript"]["height"], 0.70 * m["vh"], m)
        self.assertLess(m["bodyRightGap"], 20, "message text uses the card width, not a 34px gutter")
        # Status line stays visible and nothing sits on it.
        self.assertIsNotNone(m["status"])
        self.assertLessEqual(m["composer"]["top"] + m["composer"]["height"], m["status"]["top"] + 1, m)

    def test_reg_keyboard_open_still_shows_the_conversation(self):
        p = self.open_bot(390, 480)           # 844 minus a typical keyboard
        p.click("#lcInput")
        m = p.evaluate(METRICS)
        self.assertGreaterEqual(m["transcript"]["height"], 240, m)
        self.assertIn("interactive-widget=resizes-content", m["viewport"],
                      "Android browsers must shrink the page for the keyboard, not leave a blank gap")

    def test_reg_context_off_hint_strip_hidden_and_prompt_grows(self):
        p = self.open_bot(390, 844)
        if "ON" in p.inner_text("#lcContextToggle"):
            p.click("#lcContextToggle")
        p.wait_for_function("() => document.querySelector('#lcContextToggle').textContent.includes('OFF')")
        self.assertIsNone(p.evaluate(METRICS)["ctx"], "Context: OFF button already says it")
        before = p.evaluate(METRICS)["input"]["height"]
        p.fill("#lcInput", "\n".join(f"line {i}" for i in range(8)))
        grown = p.evaluate(METRICS)["input"]["height"]
        self.assertGreater(grown, before + 40, (before, grown))
        p.fill("#lcInput", "\n".join(f"line {i}" for i in range(80)))
        m = p.evaluate(METRICS)
        self.assertLessEqual(m["input"]["height"], 0.40 * m["vh"] + 1, "grows, but never takes the screen")


if __name__ == "__main__":
    unittest.main()
