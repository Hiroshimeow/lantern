"""REG-DASHBOARD-OPEN: real Explorer clicks in an isolated Lantern process."""
import os
import subprocess
from pathlib import Path
import unittest

from tests import test_click_controls_reg_e2e as fixtures


def evidence_directory():
    directory = os.environ.get('LANTERN_DASHBOARD_EVIDENCE')
    if not directory:
        return None
    path = Path(directory).resolve()
    checkout = Path(__file__).resolve().parent.parent
    worktrees = subprocess.check_output(
        ['git', '-C', str(checkout), 'worktree', 'list', '--porcelain'], text=True
    )
    roots = [Path(line[9:]).resolve() for line in worktrees.splitlines() if line.startswith('worktree ')]
    if any(path.is_relative_to(root) for root in roots):
        raise ValueError('LANTERN_DASHBOARD_EVIDENCE must be outside the checkout')
    path.mkdir(parents=True, exist_ok=True)
    return path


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
                if directory := evidence_directory():
                    page.screenshot(path=str(directory / f'dashboard-{width}.png'))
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
            if directory := evidence_directory():
                page.screenshot(path=str(directory / 'dashboard-add-390.png'))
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

    def test_reg_dashboard_route_selection_and_alignment(self):
        with self.browser.new_context(viewport={'width': 1600, 'height': 844}, service_workers='block') as context:
            page = context.new_page()
            machine = {'id': 'peer', 'name': 'Route peer', 'url': 'http://fixture-peer.invalid', 'paired': False, 'route': 'auto'}
            calls, blocked = [], []

            def machines(route):
                if route.request.url.endswith('/update'):
                    body = route.request.post_data_json
                    calls.append(body)
                    if body['route'] == 'direct':
                        return route.fulfill(status=500, json={'error': 'Could not save route'})
                    machine['route'] = body['route']
                    return route.fulfill(json={'ok': True, 'machine': machine})
                if '/health?' in route.request.url:
                    blocked.append(route)
                    return
                route.fulfill(json={'machines': [machine.copy()]})

            page.route(lambda url: '/api/machines' in url, machines)
            page.goto(self.base)
            page.locator('#dashboardOpenBtn').click()
            tile = page.get_by_role('button', name='Route peer', exact=False)
            tile.get_by_text('Direct', exact=True).wait_for()
            local = page.locator('.machine-tile').first
            self.assertTrue(local.locator('.machine-metrics').get_by_text('This machine', exact=True).is_visible())
            summary = page.get_by_text('Registered machines', exact=True)
            self.assertAlmostEqual(summary.bounding_box()['x'], local.bounding_box()['x'], delta=1)
            summary.click()
            row = page.get_by_role('listitem').filter(has_text='Route peer')
            select = row.get_by_label('Route')
            self.assertEqual(select.input_value(), 'auto')
            select.select_option('via_a')
            tile.get_by_text('Via A', exact=True).wait_for(timeout=3000)
            self.assertEqual(calls[-1], {'id': 'peer', 'route': 'via_a'})
            tile.click()
            page.get_by_text('Pair Route peer before opening it Via A.').wait_for()
            select.select_option('direct')
            page.get_by_text('Could not save route', exact=True).wait_for()
            self.assertEqual(select.input_value(), 'via_a')
            self.assertTrue(tile.get_by_text('Via A', exact=True).is_visible())
            select.select_option('auto')
            tile.get_by_text('Direct', exact=True).wait_for(timeout=3000)
            self.assertEqual(calls[-1], {'id': 'peer', 'route': 'auto'})
            for route in blocked:
                route.abort()

    def test_route_pending_survives_registry_rebuild(self):
        for succeeds in (True, False):
            with self.subTest(succeeds=succeeds), self.browser.new_context() as context:
                page = context.new_page()
                machine = {'id': 'peer', 'name': 'Peer', 'url': 'https://fixture-peer.invalid', 'paired': True, 'route': 'auto'}
                pending = []

                def machines(route):
                    if route.request.url.endswith('/update'):
                        pending.append(route)
                    elif '/health?' in route.request.url:
                        route.fulfill(json={'machines': [{'state': 'online', 'data': {}}]})
                    else:
                        route.fulfill(json={'machines': [machine.copy()]})

                page.route(lambda url: '/api/machines' in url, machines)
                page.goto(self.base)
                page.locator('#dashboardOpenBtn').click()
                page.get_by_role('button', name='Peer', exact=False).get_by_text('Online').wait_for()
                page.get_by_text('Registered machines', exact=True).click()
                with page.expect_request('**/api/machines/update'):
                    page.get_by_label('Route', exact=True).select_option('direct')
                for _ in range(100):
                    if pending:
                        break
                    page.wait_for_timeout(20)
                self.assertEqual(len(pending), 1)
                machine['name'] = 'Renamed peer'
                page.get_by_role('button', name='Close', exact=True).click()
                page.locator('#dashboardOpenBtn').click()
                row = page.get_by_role('listitem').filter(has_text='Renamed peer')
                row.wait_for()
                select = row.get_by_label('Route')
                self.assertEqual(select.input_value(), 'direct')
                self.assertTrue(select.is_disabled())
                if succeeds:
                    machine['route'] = 'direct'
                    pending[0].fulfill(json={'ok': True, 'machine': machine.copy()})
                    page.get_by_text('Route saved.', exact=True).wait_for()
                    self.assertEqual(select.input_value(), 'direct')
                else:
                    pending[0].fulfill(status=500, json={'error': 'Save failed'})
                    page.get_by_text('Save failed', exact=True).wait_for()
                    self.assertEqual(select.input_value(), 'auto')
                self.assertTrue(select.is_enabled())

    def test_registry_repaint_precedes_delayed_health(self):
        with self.browser.new_context(service_workers='block') as context:
            page = context.new_page()
            machine = {'id': 'peer', 'name': 'Peer', 'url': 'https://fixture-peer.invalid', 'paired': True, 'route': 'auto'}
            health = []

            def machines(route):
                if '/health?' in route.request.url:
                    health.append(route)
                    if len(health) == 1:
                        route.fulfill(json={'machines': [{'state': 'online', 'data': {'cpu': {'percent': 42}}}]})
                else:
                    route.fulfill(json={'machines': [machine.copy()]})

            page.route(lambda url: '/api/machines' in url, machines)
            context.route('https://fixture-peer.invalid/', lambda route: route.fulfill(body='Direct fixture'))
            page.goto(self.base)
            page.locator('#dashboardOpenBtn').click()
            tile = page.get_by_role('button', name='Peer', exact=False)
            tile.get_by_text('42%').wait_for()
            machine['route'] = 'direct'
            page.get_by_role('button', name='Close', exact=True).click()
            with page.expect_request('**/api/machines/health?ids=peer'):
                page.locator('#dashboardOpenBtn').click()
            tile.get_by_text('Direct', exact=True).wait_for(timeout=3000)
            self.assertTrue(tile.get_by_text('42%').is_visible())
            machine['url'] = 'https://updated-peer.invalid'
            context.route(machine['url'] + '/', lambda route: route.fulfill(body='Updated fixture'))
            page.get_by_role('button', name='Close', exact=True).click()
            with page.expect_request('**/api/machines/health?ids=peer'):
                page.locator('#dashboardOpenBtn').click()
            tile.get_by_text('Checking', exact=True).wait_for(timeout=3000)
            self.assertFalse(tile.get_by_text('42%').is_visible())
            tile.click()
            page.wait_for_url('https://updated-peer.invalid/', timeout=5000)

    def test_reg_dashboard_explicit_routes_navigate(self):
        for route_value, expected in (('direct', 'https://fixture-peer.invalid/'), ('via_a', self.base + '/m/peer/')):
            with self.subTest(route=route_value), self.browser.new_context(service_workers='block') as context:
                page = context.new_page()
                page.route('**/api/machines', lambda route: route.fulfill(json={'machines': [
                    {'id': 'peer', 'name': 'Route peer', 'url': 'https://fixture-peer.invalid', 'paired': True, 'route': route_value},
                ]}))
                page.route('**/api/machines/health?ids=*', lambda route: route.fulfill(json={'machines': []}))
                context.route(expected, lambda route: route.fulfill(body='Route fixture'))
                page.goto(self.base)
                page.locator('#dashboardOpenBtn').click()
                tile = page.get_by_role('button', name='Route peer', exact=False)
                tile.get_by_text('Direct' if route_value == 'direct' else 'Via A', exact=True).wait_for()
                tile.click()
                page.wait_for_url(expected, timeout=5000)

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
