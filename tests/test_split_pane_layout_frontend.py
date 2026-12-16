from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
CSS = (ROOT / "static" / "gallery.css").read_text(encoding="utf-8")
JS = (ROOT / "static" / "terminal_scm.js").read_text(encoding="utf-8")

def test_split_panes_own_independent_scroll():
    assert "body.split-panes-open { overflow: hidden; }" in CSS
    assert "body.split-panes-open .app.explorer-app { height: 100dvh;" in CSS
    assert "body.split-panes-open #grid {" in CSS
    assert "body.split-panes-open .split-pane-grid {" in CSS
    # inner scrollers must be able to shrink below content height
    block = CSS.split("Lane B: independent split-pane scroll", 1)[1]
    assert block.count("min-height: 0") >= 5
    assert block.count("overflow-y: auto") >= 2
    assert "overscroll-behavior: contain" in block
    assert "touch-action: pan-y" in block
    primary_grid = CSS.split("#paneAContainer #grid{", 1)[1].split("}", 1)[0]
    assert "overflow:visible" in primary_grid
    primary_split_grid = CSS.split("body.split-panes-open #paneAContainer #grid{", 1)[1].split("}", 1)[0]
    assert "overflow-y:auto" in primary_split_grid
    assert "overscroll-behavior:contain" in primary_split_grid

def test_no_top_git_button_terminal_contains_git():
    assert "createElement('button');g.className='btn git-btn'" not in JS
    assert "document.querySelectorAll('.git-btn').forEach(el=>el.remove())" in JS
    # Git still reachable inside terminal drawer
    assert 'id="lxViewGit"' in JS

def test_terminal_ux_clear_copy_focus_fullscreen():
    assert "lxClearTerm" in JS and "lxCopyTerm" in JS
    assert "initTerminalUx" in JS
    assert "dblclick" in JS
