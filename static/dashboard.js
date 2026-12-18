/* Machine registry dashboard, separate from the Explorer. */
(() => {
  'use strict';
  const POLL_INTERVAL = 15000;
  const local = { name: 'This machine', local: true };
  let dialog, tiles, message, activePoll, timer;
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

  function open() {
    if (!dialog) {
      dialog = document.createElement('dialog');
      dialog.id = 'dashboardScreen';
      dialog.className = 'dashboard-screen';
      dialog.setAttribute('aria-labelledby', 'dashboardTitle');
      dialog.innerHTML = `<header class="dashboard-head">
        <h1 id="dashboardTitle">Dashboard</h1>
        <form method="dialog"><button class="btn" autofocus>Close</button></form>
      </header>
      <p class="dashboard-notice" role="status"></p>
      <div class="dashboard-tiles"></div>`;
      document.body.append(dialog);
      tiles = dialog.querySelector('.dashboard-tiles');
      message = dialog.querySelector('.dashboard-notice');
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
