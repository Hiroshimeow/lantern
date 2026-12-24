"""Lantern 10 frontend contracts (Duong 2026-12-17)."""
import pathlib, unittest
ROOT = pathlib.Path(__file__).resolve().parents[1]
def read(p): return (ROOT / p).read_text(encoding="utf-8")

class Lantern10Frontend(unittest.TestCase):
    def test_reg_single_pane_fullwidth_and_split_toggle(self):
        assert "if (model.snapshot().open) close();" in read("static/gallery_split.js")
        css = read("static/gallery.css")
        assert "body:not(.split-panes-open) #paneAContainer{flex:1 1 auto!important" in css
        assert "body:not(.split-panes-open) #browserArea{flex:1 1 auto!important" in css
        assert "removeProperty?.('--lantern-split-ratio')" in read("static/gallery_split.js")


    def test_reg_md_chrome_hidden(self):
        css = read("static/gallery.css")
        assert "body.panel-file-focused .top>*:not(#subToolbar){display:none!important}" in css
        assert "body.panel-file-focused #subToolbar>*:not(#panelSharedToolbar){display:none!important}" in css


    def test_reg_md_lock_replaces_diff(self):
        panes = read("static/gallery_panes.js")
        # Owner 2026-12-20: Lock is one setting per browser tab (sessionStorage), not one per file.
        assert "md-lock-btn" in panes and "'lantern-md-lock'" in panes and "sessionStorage" in panes
        assert "lantern-md-lock:" not in panes
        assert "🔀 Diff" not in panes
        # REG-CHANGE-NAV: the toolbar buttons were removed (owner 2026-12-20); the sticky bar in the document keeps Prev/Next.
        assert "jumpToDiffHunk" not in panes and "jumpToDiffHunk(" in read("static/markdown_visual_shell.js")
        assert '.md-lock-btn[aria-pressed="true"]{background:#7f1d1d' in read("static/gallery.css")
        shell = read("static/markdown_visual_shell.js")
        assert "scheduleLockSync" in shell and "hasBotHunks" not in shell
        assert "setLock" in shell


    def test_reg_two_panel_sync_and_rebase(self):
        shell = read("static/markdown_visual_shell.js")
        assert "BroadcastChannel('lantern-md-doc:' + path)" in shell
        assert "Rebase onto the current real version" in read("lantern/live_markdown.py")


    def test_reg_undo_redo_doc_scoped(self):
        shell = read("static/markdown_visual_shell.js")
        assert "docUndoRedo" in shell and "docRedoStack" in shell
        assert "Restored previous saved version (Ctrl+Z)" not in shell


    def test_reg_poll_backoff(self):
        shell = read("static/markdown_visual_shell.js")
        assert "scheduleDiskPoll" in shell and "pollDelayMs" in shell
        assert "refreshDiskBaseline({quiet:true}); }, 2500" not in shell
        assert "refreshSysTelemetry(); }, 30000" in read("static/gallery_app.js")


    def test_reg_heavy_folder_chunked_no_fresh_navigate(self):
        app = read("static/gallery_app.js")
        assert "renderChunkToken" in app and "CHUNK = visibleList.length;" in app
        assert "listing_meta: '1',\n      fresh: '1'," not in app


    def test_reg_hunk_anchored_and_diff_no_jitter(self):
        assert ".md-sticky-diff-bar{top:0!important;width:fit-content" in read("static/markdown_visual_shell.css")
        shell = read("static/markdown_visual_shell.js")
        assert "900 - idleFor" in shell and "restoreCaret" in shell

    def test_reg_pane_fill_height_muted_border(self):
        css = read("static/gallery.css")
        assert "REG-PANE-FILL-HEIGHT" in css
        assert ".explorer-shell{align-items:stretch}" in css
        assert "#browserArea{align-self:stretch;align-items:stretch}" in css
        assert "--accent-muted:rgba(104,227,122,.38)" in css
        assert 'body[data-active-pane="A"] #paneAContainer' in css
        assert "border-color:var(--accent-muted)" in css
        # REG-FLUID-FULL-EDGE: viewport-sized app, flex shell, no calc gap
        assert "REG-FLUID-FULL-EDGE" in css
        assert "html,body{width:100dvw;height:100dvh;overflow:hidden}" in css
        assert "#browserArea{flex:1 1 0%;min-width:0;min-height:0;padding:0;gap:0" in css

    def test_reg_icon_small(self):
        # Owner 2026-12-19 (replaces the 2026-12-18 "icons <=14px, no Large" rule):
        # Details, Medium icons and Large icons like Windows Explorer, one size
        # per view for both panes; tab/tree icons stay 11px.
        import re
        css = read("static/gallery.css")
        sizes = lambda sel: [int(m) for m in re.findall(re.escape(sel) + r"\s*\{[^}]*?font-size:\s*(\d+)px", css)]
        assert ".grid { --tile: 88px; --pic: 48px; }" in css
        assert ".grid.view-large { --tile: 132px; --pic: 104px; }" in css
        assert ".fileicon { display: block; width: var(--pic); height: var(--pic)" in css
        assert not sizes(".split-fileicon")  # no second definition for the right pane
        assert sizes(".tree-icon") == [11] and sizes(".explorer-tab-icon") == [11]
        assert "density-" not in css and "mode-gallery" not in css
        assert "REG-VIEW-THREE" in read("static/gallery_app.js")

    def test_reg_search_mode(self):
        app = read("static/gallery_app.js")
        assert "REG-SEARCH-MODE" in app
        assert "enterSearchMode" in app and "exitSearchMode" in app
        # Ctrl+K and Ctrl+F belong to the browser (owner 2026-12-20); "/" opens search.
        assert "e.key.toLowerCase() === 'k'" not in app
        assert "key === '/'" in app
        assert "searchLocalEligible" in app  # no refetch per keystroke
        assert "mark class=\"search-hit\"" in app or 'search-hit' in app
        assert 'id="searchCount"' in read("lantern/http/routes/files.py")

    def test_reg_lazyload_smart(self):
        perf = read("static/gallery_perf_cache.js")
        assert "REG-LAZYLOAD-SMART" in perf
        assert "lazyCap" in perf and "thumbPriority" in perf
        assert "lazyDropped" in perf  # offscreen queue drop
        assert "rootMargin: '1200px 0px'" in perf
        assert "fetchPriority" in perf

    def test_reg_diff_no_flicker(self):
        css = read("static/markdown_visual_shell.css")
        assert "REG-DIFF-NO-FLICKER" in css
        assert "backdrop-filter:none" in css
        shell = read("static/markdown_visual_shell.js")
        assert "bar.dataset.sig" in shell  # no DOM rebuild per render
        assert "bar.style.marginBottom = `-${bar.offsetHeight}px`" in shell
        assert "flickerAnchor" in shell  # caret/scroll snapshot+restore

if __name__ == "__main__":
    unittest.main()
