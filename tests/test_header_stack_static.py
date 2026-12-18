"""REG-HEADER-STACK / REG-SELBAR-VIEWPORT (static half).

The selection bar (Delete, Copy, Move ...) must live outside ``<header
class="top">``.  ``.top`` has ``backdrop-filter`` which turns it into the
containing block of any ``position: fixed`` descendant, so on half-screen and
phone the bar was anchored to the header and covered by content (Delete "not
clickable").  The real hit-test runs in the CDP screen check; this keeps the
structure from regressing.
"""
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
VIEW = (ROOT / "lantern/http/routes/files.py").read_text(encoding="utf-8")
CSS = (ROOT / "static/gallery.css").read_text(encoding="utf-8")


class HeaderStackStaticTests(unittest.TestCase):
    def test_selection_bar_is_not_inside_header(self):
        start = VIEW.index('<header class="top"')
        end = VIEW.index("</header>", start)
        header = VIEW[start:end]
        self.assertNotIn('id="selectionBar"', header)
        self.assertIn('id="selectionBar"', VIEW[end:])

    def test_selection_bar_keeps_all_actions(self):
        end = VIEW.index("</header>")
        bar = VIEW[VIEW.index('id="selectionBar"', end):VIEW.index('id="optionsMenu"', end)]
        for ident in ("previewBtn", "downloadBtn", "copyBtn", "moveBtn", "renameBtn",
                      "duplicateBtn", "batchRenameBtn", "archiveBtn", "extractBtn",
                      "shareBtn", "mobileMoreActBtn", "deleteBtn"):
            self.assertIn(f'id="{ident}"', bar, ident)

    def test_selection_bar_has_its_own_stacking_context(self):
        self.assertIn("REG-HEADER-STACK", CSS)
        self.assertIn(".selection-bar { flex: 0 0 auto; position: relative; z-index: 40;", CSS)


if __name__ == "__main__":
    unittest.main()
