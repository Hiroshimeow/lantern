/* Machine registry dashboard, separate from the Explorer. */
(() => {
  'use strict';
  const POLL_INTERVAL = 15000;
  const local = { name: 'This machine', local: true };
  let dialog, tiles, message, activePoll, timer, pairPanel, pairForm, pairStatus, checkPair;
  let pairing, pairBusy = false;
  let deviceList, deviceStatus;
  let registry = [];
  const remoteTiles = new Map();
  const pendingRoutes = new Map();
  const deviceRows = new Map();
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

  function machineRoute(machine) {
    if (machine.route === 'direct') return 'direct';
    if (machine.route === 'via_a') return 'via';
    return location.protocol === 'http:' && new URL(machine.url).protocol === 'http:' ? 'direct' : 'via';
  }

  function buildTile(machine) {
    const tile = document.createElement('button');
    tile.className = 'machine-tile';
    tile.type = 'button';
    tile.onclick = () => {
      if (machine.local) {
        dialog.close();
        return;
      }
      const route = machineRoute(machine);
      if (route === 'via' && !machine.paired) {
        message.textContent = `Pair ${machine.name} before opening it Via A.`;
        return;
      }
      const path = route === 'via' ? `/m/${encodeURIComponent(machine.id)}/` : '/';
      window.LanternWorkspace.navigateTo({ routes: { direct: machine.url, via: location.origin } }, route,
        { path }, { reload: true, unproxied: route === 'direct' });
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
      ['Disk', metric(data.disk?.percent, '%')],
      [machine.local ? 'Machine' : 'Route', machine.local ? 'This machine' : machineRoute(machine) === 'direct' ? 'Direct' : 'Via A'],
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
    const options = { signal: AbortSignal.any([controller.signal, AbortSignal.timeout(8000)]) };
    // An individual HTTP response lets each tile render independently of slower peers.
    const checked = async (machine, tile) => {
      try {
        const data = await request(machine.local ? '/api/health' : `/api/machines/health?ids=${encodeURIComponent(machine.id)}`,
          { signal: AbortSignal.any([controller.signal, AbortSignal.timeout(8000)]) });
        if (!current()) return;
        if (machine.local && data.name) local.name = data.name;
        const result = machine.local ? { data, state: 'online', checkedAt: data.ts }
          : data.machines[0] || { state: 'error' };
        if (!machine.local) remoteTiles.get(machine.id).result = result;
        paintTile(tile, machine, result);
      } catch (_) {
        if (current()) {
          const result = { state: 'error', checkedAt: Date.now() };
          if (!machine.local) remoteTiles.get(machine.id).result = result;
          paintTile(tile, machine, result);
        }
      }
    };
    const localJob = checked(local, tiles.querySelector('.machine-tile'));
    try {
      const { machines } = await request('/api/machines', options);
      if (!current()) return;
      message.textContent = '';
      if (JSON.stringify(machines) !== JSON.stringify(registry)) {
        registry = machines;
        renderDevices();
      }
      const ids = new Set(registry.map(machine => machine.id));
      for (const [id, entry] of remoteTiles) {
        if (!ids.has(id)) {
          entry.tile.remove();
          remoteTiles.delete(id);
        }
      }
      await Promise.all(registry.map(machine => {
        let entry = remoteTiles.get(machine.id);
        if (entry) {
          if (entry.machine.url !== machine.url) entry.result = undefined;
          Object.assign(entry.machine, machine);
          paintTile(entry.tile, entry.machine, entry.result || {});
        }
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

  function renderDevices() {
    deviceList.replaceChildren();
    deviceRows.clear();
    if (!registry.length) deviceList.textContent = 'No registered machines.';
    for (const machine of registry) {
      const row = document.createElement('li');
      const label = document.createElement('span');
      label.textContent = `${machine.name} (${machine.paired ? 'Paired' : 'Not paired'})`;
      const routeLabel = document.createElement('label');
      routeLabel.textContent = 'Route';
      const route = document.createElement('select');
      route.setAttribute('aria-label', 'Route');
      for (const [value, text] of [['auto', 'Auto'], ['direct', 'Direct'], ['via_a', 'Via A']]) {
        route.add(new Option(text, value));
      }
      route.value = pendingRoutes.get(machine.id) || machine.route || 'auto';
      route.onchange = () => { void changeDevice(row, '/api/machines/update', { id: machine.id, route: route.value }); };
      routeLabel.append(route);
      const rename = document.createElement('button');
      rename.type = 'button';
      rename.className = 'btn';
      rename.textContent = 'Rename';
      rename.onclick = () => {
        const name = window.prompt('Machine name', machine.name)?.trim();
        if (name && name !== machine.name) void changeDevice(row, '/api/machines/update', { id: machine.id, name });
      };
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.className = 'btn';
      remove.textContent = machine.paired ? 'Revoke locally' : 'Remove';
      remove.onclick = () => {
        if (machine.id === pairing) {
          deviceStatus.textContent = 'Check the pending pairing result before removing this machine.';
          return;
        }
        if (window.confirm(`Remove ${machine.name} from this registry? This does not revoke its remote device token.`)) {
          void changeDevice(row, '/api/machines/remove', { id: machine.id });
        }
      };
      row.append(label, routeLabel, rename, remove);
      if (pendingRoutes.has(machine.id)) row.querySelectorAll('button, select').forEach(control => { control.disabled = true; });
      deviceRows.set(machine.id, row);
      deviceList.append(row);
    }
  }

  async function changeDevice(row, path, body) {
    if (body.route) pendingRoutes.set(body.id, body.route);
    const controls = row.querySelectorAll('button, select');
    controls.forEach(control => { control.disabled = true; });
    deviceStatus.textContent = '';
    try {
      const result = await post(path, body);
      if (!result.ok) throw new Error('Machine not found.');
      if (body.route) {
        const savedRoute = result.machine?.route ?? body.route;
        const machine = registry.find(item => item.id === body.id);
        if (machine) machine.route = savedRoute;
        const entry = remoteTiles.get(body.id);
        if (entry) {
          entry.machine.route = savedRoute;
          paintTile(entry.tile, entry.machine, entry.result || {});
        }
      }
      deviceStatus.textContent = path.endsWith('/remove') ? 'Removed from this registry.' : body.route ? 'Route saved.' : 'Machine renamed.';
      refresh();
    } catch (error) {
      deviceStatus.textContent = error.message;
    } finally {
      if (body.route) {
        pendingRoutes.delete(body.id);
        const mounted = deviceRows.get(body.id);
        if (mounted) {
          mounted.querySelector('select').value = registry.find(item => item.id === body.id)?.route || 'auto';
          mounted.querySelectorAll('button, select').forEach(control => { control.disabled = false; });
        }
      } else controls.forEach(control => { control.disabled = false; });
    }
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
      </section>
      <details class="dashboard-panel">
        <summary>Registered machines</summary>
        <p>Revoking locally only removes this registry’s access. To invalidate the device token, revoke it in the target machine’s Access panel.</p>
        <p>Auto uses Direct between HTTP pages, otherwise Via A. Via A requires a paired machine.</p>
        <ul id="dashboardDeviceList"></ul>
        <p id="dashboardDeviceStatus" role="status"></p>
      </details>`;
      document.body.append(dialog);
      tiles = dialog.querySelector('.dashboard-tiles');
      message = dialog.querySelector('.dashboard-notice');
      const add = dialog.querySelector('#dashboardAddBtn');
      pairPanel = dialog.querySelector('#dashboardPair');
      pairForm = dialog.querySelector('#dashboardPairForm');
      pairStatus = dialog.querySelector('#dashboardPairStatus');
      checkPair = dialog.querySelector('#dashboardCheckPair');
      deviceList = dialog.querySelector('#dashboardDeviceList');
      deviceStatus = dialog.querySelector('#dashboardDeviceStatus');
      renderDevices();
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
