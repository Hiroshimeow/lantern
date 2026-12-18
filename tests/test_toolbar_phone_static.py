"""REG-TOOLBAR-PHONE: Preview/Refresh/Sort live in Options on phones."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS = (ROOT / "static" / "gallery.css").read_text(encoding="utf-8")
HTML = (ROOT / "lantern" / "http" / "routes" / "files.py").read_text(encoding="utf-8")


class ToolbarPhoneStatic(unittest.TestCase):
    def test_toolbar_items_hidden_on_phone(self):
        block = CSS.split("REG-TOOLBAR-PHONE")[1]
        self.assertRegex(block, r"max-width:\s*640px")
        for sel in ("#previewPaneBtn", "#refreshBtn", "#sortSelect"):
            self.assertIn(".toolbar " + sel, block)

    def test_options_menu_has_all_three(self):
        menu = HTML.split('id="optionsMenu"')[1].split('id="treeBackdrop"')[0]
        self.assertIn('id="optSortSelect"', menu)
        self.assertIn("togglePreviewPane()", menu)
        self.assertIn('id="optionsRefreshBtn"', menu)


if __name__ == "__main__":
    unittest.main()
