"""P1/P2 + MD UX regressions (2026-12-17). Real browser, fixture server.

REG-URL-SESSION-OVERRIDE, panel-file Esc exit, REG-TOOLBAR-ONE-ROW,
REG-NO-PANEAB-ROW, REG-ESC-CLOSES-OVERLAYS, tree resizer/collapse hint,
REG-PANE-SORT-MISMATCH, REG-VIDEO-THUMB-404, REG-GRID-SMALL-ICONS,
REG-MD-TWO-PANE-COMPACT, REG-MD-DIFF-MODE, REG-MD-IMAGE-DROP-VIEW,
REG-MD-SELECTION-ENDPOINT-FOCUS, REG-SETTINGS-AUTO-UPDATE (UI),
REG-SMALLSCREEN-2PANEL (390). Run: LANTERN_E2E=1 uv run --locked
--with playwright python -m unittest tests.test_p1p2_ux_regressions_e2e -v
"""
from __future__ import annotations
import base64, os, socket, subprocess, sys, tempfile, time, unittest, urllib.request
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8Xw8AAwMCAO+ip1sAAAAASUVORK5CYII=")


@unittest.skipUnless(os.environ.get("LANTERN_E2E") == "1", "set LANTERN_E2E=1")
class P1P2UxRegressions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.tmp = tempfile.TemporaryDirectory(prefix="lantern-p1p2-", ignore_cleanup_errors=True)
        cls.root = Path(cls.tmp.name) / "files"; cls.root.mkdir()
        (cls.root / "sub-a").mkdir(); (cls.root / "sub-b").mkdir()
        (cls.root / "sub-a" / "deep.txt").write_text("deep\n")
        (cls.root / "sub-b" / "inner.txt").write_text("inner\n")
        (cls.root / "alpha.md").write_text(
            "# Alpha\n\n| A | B |\n|---|---|\n| rowone | x |\n| rowtwo | y |\n\nhello\n\n![pic](pic.png)\n")
        (cls.root / "beta.md").write_text("# Beta\n\nsecond\n")
        (cls.root / "clip.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)
        (cls.root / "pic.png").write_bytes(PNG)
        for i in range(24):
            (cls.root / f"file{i:02d}.txt").write_text("x" * (i * 100 + 1))
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0)); cls.port = s.getsockname()[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ); env["LANTERN_WORK_DIR"] = str(Path(cls.tmp.name) / "work")
        cls.proc = subprocess.Popen(
            [sys.executable, str(ROOT / "main.py"), "--root", str(cls.root),
             "--host", "127.0.0.1", "--port", str(cls.port)],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                urllib.request.urlopen(cls.base + "/api/info", timeout=.5); break
            except OSError:
                time.sleep(.1)
        cls.play = sync_playwright().start()
        try:
            cls.browser = cls.play.chromium.launch(
                headless=True, channel=os.environ.get("LANTERN_E2E_CHANNEL", "msedge"))
        except Exception:
            cls.browser = cls.play.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        try: cls.browser.close()
        except Exception: pass
        try: cls.play.stop()
        except Exception: pass
        cls.proc.kill(); cls.tmp.cleanup()

    def page(self, w=1280, h=800):
        ctx = self.browser.new_context(viewport={"width": w, "height": h})
        self.addCleanup(ctx.close)
        p = ctx.new_page(); p.set_default_timeout(8000)
        return p

    def test_url_override_panel_esc_toolbar_icons_thumb(self):
        p = self.page()
        bad = []
        p.on("response", lambda r: bad.append(r.url) if r.status >= 400 and "thumb" in r.url else None)
        p.goto(self.base + "/", wait_until="domcontentloaded")
        p.wait_for_selector('.card[data-rel="alpha.md"]')
        p.wait_for_timeout(700)
        self.assertEqual(bad, [], "REG-VIDEO-THUMB-404")
        card = p.evaluate("""()=>{const c=document.querySelector('.card');const r=c.getBoundingClientRect();
            return [Math.round(r.width),Math.round(r.height)]}""")
        self.assertLessEqual(card[0], 145, f"REG-GRID-SMALL-ICONS card={card}")
        pane_ab = p.evaluate("""()=>[...document.querySelectorAll('button')]
            .filter(b=>/^(Pane [AB])$/.test(b.textContent.trim())&&b.offsetParent).length""")
        self.assertEqual(pane_ab, 0, "REG-NO-PANEAB-ROW")
        p.locator('.card[data-rel="sub-a"] .card-main').click(); p.wait_for_timeout(900)
        self.assertIn("/sub-a/", p.url)
        p.goto(self.base + "/sub-b/", wait_until="domcontentloaded"); p.wait_for_timeout(1600)
        self.assertIn("/sub-b/", p.url, "REG-URL-SESSION-OVERRIDE")
        p.goto(self.base + "/", wait_until="domcontentloaded"); p.wait_for_timeout(1400)
        self.assertTrue(p.url.endswith("/"), p.url)
        p.wait_for_selector('.card[data-rel="alpha.md"]')
        p.locator('.card[data-rel="alpha.md"] .card-main').click(); p.wait_for_timeout(2200)
        self.assertTrue(p.locator("#panelSharedToolbar").is_visible())
        p.keyboard.press("Escape"); p.wait_for_timeout(800)
        cards = p.evaluate("()=>[...document.querySelectorAll('.card')].filter(c=>c.offsetParent).length")
        self.assertGreater(cards, 3, "panel-file Esc exit")

    def test_esc_chat_tree_sort_settings(self):
        p = self.page()
        p.goto(self.base + "/", wait_until="domcontentloaded")
        p.wait_for_selector('.card[data-rel="alpha.md"]'); p.wait_for_timeout(700)
        p.keyboard.press("Alt+l"); p.wait_for_timeout(1100)
        self.assertIn("lantern-chat-open", p.evaluate("()=>document.body.className"))
        p.keyboard.press("Escape"); p.wait_for_timeout(700)
        self.assertNotIn("lantern-chat-open", p.evaluate("()=>document.body.className"),
                         "REG-ESC-CLOSES-OVERLAYS Lanbot")
        w0 = p.evaluate("()=>Math.round(document.querySelector('#treePane').getBoundingClientRect().width)")
        box = p.locator("#treeResizer").bounding_box()
        self.assertIsNotNone(box); self.assertGreater(box["height"], 200)
        p.mouse.move(box["x"] + 3, box["y"] + 200); p.mouse.down()
        p.mouse.move(box["x"] + 103, box["y"] + 200, steps=8); p.mouse.up(); p.wait_for_timeout(400)
        w1 = p.evaluate("()=>Math.round(document.querySelector('#treePane').getBoundingClientRect().width)")
        self.assertGreater(w1, w0 + 60, f"tree resizer {w0}->{w1}")
        p.evaluate("()=>document.querySelector('#treeCloseBtn')?.click()"); p.wait_for_timeout(400)
        hint = p.evaluate("""()=>{const h=document.querySelector('#treeReopenHint');
            return h ? Boolean(h.offsetParent) : false}""")
        self.assertTrue(hint, "REG-TREE-COLLAPSE-HINT")
        p.evaluate("()=>document.querySelector('#treeReopenHint')?.click()"); p.wait_for_timeout(400)
        # sort mismatch
        p.evaluate("()=>document.querySelector('#splitPaneBtn')?.click()"); p.wait_for_timeout(1600)
        # Each pane owns its sort: pane B's own control, pane A must not change.
        a_sort_before = p.locator("#sortSelect").input_value()
        p.locator("#splitPaneSort").select_option("size-desc")
        self.assertEqual(p.locator("#sortSelect").input_value(), a_sort_before,
                         "REG-PANE-SORT-INDEPENDENT pane A sort unchanged")
        p.wait_for_timeout(1300)
        order = p.evaluate("""()=>({sort:document.querySelector('#splitPaneSort').value,
            items:[...document.querySelectorAll('#splitPaneGrid .split-item')].map(c=>c.dataset.rel)})""")
        self.assertEqual(order["sort"], "size-desc")
        files = [x for x in order["items"] if x and x.startswith("file")]
        self.assertEqual(files[:3], ["file23.txt", "file22.txt", "file21.txt"],
                         f"REG-PANE-SORT-MISMATCH {order}")
        # Settings auto-update UI
        p.evaluate("()=>document.querySelector('#optionsBtn')?.click()"); p.wait_for_timeout(1600)
        ui = p.evaluate("""()=>({cur:document.querySelector('#updateCurrent')?.textContent||'',
            check:Boolean(document.querySelector('#updateCheckBtn')),
            section:Boolean(document.querySelector('#updateSection'))})""")
        self.assertTrue(ui["section"] and ui["check"], ui)
        self.assertIn("Lantern", ui["cur"], f"REG-SETTINGS-AUTO-UPDATE {ui}")

    def test_two_md_selection_image_diff_390(self):
        p = self.page()
        p.goto(self.base + "/", wait_until="domcontentloaded")
        p.wait_for_selector('.card[data-rel="alpha.md"]')
        p.evaluate("()=>document.querySelector('#splitPaneBtn')?.click()"); p.wait_for_timeout(1400)
        p.evaluate("""()=>{LanternPanes.openInPanel('A','alpha.md',{kind:'markdown',mode:'visual'});
            LanternPanes.openInPanel('B','beta.md',{kind:'markdown',mode:'preview'})}""")
        p.wait_for_timeout(3200)
        state = p.evaluate("""()=>({frames:[...document.querySelectorAll('iframe')]
                .map(f=>Math.round(f.getBoundingClientRect().width)),
            toolbar:[...document.querySelectorAll('#panelSharedToolbar button')]
                .filter(b=>b.offsetParent).map(b=>b.textContent.trim())})""")
        self.assertEqual(len(state["frames"]), 2, state)
        self.assertTrue(all(w > 300 for w in state["frames"]), f"REG-MD-TWO-PANE-COMPACT {state}")
        # REG-MD-DIFF-MODE under REG-MD-LOCK: Lock replaces the Diff
        # button; pending-diff navigation is the Change pair.
        self.assertTrue(any("Lock" in t for t in state["toolbar"]), f"REG-MD-DIFF-MODE {state}")
        # Owner 2026-12-20: change navigation lives in the document's floating bar, not the toolbar.
        self.assertFalse(any("Change" in t for t in state["toolbar"]), f"REG-MD-DIFF-MODE {state}")
        self.assertFalse(any(t.strip() == "Diff" for t in state["toolbar"]), f"REG-MD-DIFF-MODE {state}")
        fa = [f for f in p.frames if "alpha" in f.url][0]
        def cell_box(txt):
            return fa.evaluate("""(txt)=>{const c=[...document.querySelectorAll('td')]
                .find(c=>c.textContent.trim()===txt&&c.getBoundingClientRect().width>0);
                if(!c)return null;const r=c.getBoundingClientRect();return [r.x,r.y,r.width,r.height]}""", txt)
        def iframe_box():
            return p.evaluate("""()=>{const f=document.querySelectorAll('iframe')[0];
                const r=f.getBoundingClientRect();return [r.x,r.y]}""")
        b1 = cell_box("rowone")
        self.assertIsNotNone(b1)
        box = iframe_box()
        p.mouse.click(box[0] + b1[0] + 20, box[1] + b1[1] + b1[3] / 2)
        # Recompute geometry after the click because the edit-mode layout
        # shift invalidates pre-click coordinates (flaky stale boxes).
        fa.wait_for_timeout(800)
        b2 = cell_box("rowtwo"); box = iframe_box()
        self.assertIsNotNone(b2)
        x, y = box[0] + b2[0] + 4, box[1] + b2[1] + b2[3] / 2
        p.mouse.move(x, y); p.mouse.down(); p.mouse.move(x + 52, y, steps=12); p.mouse.up()
        fa.wait_for_function(
            "() => document.querySelector('.md-selection-focus')?.textContent === 'rowtwo'"
            " && String(getSelection()).length > 0",
            timeout=10000)
        sel = fa.evaluate("""()=>({sel:String(getSelection()),
            focus:document.querySelector('.md-selection-focus')?.textContent,
            line:document.documentElement.dataset.mdSelectionLine})""")
        self.assertEqual(sel["focus"], "rowtwo", f"REG-MD-SELECTION-ENDPOINT-FOCUS {sel}")
        p.keyboard.press("Delete")
        fa.wait_for_function(
            "() => document.body.innerText.includes('diff hunk')", timeout=10000)
        text = fa.evaluate("()=>document.body.innerText")
        self.assertIn("diff hunk", text, "selection Delete creates diff hunk")
        # image drop (synthetic File drop at document) + lightbox
        fa.evaluate("""async () => {
            const res = await fetch('/pic.png'); const blob = await res.blob();
            const file = new File([blob], 'dropped.png', {type: 'image/png'});
            const dt = new DataTransfer(); dt.items.add(file);
            const target = document.querySelector('article.md-preview');
            target.dispatchEvent(new DragEvent('drop', {bubbles:true, cancelable:true, dataTransfer: dt}));
        }""")
        # Dropped image lands in the doc (img element / alt / filename);
        # wait for it instead of a fixed sleep + innerText (alt text is
        # not innerText, and Lock autosync may clear the diff bar).
        fa.wait_for_function(
            "() => document.body.textContent.includes('dropped')"
            " || Boolean(document.querySelector('article.md-preview img'))",
            timeout=15000)
        fa.evaluate("""()=>{const img=document.querySelector('article.md-preview img');
            img?.dispatchEvent(new MouseEvent('dblclick',{bubbles:true,cancelable:true}))}""")
        fa.wait_for_timeout(500)
        self.assertTrue(fa.evaluate("()=>Boolean(document.querySelector('.md-image-lightbox'))"),
                        "REG-MD-IMAGE-DROP-VIEW lightbox")
        p.keyboard.press("Escape"); fa.wait_for_timeout(300)
        self.assertFalse(fa.evaluate("()=>Boolean(document.querySelector('.md-image-lightbox'))"))
        p.set_viewport_size({"width": 390, "height": 844}); p.wait_for_timeout(900)
        small = p.evaluate("""()=>({iw:innerWidth,sw:document.documentElement.scrollWidth,
            frames:[...document.querySelectorAll('iframe')].map(f=>Math.round(f.getBoundingClientRect().width))})""")
        self.assertLessEqual(small["sw"], 390, small)
        self.assertTrue(all(w > 100 for w in small["frames"]), f"390 hollow {small}")


if __name__ == "__main__":
    unittest.main()
