"""Workspace + auto-route client contracts (relay spec 13.1 / 13.3).

REG-WORKSPACE-SWITCH, REG-AUTOROUTE-PRIORITY, REG-AUTOROUTE-HYSTERESIS,
REG-AUTOROUTE-SESSION, REG-AUTOROUTE-TERMINAL, REG-AUTOROUTE-SCOPE.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class WorkspaceAutoRouteContracts(unittest.TestCase):
    def test_workspace_module_wired_disjoint_from_pwa_and_views(self) -> None:
        views = (ROOT / "lantern" / "views.py").read_text(encoding="utf-8")
        js = (ROOT / "static" / "gallery_workspace.js").read_text(encoding="utf-8")
        css = (ROOT / "static" / "gallery_workspace.css").read_text(encoding="utf-8")
        self.assertIn('asset_url("gallery_workspace.js")', views)
        self.assertIn('asset_url("gallery_workspace.css")', views)
        self.assertLess(views.index('src="{gallery_workspace_js}"'),
                        views.index('src="{gallery_app_js}"'))
        for marker in (
            "window.LanternWorkspace", "WorkspaceStore", "AutoRouteEngine",
            "probeRoute", "'G6', 'G8', 'A5', 'FJP'", "lantern:workspaces:v1",
            "ROUTES = ['lan', 'tailscale', 'relay']",
            "terminal-active-deferred", "fingerprint-mismatch",
            "/api/identity", "workspaceBtn", "workspacePanel",
            "lantern:workspace-switch", "lantern:route-change",
        ):
            self.assertIn(marker, js)
        self.assertIn(".workspace-badge", css)
        self.assertIn("@media (max-width:900px)", css)
        # Client route choice must never claim privilege (spec 13.3 scope).
        self.assertIn("Route never changes privilege", js)
        self.assertNotIn("security-admin", js)

    def test_store_and_engine_in_node(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available")
        script = r"""
const assert = require('assert');
const api = require(process.env.LANTERN_ROOT + '/static/gallery_workspace.js');
const { WorkspaceStore, AutoRouteEngine, probeRoute } = api;

// REG-WORKSPACE-SWITCH: defaults, add/rename/remove, per-workspace UI state.
const mem = new Map();
const storage = { getItem: k => mem.has(k) ? mem.get(k) : null,
                  setItem: (k, v) => mem.set(k, String(v)) };
const store = new WorkspaceStore({ storage });
assert.deepStrictEqual(store.list().map(w => w.name), ['G6', 'G8', 'A5', 'FJP']);
store.setRoute('g6', 'lan', 'http://10.0.0.6:9999/');
store.setRoute('g6', 'relay', 'https://lantern.hcu-lab.me');
store.setPaired('g6', true, { deviceId: 'dev-g6', fingerprint: 'fp-g6' });
let switched = store.switchTo('g8', { path: '/docs/', query: 'relay', scrollY: 42 });
assert.strictEqual(switched.from, 'g6');
assert.strictEqual(store.get('g6').ui.query, 'relay');
assert.strictEqual(store.get('g8').paired, false);
switched = store.switchTo('g6', { path: '/other/', query: 'x', scrollY: 7 });
assert.strictEqual(switched.ui.path, '/docs/');
assert.strictEqual(switched.ui.scrollY, 42);
const added = store.add('Lab PC');
assert.ok(added && store.rename(added.id, 'Lab'));
assert.strictEqual(store.remove(added.id), true);
assert.strictEqual(store.remove('g6'), true);
assert.notStrictEqual(store.activeId, 'g6');
// Reload keeps workspaces + active; corrupt storage is preserved read-only.
const reloaded = new WorkspaceStore({ storage });
assert.ok(reloaded.list().some(w => w.name === 'G8'));
mem.set('lantern:workspaces:v1', '{broken');
const corrupt = new WorkspaceStore({ storage });
assert.strictEqual(corrupt.readOnly, true);
assert.strictEqual(mem.get('lantern:workspaces:v1'), '{broken');

