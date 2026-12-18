"""REG-TERMINAL-PHONE-CLOSE / status-line: phone terminal drawer rules."""
import re
import unittest
from pathlib import Path

CSS = (Path(__file__).resolve().parents[1] / "static" / "terminal_scm.css").read_text(encoding="utf-8")


class TerminalPhoneStatic(unittest.TestCase):
    def test_drawer_clears_status_line_when_keyboard_closed(self):
        m = re.search(r"\.term-drawer\{left:max\(4px[^}]*bottom:([^;}]*)", CSS)
        self.assertIsNotNone(m)
        self.assertIn("--lantern-status-bar-height", m.group(1))
        self.assertIn("--lantern-kb-offset", m.group(1))

    def test_full_and_hide_are_pinned_on_phone(self):
        self.assertIn("#lxHide{right:0}", CSS)
        self.assertIn("#lxFull,.lx-head-actions #lxHide{position:sticky", CSS)

    def test_bot_fab_hidden_while_terminal_open_on_phone(self):
        self.assertIn("body:has(#termDrawer.show) .lantern-chat-fab{display:none!important}", CSS)


if __name__ == "__main__":
    unittest.main()
