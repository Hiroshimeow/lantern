/* Machine dashboard, tray popover and "you are inside machine X" chip.
 * Opening a machine always goes to /m/<id>/ on this origin. Inside such a page
 * `/api/machines*` and `/m/*` address the hub; `/api/machines/self` is the hub itself.
 */
(() => {
  'use strict';
  const POLL_INTERVAL = 1500;
  const FINISH_INTERVAL = 2000;
  const TILE_MIN = 300;   // matches the old grid minimum; wider screens get more columns
  const TILE_GAP = 14;
  const SELF = 'self';
  const LAST_SEEN = 'lantern:dashboard-last';
  const LAST_SEEN_MAX_AGE = 10 * 60 * 1000;
  const base = window.LanternBase?.base || '';
  const results = new Map();
  const cards = new Map();
  const self = { id: SELF, name: 'This machine', local: true };
  let registry = [];
  let dialog, cardsEl, notice, addPanel, addForm;
  let popover = null, popoverAnchor = null;
  let timer, ctrl = null, busy = false, again = false, pendingCount = 0;
  const esc = value => String(value).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
  const num = value => (value == null || value === '' || !Number.isFinite(Number(value))) ? null : Number(value);
  const tool = () => window.LanternWorkspace;
  const wanted = () => document.visibilityState === 'visible' && Boolean(dialog?.open || popover);

  async function request(path, options) {
    const response = await fetch(path, { cache: 'no-store', ...options });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
    return data;
  }
  const post = (path, body) => request(path, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });

  /* Every machine page is a new document on the same origin. The last answers are shown at once and
     refreshed in place, so opening the dashboard never starts from "Checking...". */
  function remember() {
    try { localStorage.setItem(LAST_SEEN, JSON.stringify({ at: Date.now(), name: self.name, registry, results: [...results] })); } catch (_) {}
  }
  function recall() {
    try {
      const last = JSON.parse(localStorage.getItem(LAST_SEEN));
      if (!last || Date.now() - last.at > LAST_SEEN_MAX_AGE) return;
      self.name = last.name;
      registry = last.registry;
      for (const [id, result] of last.results) results.set(id, result);
    } catch (_) {}
  }

  /* ---------- rendering ---------- */
  const level = percent => (percent >= 88 ? 'bad' : percent >= 70 ? 'warn' : 'ok');
  const temp = value => (num(value) == null ? '' : `${Math.round(num(value))}\u00b0C`);
  const gb = (used, total) => (num(total) == null ? '' : `${num(used) == null ? '?' : num(used).toFixed(1)} / ${num(total).toFixed(1)} GB`);

  function bar(label, percent, text) {
    const value = num(percent);
    if (value == null) return '';
    const width = Math.max(0, Math.min(100, value));
    return `<div class="mc-row"><span class="mc-label">${label}</span><span class="mc-bar"><i class="${level(value)}" style="width:${width}%"></i></span><span class="mc-val">${esc(text)}</span></div>`;
  }

  function gpuList(data) {
    if (Array.isArray(data.gpus)) return data.gpus;
    const gpu = data.gpu;
    return gpu && (gpu.name || num(gpu.vramTotalGb) > 0) ? [gpu] : [];
  }

  function metricsHtml(data) {
    const cpuText = [num(data.cpu?.percent) == null ? '' : `${Math.round(data.cpu.percent)}%`, temp(data.cpu?.tempC ?? data.tempC)].filter(Boolean).join(' \u00b7 ');
    const sized = (label, part) => bar(label, part?.percent, [gb(part?.usedGb, part?.totalGb), `${Math.round(part?.percent)}%`].filter(Boolean).join(' \u00b7 '));
    let html = bar('CPU', data.cpu?.percent, cpuText) + sized('RAM', data.ram) + sized('Disk', data.disk);
    for (const gpu of gpuList(data)) {
      const vram = num(gpu.vramPercent) ?? (num(gpu.vramTotalGb) > 0 ? (num(gpu.vramUsedGb) || 0) / num(gpu.vramTotalGb) * 100 : null);
      html += `<div class="mc-gpu"><div class="mc-gpu-title"><span>GPU ${esc(gpu.index ?? 0)}${gpu.name ? ` \u00b7 ${esc(gpu.name)}` : ''}</span><b>${esc(temp(gpu.tempC))}</b></div>`
        + bar('Load', gpu.percent, `${Math.round(num(gpu.percent) ?? 0)}%`) + bar('VRAM', vram, gb(gpu.vramUsedGb, gpu.vramTotalGb) || `${Math.round(vram ?? 0)}%`) + '</div>';
    }
    return html;
  }

  const STATUS = { online: 'Online', offline: 'Offline', checking: 'Checking\u2026', auth: 'Access required', error: 'Unavailable' };
  const ACCESS = { trusted: 'Trusted network', paired: 'Paired', none: 'Needs code' };
  const needsCode = (machine, result) => !machine.local && (result.access === 'none' || result.state === 'auth');
  const hostOf = machine => (machine.local ? location.host : String(machine.url || '').replace(/^https?:\/\//, '').replace(/\/$/, ''));

  /* ---------- connect (add / pair) shared by the add form and a card ---------- */
  const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

  function connect(body, ui) {
    let stopped = false;
    const stop = () => { stopped = true; };
    const waitForApproval = async id => {
      while (!stopped) {
        await sleep(FINISH_INTERVAL);
        if (stopped) return;
        try {
          const result = await post('/api/machines/connect/finish', { pairing_id: id });
          if (stopped || result.status === 'pending') continue;
          ui.state('idle');
          if (result.status === 'paired') { ui.say('Paired and added.'); ui.added(); } else ui.say(`Pairing ${result.status}. Try again with a new code.`);
        } catch (error) {
          if (!stopped) { ui.state('idle'); ui.say(error.message); }
        }
        return;
      }
    };
    (async () => {
      ui.state('connecting');
      ui.say('Connecting\u2026');
      try {
        const result = await post('/api/machines/connect', body);
        if (stopped) return;
        if (result.status === 'added') {
          ui.state('idle');
          ui.say('Added. It joined through the trusted network, no code needed.');
          ui.added();
        } else if (result.status === 'code_required') {
          ui.state('idle');
          ui.needCode(result.remote_name);
        } else if (result.status === 'pending') {
          ui.state('waiting');
          ui.say(`Waiting for approval on ${result.remote_name || 'the other machine'} (fingerprint ${result.fingerprint || 'unknown'}). Approve the request there.`);
          await waitForApproval(result.pairing_id);
        } else { ui.state('idle'); ui.say('Unexpected answer from the machine.'); }
      } catch (error) {
        if (!stopped) { ui.state('idle'); ui.say(error.message); }
      }
    })();
    return stop;
  }

  function bindConnect(form, getBody) {
    const status = form.querySelector('.cs-status');
    const codeBox = form.querySelector('.cs-code');
    const submit = form.querySelector('[type="submit"]');
    const cancel = form.querySelector('[data-cancel]');
    const say = text => { status.textContent = text; };
    const state = value => { submit.disabled = value !== 'idle'; cancel.hidden = value !== 'waiting'; };
    let stop = null;
    form.onsubmit = event => {
      event.preventDefault();
      stop?.();
      const body = getBody();
      const code = form.elements.code.value.trim();
      if (code && !codeBox.hidden) body.code = code;
      stop = connect(body, {
        say, state,
        needCode: name => {
          codeBox.hidden = false;
          form.elements.code.focus();
          say(code ? 'The code was not accepted.' : `${name || 'That machine'} needs a pairing code. On that machine open Dashboard > Access > Create pairing code, then enter it here.`);
        },
        added: () => { form.elements.code.value = ''; if (form.elements.address) form.elements.address.value = ''; poke(); },
      });
    };
    cancel.onclick = () => { stop?.(); stop = null; state('idle'); say('Cancelled.'); };
  }

  const connectFields = `<label class="cs-code">Pairing code (only if the other machine asks for one) <input name="code" autocomplete="one-time-code"></label>
    <div class="dashboard-actions"><button class="btn" type="submit">Add</button><button class="btn" type="button" data-cancel hidden>Cancel</button></div>
    <p class="cs-status" role="status"></p>`;

  /* ---------- machine cards ---------- */
  function openMachine(machine) {
    if (machine.local) {
      if (base) location.assign('/');
      else dialog.close();
    } else location.assign(`/m/${encodeURIComponent(machine.id)}/`);
  }

  function buildCard(machine) {
    const el = document.createElement('article');
    el.className = 'mc' + (machine.local ? ' is-local' : '');
    el.innerHTML = `<header class="mc-head"><span class="mc-dot"></span>
        <button type="button" class="mc-open"><strong class="mc-name"></strong><small class="mc-addr"></small></button>
        <span class="mc-tag"></span>${machine.local ? '' : '<button type="button" class="mc-menu" aria-label="Machine actions" aria-expanded="false">\u22ef</button>'}</header>
      <div class="mc-edit" hidden>
        <div class="mc-actions"><button type="button" class="btn" data-act="rename">Rename</button><button type="button" class="btn" data-act="remove">Remove</button></div>
        <form class="mc-rename" hidden><input name="name" maxlength="80" aria-label="Machine name" required><button class="btn" type="submit">Save</button><button class="btn" type="button" data-act="cancel">Cancel</button></form>
        <p class="mc-note" role="status"></p>
      </div>
      <form class="mc-code" hidden><p>This machine needs a pairing code. On that machine open Dashboard &gt; Access &gt; Create pairing code, then enter it here.</p>
        <label class="cs-code">Pairing code <input name="code" autocomplete="one-time-code"></label>
        <div class="dashboard-actions"><button class="btn" type="submit">Pair</button><button class="btn" type="button" data-cancel hidden>Cancel</button></div>
        <p class="cs-status" role="status"></p></form>
      <div class="mc-body"></div>`;
    const card = { machine, el, body: el.querySelector('.mc-body'), codeForm: el.querySelector('.mc-code') };
    el.addEventListener('click', event => {
      if (event.target.closest('.mc-edit, .mc-code, .mc-menu')) return;
      if (needsCode(machine, results.get(machine.id) || {})) card.codeForm.elements.code.focus();
      else openMachine(machine);
    });
    if (!machine.local) wireMenu(card);
    bindConnect(card.codeForm, () => ({ url: card.machine.url, name: card.machine.name }));
    cardsEl.append(el);
    return card;
  }

  function wireMenu(card) {
    const { machine, el } = card;
    const edit = el.querySelector('.mc-edit');
    const menu = el.querySelector('.mc-menu');
    const actions = el.querySelector('.mc-actions');
    const form = el.querySelector('.mc-rename');
    const note = el.querySelector('.mc-note');
    const showActions = () => { form.hidden = true; actions.hidden = false; };
    menu.onclick = () => {
      edit.hidden = !edit.hidden;
      menu.setAttribute('aria-expanded', String(!edit.hidden));
      note.textContent = '';
      showActions();
    };
    el.querySelector('[data-act="rename"]').onclick = () => {
      actions.hidden = true;
      form.hidden = false;
      form.elements.name.value = machine.name;
      form.elements.name.focus();
      form.elements.name.select();
    };
    form.querySelector('[data-act="cancel"]').onclick = showActions;
    form.onsubmit = async event => {
      event.preventDefault();
      const name = form.elements.name.value.trim();
      if (!name || name === machine.name) { showActions(); return; }
      try {
        await post('/api/machines/update', { id: machine.id, name });
        machine.name = name;
        const entry = registry.find(item => item.id === machine.id);
        if (entry) entry.name = name;
        remember();
        note.textContent = '';
        showActions();
        paintAll();
      } catch (error) { note.textContent = error.message; }
    };
    const remove = el.querySelector('[data-act="remove"]');
    tool().twoStep(remove, async () => {
      try {
        await post('/api/machines/remove', { id: machine.id });
        registry = registry.filter(item => item.id !== machine.id);
        results.delete(machine.id);
        remember();
        cards.delete(machine.id);
        el.remove();
        paintAll();
      } catch (error) { note.textContent = error.message; }
    });
  }

  function paintCard(card) {
    const { machine, el } = card;
    const result = results.get(machine.id) || {};
    const state = result.state || 'checking';
    const none = needsCode(machine, result);
    el.dataset.state = state;
    const dot = el.querySelector('.mc-dot');
    dot.className = `mc-dot ${state}`;
    dot.title = STATUS[state] || STATUS.error;
    el.querySelector('.mc-name').textContent = machine.local ? self.name : machine.name;
    el.querySelector('.mc-addr').textContent = hostOf(machine);
    const tag = el.querySelector('.mc-tag');
    tag.textContent = machine.local ? 'This machine' : ACCESS[result.access] || '';
    tag.dataset.access = machine.local ? 'local' : result.access || '';
    card.codeForm.hidden = !none;
    card.body.innerHTML = state === 'online' && !none ? metricsHtml(result.data || {}) : `<p class="mc-state">${none ? 'Not connected' : STATUS[state] || STATUS.error}</p>`;
  }

  function syncCards() {
    for (const [id, card] of cards) {
      if (id !== SELF && !registry.some(machine => machine.id === id)) { card.el.remove(); cards.delete(id); }
    }
    for (const machine of registry) {
      const card = cards.get(machine.id);
      if (card) Object.assign(card.machine, machine);
      else cards.set(machine.id, buildCard({ ...machine }));
    }
  }

  /* ---------- tray popover ---------- */
  function paintPopover() {
    if (!popover) return;
    const rows = [self, ...registry].map(machine => {
      const result = results.get(machine.id) || {};
      const data = result.data || {};
      const online = result.state === 'online';
      const parts = !online ? [`<span>${STATUS[result.state || 'checking'] || STATUS.error}</span>`] : [];
      if (online) {
        if (num(data.cpu?.percent) != null) parts.push(`<span>CPU ${Math.round(data.cpu.percent)}%</span>`);
        if (num(data.ram?.percent) != null) parts.push(`<span>RAM ${Math.round(data.ram.percent)}%</span>`);
        for (const gpu of gpuList(data)) {
          const vram = num(gpu.vramTotalGb) > 0 ? ` ${esc(gb(gpu.vramUsedGb, gpu.vramTotalGb))}` : '';
          parts.push(`<span>GPU${esc(gpu.index ?? 0)}${vram}${temp(gpu.tempC) ? ` ${esc(temp(gpu.tempC))}` : ''}</span>`);
        }
      }
      return `<button type="button" class="tray-row" data-id="${esc(machine.id)}"><i class="mc-dot ${esc(result.state || 'checking')}"></i><b>${esc(machine.local ? self.name : machine.name)}</b><span class="tray-parts">${parts.join('')}</span></button>`;
    });
    popover.innerHTML = rows.join('') + '<button type="button" class="tray-all">Open dashboard</button>';
    popover.dataset.pending = String(pendingCount);
    place();
  }

  function place() {
    const bar = popoverAnchor.closest('.status-bar') || popoverAnchor;
    const rect = popoverAnchor.getBoundingClientRect();
    popover.style.right = `${Math.max(8, innerWidth - rect.right)}px`;
    popover.style.bottom = `${innerHeight - bar.getBoundingClientRect().top + 6}px`;
    popover.style.maxHeight = `${bar.getBoundingClientRect().top - 12}px`;
  }

  function closePopover() {
    if (!popover) return;
    popover.remove();
    popover = null;
    popoverAnchor?.setAttribute('aria-expanded', 'false');
    document.removeEventListener('pointerdown', outside, true);
    document.removeEventListener('keydown', escape, true);
    window.removeEventListener('resize', closePopover);
    syncPolling();
  }
  const outside = event => { if (!popover.contains(event.target) && !popoverAnchor.contains(event.target)) closePopover(); };
  const escape = event => { if (event.key === 'Escape') closePopover(); };

  function togglePopover(anchor) {
    if (popover) { closePopover(); return; }
    popoverAnchor = anchor;
    anchor.setAttribute('aria-expanded', 'true');
    popover = document.createElement('div');
    popover.id = 'trayPopover';
    popover.setAttribute('role', 'dialog');
    popover.setAttribute('aria-label', 'Machines');
    popover.onclick = event => {
      const row = event.target.closest('.tray-row');
      const all = event.target.closest('.tray-all');
      if (!row && !all) return;
      closePopover();
      if (all) open();
      else openMachine(row.dataset.id === SELF ? self : registry.find(machine => machine.id === row.dataset.id) || self);
    };
    document.body.append(popover);
    document.addEventListener('pointerdown', outside, true);
    document.addEventListener('keydown', escape, true);
    window.addEventListener('resize', closePopover);
    paintPopover();
    syncPolling();
  }

  /* ---------- polling: only while the dashboard or the popover is open ---------- */
  function paintAll() {
    for (const card of cards.values()) paintCard(card);
    paintPopover();
    layoutTiles();
  }

  /* Masonry: each card goes to the currently shortest column, so a short card fills
     the space beside a tall one instead of starting a new row. Cards move with
     transform, so their DOM (and any open form inside them) is never re-parented. */
  function layoutTiles() {
    if (!cardsEl) return;
    const width = cardsEl.clientWidth;
    if (!width) return;
    const columns = Math.max(1, Math.floor((width + TILE_GAP) / (TILE_MIN + TILE_GAP)));
    const colWidth = (width - TILE_GAP * (columns - 1)) / columns;
    const heights = new Array(columns).fill(0);
    for (const { el } of cards.values()) {
      el.style.width = `${colWidth}px`;
      let col = 0;
      for (let i = 1; i < columns; i++) if (heights[i] < heights[col]) col = i;
      el.style.transform = `translate(${col * (colWidth + TILE_GAP)}px, ${heights[col]}px)`;
      heights[col] += el.offsetHeight + TILE_GAP;
    }
    cardsEl.style.height = `${Math.max(0, Math.max(...heights) - TILE_GAP)}px`;
  }

  async function tick() {
    if (!wanted() || busy) return;
    busy = true;
    const mine = ctrl = new AbortController();
    const live = () => ctrl === mine;
    const signal = () => AbortSignal.any([mine.signal, AbortSignal.timeout(8000)]);
    const check = async (id, url) => {
      try {
        const data = await request(url, { signal: signal() });
        if (!live()) return;
        if (id === SELF) {
          if (data.name) self.name = data.name;
          results.set(id, { state: 'online', access: 'trusted', data, checkedAt: Date.now() });
        } else results.set(id, data.machines?.[0] || { state: 'error' });
      } catch (_) { if (live()) results.set(id, { state: 'error' }); }
      if (live()) { remember(); paintAll(); }
    };
    try {
      const selfJob = check(SELF, '/api/machines/self');
      if (dialog?.open) void tool()?.refreshAccessLists?.(); else void tool()?.checkPending?.();
      try {
        const { machines } = await request('/api/machines', { signal: signal() });
        if (!live()) return;
        if (notice) notice.textContent = '';
        if (JSON.stringify(machines) !== JSON.stringify(registry)) registry = machines;
        if (dialog) syncCards();
        paintAll();
        await Promise.all(registry.map(machine => check(machine.id, `/api/machines/health?ids=${encodeURIComponent(machine.id)}`)));
      } catch (error) { if (live() && notice) notice.textContent = `Could not load the machine list: ${error.message}`; }
      await selfJob;
    } finally {
      if (live()) {
        busy = false;
        ctrl = null;
        if (wanted()) timer = setTimeout(tick, again ? 0 : POLL_INTERVAL);
        again = false;
      }
    }
  }

  function stopPolling() {
    clearTimeout(timer);
    ctrl?.abort();
    ctrl = null;
    busy = false;
  }
  function syncPolling() {
    if (wanted()) { if (!busy) { clearTimeout(timer); void tick(); } } else stopPolling();
  }
  function poke() {
    if (busy) again = true; else syncPolling();
  }

  /* ---------- dashboard dialog ---------- */
  function open(section) {
    if (!dialog) build();
    if (!dialog.open) { dialog.showModal(); syncPolling(); }
    void tool()?.refreshAccess?.();
    if (section === 'access') {
      const access = dialog.querySelector('#dashAccess');
      access.open = true;
      access.scrollIntoView({ block: 'start' });
    }
  }

  function build() {
    dialog = document.createElement('dialog');
    dialog.id = 'dashboardScreen';
    dialog.className = 'dashboard-screen';
    dialog.setAttribute('aria-labelledby', 'dashboardTitle');
    dialog.innerHTML = `<header class="dashboard-head"><h1 id="dashboardTitle">Dashboard</h1>
        <div class="dashboard-actions"><button class="btn" id="dashboardAddBtn" type="button" aria-expanded="false" aria-controls="dashboardAdd">Add machine</button>
          <form method="dialog"><button class="btn" autofocus>Close</button></form></div></header>
      <p class="dashboard-notice" role="status"></p>
      <div id="accessPending" class="access-pending"></div>
      <section class="dashboard-panel" id="dashboardAdd" hidden><h2>Add machine</h2>
        <form id="dashboardAddForm" autocomplete="off">
          <label>Address <input name="address" placeholder="100.x.y.z:9999" required></label>
          <label>Name (optional) <input name="name" maxlength="80"></label>
          ${connectFields}
        </form></section>
      <div class="dashboard-tiles"></div>
      <details class="dashboard-panel" id="dashAccess"><summary id="dashAccessTitle">Access to this machine</summary><div id="dashAccessBody"></div></details>`;
    document.body.append(dialog);
    cardsEl = dialog.querySelector('.dashboard-tiles');
    if (window.ResizeObserver) new ResizeObserver(() => layoutTiles()).observe(cardsEl);
    notice = dialog.querySelector('.dashboard-notice');
    addPanel = dialog.querySelector('#dashboardAdd');
    addForm = dialog.querySelector('#dashboardAddForm');
    const toggle = dialog.querySelector('#dashboardAddBtn');
    toggle.onclick = () => {
      addPanel.hidden = !addPanel.hidden;
      toggle.setAttribute('aria-expanded', String(!addPanel.hidden));
      if (!addPanel.hidden) addForm.elements.address.focus();
    };
    bindConnect(addForm, () => {
      const raw = addForm.elements.address.value.trim();
      // The server picks the scheme when none is typed (https for public names).
      const body = { url: raw };
      if (addForm.elements.name.value.trim()) body.name = addForm.elements.name.value.trim();
      return body;
    });
    cards.set(SELF, buildCard(self));
    syncCards();
    tool()?.mountAccess(dialog.querySelector('#dashAccessBody'), dialog.querySelector('#accessPending'));
    fetch('/api/health', { cache: 'no-store' }).then(r => r.json()).then(data => {
      if (data.name) dialog.querySelector('#dashAccessTitle').textContent = `Access to ${data.name}`;
    }).catch(() => {});
    dialog.addEventListener('close', syncPolling);
    paintAll();
  }

  /* ---------- chip: shown while inside /m/<id>/ ---------- */
  function mountChip() {
    if (!base || document.getElementById('machineChip')) return;
    const chip = document.createElement('div');
    chip.id = 'machineChip';
    chip.innerHTML = '<span>On <b class="chip-here">this machine</b></span><button type="button" class="btn chip-back">Back</button>';
    const label = chip.querySelector('.chip-back');
    label.onclick = () => location.assign('/');
    label.textContent = 'Back to hub';
    fetch('/api/health', { cache: 'no-store' }).then(r => r.json()).then(data => {
      if (data.name) chip.querySelector('.chip-here').textContent = data.name;
    }).catch(() => {});
    fetch('/api/machines/self', { cache: 'no-store' }).then(r => r.json()).then(data => {
      if (data.name) label.textContent = `Back to ${data.name}`;
    }).catch(() => {});
    const wide = window.matchMedia?.('(min-width: 901px)');
    const place = () => {
      const bar = wide?.matches ? document.querySelector('.top-inner') : null;
      chip.classList.toggle('in-topbar', Boolean(bar));
      if (bar) bar.insertBefore(chip, bar.querySelector('.actions'));
      else {
        const header = document.querySelector('#topHeader, header.top');
        if (header) header.before(chip); else document.body.prepend(chip);
      }
    };
    place();
    wide?.addEventListener?.('change', place);
  }

  function init() {
    const pill = document.getElementById('sysTelemetryPill');
    if (pill && !String(pill.getAttribute('onclick')).includes('togglePopover')) {
      pill.removeAttribute('onclick');
      pill.onclick = () => togglePopover(pill);
      pill.setAttribute('aria-haspopup', 'dialog');
      pill.setAttribute('aria-label', 'Machines');
    }
    mountChip();
  }

  document.addEventListener('visibilitychange', syncPolling);
  document.addEventListener('lantern:access-pending', event => {
    pendingCount = event.detail || 0;
    for (const node of document.querySelectorAll('#dashboardOpenBtn, #sysTelemetryPill, #trayPopover')) node.dataset.pending = String(pendingCount);
  });
  recall();
  window.LanternDashboard = { open, togglePopover };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
