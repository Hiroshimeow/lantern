"""An unreadable temperature is shown honestly, never as a fake number."""
import unittest
from pathlib import Path

SRC = (Path(__file__).resolve().parents[1] / "static" / "gallery_app.js").read_text(encoding="utf-8")


class TempUnreadableStatic(unittest.TestCase):
    def test_no_fake_degree_placeholder(self):
        self.assertNotIn("'--°C'", SRC)
        self.assertIn("temperature sensor not readable", SRC)


if __name__ == "__main__":
    unittest.main()
