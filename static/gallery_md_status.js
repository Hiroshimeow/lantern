/* Status dot at the top-right of each Markdown tile.
 *   red   = the file differs from its accepted baseline (has a diff)
 *   green = the file has no baseline yet (not in the temp cache)
 *   none  = mapped and clean
 * Lazy batches of visible Markdown names; the server answers from a
 * size+mtime cache and never creates a baseline. Results are kept briefly here, a late answer for
 * a folder that is no longer shown is dropped, and /api/list is never waited for.
 */
(() => {
  'use strict';
  const TTL_MS = 5000;
  const MD = /\.(md|markdown)$/i;
  const folders = new Map();            // dir -> Map(rel, {at,state})
  let epoch = 0;
  const watched = new Map();            // grid element -> { dir, selector }
  const generation = new WeakMap();

  const parentOf = rel => { const i = rel.lastIndexOf('/'); return i < 0 ? '' : rel.slice(0, i); };

  async function statusOf(dir, rels) {
    const started = epoch;
    const hit = folders.get(dir) || new Map();
    folders.set(dir, hit);
    const missing = rels.filter(rel => !hit.has(rel) || Date.now() - hit.get(rel).at >= TTL_MS);
    let batch = [], size = 0;
    const batches = [];
    for (const rel of missing) {
      const arg = '&name=' + encodeURIComponent(rel.slice(dir ? dir.length + 1 : 0));
      if (batch.length && (batch.length >= 100 || size + arg.length > 6000)) {
        batches.push(batch); batch = []; size = 0;
      }
      batch.push(arg); size += arg.length;
    }
    if (batch.length) batches.push(batch);
    for (const names of batches) {
      const r = await fetch('/api/md/status?dir=' + encodeURIComponent(dir) + names.join(''),
        { credentials: 'same-origin' });
      if (!r.ok) throw new Error('HTTP ' + r.status);
      const body = await r.json();
      if (epoch !== started) return null; // late reply from before Snapshot invalidation
      for (const [rel,state] of Object.entries(body.status || {}))
        hit.set(rel, { at: Date.now(), state });
    }
    return Object.fromEntries(rels.filter(rel => hit.has(rel)).map(rel => [rel, hit.get(rel).state]));
  }

  function paint(grid, dir, selector, status) {
    grid.querySelectorAll('.md-status-dot').forEach(dot => dot.remove());
    for (const card of grid.querySelectorAll(selector)) {
      const rel = card.dataset.rel || '';
      if (card.dataset.isdir === '1' || !MD.test(rel) || parentOf(rel) !== dir) continue;
      const state = status[rel];
      if (state !== 'diff' && state !== 'new') continue;       // clean or unknown: no dot
      const dot = document.createElement('span');
      dot.className = 'md-status-dot md-status-' + state;
      dot.setAttribute('role', 'img');
      dot.setAttribute('aria-label', state === 'diff' ? 'Has changes to review' : 'Not cached yet');
      dot.title = state === 'diff' ? 'Has changes to review' : 'Not cached yet';
      card.appendChild(dot);
    }
  }

  async function refresh(grid, dir, selector) {
    if (!grid) return;
    watched.set(grid, { dir, selector });
    const rels = [...new Set([...grid.querySelectorAll(selector)]
      .filter(c => c.dataset.isdir !== '1' && MD.test(c.dataset.rel || '') && parentOf(c.dataset.rel) === dir)
      .map(c => c.dataset.rel))];
    if (!rels.length) return;
    const mine = (generation.get(grid) || 0) + 1;
    generation.set(grid, mine);
    try {
      const status = await statusOf(dir, rels);
      if (!status) return;
      const now = watched.get(grid);
      if (generation.get(grid) !== mine || !now || now.dir !== dir) return;   // folder changed meanwhile
      paint(grid, dir, selector, status);
    } catch (_) { /* no dot is better than a wrong dot */ }
  }

  function invalidate() { epoch++; folders.clear(); }
  function refreshAll() { for (const [grid, w] of watched) if (grid.isConnected) void refresh(grid, w.dir, w.selector); }

  window.LanternMdStatus = { refresh, invalidate, refreshAll };
})();
