/* Machine registry dashboard, separate from the Explorer. */
(() => {
  'use strict';
  const POLL_INTERVAL = 15000;
  const local = { name: 'This machine', local: true };
  let dialog, tiles, message, activePoll, timer, pairPanel, pairForm, pairStatus, checkPair;
  let pairing, pairBusy = false;
  const remoteTiles = new Map();
  const visible = () => dialog?.open && document.visibilityState === 'visible';
  const esc = value => String(value).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
  const metric = (value, suffix = '') => value == null || value === ''
    ? '<span title="Unavailable">—</span>' : esc(value) + suffix;

  async function request(path, options) {
    const response = await fetch(path, { cache: 'no-store', ...options });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
    return data;
  }

  function buildTile(machine) {
    const tile = document.createElement('button');
    tile.className = 'machine-tile';
    tile.type = 'button';
    tile.onclick = () => {
      if (machine.local) dialog.close();
      else window.LanternWorkspace.navigateTo({ routes: { direct: machine.url } }, 'direct', { path: '/' });
    };
    tiles.append(tile);
    paintTile(tile, machine, {});
    return tile;
  }

  function paintTile(tile, machine, result) {
    const { data = {}, state = 'checking', checkedAt } = result;
    const status = { online: 'Online', offline: 'Offline', checking: 'Checking', auth: 'Access required', error: 'Unavailable' }[state] || 'Unavailable';
    const rows = [
      ['CPU', metric(data.cpu?.percent, '%')], ['RAM', metric(data.ram?.percent, '%')],
      ['GPU', metric(data.gpu?.name ?? data.gpu?.percent, data.gpu?.name == null ? '%' : '')],
      ['Temperature', metric(data.tempC ?? data.cpu?.tempC ?? data.gpu?.tempC, ' °C')],
      ['Disk', metric(data.disk?.percent, '%')], ['Route', 'Direct'],
    ];
    tile.innerHTML = `<strong>${esc(machine.name)}</strong><span class="machine-status">${status}</span>
      <span class="machine-metrics">${rows.map(([label, value]) => `<span>${label}<b>${value}</b></span>`).join('')}</span>
      <small>Updated ${metric(checkedAt ? new Date(checkedAt).toLocaleTimeString() : null)}</small>`;
  }

  async function poll() {
    if (!visible() || activePoll) return;
    clearTimeout(timer);
    const controller = new AbortController();
    activePoll = controller;
    const current = () => activePoll === controller && visible();
    const options = { signal: controller.signal };
    // An individual HTTP response lets each tile render independently of slower peers.
    const checked = async (machine, tile) => {
      try {
        const data = await request(machine.local ? '/api/health' : `/api/machines/health?ids=${encodeURIComponent(machine.id)}`,
          { signal: AbortSignal.any([controller.signal, AbortSignal.timeout(8000)]) });
        if (!current()) return;
        if (machine.local && data.name) local.name = data.name;
        paintTile(tile, machine, machine.local ? { data, state: 'online', checkedAt: data.ts }
          : data.machines[0] || { state: 'error' });
      } catch (_) {
        if (current()) paintTile(tile, machine, { state: 'error', checkedAt: Date.now() });
      }
    };
    const localJob = checked(local, tiles.querySelector('.machine-tile'));
    try {
      const { machines: registry } = await request('/api/machines', options);
      if (!current()) return;
      message.textContent = '';
      const ids = new Set(registry.map(machine => machine.id));
      for (const [id, entry] of remoteTiles) {
        if (!ids.has(id)) {
          entry.tile.remove();
          remoteTiles.delete(id);
        }
      }
      await Promise.all(registry.map(machine => {
        let entry = remoteTiles.get(machine.id);
        if (entry) Object.assign(entry.machine, machine);
        else {
          entry = { machine, tile: buildTile(machine) };
          remoteTiles.set(machine.id, entry);
        }
        return checked(entry.machine, entry.tile);
      }));
    } catch (error) {
      if (current()) message.textContent = `Could not load the machine registry: ${error.message}`;
    } finally {
      await localJob;
      if (current()) {
        activePoll = null;
        timer = setTimeout(poll, POLL_INTERVAL);
      }
    }
  }

  function stopPolling() {
    clearTimeout(timer);
    activePoll?.abort();
    activePoll = null;
  }

  function syncVisibility() {
    if (visible()) poll();
    else stopPolling();
  }

  function post(path, body) {
    return request(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  }

  function refresh() {
    stopPolling();
    syncVisibility();
  }

  async function handlePair(checking) {
    if (pairBusy) return;
    pairBusy = true;
    pairStatus.textContent = checking ? 'Checking approval…' : 'Requesting pairing…';
    const submit = pairForm.querySelector('[type="submit"]');
    submit.disabled = checkPair.disabled = true;
    try {
      if (!checking) {
        const { address, name, code } = pairForm.elements;
        const addressUrl = new URL(address.value);
        if (!['http:', 'https:'].includes(addressUrl.protocol) || addressUrl.username || addressUrl.password ||
            addressUrl.pathname !== '/' || addressUrl.search || addressUrl.hash) throw new Error('Enter an HTTP or HTTPS origin without credentials or a path.');
        const url = addressUrl.origin;
        const { machines } = await request('/api/machines');
        const existing = machines.find(machine => machine.url === url);
        if (existing?.paired) throw new Error('This machine is already paired.');
        const machine = existing || (await post('/api/machines/add', { name: name.value, url: address.value })).machine;
        refresh();
        const result = await post('/api/machines/pair/start', { id: machine.id, code: code.value });
        pairing = machine.id;
        code.value = '';
        pairStatus.textContent = `Waiting for approval on ${result.remote_name || machine.name}. Approve the request there, then check approval here.`;
        return;
      }
      const { status } = await post('/api/machines/pair/finish', { id: pairing });
      if (status === 'pending') {
        pairStatus.textContent = 'Still waiting for approval on the target machine.';
      } else {
        pairing = null;
        if (status === 'paired') {
          pairForm.reset();
          pairStatus.textContent = 'Machine paired.';
          refresh();
        } else pairStatus.textContent = `Pairing ${status}. Enter a new code to try again.`;
      }
    } catch (error) {
      pairStatus.textContent = error.message;
    } finally {
      pairBusy = false;
      checkPair.hidden = !pairing;
      checkPair.disabled = false;
      submit.disabled = Boolean(pairing);
    }
  }

  function open() {
    if (!dialog) {
      dialog = document.createElement('dialog');
      dialog.id = 'dashboardScreen';
      dialog.className = 'dashboard-screen';
      dialog.setAttribute('aria-labelledby', 'dashboardTitle');
      dialog.innerHTML = `<header class="dashboard-head">
        <h1 id="dashboardTitle">Dashboard</h1>
        <div class="dashboard-actions">
          <button class="btn" id="dashboardAddBtn" type="button" aria-expanded="false" aria-controls="dashboardPair">Add machine</button>
          <form method="dialog"><button class="btn" autofocus>Close</button></form>
        </div>
      </header>
      <p class="dashboard-notice" role="status"></p>
      <div class="dashboard-tiles"></div>
      <section class="dashboard-panel" id="dashboardPair" hidden>
        <h2>Add machine</h2>
        <p>On the target machine, open its Access panel and generate a pairing code.</p>
        <form id="dashboardPairForm">
          <label>Address <input name="address" type="url" placeholder="https://machine.example" required></label>
          <label>Name <input name="name" maxlength="80" required></label>
          <label>Pairing code <input name="code" autocomplete="one-time-code" required></label>
          <div class="dashboard-actions">
            <button class="btn" type="submit">Request pairing</button>
            <button class="btn" type="button" id="dashboardCheckPair" hidden>Check approval</button>
          </div>
          <p id="dashboardPairStatus" role="status"></p>
        </form>
      </section>`;
      document.body.append(dialog);
      tiles = dialog.querySelector('.dashboard-tiles');
      message = dialog.querySelector('.dashboard-notice');
      const add = dialog.querySelector('#dashboardAddBtn');
      pairPanel = dialog.querySelector('#dashboardPair');
      pairForm = dialog.querySelector('#dashboardPairForm');
      pairStatus = dialog.querySelector('#dashboardPairStatus');
      checkPair = dialog.querySelector('#dashboardCheckPair');
      add.onclick = () => {
        pairPanel.hidden = !pairPanel.hidden;
        add.setAttribute('aria-expanded', String(!pairPanel.hidden));
        if (!pairPanel.hidden) pairForm.elements.address.focus();
      };
      pairForm.onsubmit = event => { event.preventDefault(); void handlePair(false); };
      checkPair.onclick = () => { void handlePair(true); };
      buildTile(local);
      dialog.addEventListener('close', syncVisibility);
    }
    if (!dialog.open) {
      dialog.showModal();
      syncVisibility();
    }
  }

  document.addEventListener('visibilitychange', syncVisibility);
  window.LanternDashboard = { open };
})();
