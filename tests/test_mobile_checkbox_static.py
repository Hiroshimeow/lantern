"""REG-MOBILE-CHECKBOX-MISCLICK: 44px touch target, 20px visual box on phone grids."""
import re
import unittest
from pathlib import Path

CSS = (Path(__file__).resolve().parents[1] / "static" / "gallery.css").read_text(encoding="utf-8")


class MobileCheckboxStatic(unittest.TestCase):
    def test_touch_target_and_visual_box(self):
        self.assertRegex(CSS, r"\.grid:not\(\.list\):not\(\.view-details\) \.check,[^{]*\{[^}]*width:44px;height:44px")
        self.assertRegex(CSS, r"\.check::before,[^{]*\{[^}]*width:20px;height:20px")


if __name__ == "__main__":
    unittest.main()
