/* Lantern Explorer split-pane state and secondary-pane runtime. */
(() => {
  'use strict';

  const STORAGE_VERSION = 1;
  const STORAGE_KEY = 'lantern.explorer.split.v1';
  const VIEWS = new Set(['grid', 'large', 'list', 'details']);
  const SORTS = new Set([
    'name-asc', 'name-desc', 'mtime-desc', 'mtime-asc',
    'size-desc', 'size-asc', 'type-asc', 'ext-asc',
  ]);

  function cleanPath(value) {
    return String(value || '').replace(/\\/g, '/').replace(/^\/+|\/+$/g, '');
  }

  function uniquePaths(values) {
    const seen = new Set();
    const result = [];
    for (const value of values || []) {
      const path = cleanPath(value);
      if (!path || seen.has(path)) continue;
      seen.add(path);
      result.push(path);
    }
    return result;
  }

  function clone(value) {
    return JSON.parse(JSON.stringify(value));
  }

  function titleForPath(path) {
    const clean = cleanPath(path);
    if (!clean) return 'Root';
    const parts = clean.split('/');
    return parts[parts.length - 1] || 'Root';
  }

  function defaultSecondary(path = '') {
    const clean = cleanPath(path);
    return {
      path: clean,
      title: titleForPath(clean),
      history: [clean],
      historyIndex: 0,
      sort: 'name-asc',
      view: 'grid',
      query: '',
      selection: [],
      scrollTop: 0,
      locations: { [clean]: { selection: [], scrollTop: 0 } },
    };
  }

  function normalizeSecondary(raw, fallbackPath = '') {
    const fallback = defaultSecondary(fallbackPath);
    const source = raw && typeof raw === 'object' ? raw : {};
    let history = Array.isArray(source.history)
      ? source.history.map(cleanPath)
      : fallback.history;
    if (!history.length) history = fallback.history;
    let historyIndex = Number.isInteger(source.historyIndex)
      ? source.historyIndex
      : history.length - 1;
    historyIndex = Math.max(0, Math.min(history.length - 1, historyIndex));
    const path = cleanPath(source.path === undefined ? history[historyIndex] : source.path);
    if (history[historyIndex] !== path) {
      history = history.slice(0, historyIndex + 1);
      history.push(path);
      historyIndex = history.length - 1;
    }
    const locations = {};
    if (source.locations && typeof source.locations === 'object') {
      for (const [rawPath, rawState] of Object.entries(source.locations)) {
        const key = cleanPath(rawPath);
        const value = rawState && typeof rawState === 'object' ? rawState : {};
        locations[key] = {
          selection: uniquePaths(value.selection),
          scrollTop: Math.max(0, Number(value.scrollTop || 0)),
        };
      }
    }
    const currentSelection = uniquePaths(source.selection);
    const currentScrollTop = Math.max(0, Number(source.scrollTop || 0));
    locations[path] = {
      selection: currentSelection,
      scrollTop: currentScrollTop,
    };
    return {
      path,
      title: titleForPath(path),
      history,
      historyIndex,
      sort: SORTS.has(source.sort) ? source.sort : fallback.sort,
      view: VIEWS.has(source.view) ? source.view : fallback.view,
      query: String(source.query || ''),
      selection: currentSelection,
      scrollTop: currentScrollTop,
      locations,
    };
  }

  class SplitPaneModel {
    constructor(options = {}) {
      this.storage = options.storage || window.sessionStorage;
      this.storageKey = String(options.storageKey || STORAGE_KEY);
      this.state = {
        version: STORAGE_VERSION,
        open: false,
        activePane: 'A',
        secondary: defaultSecondary(options.secondaryPath || ''),
      };
      this._restore();
    }

    _restore() {
      let parsed = null;
      try {
        const raw = this.storage?.getItem?.(this.storageKey);
        parsed = raw ? JSON.parse(raw) : null;
      } catch (_) {
        parsed = null;
      }
      if (!parsed || parsed.version !== STORAGE_VERSION) return;
      this.state = {
        version: STORAGE_VERSION,
        open: Boolean(parsed.open),
        activePane: parsed.activePane === 'B' ? 'B' : 'A',
        secondary: normalizeSecondary(parsed.secondary),
      };
    }

    snapshot() {
      return clone(this.state);
    }

    persist() {
      try {
        this.storage?.setItem?.(this.storageKey, JSON.stringify(this.state));
      } catch (_) {}
      return this.snapshot();
    }

    open(path, primaryPath = '') {
      const target = cleanPath(path === undefined ? primaryPath : path);
      this.state.open = true;
      this.state.secondary = defaultSecondary(target);
      this.persist();
      return this.snapshot();
    }

    close() {
      this.state.open = false;
      this.state.activePane = 'A';
      this.persist();
      return this.snapshot();
    }

    setActivePane(pane) {
      this.state.activePane = pane === 'B' ? 'B' : 'A';
      this.persist();
      return this.state.activePane;
    }

    navigateSecondary(path, options = {}) {
      const target = cleanPath(path);
      const secondary = this.state.secondary;
      secondary.locations ||= {};
      secondary.locations[secondary.path] = {
        selection: uniquePaths(secondary.selection),
        scrollTop: Math.max(0, Number(secondary.scrollTop || 0)),
      };
      if (Number.isInteger(options.historyIndex)) {
        const index = Math.max(0, Math.min(secondary.history.length - 1, options.historyIndex));
        secondary.historyIndex = index;
        secondary.path = cleanPath(secondary.history[index]);
      } else if (options.replace) {
        secondary.history[secondary.historyIndex] = target;
        secondary.path = target;
      } else if (secondary.path !== target) {
        secondary.history = secondary.history.slice(0, secondary.historyIndex + 1);
        secondary.history.push(target);
        secondary.historyIndex = secondary.history.length - 1;
        secondary.path = target;
      }
      secondary.title = titleForPath(secondary.path);
      const restored = secondary.locations[secondary.path];
      secondary.selection = uniquePaths(restored?.selection);
      secondary.scrollTop = Math.max(0, Number(restored?.scrollTop || 0));
      this.persist();
      return secondary.path;
    }

    backSecondary() {
      if (this.state.secondary.historyIndex <= 0) return null;
      return this.navigateSecondary('', {
        historyIndex: this.state.secondary.historyIndex - 1,
      });
    }

    forwardSecondary() {
      const secondary = this.state.secondary;
      if (secondary.historyIndex >= secondary.history.length - 1) return null;
      return this.navigateSecondary('', {
        historyIndex: secondary.historyIndex + 1,
      });
    }

    parentSecondary() {
      const path = this.state.secondary.path;
      if (!path) return '';
      return this.navigateSecondary(path.split('/').slice(0, -1).join('/'));
    }

    setSecondaryOptions(options = {}) {
      const secondary = this.state.secondary;
      if (SORTS.has(options.sort)) secondary.sort = options.sort;
      if (VIEWS.has(options.view)) secondary.view = options.view;
      if (Object.prototype.hasOwnProperty.call(options, 'query')) {
        secondary.query = String(options.query || '');
      }
      if (Object.prototype.hasOwnProperty.call(options, 'scrollTop')) {
        secondary.scrollTop = Math.max(0, Number(options.scrollTop || 0));
      }
      this.persist();
      return clone(secondary);
    }

    setSecondarySelection(paths) {
      this.state.secondary.selection = uniquePaths(paths);
      this.persist();
      return this.state.secondary.selection.slice();
    }

    planSwap(primaryPath) {
      return {
        primaryTarget: this.state.secondary.path,
        secondaryTarget: cleanPath(primaryPath),
        secondaryBefore: clone(this.state.secondary),
      };
    }

    commitSwap(plan) {
      if (!plan || typeof plan !== 'object') throw new Error('swap plan is required');
      const secondary = this.state.secondary;
      const target = cleanPath(plan.secondaryTarget);
      if (secondary.path !== target) {
        secondary.locations ||= {};
        secondary.locations[secondary.path] = {
          selection: uniquePaths(secondary.selection),
          scrollTop: Math.max(0, Number(secondary.scrollTop || 0)),
        };
        secondary.history = secondary.history.slice(0, secondary.historyIndex + 1);
        secondary.history.push(target);
        secondary.historyIndex = secondary.history.length - 1;
        secondary.path = target;
        secondary.title = titleForPath(target);
        secondary.locations[target] = {
          selection: uniquePaths(secondary.selection),
          scrollTop: Math.max(0, Number(secondary.scrollTop || 0)),
        };
      }
      this.persist();
      return this.snapshot();
    }

    restoreSecondary(snapshot) {
      this.state.secondary = normalizeSecondary(snapshot);
      this.persist();
      return clone(this.state.secondary);
    }
  }

  let initialized = false;
  let model = null;
  let selection = null;
  let adapter = null;
  let elements = null;
  let runtime = null;
  let loadGeneration = 0;
  let loadController = null;
  let searchTimer = 0;
  let longPress = null;

  function byId(id) {
    return document.getElementById(id);
  }

  function esc(value) {
    return String(value ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function encodePath(path) {
    return cleanPath(path).split('/').map(part => encodeURIComponent(part)).join('/');
  }

  function fileUrl(path) {
    return '/' + encodePath(path);
  }

  function isMobile() {
    return Boolean(window.matchMedia?.('(max-width: 900px)')?.matches);
  }

  function defaultAdapter(options = {}) {
    return {
      currentPath: options.currentPath || (() => cleanPath(window.currentPath?.() || window.APP?.currentPath || '')),
      navigatePrimary: options.navigatePrimary || ((path, meta) => window.navigateToFolder?.(path, meta)),
      selectedPrimary: options.selectedPrimary || (() => window.selectedArray?.() || []),
      toast: options.toast || (message => window.toast?.(message)),
      fetch: options.fetch || window.fetch?.bind(window),
      operations: options.operations || (() => window.LanternOperations),
      quickLook: options.quickLook || (() => window.LanternQuickLook),
      upload: options.upload || (() => window.LanternUpload),
      dragDrop: options.dragDrop || (() => window.LanternDragDrop),
    };
  }

  function collectElements() {
    return {
      openButton: byId('splitPaneBtn'),
      controls: byId('splitPaneControls'),
      aButton: byId('splitPaneAButton'),
      bButton: byId('splitPaneBButton'),
      copyButton: byId('splitPaneCopyBtn'),
      moveButton: byId('splitPaneMoveBtn'),
      swapButton: byId('splitPaneSwapBtn'),
      closeButton: byId('splitPaneCloseBtn'),
      pane: byId('splitPaneB'),
      address: byId('splitPaneAddress'),
      backButton: byId('splitPaneBackBtn'),
      forwardButton: byId('splitPaneForwardBtn'),
      upButton: byId('splitPaneUpBtn'),
      search: byId('splitPaneSearch'),
      sort: byId('splitPaneSort'),
      view: byId('splitPaneView'),
      openOtherButton: byId('splitPaneOpenOtherBtn'),
      grid: byId('splitPaneGrid'),
      status: byId('splitPaneStatus'),
      loadMoreButton: byId('splitPaneLoadMoreBtn'),
      primaryGrid: byId('grid'),
    };
  }

  function createFallbackSelection(onChange) {
    const values = new Set();
    return {
      get size() { return values.size; },
      values: () => Array.from(values),
      has: value => values.has(cleanPath(value)),
      clear(options = {}) {
        values.clear();
        if (options.notify !== false) onChange({ selected: [] }, options.reason || 'clear');
      },
      replace(paths, options = {}) {
        values.clear();
        uniquePaths(paths).forEach(path => values.add(path));
        if (options.notify !== false) onChange({ selected: Array.from(values) }, options.reason || 'replace');
      },
      toggle(path, options = {}) {
        const clean = cleanPath(path);
        if (values.has(clean)) values.delete(clean); else if (clean) values.add(clean);
        if (options.notify !== false) onChange({ selected: Array.from(values) }, options.reason || 'toggle');
      },
      selectOnly(path, options = {}) {
        values.clear();
        const clean = cleanPath(path);
        if (clean) values.add(clean);
        if (options.notify !== false) onChange({ selected: Array.from(values) }, options.reason || 'select-only');
      },
    };
  }

  function selectionChanged(snapshot) {
    model?.setSecondarySelection(snapshot?.selected || selection?.values?.() || []);
    updateSelectionUI();
  }

  function createSelection() {
    const created = window.LanternSelection?.createModel?.({ onChange: selectionChanged });
    return created || createFallbackSelection(selectionChanged);
  }

  function secondary() {
    return model.snapshot().secondary;
  }

  function setStatus(message) {
    if (elements?.status) elements.status.textContent = String(message || '');
  }

  function activePane() {
    return model?.snapshot().activePane || 'A';
  }

  function activeSelection() {
    return activePane() === 'B'
      ? selection?.values?.() || []
      : uniquePaths(adapter?.selectedPrimary?.() || []);
  }

  function otherPath() {
    return activePane() === 'B'
      ? cleanPath(adapter?.currentPath?.() || '')
      : secondary().path;
  }

  function itemForPath(path) {
    return runtime?.items?.find(item => !item.special && cleanPath(item.rel) === cleanPath(path)) || null;
  }

  function applyView() {
    const grid = elements?.grid;
    if (!grid) return;
    const view = secondary().view;
    grid.classList.remove('view-large', 'list', 'view-details');
    if (view === 'large') grid.classList.add('view-large');
    if (view === 'list') grid.classList.add('list');
    if (view === 'details') grid.classList.add('view-details');
    if (elements.view) elements.view.value = view;
  }

  function applyShell() {
    if (!model || !elements) return;
    const snapshot = model.snapshot();
    document.body?.classList?.toggle?.('split-panes-open', snapshot.open);
    if (document.body?.dataset) document.body.dataset.splitActive = snapshot.activePane;
    elements.controls?.classList?.toggle('hidden', !snapshot.open);
    elements.pane?.classList?.toggle('hidden', !snapshot.open);
    elements.openButton?.setAttribute('aria-expanded', snapshot.open ? 'true' : 'false');
    elements.openButton?.setAttribute('aria-pressed', snapshot.open ? 'true' : 'false');
    elements.aButton?.setAttribute('aria-pressed', snapshot.activePane === 'A' ? 'true' : 'false');
    elements.bButton?.setAttribute('aria-pressed', snapshot.activePane === 'B' ? 'true' : 'false');
    elements.aButton?.classList?.toggle('active', snapshot.activePane === 'A');
    elements.bButton?.classList?.toggle('active', snapshot.activePane === 'B');
    elements.primaryGrid?.classList?.toggle('split-pane-active', snapshot.activePane === 'A');
    elements.pane?.classList?.toggle('split-pane-active', snapshot.activePane === 'B');
    if (elements.address) elements.address.value = snapshot.secondary.path;
    if (elements.search) elements.search.value = snapshot.secondary.query;
    if (elements.sort) elements.sort.value = snapshot.secondary.sort;
    applyView();
    updateHistoryButtons();
    updateSelectionUI();
  }

  function setActivePane(pane, options = {}) {
    if (!model?.snapshot().open) return 'A';
    const active = model.setActivePane(pane);
    applyShell();
    if (options.focus !== false) {
      const target = active === 'B' ? elements.grid : elements.primaryGrid;
      target?.focus?.({ preventScroll: true });
    }
    return active;
  }

  function updateHistoryButtons() {
    if (!model || !elements) return;
    const state = secondary();
    if (elements.backButton) elements.backButton.disabled = state.historyIndex <= 0;
    if (elements.forwardButton) elements.forwardButton.disabled = state.historyIndex >= state.history.length - 1;
    if (elements.upButton) elements.upButton.disabled = !state.path;
  }

  function updateSelectionUI() {
    if (!model || !elements) return;
    const selected = selection?.values?.() || [];
    for (const card of elements.grid?.querySelectorAll?.('.split-item[data-rel]') || []) {
      const active = selected.includes(card.dataset.rel || '');
      card.classList.toggle('selected', active);
      card.setAttribute('aria-selected', active ? 'true' : 'false');
      const check = card.querySelector('.split-check');
      check?.setAttribute('aria-pressed', active ? 'true' : 'false');
    }
    const activeItems = activeSelection();
    if (elements.copyButton) elements.copyButton.disabled = activeItems.length === 0;
    if (elements.moveButton) elements.moveButton.disabled = activeItems.length === 0;
    const one = selected.length === 1 ? itemForPath(selected[0]) : null;
    if (elements.openOtherButton) {
      elements.openOtherButton.disabled = !(one && one.is_dir);
    }
    if (runtime) {
      setStatus(`${runtime.total || runtime.items.length} items - ${selected.length} selected`);
    }
  }

  function renderThumb(item) {
    if (item.is_dir) return '<span class="split-fileicon" aria-hidden="true">&#128193;</span>';
    if (item.thumb) {
      return `<img class="split-thumb" src="${esc(item.thumb)}" alt="" loading="lazy" decoding="async">`;
    }
    const icon = item.icon || (item.kind === 'text' ? '&#128196;' : '&#128462;');
    return `<span class="split-fileicon" aria-hidden="true">${esc(icon)}</span>`;
  }

  function renderItem(item) {
    if (item.special === 'back') {
      return '<button type="button" class="split-parent" data-split-parent="1">&#8593; Parent folder</button>';
    }
    const rel = cleanPath(item.rel);
    const selected = selection?.has?.(rel);
    const kind = item.is_dir ? 'folder' : (item.kind || 'file');
    const sub = item.is_dir
      ? (item.mtimeText || 'Folder')
      : [item.sizeText || item.size_text || '', item.mtimeText || item.mtime_text || ''].filter(Boolean).join(' - ');
    return `<article class="split-item" role="option" tabindex="-1" draggable="true" aria-selected="${selected ? 'true' : 'false'}" data-rel="${esc(rel)}" data-isdir="${item.is_dir ? '1' : '0'}" data-kind="${esc(kind)}"><button type="button" class="split-check" aria-label="Select ${esc(item.name)}" aria-pressed="${selected ? 'true' : 'false'}"></button><div class="split-item-main"><div class="split-thumbwrap">${renderThumb(item)}</div><div class="split-meta"><div class="split-name" title="${esc(item.name)}">${esc(item.name)}</div><div class="split-sub">${esc(sub)}</div></div></div></article>`;
  }

  function render() {
    if (!elements?.grid || !runtime) return;
    applyView();
    if (runtime.error && !runtime.items.length) {
      elements.grid.innerHTML = `<div class="split-empty" role="alert"><b>Unable to load pane</b><span>${esc(runtime.error)}</span><button type="button" class="btn small" data-split-retry="1">Retry</button></div>`;
    } else if (!runtime.items.length && !runtime.loading) {
      elements.grid.innerHTML = '<div class="split-empty">This folder is empty</div>';
    } else {
      elements.grid.innerHTML = runtime.items.map(renderItem).join('');
    }
    elements.loadMoreButton?.classList?.toggle('hidden', !runtime.hasMore);
    if (elements.loadMoreButton) elements.loadMoreButton.disabled = runtime.loading;
    updateSelectionUI();
    requestAnimationFrame?.(() => {
      if (elements.grid && runtime.restoreScroll) {
        elements.grid.scrollTop = secondary().scrollTop;
        runtime.restoreScroll = false;
      }
    });
  }

  async function fetchList(reset = true) {
    if (!model?.snapshot().open || !adapter?.fetch) return false;
    const state = secondary();
    const generation = ++loadGeneration;
    loadController?.abort?.();
    loadController = new AbortController();
    if (reset) {
      runtime.items = [];
      runtime.offset = 0;
      runtime.total = 0;
      runtime.hasMore = false;
      runtime.restoreScroll = true;
    }
    runtime.loading = true;
    runtime.error = '';
    setStatus('Loading...');
    const params = new URLSearchParams({
      path: state.path,
      offset: String(reset ? 0 : runtime.offset),
      limit: '220',
      sort: state.sort,
      q: state.query,
      recursive_depth: '0',
      folders_first: 'true',
    });
    try {
      const response = await adapter.fetch('/api/list?' + params.toString(), {
        cache: 'no-store',
        signal: loadController.signal,
      });
      const data = await response.json().catch(() => ({}));
      if (generation !== loadGeneration) return false;
      if (!response.ok || data.error) throw new Error(data.error || `HTTP ${response.status}`);
      const incoming = Array.isArray(data.items) ? data.items : [];
      const seen = new Set(reset ? [] : runtime.items.filter(item => !item.special).map(item => item.rel));
      const filtered = incoming.filter(item => {
        if (item.special) return reset;
        const key = cleanPath(item.rel || item.name);
        if (!key || seen.has(key)) return false;
        seen.add(key);
        return true;
      });
      runtime.items = reset ? filtered : runtime.items.concat(filtered);
      runtime.offset = Number(data.nextOffset || runtime.items.length);
      runtime.total = Number(data.total || runtime.offset);
      runtime.hasMore = Boolean(data.hasMore);
      runtime.error = '';
      selection?.replace?.(state.selection, { notify: false });
      render();
      return true;
    } catch (error) {
      if (error?.name === 'AbortError') return false;
      if (generation !== loadGeneration) return false;
      runtime.error = String(error?.message || error || 'Network error');
      render();
      return false;
    } finally {
      if (generation === loadGeneration) {
        runtime.loading = false;
        if (elements.loadMoreButton) elements.loadMoreButton.disabled = false;
        updateSelectionUI();
      }
    }
  }

  async function navigateSecondary(path, options = {}) {
    const before = secondary();
    if (Number.isInteger(options.historyIndex)) {
      model.navigateSecondary('', { historyIndex: options.historyIndex });
    } else if (options.replace) {
      model.navigateSecondary(path, { replace: true });
    } else {
      model.navigateSecondary(path);
    }
    selection?.clear?.({ notify: false });
    applyShell();
    const loaded = await fetchList(true);
    if (!loaded && options.rollback !== false) {
      model.restoreSecondary(before);
      selection?.replace?.(before.selection || [], { notify: false });
      applyShell();
      await fetchList(true);
      return false;
    }
    return loaded;
  }

  function selectedEntries() {
    return (selection?.values?.() || []).map(path => {
      const item = itemForPath(path);
      return { path, isDir: Boolean(item?.is_dir) };
    });
  }

  async function transferToOther(mode) {
    const paths = activeSelection();
    if (!paths.length) {
      adapter?.toast?.('Select one or more items first');
      return null;
    }
    const operations = adapter?.operations?.();
    if (!operations?.submit) {
      adapter?.toast?.('File operation service unavailable');
      return null;
    }
    const destination = otherPath();
    try {
      const operation = await operations.submit(mode, paths, destination, 'ask', { open: true });
      adapter?.toast?.(`${mode === 'copy' ? 'Copy' : 'Move'} queued to /${destination}`);
      return operation;
    } catch (error) {
      adapter?.toast?.(`Operation failed: ${error?.message || error}`);
      return null;
    }
  }

  async function openSecondaryFile(item, trigger) {
    const descriptor = {
      rel: cleanPath(item.rel),
      name: item.name || titleForPath(item.rel),
      kind: item.is_dir ? 'folder' : (item.kind || 'file'),
      url: item.url || fileUrl(item.rel),
      canPreview: Boolean(item.preview || item.can_preview),
      trigger,
    };
    const quickLook = adapter?.quickLook?.();
    if (quickLook?.canOpen?.(descriptor)) {
      await quickLook.open(descriptor);
      return true;
    }
    window.open?.(fileUrl(item.rel), '_blank', 'noopener');
    return true;
  }

  async function openSelectedSecondaryInPrimary() {
    const values = selection?.values?.() || [];
    const item = values.length === 1 ? itemForPath(values[0]) : null;
    if (!item?.is_dir) return false;
    const ok = await adapter?.navigatePrimary?.(item.rel);
    if (ok) setActivePane('A');
    return Boolean(ok);
  }

  async function swap() {
    if (!model?.snapshot().open) return false;
    const primaryBefore = cleanPath(adapter?.currentPath?.() || '');
    const plan = model.planSwap(primaryBefore);
    const primaryOk = await adapter?.navigatePrimary?.(plan.primaryTarget);
    if (!primaryOk) return false;
    model.commitSwap(plan);
    model.setSecondarySelection([]);
    model.setSecondaryOptions({ scrollTop: 0 });
    selection?.clear?.({ notify: false });
    applyShell();
    const secondaryOk = await fetchList(true);
    if (secondaryOk) return true;
    model.restoreSecondary(plan.secondaryBefore);
    await adapter?.navigatePrimary?.(primaryBefore);
    applyShell();
    await fetchList(true);
    adapter?.toast?.('Unable to swap panes');
    return false;
  }

  async function open(path, options = {}) {
    const primary = cleanPath(adapter?.currentPath?.() || '');
    model.open(path === undefined ? primary : path, primary);
    if (options.activate !== false || isMobile()) model.setActivePane('B');
    applyShell();
    return fetchList(true);
  }

  function close() {
    loadController?.abort?.();
    loadController = null;
    selection?.clear?.({ notify: false });
    model?.close();
    applyShell();
    elements?.primaryGrid?.focus?.({ preventScroll: true });
    return true;
  }

  async function openInOtherPane(path) {
    const target = cleanPath(path);
    if (!model?.snapshot().open) return open(target, { activate: true });
    setActivePane('B', { focus: false });
    return navigateSecondary(target);
  }

  function dragEntries() {
    return selectedEntries();
  }

  function clearDragVisuals() {
    elements?.grid?.classList?.remove('drag', 'internal-drag');
    for (const item of elements?.grid?.querySelectorAll?.('.split-item.drag-source') || []) {
      item.classList.remove('drag-source');
    }
  }

  function bindGridEvents() {
    const grid = elements.grid;
    if (!grid) return;
    grid.addEventListener('click', event => {
      setActivePane('B', { focus: false });
      const target = event.target instanceof Element ? event.target : null;
      if (!target) return;
      if (target.closest('[data-split-retry]')) {
        void fetchList(true);
        return;
      }
      const parent = target.closest('[data-split-parent]');
      if (parent) {
        void navigateSecondary(secondary().path.split('/').slice(0, -1).join('/'));
        return;
      }
      const card = target.closest('.split-item[data-rel]');
      if (!card) return;
      const rel = card.dataset.rel || '';
      if (target.closest('.split-check')) {
        selection.toggle(rel, { reason: 'click-check' });
        return;
      }
      const item = itemForPath(rel);
      if (!item) return;
      if (item.is_dir) void navigateSecondary(rel);
      else {
        selection.selectOnly(rel, { reason: 'open-file' });
        void openSecondaryFile(item, card);
      }
    });
    grid.addEventListener('focusin', () => setActivePane('B', { focus: false }));
    grid.addEventListener('scroll', () => {
      clearTimeout(runtime.scrollTimer);
      runtime.scrollTimer = setTimeout(() => {
        model.setSecondaryOptions({ scrollTop: grid.scrollTop });
      }, 100);
    }, { passive: true });
    grid.addEventListener('keydown', event => {
      if (event.key === 'a' && (event.ctrlKey || event.metaKey)) {
        event.preventDefault();
        selection.replace(runtime.items.filter(item => !item.special).map(item => item.rel), { reason: 'select-all' });
        return;
      }
      const values = selection.values();
      if (event.key === 'Enter' && values.length === 1) {
        event.preventDefault();
        const item = itemForPath(values[0]);
        if (item?.is_dir) void navigateSecondary(item.rel);
        else if (item) void openSecondaryFile(item, grid);
      }
    });
    grid.addEventListener('pointerdown', event => {
      const card = event.target instanceof Element ? event.target.closest('.split-item[data-rel]') : null;
      if (card) longPress?.pointerDown?.(event, card.dataset.rel);
    }, { passive: true });
    grid.addEventListener('pointermove', event => longPress?.pointerMove?.(event), { passive: true });
    grid.addEventListener('pointerup', event => longPress?.pointerEnd?.(event), { passive: true });
    grid.addEventListener('pointercancel', () => longPress?.cancel?.(), { passive: true });
    grid.addEventListener('dragstart', event => {
      const card = event.target instanceof Element ? event.target.closest('.split-item[data-rel]') : null;
      const rel = card?.dataset?.rel || '';
      const dragDrop = adapter?.dragDrop?.();
      if (!card || !rel || !dragDrop) {
        event.preventDefault();
        return;
      }
      if (!selection.has(rel)) selection.selectOnly(rel, { reason: 'dragstart' });
      const started = dragDrop.beginDrag(event, dragEntries());
      if (!started?.accepted) {
        event.preventDefault();
        return;
      }
      card.classList.add('drag-source');
      grid.classList.add('internal-drag');
    });
    grid.addEventListener('dragend', () => {
      adapter?.dragDrop?.()?.endDrag?.();
      clearDragVisuals();
    });
    grid.addEventListener('dragover', event => {
      const preview = adapter?.dragDrop?.()?.inspectDrag?.(event, secondary().path);
      if (!preview?.accepted) return;
      event.preventDefault();
      if (event.dataTransfer) event.dataTransfer.dropEffect = preview.mode;
      grid.classList.add('drag');
    });
    grid.addEventListener('dragleave', event => {
      if (event.target === grid && (!event.relatedTarget || !grid.contains(event.relatedTarget))) {
        grid.classList.remove('drag');
      }
    });
    grid.addEventListener('drop', async event => {
      grid.classList.remove('drag');
      const drop = adapter?.dragDrop?.()?.readDrop?.(event, secondary().path);
      if (!drop?.kind) return;
      event.preventDefault();
      event.stopPropagation();
      if (drop.kind === 'internal') {
        if (drop.accepted && drop.paths.length) {
          const operations = adapter?.operations?.();
          if (operations?.submit) {
            await operations.submit(drop.mode, drop.paths, secondary().path, 'ask', { open: true });
          }
        }
        return;
      }
      if (drop.kind === 'files') {
        await adapter?.upload?.()?.handleDropToTarget?.(event, secondary().path);
      }
    });
  }

  function bindControls() {
    elements.openButton?.addEventListener('click', () => {
      if (model.snapshot().open) setActivePane('B');
      else void open(undefined, { activate: true });
    });
    elements.aButton?.addEventListener('click', () => setActivePane('A'));
    elements.bButton?.addEventListener('click', () => setActivePane('B'));
    elements.copyButton?.addEventListener('click', () => void transferToOther('copy'));
    elements.moveButton?.addEventListener('click', () => void transferToOther('move'));
    elements.swapButton?.addEventListener('click', () => void swap());
    elements.closeButton?.addEventListener('click', close);
    elements.backButton?.addEventListener('click', () => {
      const target = model.backSecondary();
      if (target !== null) {
        selection.clear({ notify: false });
        applyShell();
        void fetchList(true);
      }
    });
    elements.forwardButton?.addEventListener('click', () => {
      const target = model.forwardSecondary();
      if (target !== null) {
        selection.clear({ notify: false });
        applyShell();
        void fetchList(true);
      }
    });
    elements.upButton?.addEventListener('click', () => {
      void navigateSecondary(secondary().path.split('/').slice(0, -1).join('/'));
    });
    elements.address?.addEventListener('keydown', event => {
      if (event.key === 'Enter') {
        event.preventDefault();
        void navigateSecondary(elements.address.value);
      } else if (event.key === 'Escape') {
        elements.address.value = secondary().path;
        elements.grid?.focus?.();
      }
    });
    elements.search?.addEventListener('input', () => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => {
        model.setSecondaryOptions({ query: elements.search.value });
        void fetchList(true);
      }, 180);
    });
    elements.sort?.addEventListener('change', () => {
      model.setSecondaryOptions({ sort: elements.sort.value });
      void fetchList(true);
    });
    elements.view?.addEventListener('change', () => {
      model.setSecondaryOptions({ view: elements.view.value });
      applyView();
    });
    elements.openOtherButton?.addEventListener('click', () => void openSelectedSecondaryInPrimary());
    elements.loadMoreButton?.addEventListener('click', () => void fetchList(false));
    elements.primaryGrid?.addEventListener('pointerdown', () => {
      if (model.snapshot().open) setActivePane('A', { focus: false });
    }, { passive: true });
    elements.primaryGrid?.addEventListener('focusin', () => {
      if (model.snapshot().open) setActivePane('A', { focus: false });
    });
    window.addEventListener('lantern:operation-completed', () => {
      if (model?.snapshot().open) void fetchList(true);
    });
    window.addEventListener('resize', () => applyShell(), { passive: true });
  }

  async function initialize(options = {}) {
    if (initialized) return { available: true, ...model.snapshot() };
    elements = collectElements();
    if (!elements.openButton || !elements.pane || !elements.grid || !elements.primaryGrid) {
      return { available: false };
    }
    adapter = defaultAdapter(options);
    model = new SplitPaneModel({
      storage: options.storage || window.sessionStorage,
      storageKey: options.storageKey || STORAGE_KEY,
      secondaryPath: adapter.currentPath(),
    });
    runtime = {
      items: [], offset: 0, total: 0, hasMore: false,
      loading: false, error: '', restoreScroll: true, scrollTimer: 0,
    };
    selection = createSelection();
    selection.replace(model.snapshot().secondary.selection, { notify: false });
    longPress = window.LanternSelection?.createLongPressController?.({
      onLongPress: rel => {
        selection.selectOnly(rel, { reason: 'long-press' });
        setActivePane('B', { focus: false });
      },
    }) || null;
    bindControls();
    bindGridEvents();
    initialized = true;
    applyShell();
    if (model.snapshot().open) await fetchList(true);
    return { available: true, ...model.snapshot() };
  }

  function snapshot() {
    return model?.snapshot() || null;
  }

  function syncPrimarySelection() {
    if (!initialized || !model?.snapshot().open) return [];
    const paths = uniquePaths(adapter?.selectedPrimary?.() || []);
    if (activePane() === 'A') updateSelectionUI();
    return paths;
  }

  window.LanternSplitPanes = {
    STORAGE_VERSION,
    storageKey: STORAGE_KEY,
    SplitPaneModel,
    initialize,
    snapshot,
    syncPrimarySelection,
    open,
    close,
    swap,
    setActivePane,
    openInOtherPane,
    refreshSecondary: () => fetchList(true),
    copyToOther: () => transferToOther('copy'),
    moveToOther: () => transferToOther('move'),
  };
})();
