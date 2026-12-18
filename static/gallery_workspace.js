/* Lantern workspace switcher + auto-route client (relay spec 13.1 / 13.3).
 *
 * One workspace = one Lantern host (G6/G8/A5/FJP by default). Each keeps its
 * own known routes (LAN, Tailscale, relay), pairing flag, UI state and route
 * badge. Auto-route priority is fixed LAN > Tailscale > relay, with
 * hysteresis (stable health checks before upgrade, fail threshold before
 * downgrade, cooldown after every switch) and a hard rule: never switch
 * route mid terminal/bot session. Route choice never changes privilege:
 * LAN is not admin, only a real localhost/Tailscale connection is (host
 * enforces scope, spec 4A); this client only picks the road.
 */
(() => {
  'use strict';

  const VERSION = 1;
  const STORAGE_KEY = 'lantern:workspaces:v1';
  const ROUTES = ['lan', 'tailscale', 'relay'];
  const ROUTE_LABELS = { lan: 'LAN', tailscale: 'Tailscale', relay: 'Relay' };
  const MAX_WORKSPACES = 32;
  const DEFAULT_WORKSPACES = ['G6', 'G8', 'A5', 'FJP'].map(name => ({
    id: name.toLowerCase(), name, deviceId: '', fingerprint: '', paired: false,
    routes: { lan: '', tailscale: '', relay: '' }, override: 'auto', ui: {},
  }));

  function cleanText(value, max = 120) {
    return typeof value === 'string' ? value.trim().slice(0, max) : '';
  }
  function cleanBaseUrl(value) {
    const raw = cleanText(value, 512);
    if (!raw) return '';
    try {
      const url = new URL(raw);
      if (!['http:', 'https:'].includes(url.protocol)) return '';
      url.hash = ''; url.search = '';
      return url.href.replace(/\/+$/, '');
    } catch (_) { return ''; }
  }
  function slugId(name, taken) {
    const base = cleanText(name, 64).toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'workspace';
    let id = base, n = 2;
    while (taken.has(id)) id = `${base}-${n++}`;
    return id;
  }
  function normalizeUi(ui) {
    if (!ui || typeof ui !== 'object') return {};
    return {
      path: cleanText(ui.path, 2048), search: cleanText(ui.search, 512),
      hash: cleanText(ui.hash, 512), query: cleanText(ui.query, 512),
      scrollY: Number.isFinite(ui.scrollY) ? Math.max(0, ui.scrollY) : 0,
    };
  }
  function normalizeWorkspace(record, taken) {
    if (!record || typeof record !== 'object') return null;
    const name = cleanText(record.name, 64);
    if (!name) return null;
    let id = cleanText(record.id, 64).toLowerCase().replace(/[^a-z0-9-]/g, '');
    if (!id || taken.has(id)) id = slugId(name, taken);
    taken.add(id);
    const routes = {};
    for (const route of ROUTES) routes[route] = cleanBaseUrl(record.routes?.[route]);
    return {
      id, name,
      deviceId: cleanText(record.deviceId, 256),
      fingerprint: cleanText(record.fingerprint, 256),
      paired: record.paired === true,
      routes,
      override: ROUTES.includes(record.override) ? record.override : 'auto',
      ui: normalizeUi(record.ui),
    };
  }

  class WorkspaceStore {
    constructor({ storage, storageKey = STORAGE_KEY } = {}) {
      this.storage = storage;
      this.storageKey = storageKey;
      this.readOnly = false;
      this.warning = '';
      this.workspaces = [];
      this.activeId = '';
      try {
        const raw = this.storage?.getItem(this.storageKey);
        if (raw === null || raw === undefined) {
          const taken = new Set();
          this.workspaces = DEFAULT_WORKSPACES.map(w => normalizeWorkspace(w, taken)).filter(Boolean);
          this.activeId = this.workspaces[0]?.id || '';
          this.persist();
        } else {
          const envelope = JSON.parse(raw);
          if (envelope?.version !== VERSION || !Array.isArray(envelope.workspaces)) {
            this.warning = 'Workspace storage has an unsupported format; existing data was preserved.';
            this.readOnly = true;
            const taken = new Set();
            this.workspaces = DEFAULT_WORKSPACES.map(w => normalizeWorkspace(w, taken)).filter(Boolean);
          } else {
            const taken = new Set();
            this.workspaces = envelope.workspaces.slice(0, MAX_WORKSPACES)
              .map(w => normalizeWorkspace(w, taken)).filter(Boolean);
            if (!this.workspaces.length) {
              const fresh = new Set();
              this.workspaces = DEFAULT_WORKSPACES.map(w => normalizeWorkspace(w, fresh)).filter(Boolean);
            }
            this.activeId = this.workspaces.some(w => w.id === envelope.activeId)
              ? envelope.activeId : this.workspaces[0].id;
          }
          if (!this.activeId) this.activeId = this.workspaces[0]?.id || '';
        }
      } catch (_) {
        this.warning = 'Workspace storage unavailable or corrupted; existing data was preserved.';
        this.readOnly = true;
        const taken = new Set();
        this.workspaces = DEFAULT_WORKSPACES.map(w => normalizeWorkspace(w, taken)).filter(Boolean);
        this.activeId = this.workspaces[0]?.id || '';
      }
    }
    persist() {
      if (this.readOnly) return false;
      try {
        this.storage?.setItem(this.storageKey, JSON.stringify({
          version: VERSION, activeId: this.activeId, workspaces: this.workspaces,
        }));
        return true;
      } catch (_) { return false; }
    }
    list() { return this.workspaces.map(w => ({ ...w, routes: { ...w.routes }, ui: { ...w.ui } })); }
    get(id) { return this.workspaces.find(w => w.id === id) || null; }
    active() { return this.get(this.activeId); }
    add(name, patch = {}) {
      if (this.workspaces.length >= MAX_WORKSPACES) return null;
      const taken = new Set(this.workspaces.map(w => w.id));
      const ws = normalizeWorkspace({ ...patch, name }, taken);
      if (!ws) return null;
      this.workspaces.push(ws);
      this.persist();
      return ws;
    }
    rename(id, name) {
      const ws = this.get(id); const clean = cleanText(name, 64);
      if (!ws || !clean) return false;
      ws.name = clean; return this.persist();
    }
    remove(id) {
      if (this.workspaces.length <= 1) return false;
      const idx = this.workspaces.findIndex(w => w.id === id);
      if (idx < 0) return false;
      this.workspaces.splice(idx, 1);
      if (this.activeId === id) this.activeId = this.workspaces[0].id;
      return this.persist();
    }
    switchTo(id, uiSnapshot) {
      const from = this.active();
      const to = this.get(id);
      if (!to) return null;
      if (from && uiSnapshot) from.ui = normalizeUi(uiSnapshot);
      this.activeId = to.id;
      this.persist();
      return { from: from?.id || '', to: to.id, ui: { ...to.ui } };
    }
    setRoute(id, route, baseUrl) {
      const ws = this.get(id);
      if (!ws || !ROUTES.includes(route)) return false;
      ws.routes[route] = cleanBaseUrl(baseUrl);
      return this.persist();
    }
    setOverride(id, override) {
      const ws = this.get(id);
      if (!ws || !(override === 'auto' || ROUTES.includes(override))) return false;
      ws.override = override;
      return this.persist();
    }
    setPaired(id, paired, identity = {}) {
      const ws = this.get(id);
      if (!ws) return false;
      ws.paired = paired === true;
      if (identity.deviceId) ws.deviceId = cleanText(identity.deviceId, 256);
      if (identity.fingerprint) ws.fingerprint = cleanText(identity.fingerprint, 256);
      return this.persist();
    }
    saveUi(id, ui) {
      const ws = this.get(id);
      if (!ws) return false;
      ws.ui = normalizeUi(ui);
      return this.persist();
    }
  }

  /* Pure auto-route decision engine (spec 13.3 hysteresis). Feed it one
   * health result map per probe round; it decides, never navigates. */
  class AutoRouteEngine {
    constructor({ stableNeeded = 3, failNeeded = 2, cooldownMs = 15000, now = () => Date.now() } = {}) {
      this.stableNeeded = Math.max(1, stableNeeded);
      this.failNeeded = Math.max(1, failNeeded);
      this.cooldownMs = Math.max(0, cooldownMs);
      this.now = now;
      this.current = '';
      this.override = 'auto';
      this.stableCounts = { lan: 0, tailscale: 0, relay: 0 };
      this.failCounts = { lan: 0, tailscale: 0, relay: 0 };
      this.lastSwitchAt = 0;
      this.lastReason = 'init';
      this.pendingRoute = '';
    }
    setOverride(override) {
      this.override = ROUTES.includes(override) ? override : 'auto';
      this.lastReason = this.override === 'auto' ? 'override-auto' : `override-${this.override}`;
    }
    bestAvailable(results) {
      return ROUTES.find(route => results?.[route] === true) || '';
    }
    observe(results, { terminalActive = false } = {}) {
      for (const route of ROUTES) {
        if (results?.[route] === true) { this.stableCounts[route] += 1; this.failCounts[route] = 0; }
        else if (results?.[route] === false) { this.failCounts[route] += 1; this.stableCounts[route] = 0; }
      }
      const decide = (route, changed, reason, extra = {}) => {
        if (changed) { this.current = route; this.lastSwitchAt = this.now(); this.pendingRoute = ''; }
        this.lastReason = reason;
        return { route: this.current, changed, reason, pendingRoute: this.pendingRoute, ...extra };
      };
      const best = this.bestAvailable(results);
      // Manual override wins over Auto, but a dead override route is reported,
      // never silently replaced (user picked it for debug).
      if (this.override !== 'auto') {
        if (this.current !== this.override) {
          if (terminalActive && this.current) {
            this.pendingRoute = this.override;
            return decide(this.current, false, 'terminal-active-deferred', { deferred: true });
          }
          return decide(this.override, true, `manual-${this.override}`);
        }
        const dead = results?.[this.current] === false && this.failCounts[this.current] >= this.failNeeded;
        return decide(this.current, false, dead ? 'manual-route-dead' : 'manual-hold', { dead });
      }
      if (!this.current) {
        if (!best) return decide('', false, 'no-route-available', { dead: true });
        return decide(best, true, `initial-${best}`);
      }
      const currentDead = results?.[this.current] === false
        && this.failCounts[this.current] >= this.failNeeded;
      if (currentDead) {
        if (!best) return decide(this.current, false, 'current-route-dead', { dead: true });
        if (terminalActive) {
          // Spec: do not cut a live terminal; report clearly instead of
          // silently swallowing input on a new road.
          this.pendingRoute = best;
          return decide(this.current, false, 'terminal-active-route-dead', { deferred: true, dead: true });
        }
        return decide(best, true, `failover-${this.current}-to-${best}`);
      }
      if (best && ROUTES.indexOf(best) < ROUTES.indexOf(this.current)) {
        const stable = this.stableCounts[best] >= this.stableNeeded;
        const cooled = this.now() - this.lastSwitchAt >= this.cooldownMs;
        if (!stable) return decide(this.current, false, `waiting-stable-${best}`);
        if (!cooled) return decide(this.current, false, 'cooldown');
        if (terminalActive) {
          this.pendingRoute = best;
          return decide(this.current, false, 'terminal-active-deferred', { deferred: true });
        }
        return decide(best, true, `upgrade-${this.current}-to-${best}`);
      }
      return decide(this.current, false, 'hold');
    }
  }

  async function probeRoute({ fetchFn, baseUrl, fingerprint = '', timeoutMs = 800 } = {}) {
    const base = cleanBaseUrl(baseUrl);
    if (!base || typeof fetchFn !== 'function') return { ok: false, reason: 'no-route-url', latencyMs: 0 };
    const started = Date.now();
    const attempt = async path => {
      const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
      const timer = controller ? setTimeout(() => controller.abort(), timeoutMs) : null;
      try {
        const res = await fetchFn(base + path, {
          method: 'GET', credentials: 'include', cache: 'no-store',
          signal: controller?.signal,
        });
        let body = null;
        try { body = await res.json(); } catch (_) { body = null; }
        return { status: res.status, ok: res.ok, body };
      } finally { if (timer) clearTimeout(timer); }
    };
    try {
      let result = await attempt('/api/identity');
      if (result.status === 404) result = await attempt('/api/info');
      const latencyMs = Date.now() - started;
      if (!result.ok) return { ok: false, reason: `http-${result.status}`, latencyMs };
      const seen = cleanText(result.body?.fingerprint || result.body?.host_fingerprint || '', 256);
      if (fingerprint && seen && seen !== fingerprint) {
        return { ok: false, reason: 'fingerprint-mismatch', latencyMs, fingerprint: seen };
      }
      return {
        ok: true, reason: seen ? 'identity-ok' : 'health-ok-unverified',
        latencyMs, fingerprint: seen, deviceId: cleanText(result.body?.device_id || '', 256),
      };
    } catch (err) {
      return { ok: false, reason: err?.name === 'AbortError' ? 'timeout' : 'unreachable', latencyMs: Date.now() - started };
    }
  }

  function terminalActive(doc) {
    try {
      return Boolean(
        doc.querySelector('#termDrawer.show')
        || doc.querySelector('#lanternChatDrawer.open')
        || doc.querySelector('[data-terminal-active="true"]'),
      );
    } catch (_) { return false; }
  }

  const api = {
    VERSION, ROUTES, ROUTE_LABELS, DEFAULT_WORKSPACES,
    WorkspaceStore, AutoRouteEngine, probeRoute, terminalActive, cleanBaseUrl,
    store: null, engine: null,
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (typeof window === 'undefined' || typeof document === 'undefined') return;

  /* ---------------- browser UI ---------------- */
  const store = new WorkspaceStore({ storage: window.localStorage });
  const engine = new AutoRouteEngine({});
  api.store = store; api.engine = engine;
  const lastProbe = {};
  let panel = null, badgeEl = null, listEl = null, detailEl = null, timer = null;
  let noteEl = null, moreEl = null, moreBtn = null;

  function uiSnapshot() {
    const search = document.querySelector('#searchInput, input[type="search"]');
    return {
      path: (window.LanternBase ? window.LanternBase.pathname() : location.pathname), search: window.location.search,
      hash: window.location.hash, query: search?.value || '', scrollY: window.scrollY || 0,
    };
  }
  function routeBase(ws, route) { return ws?.routes?.[route] || ''; }
  function currentOriginBase() { return window.location.origin; }
  function navigateTo(ws, route, ui, { reload = false, unproxied = false } = {}) {
    const base = routeBase(ws, route);
    const path = (ui?.path || '/').startsWith('/') ? (ui?.path || '/') : '/';
    const suffix = path + (ui?.search || '') + (ui?.hash || '');
    if (reload || (base && base !== currentOriginBase())) {
      const url = base + suffix;
      window.location.assign(!unproxied && window.LanternBase ? window.LanternBase.url(url) : url);
      return true;
    }
    if (suffix !== (window.LanternBase ? window.LanternBase.pathname() : location.pathname) + window.location.search + window.location.hash) {
      window.history.pushState({}, '', suffix);
      window.dispatchEvent(new PopStateEvent('popstate'));
    }
    if (Number.isFinite(ui?.scrollY)) window.scrollTo(0, ui.scrollY);
    return false;
  }
  function renderBadge() {
    if (!badgeEl) return;
    const ws = store.active();
    const route = engine.current || ws?.override || 'auto';
    const label = ROUTE_LABELS[route] || 'Auto';
    // "Auto" is a setting, not a route: show only the name until a concrete route is known.
    badgeEl.textContent = ROUTE_LABELS[route] ? `${ws?.name || 'Workspace'} · ${label}` : (ws?.name || 'Workspace');
    badgeEl.dataset.route = route;
    badgeEl.title = `Workspace ${ws?.name || ''} — route ${label} (${engine.lastReason}). `
      + 'Route never changes privilege: LAN is not admin.';
    if (detailEl) {
      const probe = lastProbe[route];
      detailEl.textContent = [
        `Route: ${label}`, `Reason: ${engine.lastReason}`,
        probe ? `Latency: ${probe.latencyMs} ms (${probe.reason})` : 'Latency: not probed yet',
        engine.pendingRoute ? `Pending after terminal closes: ${ROUTE_LABELS[engine.pendingRoute]}` : '',
        'Scope unchanged by route (host enforces read/full/admin).',
      ].filter(Boolean).join(' · ');
    }
  }
  function renderList() {
    if (!listEl) return;
    listEl.replaceChildren();
    for (const ws of store.list()) {
      const row = document.createElement('div');
      row.className = 'workspace-row' + (ws.id === store.activeId ? ' active' : '');
      row.dataset.workspaceId = ws.id;
      const main = document.createElement('button');
      main.type = 'button'; main.className = 'workspace-switch';
      main.textContent = ws.name + (ws.paired ? '' : ' (chưa pair)');
      main.addEventListener('click', () => switchWorkspace(ws.id));
      row.append(main);
      listEl.append(row);
    }
  }
  // Rename / routes / delete act on the machine in use, behind the menu.
  function miniButton(label, onClick) {
    const btn = document.createElement('button');
    btn.type = 'button'; btn.textContent = label; btn.className = 'workspace-mini';
    btn.addEventListener('click', onClick);
    return btn;
  }
  function renameActive() {
    const ws = store.active();
    const name = ws && window.prompt('Tên workspace', ws.name);
    if (name && store.rename(ws.id, name)) { renderList(); renderBadge(); }
  }
  function editActiveRoutes() {
    const ws = store.active();
    if (!ws) return;
    for (const route of ROUTES) {
      const value = window.prompt(`${ws.name} — ${ROUTE_LABELS[route]} base URL (trống = xoá)`, ws.routes[route] || '');
      if (value === null) break;
      store.setRoute(ws.id, route, value);
    }
    renderList(); probeAll();
  }
  function deleteActive() {
    const ws = store.active();
    if (ws && window.confirm(`Xoá workspace ${ws.name}? Token/route của máy này sẽ bị quên trên client.`)) {
      store.remove(ws.id); renderList(); renderBadge();
    }
  }
  function setMore(open) {
    moreEl.hidden = !open;
    moreBtn.setAttribute('aria-expanded', String(open));
    if (open) { renderBadge(); refreshAccess(); }
  }
  function openPanel(open) {
    panel.hidden = !open;
    badgeEl.setAttribute('aria-expanded', String(open));
    if (open) { renderList(); renderBadge(); } else setMore(false);
  }
  function openAccess() {
    openPanel(true); setMore(true);
    accessEl.scrollIntoView({ block: 'nearest' });
  }
  function switchWorkspace(id) {
    const result = store.switchTo(id, uiSnapshot());
    if (!result) return null;
    const ws = store.active();
    engine.setOverride(ws.override);
    engine.current = '';
    renderList(); renderBadge();
    document.dispatchEvent(new CustomEvent('lantern:workspace-switch', { detail: result }));
    if (noteEl) noteEl.textContent = '';
    if (!ws.paired && !ROUTES.some(route => routeBase(ws, route))) {
      if (noteEl) noteEl.textContent = `${ws.name} chưa pair — quét QR / nhập pairing code của máy này để vào. Không lộ file máy khác.`;
      return result;
    }
    probeAll().then(decision => {
      const route = decision?.route || engine.current;
      if (route) navigateTo(ws, route, result.ui);
    });
    return result;
  }
  async function probeAll() {
    const ws = store.active();
    if (!ws) return null;
    const results = {};
    await Promise.all(ROUTES.map(async route => {
      const base = routeBase(ws, route);
      if (!base) { results[route] = undefined; return; }
      const probe = await probeRoute({
        fetchFn: window.fetch.bind(window), baseUrl: base, fingerprint: ws.fingerprint,
      });
      lastProbe[route] = probe;
      results[route] = probe.ok;
      if (probe.ok && probe.fingerprint && !ws.fingerprint) {
        store.setPaired(ws.id, ws.paired, { fingerprint: probe.fingerprint, deviceId: probe.deviceId });
      }
    }));
    const decision = engine.observe(results, { terminalActive: terminalActive(document) });
    renderBadge();
    if (decision.changed) {
      document.dispatchEvent(new CustomEvent('lantern:route-change', { detail: decision }));
      const base = routeBase(ws, decision.route);
      if (base && base !== currentOriginBase() && !terminalActive(document)) {
        store.saveUi(ws.id, uiSnapshot());
        navigateTo(ws, decision.route, uiSnapshot());
      }
    }
    return decision;
  }

  /* ---- Relay access panel: pairing / unlock / admin lock ---- */
  let accessEl = null, accessInfo = null;
  async function accessApi(path, body) {
    const res = await window.fetch(path, {
      method: body === undefined ? 'GET' : 'POST',
      credentials: 'same-origin', cache: 'no-store',
      headers: {'Content-Type': 'application/json'},
      body: body === undefined ? undefined : JSON.stringify(body || {}),
    });
    const data = await res.json().catch(() => ({}));
    return {ok: res.ok, status: res.status, data};
  }
  function accessButton(id, label, onClick) {
    const btn = document.createElement('button');
    btn.type = 'button'; btn.id = id; btn.className = 'workspace-mini';
    btn.textContent = label;
    btn.addEventListener('click', onClick);
    return btn;
  }
  async function refreshAccess() {
    if (!accessEl) return;
    const {data} = await accessApi('/api/access/session');
    accessInfo = data;
    accessEl.replaceChildren();
    const head = document.createElement('div');
    head.className = 'workspace-title';
    head.textContent = 'Access (pair / full / lock)';
    const role = document.createElement('div');
    role.id = 'accessRole'; role.className = 'workspace-detail';
    role.textContent = `Role: ${data.role || '?'} (${data.origin || ''}) · scopes: ${(data.scopes || []).join(', ') || '—'}`
      + (data.lock_engaged ? ` · 🔒 lock ${data.lock_scope}` : '')
      + (data.full_password_configured ? ' · full password: đã đặt' : ' · full password: chưa đặt (full đang khóa)');
    accessEl.append(head, role);
    const note = document.createElement('div');
    note.id = 'accessNote'; note.className = 'workspace-detail';
    const say = text => { note.textContent = text; };
    if (data.role === 'admin') {
      const codeOut = document.createElement('div');
      codeOut.id = 'accessCode'; codeOut.className = 'workspace-detail';
      accessEl.append(accessButton('accessIssueBtn', 'Tạo pairing code (5 phút)', async () => {
        const kind = window.confirm('OK = code QR 8 ký tự, Cancel = code số 6 ký tự') ? 'qr' : 'manual';
        const r = await accessApi('/api/access/pair/issue', {kind});
        codeOut.textContent = r.ok
          ? `Code: ${r.data.code} (hết hạn sau ${Math.round(r.data.expires_in / 60)} phút) — thiết bị mở /pair nhập code này.`
          : `Lỗi: ${r.data.error || r.status}`;
        refreshAccessLists(say);
      }), codeOut);
      const pendingEl = document.createElement('div'); pendingEl.id = 'accessPending';
      const devicesEl = document.createElement('div'); devicesEl.id = 'accessDevices';
      accessEl.append(pendingEl, devicesEl);
      accessEl.append(
        accessButton('accessLockBtn', data.lock_engaged ? 'Mở admin lock' : '🔒 Lock full', async () => {
          const r = await accessApi('/api/access/lock',
            {engaged: !data.lock_engaged, scope: 'full'});
          say(r.ok ? `Lock: ${r.data.lock_engaged}` : `Lỗi: ${r.data.error || r.status}`);
          refreshAccess();
        }),
        accessButton('accessLockAllBtn', '🔒 Lock all (cắt cả read)', async () => {
          const r = await accessApi('/api/access/lock', {engaged: true, scope: 'all'});
          say(r.ok ? 'Đã lock all.' : `Lỗi: ${r.data.error || r.status}`);
          refreshAccess();
        }),
        accessButton('accessSetPasswordBtn', 'Đặt mật khẩu full (YAML)', async () => {
          const value = window.prompt('Mật khẩu full mới (trống = xoá, full sẽ khóa). Chỉ lưu hash Argon2id vào YAML:');
          if (value === null) return;
          const r = await accessApi('/api/access/set-password', {password: value});
          say(r.ok ? `Full password configured: ${r.data.full_password_configured}`
                   : `Lỗi: ${r.data.error || r.status}`);
          refreshAccess();
        }),
        accessButton('accessPublishBtn', 'Publish relay on/off', async () => {
          const r = await accessApi('/api/access/publish',
            {publish: window.confirm('OK = publish ON, Cancel = OFF (cắt session relay)')});
          say(r.ok ? `Publish: ${r.data.publish}` : `Lỗi: ${r.data.error || r.status}`);
        }),
      );
      refreshAccessLists(say);
    } else if (String(data.role || '').startsWith('paired')) {
      accessEl.append(
        accessButton('accessUnlockBtn', '🔓 Unlock full (mật khẩu)', async () => {
          const value = window.prompt('Mật khẩu full (cũng nhập được ở popup Terminal):');
          if (!value) return;
          const r = await accessApi('/api/access/unlock', {password: value});
          say(r.ok ? `Đã unlock: ${(r.data.scopes || []).join(', ')}`
                   : `Unlock bị từ chối: ${r.data.error || r.status}`);
          refreshAccess();
        }),
        accessButton('accessRelockBtn', '🔒 Relock (về read)', async () => {
          await accessApi('/api/access/relock', {});
          refreshAccess();
        }),
      );
    } else {
      const link = document.createElement('a');
      link.href = '/pair'; link.textContent = 'Pair thiết bị này →';
      accessEl.append(link);
    }
    accessEl.append(note);
  }
  async function refreshAccessLists(say) {
    const pendingEl = document.getElementById('accessPending');
    const devicesEl = document.getElementById('accessDevices');
    if (pendingEl) {
      const r = await accessApi('/api/access/pair/pending', {});
      pendingEl.replaceChildren();
      for (const item of (r.data.pending || [])) {
        const row = document.createElement('div');
        row.className = 'workspace-row';
        const label = document.createElement('span');
        label.textContent = `⏳ ${item.device_name} (${item.fingerprint || 'no-fp'})`;
        const approve = accessButton('', 'Duyệt', async () => {
          const res = await accessApi('/api/access/pair/approve', {pending_id: item.pending_id});
          say(res.ok ? `Đã duyệt ${item.device_name} (token 90 ngày).` : `Lỗi: ${res.data.error || res.status}`);
          refreshAccess();
        });
        approve.dataset.approvePending = item.pending_id;
        const reject = accessButton('', 'Từ chối', async () => {
          await accessApi('/api/access/pair/reject', {pending_id: item.pending_id});
          refreshAccess();
        });
        row.append(label, approve, reject);
        pendingEl.append(row);
      }
    }
    if (devicesEl) {
      const r = await accessApi('/api/access/devices', {});
      devicesEl.replaceChildren();
      for (const dev of (r.data.devices || [])) {
        if (dev.revoked) continue;
        const row = document.createElement('div');
        row.className = 'workspace-row';
        const label = document.createElement('span');
        label.textContent = `📱 ${dev.name || dev.token_id}`;
        const revoke = accessButton('', 'Revoke', async () => {
          const res = await accessApi('/api/access/revoke', {token_id: dev.token_id});
          say(res.ok ? `Đã revoke ${dev.name || dev.token_id}.` : `Lỗi: ${res.data.error || res.status}`);
          refreshAccess();
        });
        revoke.dataset.revokeDevice = dev.token_id;
        row.append(label, revoke);
        devicesEl.append(row);
      }
    }
  }

  function mount() {
    if (document.getElementById('workspaceBtn')) return;
    const wrap = document.createElement('div');
    wrap.id = 'workspaceDock';
    badgeEl = document.createElement('button');
    badgeEl.id = 'workspaceBtn'; badgeEl.type = 'button'; badgeEl.className = 'workspace-badge';
    badgeEl.setAttribute('aria-haspopup', 'true');
    panel = document.createElement('div');
    panel.id = 'workspacePanel'; panel.className = 'workspace-panel'; panel.hidden = true;
    const title = document.createElement('div');
    title.className = 'workspace-title'; title.textContent = 'Workspace';
    moreBtn = miniButton('⋯', () => setMore(moreEl.hidden));
    moreBtn.id = 'workspaceMoreBtn'; moreBtn.title = 'Quản lý máy, route, thiết bị';
    moreBtn.setAttribute('aria-label', 'Workspace menu');
    moreBtn.setAttribute('aria-expanded', 'false');
    title.append(moreBtn);
    listEl = document.createElement('div'); listEl.id = 'workspaceList';
    noteEl = document.createElement('div');
    noteEl.id = 'workspaceNote'; noteEl.className = 'workspace-detail';
    noteEl.setAttribute('role', 'status');
    moreEl = document.createElement('div');
    moreEl.id = 'workspaceMore'; moreEl.className = 'workspace-more'; moreEl.hidden = true;
    const manage = document.createElement('div');
    manage.className = 'workspace-row';
    manage.append(miniButton('Đổi tên', renameActive), miniButton('Route', editActiveRoutes),
      miniButton('Xoá', deleteActive));
    const add = document.createElement('button');
    add.type = 'button'; add.textContent = '+ Thêm workspace'; add.className = 'workspace-add';
    add.addEventListener('click', () => {
      const name = window.prompt('Tên workspace (máy Lantern)');
      if (name && store.add(name)) renderList();
    });
    const overrideLabel = document.createElement('label');
    overrideLabel.className = 'workspace-override';
    overrideLabel.textContent = 'Route: ';
    const select = document.createElement('select');
    select.id = 'workspaceRouteOverride';
    for (const value of ['auto', ...ROUTES]) {
      const opt = document.createElement('option');
      opt.value = value; opt.textContent = value === 'auto' ? 'Auto' : ROUTE_LABELS[value];
      select.append(opt);
    }
    select.value = store.active()?.override || 'auto';
    select.addEventListener('change', () => {
      const ws = store.active();
      if (ws) store.setOverride(ws.id, select.value);
      engine.setOverride(select.value);
      probeAll();
    });
    overrideLabel.append(select);
    detailEl = document.createElement('div');
    detailEl.id = 'workspaceRouteDetail'; detailEl.className = 'workspace-detail';
    accessEl = document.createElement('div');
    accessEl.id = 'workspaceAccess';
    moreEl.append(add, manage, overrideLabel, detailEl, accessEl);
    panel.append(title, listEl, noteEl, moreEl);
    badgeEl.addEventListener('click', () => openPanel(panel.hidden));
    wrap.append(panel, badgeEl);
    // Wide screens have room in the top bar; a floating pill would sit on
    // the last rows of the folder tree.
    const wide = window.matchMedia?.('(min-width: 901px)');
    const place = () => {
      const bar = wide?.matches ? document.querySelector('.top-inner') : null;
      wrap.classList.toggle('in-topbar', Boolean(bar));
      if (bar) bar.insertBefore(wrap, bar.querySelector('.actions'));
      else document.body.append(wrap);
    };
    place();
    wide?.addEventListener?.('change', place);
    engine.setOverride(store.active()?.override || 'auto');
    renderList(); renderBadge();
    probeAll();
    timer = window.setInterval(probeAll, 10000);
    window.addEventListener('beforeunload', () => {
      const ws = store.active();
      if (ws) store.saveUi(ws.id, uiSnapshot());
      if (timer) window.clearInterval(timer);
    });
  }
  api.switchWorkspace = switchWorkspace;
  api.navigateTo = navigateTo;
  api.refreshAccess = refreshAccess;
  api.openAccess = openAccess;
  api.accessApi = accessApi;
  api.probeAll = probeAll;
  api.mount = mount;
  window.LanternWorkspace = api;
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount);
  else mount();
})();
