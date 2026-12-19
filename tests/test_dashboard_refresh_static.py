"""Owner 2026-12-20: the dashboard refreshes every 1.5 s while it is open (was 15 s)."""
import re
import unittest
from pathlib import Path

JS = (Path(__file__).resolve().parents[1] / "static" / "dashboard.js").read_text(encoding="utf-8")


class DashboardRefreshStatic(unittest.TestCase):
    def test_poll_interval_is_one_and_a_half_seconds(self):
        self.assertRegex(JS, r"const POLL_INTERVAL = 1500;")
        self.assertIsNone(re.search(r"POLL_INTERVAL = 15000", JS))

    def test_next_poll_waits_for_the_previous_one(self):
        # busy/ctrl guard: a slow machine cannot stack requests every 1.5 s.
        self.assertIn("if (!wanted() || busy) return;", JS)


if __name__ == "__main__":
    unittest.main()
