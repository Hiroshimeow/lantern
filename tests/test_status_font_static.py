"""Status bar text is 2px larger (owner 2026-12-19): bar 13.5px, telemetry pill 13px."""
import re
import unittest
from pathlib import Path

CSS = (Path(__file__).resolve().parents[1] / "static" / "gallery.css").read_text(encoding="utf-8")


class StatusFontStatic(unittest.TestCase):
    def test_sizes(self):
        self.assertRegex(CSS, r"\.status-bar \{[^}]*font-size: 13\.5px")
        self.assertRegex(CSS, r"\.status-bar \.sys-telemetry-pill \{[^}]*height: 24px[^}]*font-size: 13px")

    def test_items_never_wrap(self):
        self.assertIn(".status-bar #statusItems", CSS)
        self.assertIn("white-space: nowrap; flex: 0 0 auto", CSS)


if __name__ == "__main__":
    unittest.main()
