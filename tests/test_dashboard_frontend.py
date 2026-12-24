"""REG-DASH-*: the Dashboard, the tray popover and the machine chip in a real browser.

Every /api/machines* answer is mocked; the Lantern process itself is isolated.
"""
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


def gpu(index, name, vram_used, vram_total, percent=40, temp=60):
    return {'index': index, 'name': name, 'percent': percent, 'vramUsedGb': vram_used,
            'vramTotalGb': vram_total, 'vramPercent': vram_used / vram_total * 100, 'tempC': temp}


FOUR_GPUS = [gpu(i, f'RTX {i}', 10 + i, 24) for i in range(4)]
HEALTH = {
    'name': 'Hub', 'cpu': {'percent': 18, 'cores': 8}, 'ram': {'percent': 59, 'usedGb': 18.6, 'totalGb': 31.6},
    'disk': {'percent': 91, 'usedGb': 900, 'totalGb': 1000}, 'gpus': [],
}


def online(mid, **data):
    return {'id': mid, 'state': 'online', 'access': 'trusted', 'data': {**HEALTH, **data}}


class FakeHub:
    """Answers /api/machines* the way the hub does; records every POST."""

    def __init__(self, machines, health=None, connect=None):
        self.machines = machines
        self.health = health or {}
        self.connect = connect or (lambda body: {'status': 'added', 'machine': {}})
        self.finish = lambda body: {'status': 'pending'}
        self.calls = []

    def __call__(self, route):
        url = route.request.url
        path = url.split('/api/machines', 1)[1].split('?')[0]
        if path == '/self':
            return route.fulfill(json=HEALTH)
        if path == '/health':
            mid = url.split('ids=')[1]
            return route.fulfill(json={'machines': [self.health.get(mid) or online(mid)]})
        if path == '':
            return route.fulfill(json={'machines': [dict(m) for m in self.machines]})
        body = route.request.post_data_json
        self.calls.append((path, body))
        if path == '/update':
            next(m for m in self.machines if m['id'] == body['id'])['name'] = body['name']
            return route.fulfill(json={'ok': True})
        if path == '/remove':
            self.machines[:] = [m for m in self.machines if m['id'] != body['id']]
            return route.fulfill(json={'ok': True})
        result = (self.connect if path == '/connect' else self.finish)(body)
        if isinstance(result, tuple):
            return route.fulfill(status=result[0], json=result[1])
        route.fulfill(json=result)


def peer(mid='peer', name='Peer', url='http://fixture-peer.invalid'):
    return {'id': mid, 'name': name, 'url': url, 'paired': True}


