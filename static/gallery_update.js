/* Lantern Settings auto-update: check / notify / one-click safe update. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  let lastCheck = 0;
  let busy = false;
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  function render(st) {
    const box = $('updateSection'); if (!box || !st) return;
    const cur = $('updateCurrent'), msg = $('updateStatus'), list = $('updateCommits');
    const applyBtn = $('updateApplyBtn'), badge = $('updateBadge');
    if (cur) cur.textContent = `Lantern ${st.version || ''} · ${st.branch || 'detached'} · ${st.head_short || ''} ${st.head_subject || ''}`.trim();
    const state = st.state || {};
    let text = '';
    if (state.phase === 'failed') text = `Update failed (${state.step || ''}): ${state.error || ''} ${state.rollback || ''} ${state.stderr_tail || ''}`;
    else if (state.phase && !['idle','done'].includes(state.phase)) text = `Update: ${state.phase}…`;
    else if (st.fetch_error) text = `Check failed: ${st.fetch_error}`;
    else if (st.diverged) text = `History diverged (ahead ${st.ahead}, behind ${st.behind}) — update refused.`;
    else if (st.update_available) text = `New version available: ${st.behind} commit(s) behind ${st.upstream}.`;
    else if (st.checked_at) text = 'Up to date.';
    if (st.dirty && st.dirty.length) text += ` Uncommitted tracked changes block update: ${st.dirty.slice(0, 8).join(', ')}`;
    if (msg) msg.textContent = text;
    if (list) list.innerHTML = (st.commits || []).map(c =>
      `<div class="sub">${esc(String(c.sha).slice(0, 8))} · ${esc(c.date)} · ${esc(c.subject)}</div>`).join('');
    if (applyBtn) applyBtn.hidden = !(st.update_available && st.clean && st.can_update !== false && !busy);
    if (st.update_available && st.can_update === false && st.update_auth_reason) text += ' ' + st.update_auth_reason;
    if (badge) { badge.hidden = !st.update_available; badge.textContent = st.update_available ? `⬆ ${st.behind}` : ''; }
  }
  async function fetchJson(url, opts) {
    const r = await fetch(url, { cache: 'no-store', ...opts });
    const data = await r.json().catch(() => ({}));
    if (!r.ok && !data.phase) throw new Error(data.error || `HTTP ${r.status}`);
    return data;
  }
  async function status() { try { render(await fetchJson('/api/update/status')); } catch (_) {} }
  async function check(force) {
    const now = Date.now();
    if (!force && now - lastCheck < 5 * 60 * 1000) return;
    lastCheck = now;
    const msg = $('updateStatus'); if (msg) msg.textContent = 'Checking for updates…';
    try { render(await fetchJson('/api/update/check', { method: 'POST' })); }
    catch (e) { if (msg) msg.textContent = 'Check failed: ' + e.message; }
  }
  async function apply() {
    if (busy) return;
    let editorUnsaved = false;
    try {
      const pagedUnsaved = Boolean(window.__lanternMdPaged?.hasUnsaved?.());
      const visualUnsaved = Boolean(window.__lanternMdVisualUnsaved?.());
      editorUnsaved = pagedUnsaved || visualUnsaved;
    } catch (_) {
      editorUnsaved = true;
    }
    if (editorUnsaved) {
      const msg = $('updateStatus');
      if (msg) msg.textContent = 'Unsaved Markdown editor changes detected. Save or discard editor changes first, then retry update.';
      return;
    }
    if (!await window.LanternDialog.confirm('Update Lantern now? The server will restart. Uncommitted tracked changes block the update; nothing is stashed.')) return;
    busy = true;
    const msg = $('updateStatus'); if (msg) msg.textContent = 'Updating: fetching / pulling / syncing / restarting…';
    try {
      const data = await fetchJson('/api/update/apply', { method: 'POST' });
      if (!data.ok) { if (msg) msg.textContent = `Update failed (${data.step || ''}): ${data.error || ''} ${data.rollback || ''}`; busy = false; return; }
      if (msg) msg.textContent = 'Restarting with new version… page will reload when healthy.';
      const t0 = Date.now();
      const poll = async () => {
        try {
          const st = await fetchJson('/api/update/status');
          render(st);
          if (st.state?.phase === 'done' && st.head === data.new_head) { location.reload(); return; }
          if (st.state?.phase === 'failed') { busy = false; return; }
        } catch (_) { /* server restarting */ }
        if (Date.now() - t0 < 180000) setTimeout(poll, 1500);
        else if (msg) msg.textContent = 'Restart is taking long; check the server, then reload.';
      };
      setTimeout(poll, 2000);
    } catch (e) {
      if (msg) msg.textContent = 'Update request failed: ' + e.message;
      busy = false;
    }
  }
  function init() {
    $('updateCheckBtn')?.addEventListener('click', () => void check(true));
    $('updateApplyBtn')?.addEventListener('click', () => void apply());
    // Auto-check (throttled) when Settings/Options opens.
    $('optionsBtn')?.addEventListener('click', () => { void status(); void check(false); });
    void status();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
  window.LanternUpdate = { check, apply, status, render };
})();
