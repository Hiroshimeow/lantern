"""REG-DASHBOARD-OPEN: real Explorer clicks in an isolated Lantern process."""
import os
from pathlib import Path
import unittest

from tests import test_click_controls_reg_e2e as fixtures


@unittest.skipUnless(os.environ.get('LANTERN_E2E') == '1', 'set LANTERN_E2E=1')
class DashboardBrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ClickControlsRegE2E.setUpClass.__func__(cls)
        cls.addClassCleanup(fixtures.ClickControlsRegE2E.tearDownClass.__func__, cls)

    def test_reg_dashboard_open(self):
        for width in (1600, 900, 390):
            with self.subTest(width=width), self.browser.new_context(viewport={'width': width, 'height': 844}) as context:
                page = context.new_page()
                page.goto(self.base + '/')
                button = page.locator('#dashboardOpenBtn')
                self.assertGreaterEqual(button.bounding_box()['height'], 40)
                self.assertTrue(page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                button.click()
                dialog = page.get_by_role('dialog', name='Dashboard')
                self.assertTrue(dialog.is_visible())
                self.assertTrue(dialog.evaluate('el => el.scrollWidth <= el.clientWidth'))
                if directory := os.environ.get('LANTERN_DASHBOARD_EVIDENCE'):
                    Path(directory).mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=str(Path(directory) / f'dashboard-{width}.png'))
                dialog.get_by_role('button', name='Close').click()
                self.assertFalse(dialog.is_visible())
                self.assertTrue(button.is_visible())
