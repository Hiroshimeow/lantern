"""REG-MACHINE-PILL-G6: the workspace badge never shows the word Auto."""
import unittest
from pathlib import Path

SRC = (Path(__file__).resolve().parents[1] / "static" / "gallery_workspace.js").read_text(encoding="utf-8")


class WorkspaceBadgeStatic(unittest.TestCase):
    def test_badge_text_depends_on_a_concrete_route(self):
        self.assertIn("ROUTE_LABELS[route] ? `${ws?.name || 'Workspace'} · ${label}` : (ws?.name || 'Workspace')", SRC)
        self.assertNotIn("badgeEl.textContent = `${ws?.name || 'Workspace'} · ${label}`;", SRC)


if __name__ == "__main__":
    unittest.main()
