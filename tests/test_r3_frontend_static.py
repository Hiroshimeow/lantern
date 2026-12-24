"""REG-NO-UNDO-ALL, REG-HUNK-PICKER, REG-SEARCH-GALLERY, REG-BACK-FIRST, REG-EP-ONE-PANE,
REG-LOCK-TAB, REG-DOT-LAZY (static part): source-level guards for the R3 owner decisions."""
from __future__ import annotations

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


class R3FrontendStatic(unittest.TestCase):
    def test_reg_no_undo_all(self):
        shell = read("static/markdown_visual_shell.js")
        for token in ("discardAllDiff", "Undo All", "undoAllBtn", "PANE_OVERLAP"):
            self.assertNotIn(token, shell, token)
        self.assertIn("jumpToDiffHunk", shell)          # per-hunk navigation stays
        self.assertIn("undoLastBotTurn", shell)

    def test_reg_hunk_picker_lives_on_body_not_inside_the_clipped_bar(self):
        shell = read("static/markdown_visual_shell.js")
        css = read("static/markdown_visual_shell.css")
        self.assertIn("document.body.appendChild(list)", shell)
        self.assertNotIn("navGroup.append(prevBtn, navBadgeBtn, nextBtn, dropdown)", shell)
        self.assertRegex(css, r"\.md-diff-hunk-dropdown\{position:fixed")

    def test_reg_search_gallery_keeps_native_find_and_ctrl_k(self):
        app = read("static/gallery_app.js")
        self.assertIn("function galleryHasFocus()", app)
        match = re.search(r"e\.shiftKey && !e\.altKey && e\.key\.toLowerCase\(\) === 'f'\) \{(.*?)\n    \}", app, re.S)
        self.assertIsNotNone(match)
        self.assertIn("galleryHasFocus()", match.group(1))
        for path in ("static/gallery_app.js", "static/gallery_panes.js", "static/gallery_split.js",
                     "static/markdown_visual_shell.js"):
            src = read(path)
            self.assertNotRegex(src, r"!e\.shiftKey[^\n]*key\.toLowerCase\(\) === 'f'[^\n]*preventDefault",
                                f"{path} must not swallow plain Ctrl+F")
            self.assertNotRegex(src, r"toLowerCase\(\) === 'k'[^\n]*preventDefault", f"{path} must not swallow Ctrl+K")

    def test_reg_back_is_the_first_tile_and_not_a_toolbar_button(self):
        app, split, panes = (read(p) for p in ("static/gallery_app.js", "static/gallery_split.js",
                                               "static/gallery_panes.js"))
        files = read("lantern/http/routes/files.py")
        for ident in ("navBackBtn", "splitPaneBackBtn", "paneABackBtn", "paneAHeadBackBtn"):
            self.assertNotIn(ident, files + app + split + panes, ident)
        self.assertNotIn("crumb-back", app + read("lantern/views.py"))
        self.assertIn("function backTileHTML()", app)
        self.assertIn("function backTileHTML()", split)
        # one delegated click handler, no inline onclick on the tile
        tile = re.search(r"function backTileHTML\(\) \{.*?\n  \}", app, re.S).group(0)
        self.assertNotIn("onclick", tile)

    def test_reg_ep_split_is_inside_one_pane(self):
        panes = read("static/gallery_panes.js")
        fn = panes[panes.index("function openMarkdown("):]
        body = re.search(r"if \(choice === 'editor-preview'\) \{(.*?)\n    \}\n    return openInPanel", fn, re.S).group(1)
        self.assertNotIn("split()", body)
        self.assertNotIn("other", body.replace("another", ""))
        self.assertIn("applyMarkdownSplit(focused)", body)
        self.assertIn("params.get('paneInstanceId') !== tab.paneId", panes)
        self.assertIn("params.get('p') !== tab.path", panes)
        shell = read("static/markdown_visual_shell.js")
        self.assertIn("mdSplitSwapBtn", shell)
        self.assertIn("mdSplitCloseBtn", shell)

    def test_reg_lock_is_one_setting_per_browser_tab(self):
        shell, panes = read("static/markdown_visual_shell.js"), read("static/gallery_panes.js")
        for src in (shell, panes):
            self.assertIn("sessionStorage", src)
            self.assertNotIn("'lantern-md-lock:' +", src)
            self.assertNotRegex(src, r"localStorage[^\n]*lantern-md-lock")
        self.assertIn("payload.lock = Boolean(view.lockOn)", shell)

    def test_reg_dot_is_lazy_and_never_waits_for_the_list(self):
        mod = read("static/gallery_md_status.js")
        self.assertIn("/api/md/status?dir=", mod)
        self.assertIn("generation.get(grid) !== mine", mod)        # late answers for another folder are dropped
        app = read("static/gallery_app.js")
        self.assertNotRegex(app, r"await\s+window\.LanternMdStatus")  # never awaited by rendering
        self.assertIn("gallery_md_status_js", read("lantern/views.py"))

    def test_reg_one_save_path_every_editor_names_its_pane(self):
        """REG-ONE-SAVE: no editor, card or route reaches the store without a pane id."""
        paged = read("static/markdown_paged_editor.js")
        self.assertIn("paneInstanceId", paged)
        self.assertNotIn("allowConcurrent", paged)                      # the old write-through flag is gone
        for call in re.findall(r"api\('/api/work[^;]*?\},this\.paneInstanceId\)|api\('/api/work\?p='[^;]*?this\.paneInstanceId\)", paged, re.S):
            self.assertIn("this.paneInstanceId", call)
        self.assertNotRegex(paged, r"api\('/api/work\?p='\s*\+\s*encodeURIComponent\(this\.path\)\)")
        self.assertIn("paneInstanceId=${diffPane}", read("static/chatbot.js"))
        store = read("lantern/live_markdown.py")
        for gone in ("_merge3_text", "_turn_contexts", "_bot_conflicts", "_user_draft_path"):
            self.assertNotIn(gone, store, gone)
        self.assertNotIn("class WorkingCopyStore", read("lantern/working_copy.py"))


if __name__ == "__main__":
    unittest.main()
