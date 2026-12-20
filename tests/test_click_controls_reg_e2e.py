"""REG click-through for every chrome control (2026-12-18). Real browser.

Clicks, at desktop 1280x600 AND phone 390x844, with a real mouse:
  Options: Thumbnail framing, Folder mosaic, Items per page, Language,
           Check for updates, Update & restart
  Options action row: New (folder), New File, Preview, Terminal,
           Operations, + Ext
  Tree head: refresh, collapse-all, close (reopen hint / slide-over)
  Pane Root tab close (pane-A explorer tab; pane-B Root tab)
  Explorer tab actions: duplicate, +, close-current
  Lanbot: FAB open (push geometry), auto-hide (overlay geometry,
           outside-click collapse, FAB-hover unhide, pin), status
           dot/text/header/subbar overlap geometry, close

Update endpoints are route-mocked (apply returns a mocked failure) so
the click wiring is exercised without fetching git or restarting the
fixture server. In-page questions are answered with per-viewport names
(native dialogs are dismissed: they must not be needed);
created folder/file/extension land only in the temp fixture root.
Run: LANTERN_E2E=1 uv run --locked --with playwright python -m
     unittest tests.test_click_controls_reg_e2e -v
"""
from __future__ import annotations
import base64, json, os, socket, subprocess, sys, tempfile, time, unittest, urllib.request
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8Xw8AAwMCAO+ip1sAAAAASUVORK5CYII=")
VIEWPORTS = [("desktop", 1280, 600), ("phone", 390, 844)]


