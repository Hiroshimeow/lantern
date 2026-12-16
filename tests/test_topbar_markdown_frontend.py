import pathlib
ROOT=pathlib.Path(__file__).resolve().parents[1]
def read(p): return (ROOT/p).read_text(errors="ignore")
def test_topbar_daily_only():
    html=read("lantern/http/routes/files.py")
    assert "operations-center-btn topbar-overflow" in html
    assert "newFolderTopBtn" in html and "topbar-overflow" in html
    assert "optionsOperationsBtn" in html
    assert ".top .topbar-overflow{display:none!important}" in read("static/gallery.css")
def test_markdown_pane_selector_no_duplicate():
    js=read("static/gallery_split.js")
    assert "mdWorkspaceTarget" in js and "Active pane" in js and "New pane" in js
    assert "never duplicate the same" in js
    assert "Editor + Preview" in js
    assert "bindMarkdownSync" in js
    assert "mode:'preview'" in js

def test_markdown_workspace_keeps_editor_preview_pair_without_third_pane():
    js=read("static/gallery_split.js")
    handler=js.split("const add = document.createElement('button');",1)[1].split("const close = document.createElement('button');",1)[0]
    assert "add.textContent = 'Editor + Preview'" in handler
    assert "if (editor && preview) { tabs.setActivePane(preview.paneInstanceId); return; }" in handler
    assert "if (!editor && preview) tabs.setPaneState(preview.paneInstanceId, {mode:'visual'});" in handler
    assert "const created = tabs.openPane({path});" in handler
    assert "Add pane" not in handler
