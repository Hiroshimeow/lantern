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

  const PANE_MODES = new Set(['preview', 'visual', 'source']);
  const PANE_LIMIT = 3;

  const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
  function makePaneId() {
    const native = window.crypto?.randomUUID?.();
    if (UUID_V4.test(native)) return native.toLowerCase();
    const bytes = new Uint8Array(16);
    if (window.crypto?.getRandomValues) {
      window.crypto.getRandomValues(bytes);
    } else {
      // Pane ids are local UI identity, not security tokens. crypto is
      // unavailable in insecure contexts (e.g. Lantern over LAN http), and
      // tabs must still initialize there.
      for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256);
    }
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = [...bytes].map(b => b.toString(16).padStart(2, '0')).join('');
    return [hex.slice(0,8),hex.slice(8,12),hex.slice(12,16),hex.slice(16,20),hex.slice(20)].join('-');
  }

  function normalizePane(raw = {}, fallback = {}) {
    const path = normalizePath(raw.path, fallback.path || '');
    const history = normalizeHistory(raw.history, path);
    const index = Number.isInteger(raw.historyIndex)
      ? Math.max(0, Math.min(history.length - 1, raw.historyIndex))
      : history.length - 1;
    const locations = raw.locations && typeof raw.locations === 'object' ? clone(raw.locations) : {};
    return {
      paneInstanceId: UUID_V4.test(raw.paneInstanceId)
        ? raw.paneInstanceId.toLowerCase() : makePaneId(),
      path, documentId: path, history, historyIndex: index,
      mode: PANE_MODES.has(raw.mode) ? raw.mode : 'preview',
      sourceRevision: boundedText(raw.sourceRevision, '', 256),
      draft: raw.draft && typeof raw.draft === 'object' ? clone(raw.draft) : null,
      selection: raw.selection && typeof raw.selection === 'object' ? clone(raw.selection) : null,
      caret: raw.caret && typeof raw.caret === 'object' ? clone(raw.caret) : null,
      focus: boundedText(raw.focus, '', 128),
      scroll: raw.scroll && typeof raw.scroll === 'object' ? clone(raw.scroll) : {},
      sort: SORTS.has(raw.sort) ? raw.sort : 'name-asc',
      generation: Number.isSafeInteger(raw.generation) && raw.generation >= 0 ? raw.generation : 0,
      locations,
    };
  }

  function normalizePanes(raw, fallbackPath) {
    const result = [];
    const ids = new Set();
    const supplied = Array.isArray(raw) && raw.length ? raw.slice(0, PANE_LIMIT) : [{path:fallbackPath}];
    for (const value of supplied) {
      const pane = normalizePane(value);
      if (ids.has(pane.paneInstanceId)) pane.paneInstanceId = makePaneId();
      ids.add(pane.paneInstanceId);
      result.push(pane);
    }
    return result;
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
    const canonicalView = (value) => (value === 'large' ? 'grid' : value); // REG-VIEW-TWO-ONLY
    const view = VIEWS.has(raw?.view) ? canonicalView(raw.view) : (VIEWS.has(safeFallback.view) ? canonicalView(safeFallback.view) : 'grid');
    const recursiveDepth = DEPTHS.has(String(raw?.recursiveDepth))
      ? String(raw.recursiveDepth)
      : (DEPTHS.has(String(safeFallback.recursiveDepth)) ? String(safeFallback.recursiveDepth) : '0');
    const mediaFilter = MEDIA_FILTERS.has(raw?.mediaFilter)
      ? raw.mediaFilter
      : (MEDIA_FILTERS.has(safeFallback.mediaFilter) ? safeFallback.mediaFilter : 'all');
    const appMode = APP_MODES.has(raw?.appMode)
      ? raw.appMode
      : (APP_MODES.has(safeFallback.appMode) ? safeFallback.appMode : 'explorer');
    const panes = normalizePanes(raw?.panes ?? safeFallback.panes, path);
    const activePaneId = panes.some(pane => pane.paneInstanceId === raw?.activePaneId)
      ? raw.activePaneId : (panes.some(pane => pane.paneInstanceId === safeFallback.activePaneId)
        ? safeFallback.activePaneId : panes[0].paneInstanceId);
    return {
      id, tabId: id, panes, activePaneId,
      closedPanes: Array.isArray(raw?.closedPanes) ? clone(raw.closedPanes).slice(-8) : [],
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
    if (typeof window.CustomEvent === 'function' && typeof window.dispatchEvent === 'function') {
      window.dispatchEvent(new window.CustomEvent('lantern:explorer-tabs-updated'));
    }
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
          + `<button type="button" class="explorer-tab-inline-close" data-tab-close="${id}" aria-label="Close ${label}" title="${model.tabs.length === 1 ? 'Close tab (opens a fresh Root tab)' : 'Close tab'}">&#10005;</button>`
          + `</div>`;
      }).join('');
      const activeButton = list.querySelector?.('[role="tab"][aria-selected="true"]');
      if (activeButton) {
        const listRect = list.getBoundingClientRect();
        const activeRect = activeButton.getBoundingClientRect();
        if (activeRect.left < listRect.left) list.scrollLeft -= listRect.left - activeRect.left;
        else if (activeRect.right > listRect.right) list.scrollLeft += activeRect.right - listRect.right;
      }
    }
    if (select) {
      select.innerHTML = model.tabs.map(tab => {
        const id = escapeHtml(tab.id);
        const title = escapeHtml(tab.title || titleForPath(tab.path));
        return `<option value="${id}"${tab.id === model.activeId ? ' selected' : ''}>${title}</option>`;
      }).join('');
      select.value = model.activeId;
    }
    if (closeCurrent) {
      // Phone only (the tab list is a select there): desktop tabs close with their own x.
      closeCurrent.disabled = model.tabs.length === 0;
      closeCurrent.title = model.tabs.length === 1 ? 'Close tab (opens a fresh Root tab)' : 'Close tab';
    }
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
    // Middle click closes the tab under the pointer, like a browser tab.
    list?.addEventListener('mousedown', event => { if (event.button === 1) event.preventDefault(); });
    list?.addEventListener('auxclick', event => {
      const tab = event.button === 1 ? event.target?.closest?.('[data-tab-id]') : null;
      if (tab) { event.preventDefault(); void closeTab(tab.dataset.tabId, { focus: true }); }
    });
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
        panes: duplicate ? current.panes.map(pane => ({
          ...clone(pane), paneInstanceId: makePaneId(), generation: 0,
          draft: null, sourceRevision: '', selection: null, caret: null,
          focus: '', locations: {},
        })) : [{path:cleanPath}],
        activePaneId: '',
        closedPanes: [],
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
      if (!model || !model.tabs.length) return false;
      const index = model.tabs.findIndex(tab => tab.id === id);
      if (index < 0) return false;
      if (model.tabs.length === 1) {
        // Closing the last tab resets to a fresh Root tab (display prefs
        // kept; path/history/search/panes cleared) instead of doing
        // nothing. A failed restore rolls back to the tab being closed.
        const current = captureActive({ renderTabs: false }) || model.tabs[0];
        const fresh = normalizeTab({
          id: createId(),
          path: '',
          title: titleForPath(''),
          navHistory: [''],
          navIndex: 0,
          panes: [{ path: '' }],
          activePaneId: '',
          closedPanes: [],
          query: '',
          recursiveDepth: '0',
          scrollY: 0,
          gridScrollTop: 0,
          sort: current.sort,
          view: current.view,
          foldersFirst: current.foldersFirst,
          mediaFilter: current.mediaFilter,
          appMode: current.appMode,
          showHidden: current.showHidden,
        }, {});
        const restored = await restoreTab(fresh, { initial: false, reason: 'close-last' });
        if (!restored) {
          await restoreTab(current, { initial: false, reason: 'close-last-rollback' });
          persist();
          render();
          if (options.focus) {
            document.getElementById(`explorer-tab-${current.id}`)?.focus?.();
          }
          return false;
        }
        model.tabs = [fresh];
        model.activeId = fresh.id;
        captureActive({ renderTabs: true });
        if (options.focus) document.getElementById(`explorer-tab-${fresh.id}`)?.focus?.();
        return true;
      }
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

  function findTab(tabId = null) {
    if (!model) return null;
    return tabId ? model.tabs.find(tab => tab.id === tabId) || null : activeTabInternal();
  }

  function findPane(paneId, tabId = null) {
    const tab = findTab(tabId);
    return tab?.panes.find(pane => pane.paneInstanceId === paneId) || null;
  }

  function openPane(options = {}) {
    const tab = activeTabInternal();
    if (!tab || tab.panes.length >= PANE_LIMIT) return null;
    const pane = normalizePane({path: options.path ?? tab.path});
    tab.panes.push(pane);
    tab.activePaneId = pane.paneInstanceId;
    persist();
    return clone(pane);
  }

  function setActivePane(paneId) {
    const tab = activeTabInternal();
    if (!findPane(paneId) || !tab) return false;
    tab.activePaneId = paneId;
    persist();
    return true;
  }

  function setPaneState(paneId, changes = {}, tabId = null) {
    const pane = findPane(paneId, tabId);
    if (!pane || typeof changes !== 'object' || changes === null) return null;
    const {paneInstanceId, documentId, path, history, historyIndex, generation, ...local} = changes;
    const changesRender = (local.mode && local.mode !== pane.mode)
      || (local.sourceRevision !== undefined && local.sourceRevision !== pane.sourceRevision)
      || (local.draft !== undefined && JSON.stringify(local.draft) !== JSON.stringify(pane.draft))
      || (local.sort && local.sort !== pane.sort);
    const scroll = local.scroll && typeof local.scroll === 'object'
      ? { ...pane.scroll, ...local.scroll } : pane.scroll;
    Object.assign(pane, normalizePane({
      ...pane, ...local, scroll, paneInstanceId: pane.paneInstanceId,
      path: pane.path, history: pane.history, historyIndex: pane.historyIndex,
      generation: pane.generation + (changesRender ? 1 : 0),
    }));
    persist();
    return clone(pane);
  }

  function navigatePane(paneId, path, options = {}) {
    const pane = findPane(paneId);
    if (!pane) return null;
    pane.locations[pane.path] = clone({
      mode: pane.mode, sourceRevision: pane.sourceRevision, draft: pane.draft,
      selection: pane.selection, caret: pane.caret, focus: pane.focus,
      scroll: pane.scroll, sort: pane.sort,
    });
    let next;
    if (Number.isInteger(options.historyIndex)) {
      pane.historyIndex = Math.max(0, Math.min(pane.history.length - 1, options.historyIndex));
      next = pane.history[pane.historyIndex];
    } else {
      next = normalizePath(path);
      if (pane.path !== next) {
        pane.history = pane.history.slice(0, pane.historyIndex + 1);
        pane.history.push(next);
        pane.historyIndex = pane.history.length - 1;
      }
    }
    if (next !== pane.path) {
      pane.path = next;
      pane.documentId = next;
      Object.assign(pane, {
        mode:'preview', sourceRevision:'', draft:null, selection:null,
        caret:null, focus:'', scroll:{},
      }, clone(pane.locations[next] || {}));
      pane.generation++;
    }
    persist();
    return clone(pane);
  }

  function closePane(paneId) {
    const tab = activeTabInternal();
    if (!tab || tab.panes.length <= 1) return false;
    const index = tab.panes.findIndex(pane => pane.paneInstanceId === paneId);
    if (index < 0) return false;
    const [pane] = tab.panes.splice(index, 1);
    tab.closedPanes.push(clone(pane));
    tab.closedPanes = tab.closedPanes.slice(-8);
    if (tab.activePaneId === paneId) tab.activePaneId = tab.panes[0].paneInstanceId;
    persist();
    return true;
  }

  function reopenPane(paneId) {
    const tab = activeTabInternal();
    if (!tab || tab.panes.length >= PANE_LIMIT) return null;
    const index = tab.closedPanes.findIndex(pane => pane.paneInstanceId === paneId);
    if (index < 0) return null;
    const [raw] = tab.closedPanes.splice(index, 1);
    const pane = normalizePane(raw);
    pane.generation++;
    tab.panes.push(pane);
    tab.activePaneId = pane.paneInstanceId;
    persist();
    return clone(pane);
  }

  function paneRequestIdentity(paneId, tabId = null) {
    const tab = findTab(tabId);
    const pane = findPane(paneId, tab?.id);
    return tab && pane ? {
      tabId:tab.id, paneInstanceId:pane.paneInstanceId,
      documentId:pane.documentId, generation:pane.generation,
      sourceRevision:pane.sourceRevision,
    } : null;
  }

  function paneResponseMatches(identity) {
    if (!identity || !findTab(identity.tabId)) return false;
    const current = paneRequestIdentity(identity.paneInstanceId, identity.tabId);
    return Boolean(current && Object.keys(current).every(key => current[key] === identity[key]));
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
    openPane,
    setActivePane,
    setPaneState,
    navigatePane,
    closePane,
    reopenPane,
    paneRequestIdentity,
    paneResponseMatches,
  };
})();
