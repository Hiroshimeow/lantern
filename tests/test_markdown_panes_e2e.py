"""Spec005 real-browser independent Markdown iframe workspace tests."""
from __future__ import annotations
import hashlib
import os
import unittest
from pathlib import Path

@unittest.skipUnless(os.environ.get("LANTERN_E2E") == "1", "opt-in browser E2E")
class MarkdownPanesE2E(unittest.TestCase):
    def test_three_real_panes_modes_and_stale_same_file_save(self):
        from tests.test_md_mode_switch_e2e import MarkdownModesE2E
        fixture = MarkdownModesE2E
        fixture.setUpClass()
        self.addCleanup(fixture.tearDownClass)
        first = fixture.root / "pane-first.md"
        second = fixture.root / "pane-second.md"
        original = b"# First\n\nOriginal\n"
        first.write_bytes(original)
        second.write_bytes(b"# Second\n\nOriginal\n")
        context, page, observations, meta, trace = fixture.start_observation(
            "markdown-panes-real", {"width": 1360, "height": 850}
        )
        meta["test_file_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        try:
            page.goto(fixture.base + "/", wait_until="domcontentloaded")
            page.wait_for_function(
                "() => Boolean(window.LanternSplitPanes?.snapshot?.() && "
                "window.LanternExplorerTabs?.activeTab?.())", timeout=15000,
            )
            self.assertTrue(page.evaluate(
                "() => window.LanternSplitPanes.openMarkdownWorkspace('pane-first.md')"
            ))
            page.locator("#markdownPaneWorkspace").wait_for(state="visible")
            page.locator("#mdWorkspaceAdd").click()
            b = page.locator(".md-workspace-pane:visible").nth(1)
            b.locator(".md-workspace-path").fill("pane-second.md")
            b.locator(".md-workspace-path").press("Enter")
            page.wait_for_function("() => window.LanternExplorerTabs.activeTab().panes[1].path === 'pane-second.md'")
            page.locator("#mdWorkspaceAdd").click()
            c = page.locator(".md-workspace-pane:visible").nth(2)
            c.locator(".md-workspace-path").fill("pane-first.md")
            c.locator(".md-workspace-path").press("Enter")
            page.wait_for_function("() => window.LanternExplorerTabs.activeTab().panes[2].path === 'pane-first.md'")
            self.assertEqual(page.locator(".md-workspace-pane:visible").count(), 3)
            self.assertTrue(page.locator("#mdWorkspaceAdd").is_disabled())
            panes = page.evaluate("() => window.LanternExplorerTabs.activeTab().panes")
            ids = [p["paneInstanceId"] for p in panes]
            self.assertEqual(len(set(ids)), 3)
            self.assertEqual([p["path"] for p in panes], [
                "pane-first.md", "pane-second.md", "pane-first.md"])
            frames = []
            for i in range(3):
                iframe = page.locator(".md-workspace-pane:visible").nth(i).locator("iframe")
                iframe.wait_for(state="visible")
                frame = iframe.element_handle().content_frame()
                self.assertIsNotNone(frame)
                frame.wait_for_selector("article.md-preview", timeout=15000)
                frames.append(frame)
            frames[0].locator('[data-action="mode-source"]').click()
            frames[1].locator('[data-action="visual-edit"]').click()
            frames[0].wait_for_function(
                "() => window.__lanternMdVisual?.state?.mode === 'source'", timeout=15000)
            frames[1].wait_for_function(
                "() => window.__lanternMdVisual?.state?.mode === 'visual'", timeout=15000)
            modes = [f.evaluate("() => window.__lanternMdVisual?.state?.mode") for f in frames]
            self.assertEqual(modes, ["source", "visual", "preview"])
            def work(pane):
                return page.evaluate("""async (id) => {
                    const r=await fetch('/api/work?p=pane-first.md&paneInstanceId='+id);
                    return await r.json();
                }""", pane)
            def request(route, payload):
                return page.evaluate("""async ({route,payload}) => {
                    const r=await fetch(route, {method:'POST',
                      headers:{'Content-Type':'application/json'},
                      body:JSON.stringify(payload)});
                    return {status:r.status, body:await r.json()};
                }""", {"route":route, "payload":payload})
            base = work(ids[0])
            stages = []
            for pane_id, value in ((ids[0], "# A\n"), (ids[2], "# C\n")):
                result = request("/api/work/write", {
                    "path":"pane-first.md", "paneInstanceId":pane_id,
                    "userDraft":True, "baseVersion":base["realVersion"],
                    "expectHash":None, "content":value})
                self.assertEqual(result["status"], 200, result)
                stages.append(result["body"]["hash"])
            self.assertEqual(first.read_bytes(), original)
            accepted = request("/api/work/save", {
                "path":"pane-first.md","paneInstanceId":ids[0],
                "expectHash":stages[0],"expectSavedVersion":base["saved"]["version"]})
            refused = request("/api/work/save", {
                "path":"pane-first.md","paneInstanceId":ids[2],
                "expectHash":stages[1],"expectSavedVersion":base["saved"]["version"]})
            self.assertEqual([accepted["status"], refused["status"]],[200,409])
            self.assertEqual(first.read_text(encoding="utf-8"), "# A\n")
            self.assertEqual(work(ids[2])["userDraft"]["content"].replace("\r\n","\n"), "# C\n")
            page.reload(wait_until="domcontentloaded")
            page.wait_for_function("""() => {
                const panel=document.querySelector('#markdownPaneWorkspace');
                return panel && !panel.hidden
                  && window.LanternExplorerTabs?.activeTab?.()?.panes.length===3;
            }""",timeout=15000)
            restored = page.evaluate("() => window.LanternExplorerTabs.activeTab().panes")
            self.assertEqual([p["paneInstanceId"] for p in restored], ids)
            reloaded = []
            for i in range(3):
                iframe = page.locator(".md-workspace-pane:visible").nth(i).locator("iframe")
                frame = iframe.element_handle().content_frame()
                self.assertIsNotNone(frame)
                # After F5 a restored Source/Visual pane intentionally hides
                # Preview's article; assert it is mounted, then verify mode.
                frame.wait_for_selector("article.md-preview",state="attached",timeout=15000)
                reloaded.append(frame)
            reloaded[0].wait_for_function(
                "() => window.__lanternMdVisual?.state?.mode === 'source'",
                timeout=15000,
            )
            reloaded[1].wait_for_function(
                "() => window.__lanternMdVisual?.state?.mode === 'visual'",
                timeout=15000,
            )
            self.assertEqual(reloaded[2].evaluate(
                "() => window.__lanternMdVisual?.state?.mode"), "preview")
            # The accepted stale-save 409 is the assertion under test. Exclude
            # only that exact request and Chromium's matching resource console
            # line from the generic unexpected-error gate.
            expected_http = [entry for entry in observations["bad_responses"]
                             if entry["status"] == 409
                             and entry["url"].endswith("/api/work/save")]
            self.assertEqual(len(expected_http), 1)
            observations["bad_responses"] = [entry for entry in observations["bad_responses"]
                                              if entry not in expected_http]
            expected_console = [
                line for line in observations["console_errors"]
                if line == "Failed to load resource: the server responded with a status of 409 (Conflict)"
            ]
            self.assertLessEqual(len(expected_console), 1)
            observations["console_errors"] = [
                line for line in observations["console_errors"] if line not in expected_console
            ]
            meta["expected_conflict"] = {"http": expected_http, "console": expected_console}
            # A navigation cancels the previous frame's non-mutating image
            # audit; the aborted fetch is distinct from a failed API result.
            aborted_assets = (
                "/static/markdown_table_interactions.js",
                "/static/markdown_draft_diff.js",
                "/static/markdown_visual_shell.js",
                "/static/markdown_preview.js",
                "/static/markdown_anchor_bridge.js",
                "/static/chatbot.js",
            )
            from urllib.parse import urlsplit, parse_qs
            def expected_navigation_cancel(request):
                if request["failure"] != "net::ERR_ABORTED":
                    return False
                if any(request["url"].endswith(asset) for asset in aborted_assets):
                    return True
                url = urlsplit(request["url"])
                qs = parse_qs(url.query)
                if url.path == "/api/md/image-audit":
                    return qs.get("p", [""])[0] in {"pane-first.md", "pane-second.md"}
                if url.path in {"/api/plugin/preview", "/api/work"}:
                    return (qs.get("p", [""])[0] in {"pane-first.md", "pane-second.md"}
                            and qs.get("paneInstanceId", [""])[0] in ids)
                return False
            expected_abort = [
                request for request in observations["failed_requests"]
                if expected_navigation_cancel(request)
            ]
            self.assertLessEqual(len(expected_abort), 30)
            observations["failed_requests"] = [
                request for request in observations["failed_requests"]
                if request not in expected_abort
            ]
            meta["expected_navigation_aborts"] = expected_abort
            meta.update({"paneIds":ids,"modes":modes,"saveStatuses":[200,409],
                         "savedSha256":hashlib.sha256(first.read_bytes()).hexdigest()})
        finally:
            fixture.finish_observation(context,page,observations,meta,trace)

    def test_mobile_320_390_horizontal_pane_scroll(self):
        from tests.test_md_mode_switch_e2e import MarkdownModesE2E
        fixture = MarkdownModesE2E
        fixture.setUpClass()
        self.addCleanup(fixture.tearDownClass)
        (fixture.root/"mobile.md").write_text("# Mobile\n\nText\n",encoding="utf-8")
        for width in (320,390):
            context,page,observations,meta,trace = fixture.start_observation(
                f"md-panes-{width}", {"width":width,"height":760})
            try:
                page.goto(fixture.base+"/",wait_until="domcontentloaded")
                page.wait_for_function("() => !!window.LanternSplitPanes?.snapshot?.()",timeout=15000)
                self.assertTrue(page.evaluate(
                    "() => window.LanternSplitPanes.openMarkdownWorkspace('mobile.md')"))
                page.locator("#mdWorkspaceAdd").click()
                page.locator("#mdWorkspaceAdd").click()
                self.assertEqual(page.locator(".md-workspace-pane:visible").count(), 3)
                col = page.locator(".md-workspace-columns")
                col.evaluate("el => {el.scrollLeft = 0}")
                before = col.evaluate("el => el.scrollLeft")
                handle = page.locator("#mdWorkspaceSwipe")
                rect = handle.bounding_box()
                self.assertIsNotNone(rect)
                start_x = min(width - 16, rect["x"] + rect["width"] - 24)
                y = rect["y"] + rect["height"] / 2
                hit = page.evaluate("""([x,y]) => {
                    const el=document.elementFromPoint(x,y);
                    window.__mdTouchEvents=[];
                    const bar=document.getElementById('mdWorkspaceSwipe');
                    for(const type of ['touchstart','touchmove','touchend']){
                      bar.addEventListener(type,(event)=>{
                        window.__mdTouchEvents.push({type,x:event.touches[0]?.clientX ?? null,
                          left:document.querySelector('.md-workspace-columns').scrollLeft});
                      },{capture:true,passive:true});
                    }
                    return {tag:el?.tagName,id:el?.id,className:el?.className};
                }""",[start_x,y])
                cdp = context.new_cdp_session(page)
                cdp.send("Emulation.setTouchEmulationEnabled", {"enabled":True,"maxTouchPoints":1})
                cdp.send("Input.dispatchTouchEvent", {
                    "type":"touchStart","touchPoints":[{"x":start_x,"y":y,"id":1}]})
                for delta in (25,55,85,115,145,175):
                    cdp.send("Input.dispatchTouchEvent", {
                        "type":"touchMove",
                        "touchPoints":[{"x":max(8,start_x-delta),"y":y,"id":1}]})
                    page.wait_for_timeout(20)
                cdp.send("Input.dispatchTouchEvent", {"type":"touchEnd","touchPoints":[]})
                page.wait_for_timeout(300)
                touch_after = col.evaluate("el => el.scrollLeft")
                touch_events = page.evaluate("() => window.__mdTouchEvents")
                self.assertGreater(touch_after-before,60,
                    f"touch scroll too small; hit={hit}, events={touch_events}, before={before}, after={touch_after}")
                self.assertTrue(page.locator("#mdWorkspaceClose").is_visible())
                self.assertTrue(page.locator(".md-workspace-pane:visible").nth(2).locator("iframe").is_visible())
                meta.update({"container":"md-workspace-columns","scrollLeftBefore":before,
                             "scrollLeftAfter":touch_after,"panes":3,
                             "touchGestureMeasured":True})
            finally:
                fixture.finish_observation(context,page,observations,meta,trace)
