"""Real-browser listing regression tests.

Run with LANTERN_E2E=1 and a Python environment containing Playwright.
Only a private temporary file tree and a dedicated loopback server are used.
LANTERN_E2E_CHANNEL=msedge selects an installed Edge instead of Chromium.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

from lantern.application import make_application
from lantern.bot_config import LanternBotConfig
from lantern.config import AppConfig
from lantern.http.server import Handler, LanternHTTPServer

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
        config_path = Path(cls.temp.name) / "config.yaml"
        cfg = AppConfig(
            root=cls.shared,
            port=0,
            host="127.0.0.1",
            title="R1 isolated E2E",
            cache_dir=Path(cls.temp.name) / "cache",
            config_path=config_path,
            terminal_enabled=False,
            default_view="list",
            page_limit=100,
            folder_preview_enabled=False,
            lantern_bot=LanternBotConfig(enabled=False),
        )
        cls.app = make_application(cfg)
        cls.server = LanternHTTPServer(("127.0.0.1", 0), Handler, cls.app)
        cls.server_thread = threading.Thread(
            target=cls.server.serve_forever,
            name="lantern-list-refresh-e2e",
            daemon=True,
        )
        cls.server_thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.addClassCleanup(cls.stop_server)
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
        cls.server.shutdown()
        cls.server.server_close()
        cls.server_thread.join(timeout=5)
        cls.app.close()

    def setUp(self) -> None:
        type(self).case_number += 1
        self.case = f"case{self.case_number:02d}"
        self.folder = self.shared / self.case
        self.folder.mkdir()
        self.add_files(1, 500)
        self.context = self.browser.new_context(viewport={"width": 1360, "height": 850})
        self.addCleanup(self.context.close)
        # The app persists preferences to its server config; isolate each case.
        self.context.add_init_script("""try {
            if (!window.__lanternE2EQuietWebSocket) {
                class QuietWebSocket {
                    static CONNECTING = 0; static OPEN = 1; static CLOSING = 2; static CLOSED = 3;
                    constructor(url) {
                        this.url = String(url || ''); this.readyState = 0; this.protocol = '';
                        this.listeners = {};
                        setTimeout(() => {
                            if (this.readyState !== 0) return;
                            this.readyState = 1;
                            const ev = {type: 'open', target: this};
                            if (typeof this.onopen === 'function') this.onopen(ev);
                            for (const fn of this.listeners.open || []) fn(ev);
                        }, 0);
                    }
                    addEventListener(type, fn) {(this.listeners[type] ||= []).push(fn)}
                    removeEventListener(type, fn) {this.listeners[type] = (this.listeners[type] || []).filter(x => x !== fn)}
                    send() {}
                    close() {
                        if (this.readyState === 3) return;
                        this.readyState = 3;
                        const ev = {type: 'close', target: this, code: 1000, reason: '', wasClean: true};
                        if (typeof this.onclose === 'function') this.onclose(ev);
                        for (const fn of this.listeners.close || []) fn(ev);
                    }
                }
                window.WebSocket = QuietWebSocket;
                window.__lanternE2EQuietWebSocket = true;
            }
            if (window.top === window && !sessionStorage.getItem('lanDrive:e2eWorkspaceSeeded')) {
                localStorage.removeItem('lanDrive:fmWorkspaces:v1');
                sessionStorage.setItem('lanDrive:e2eWorkspaceSeeded', '1');
            }
            localStorage.setItem('lanDrive:sort', 'name-asc');
            localStorage.setItem('lanDrive:page_limit', '100');
            localStorage.setItem('lanDrive:view', 'list');
            localStorage.setItem('lanDrive:folders_first', 'true');
            localStorage.setItem('lanDrive:folder_preview_enabled', 'false');
        } catch (_) {}""")
        self.page = self.context.new_page()
        self.page.set_default_timeout(10000)
        self.errors: list[str] = []
        self.requests: list[str] = []
        self.operation_requests: list[dict] = []
        self.responses: list[dict] = []
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.on("request", self.record_request)
        self.page.on("response", self.record_response)
        self.started = time.perf_counter()

    def record_request(self, request) -> None:
        if "/api/list?" in request.url:
            self.requests.append(request.url)
        if "/api/operations/start" in request.url:
            self.operation_requests.append({
                "url": request.url,
                "body": request.post_data or "",
            })

    def record_response(self, response) -> None:
        if "/api/list?" in response.url:
            self.responses.append({"url": response.url, "status": response.status,
                                   "bytes": int(response.headers.get("content-length", 0))})

    def add_files(self, first: int, last: int) -> None:
        for number in range(first, last + 1):
            (self.folder / f"file{number:04d}.txt").write_text(f"fixture {number}\n", encoding="utf-8")

    def card(self, filename: str):
        return self.page.locator(f'#grid .card[data-rel="{self.case}/{filename}"]')

    def open_listing(self, count: int = 500) -> None:
        self.page.goto(f"{self.base}/{self.case}/", wait_until="domcontentloaded")
        self.page.wait_for_function("typeof state !== 'undefined' && !state.loading && state.offset >= 100")
        self.load_until(count)

    def load_until(self, count: int) -> None:
        while self.page.locator('#grid .card[data-isdir="0"]').count() < count:
            previous = self.page.locator('#grid .card[data-isdir="0"]').count()
            self.page.wait_for_function("!state.loading")
            if not self.page.evaluate("state.hasMore"):
                break
            self.page.evaluate("loadMore(false)")
            self.page.wait_for_function(
                """n => !state.loading && (
                    document.querySelectorAll('#grid .card[data-isdir="0"]').length > n
                    || !state.hasMore
                )""",
                arg=previous,
            )
        self.page.wait_for_function("!state.loading")

    def refresh(self) -> None:
        # DOM click avoids Playwright scrolling a toolbar into view before the action.
        self.page.get_by_role('button', name='↻ Refresh', exact=True).evaluate("button => button.click()")
        self.page.wait_for_function("!state.loading")

    def focus_file(self, name: str = "file0450.txt") -> dict:
        self.card(name).evaluate("card => card.scrollIntoView({block:'center'})")
        return self.page.evaluate("""() => {
            const card = [...document.querySelectorAll('#grid .card[data-isdir="0"]')]
              .find(c => c.getBoundingClientRect().top >= 180 && c.getBoundingClientRect().bottom < innerHeight);
            return {rel:card.dataset.rel, top:card.getBoundingClientRect().top, scroll:scrollY};
        }""")

    def assert_anchor(self, anchor: dict) -> None:
        current = self.page.locator(f'#grid .card[data-rel="{anchor["rel"]}"]')
        self.assertEqual(current.count(), 1)
        self.assertLessEqual(abs(current.evaluate("c=>c.getBoundingClientRect().top") - anchor["top"]), 2)
        self.assertGreater(self.page.evaluate("scrollY"), 1000, "refresh must not reset to page one")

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
        self.assertEqual(self.page.locator('#grid .card[data-name=".."]').count(), 1)

    def tearDown(self) -> None:
        name = self._testMethodName
        self.page.screenshot(path=str(self.artifacts / f"{name}.png"))
        result = {"test": name, "browser": self.browser.version,
                  "seconds": round(time.perf_counter() - self.started, 3),
                  "requests": self.requests, "responses": self.responses, "page_errors": self.errors}
        (self.artifacts / f"{name}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        self.assertEqual(self.errors, [], "uncaught browser errors")

    def test_external_delete_deep_page_manual_refresh(self) -> None:
        self.open_listing()
        anchor = self.focus_file()
        (self.folder / "file0450.txt").unlink()
        self.refresh()
        self.assertEqual(self.card("file0450.txt").count(), 0, "R1: page-five deleted file must disappear")
        self.assert_listing()
        self.assert_anchor(anchor)

    def test_ui_rename_deep_page_preserves_position(self) -> None:
        self.open_listing()
        anchor = self.focus_file()
        self.card("file0450.txt").locator(".check").click()
        self.page.once("dialog", lambda dialog: dialog.accept("file0450-renamed.txt"))
        self.page.locator("#renameBtn").evaluate("button=>button.click()")
        self.page.wait_for_function("!state.loading && !state.items.some(x=>x.name==='file0450.txt')")
        self.assertTrue((self.folder / "file0450-renamed.txt").exists())
        self.assertEqual(self.card("file0450-renamed.txt").count(), 1)
        self.assert_listing()
        self.assert_anchor(anchor)

    def test_explorer_tabs_open_folder_and_switch_back(self) -> None:
        child = self.folder / "child"
        child.mkdir()
        self.open_listing(100)
        parent_path = self.case
        child_path = f"{self.case}/child"

        self.page.locator(f'#grid .card[data-rel="{child_path}"]').click(button="right")
        self.page.locator('#ctxMenu [data-act="newtab"]').click()
        self.page.wait_for_function("p => currentPath() === p", arg=child_path)
        self.assertEqual(self.page.locator("#fmTabs .fm-tab").count(), 2)
        self.assertEqual(
            self.page.locator("#fmTabs .fm-tab.active .fm-tab-label").inner_text(),
            "child",
        )

        parent_tab = self.page.locator("#fmTabs .fm-tab").filter(has_text=parent_path).first
        parent_tab.click()
        self.page.wait_for_function("p => currentPath() === p", arg=parent_path)
        self.assertEqual(self.page.locator("#fmTabs .fm-tab").count(), 2)

    def test_split_pane_navigates_independently_and_swaps(self) -> None:
        child = self.folder / "child"
        nested = child / "nested"
        nested.mkdir(parents=True)
        (nested / "inside.txt").write_text("inside\n", encoding="utf-8")
        self.open_listing(100)
        child_path = f"{self.case}/child"
        nested_path = f"{child_path}/nested"

        self.page.locator(f'#grid .card[data-rel="{child_path}"]').click(button="right")
        self.page.locator('#ctxMenu [data-act="split"]').click()
        self.page.wait_for_function(
            "p => document.querySelector('#fmSplitFrame')?.contentWindow?.APP?.currentPath === p",
            arg=child_path,
            timeout=8000,
        )
        self.assertEqual(self.page.evaluate("currentPath()"), self.case)

        split = self.page.frame_locator("#fmSplitFrame")
        split.locator(f'#grid .card[data-rel="{nested_path}"]').click()
        self.page.wait_for_function(
            "p => document.querySelector('#fmSplitFrame')?.contentWindow?.APP?.currentPath === p",
            arg=nested_path,
            timeout=8000,
        )
        self.page.wait_for_function(
            "p => loadFmStore().workspaces[loadFmStore().active].splitPath === p",
            arg=nested_path,
        )

        self.page.get_by_role("button", name="Swap").click()
        self.page.wait_for_function("p => currentPath() === p", arg=nested_path)
        self.page.wait_for_function(
            "p => document.querySelector('#fmSplitFrame')?.contentWindow?.APP?.currentPath === p",
            arg=self.case,
            timeout=8000,
        )

    def test_workspaces_persist_split_across_reload_and_switch(self) -> None:
        child = self.folder / "workspace-child"
        child.mkdir()
        self.open_listing(100)
        child_path = f"{self.case}/workspace-child"

        self.page.once("dialog", lambda dialog: dialog.accept("Research"))
        self.page.get_by_role("button", name="+ Workspace").click()
        self.assertEqual(self.page.locator("#fmWorkspaceSelect").input_value(), "Research")
        self.page.evaluate("p => openSplitPane(p)", child_path)
        self.page.wait_for_function(
            "p => document.querySelector('#fmSplitFrame')?.contentWindow?.APP?.currentPath === p",
            arg=child_path,
            timeout=8000,
        )

        self.page.reload(wait_until="domcontentloaded")
        self.page.wait_for_function("typeof state !== 'undefined' && !state.loading")
        self.assertEqual(self.page.locator("#fmWorkspaceSelect").input_value(), "Research")
        self.page.wait_for_function(
            "p => document.querySelector('#fmSplitFrame')?.contentWindow?.APP?.currentPath === p",
            arg=child_path,
            timeout=8000,
        )

        self.page.locator("#fmWorkspaceSelect").select_option("Default")
        self.page.wait_for_function(
            "() => typeof loadFmStore === 'function' && loadFmStore().active === 'Default'"
        )
        self.page.wait_for_function(
            "() => typeof currentPath === 'function' && currentPath().startsWith('case')"
        )
        self.assertTrue(
            self.page.evaluate(
                "() => !document.querySelector('#fmSplitPane') || document.querySelector('#fmSplitPane').classList.contains('hidden')"
            )
        )

        self.page.locator("#fmWorkspaceSelect").select_option("Research")
        self.page.wait_for_function(
            "() => typeof loadFmStore === 'function' && loadFmStore().active === 'Research'"
        )
        self.page.wait_for_function(
            "p => document.querySelector('#fmSplitFrame')?.contentWindow?.APP?.currentPath === p",
            arg=child_path,
            timeout=8000,
        )

    def test_shift_and_keyboard_range_selection(self) -> None:
        self.open_listing(100)
        self.card("file0001.txt").locator(".check").click()
        self.card("file0004.txt").locator(".check").click(modifiers=["Shift"])
        selected = self.page.evaluate("Array.from(state.selected).sort()")
        self.assertEqual(
            selected,
            [f"{self.case}/file000{i}.txt" for i in range(1, 5)],
        )

        self.page.evaluate("clearSel()")
        self.card("file0005.txt").locator(".check").click()
        self.page.keyboard.press("ArrowDown")
        self.assertEqual(
            self.page.evaluate("Array.from(state.selected)"),
            [f"{self.case}/file0006.txt"],
        )
        self.page.keyboard.press("Shift+ArrowDown")
        self.assertEqual(
            self.page.evaluate("Array.from(state.selected).sort()"),
            [f"{self.case}/file0006.txt", f"{self.case}/file0007.txt"],
        )

    def test_context_menu_quick_look(self) -> None:
        self.open_listing(100)
        self.card("file0001.txt").click(button="right")
        quick = self.page.locator('#ctxMenu [data-act="quicklook"]')
        self.assertTrue(quick.is_visible())
        quick.click()
        self.page.wait_for_function("quickLookState.active")
        self.assertTrue(self.page.locator("#modal").evaluate("m => m.classList.contains('show')"))
        self.page.keyboard.press("Escape")
        self.page.wait_for_function("!quickLookState.active")

    def test_internal_drag_drop_moves_via_operation_queue(self) -> None:
        target = self.folder / "drop-target"
        target.mkdir()
        self.open_listing(500)
        source_rel = f"{self.case}/file0001.txt"
        target_rel = f"{self.case}/drop-target"
        self.page.evaluate(
            """({sourceRel, targetRel}) => {
                const source = document.querySelector(
                    '#grid .card[data-rel="' + CSS.escape(sourceRel) + '"]'
                );
                const target = document.querySelector(
                    '#grid .card[data-rel="' + CSS.escape(targetRel) + '"]'
                );
                if (!source || !target) throw new Error('drag fixtures missing');
                const dt = new DataTransfer();
                source.dispatchEvent(new DragEvent('dragstart', {
                    bubbles: true, cancelable: true, dataTransfer: dt
                }));
                target.dispatchEvent(new DragEvent('dragover', {
                    bubbles: true, cancelable: true, dataTransfer: dt
                }));
                target.dispatchEvent(new DragEvent('drop', {
                    bubbles: true, cancelable: true, dataTransfer: dt
                }));
                source.dispatchEvent(new DragEvent('dragend', {
                    bubbles: true, dataTransfer: dt
                }));
            }""",
            {"sourceRel": source_rel, "targetRel": target_rel},
        )
        deadline = time.monotonic() + 3
        while not self.operation_requests and time.monotonic() < deadline:
            self.page.wait_for_timeout(50)
        self.assertTrue(
            self.operation_requests,
            f"internal DnD did not start an operation; errors={self.errors}",
        )
        payload = json.loads(self.operation_requests[-1]["body"])
        self.assertEqual(payload["paths"], [source_rel])
        self.assertEqual(payload["dest"], target_rel, self.operation_requests)
        self.assertIn(payload["kind"], {"move", "copy"})
        self.page.wait_for_function(
            """dest => fileOpsUi.jobs.some(
                j => j.kind === 'move' && j.dest === dest && j.state === 'completed'
            )""",
            arg=target_rel,
            timeout=8000,
        )
        self.assertFalse((self.folder / "file0001.txt").exists())
        self.assertEqual(
            (target / "file0001.txt").read_text(encoding="utf-8"),
            "fixture 1\n",
        )

    def test_quick_look_space_opens_text_preview_preserves_context_and_closes(self) -> None:
        self.open_listing(100)
        self.card("file0001.txt").locator(".check").click()
        self.page.keyboard.press("Space")
        self.page.wait_for_function(
            "() => quickLookState.active && document.querySelector('#modal')?.classList.contains('show')"
        )
        frame = self.page.locator("#modalBody iframe.quicklook-frame")
        self.assertEqual(frame.count(), 1)
        self.assertIn(
            "/api/plugin/preview?p=",
            frame.get_attribute("src") or "",
        )
        context = self.page.evaluate("LanternChatContext.capture()")
        self.assertEqual(context["kind"], "file")
        self.assertEqual(context["path"], f"{self.case}/file0001.txt")
        self.page.keyboard.press("Space")
        self.page.wait_for_function(
            "() => !quickLookState.active && !document.querySelector('#modal')?.classList.contains('show')"
        )

    def test_whole_root_search_finds_sibling_without_leaving_current_folder(self) -> None:
        external = self.shared / f"{self.case}-global"
        external.mkdir()
        needle = f"needle-{self.case}.txt"
        (external / needle).write_text("global result\n", encoding="utf-8")
        self.open_listing(100)
        self.page.locator("#recursiveDepth").select_option("root")
        self.page.locator("#q").fill(needle)
        expected_rel = f"{external.name}/{needle}"
        self.page.wait_for_function(
            """expected => !state.loading && state.items.some(
                item => item.rel === expected
            )""",
            arg=expected_rel,
            timeout=6000,
        )
        self.assertEqual(self.page.evaluate("currentPath()"), self.case)
        matches = self.page.locator('#grid .card[data-isdir="0"]').evaluate_all(
            "cards => cards.map(card => card.dataset.rel)"
        )
        self.assertEqual(matches, [expected_rel])
        self.assertEqual(self.page.evaluate("listQuery().search_root"), "1")

    def test_favorite_special_path_persists_and_properties_are_server_backed(self) -> None:
        special = "O'Brien # notes.txt"
        (self.folder / special).write_text("special payload\n", encoding="utf-8")
        self.open_listing(501)
        card = self.card(special)
        card.scroll_into_view_if_needed()
        self.page.wait_for_timeout(80)
        card.dispatch_event("contextmenu", {"button": 2, "clientX": 320, "clientY": 320})
        diag = self.page.evaluate(
            """rel => {
                let selectorError = "";
                let matched = false;
                let escaped = "";
                try {
                    escaped = CSS.escape(rel);
                    matched = !!document.querySelector('.card[data-rel="' + escaped + '"]');
                } catch (error) {
                    selectorError = String(error);
                }
                const favorite = document.querySelector('#ctxMenu [data-act="favorite"]');
                const rect = favorite?.getBoundingClientRect();
                return {
                    hidden: document.querySelector('#ctxMenu').classList.contains('hidden'),
                    selected: Array.from(state.selected),
                    escaped,
                    matched,
                    selectorError,
                    favoriteHidden: favorite?.classList.contains('hidden'),
                    favoriteDisplay: favorite ? getComputedStyle(favorite).display : '',
                    favoriteRect: rect ? [rect.x, rect.y, rect.width, rect.height] : null,
                    innerHeight,
                };
            }""",
            f"{self.case}/{special}",
        )
        self.assertFalse(diag["hidden"], f"diag={diag}; page_errors={self.errors}")
        self.assertFalse(diag["favoriteHidden"], f"diag={diag}; page_errors={self.errors}")
        self.assertEqual(diag["favoriteDisplay"], "flex", f"diag={diag}")
        self.assertGreater(diag["favoriteRect"][2], 0, f"diag={diag}")
        self.assertGreater(diag["favoriteRect"][3], 0, f"diag={diag}")
        self.assertLess(diag["favoriteRect"][1], diag["innerHeight"], f"diag={diag}")
        self.page.locator('#ctxMenu [data-act="favorite"]').evaluate("button => button.click()")
        rel = f"{self.case}/{special}"
        self.page.wait_for_function(
            "rel => loadFavorites().some(item => item.path === rel)",
            arg=rel,
        )
        self.page.reload(wait_until="domcontentloaded")
        self.page.wait_for_function("typeof state !== 'undefined' && !state.loading && state.offset >= 100")
        self.load_until(501)
        self.assertTrue(
            self.page.evaluate(
                "rel => loadFavorites().some(item => item.path === rel)",
                rel,
            )
        )
        self.page.locator("#favoritesBtn").click()
        favorite = self.page.locator("#favoritesList .fm-row").filter(has_text=special).first
        self.assertEqual(favorite.count(), 1)
        favorite.get_by_role("button", name="Open").click()
        self.page.wait_for_function(
            "() => quickLookState.active && document.querySelector('#modal')?.classList.contains('show')"
        )
        self.page.keyboard.press("Space")
        self.page.wait_for_function("() => !quickLookState.active")
        self.page.evaluate("toggleFavoritesPanel(false)")

        self.page.evaluate("rel => openProperties(rel)", rel)
        self.page.wait_for_function(
            "name => document.querySelector('#propertiesBody')?.textContent.includes(name)",
            arg=special,
        )
        props_text = self.page.locator("#propertiesBody").inner_text()
        self.assertIn("Type", props_text)
        self.assertIn("text", props_text.lower())
        self.assertIn("special payload", (self.folder / special).read_text(encoding="utf-8"))

    def test_settings_theme_density_and_search_scope_persist_across_reload(self) -> None:
        self.open_listing(100)
        self.page.locator("#settingsBtn").click()
        self.page.locator("#fmThemeSelect").select_option("light")
        self.page.locator("#fmDensitySelect").select_option("compact")
        self.page.locator("#fmSettingsSearch").select_option("root")
        self.page.wait_for_function(
            "() => document.body.classList.contains('fm-theme-light') && document.body.classList.contains('fm-density-compact')"
        )
        self.assertEqual(self.page.locator("#recursiveDepth").input_value(), "root")
        self.page.reload(wait_until="domcontentloaded")
        self.page.wait_for_function("typeof state !== 'undefined' && !state.loading && state.offset >= 100")
        self.assertTrue(self.page.locator("body").evaluate("b => b.classList.contains('fm-theme-light')"))
        self.assertTrue(self.page.locator("body").evaluate("b => b.classList.contains('fm-density-compact')"))
        self.page.locator("#settingsBtn").click()
        self.assertEqual(self.page.locator("#fmThemeSelect").input_value(), "light")
        self.assertEqual(self.page.locator("#fmDensitySelect").input_value(), "compact")
        self.assertEqual(self.page.locator("#fmSettingsSearch").input_value(), "root")

    def test_detail_columns_reorder_resize_and_persist(self) -> None:
        self.open_listing(100)
        self.page.evaluate("state.view='list'; applyView()")
        self.page.wait_for_function("() => document.querySelector('#grid')?.classList.contains('list')")
        self.page.evaluate("reorderDetailsColumn('size','name'); setDetailColumnWidth('name',360)")
        detail_state = self.page.evaluate("detailColumns")
        self.assertEqual(detail_state["order"][0], "size")
        self.assertEqual(detail_state["widths"]["name"], 360)
        self.assertEqual(
            self.page.locator('.list-head [data-detail-col="size"]').evaluate("el => el.style.gridColumn"),
            "3",
        )
        self.assertEqual(
            self.page.locator('.list-head [data-detail-col="name"]').evaluate("el => el.style.gridColumn"),
            "4",
        )
        self.page.reload(wait_until="domcontentloaded")
        self.page.wait_for_function(
            "() => !state.loading && document.querySelector('#grid')?.classList.contains('list') && !!document.querySelector('.list-head')"
        )
        persisted = self.page.evaluate("detailColumns")
        self.assertEqual(persisted["order"][0], "size")
        self.assertEqual(persisted["widths"]["name"], 360)
        self.assertEqual(
            self.page.locator('.list-head [data-detail-col="size"]').evaluate("el => el.style.gridColumn"),
            "3",
        )
        self.assertIn(
            "360px",
            self.page.locator("#grid").evaluate("el => getComputedStyle(el).getPropertyValue('--fm-detail-col-2')"),
        )

    def test_operation_center_recovers_from_poll_network_error(self) -> None:
        self.open_listing(100)

        def fail_operations(route):
            route.fulfill(
                status=503,
                content_type="application/json",
                body='{"error":"temporary operations outage"}',
            )

        self.page.route("**/api/operations", fail_operations)
        self.page.locator("#operationCenterBtn").click()
        self.page.wait_for_function(
            "() => !document.querySelector('#operationNetwork').classList.contains('hidden')"
        )
        self.assertIn(
            "temporary operations outage",
            self.page.locator("#operationNetwork").inner_text(),
        )
        self.page.unroute("**/api/operations", fail_operations)
        self.page.evaluate("loadOperations(true)")
        self.page.wait_for_function(
            "() => document.querySelector('#operationNetwork').classList.contains('hidden')"
        )
        self.assertEqual(self.page.locator("#grid").count(), 1)

    def test_operation_center_copy_progress_and_undo(self) -> None:
        dest = self.shared / f"{self.case}-dest"
        dest.mkdir()
        self.open_listing()
        self.card("file0001.txt").locator(".check").click()
        self.page.once("dialog", lambda dialog: dialog.accept(dest.name))
        self.page.locator("#copyBtn").click()
        self.page.wait_for_function(
            "dest => fileOpsUi.jobs.some(j => j.kind === 'copy' && j.dest === dest && j.state === 'completed')",
            arg=dest.name,
            timeout=8000,
        )
        copied = dest / "file0001.txt"
        self.assertTrue(copied.is_file())
        row = self.page.locator("#operationList .fm-row").first
        row.get_by_role("button", name="Undo").click()
        self.page.wait_for_function(
            "() => fileOpsUi.jobs[0] && fileOpsUi.jobs[0].state === 'undone'",
            timeout=5000,
        )
        self.assertFalse(copied.exists())
        self.page.locator("#operationList .fm-row").first.get_by_role("button", name="Redo").click()
        self.page.wait_for_function(
            "dest => fileOpsUi.jobs[0] && fileOpsUi.jobs[0].dest === dest && fileOpsUi.jobs[0].state === 'completed'",
            arg=dest.name,
            timeout=8000,
        )
        self.assertTrue(copied.is_file())

    def test_operation_center_conflict_waits_for_explicit_choice(self) -> None:
        dest = self.shared / f"{self.case}-dest"
        dest.mkdir()
        (dest / "file0001.txt").write_text("existing\n", encoding="utf-8")
        self.open_listing()
        self.card("file0001.txt").locator(".check").click()
        self.page.once("dialog", lambda dialog: dialog.accept(dest.name))
        self.page.locator("#copyBtn").click()
        self.page.wait_for_function(
            "() => fileOpsUi.jobs[0] && fileOpsUi.jobs[0].state === 'waiting_conflict'",
            timeout=5000,
        )
        self.assertEqual((dest / "file0001.txt").read_text(encoding="utf-8"), "existing\n")
        self.page.locator("#operationList .fm-row").first.get_by_role("button", name="Keep both").click()
        self.page.wait_for_function(
            "() => fileOpsUi.jobs[0] && fileOpsUi.jobs[0].state === 'completed'",
            timeout=8000,
        )
        self.assertEqual((dest / "file0001.txt").read_text(encoding="utf-8"), "existing\n")
        self.assertTrue((dest / "file0001 (1).txt").is_file())

    def test_recycle_delete_and_restore_from_ui(self) -> None:
        self.open_listing()
        target = self.folder / "file0002.txt"
        self.card("file0002.txt").locator(".check").click()
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("#deleteBtn").click()
        self.page.wait_for_function(
            "() => !state.items.some(x => x.name === 'file0002.txt')",
            timeout=5000,
        )
        self.assertFalse(target.exists())
        self.page.locator("#recycleBtn").click()
        self.page.wait_for_function(
            "() => fileOpsUi.recycle.some(x => x.original.endsWith('/file0002.txt'))",
            timeout=5000,
        )
        row = self.page.locator("#recycleList .fm-row").filter(has_text="file0002.txt").first
        row.get_by_role("button", name="Restore").click()
        self.page.wait_for_function(
            "() => state.items.some(x => x.name === 'file0002.txt')",
            timeout=5000,
        )
        self.assertTrue(target.is_file())

    def test_ui_delete_deep_page_updates_cache(self) -> None:
        self.open_listing()
        anchor = self.focus_file()
        self.card("file0450.txt").locator(".check").click()
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("#deleteBtn").evaluate("button=>button.click()")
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
        self.page.goto("about:blank")
        (self.folder / "file0450.txt").unlink()
        self.page.goto(f"{self.base}/{self.case}/")
        self.page.wait_for_function("!state.loading && !state.items.some(x=>x.name==='file0450.txt')")
        self.assert_listing()
        self.assert_anchor(anchor)

    def test_watcher_revalidates_external_change_without_focus(self) -> None:
        self.open_listing()
        anchor = self.focus_file("file0449.txt")
        self.page.wait_for_timeout(3200)
        (self.folder / "file0450.txt").unlink()
        self.page.wait_for_function(
            "!state.loading && !state.items.some(x=>x.name==='file0450.txt')",
            timeout=7000,
        )
        self.assert_listing()
        self.assert_anchor(anchor)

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
        self.page.once("dialog", lambda dialog: dialog.accept("file0450-renamed.txt"))
        with self.page.expect_response("**/api/rename"):
            self.page.locator("#renameBtn").evaluate("button=>button.click()")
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
        # Use a dedicated empty folder. Renaming every prior fixture can race a
        # Windows directory watcher or an embedded split-pane document.
        empty = self.shared / f"{self.case}-empty"
        empty.mkdir()
        self.page.goto(f"{self.base}/{empty.name}/", wait_until="domcontentloaded")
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
        self.page.once("dialog", lambda dialog: dialog.accept("new-folder"))
        self.page.locator('[onclick="mkdir()"]').evaluate("button=>button.click()")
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
