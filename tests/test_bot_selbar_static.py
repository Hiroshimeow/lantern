"""REG-BOT-SELBAR: the fixed selection bar stays clear of the docked bot (<=900px)."""
import unittest
from pathlib import Path

CSS = (Path(__file__).resolve().parents[1] / "static" / "chatbot.css").read_text(encoding="utf-8")


class BotSelbarStatic(unittest.TestCase):
    def test_both_docks_offset_selection_bar(self):
        for side in ("right", "left"):
            self.assertIn(f'[data-chat-dock="{side}"] .selection-bar', CSS)
        self.assertIn("--lantern-chat-width", CSS.split("REG-BOT-SELBAR")[1])


if __name__ == "__main__":
    unittest.main()
