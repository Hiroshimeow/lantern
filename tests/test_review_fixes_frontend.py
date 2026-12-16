from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def read(p): return (ROOT/p).read_text(encoding='utf-8')
def test_panes_no_duplicate_undo_toast():
    t=read('static/gallery_panes.js')
    assert 'showUndoToast' not in t
    assert 'invalidateFsCaches([...sources, destination])' in t
def test_panes_dragover_no_query_all():
    t=read('static/gallery_panes.js')
    assert "querySelectorAll('.pane-drop-target')" not in t
    assert 'setDropHighlight' in t
def test_panes_touch_selection_scoped():
    t=read('static/gallery_panes.js')
    assert "card.closest('.lantern-pane, #grid, #splitPaneGrid')" in t
def test_terminal_by_pane_guards():
    t=read('static/gallery_panes.js')
    assert '!Array.isArray(v)' in t
    assert 'selectTerminal?.(id) === false' in t
def test_lru_disposes_replaced():
    t=read('static/gallery_perf_cache.js')
    assert 'replaced.value?.dispose?.()' in t
