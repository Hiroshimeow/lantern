(() => {
  'use strict';

  const VERSION = 1;
  const MAX_ITEMS = 2000;
  function pathOf(value) {
    if (typeof value !== 'string' || value.length > 8192 || value.includes('\0')) return null;
    if (value.startsWith('/') || value.startsWith('\\\\') || /^[A-Za-z]:[\\/]/.test(value)) return null;
    const parts = value.replace(/\\/g, '/').split('/');
    if (parts.some(part => part === '..')) return null;
    return parts.filter(part => part && part !== '.').join('/');
  }
  function normalize(record) {
    const path = pathOf(record?.path);
    if (!path) return null;
    return {
      path,
      label: typeof record.label === 'string' ? record.label.slice(0, 240) : path.split('/').pop(),
      kind: record.kind === 'folder' ? 'folder' : 'file',
      status: ['ok', 'missing', 'unverified'].includes(record.status) ? record.status : 'unverified',
      updatedAt: Number.isFinite(record.updatedAt) ? record.updatedAt : 0,
    };
  }
  class FavoritesStore {
    constructor({storage, storageKey = 'lantern:favorites:v1', now = () => Date.now()} = {}) {
      this.storage = storage;
      this.storageKey = storageKey;
      this.now = now;
      this.items = new Map();
      this.warning = '';
      this.readOnly = false;
      try {
        const raw = this.storage?.getItem(this.storageKey);
        if (raw !== null && raw !== undefined) {
          const envelope = JSON.parse(raw);
          if (envelope?.version !== VERSION || !Array.isArray(envelope.items)) {
            this.warning = 'Favorites storage has an unsupported format; existing data was preserved. Changes cannot be saved.';
            this.readOnly = true;
          } else {
            for (const rawItem of envelope.items.slice(0, MAX_ITEMS)) {
              const item = normalize(rawItem);
              if (item) this.items.set(item.path, item);
            }
          }
        }
      } catch (_) { this.warning = 'Favorites storage unavailable or corrupted; existing data was preserved. Changes cannot be saved.'; this.readOnly = true; }
    }
    persist() {
      if (this.readOnly) return false;
      try {
        if (!this.storage) throw Error('Unavailable');
        this.storage.setItem(this.storageKey, JSON.stringify({version: VERSION, updatedAt: this.now(), items: this.list()}));
        return true;
      } catch (_) {
        this.warning = 'Favorites could not be saved on this device.';
        return false;
      }
    }
    list() { return Array.from(this.items.values()).map(item => ({...item})); }
    has(path) { const p = pathOf(path); return p !== null && this.items.has(p); }
    get(path) { const p = pathOf(path); const item = p === null ? null : this.items.get(p); return item ? {...item} : null; }
    add(path, attrs = {}) {
      const p = pathOf(path);
      if (!p || (this.items.size >= MAX_ITEMS && !this.items.has(p))) return false;
      const existing = this.items.get(p);
      if (existing) return false;
      this.items.set(p, normalize({...attrs, path: p, status: 'unverified', updatedAt: this.now()}));
      this.persist();
      return true;
    }
    remove(path) {
      const p = pathOf(path);
      const removed = p !== null && this.items.delete(p);
      if (removed) this.persist();
      return removed;
    }
    toggle(path, attrs = {}) { return this.has(path) ? !this.remove(path) : this.add(path, attrs); }
    mark(path, status, _details = {}) {
      const p = pathOf(path);
      if (!['ok', 'missing', 'unverified'].includes(status) || !this.items.has(p)) return false;
      this.items.set(p, {...this.items.get(p), status, updatedAt: this.now()});
      this.persist();
      return true;
    }
    markMissing(paths) {
      const values = Array.isArray(paths) ? paths : [paths];
      let changed = false;
      for (const path of values) {
        const p = pathOf(path);
        if (!p) continue;
        for (const key of this.items.keys()) {
          if (key === p || key.startsWith(p + '/')) {
            this.items.set(key, {...this.items.get(key), status: 'missing', updatedAt: this.now()});
            changed = true;
          }
        }
      }
      if (changed) this.persist();
      return changed;
    }
    updatePath(from, to) {
      const oldPath = pathOf(from), newPath = pathOf(to);
      if (!oldPath || !newPath || oldPath === newPath ||
          newPath.startsWith(oldPath + '/')) return false;
      const changes = this.list().filter(item => item.path === oldPath || item.path.startsWith(oldPath + '/'));
      if (!changes.length) return false;
      const oldPaths = new Set(changes.map(item => item.path));
      const destinations = changes.map(item => newPath + item.path.slice(oldPath.length));
      if (destinations.some(p => this.items.has(p) && !oldPaths.has(p))) return false;
      for (const item of changes) this.items.delete(item.path);
      changes.forEach((item, index) => {
        const path = destinations[index];
        this.items.set(path, {...item, path, label: item.path === oldPath ? path.split('/').pop() : item.label, status: 'unverified', updatedAt: this.now()});
      });
      this.persist();
      return true;
    }
  }

  let store = null;
  let adapter = {};
  let generation = 0;
  let active = false;
  let focusReturn = null;
  function $(id) { return document.getElementById(id); }
  function render() {
    const list = $('favoritesList'), status = $('favoritesStatus'), badge = $('favoritesBadge');
    if (!store) return;
    const items = store.list();
    if (badge) { badge.textContent = String(items.length); badge.hidden = !items.length; }
    if (status) status.textContent = store.warning || (items.length ? items.length + ' saved favorites' : 'No favorites saved.');
    if (!list) return;
    list.replaceChildren();
    for (const item of items) {
      const row = document.createElement('div');
      row.className = 'favorite-row';
      const open = document.createElement('button');
      open.type = 'button';
      open.textContent = item.label + (item.status !== 'ok' ? ' (' + item.status + ')' : '');
      open.title = item.path;
      open.disabled = item.status === 'missing';
      open.addEventListener('click', () => { adapter.navigate?.(item.path, item.kind); close(); });
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.textContent = 'Remove';
      remove.setAttribute('aria-label', 'Remove favorite ' + item.label);
      remove.addEventListener('click', () => { store.remove(item.path); render(); });
      row.append(open, remove);
      list.appendChild(row);
    }
  }
  async function verify() {
    if (!active || !store) return;
    const current = ++generation;
    for (const item of store.list()) {
      if (!active || current !== generation) break;
      try {
        const response = await fetch('/api/properties?p=' + encodeURIComponent(item.path), {cache: 'no-store'});
        if (!active || current !== generation) break;
        if (response.status === 404) store.mark(item.path, 'missing');
        else store.mark(item.path, response.ok ? 'ok' : 'unverified');
      } catch (_) {
        if (!active || current !== generation) break;
        store.mark(item.path, 'unverified');
      }
    }
    if (active && current === generation) render();
  }
  function close() {
    active = false;
    generation++;
    $('favoritesPanel')?.classList.remove('show');
    $('favoritesBackdrop')?.classList.remove('show');
    $('favoritesBtn')?.setAttribute('aria-expanded', 'false');
    try { focusReturn?.focus?.(); } catch (_) {}
  }
  function open() {
    if (!store) return;
    active = true;
    focusReturn = document.activeElement;
    $('favoritesPanel')?.classList.add('show');
    $('favoritesBackdrop')?.classList.add('show');
    $('favoritesBtn')?.setAttribute('aria-expanded', 'true');
    render();
    $('favoritesCloseBtn')?.focus?.();
    void verify();
  }
  function initialize(options = {}) {
    adapter = options;
    // APP root scopes browser-local favorites; never use a path outside the server's root.
    const root = String(options.root ?? window.APP?.rootId ?? window.APP?.rootName ?? '');
    const storageKey = 'lantern:favorites:v1:' + root;
    store = new FavoritesStore({storage: window.localStorage, storageKey});
    $('favoritesBtn')?.addEventListener('click', () => active ? close() : open());
    $('favoritesCloseBtn')?.addEventListener('click', close);
    $('favoritesBackdrop')?.addEventListener('click', close);
    document.addEventListener('keydown', event => {
      if (event.key === 'Escape' && active) { event.preventDefault(); close(); }
    });
    render();
    return store;
  }
  window.LanternFavorites = {
    FavoritesStore, initialize, open, close,
    toggle(path, attrs) { const value = store?.toggle(path, attrs); render(); return value; },
    updatePath(from, to) { const value = store?.updatePath(from, to); render(); return value; },
    markMissing(paths) { const value = store?.markMissing(paths); render(); return value; },
  };
})();
