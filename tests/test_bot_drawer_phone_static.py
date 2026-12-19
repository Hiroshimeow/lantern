"""REG-BOT-DRAWER-PHONE: on <=480px the bot overlays instead of leaving ~62px of UI."""
import unittest
from pathlib import Path

CSS = (Path(__file__).resolve().parents[1] / "static" / "chatbot.css").read_text(encoding="utf-8")


class BotDrawerPhoneStatic(unittest.TestCase):
    def test_phone_overlay_block(self):
        block = CSS.split("REG-BOT-DRAWER-PHONE")[1]
        self.assertIn("@media (max-width: 480px)", block)
        self.assertIn("width: 100vw !important", block)
        self.assertIn(":not(.lantern-chat-standalone) .lantern-chat-drawer", block)
        self.assertIn("margin-right: 0", block)
        self.assertIn("width: 100dvw", block)


if __name__ == "__main__":
    unittest.main()
