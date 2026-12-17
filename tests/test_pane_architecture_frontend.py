import pathlib
ROOT=pathlib.Path(__file__).resolve().parents[1]
JS=(ROOT/'static/gallery_panes.js').read_text(encoding='utf-8')
CSS=(ROOT/'static/gallery.css').read_text(encoding='utf-8')
VIEWS=(ROOT/'lantern/views.py').read_text(encoding='utf-8')
def test_pane_contains_tabs_decision_documented():
    assert 'PANE CONTAINS TABS' in JS and 'paneBTabStrip' in JS
def test_tree_one_drawer_per_pane_cache():
    assert 'treeDomCache' in JS and 'restoreTreeForPane' in JS
    # tree SHOWS in split (Duong bug 2026-12-16), narrow dock, never auto-hide
    assert 'showTreeForSplit' in JS and "classList.add('tree-collapsed')" not in JS
    assert 'min(var(--tree-w,240px),200px)' in CSS and 'tree-mobile-open' in CSS
def test_keep_alive_lru_no_polling():
    assert 'class LruCache' in JS and 'content-visibility' in CSS
    assert 'setInterval' not in JS
def test_drag_drop_modes_and_undo():
    assert "dragMode" in JS and 'pane-drop-target' in JS
    drag=(ROOT/'static/gallery_dragdrop.js').read_text(encoding='utf-8')
    assert 'showUndoToast' in drag and 'buildUndoPlan' in drag
    assert 'pointerdown' in JS  # touch fallback
def test_topbar_declutter():
    assert 'topOverflowMenu' in JS and 'KEEP_TOP' in JS
    assert "['splitPaneAButton', 'splitPaneBButton', 'splitPaneCloseBtn']" in JS
def test_markdown_selector_no_duplicate():
    assert 'mdPairPlan' in JS and 'editor-preview' in JS and 'md-open-selector' in JS
def test_views_loads_panes_after_split():
    assert 'gallery_panes.js' in VIEWS
    assert VIEWS.index('gallery_split_js') < VIEWS.index('gallery_panes_js') < VIEWS.index('gallery_app_js')
