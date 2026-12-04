(() => {
  'use strict';

  const STORAGE_VERSION = 1;
  const STORAGE_KEY = `lantern:explorer-tabs:v${STORAGE_VERSION}`;
  const DEFAULT_MAX_TABS = 12;
  const MAX_HISTORY = 80;
  const MAX_QUERY = 1024;
  const SORTS = new Set([
    'name-asc', 'name-desc', 'mtime-desc', 'mtime-asc',
    'size-desc', 'size-asc', 'type-asc', 'ext-asc',
  ]);
  const VIEWS = new Set(['large', 'grid', 'list', 'details']);
  const DEPTHS = new Set(['0', '1', '2', '3', 'all']);
  const MEDIA_FILTERS = new Set(['all', 'image', 'video']);
  const APP_MODES = new Set(['explorer', 'gallery']);

  let adapter = null;
  let model = null;
  let initialized = false;
  let maxTabs = DEFAULT_MAX_TABS;
  let idCounter = 0;
  let domWired = false;
  let transition = Promise.resolve();

  function clone(value) {
    return JSON.parse(JSON.stringify(value));
  }

  function finiteNumber(value, fallback = 0) {
    const number = Number(value);
    return Number.isFinite(number) && number >= 0 ? number : fallback;
  }

  function boundedText(value, fallback = '', limit = 256) {
    const text = typeof value === 'string' ? value : fallback;
    return text.slice(0, limit);
  }

  function normalizePath(value, fallback = '') {
    const raw = boundedText(value, fallback, 8192).replace(/\\/g, '/');
    const parts = [];
    for (const component of raw.split('/')) {
      if (!component || component === '.') continue;
      if (component === '..' || component.includes('\0')) return normalizePath(fallback, '');
      parts.push(component);
    }
    return parts.join('/');
  }

  function fallbackTitle(path) {
    if (!path) return 'Root';
    const parts = path.split('/').filter(Boolean);
    return parts[parts.length - 1] || 'Root';
  }

  function titleForPath(path) {
    try {
      const title = adapter?.titleForPath?.(path);
      if (typeof title === 'string' && title.trim()) return title.trim().slice(0, 160);
    } catch (_) {}
    return fallbackTitle(path);
  }

  function createId() {
    idCounter += 1;
    try {
      const generated = window.crypto?.randomUUID?.();
      if (generated) return `explorer-${generated}`;
    } catch (_) {}
    return `explorer-${Date.now().toString(36)}-${idCounter.toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
  }

  function normalizeHistory(rawHistory, path) {
    const output = [];
    const values = Array.isArray(rawHistory) ? rawHistory.slice(-MAX_HISTORY) : [];
    for (const value of values) {
      const normalized = normalizePath(value, '');
      if (output.length && output[output.length - 1] === normalized) continue;
      output.push(normalized);
    }
    if (!output.length) output.push(path);
    return output;
  }

  function normalizeTab(raw, fallback = {}) {
    const safeFallback = fallback && typeof fallback === 'object' ? fallback : {};
    const path = normalizePath(raw?.path, normalizePath(safeFallback.path, ''));
    const navHistory = normalizeHistory(raw?.navHistory ?? safeFallback.navHistory, path);
    let navIndex = Number(raw?.navIndex ?? safeFallback.navIndex);
    if (!Number.isInteger(navIndex)) navIndex = navHistory.length - 1;
    navIndex = Math.max(0, Math.min(navHistory.length - 1, navIndex));
    if (navHistory[navIndex] !== path) {
      const existing = navHistory.lastIndexOf(path);
      if (existing >= 0) navIndex = existing;
      else {
        navHistory.push(path);
        if (navHistory.length > MAX_HISTORY) navHistory.shift();
        navIndex = navHistory.length - 1;
      }
    }
    const requestedTitle = boundedText(raw?.title, '', 160).trim();
    const id = boundedText(raw?.id, '', 160).trim() || createId();
    const sort = SORTS.has(raw?.sort) ? raw.sort : (SORTS.has(safeFallback.sort) ? safeFallback.sort : 'name-asc');
    const view = VIEWS.has(raw?.view) ? raw.view : (VIEWS.has(safeFallback.view) ? safeFallback.view : 'grid');
    const recursiveDepth = DEPTHS.has(String(raw?.recursiveDepth))
      ? String(raw.recursiveDepth)
      : (DEPTHS.has(String(safeFallback.recursiveDepth)) ? String(safeFallback.recursiveDepth) : '0');
    const mediaFilter = MEDIA_FILTERS.has(raw?.mediaFilter)
      ? raw.mediaFilter
      : (MEDIA_FILTERS.has(safeFallback.mediaFilter) ? safeFallback.mediaFilter : 'all');
    const appMode = APP_MODES.has(raw?.appMode)
      ? raw.appMode
      : (APP_MODES.has(safeFallback.appMode) ? safeFallback.appMode : 'explorer');
    return {
      id,
      path,
      title: requestedTitle || titleForPath(path),
      navHistory,
      navIndex,
      sort,
      view,
      query: boundedText(raw?.query, boundedText(safeFallback.query, '', MAX_QUERY), MAX_QUERY),
      recursiveDepth,
      foldersFirst: raw?.foldersFirst === undefined
        ? safeFallback.foldersFirst !== false
        : Boolean(raw.foldersFirst),
      mediaFilter,
      appMode,
      showHidden: raw?.showHidden === undefined
        ? Boolean(safeFallback.showHidden)
        : Boolean(raw.showHidden),
      scrollY: finiteNumber(raw?.scrollY, finiteNumber(safeFallback.scrollY, 0)),
      gridScrollTop: finiteNumber(raw?.gridScrollTop, finiteNumber(safeFallback.gridScrollTop, 0)),
    };
  }

  function normalizeModel(raw, currentState) {
    if (!raw || raw.version !== STORAGE_VERSION || !Array.isArray(raw.tabs)) return null;
    const tabs = [];
    const ids = new Set();
    for (const candidate of raw.tabs.slice(0, maxTabs)) {
      const tab = normalizeTab(candidate, currentState);
      if (ids.has(tab.id)) tab.id = createId();
      ids.add(tab.id);
      tabs.push(tab);
    }
    if (!tabs.length) return null;
    const activeId = ids.has(raw.activeId) ? raw.activeId : tabs[0].id;
    return { version: STORAGE_VERSION, activeId, tabs };
  }

  function readStored(currentState) {
    try {
      const raw = window.sessionStorage?.getItem(STORAGE_KEY);
      if (!raw) return null;
      return normalizeModel(JSON.parse(raw), currentState);
    } catch (_) {
      return null;
    }
  }

  function persist() {
    if (!model) return;
    try {
      window.sessionStorage?.setItem(STORAGE_KEY, JSON.stringify(model));
    } catch (_) {}
  }

  function activeIndex() {
    if (!model) return -1;
    return model.tabs.findIndex(tab => tab.id === model.activeId);
  }

  function activeTabInternal() {
    const index = activeIndex();
    return index >= 0 ? model.tabs[index] : null;
  }

  function snapshot() {
    return model ? clone(model) : { version: STORAGE_VERSION, activeId: '', tabs: [] };
  }

  function activeTab() {
    const tab = activeTabInternal();
    return tab ? clone(tab) : null;
  }

  function captureActive({ renderTabs = false } = {}) {
    const current = activeTabInternal();
    if (!current || !adapter?.captureState) return current;
    let captured;
    try {
      captured = adapter.captureState();
    } catch (_) {
      return current;
    }
    const next = normalizeTab({ ...current, ...(captured || {}), id: current.id }, current);
    const changedLabel = next.path !== current.path || next.title !== current.title;
    model.tabs[activeIndex()] = next;
    persist();
    if (renderTabs || changedLabel) render();
    return next;
  }

  function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, char => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[char]));
  }

  function render() {
    if (!model) return;
    const list = document.getElementById('explorerTabsList');
    const select = document.getElementById('explorerTabSelect');
    const closeCurrent = document.getElementById('explorerTabCloseBtn');
    const duplicate = document.getElementById('explorerTabDuplicateBtn');
    const create = document.getElementById('explorerTabNewBtn');
    if (list) {
      list.innerHTML = model.tabs.map(tab => {
        const selected = tab.id === model.activeId;
        const label = escapeHtml(tab.title || titleForPath(tab.path));
        const fullPath = escapeHtml(tab.path ? `/${tab.path}` : '/');
        const id = escapeHtml(tab.id);
        return `<div class="explorer-tab${selected ? ' active' : ''}" data-tab-id="${id}">`
          + `<button type="button" class="explorer-tab-main" role="tab" id="explorer-tab-${id}" data-tab-switch="${id}" aria-selected="${selected ? 'true' : 'false'}" tabindex="${selected ? '0' : '-1'}" title="${fullPath}">`
          + `<span class="explorer-tab-icon" aria-hidden="true">&#128193;</span><span class="explorer-tab-label">${label}</span></button>`
          + `<button type="button" class="explorer-tab-inline-close" data-tab-close="${id}" aria-label="Close ${label}" title="Close tab"${model.tabs.length === 1 ? ' disabled' : ''}>&#10005;</button>`
          + `</div>`;
      }).join('');
      const activeButton = list.querySelector?.('[role="tab"][aria-selected="true"]');
      activeButton?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
    }
    if (select) {
      select.innerHTML = model.tabs.map(tab => {
        const id = escapeHtml(tab.id);
        const title = escapeHtml(tab.title || titleForPath(tab.path));
        return `<option value="${id}"${tab.id === model.activeId ? ' selected' : ''}>${title}</option>`;
      }).join('');
      select.value = model.activeId;
    }
    if (closeCurrent) closeCurrent.disabled = model.tabs.length <= 1;
    const atLimit = model.tabs.length >= maxTabs;
    if (duplicate) duplicate.disabled = atLimit;
    if (create) create.disabled = atLimit;
    const bar = document.getElementById('explorerTabsBar');
    if (bar) bar.dataset.tabCount = String(model.tabs.length);
  }

  function enqueue(action) {
    const run = transition.then(action, action);
    transition = run.catch(() => {});
    return run;
  }

  async function restoreTab(tab, meta) {
    if (!adapter?.restoreState) return true;
    try {
      return (await adapter.restoreState(clone(tab), { ...meta })) !== false;
    } catch (error) {
      try { adapter.onError?.(error); } catch (_) {}
      return false;
    }
  }

  function switchRelative(delta) {
    if (!model || model.tabs.length < 2) return Promise.resolve(activeTab());
    const index = activeIndex();
    const next = (index + delta + model.tabs.length) % model.tabs.length;
    return switchTab(model.tabs[next].id, { focus: true });
  }

  function wireDom() {
    if (domWired) return;
    domWired = true;
    const list = document.getElementById('explorerTabsList');
    const select = document.getElementById('explorerTabSelect');
    const closeCurrent = document.getElementById('explorerTabCloseBtn');
    const duplicate = document.getElementById('explorerTabDuplicateBtn');
    const create = document.getElementById('explorerTabNewBtn');
    list?.addEventListener('click', event => {
      const close = event.target?.closest?.('[data-tab-close]');
      if (close) {
        event.preventDefault();
        event.stopPropagation();
        void closeTab(close.dataset.tabClose, { focus: true });
        return;
      }
      const trigger = event.target?.closest?.('[data-tab-switch]');
      if (trigger) void switchTab(trigger.dataset.tabSwitch, { focus: true });
    });
    list?.addEventListener('keydown', event => {
      if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
        event.preventDefault();
        void switchRelative(event.key === 'ArrowLeft' ? -1 : 1);
      } else if (event.key === 'Home' || event.key === 'End') {
        event.preventDefault();
        const target = event.key === 'Home' ? model?.tabs[0] : model?.tabs[model.tabs.length - 1];
        if (target) void switchTab(target.id, { focus: true });
      } else if (event.key === 'Delete') {
        event.preventDefault();
        void closeTab(model?.activeId, { focus: true });
      }
    });
    select?.addEventListener('change', () => void switchTab(select.value, { focus: true }));
    closeCurrent?.addEventListener('click', () => void closeTab(model?.activeId, { focus: true }));
    duplicate?.addEventListener('click', () => void duplicateActive({ focus: true }));
    create?.addEventListener('click', () => void newTab({ focus: true }));
    window.addEventListener('pagehide', () => captureActive({ renderTabs: false }));
  }

  async function initialize(nextAdapter, options = {}) {
    if (!nextAdapter || typeof nextAdapter.captureState !== 'function') {
      throw new TypeError('Explorer tabs require captureState()');
    }
    if (typeof nextAdapter.restoreState !== 'function') {
      throw new TypeError('Explorer tabs require restoreState()');
    }
    adapter = nextAdapter;
    maxTabs = Math.max(1, Math.min(32, Number(options.maxTabs || DEFAULT_MAX_TABS)));
    if (initialized) return { restored: false, ...snapshot() };
    initialized = true;
    const current = normalizeTab(adapter.captureState() || {}, {});
    const stored = readStored(current);
    if (stored) model = stored;
    else model = { version: STORAGE_VERSION, activeId: current.id, tabs: [current] };
    wireDom();
    render();
    persist();
    if (!stored) return { restored: false, ...snapshot() };

    const target = activeTabInternal();
    const restored = await restoreTab(target, { initial: true, reason: 'reload' });
    if (!restored) {
      // A failed restore may already have applied filters/history before the
      // folder request failed. Restore the server-rendered tab before falling
      // back so model, URL and visible content stay aligned.
      await restoreTab(current, { initial: true, reason: 'reload-rollback' });
      model = { version: STORAGE_VERSION, activeId: current.id, tabs: [current] };
      persist();
      render();
      return { restored: false, ...snapshot() };
    }
    captureActive({ renderTabs: true });
    return { restored: true, ...snapshot() };
  }

  function syncActive(options = {}) {
    if (!initialized || !model) return null;
    return clone(captureActive({ renderTabs: options.render !== false }));
  }

  function switchTab(id, options = {}) {
    return enqueue(async () => {
      if (!model) return null;
      const targetIndex = model.tabs.findIndex(tab => tab.id === id);
      if (targetIndex < 0) return null;
      if (model.activeId === id) {
        if (options.focus) document.getElementById(`explorer-tab-${id}`)?.focus?.();
        return activeTab();
      }
      const previous = captureActive({ renderTabs: false });
      const target = model.tabs[targetIndex];
      const restored = await restoreTab(target, { initial: false, reason: 'switch' });
      if (!restored) {
        // Keep the active identity unchanged until navigation succeeds. The
        // rollback also reverses partially applied filter/history state.
        if (previous) await restoreTab(previous, { initial: false, reason: 'switch-rollback' });
        persist();
        render();
        if (options.focus && previous) {
          document.getElementById(`explorer-tab-${previous.id}`)?.focus?.();
        }
        return null;
      }
      model.activeId = id;
      captureActive({ renderTabs: true });
      if (options.focus) document.getElementById(`explorer-tab-${id}`)?.focus?.();
      return activeTab();
    });
  }

  function openPath(path, options = {}) {
    return enqueue(async () => {
      if (!model) return null;
      if (model.tabs.length >= maxTabs) throw new Error(`Explorer tab limit reached (${maxTabs})`);
      const current = captureActive({ renderTabs: false }) || normalizeTab({}, {});
      const cleanPath = normalizePath(path, current.path);
      const duplicate = Boolean(options.duplicate);
      const tab = normalizeTab({
        ...current,
        id: createId(),
        path: cleanPath,
        title: titleForPath(cleanPath),
        navHistory: duplicate ? current.navHistory : [cleanPath],
        navIndex: duplicate ? current.navIndex : 0,
        query: duplicate || options.preserveSearch ? current.query : '',
        scrollY: duplicate ? current.scrollY : 0,
        gridScrollTop: duplicate ? current.gridScrollTop : 0,
      }, current);
      model.tabs.push(tab);
      persist();
      render();
      if (options.activate === false) return clone(tab);
      const restored = await restoreTab(tab, {
        initial: false,
        reason: duplicate ? 'duplicate' : 'new',
      });
      if (!restored) {
        await restoreTab(current, { initial: false, reason: 'new-rollback' });
        model.tabs = model.tabs.filter(item => item.id !== tab.id);
        model.activeId = current.id;
        persist();
        render();
        return null;
      }
      model.activeId = tab.id;
      captureActive({ renderTabs: true });
      if (options.focus) document.getElementById(`explorer-tab-${tab.id}`)?.focus?.();
      return clone(activeTabInternal());
    });
  }

  function newTab(options = {}) {
    const current = activeTabInternal();
    const requestedPath = options.path === undefined ? (current?.path || '') : options.path;
    return openPath(requestedPath, { ...options, duplicate: false });
  }

  function duplicateActive(options = {}) {
    const current = activeTabInternal();
    if (!current) return Promise.resolve(null);
    return openPath(current.path, { ...options, duplicate: true, preserveSearch: true });
  }

  function closeTab(id, options = {}) {
    return enqueue(async () => {
      if (!model || model.tabs.length <= 1) return false;
      const index = model.tabs.findIndex(tab => tab.id === id);
      if (index < 0) return false;
      const wasActive = model.activeId === id;
      if (!wasActive) {
        model.tabs.splice(index, 1);
        persist();
        render();
        return true;
      }

      const current = captureActive({ renderTabs: false });
      const nextIndex = index < model.tabs.length - 1 ? index + 1 : index - 1;
      const next = model.tabs[nextIndex];
      const restored = await restoreTab(next, { initial: false, reason: 'close' });
      if (!restored) {
        if (current) await restoreTab(current, { initial: false, reason: 'close-rollback' });
        persist();
        render();
        if (options.focus && current) {
          document.getElementById(`explorer-tab-${current.id}`)?.focus?.();
        }
        return false;
      }

      model.tabs.splice(index, 1);
      model.activeId = next.id;
      captureActive({ renderTabs: true });
      if (options.focus) document.getElementById(`explorer-tab-${model.activeId}`)?.focus?.();
      return true;
    });
  }

  window.LanternExplorerTabs = {
    STORAGE_VERSION,
    storageKey: STORAGE_KEY,
    initialize,
    snapshot,
    activeTab,
    syncActive,
    switchTab,
    openPath,
    newTab,
    duplicateActive,
    closeTab,
  };
})();
