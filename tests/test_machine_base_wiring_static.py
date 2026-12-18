"""M7: the page loads the shim first and the app reads its path through it."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VIEWS = (ROOT / "lantern" / "views.py").read_text(encoding="utf-8")


class MachineBaseWiringStatic(unittest.TestCase):
    def test_shim_is_the_first_script_after_app_config(self):
        order = [m.start() for m in re.finditer(r'<script src="\{(\w+)\}"></script>', VIEWS)]
        first = re.search(r'<script src="\{(\w+)\}"></script>', VIEWS).group(1)
        self.assertEqual(first, "machine_base_js")
        self.assertTrue(order)

    def test_no_raw_pathname_reads_left_in_app_modules(self):
        for name in ("gallery_app.js", "gallery_panes.js", "gallery_workspace.js"):
            src = (ROOT / "static" / name).read_text(encoding="utf-8")
            total = len(re.findall(r"location\.pathname", src))
            # every mention must be the documented fallback inside the helper ternary
            self.assertEqual(total, src.count("LanternBase.pathname() : location.pathname"), name)

if __name__ == "__main__":
    unittest.main()


class NavigationWiringStatic(unittest.TestCase):
    """Navigation APIs cannot be patched from outside, so the app routes them through the shim."""

    def test_no_bare_location_href_assignments(self):
        for name in ("gallery_app.js", "gallery_panes.js", "markdown_preview.js"):
            src = (ROOT / "static" / name).read_text(encoding="utf-8")
            bare = re.findall(r"(?<![\w.])(?:window\.)?location\.href\s*=(?!\s*\(window\.LanternBase)", src)
            self.assertEqual(bare, [], name)

    def test_dynamic_import_and_frame_replace_use_base(self):
        media = (ROOT / "static" / "gallery_media.js").read_text(encoding="utf-8")
        panes = (ROOT / "static" / "gallery_panes.js").read_text(encoding="utf-8")
        self.assertIn("const cropURL = (window.LanternBase", media)
        self.assertIn("await import(cropURL)", media)
        self.assertIn("win.location.replace((window.LanternBase", panes)