@unittest.skipUnless(os.environ.get("LANTERN_E2E") == "1", "set LANTERN_E2E=1")
class ClickControlsRegE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.tmp = tempfile.TemporaryDirectory(prefix="lantern-click-reg-", ignore_cleanup_errors=True)
        cls.root = Path(cls.tmp.name) / "files"; cls.root.mkdir()
        (cls.root / "sub-a").mkdir(); (cls.root / "sub-a" / "deep").mkdir()
        (cls.root / "sub-a" / "deep" / "leaf.txt").write_text("leaf\n")
        (cls.root / "sub-b").mkdir(); (cls.root / "sub-b" / "inner.txt").write_text("inner\n")
        (cls.root / "alpha.md").write_text("# Alpha\n\nhello\n")
        (cls.root / "pic.png").write_bytes(PNG)
        (cls.root / "sub-a" / "shot.png").write_bytes(PNG)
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
        else:
            raise RuntimeError("server did not start")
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

    # ---------- harness helpers ----------
    def page(self, w, h):
        ctx = self.browser.new_context(viewport={"width": w, "height": h})
        self.addCleanup(ctx.close)
        p = ctx.new_page(); p.set_default_timeout(10000)
        self.dialogs, self.update_calls = [], {"check": 0, "apply": 0}
        p.on("dialog", lambda d: (self.dialogs.append((d.type, d.message)), d.dismiss()))

        def on_update(route):
            url = route.request.url
            available = getattr(self, "update_available", True)
            if url.endswith("/apply"):
                self.update_calls["apply"] += 1
                body = {"ok": False, "step": "mock",
                        "error": "mocked apply (no restart in E2E)", "rollback": ""}
            else:
                if url.endswith("/check"):
                    self.update_calls["check"] += 1
                body = {"version": "9.9.9-reg", "branch": "main", "head_short": "abc1234",
                        "head_subject": getattr(self, "update_subject", "reg"),
                        "update_available": available,
                        "behind": 2 if available else 0,
                        "upstream": "origin/main", "clean": True, "can_update": True,
                        "checked_at": "2026-12-18", "dirty": [], "state": {"phase": "idle"},
                        "commits": [{"sha": "abc1234def", "date": "2026-12-18", "subject": "reg"}]}
            route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
        p.route("**/api/update/**", on_update)
        p.goto(self.base + "/", wait_until="domcontentloaded")
        p.wait_for_selector('.card[data-rel="alpha.md"]')
        p.wait_for_function("() => Boolean(window.LanternPanes && window.LanternTree)")
        return p

    def assert_in_viewport(self, p, sel, label):
        box = p.locator(sel).bounding_box()
        self.assertIsNotNone(box, label)
        vw, vh = p.viewport_size["width"], p.viewport_size["height"]
        self.assertGreaterEqual(box["x"], -1, f"{label} {box}")
        self.assertGreaterEqual(box["y"], -1, f"{label} {box}")
        self.assertLessEqual(box["x"] + box["width"], vw + 1, f"{label} {box} vw={vw}")
        self.assertLessEqual(box["y"] + box["height"], vh + 1, f"{label} {box} vh={vh}")
        return box

    def open_options(self, p):
        if not p.locator("#optionsMenu").is_visible():
            p.locator("#optionsBtn").click()
            p.locator("#optionsMenu").wait_for(state="visible")
        self.assertEqual(p.locator("#optionsBtn").get_attribute("aria-expanded"), "true")
        self.assert_in_viewport(p, "#optionsMenu", "REG-OPTIONS-IN-VIEWPORT")

    def opt_action(self, p, onclick_prefix):
        self.open_options(p)
        p.locator(f'#optionsMenu .opt-actions button[onclick^="{onclick_prefix}"]').click()

    def answer(self, p, text=None):
        """Answer the in-page question (gallery_dialogs.js) with real input."""
        dialog = p.locator("dialog.ask-dialog")
        dialog.wait_for(state="visible")
        self.assert_in_viewport(p, "dialog.ask-dialog", "REG-IN-PAGE-DIALOG")
        if text is not None:
            dialog.locator("input").fill(text)
        dialog.locator(".btn.primary, .btn.danger").click()
        dialog.wait_for(state="detached")

    def body_has(self, p, cls):
        return p.evaluate("(c) => document.body.classList.contains(c)", cls)

    # ---------- Options controls ----------
    def click_options_thumb_mosaic(self, p):
        self.open_options(p)
        # Thumbnail framing
        p.locator("#thumbFit").click(); p.locator("#thumbFit").select_option("cover")
        p.wait_for_function("() => document.body.classList.contains('thumb-cover')")
        p.locator("#thumbFit").select_option("contain")
        p.wait_for_function("() => document.body.classList.contains('thumb-contain')")

    def click_options_mosaic(self, p):
        self.open_options(p)
        # Folder 2x2 preview mosaic
        toggle = p.locator("#folderPreviewToggle")
        before = toggle.is_checked()
        toggle.click()
        p.wait_for_function("(b) => document.querySelector('#folderPreviewToggle').checked !== b", arg=before)
        try:
            # toggleFolderPreview re-renders via refreshFolder (async fetch).
            p.wait_for_function("(on) => (document.querySelectorAll('.folder-mosaic').length > 0) === on",
                                arg=not before, timeout=10000)
        finally:
            if toggle.is_checked() != before:
                toggle.click()  # restore even when the re-render assert fails
                p.wait_for_function("(b) => document.querySelector('#folderPreviewToggle').checked === b",
                                    arg=before)

    def click_options_items_lang(self, p):
        self.open_options(p)
        # Items per page
        p.locator("#limitSelect").click(); p.locator("#limitSelect").select_option("100")
        p.wait_for_function("() => document.querySelector('#limitSelect').value === '100'")
        p.wait_for_selector('.card[data-rel="alpha.md"]')
        # Language en -> vi -> en (labels are i18n-swapped, then restored)
        p.locator("#langSelect").click(); p.locator("#langSelect").select_option("vi")
        p.wait_for_function("() => document.documentElement.lang === 'vi'")
        p.wait_for_function("() => document.querySelector('#optionsMenuTitle')"
                            ".textContent.trim() !== 'View & Explorer Options'",
                            timeout=5000)  # REG-OPTIONS-LANGUAGE vi relabels
        p.locator("#langSelect").select_option("en")
        p.wait_for_function("() => document.documentElement.lang === 'en'")

    def click_options_views(self, p):
        # Owner 2026-12-19: three Windows-like views replace Density and Gallery.
        for view, cls in (("large", "view-large"), ("details", "view-details"), ("grid", "grid")):
            self.open_options(p)
            p.locator(f'#optionsMenu button[data-view="{view}"]').click()
            p.wait_for_function("c => document.querySelector('#grid').classList.contains(c)", arg=cls)

    def test_REG_UPDATE_APPLY_HIDDEN_WHEN_UP_TO_DATE(self):
        # Found while verifying the update flow (2026-12-20): the .btn display rule overrode
        # the hidden attribute, so "Update & restart" showed even when already up to date.
        # Same change: a long commit subject must wrap inside the update section (it overflowed on phones).
        self.update_available = False
        self.update_subject = ("fix(explorer): keep Update and restart hidden while up to date "
                               "and wrap long commit subjects on phones")
        for label, w, h in VIEWPORTS:
            with self.subTest(viewport=label):
                p = self.page(w, h)
                self.open_options(p)
                p.locator("#updateCheckBtn").click()
                p.wait_for_function("() => /Up to date/.test(document.querySelector('#updateStatus').textContent)")
                self.assertFalse(p.locator("#updateApplyBtn").is_visible(), f"{label} apply hidden")
                self.assertEqual(p.evaluate("() => getComputedStyle(document.getElementById('updateApplyBtn')).display"), "none")
                overflow = p.evaluate("() => { const s = document.getElementById('updateSection'); return [s.scrollWidth, s.clientWidth]; }")
                self.assertLessEqual(overflow[0], overflow[1] + 1, f"{label} update section overflow {overflow}")

    def click_options_check_update(self, p):
        self.open_options(p)
        # Check for updates -> Update & restart appears; click it (mocked).
        checks = self.update_calls["check"]
        p.locator("#updateCheckBtn").click()
        p.wait_for_function("() => document.querySelector('#updateStatus').textContent"
                            ".includes('New version available')")
        self.assertGreater(self.update_calls["check"], checks, "REG-OPTIONS-CHECK hits check API")
        self.assertIn("Lantern 9.9.9-reg", p.locator("#updateCurrent").inner_text())
        apply_btn = p.locator("#updateApplyBtn")
        apply_btn.wait_for(state="visible")
        overlap = p.evaluate("""() => { const r = s => document.querySelector(s).getBoundingClientRect();
            const a = r('#updateCheckBtn'), b = r('#updateApplyBtn');
            return a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom; }""")
        self.assertFalse(overlap, "REG-OPTIONS-CHECK-UPDATE no overlap")
        apply_btn.click()
        self.answer(p)
        p.wait_for_function("() => document.querySelector('#updateStatus').textContent"
                            ".includes('Update failed')")
        self.assertEqual(self.update_calls["apply"], 1, "REG-OPTIONS-UPDATE hits apply API")
        self.assertEqual(self.dialogs, [], "REG-OPTIONS-UPDATE asks in the page")
        p.locator("#optionsCloseBtn").click()
        p.locator("#optionsMenu").wait_for(state="hidden")

    # ---------- Options action row ----------
    def click_opt_actions(self, p, tag):
        # New (folder)
        self.opt_action(p, "mkdir()")
        self.answer(p, f"reg-folder-{tag}")
        p.wait_for_selector(f'.card[data-rel="reg-folder-{tag}"]')
        self.assertTrue((self.root / f"reg-folder-{tag}").is_dir(), "REG-NEW-FOLDER created")
        # New File -> navigates to its editor; come back.
        self.opt_action(p, "newFile()")
        self.answer(p, f"reg-note-{tag}.txt")
        p.wait_for_function("(n) => location.href.includes(n)", arg=f"reg-note-{tag}")
        self.assertTrue((self.root / f"reg-note-{tag}.txt").is_file(), "REG-NEW-FILE created")
        p.goto(self.base + "/", wait_until="domcontentloaded")
        p.wait_for_selector('.card[data-rel="alpha.md"]')
        # Preview pane on/off
        self.opt_action(p, "togglePreviewPane()")
        p.wait_for_function("() => document.body.classList.contains('preview-pane')")
        self.assertTrue(p.locator("#sidePreview").is_visible(), "REG-PREVIEW pane visible")
        self.assert_in_viewport(p, "#sidePreview", "REG-PREVIEW-IN-VIEWPORT")
        self.opt_action(p, "togglePreviewPane()")
        p.wait_for_function("() => !document.body.classList.contains('preview-pane')")
        # Terminal drawer on, Esc off
        self.opt_action(p, "toggleTerminal()")
        p.wait_for_function("() => document.querySelector('#termDrawer')?.classList.contains('show')")
        self.assert_in_viewport(p, "#termDrawer", "REG-TERMINAL-IN-VIEWPORT")
        # Esc is intentionally swallowed while xterm is focused; the
        # Terminal control itself is the toggle that closes it.
        self.opt_action(p, "toggleTerminal()")
        p.wait_for_function("() => !document.querySelector('#termDrawer')?.classList.contains('show')")
        # Operations panel open/close
        self.open_options(p)
        p.locator("#optionsOperationsBtn").click()
        p.locator("#operationsPanel").wait_for(state="visible")
        self.assertEqual(p.locator("#operationsBtn").get_attribute("aria-expanded"), "true")
        self.assert_in_viewport(p, "#operationsPanel", "REG-OPERATIONS-IN-VIEWPORT")
        p.locator("#operationsCloseBtn").click()
        p.locator("#operationsPanel").wait_for(state="hidden")
        # + Ext
        self.opt_action(p, "addPreviewExtension()")
        self.answer(p, f"reg{tag}ext")
        p.wait_for_function("(e) => document.body.innerText.includes('Added:') && "
                            "document.body.innerText.includes(e)", arg=f"reg{tag}ext")
        self.assertEqual(self.dialogs, [], "REG-OPT-ACTIONS ask in the page")

    # ---------- Tree head ----------
    def click_tree_controls(self, p, phone):
        if phone:
            p.locator("#treeToggleBtn").click()
            p.wait_for_function("() => document.body.classList.contains('tree-mobile-open')")
        p.wait_for_selector("#treeBody .tree-row[data-tree-rel='sub-a']")
        # Expand sub-a so collapse has something to fold.
        p.locator(".tree-row[data-tree-rel='sub-a'] .tree-twist").click()
        p.wait_for_selector(".tree-row[data-tree-rel='sub-a/deep']")
        # Refresh: tree reloads, expanded branch survives. Settle first
        # so a pre-refresh row cannot satisfy the assert by race.
        p.get_by_role("button", name="Refresh folder tree").click()
        p.wait_for_timeout(1200)
        self.assertTrue(p.locator(".tree-row[data-tree-rel='sub-a/deep']").is_visible(),
                        "REG-TREE-REFRESH expanded branch survives refresh")
        # Collapse all: nested rows fold away, top level stays.
        p.get_by_role("button", name="Collapse all folders").click()
        p.wait_for_function("() => !document.querySelector(\".tree-row[data-tree-rel='sub-a/deep']\")")
        self.assertTrue(p.locator(".tree-row[data-tree-rel='sub-a']").is_visible(),
                        "REG-TREE-COLLAPSE keeps top level")
        self.assertEqual(p.locator(".tree-row[data-tree-rel='sub-a']").get_attribute("aria-expanded"),
                         "false", "REG-TREE-COLLAPSE aria-expanded")
        # Close.
        p.locator("#treeCloseBtn").click()
        if phone:
            p.wait_for_function("() => !document.body.classList.contains('tree-mobile-open')")
            p.wait_for_timeout(350)  # slide-over transition
            box = p.locator("#treePane").bounding_box()
            self.assertLessEqual(box["x"] + box["width"], 1, f"REG-TREE-CLOSE off-canvas {box}")
            self.assertTrue(p.locator("#treeBackdrop").is_hidden(), "REG-TREE-CLOSE backdrop")
        else:
            p.wait_for_function("() => document.body.classList.contains('tree-collapsed')")
            self.assertTrue(p.locator("#treeReopenHint").is_visible(), "REG-TREE-CLOSE hint")
            p.locator("#treeReopenHint").click()  # leave tree open for later steps
            p.wait_for_function("() => !document.body.classList.contains('tree-collapsed')")

    # ---------- Tabs + pane Root close ----------
    def tab_count(self, p):
        return p.evaluate("() => Number(document.querySelector('#explorerTabsBar').dataset.tabCount)")

    def click_tab_controls(self, p, phone):
        start = self.tab_count(p)
        self.assertEqual(start, 1, "fresh context starts with one Root tab")
        p.locator("#explorerTabDuplicateBtn").click()
        p.wait_for_function("(n) => Number(document.querySelector('#explorerTabsBar')"
                            ".dataset.tabCount) === n", arg=start + 1)
        p.locator("#explorerTabNewBtn").click()
        p.wait_for_function("(n) => Number(document.querySelector('#explorerTabsBar')"
                            ".dataset.tabCount) === n", arg=start + 2)
        # Desktop closes a tab with its own x (the strip-level close is phone-only now).
        p.locator("#explorerTabCloseBtn" if phone else ".explorer-tab.active .explorer-tab-inline-close").click()
        p.wait_for_function("(n) => Number(document.querySelector('#explorerTabsBar')"
                            ".dataset.tabCount) === n", arg=start + 1)
        # Pane-A Root tab close: inline x on desktop; on phone the tab
        # list is replaced by the select, so close-current is the
        # reachable Root close (assert that substitution, don't fake it).
        if phone:
            self.assertFalse(p.locator("#explorerTabsList").is_visible(),
                             "phone tab list hidden behind select")
            self.assertTrue(p.locator("#explorerTabSelect").is_visible())
            self.assertIn("Root", p.locator("#explorerTabSelect").inner_text())
            p.locator("#explorerTabCloseBtn").click()
        else:
            root_close = p.locator(".explorer-tab.active .explorer-tab-inline-close")
            self.assertEqual(root_close.get_attribute("aria-label"), "Close Root")
            root_close.click()
        p.wait_for_function("(n) => Number(document.querySelector('#explorerTabsBar')"
                            ".dataset.tabCount) === n", arg=start)
        # Pane-B Root tab: desktop exposes the tab strip; phone exposes its select.
        # Closing one of two Root tabs must leave the other Root tab intact.
        p.locator("#splitPaneBtn").click()
        p.wait_for_function("() => window.LanternSplitPanes.snapshot().open")
        p.locator("#paneBTabNewBtn").click()
        if phone:
            pane_b_select = p.locator("#paneBTabSelect")
            pane_b_select.wait_for(state="visible")
            p.wait_for_function("() => document.querySelector('#paneBTabSelect').options.length === 2")
            self.assertIn("Root", pane_b_select.inner_text(), "REG-PANE-B-ROOT mobile select")
            p.locator("#paneBTabCloseBtn").click()
            p.wait_for_function("() => document.querySelector('#paneBTabSelect').options.length === 1")
            self.assertIn("Root", pane_b_select.inner_text(), "REG-PANE-B-ROOT remains after close")
        else:
            p.wait_for_selector("#paneBTabStrip .pane-tab:not(.pane-tab-add)", state="visible")
            root_tab = p.locator("#paneBTabStrip .pane-tab:not(.pane-tab-add)").first
            self.assertIn("Root", root_tab.inner_text(), "REG-PANE-B-ROOT tab label")
            root_tab.locator(".pane-tab-close").click()
            p.wait_for_function("() => document.querySelectorAll("
                                "'#paneBTabStrip .pane-tab:not(.pane-tab-add)').length === 1")
            self.assertIn("Root", p.locator("#paneBTabStrip .pane-tab:not(.pane-tab-add)").inner_text())
        p.locator("#splitPaneBtn").click()  # toggle split closed again
        p.wait_for_function("() => !window.LanternSplitPanes.snapshot().open")

    # ---------- Lanbot push / auto-hide / status geometry ----------
    def bot_geometry(self, p):
        return p.evaluate("""() => {
          const r = s => { const e = document.querySelector(s);
            if (!e) return null; const b = e.getBoundingClientRect();
            return {x: b.x, y: b.y, w: b.width, h: b.height,
                    right: b.right, bottom: b.bottom}; };
          const cs = getComputedStyle(document.body);
          return {vw: innerWidth, vh: innerHeight,
                  padRight: parseFloat(cs.paddingRight), padLeft: parseFloat(cs.paddingLeft),
                  drawer: r('#lanternChatDrawer'), top: r('#topHeader'),
                  app: r('.app.explorer-app'), cpu: r('#statusBar'),
                  browser: r('#browserArea'), fab: r('.lantern-chat-fab'),
                  brand: r('.lc-brand'), actions: r('.lc-header-actions'),
                  dot: r('#lcStatusDot'), session: r('#lcSessionBtn'),
                  status: r('#lcStatusText'),
                  statusHidden: document.querySelector('#lcStatusText').hidden,
                  workerTabs: r('#lcWorkerTabs'), subRight: r('.lc-subbar-right'),
                  headerBtns: [...document.querySelectorAll('.lc-header-actions button')]
                    .map(b => { const x = b.getBoundingClientRect();
                      return {id: b.id, x: x.x, y: x.y, right: x.right, bottom: x.bottom}; }),
                  docScrollW: document.documentElement.scrollWidth};
        }""")

    @staticmethod
    def overlaps(a, b):
        return bool(a and b and a["x"] < b["right"] - 1 and b["x"] < a["right"] - 1
                    and a["y"] < b["bottom"] - 1 and b["y"] < a["bottom"] - 1)

    def click_bot_controls(self, p, phone):
        vw = p.viewport_size["width"]
        p.locator(".lantern-chat-fab").click()
        p.wait_for_function("() => document.body.classList.contains('lantern-chat-open')"
                            " && document.querySelector('#lanternChatDrawer').classList.contains('open')")
        p.wait_for_timeout(350)  # push transition
        g = self.bot_geometry(p)
        self.assertGreater(g["drawer"]["w"], 200, f"REG-BOT-OPEN drawer {g}")
        self.assertLessEqual(g["drawer"]["right"], vw + 1, f"REG-BOT-OPEN in viewport {g}")
        self.assertLessEqual(g["docScrollW"], vw + 1, f"REG-BOT no h-overflow {g}")
        if phone:
            # Owner 2026-12-19 ("chốt full"): on a phone the bot is a full-screen
            # chat. It covers the page but never the bottom CPU/RAM line.
            self.assertAlmostEqual(g["drawer"]["x"], 0, delta=2, msg=f"REG-BOT-FULL phone from the left edge {g}")
            self.assertAlmostEqual(g["drawer"]["w"], vw, delta=2, msg=f"REG-BOT-FULL phone full width {g}")
            self.assertAlmostEqual(g["drawer"]["y"], 0, delta=2, msg=f"REG-BOT-FULL phone from the top {g}")
            self.assertLessEqual(g["drawer"]["bottom"], g["cpu"]["y"] + 1,
                                 f"REG-BOT-FULL phone drawer above CPU/RAM {g}")
        else:
            # Push: page chrome shrinks to end exactly at the drawer edge
            # (mechanism is app width, not body padding, in current CSS).
            self.assertLessEqual(g["top"]["right"], g["drawer"]["x"] + 2,
                                 f"REG-BOT-PUSH topbar not covered {g}")
            self.assertLessEqual(g["browser"]["right"], g["drawer"]["x"] + 2,
                                 f"REG-BOT-PUSH browser not covered {g}")
            self.assertAlmostEqual(g["top"]["w"] + g["drawer"]["w"], vw, delta=2,
                                   msg=f"REG-BOT-PUSH top+drawer == viewport {g}")
        # Status overlap geometry: dot/brand vs actions, worker tabs vs
        # subbar right, status text (when shown), header buttons pairwise.
        self.assertFalse(self.overlaps(g["brand"], g["actions"]), f"REG-BOT-STATUS brand/actions {g}")
        self.assertFalse(self.overlaps(g["dot"], g["session"]), f"REG-BOT-STATUS dot/session {g}")
        self.assertFalse(self.overlaps(g["workerTabs"], g["subRight"]),
                         f"REG-BOT-STATUS tabs/subbar-right {g}")
        if not g["statusHidden"] and g["status"]["w"] > 0:
            self.assertFalse(self.overlaps(g["status"], g["subRight"]),
                             f"REG-BOT-STATUS status/subbar-right {g}")
            self.assertGreaterEqual(g["status"]["x"], g["drawer"]["x"] - 1, g)
            self.assertLessEqual(g["status"]["right"], g["drawer"]["right"] + 1, g)
        for i, a in enumerate(g["headerBtns"]):
            self.assertGreaterEqual(a["x"], g["drawer"]["x"] - 1, f"REG-BOT header btn {a} {g}")
            self.assertLessEqual(a["right"], g["drawer"]["right"] + 1, f"REG-BOT header btn {a} {g}")
            for b in g["headerBtns"][i + 1:]:
                self.assertFalse(self.overlaps(a, b), f"REG-BOT header overlap {a} {b}")
        if not phone:
            # Auto hide and pin are desktop push modes. A phone bot is always full-screen
            # (owner 2026-12-19) and its X returns to Explorer.
            # Auto-hide ON: overlay (push removed), drawer stays while hovered.
            p.locator("#lcAutoHideBtn").click()
            p.wait_for_function("() => document.body.classList.contains('lantern-chat-autohide')")
            p.wait_for_timeout(350)
            g = self.bot_geometry(p)
            self.assertEqual(g["padRight"], 0, f"REG-BOT-AUTOHIDE no pad {g}")
            # Only Auto hide overlays: chrome/app back to fullscreen width.
            self.assertAlmostEqual(g["top"]["right"], vw, delta=2,
                                   msg=f"REG-BOT-AUTOHIDE overlay, chrome full width {g}")
            self.assertLessEqual(g["drawer"]["bottom"], g["cpu"]["y"] + 1,
                                 f"REG-BOT-AUTOHIDE drawer above CPU/RAM {g}")
            self.assertTrue(p.locator("#lcAutoHideBtn").evaluate(
                "e => e.classList.contains('is-active')"), "REG-BOT-AUTOHIDE active state")
            self.assertLess(g["drawer"]["x"], vw - 100, f"REG-BOT-AUTOHIDE visible while hovered {g}")
            # Outside click collapses it off the right edge; FAB returns.
            # Status bar below the drawer is outside on both viewports
            # (drawer stops above the CPU/RAM line in both modes).
            p.mouse.click(vw // 2, p.viewport_size["height"] - 8)
            p.wait_for_function("() => document.querySelector('#lanternChatDrawer')"
                                ".classList.contains('autohide-collapsed')")
            p.wait_for_timeout(350)
            g = self.bot_geometry(p)
            self.assertGreaterEqual(g["drawer"]["x"], vw - 4, f"REG-BOT-AUTOHIDE collapsed {g}")
            self.assertFalse(p.locator(".lantern-chat-fab").evaluate(
                "e => e.classList.contains('hidden-when-open')"), "REG-BOT-AUTOHIDE fab back")
            # FAB hover unhides; pin (auto-hide off) restores push on desktop.
            # Raw mouse move: locator.hover() retries forever because the
            # unhidden drawer legitimately covers the FAB mid-hover.
            p.mouse.move(g["fab"]["x"] + g["fab"]["w"] / 2,
                         g["fab"]["y"] + g["fab"]["h"] / 2, steps=5)
            p.wait_for_function("() => !document.querySelector('#lanternChatDrawer')"
                                ".classList.contains('autohide-collapsed')")
            p.wait_for_timeout(350)
            p.locator("#lcAutoHideBtn").click()
            p.wait_for_function("() => !document.body.classList.contains('lantern-chat-autohide')")
            p.wait_for_timeout(350)
            g = self.bot_geometry(p)
            self.assertLessEqual(g["top"]["right"], g["drawer"]["x"] + 2,
                                 f"REG-BOT-PIN push restored (phone side-push too) {g}")
        # Close: drawer gone, padding released.
        p.locator("#lcCloseBtn").click()
        p.wait_for_function("() => !document.body.classList.contains('lantern-chat-open')")
        p.wait_for_timeout(250)
        g = self.bot_geometry(p)
        self.assertEqual(g["padRight"], 0, f"REG-BOT-CLOSE padding released {g}")
        self.assertAlmostEqual(g["top"]["right"], vw, delta=2,
                               msg=f"REG-BOT-CLOSE chrome full width again {g}")
        self.assertTrue(p.locator(".lantern-chat-fab").is_visible(), "REG-BOT-CLOSE fab visible")

    def test_click_all_controls_both_viewports(self):
        # One subTest per section so a single dead control does not hide
        # the state of every control after it.
        for tag, w, h in VIEWPORTS:
            # Fresh context per section: no cascade from a dead control
            # (open drawer/overlay) into the next section's clicks.
            sections = [
                ("options-thumbnail", lambda p: self.click_options_thumb_mosaic(p)),
                ("options-mosaic", lambda p: self.click_options_mosaic(p)),
                ("options-items-language", lambda p: self.click_options_items_lang(p)),
                ("options-views", lambda p: self.click_options_views(p)),
                ("options-check-update", lambda p: self.click_options_check_update(p)),
                ("opt-actions", lambda p: self.click_opt_actions(p, tag)),
                ("tree", lambda p: self.click_tree_controls(p, phone=(tag == "phone"))),
                ("tabs-pane-root", lambda p: self.click_tab_controls(p, phone=(tag == "phone"))),
                ("bot", lambda p: self.click_bot_controls(p, phone=(tag == "phone"))),
            ]
            for name, run in sections:
                with self.subTest(viewport=tag, size=f"{w}x{h}", section=name):
                    run(self.page(w, h))
                    print(f"CLICK-REG {tag} {w}x{h} {name} OK dialogs={self.dialogs}",
                          flush=True)


if __name__ == "__main__":
    unittest.main()
