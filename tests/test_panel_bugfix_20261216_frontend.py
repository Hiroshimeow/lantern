"""Frontend regressions for Duong panel bugs 2026-12-16 (screenshot).

1 Panel A lacks parent/back arrows that Panel B has.
2 Panel/split mode shows no Explorer tree.
3 Image in panel centers on screen, not within the panel.
4 MD preview mode contains edit tools.
5 Panel B + new-tab works once, then no response.
"""
import pathlib, unittest
ROOT = pathlib.Path(__file__).resolve().parents[1]
PANES = (ROOT / 'static/gallery_panes.js').read_text(encoding='utf-8')
CSS = (ROOT / 'static/gallery.css').read_text(encoding='utf-8')


class PanelBugfix20261216Tests(unittest.TestCase):
    def test_panel_a_nav_row_mirrors_panel_b(self):
        # AGENTS.md: both panes have identical Back/Forward/Up + address +
        # Parent folder, same labels (no 'Pane A'/'Pane B' wording).
        for token in ['paneANav', 'paneAForwardBtn', 'paneAUpBtn',
                      'paneAAddress', 'paneASort', 'Parent folder',
                      'title="Forward"', 'bindPaneANav', 'syncPaneANav']:
            assert token in PANES, token
        # Owner 2026-12-20: Back is the first tile of the grid, not a toolbar button.
        assert 'paneABackBtn' not in PANES and 'paneAHeadBackBtn' not in PANES
        for stale in ['Pane A back', 'Pane A forward']:
            assert stale not in PANES, stale
        # split-only compact row: no wasted row in single mode
        assert '.pane-nav-row{display:none}' in CSS
        assert 'body.split-panes-open .pane-nav-row{display:flex' in CSS
        # B keeps nav row while showing a file, listing controls hide
        assert "querySelectorAll('#splitPaneGrid,.split-pane-footer')" in PANES
        assert "classList.toggle('panel-showing-file', !visible)" in PANES


    def test_split_tree_shows_focused_panel_narrow(self):
        # The tree follows the focused pane (cached per pane) and split mode
        # never auto-hides it.
        assert 'function restoreTreeForPane(pane)' in PANES
        assert 'restoreTreeForPane(pane)' in PANES
        assert "classList.add('tree-collapsed')" not in PANES  # never auto-hide
        assert 'Folders' in PANES and 'syncTreeHead' in PANES  # focused-panel label
        # space-efficient narrow dock in split (Gallery mode was removed by the owner, 2026-12-19)
        assert 'body.split-panes-open #treePane{width:min(var(--tree-w,240px),200px)' in CSS
        assert 'mode-gallery' not in CSS


    def test_panel_image_centers_within_panel(self):
        assert '.panel-content{position:relative;overflow:hidden' in CSS
        assert '.panel-content-frame,.panel-content-media{position:absolute;inset:0' in CSS
        assert 'object-position:center center' in CSS
        assert 'max-width:100%;max-height:100%;min-width:0;min-height:0' in CSS


    def test_md_preview_clean_edit_tools_only_in_edit(self):
        # Owner 2026-12-20: row 1 (Save/Version/Image/Lock) shows in every Markdown
        # mode; only the formatting row 2 is Edit-only; Wrap shows only in Source.
        assert "row2.hidden = !(isMd && mode === 'visual')" in PANES
        assert "'md-only md-source-only'" in PANES
        assert '.md-shared-group[hidden]{display:none!important}' in CSS
        # mode switch stays visible in preview so Edit is reachable
        assert "'md-only');" in PANES  # modes group is md-only, not edit-only


    def test_panel_b_new_tab_every_click(self):
        assert 'function newBTab(path)' in PANES
        assert "add.addEventListener('click', () => newBTab())" in PANES
        assert "ensureBTab(panePath('B'))" not in PANES  # dedupe path was the bug
        # new tab always pushes (duplicate path allowed) and activates
        body = PANES.split('function newBTab(path)')[1].split('function renderBTabs')[0]
        assert 'bTabs.tabs.push(tab)' in body
        assert 'bTabs.activeId = tab.id' in body

if __name__ == '__main__':
    unittest.main()
