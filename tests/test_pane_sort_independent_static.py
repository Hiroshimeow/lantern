"""REG-PANE-SORT-INDEPENDENT: each pane owns its sort and view controls."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "static" / "gallery_app.js").read_text(encoding="utf-8")
SPLIT = (ROOT / "static" / "gallery_split.js").read_text(encoding="utf-8")
HTML = (ROOT / "lantern" / "http" / "routes" / "files.py").read_text(encoding="utf-8")


class PaneSortIndependentStatic(unittest.TestCase):
    def test_pane_b_has_own_controls(self):
        self.assertIn('id="splitPaneSort"', HTML)
        self.assertIn("split-pane-view", HTML)
        self.assertIn("byId('splitPaneSort')", SPLIT)

    def test_toolbar_sort_and_view_never_follow_focus(self):
        # The toolbar controls always mean pane A; B is reached only by explicit pane arg.
        self.assertNotIn("const b = paneB(); if (b) { void b.setSecondary({ sort", APP)
        self.assertIn("function sortCards(mode, pane)", APP)
        self.assertIn("const v = state.view;", APP)

    def test_pane_b_header_sorts_pane_b(self):
        self.assertIn("listHeaderHTML?.(state.sort, 'B')", SPLIT)


if __name__ == "__main__":
    unittest.main()
