import pathlib, tempfile, unittest
import plugin
ROOT = pathlib.Path(__file__).resolve().parents[1]
def read(p): return (ROOT/p).read_text(encoding='utf-8')
SPLIT=read('static/gallery_split.js'); APP=read('static/gallery_app.js')
PANES=read('static/gallery_panes.js'); CSS=read('static/gallery.css')
SHELL=read('static/markdown_visual_shell.js'); ROUTE=read('lantern/http/routes/plugin.py')
FILES=read('lantern/http/routes/files.py')

def render(embedded):
    with tempfile.TemporaryDirectory() as td:
        root=pathlib.Path(td); p=root/'a.md'; p.write_text('# Hi\n\ntext\n',encoding='utf-8')
        return plugin.render_preview_page(p, root, embedded=embedded).decode('utf-8')

class PanelArchitectureTests(unittest.TestCase):
    def test_embedded_md_content_only_edge_to_edge(self):
        page=render(True)
        self.assertIn('class="md-embedded"',page)
        self.assertIn('body.md-embedded .bar{display:none!important}',page)
        self.assertIn('max-width:none!important',page)
        self.assertNotIn('/static/chatbot.js',page)
        self.assertIn('data-action="mode-preview"',page)  # proxy target stays
    def test_standalone_keeps_toolbar(self):
        page=render(False); self.assertNotIn('md-embedded',page)
        self.assertIn('/static/chatbot.js',page)
    def test_embedded_requested_by_panel(self):
        self.assertIn('embedded=qs.get("embedded"',ROUTE)
        self.assertIn('&embedded=1',PANES)
    def test_panel_is_panel_no_md_workspace_ui(self):
        self.assertIn('openInPanel',PANES); self.assertIn('panel-content',PANES)
        self.assertIn('Markdown workspace concept removed',SPLIT)
        self.assertIn("openInPanel('A', rel",APP)
        self.assertIn("openInPanel('B', descriptor.rel",SPLIT)
    def test_one_shared_toolbar_focused_panel_one_row(self):
        self.assertIn('panelSharedToolbar',PANES)
        self.assertIn('clickInFocusedPanel',PANES)
        self.assertIn('.panel-shared-row{display:flex;align-items:center;gap:4px;min-width:0;flex-wrap:nowrap!important;overflow-x:auto',CSS)
        for sel in ['[data-action="md-save"]','toggleToolPopover','[data-docx-cmd="','window.toggleTerminal']:
            self.assertIn(sel,PANES)
    def test_no_panel_ab_row_no_overflow_row(self):
        self.assertNotIn('id="splitPaneControls"',FILES)
        self.assertNotIn('id="splitPaneAButton"',FILES)
        self.assertIn('No ⋯ overflow row',PANES)
    def test_pane_b_folder_nav_creates_no_tab(self):
        self.assertNotIn("ensureBTab(row.dataset.treeRel",PANES)
        self.assertNotIn("ensureBTab(panePath('B'));\n      wasOpen",PANES)
        self.assertIn('Folder navigation inside panel B: no tab is created',PANES)
    def test_selection_focus_delete(self):
        self.assertIn('md-selection-focus',SHELL)
        self.assertIn('selectionFocusTarget',SHELL)
        self.assertIn('Deleted selection',SHELL)
    def test_workspace_css_edge_to_edge(self):
        self.assertIn('.panel-content{flex:1 1 0',CSS)
        self.assertIn('body.split-panes-open #browserArea{flex-direction:row!important}',CSS)
if __name__=='__main__': unittest.main()
