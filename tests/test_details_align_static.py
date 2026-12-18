"""REG-DETAILS-ALIGN: Details rows must span the list width, like the header."""
import re
import unittest
from pathlib import Path

CSS = (Path(__file__).resolve().parents[1] / "static" / "gallery.css").read_text(encoding="utf-8")


class DetailsAlignStatic(unittest.TestCase):
    def test_details_flex_column_stretches_children(self):
        m = re.search(r"\.grid\.list,\s*\.grid\.view-details\s*\{([^}]*)\}", CSS)
        self.assertIsNotNone(m)
        self.assertRegex(m.group(1), r"align-items:\s*stretch")

    def test_pane_b_head_wraps_when_narrow(self):
        block = CSS.split("Pane B head: when the pane is narrow")[1]
        self.assertIn("flex-wrap: wrap", block)
        self.assertIn(".split-pane-view", block)


if __name__ == "__main__":
    unittest.main()
