from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
PANES=(ROOT/"static/gallery_panes.js").read_text(encoding="utf-8")
TERM=(ROOT/"static/terminal_scm.js").read_text(encoding="utf-8")
def test_terminal_session_remembered_per_pane():
    assert "terminalByPane" in PANES
    assert "saveTerminalForPane(prev)" in PANES
    assert "restoreTerminalForPane(pane)" in PANES
    assert "lantern:terminal-by-pane" in PANES
def test_terminal_exposes_select_for_pane_restore():
    assert "selectTerminal" in TERM
    assert "S.terms.has(id)" in TERM