@unittest.skipUnless(os.environ.get('LANTERN_E2E') == '1', 'set LANTERN_E2E=1')
class DashboardBrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ClickControlsRegE2E.setUpClass.__func__(cls)
        cls.addClassCleanup(fixtures.ClickControlsRegE2E.tearDownClass.__func__, cls)

    def new_page(self, hub, width=1280, height=844):
        context = self.browser.new_context(viewport={'width': width, 'height': height}, service_workers='block')
        self.addCleanup(context.close)
        page = context.new_page()
        page.dialogs = []
        page.on('dialog', lambda d: (page.dialogs.append(d.type), d.dismiss()))
        page.route(lambda url: '/api/machines' in url, hub)
        page.goto(self.base + '/')
        return page

    def open_dashboard(self, hub, width=1280, height=844):
        page = self.new_page(hub, width, height)
        page.evaluate('window.LanternDashboard.open()')
        return page

    def card(self, page, name):
        return page.locator('.mc').filter(has_text=name)

    def test_reg_dashboard_cards_and_screens(self):
        hub = FakeHub([peer('quad', 'Quad box'), peer('plain', 'Plain box'), peer('twin', 'Plain box', 'http://twin.invalid')])
        hub.health = {'quad': online('quad', gpus=FOUR_GPUS)}
        for width in (1600, 900, 390):
            with self.subTest(width=width):
                page = self.open_dashboard(hub, width)
                self.card(page, 'Quad box').locator('.mc-gpu').first.wait_for()
                self.assertEqual(self.card(page, 'Quad box').locator('.mc-gpu').count(), 4)
                self.assertEqual(self.card(page, 'Plain box').first.locator('.mc-gpu').count(), 0)
                self.assertIn('twin.invalid', page.locator('.mc').nth(3).inner_text())
                self.assertTrue(page.evaluate('document.getElementById("dashboardScreen").scrollWidth <= innerWidth'))
                if directory := evidence_directory():
                    page.screenshot(path=str(directory / f'dashboard-{width}.png'))

    def test_reg_dashboard_every_gpu_with_vram_is_shown(self):
        hub = FakeHub([peer('quad', 'Quad box')])
        hub.health = {'quad': online('quad', gpus=FOUR_GPUS, tempC=None)}
        page = self.open_dashboard(hub)
        card = self.card(page, 'Quad box')
        card.locator('.mc-gpu').first.wait_for()
        text = card.inner_text()
        for index in range(4):
            self.assertIn(f'GPU {index}', text)
            self.assertIn(f'{10 + index}.0 / 24.0 GB', text)
        self.assertIn('18.6 / 31.6 GB', text)
        self.assertNotIn('\u2014', text)
        self.assertNotIn('Route', page.locator('#dashboardScreen').inner_text())
        local = page.locator('.mc.is-local')
        local.locator('.mc-bar').first.wait_for()
        self.assertEqual(local.locator('.mc-gpu').count(), 0)
        self.assertEqual(local.locator('.mc-tag').inner_text(), 'This machine')
        self.assertEqual(local.locator('.mc-bar i.bad').count(), 1)  # disk 91%

    def test_reg_dashboard_opening_stays_on_origin(self):
        hub = FakeHub([peer('peer', 'Peer'), peer('locked', 'Locked', 'http://locked.invalid')])
        hub.health = {'locked': {'id': 'locked', 'state': 'auth', 'access': 'none', 'data': {}}}
        page = self.open_dashboard(hub)
        page.context.route(self.base + '/m/peer/', lambda route: route.fulfill(body='proxied'))
        self.card(page, 'Locked').locator('.mc-code').wait_for()
        self.card(page, 'Locked').locator('.mc-open').click()
        self.assertIn('pairing code', self.card(page, 'Locked').locator('.mc-code').inner_text())
        self.assertEqual(page.url, self.base + '/')
        self.card(page, 'Peer').locator('.mc-open').click()
        page.wait_for_url(self.base + '/m/peer/', timeout=5000)

    def test_reg_dashboard_add_form_shows_code_field_up_front(self):
        # Owner 2026-12-19: "pair không có chỗ điền mã" - the code box must be visible before the first Add press.
        for width in (1600, 900, 390):
            with self.subTest(width=width):
                page = self.open_dashboard(FakeHub([]), width)
                page.get_by_role('button', name='Add machine').click()
                field = page.locator('#dashboardAddForm').get_by_label('Pairing code')
                field.wait_for(state='visible', timeout=3000)
                self.assertTrue(field.is_visible())
                self.assertFalse(page.locator('#dashboardAddForm [data-cancel]').is_visible())  # idle: no Cancel
                if directory := evidence_directory():
                    page.locator('#dashboardAdd').screenshot(path=str(directory / f'add-machine-{width}.png'))

    def test_reg_dashboard_wrong_code_adds_nothing(self):
        hub = FakeHub([], connect=lambda body: (400, {'error': 'Pairing code was not accepted'})
                      if body.get('code') else {'status': 'code_required', 'remote_name': 'Remote'})
        page = self.open_dashboard(hub)
        page.get_by_role('button', name='Add machine').click()
        page.get_by_label('Address').fill('100.1.2.3:9999')
        page.get_by_role('button', name='Add', exact=True).click()
        page.locator('#dashboardAdd .cs-status').get_by_text('Dashboard > Access > Create pairing code').wait_for()
        page.locator('#dashboardAddForm').get_by_label('Pairing code').fill('WRONG')
        page.get_by_role('button', name='Add', exact=True).click()
        page.locator('#dashboardAdd .cs-status').get_by_text('Pairing code was not accepted').wait_for()
        # Owner 2026-12-24: the typed address goes to the server as typed; the
        # server picks the scheme (https for a public name like lantern.hcu-lab.me).
        self.assertEqual(hub.calls[0], ('/connect', {'url': '100.1.2.3:9999'}))
        self.assertEqual(hub.calls[1], ('/connect', {'url': '100.1.2.3:9999', 'code': 'WRONG'}))
        self.assertEqual(hub.machines, [])
        self.assertEqual(page.locator('.mc').count(), 1)

    def test_reg_dashboard_trusted_add_and_pending_approval(self):
        hub = FakeHub([])
        page = self.open_dashboard(hub)
        page.get_by_role('button', name='Add machine').click()
        page.get_by_label('Address').fill('http://100.1.2.3:9999')
        page.get_by_label('Name (optional)').fill('Lab')
        page.get_by_role('button', name='Add', exact=True).click()
        page.get_by_text('joined through the trusted network', exact=False).wait_for()
        self.assertEqual(hub.calls[-1], ('/connect', {'url': 'http://100.1.2.3:9999', 'name': 'Lab'}))
        answers = iter([{'status': 'pending'}, {'status': 'paired'}])
        hub.connect = lambda body: {'status': 'pending', 'pairing_id': 'p1', 'remote_name': 'Remote', 'fingerprint': 'ab:cd'}
        hub.finish = lambda body: next(answers)
        page.get_by_label('Address').fill('100.1.2.4')
        page.get_by_role('button', name='Add', exact=True).click()
        page.get_by_text('Waiting for approval on Remote').wait_for()
        self.assertTrue(page.get_by_role('button', name='Cancel').is_visible())
        self.assertEqual(page.get_by_role('button', name='Check approval').count(), 0)
        page.get_by_text('Paired and added.').wait_for(timeout=9000)
        self.assertEqual([c for c in hub.calls if c[0] == '/connect/finish'][0][1], {'pairing_id': 'p1'})

    def test_reg_dashboard_rename_and_remove_survive_a_poll(self):
        hub = FakeHub([peer('peer', 'Peer')])
        page = self.open_dashboard(hub)
        card = self.card(page, 'Peer')
        card.locator('.mc-open').wait_for()
        card.get_by_role('button', name='Machine actions').click()
        card.get_by_role('button', name='Rename').click()
        field = card.get_by_label('Machine name')
        field.fill('Half typed')
        if directory := evidence_directory():
            page.screenshot(path=str(directory / 'rename.png'))
        for _ in range(2):  # a poll re-render must not touch the open editor
            with page.expect_request('**/api/machines/health?ids=peer'):
                page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        self.assertEqual(field.input_value(), 'Half typed')
        self.assertTrue(field.is_visible())
        field.fill('Renamed')
        card.get_by_role('button', name='Save').click()
        self.card(page, 'Renamed').locator('.mc-name').wait_for()
        self.assertIn(('/update', {'id': 'peer', 'name': 'Renamed'}), hub.calls)
        card = self.card(page, 'Renamed')
        card.get_by_role('button', name='Remove').click()
        self.assertEqual(hub.machines[0]['id'], 'peer')  # the first click only arms
        card.get_by_role('button', name='Confirm remove').click()
        self.card(page, 'Renamed').wait_for(state='detached')
        self.assertEqual(hub.calls[-1], ('/remove', {'id': 'peer'}))
        self.assertEqual(page.dialogs, [])

    def test_reg_tray_popover_opens_from_the_pill(self):
        hub = FakeHub([peer('quad', 'Quad box')])
        hub.health = {'quad': online('quad', gpus=FOUR_GPUS)}
        for width in (1280, 390):
            with self.subTest(width=width):
                page = self.new_page(hub, width)
                page.context.route(self.base + '/m/quad/', lambda route: route.fulfill(body='proxied'))
                pill = page.locator('#sysTelemetryPill')
                pill.click()
                popover = page.locator('#trayPopover')
                popover.get_by_text('GPU3', exact=False).wait_for()
                box, bar = popover.bounding_box(), page.locator('#statusBar').bounding_box()
                self.assertLessEqual(box['y'] + box['height'], bar['y'] + 1)
                self.assertGreaterEqual(box['x'], 0)
                self.assertLessEqual(box['x'] + box['width'], width)
                self.assertEqual(popover.locator('.tray-row').count(), 2)
                if directory := evidence_directory():
                    page.screenshot(path=str(directory / f'tray-{width}.png'))
                page.keyboard.press('Escape')
                self.assertEqual(popover.count(), 0)
                pill.click()
                page.mouse.click(5, 100)
                self.assertEqual(popover.count(), 0)
                pill.click()
                popover.get_by_text('Quad box').click()
                page.wait_for_url(self.base + '/m/quad/', timeout=5000)

    def test_reg_dashboard_opens_with_the_last_answers_after_a_page_change(self):
        """Owner 2026-12-19: opening the dashboard must not look like it loads again."""
        hub = FakeHub([peer('quad', 'Quad box')], health={'quad': online('quad', gpus=FOUR_GPUS)})
        page = self.open_dashboard(hub)
        self.card(page, 'Quad box').locator('.mc-gpu').first.wait_for()
        page.unroute_all()
        held = []
        page.route(lambda url: '/api/machines' in url, held.append)  # the network never answers
        page.goto(self.base + '/')
        page.evaluate('window.LanternDashboard.open()')
        card = self.card(page, 'Quad box')
        self.assertEqual(card.count(), 1)
        self.assertEqual(card.locator('.mc-gpu').count(), 4)
        self.assertNotIn('Checking', page.locator('.dashboard-tiles').inner_text())
        page.wait_for_timeout(300)
        self.assertTrue(held, 'the answers are still refreshed')

    def test_reg_dashboard_reopening_keeps_the_same_cards(self):
        hub = FakeHub([peer('quad', 'Quad box')], health={'quad': online('quad', gpus=FOUR_GPUS)})
        page = self.new_page(hub)
        page.locator('#sysTelemetryPill').click()
        page.locator('#trayPopover').get_by_text('GPU3', exact=False).wait_for()
        page.locator('.tray-all').click()
        self.assertEqual(self.card(page, 'Quad box').locator('.mc-gpu').count(), 4)
        page.evaluate("document.querySelectorAll('.mc').forEach(el => { el.dataset.kept = '1'; })")
        page.get_by_role('button', name='Close', exact=True).click()
        page.evaluate('window.LanternDashboard.open()')
        self.assertEqual(page.locator('.mc[data-kept="1"]').count(), 2)

    def test_reg_machine_chip_inside_a_proxied_page(self):
        for width in (1280, 390):
            with self.subTest(width=width):
                context = self.browser.new_context(viewport={'width': width, 'height': 844}, service_workers='block')
                self.addCleanup(context.close)
                page = context.new_page()
                context.add_init_script("window.__LANTERN_PROXY_BASE = '/m/peer'")
                page.route('**/api/health', lambda route: route.fulfill(json={'name': 'Remote box'}))
                page.route('**/api/machines/self', lambda route: route.fulfill(json=HEALTH))
                page.goto(self.base + '/')
                chip = page.locator('#machineChip')
                chip.get_by_text('Remote box').wait_for()
                back = chip.get_by_role('button', name='Back to Hub')
                back.wait_for()
                if directory := evidence_directory():
                    page.screenshot(path=str(directory / f'chip-{width}.png'))
                back.click()
                page.wait_for_url(self.base + '/')

    def test_REG_DASH_LAYOUT_short_card_fills_space_beside_tall_card(self):
        # Owner report (2026-12-20): a short card was pushed to a new row below a tall
        # card while the space beside the tall card stayed empty.
        hub = FakeHub([peer('tall', 'Tall box'), peer('s1', 'Short one'), peer('s2', 'Short two'), peer('s3', 'Short three')])
        hub.health = {'tall': online('tall', gpus=FOUR_GPUS)}
        for width in (1280, 900, 390):
            with self.subTest(width=width):
                page = self.open_dashboard(hub, width)
                self.card(page, 'Tall box').locator('.mc-gpu').first.wait_for()
                self.card(page, 'Short three').first.wait_for()
                cards = page.locator('.dashboard-tiles > .mc')
                boxes = [cards.nth(i).bounding_box() for i in range(cards.count())]
                for i, a in enumerate(boxes):
                    for b in boxes[i + 1:]:
                        overlap_x = min(a['x'] + a['width'], b['x'] + b['width']) - max(a['x'], b['x'])
                        overlap_y = min(a['y'] + a['height'], b['y'] + b['height']) - max(a['y'], b['y'])
                        self.assertFalse(overlap_x > 1 and overlap_y > 1, 'two machine cards overlap')
                # Masonry rule: cards in DOM order, each placed at the bottom of the shortest column.
                container = page.locator('.dashboard-tiles').bounding_box()
                cols = int((container['width'] + 14) // (300 + 14))
                col_w = (container['width'] - 14 * (cols - 1)) / cols
                heights = [0.0] * cols
                for box in boxes:
                    col = round((box['x'] - container['x']) / (col_w + 14))
                    self.assertTrue(0 <= col < cols, 'card outside the column grid')
                    top = box['y'] - container['y']
                    self.assertLessEqual(abs(top - heights[col]), 1.5, 'card not stacked on its own column')
                    self.assertLessEqual(heights[col], min(heights) + 1.5, 'a shorter column was free')
                    heights[col] = top + box['height'] + 14
                tall = self.card(page, 'Tall box').bounding_box()
                short = self.card(page, 'Short three').bounding_box()
                if width == 1280:
                    self.assertLess(short['y'], tall['y'] + tall['height'],
                                    'the short card must fill the space beside the tall card, not start a new row')
                if width == 390:
                    self.assertAlmostEqual(short['x'], tall['x'], delta=1, msg='phone: one column')
                if directory := evidence_directory():
                    page.screenshot(path=str(directory / f'dashboard-layout-{width}.png'))
