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
                dialog.get_by_text('Online', exact=True).wait_for()
                self.assertTrue(dialog.evaluate('el => el.scrollWidth <= el.clientWidth'))
                if directory := os.environ.get('LANTERN_DASHBOARD_EVIDENCE'):
                    Path(directory).mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=str(Path(directory) / f'dashboard-{width}.png'))
                dialog.get_by_role('button', name='Close').click()
                self.assertFalse(dialog.is_visible())
                self.assertTrue(button.is_visible())
                pill = page.locator('#machinePill')
                identity = page.request.get(self.base + '/api/identity').json()
                self.assertEqual(pill.inner_text(), identity['name'])
                self.assertGreaterEqual(pill.bounding_box()['height'], 40)
                pill.click()
                self.assertTrue(dialog.is_visible())

    def test_reg_dashboard_health_independent_and_visibility_gated(self):
        with self.browser.new_context() as context:
            page = context.new_page()
            polls = []
            blocked = []
            origin = 'http://fixture-peer.invalid'
            page.route('**/api/machines', lambda route: route.fulfill(json={'machines': [
                {'id': 'slow', 'name': 'Slow peer', 'url': 'https://fixture-peer.invalid'},
                {'id': 'fast', 'name': 'Fast peer', 'url': origin},
            ]}))

            def health(route):
                polls.append(route.request.url)
                if route.request.url.endswith('slow'):
                    blocked.append(route)
                else:
                    route.fulfill(json={'machines': [{'state': 'online', 'data': {'cpu': {'percent': 0}}}]})

            page.route('**/api/machines/health?ids=*', health)
            page.goto(self.base)
            page.evaluate("Object.defineProperty(document, 'visibilityState', {configurable: true, value: 'hidden'})")
            page.locator('#dashboardOpenBtn').click()
            self.assertEqual(polls, [])
            page.evaluate("delete document.visibilityState; document.dispatchEvent(new Event('visibilitychange'))")
            fast = page.get_by_role('button', name='Fast peer', exact=False)
            fast.get_by_text('0%').wait_for()
            slow = page.get_by_role('button', name='Slow peer', exact=False)
            self.assertTrue(slow.get_by_text('Checking').is_visible())
            self.assertTrue(slow.get_by_text('Via A', exact=True).is_visible())
            self.assertTrue(fast.get_by_text('Direct', exact=True).is_visible())
            self.assertEqual(len(blocked), 1)
            page.get_by_role('button', name='Close', exact=True).click()
            page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
            self.assertEqual(len(polls), 2)
            page.route(f'{origin}/', lambda route: route.fulfill(body='Peer fixture'))
            page.locator('#dashboardOpenBtn').click()
            for route in blocked:
                route.abort()
            page.unroute('**/api/machines/health?ids=*')
            fast.click()
            page.wait_for_url(f'{origin}/', timeout=5000)

    def test_reg_dashboard_pair_waits_for_approval(self):
        with self.browser.new_context(viewport={'width': 390, 'height': 844}) as context:
            page = context.new_page()
            machine = {'id': 'peer', 'name': 'Fixture peer', 'url': 'https://fixture-peer.invalid', 'paired': False}
            registry = []
            statuses = iter(('pending', 'paired'))
            calls = []

            def machines(route):
                action = route.request.url.split('/api/machines')[-1]
                if not action:
                    return route.fulfill(json={'machines': registry})
                if action.startswith('/health'):
                    return route.fulfill(json={'machines': []})
                calls.append((action, route.request.post_data_json))
                if action == '/add':
                    registry.append(machine)
                    return route.fulfill(json={'machine': machine})
                if action == '/pair/start':
                    return route.fulfill(json={'status': 'pending', 'remote_name': 'Fixture peer'})
                if action == '/update':
                    machine['name'] = route.request.post_data_json['name']
                    return route.fulfill(json={'ok': True, 'machine': machine})
                if action == '/remove':
                    registry.clear()
                    return route.fulfill(json={'ok': True})
                status = next(statuses)
                machine['paired'] = status == 'paired'
                route.fulfill(json={'status': status})

            page.route(lambda url: '/api/machines' in url, machines)
            page.goto(self.base)
            page.locator('#dashboardOpenBtn').click()
            page.get_by_role('button', name='Add machine', exact=True).click()
            page.get_by_label('Address').fill(machine['url'])
            page.get_by_label('Name', exact=True).fill(machine['name'])
            page.get_by_label('Pairing code').fill('123456')
            page.get_by_role('button', name='Request pairing').click()
            page.get_by_text('Waiting for approval on Fixture peer', exact=False).wait_for()
            self.assertEqual(calls[-1], ('/pair/start', {'id': 'peer', 'code': '123456'}))
            check = page.get_by_role('button', name='Check approval')
            check.click()
            page.get_by_text('Still waiting for approval', exact=False).wait_for()
            check.click()
            page.get_by_text('Machine paired.', exact=True).wait_for()
            page.get_by_role('button', name='Fixture peer', exact=False).wait_for()
            page.get_by_text('Registered machines', exact=True).click()
            row = page.get_by_role('listitem').filter(has_text='Fixture peer (Paired)')
            page.once('dialog', lambda dialog: dialog.accept('Renamed peer'))
            row.get_by_role('button', name='Rename').click()
            page.get_by_text('Renamed peer (Paired)', exact=True).wait_for()
            self.assertIn(('/update', {'id': 'peer', 'name': 'Renamed peer'}), calls)
            page.once('dialog', lambda dialog: dialog.accept())
            page.get_by_role('button', name='Revoke locally').click()
            page.get_by_text('No registered machines.', exact=True).wait_for()
            self.assertEqual(calls[-1], ('/remove', {'id': 'peer'}))

    def test_reg_dashboard_auto_opens_via_a_at_top_level(self):
        with self.browser.new_context(service_workers='block') as context:
            page = context.new_page()
            page.route('**/api/machines', lambda route: route.fulfill(json={'machines': [
                {'id': 'peer', 'name': 'Fixture peer', 'url': 'https://fixture-peer.invalid', 'paired': True},
            ]}))
            page.route('**/api/machines/health?ids=*', lambda route: route.fulfill(json={'machines': []}))
            context.route(self.base + '/m/peer/', lambda route: route.fulfill(body='Proxy fixture; no upstream request'))
            page.goto(self.base)
            page.locator('#dashboardOpenBtn').click()
            page.get_by_role('button', name='Fixture peer', exact=False).click()
            page.wait_for_url(self.base + '/m/peer/', timeout=5000)
            self.assertEqual(page.locator('body').inner_text(), 'Proxy fixture; no upstream request')
