(() => {
  'use strict';
  const VERSION = 1;
  const SORTS = ['name-asc','name-desc','mtime-desc','mtime-asc','size-desc','size-asc','type-asc','ext-asc'];
  const SCHEMA = {
    view: ['large','grid','list','details'],
    sort: SORTS,
    page_limit: {integer:true,min:1,max:1000},
    folders_first: {boolean:true},
    recursive_depth: ['0','1','2','3','all'],
    thumb_fit: ['contain','cover'],
    folder_preview: {boolean:true},
    preview_animation: ['none','fade','flip','slide'],
    preview_pane_enabled: {boolean:true},
    upload_conflict: ['ask','overwrite','rename','skip'],
    app_mode: ['explorer','gallery'],
    lang: ['en','vi'],
    density: ['compact','comfortable'],
  };
  const LEGACY = {
    view:'view', sort:'sort', page_limit:'page_limit', folders_first:'folders_first',
    recursive_depth:'recursive_depth', thumb_fit:'thumb_fit', folder_preview:'folder_preview',
    preview_animation:'preview_animation', preview_pane_enabled:'preview_pane_enabled',
    upload_conflict:'upload_conflict', app_mode:'app_mode', lang:'lang', density:'density',
  };
  function parse(key, value) {
    const spec = SCHEMA[key];
    if (!spec) return null;
    // REG-VIEW-TWO-ONLY: Large is retired; a stored 'large' loads as Grid.
    if (key === 'view' && value === 'large') return 'grid';
    if (Array.isArray(spec)) return typeof value === 'string' && spec.includes(value) ? value : null;
    if (spec.boolean) return value === true || value === 'true' ? true :
      (value === false || value === 'false' ? false : null);
    if (spec.integer) {
      const number = typeof value === 'number' ? value : (
        typeof value === 'string' && /^\d+$/.test(value) ? Number(value) : NaN);
      return Number.isSafeInteger(number) && number >= spec.min && number <= spec.max ? number : null;
    }
    return null;
  }
  class PreferencesStore {
    constructor({storage, storageKey = 'lantern:settings:v1'} = {}) {
      this.storage = storage;
      this.storageKey = storageKey;
      this.values = {};
      this.warning = '';
      this.readOnly = false;
      let raw = null;
      try { raw = storage?.getItem(storageKey) ?? null; }
      catch (_) { this.warning = 'Browser settings storage unavailable; using session-only preferences.'; }
      if (raw !== null) {
        try {
          const data = JSON.parse(raw);
          if (data?.version !== VERSION || !data.values || typeof data.values !== 'object' || Array.isArray(data.values)) {
            this.warning = 'Unsupported browser settings version; stored data was preserved.';
            this.readOnly = true;
          } else {
            for (const [key, value] of Object.entries(data.values)) {
              const clean = parse(key, value);
              if (clean !== null) this.values[key] = clean;
            }
            return;
          }
        } catch (_) {
          this.warning = 'Corrupt browser settings; original record was preserved.';
          this.readOnly = true;
        }
      }
      // Valid legacy settings can be migrated without deleting them.
      let migrated = false;
      for (const [key, legacy] of Object.entries(LEGACY)) {
        let value;
        try { value = storage?.getItem('lanDrive:' + legacy); }
        catch (_) { this.warning ||= 'Browser settings storage unavailable; using session-only preferences.'; break; }
        if (value === null || value === undefined) {
          if (key === 'page_limit') {
            try { value = storage?.getItem('lanDrive:limit'); }
            catch (_) { this.warning ||= 'Browser settings storage unavailable; using session-only preferences.'; }
          }
        }
        if (value === null || value === undefined) continue;
        const clean = parse(key, value);
        if (clean === null) continue;
        this.values[key] = clean;
        migrated = true;
      }
      if (migrated && !this.readOnly) this.persist();
    }
    get(key, fallback) {
      if (!Object.prototype.hasOwnProperty.call(this.values, key)) return fallback;
      return String(this.values[key]);
    }
    set(key, value) {
      const clean = parse(key, value);
      if (clean === null) return false;
      this.values[key] = clean;
      this.persist();
      return true;
    }
    persist() {
      if (this.readOnly) return false;
      try {
        if (!this.storage) throw Error('unavailable');
        this.storage.setItem(this.storageKey, JSON.stringify({
          version:VERSION, updatedAt:Date.now(), values:this.values,
        }));
        return true;
      } catch (_) {
        this.warning = 'Browser settings cannot be saved; current values are session-only.';
        return false;
      }
    }
  }

  let storage = null;
  let status = null;
  try { storage = window.localStorage; }
  catch (_) {}
  const root = String(window.APP?.rootId ?? window.APP?.rootName ?? '');
  const store = new PreferencesStore({storage, storageKey:'lantern:settings:v1:' + root});
  function renderStatus() {
    status = document.getElementById('settingsStatus');
    if (status) status.textContent = store.warning || 'Preferences stored in this browser only. Server settings are separate.';
  }
  renderStatus();
  window.LanternSettings = {
    PreferencesStore, store,
    get: (key, fallback) => store.get(key, fallback),
    set: (key, value) => { const result = store.set(key, value); renderStatus(); return result; },
    status: renderStatus,
  };
})();
