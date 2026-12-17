/* Lantern perf/cache primitives (2026-12-16).
 *
 * One shared, LRU-bounded cache layer for pane/tree/tab/Markdown state and
 * keep-alive DOM. Switching panes/tabs must move existing DOM nodes (hide /
 * re-attach), never rebuild them from an HTML string: node identity keeps
 * listeners, decoded thumbnails, scroll and editor state alive, which is
 * what makes a cached switch land well under the 50ms target.
 *
 * Virtualization is browser-native: cards use content-visibility (CSS) and
 * thumbnails carry data-thumb-src until an IntersectionObserver promotes
 * them near the viewport, so a 220-item page does not fetch/decode 220
 * images up front. virtualWindow() is the pure math for windowed lists.
 */
(() => {
  'use strict';

  class LruCache {
    constructor(limit = 24, options = {}) {
      this.limit = Math.max(1, Number(limit) || 24);
      this.ttlMs = Number(options.ttlMs || 0);
      this.now = typeof options.now === 'function' ? options.now : () => Date.now();
      this.map = new Map();
      this.stats = { hits: 0, misses: 0, evictions: 0, expirations: 0 };
    }
    _expired(entry) {
      return this.ttlMs > 0 && this.now() - entry.at > this.ttlMs;
    }
    get(key) {
      const entry = this.map.get(key);
      if (!entry) { this.stats.misses++; return undefined; }
      if (this._expired(entry)) {
        this.map.delete(key);
        this.stats.expirations++; this.stats.misses++;
        entry.value?.dispose?.();
        return undefined;
      }
      this.map.delete(key); this.map.set(key, entry);
      this.stats.hits++;
      return entry.value;
    }
    peek(key) {
      const entry = this.map.get(key);
      if (!entry || this._expired(entry)) return undefined;
      return entry.value;
    }
    set(key, value) {
      const replaced = this.map.get(key);
      if (replaced) { this.map.delete(key); if (replaced.value !== value) replaced.value?.dispose?.(); }
      this.map.set(key, { value, at: this.now() });
      while (this.map.size > this.limit) {
        const oldest = this.map.keys().next().value;
        const evicted = this.map.get(oldest);
        this.map.delete(oldest);
        this.stats.evictions++;
        evicted?.value?.dispose?.();
      }
      return value;
    }
    delete(key) {
      const entry = this.map.get(key);
      if (entry) entry.value?.dispose?.();
      return this.map.delete(key);
    }
    invalidatePrefix(prefix) {
      let removed = 0;
      for (const key of [...this.map.keys()]) {
        if (String(key).startsWith(prefix)) { this.delete(key); removed++; }
      }
      return removed;
    }
    clear() { for (const key of [...this.map.keys()]) this.delete(key); }
    keys() { return [...this.map.keys()]; }
    get size() { return this.map.size; }
  }

  /* Keep-alive DOM: capture moves child nodes into a fragment (identity and
   * listeners preserved); restore moves them back. Swap = capture current
   * under fromKey, restore toKey if present. */
  class KeepAliveDomCache {
    constructor(limit = 12, options = {}) {
      this.cache = new LruCache(limit, options);
      this.createFragment = options.createFragment
        || (() => document.createDocumentFragment());
    }
    capture(key, container, meta = {}) {
      if (!key || !container) return null;
      const fragment = this.createFragment();
      let nodeCount = 0;
      while (container.firstChild) {
        fragment.appendChild(container.firstChild);
        nodeCount++;
      }
      const entry = {
        fragment, nodeCount, meta,
        scrollTop: Number(container.scrollTop || 0),
        scrollLeft: Number(container.scrollLeft || 0),
        at: Date.now(),
        dispose() { this.fragment = null; },
      };
      this.cache.set(key, entry);
      return entry;
    }
    restore(key, container) {
      if (!key || !container) return null;
      const entry = this.cache.get(key);
      if (!entry || !entry.fragment) return null;
      while (container.firstChild) container.removeChild(container.firstChild);
      container.appendChild(entry.fragment);
      container.scrollTop = entry.scrollTop || 0;
      container.scrollLeft = entry.scrollLeft || 0;
      this.cache.delete(key); // fragment consumed; re-captured on next leave
      return entry;
    }
    swap(container, fromKey, toKey, meta = {}) {
      if (fromKey && fromKey !== toKey) this.capture(fromKey, container, meta);
      if (!toKey || fromKey === toKey) return { hit: false, entry: null };
      const entry = this.restore(toKey, container);
      return { hit: Boolean(entry), entry };
    }
    has(key) { return Boolean(this.cache.peek(key)?.fragment); }
    delete(key) { return this.cache.delete(key); }
    invalidatePrefix(prefix) { return this.cache.invalidatePrefix(prefix); }
    get size() { return this.cache.size; }
    get stats() { return this.cache.stats; }
  }

  class TimingRecorder {
    constructor(limit = 120) { this.limit = limit; this.samples = new Map(); }
    record(name, ms) {
      const value = Number(ms);
      if (!Number.isFinite(value) || value < 0) return null;
      const list = this.samples.get(name) || [];
      list.push(value);
      while (list.length > this.limit) list.shift();
      this.samples.set(name, list);
      return value;
    }
    measure(name, fn) {
      const t0 = performance.now();
      const result = fn();
      this.record(name, performance.now() - t0);
      return result;
    }
    stats(name) {
      const list = [...(this.samples.get(name) || [])].sort((a, b) => a - b);
      if (!list.length) return { count: 0, last: null, median: null, p95: null, max: null };
      const at = q => list[Math.min(list.length - 1, Math.floor(q * list.length))];
      return {
        count: list.length,
        last: this.samples.get(name).at(-1),
        median: at(0.5), p95: at(0.95), max: list.at(-1),
      };
    }
    all() {
      const out = {};
      for (const name of this.samples.keys()) out[name] = this.stats(name);
      return out;
    }
  }

  /* Pure window math for virtualized grids/lists. */
  function virtualWindow({ scrollTop = 0, viewportHeight = 0, rowHeight = 160,
    columns = 1, total = 0, overscanRows = 2 } = {}) {
    const cols = Math.max(1, Math.floor(columns) || 1);
    const rh = Math.max(1, Number(rowHeight) || 160);
    const rows = Math.ceil(Math.max(0, total) / cols);
    const firstRow = Math.max(0, Math.floor(Math.max(0, scrollTop) / rh) - overscanRows);
    const visibleRows = Math.ceil(Math.max(0, viewportHeight) / rh) + overscanRows * 2;
    const lastRow = Math.min(rows, firstRow + visibleRows);
    return {
      startIndex: Math.min(total, firstRow * cols),
      endIndex: Math.min(total, lastRow * cols),
      topSpacer: firstRow * rh,
      bottomSpacer: Math.max(0, (rows - lastRow) * rh),
      rows,
    };
  }

  const timings = new TimingRecorder();
  const caches = {
    treeDom: new KeepAliveDomCache(8),
    listingDom: new KeepAliveDomCache(16),
    treeState: new LruCache(16),
    tabState: new LruCache(32),
    mdState: new LruCache(24),
    listingState: new LruCache(24, { ttlMs: 5000 }),
  };

  function invalidateFs(paths) {
    let removed = 0;
    for (const raw of paths || []) {
      const p = String(raw || '').replace(/\\/g, '/').replace(/^\/+|\/+$/g, '');
      const parent = p.includes('/') ? p.slice(0, p.lastIndexOf('/')) : '';
      for (const pane of ['A', 'B']) {
        removed += caches.listingDom.invalidatePrefix(pane + ':' + parent);
        removed += caches.listingState.invalidatePrefix(pane + ':' + parent);
        if (caches.listingDom.delete(pane + ':' + p)) removed++;
        if (caches.listingState.delete(pane + ':' + p)) removed++;
      }
      removed += caches.mdState.invalidatePrefix('A:' + p);
      removed += caches.mdState.invalidatePrefix('B:' + p);
    }
    return removed;
  }

  /* ---- lazy thumbnails: src only near the viewport ---- */
  let thumbObserver = null;
  let thumbMutation = null;
  function activateThumb(img) {
    const src = img?.dataset?.thumbSrc;
    if (!src) return false;
    delete img.dataset.thumbSrc;
    img.classList?.remove('lazy-thumb-pending');
    img.src = src;
    return true;
  }
  function observeLazyThumbs(root) {
    if (typeof document === 'undefined') return null;
    const scope = root || document;
    const scan = node => {
      const imgs = node?.querySelectorAll
        ? node.querySelectorAll('img[data-thumb-src]') : [];
      for (const img of imgs) {
        if (thumbObserver) thumbObserver.observe(img);
        else activateThumb(img);
      }
    };
    if (!thumbObserver && typeof IntersectionObserver !== 'undefined') {
      thumbObserver = new IntersectionObserver(entries => {
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          thumbObserver.unobserve(entry.target);
          activateThumb(entry.target);
        }
      }, { rootMargin: '600px 0px' });
    }
    scan(scope);
    if (!thumbMutation && typeof MutationObserver !== 'undefined' && document.body) {
      thumbMutation = new MutationObserver(mutations => {
        for (const m of mutations) {
          for (const node of m.addedNodes || []) {
            if (node?.nodeType !== 1) continue;
            if (node.matches?.('img[data-thumb-src]')) {
              if (thumbObserver) thumbObserver.observe(node);
              else activateThumb(node);
            }
            scan(node);
          }
        }
      });
      thumbMutation.observe(document.body, { childList: true, subtree: true });
    }
    return thumbObserver;
  }

  const api = {
    LruCache, KeepAliveDomCache, TimingRecorder, virtualWindow,
    caches, timings, invalidateFs, activateThumb, observeLazyThumbs,
    stats() {
      return {
        timings: timings.all(),
        caches: Object.fromEntries(Object.entries(caches).map(([name, cache]) => [
          name, { size: cache.size, ...(cache.stats || {}) },
        ])),
      };
    },
  };

  if (typeof window !== 'undefined' && window.document) {
    window.LanternPerfCache = api;
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', () => observeLazyThumbs());
    } else {
      observeLazyThumbs();
    }
    window.addEventListener('lantern:operation-submitted', ev => {
      const op = ev.detail || {};
      invalidateFs([...(op.sources || []), op.destination || '']);
    });
  }
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})();
