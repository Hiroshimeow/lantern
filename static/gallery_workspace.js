/* Access administration for this machine (pairing codes, requests, devices, lock,
 * full password, relay publish). It renders inside the Dashboard; the hosts are
 * handed over by dashboard.js through mountAccess(). Route choice never changes
 * privilege: the host enforces read/full/admin, this client only shows it.
 */
(() => {
  'use strict';
  try { window.localStorage.removeItem('lantern:workspaces:v1'); } catch (_) {}

  let section = null;
  let pendingBox = null;
  let count = 0;

  async function accessApi(path, body) {
    const res = await window.fetch(path, {
      method: body === undefined ? 'GET' : 'POST',
      credentials: 'same-origin', cache: 'no-store',
      headers: { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body || {}),
    });
    const data = await res.json().catch(() => ({}));
    return { ok: res.ok, status: res.status, data };
  }

  function el(tag, props = {}, ...children) {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...children);
    return node;
  }
  const button = (id, label, onClick, className = 'btn') => {
    const node = el('button', { id, type: 'button', className, textContent: label });
    node.addEventListener('click', onClick);
    return node;
  };

  /* A destructive button asks twice instead of using window.confirm. */
  function twoStep(node, run) {
    const label = node.textContent;
    let timer = 0;
    const reset = () => { clearTimeout(timer); delete node.dataset.armed; node.textContent = label; };
    node.onclick = () => {
      if (node.dataset.armed) { reset(); run(); return; }
      node.dataset.armed = '1';
      node.textContent = `Confirm ${label.toLowerCase()}`;
      timer = setTimeout(reset, 4000);
    };
    return node;
  }

  function setCount(next) {
    if (next === count) return;
    count = next;
    document.dispatchEvent(new CustomEvent('lantern:access-pending', { detail: count }));
  }

  async function pendingList() {
    const result = await accessApi('/api/access/pair/pending', {});
    return result.data.pending || [];
  }

  /* Cheap count for the badge when the Dashboard itself is closed. */
  async function checkPending() {
    const { data } = await accessApi('/api/access/session');
    setCount(data.role === 'admin' ? (await pendingList()).length : 0);
  }

  async function refreshAccessLists() {
    const say = text => { const note = document.getElementById('accessNote'); if (note) note.textContent = text; };
    const items = pendingBox ? await pendingList() : [];
    if (pendingBox) {
      pendingBox.replaceChildren();
      if (items.length) pendingBox.append(el('h2', { textContent: 'Pairing requests waiting' }));
      for (const item of items) {
        const approve = button('', 'Approve', async () => {
          const res = await accessApi('/api/access/pair/approve', { pending_id: item.pending_id });
          say(res.ok ? `Approved ${item.device_name}.` : `Error: ${res.data.error || res.status}`);
          refreshAccess();
        });
        approve.dataset.approvePending = item.pending_id;
        const reject = button('', 'Reject', async () => {
          await accessApi('/api/access/pair/reject', { pending_id: item.pending_id });
          refreshAccess();
        });
        pendingBox.append(el('div', { className: 'access-row' },
          el('span', { textContent: `${item.device_name} (${item.fingerprint || 'no fingerprint'})` }), approve, reject));
      }
      setCount(items.length);
    }
    const devicesEl = document.getElementById('accessDevices');
    if (devicesEl) {
      const { data } = await accessApi('/api/access/devices', {});
      devicesEl.replaceChildren();
      for (const device of (data.devices || [])) {
        if (device.revoked) continue;
        const revoke = twoStep(button('', 'Revoke', () => {}), async () => {
          const res = await accessApi('/api/access/revoke', { token_id: device.token_id });
          say(res.ok ? `Revoked ${device.name || device.token_id}.` : `Error: ${res.data.error || res.status}`);
          refreshAccess();
        });
        revoke.dataset.revokeDevice = device.token_id;
        devicesEl.append(el('div', { className: 'access-row' }, el('span', { textContent: device.name || device.token_id }), revoke));
      }
    }
  }

  async function refreshAccess() {
    if (!section) return;
    const { data } = await accessApi('/api/access/session');
    const note = el('p', { id: 'accessNote', className: 'access-note' });
    note.setAttribute('role', 'status');
    const say = text => { note.textContent = text; };
    const fail = res => `Error: ${res.data.error || res.status}`;
    const role = el('p', {
      id: 'accessRole',
      textContent: `Role: ${data.role || '?'} (${data.origin || ''}) \u00b7 scopes: ${(data.scopes || []).join(', ') || 'none'}`
        + (data.lock_engaged ? ` \u00b7 lock ${data.lock_scope}` : '')
        + (data.full_password_configured ? ' \u00b7 full password set' : ' \u00b7 no full password: paired devices can only read'),
    });
    section.replaceChildren(role);
    const passwordInput = el('input', { id: 'accessPassword', type: 'password', autocomplete: 'off', placeholder: 'Full password' });
    if (data.role === 'admin') {
      const kind = el('select', { id: 'accessKind', ariaLabel: 'Code type' },
        new Option('Letters and digits (8)', 'qr'), new Option('Digits only (6)', 'manual'));
      const codeOut = el('p', { id: 'accessCode' });
      const devices = el('div', { id: 'accessDevices' });
      section.append(
        el('div', { className: 'access-row' }, kind, button('accessIssueBtn', 'Create pairing code (5 min)', async () => {
          const r = await accessApi('/api/access/pair/issue', { kind: kind.value });
          codeOut.textContent = r.ok
            ? `Code: ${r.data.code} (expires in ${Math.round(r.data.expires_in / 60)} min). On the other device open /pair and type it.`
            : fail(r);
          refreshAccessLists();
        })),
        codeOut,
        el('h3', { textContent: 'Paired devices' }), devices,
        el('div', { className: 'access-row' },
          button('accessLockBtn', data.lock_engaged ? 'Release admin lock' : 'Lock full', async () => {
            const r = await accessApi('/api/access/lock', { engaged: !data.lock_engaged, scope: 'full' });
            say(r.ok ? `Lock: ${r.data.lock_engaged}` : fail(r));
            refreshAccess();
          }),
          twoStep(button('accessLockAllBtn', 'Lock all', () => {}), async () => {
            const r = await accessApi('/api/access/lock', { engaged: true, scope: 'all' });
            say(r.ok ? 'Locked all access, including read.' : fail(r));
            refreshAccess();
          })),
        el('div', { className: 'access-row' }, passwordInput, button('accessSetPasswordBtn', 'Set full password', async () => {
          const r = await accessApi('/api/access/set-password', { password: passwordInput.value });
          say(r.ok ? `Full password configured: ${r.data.full_password_configured}` : fail(r));
          refreshAccess();
        })),
        el('p', { className: 'access-hint', textContent: 'Paired devices enter this to write or use the terminal. Leave it empty to remove it.' }),
        el('div', { className: 'access-row' },
          button('accessPublishOnBtn', 'Publish relay on', async () => {
            const r = await accessApi('/api/access/publish', { publish: true });
            say(r.ok ? 'Relay publishing is on.' : fail(r));
          }),
          twoStep(button('accessPublishOffBtn', 'Publish relay off', () => {}), async () => {
            const r = await accessApi('/api/access/publish', { publish: false });
            say(r.ok ? 'Relay publishing is off; relay sessions are cut.' : fail(r));
          })));
      refreshAccessLists();
    } else if (String(data.role || '').startsWith('paired')) {
      section.append(el('div', { className: 'access-row' }, passwordInput,
        button('accessUnlockBtn', 'Unlock full', async () => {
          if (!passwordInput.value) { say('Enter the full password.'); return; }
          const r = await accessApi('/api/access/unlock', { password: passwordInput.value });
          say(r.ok ? `Unlocked: ${(r.data.scopes || []).join(', ')}` : `Unlock refused: ${r.data.error || r.status}`);
          refreshAccess();
        }),
        button('accessRelockBtn', 'Relock (read only)', async () => {
          await accessApi('/api/access/relock', {});
          refreshAccess();
        })));
    } else {
      section.append(el('a', { href: '/pair', textContent: 'Pair this device' }));
    }
    section.append(note);
  }

  function mountAccess(sectionEl, pendingEl) {
    section = sectionEl;
    pendingBox = pendingEl;
  }

  window.LanternWorkspace = {
    accessApi, refreshAccess, refreshAccessLists, checkPending, mountAccess, twoStep,
    openAccess: () => window.LanternDashboard?.open('access'),
  };
})();
