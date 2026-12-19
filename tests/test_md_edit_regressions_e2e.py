"""Markdown visual-edit regressions (owner 2026-12-19), real-user Playwright.

REG-MD-CLICK-ONCE   click row 2 (edit), then row 4: ONE click must put the caret in row 4.
REG-MD-UNDO-MIDTYPE Ctrl+Z while a block is still being typed must undo that typing.
REG-MD-UNDO-STEPS   edit/delete/edit sequence undoes and redoes one exact step at a time.
REG-MD-RIBBON-UNDO  ribbon undo/redo and Ctrl+Z share one history.
REG-MD-DIFF-STABLE  showing a diff must not move the block the user is reading.

Run: LANTERN_E2E=1 python -m unittest tests.test_md_edit_regressions_e2e -v
Mutations only inside the temp fixture root.
"""
from __future__ import annotations
import os, socket, subprocess, sys, tempfile, time, unittest, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def md_doc(title):
    return f"# {title}\n\n" + "\n\n".join(f"para {i} hello world" for i in range(40)) + "\n"


@unittest.skipUnless(os.environ.get("LANTERN_E2E") == "1", "set LANTERN_E2E=1")
class MdEditRegressionsE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.tmp = tempfile.TemporaryDirectory(prefix="lantern-mdedit-", ignore_cleanup_errors=True)
        cls.root = Path(cls.tmp.name) / "files"; cls.root.mkdir()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0)); cls.port = s.getsockname()[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ); env["LANTERN_WORK_DIR"] = str(Path(cls.tmp.name) / "work")
        env.pop("PYTHONHOME", None); env.pop("PYTHONPATH", None)
        venv = ROOT / ".venv" / "Scripts" / "python.exe"
        cls.proc = subprocess.Popen(
            [str(venv) if venv.exists() else sys.executable, str(ROOT / "main.py"), "--root", str(cls.root),
             "--host", "127.0.0.1", "--port", str(cls.port), "--no-password"],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                with urllib.request.urlopen(cls.base + "/api/info", timeout=.5): break
            except OSError: time.sleep(.1)
        else: raise RuntimeError("server did not start")
        cls.play = sync_playwright().start()
        try:
            cls.browser = cls.play.chromium.launch(headless=True, channel=os.environ.get("LANTERN_E2E_CHANNEL", "msedge"))
        except Exception:
            cls.browser = cls.play.chromium.launch(headless=True)
        cls.counter = 0

    @classmethod
    def tearDownClass(cls):
        for fn in (cls.browser.close, cls.play.stop, cls.proc.kill):
            try: fn()
            except Exception: pass
        try: cls.tmp.cleanup()
        except Exception: pass

    # -- helpers -----------------------------------------------------------
    def fresh_doc(self):
        type(self).counter += 1
        name = f"doc{self.counter}.md"
        (self.root / name).write_text(md_doc(f"Doc{self.counter}"), encoding="utf-8")
        return name

    def open_edit(self, w=1600, h=950):
        name = self.fresh_doc()
        ctx = self.browser.new_context(viewport={"width": w, "height": h})
        self.addCleanup(ctx.close)
        p = ctx.new_page(); p.set_default_timeout(15000)
        p.goto(self.base + "/", wait_until="domcontentloaded")
        p.wait_for_function("() => Boolean(window.LanternPanes?.openInPanel)")
        p.wait_for_selector(f'.card[data-rel="{name}"]', timeout=20000)
        p.evaluate("([n]) => LanternPanes.openInPanel('A', n, {kind:'markdown', mode:'preview'})", [name])
        p.wait_for_selector("#paneAContainer .panel-content:not([hidden]) iframe", timeout=20000)
        frame = p.frame_locator("#paneAContainer .panel-content iframe")
        frame.locator("article.md-preview").wait_for(timeout=20000)
        p.locator("#panelSharedToolbar button", has_text="Edit").first.click()
        frame.locator(".md-docx-surface p").first.wait_for(timeout=20000)
        p.wait_for_timeout(800)
        return p, frame, name

    @staticmethod
    def fr(p):
        return [f for f in p.frames if f != p.main_frame][0]

    def para(self, frame, i):
        return frame.locator(".md-docx-surface p", has_text=f"para {i} hello world").first

    def editing_text(self, p):
        return self.fr(p).evaluate("""() => {
          const a = document.activeElement;
          const ok = a && a.getAttribute && a.getAttribute('contenteditable') === 'true';
          return ok ? a.textContent : null; }""")

    def surface_text(self, p):
        # Effective text only: the diff layer keeps a struck-through ghost of
        # removed words for ~1 s; that is a diff display, not document content.
        return self.fr(p).evaluate("""() => {
          const c = document.querySelector('.md-docx-surface').cloneNode(true);
          c.querySelectorAll('.md-diff-word-del, [data-md-diff-ghost], .md-preview-deletion, .md-hunk-actions')
            .forEach(e => e.remove());
          return c.textContent; }""")


    def wait_token(self, p, token, present, timeout_ms=8000):
        """Poll the effective text until `token` is (not) present; no fixed sleeps."""
        deadline = time.time() + timeout_ms / 1000
        while time.time() < deadline:
            if (token in self.surface_text(p)) == present:
                return True
            p.wait_for_timeout(100)
        return False

    def expect_token(self, p, token, present, why=""):
        self.assertTrue(self.wait_token(p, token, present),
                        f"{token!r} should be {'present' if present else 'gone'} {why}".strip())

    # -- REG-MD-CLICK-ONCE ---------------------------------------------------
    def _click_once(self, wait_ms, label):
        p, frame, _ = self.open_edit()
        self.para(frame, 2).click()
        self.assertIsNotNone(self.editing_text(p), "first click on row 2 must open the editor")
        p.keyboard.press("End"); p.keyboard.type(" X")
        p.wait_for_timeout(wait_ms)
        self.para(frame, 4).click()
        got = self.editing_text(p)
        self.assertIsNotNone(got, f"{label}: one click on row 4 must open the editor with a caret")
        self.assertIn("para 4 hello world", got, f"{label}: caret landed in the wrong row: {got!r}")

    def test_click_once_immediately(self): self._click_once(0, "immediate")
    def test_click_once_after_300ms(self): self._click_once(300, "300ms")
    def test_click_once_after_diff_render(self): self._click_once(1800, "after diff render")

    def test_click_once_repeated_rows(self):
        p, frame, _ = self.open_edit()
        for i in (1, 3, 5, 7, 4, 2, 8):
            self.para(frame, i).click()
            got = self.editing_text(p)
            self.assertIsNotNone(got, f"row {i}: first click must show the caret")
            self.assertIn(f"para {i} hello world", got)
            p.keyboard.press("End"); p.keyboard.type("!")

    # -- REG-MD-UNDO-MIDTYPE -------------------------------------------------
    def test_undo_while_typing_reverts_typing(self):
        p, frame, _ = self.open_edit()
        self.para(frame, 2).click()
        p.keyboard.press("End"); p.keyboard.type(" TYPEDTOKEN")
        self.assertIn("TYPEDTOKEN", self.surface_text(p))
        p.keyboard.press("Control+z")
        self.expect_token(p, "TYPEDTOKEN", False, "after Ctrl+Z (undo what is being typed)")
        p.keyboard.press("Control+y")
        self.expect_token(p, "TYPEDTOKEN", True, "after Ctrl+Y")

    # -- REG-MD-UNDO-STEPS ---------------------------------------------------
    def edit_row(self, p, frame, i, token):
        self.para(frame, i).click()
        p.keyboard.press("End"); p.keyboard.type(token)
        frame.locator(".md-docx-surface h1").first.click()
        p.wait_for_timeout(150)  # distinct steps, well under the 900 ms coalescing window

    def test_undo_redo_exact_steps(self):
        p, frame, _ = self.open_edit()
        self.edit_row(p, frame, 1, " AAA")
        self.edit_row(p, frame, 3, " BBB")
        self.edit_row(p, frame, 5, " CCC")
        p.wait_for_timeout(1200)
        for token in ("CCC", "BBB", "AAA"):
            self.assertIn(token, self.surface_text(p))
        gone = set()
        for token in ("CCC", "BBB", "AAA"):
            p.keyboard.press("Control+z")
            gone.add(token)
            self.expect_token(p, token, False, f"after undoing {token}")
            txt = self.surface_text(p)
            for other in ("AAA", "BBB", "CCC"):
                self.assertEqual(other in txt, other not in gone, f"undo {token}: state of {other}")
        for token in ("AAA", "BBB", "CCC"):
            p.keyboard.press("Control+y")
            gone.discard(token)
            self.expect_token(p, token, True, f"after redoing {token}")
            txt = self.surface_text(p)
            for other in ("AAA", "BBB", "CCC"):
                self.assertEqual(other in txt, other not in gone, f"redo {token}: state of {other}")

    def test_undo_after_save_still_works(self):
        p, frame, name = self.open_edit()
        self.edit_row(p, frame, 2, " SAVEDTOKEN")
        p.wait_for_timeout(1200)
        p.keyboard.press("Control+s"); p.wait_for_timeout(1500)
        self.edit_row(p, frame, 6, " AFTERSAVE")
        p.wait_for_timeout(1200)
        p.keyboard.press("Control+z")
        self.expect_token(p, "AFTERSAVE", False, "after Ctrl+Z")
        self.expect_token(p, "SAVEDTOKEN", True, "(undo must only revert the step after the save)")

    # -- REG-MD-RIBBON-UNDO --------------------------------------------------
    def test_ribbon_undo_and_keyboard_share_history(self):
        p, frame, _ = self.open_edit()
        self.edit_row(p, frame, 1, " ONE")
        self.edit_row(p, frame, 2, " TWO")
        self.edit_row(p, frame, 3, " THREE")
        p.wait_for_timeout(1200)
        p.locator('#panelSharedToolbar button[title="Format focused panel: undo"]').click()
        self.expect_token(p, "THREE", False, "after ribbon undo")
        self.assertIn("TWO", self.surface_text(p))
        p.keyboard.press("Control+z")
        self.expect_token(p, "TWO", False, "after keyboard undo (must be the NEXT step)")
        self.assertIn("ONE", self.surface_text(p), "must not skip or repeat a step")

    # -- REG-MD-DIFF-STABLE --------------------------------------------------
    def test_diff_render_does_not_move_reading_position(self):
        p, frame, name = self.open_edit()
        target = self.para(frame, 25)
        target.scroll_into_view_if_needed()
        p.wait_for_timeout(400)
        before = target.bounding_box()["y"]
        self.para(frame, 25).click()
        p.keyboard.press("End"); p.keyboard.type(" DIFFTOKEN")
        p.wait_for_timeout(2500)  # diff render after typing pause
        after = self.para(frame, 25).bounding_box()["y"]
        self.assertLess(abs(after - before), 4, f"block jumped {after - before:.0f}px when the diff appeared")

    # -- REG-DOC-DOCK-OVERLAP / REG-MD-SPACE -----------------------------------
    def _dock_display(self, p):
        return p.evaluate("() => { const d = document.getElementById('workspaceDock');"
                          " return d ? getComputedStyle(d).display : null; }")

    def test_workspace_chip_never_covers_an_open_document(self):
        for width, height in ((900, 900), (390, 844)):
            p, frame, _ = self.open_edit(width, height)
            self.assertEqual(self._dock_display(p), "none",
                             f"{width}px: the floating Workspace chip covers the document margin")
        p, frame, _ = self.open_edit(1600, 950)
        self.assertNotEqual(self._dock_display(p), "none", "desktop keeps the chip (the tree sits beside it)")

    def test_editor_block_gap_is_compact(self):
        p, frame, _ = self.open_edit(1600, 950)
        pitch = self.fr(p).evaluate("""() => {
          const ps = [...document.querySelectorAll('.md-docx-surface > p')];
          return ps[3].getBoundingClientRect().y - ps[2].getBoundingClientRect().y; }""")
        self.assertLessEqual(pitch, 37, f"paragraph pitch {pitch:.0f}px; owner asked for denser use of space")
        self.assertGreaterEqual(pitch, 30, "…but lines must not touch")


if __name__ == "__main__":
    unittest.main()
