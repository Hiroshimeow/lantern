"""REG-EXPLORER-REPAIR static contracts (owner feedback 2026-12-19, plan 006 section E).

Cheap source checks; the clicking versions live in test_explorer_repair_e2e.py.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


ROUTES = read("lantern/http/routes/files.py")
PANES = read("static/gallery_panes.js")
MEDIA = read("static/gallery_media.js")
OPS = read("static/gallery_operations.js")
APP = read("static/gallery_app.js")
TABS = read("static/gallery_tabs.js")
CSS = read("static/gallery.css")


class ExplorerRepairStatic(unittest.TestCase):
    def test_reg_e1_header_has_no_logo_or_duplicate_dashboard_buttons(self):
        header = ROUTES[ROUTES.index('<header class="top"'):ROUTES.index("</header>")]
        self.assertNotIn('class="logo"', header)
        self.assertNotIn(">Dashboard<", header)
        self.assertNotIn('machinePill', header)  # REG-E1b: no Lantern title in the header
        self.assertNotIn('brand-title', header)
        tree = ROUTES[ROUTES.index('<div class="tree-head">'):ROUTES.index('id="treeBody"')]
        self.assertIn('id="dashboardOpenBtn"', tree)
        self.assertIn("LanternDashboard?.open()", tree)
        self.assertIn('id="optionsDashboardBtn"', ROUTES)
        pill = re.search(r'<button[^>]*id="sysTelemetryPill"[^>]*>', ROUTES).group(0)
        self.assertIn("LanternDashboard?.togglePopover?.(this)", pill)
        self.assertIn('aria-label="Machines"', pill)

    def test_reg_e2_search_upload_favorites_options(self):
        actions = ROUTES[ROUTES.index('<div class="actions">'):ROUTES.index('<div id="explorerTabsBar"')]
        upload = re.search(r'<button id="uploadBtn"[^>]*>', actions).group(0)
        self.assertNotIn("primary", upload)
        fav = re.search(r'<button id="favoritesBtn"[^>]*>', actions).group(0)
        self.assertIn("icon-only", fav)
        self.assertIn('aria-label="Favorites"', fav)
        self.assertIn('id="favoritesBadge"', actions)
        buttons = re.findall(r'<button[^>]*?id="([A-Za-z]+)"', actions)
        self.assertEqual(buttons[-1], "optionsBtn")
        self.assertRegex(CSS, r"\.top-inner \.search \{ flex: 0 1 1\d\dpx;")

    def test_reg_e3_split_is_a_single_toggle(self):
        self.assertNotIn("splitPaneCloseBtn", ROUTES)
        self.assertNotIn("splitPaneCloseBtn", read("static/gallery_split.js"))
        self.assertIn("if (model.snapshot().open) close();", read("static/gallery_split.js"))

    def test_reg_e4_pane_rows_match_and_no_parent_text_button(self):
        self.assertNotIn("Parent folder</button>", ROUTES)
        self.assertNotIn("&#8593; Parent folder", ROUTES + PANES)
        for token in ("paneAParentBtn", "splitPaneParentBtn"):
            self.assertNotIn(token, ROUTES + PANES + read("static/gallery_split.js"))
        self.assertIn('id="paneASort"', PANES)
        self.assertIn('id="splitPaneSort"', ROUTES)
        self.assertIn("body.split-panes-open #subToolbar > .view-toggle", CSS)
        self.assertNotIn('"special": "back"', ROUTES)

    def test_reg_e5_tab_actions_are_small_on_desktop_and_big_for_touch(self):
        self.assertIn("@media (pointer: fine) and (min-width: 901px)", CSS)
        self.assertIn("width: 24px !important", CSS)
        self.assertIn("@media (pointer: coarse) { .explorer-tab-action { min-width: 36px; min-height: 36px; } }", CSS)

    def test_reg_e6_file_is_a_tab_inside_the_strip_with_its_own_close(self):
        self.assertIn("panel-file-tab-close", PANES)
        self.assertIn("strip.insertBefore(chip, anchor || null)", PANES)
        self.assertNotIn("Close file", PANES)
        self.assertIn("ev.button === 1", PANES)  # middle click closes
        self.assertIn("event.button === 1", TABS)
        # desktop has per-tab close buttons; the strip-level one exists for phones only
        self.assertIn("@media (min-width: 901px) { .explorer-tab-close-current { display: none !important; } }", CSS)
        for icon in ("1F5BC", "1F3AC", "1F4C4"):
            self.assertIn(icon, PANES)

    def test_reg_e7_pane_media_navigation(self):
        self.assertIn("function createPaneViewer", MEDIA)
        for token in ("pane-media-prev", "pane-media-next", "pane-media-count", "pointerType === 'touch'",
                      "wheel", "dblclick", "preload"):
            self.assertIn(token, MEDIA)
        self.assertIn("window.history.replaceState({ ...state, lanternFile: entry }", PANES)
        self.assertIn("ev.key !== 'ArrowLeft' && ev.key !== 'ArrowRight'", PANES)
        self.assertIn("isTyping(document.activeElement)", PANES)
        self.assertIn("secondaryLoadMore", PANES)
        self.assertIn("secondaryItems", read("static/gallery_split.js"))

    def test_reg_e8_operation_rows_say_what_from_and_to(self):
        for token in ("From: ", "To: ", "already exists in", ">Replace<", "clearFinished", "folderLabel"):
            self.assertIn(token, OPS)
        self.assertIn("operationsClearBtn", ROUTES)
        self.assertNotIn("to /${destination}", OPS)
        self.assertIn("ATTENTION_DELAY_MS", OPS)
        self.assertIn("needAttention", OPS)
        self.assertIn("Paste ${n} item", APP)
        self.assertIn("is already in ${folderText(cleanDest)}", APP)
        self.assertIn("`${operation.command.kind === 'copy' ? 'Copied' : 'Moved'}", APP)


if __name__ == "__main__":
    unittest.main()