// REG-AUTOROUTE-PRIORITY: LAN > Tailscale > relay.
let clock = 100000;
const engine = new AutoRouteEngine({ stableNeeded: 2, failNeeded: 2, cooldownMs: 1000, now: () => clock });
let d = engine.observe({ lan: true, tailscale: true, relay: true });
assert.strictEqual(d.route, 'lan');
d = engine.observe({ lan: false, tailscale: true, relay: true });
assert.strictEqual(d.route, 'lan'); // fail threshold not met yet
d = engine.observe({ lan: false, tailscale: true, relay: true });
assert.strictEqual(d.route, 'tailscale');
assert.strictEqual(d.changed, true);
d = engine.observe({ lan: false, tailscale: false, relay: true });
d = engine.observe({ lan: false, tailscale: false, relay: true });
assert.strictEqual(d.route, 'relay');

// REG-AUTOROUTE-HYSTERESIS: flapping LAN must not bounce the route;
// stable LAN + cooldown upgrades once; manual override wins and returns.
d = engine.observe({ lan: true, tailscale: false, relay: true });
assert.strictEqual(d.route, 'relay'); // not stable yet
d = engine.observe({ lan: false, tailscale: false, relay: true });
d = engine.observe({ lan: true, tailscale: false, relay: true });
assert.strictEqual(d.route, 'relay');
clock += 2000;
d = engine.observe({ lan: true, tailscale: false, relay: true });
assert.strictEqual(d.route, 'lan');
engine.setOverride('relay');
d = engine.observe({ lan: true, tailscale: true, relay: true });
assert.strictEqual(d.route, 'relay');
engine.setOverride('auto');
engine.observe({ lan: true, tailscale: true, relay: true });
clock += 2000;
d = engine.observe({ lan: true, tailscale: true, relay: true });
assert.strictEqual(d.route, 'lan');

// REG-AUTOROUTE-TERMINAL: never cut a live terminal; dead route is reported.
const term = new AutoRouteEngine({ stableNeeded: 1, failNeeded: 1, cooldownMs: 0 });
term.observe({ lan: false, tailscale: false, relay: true });
d = term.observe({ lan: true, tailscale: false, relay: true }, { terminalActive: true });
assert.strictEqual(d.route, 'relay');
assert.strictEqual(d.deferred, true);
assert.strictEqual(d.pendingRoute, 'lan');
d = term.observe({ lan: true, tailscale: false, relay: false }, { terminalActive: true });
assert.strictEqual(d.route, 'relay');
assert.strictEqual(d.dead, true);
d = term.observe({ lan: true, tailscale: false, relay: false }, { terminalActive: false });
assert.strictEqual(d.route, 'lan');

// probeRoute: identity fingerprint gate + /api/info fallback.
(async () => {
  const okFetch = async url => ({ ok: true, status: 200,
    json: async () => url.endsWith('/api/identity') ? { fingerprint: 'fp-g6', device_id: 'dev-g6' } : {} });
  let probe = await probeRoute({ fetchFn: okFetch, baseUrl: 'http://10.0.0.6:9999', fingerprint: 'fp-g6' });
  assert.strictEqual(probe.ok, true);
  probe = await probeRoute({ fetchFn: okFetch, baseUrl: 'http://10.0.0.6:9999', fingerprint: 'fp-other' });
  assert.strictEqual(probe.ok, false);
  assert.strictEqual(probe.reason, 'fingerprint-mismatch');
  const fallback = async url => url.endsWith('/api/identity')
    ? { ok: false, status: 404, json: async () => ({}) }
    : { ok: true, status: 200, json: async () => ({ title: 'Lantern' }) };
  probe = await probeRoute({ fetchFn: fallback, baseUrl: 'http://10.0.0.6:9999' });
  assert.strictEqual(probe.ok, true);
  console.log('workspace-autoroute node ok');
})().catch(err => { console.error(err); process.exit(1); });
"""
        env = dict(os.environ, LANTERN_ROOT=str(ROOT))
        result = subprocess.run([node, "-e", script], capture_output=True, text=True,
                                env=env, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("workspace-autoroute node ok", result.stdout)


if __name__ == "__main__":
    unittest.main()
