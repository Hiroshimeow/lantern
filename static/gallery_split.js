/* Lantern Explorer split-pane state and secondary-pane runtime. */
(() => {
  'use strict';

  const STORAGE_VERSION = 1;
  const STORAGE_KEY = 'lantern.explorer.split.v1';
  // Grid and Details are the only layouts; older saved values map onto them.
  const listingView = value => (value === 'details' || value === 'list' ? 'details' : 'grid');
  const DEPTHS = new Set(['0', '1', '2', '3', 'all']);
  const MEDIA_FILTERS = new Set(['all', 'image', 'video']);
  const SORTS = new Set([
    'name-asc', 'name-desc', 'mtime-desc', 'mtime-asc',
    'size-desc', 'size-asc', 'type-asc', 'ext-asc',
  ]);
  // Panel width ratio: fraction of the split area given to Panel A.
  const DEFAULT_RATIO = 0.5;
  const RATIO_MIN = 0.1;
  const RATIO_MAX = 0.9;

  function normalizeRatio(value) {
    const ratio = Number(value);
    if (!Number.isFinite(ratio)) return DEFAULT_RATIO;
    return Math.max(RATIO_MIN, Math.min(RATIO_MAX, ratio));
  }

  // Both panels keep a usable minimum: 260px on desktop, shrinking with
  // the container on small screens so 2 panels always fit side by side.
  function minPanelWidth(totalWidth) {
    const total = Number(totalWidth) || 0;
    if (total <= 0) return 0;
    return Math.min(260, Math.max(120, total * 0.3), total / 2);
  }

  function clampRatioForWidth(ratio, totalWidth) {
    const total = Number(totalWidth) || 0;
    const normalized = normalizeRatio(ratio);
    if (total <= 0) return normalized;
    const minRatio = minPanelWidth(total) / total;
    return Math.max(minRatio, Math.min(1 - minRatio, normalized));
  }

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
      recursiveDepth: '0',
      appMode: 'explorer',
      mediaFilter: 'all',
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
      view: listingView(source.view),
      query: String(source.query || ''),
      recursiveDepth: DEPTHS.has(String(source.recursiveDepth)) ? String(source.recursiveDepth) : '0',
      appMode: source.appMode === 'gallery' ? 'gallery' : 'explorer',
      mediaFilter: MEDIA_FILTERS.has(source.mediaFilter) ? source.mediaFilter : 'all',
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
        ratio: normalizeRatio(options.ratio),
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
        ratio: normalizeRatio(parsed.ratio),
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

    open(path, primaryPath = '', display = {}) {
      const target = cleanPath(path === undefined ? primaryPath : path);
      this.state.open = true;
      this.state.secondary = normalizeSecondary({
        ...defaultSecondary(target), ...display,
      }, target);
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

    setRatio(ratio, totalWidth) {
      this.state.ratio = clampRatioForWidth(ratio, totalWidth);
      this.persist();
      return this.state.ratio;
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
      if (options.view !== undefined) secondary.view = listingView(options.view);
      if (DEPTHS.has(String(options.recursiveDepth))) secondary.recursiveDepth = String(options.recursiveDepth);
      if (options.appMode !== undefined) {
        secondary.appMode = options.appMode === 'gallery' ? 'gallery' : 'explorer';
      }
      if (MEDIA_FILTERS.has(options.mediaFilter)) secondary.mediaFilter = options.mediaFilter;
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
      // Display settings shared by both panes; everything else is per pane.
      display: options.display || (() => window.LanternAppState || {}),
    };
  }

  function ensureDivider() {
    let divider = byId('splitPaneDivider');
    if (divider) return divider;
    const pane = byId('splitPaneB');
    if (!pane?.parentNode) return null;
    divider = document.createElement('div');
    divider.id = 'splitPaneDivider';
    divider.className = 'split-pane-divider hidden';
    divider.setAttribute('role', 'separator');
    divider.setAttribute('aria-orientation', 'vertical');
    divider.setAttribute('aria-label',
      'Resize panels (drag, arrow keys, double-click to reset)');
    divider.setAttribute('aria-valuemin', '10');
    divider.setAttribute('aria-valuemax', '90');
    divider.setAttribute('aria-valuenow', '50');
    divider.title = 'Drag to resize panels - double-click to reset';
    divider.tabIndex = 0;
    pane.parentNode.insertBefore(divider, pane);
    return divider;
  }

  function collectElements() {
    return {
      divider: ensureDivider(),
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
      parentButton: byId('splitPaneParentBtn'),
      sort: byId('splitPaneSort'),
      viewButtons: Array.from(document.querySelectorAll('#splitPaneB .split-pane-view button')),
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
    announce();
  }

  // Tabs, the shared toolbar and the selection bar follow the focused pane.
  function announce() {
    if (typeof window.dispatchEvent !== 'function' || typeof window.CustomEvent !== 'function') return;
    window.dispatchEvent(new window.CustomEvent('lantern:split-state'));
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
    const state = secondary();
    grid.classList.toggle('view-details', state.view === 'details');
    grid.classList.toggle('pane-gallery', state.appMode === 'gallery');
  }

  function visibleItems() {
    const items = runtime?.items || [];
    const state = secondary();
    if (state.appMode !== 'gallery') return items;
    const kinds = state.mediaFilter === 'all' ? ['image', 'video', 'audio'] : [state.mediaFilter];
    return items.filter(item => !item.special && (item.is_dir || kinds.includes(item.kind)));
  }

  function panelTotalWidth() {
    const a = document.getElementById('paneAContainer')
      ?.getBoundingClientRect?.().width || 0;
    const b = elements?.pane?.getBoundingClientRect?.().width || 0;
    if (a > 0 && b > 0) return a + b;
    return elements?.pane?.parentNode?.getBoundingClientRect?.().width || 0;
  }

  function applyRatio() {
    if (!model || !elements) return;
    const snapshot = model.snapshot();
    const area = elements.pane?.parentNode;
    const total = panelTotalWidth();
    const ratio = clampRatioForWidth(snapshot.ratio, total);
    if (area?.style) {
      area.style.setProperty('--lantern-split-ratio', String(ratio));
    }
    if (document.body?.dataset) {
      document.body.dataset.splitRatio = ratio.toFixed(3);
    }
    elements.divider?.classList?.toggle('hidden', !snapshot.open);
    elements.divider?.setAttribute?.('aria-valuenow',
      String(Math.round(ratio * 100)));
    elements.divider?.setAttribute?.('aria-valuetext',
      `Panel A ${Math.round(ratio * 100)} percent`);
    return ratio;
  }

  function setRatio(ratio) {
    if (!model || !elements) return DEFAULT_RATIO;
    const total = panelTotalWidth();
    const applied = model.setRatio(ratio, total);
    applyRatio();
    return applied;
  }

  function applyShell() {
    if (!model || !elements) return;
    const snapshot = model.snapshot();
    document.body?.classList?.toggle?.('split-panes-open', snapshot.open);
    if (document.body?.dataset) document.body.dataset.splitActive = snapshot.activePane;
    elements.controls?.classList?.toggle('hidden', !snapshot.open);
    document.querySelectorAll('.split-only').forEach(el => el.classList.toggle('hidden', !snapshot.open));
    elements.pane?.classList?.toggle('hidden', !snapshot.open);
    if (!snapshot.open) {
      // Non-split must be full width even if a stale inline size/ratio
      // survived from split mode or an older build (Duong 2026-12-17:
      // green frame stuck at half width on a wide screen).
      const area = elements.pane?.parentNode;
      area?.style?.removeProperty?.('--lantern-split-ratio');
      for (const el of [area, document.getElementById('paneAContainer'),
                        elements.pane, elements.primaryGrid, elements.grid]) {
        if (!el?.style) continue;
        for (const prop of ['width', 'flex', 'flex-basis', 'max-width']) {
          el.style.removeProperty(prop);
        }
      }
      elements.divider?.classList?.add('hidden');
    }
    applyRatio();
    if (elements.openButton) {
      const label = snapshot.open ? 'Close split panels' : 'Open split panels';
      elements.openButton.title = label;
      elements.openButton.setAttribute('aria-label', label);
    }
    elements.openButton?.setAttribute('aria-expanded', snapshot.open ? 'true' : 'false');
    elements.openButton?.setAttribute('aria-pressed', snapshot.open ? 'true' : 'false');
    elements.aButton?.setAttribute('aria-pressed', snapshot.activePane === 'A' ? 'true' : 'false');
    elements.bButton?.setAttribute('aria-pressed', snapshot.activePane === 'B' ? 'true' : 'false');
    elements.aButton?.classList?.toggle('active', snapshot.activePane === 'A');
    elements.bButton?.classList?.toggle('active', snapshot.activePane === 'B');
    elements.primaryGrid?.classList?.toggle('split-pane-active', snapshot.activePane === 'A');
    elements.pane?.classList?.toggle('split-pane-active', snapshot.activePane === 'B');
    if (elements.address && document.activeElement !== elements.address) {
      elements.address.value = snapshot.secondary.path;
    }
    applyView();
    updateHistoryButtons();
    updateSelectionUI();
    announce();
  }

  function setActivePane(pane, options = {}) {
    const current = model?.snapshot();
    if (!current?.open) return 'A';
    // Flush the active secondary viewport before hiding Pane B; its scroll event is debounced.
    if (current.activePane === 'B' && elements?.grid) {
      model.setSecondaryOptions({ scrollTop: runtime?.scrollTop ?? elements.grid.scrollTop });
    }
    const active = model.setActivePane(pane);
    applyShell();
    if (active === 'B' && elements?.grid) {
      elements.grid.scrollTop = model.snapshot().secondary.scrollTop;
    }
    if (options.focus !== false) {
      const target = active === 'B' ? elements.grid : elements.primaryGrid;
      target?.focus?.({ preventScroll: true });
    }
    return active;
  }

  function updateHistoryButtons() {
    if (!model || !elements) return;
    const state = secondary();
    const files = window.LanternPanes;
    if (elements.backButton) {
      elements.backButton.disabled = state.historyIndex <= 0 && !files?.fileShowing?.('B');
    }
    if (elements.forwardButton) {
      elements.forwardButton.disabled = state.historyIndex >= state.history.length - 1
        && !files?.canReopenFile?.('B');
    }
    if (elements.upButton) elements.upButton.disabled = !state.path;
    if (elements.sort && elements.sort.value !== state.sort) elements.sort.value = state.sort;
    elements.viewButtons?.forEach(b => {
      const on = b.dataset.view === state.view;
      b.classList.toggle('active', on);
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
    if (elements.parentButton) elements.parentButton.disabled = !state.path;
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
    if (runtime) {
      setStatus(`${runtime.total || runtime.items.length} items - ${selected.length} selected`);
    }
  }

  function renderThumb(item) {
    if (item.is_dir) {
      const icon = '<span class="fileicon split-fileicon" aria-hidden="true">&#128193;</span>';
      return adapter?.display?.().folderPreview
        ? `<div class="folder-mosaic" data-folder-preview="${esc(cleanPath(item.rel))}">${icon}</div>` : icon;
    }
    if (item.thumb) {
      return `<img class="split-thumb lazy-thumb-pending" data-thumb-src="${esc(item.thumb)}" alt="" loading="lazy" decoding="async">`;
    }
    const icon = item.icon ? esc(item.icon) : (item.kind === 'text' ? '&#128196;' : '&#128462;');
    return `<span class="fileicon split-fileicon" aria-hidden="true">${icon}</span>`;
  }

  // Same card anatomy as pane A: badge, name, "size - date" and detail columns.
  function renderItem(item) {
    if (item.special === 'back') {
      return '<article class="split-parent" data-split-parent="1" data-name=".."><div class="split-item-main"><div class="split-thumbwrap"><span class="fileicon split-fileicon">&#8617;&#65039;</span></div>'
        + '<div class="split-meta"><div class="split-name">.. (Parent folder)</div><div class="split-sub">Up</div></div>'
        + '<div class="detail-col col-mtime"></div><div class="detail-col col-type">Folder</div><div class="detail-col col-size"></div></div></article>';
    }
    const rel = cleanPath(item.rel);
    const name = item.name || titleForPath(rel);
    const selected = selection?.has?.(rel);
    const kind = item.is_dir ? 'folder' : (item.kind || 'file');
    const ext = item.is_dir ? '' : (item.ext || (name.includes('.') ? '.' + name.split('.').pop().toLowerCase() : ''));
    const size = item.is_dir ? '' : (item.sizeText || item.size_text || '');
    const mtime = item.mtimeText || item.mtime_text || '';
    const sub = item.is_dir ? (mtime || 'Folder') : [size, mtime].filter(Boolean).join(' \u00b7 ');
    const badge = item.is_dir ? 'DIR' : (ext ? ext.replace('.', '') : kind).toUpperCase();
    const preview = item.preview || item.can_preview ? '1' : '0';
    return `<article class="split-item" role="option" tabindex="-1" draggable="true" aria-selected="${selected ? 'true' : 'false'}" data-rel="${esc(rel)}" data-isdir="${item.is_dir ? '1' : '0'}" data-kind="${esc(kind)}" data-rawname="${esc(name)}" data-preview="${preview}">`
      + `<button type="button" class="split-check" aria-label="Select ${esc(name)}" aria-pressed="${selected ? 'true' : 'false'}"></button>`
      + `<div class="split-item-main"><div class="split-thumbwrap">${renderThumb(item)}<span class="badge">${esc(badge)}</span></div>`
      + `<div class="split-meta"><div class="split-name" title="${esc(name)}">${esc(name)}</div><div class="split-sub">${esc(sub)}</div></div>`
      + `<div class="detail-col col-mtime">${esc(mtime)}</div><div class="detail-col col-type">${esc(item.is_dir ? 'Folder' : (ext || kind))}</div><div class="detail-col col-size">${esc(size)}</div></div></article>`;
  }

  let lastRenderSignature = '';
  function render() {
    if (!elements?.grid || !runtime) return;
    applyView();
    const items = visibleItems();
    if (runtime.error && !runtime.items.length) {
      elements.grid.innerHTML = `<div class="split-empty" role="alert"><b>Unable to load pane</b><span>${esc(runtime.error)}</span><button type="button" class="btn small" data-split-retry="1">Retry</button></div>`;
    } else if (!items.length && !runtime.loading) {
      elements.grid.innerHTML = '<div class="split-empty">This folder is empty</div>';
    } else {
      const state = secondary();
      const signature = [state.view, state.sort, state.path, state.appMode, state.mediaFilter,
        adapter?.display?.().folderPreview ? 1 : 0,
        items.map(item => [item.rel || '', item.mtimeText || item.mtime_text || '',
          item.sizeText || item.size_text || '', item.thumb || ''].join(':')).join('|')].join('#');
      if (signature !== lastRenderSignature || !elements.grid.querySelector('.split-item')) {
        elements.grid.innerHTML = (window.LanternExplorerCards?.listHeaderHTML?.(state.sort, 'B') || '')
          + items.map(renderItem).join('');
        lastRenderSignature = signature;
        window.LanternExplorerCards?.setupFolderPreviews?.();
      }
      elements.grid.dataset.cacheKey = 'B:' + state.path;
    }
    elements.loadMoreButton?.classList?.toggle('hidden', !runtime.hasMore);
    if (elements.loadMoreButton) elements.loadMoreButton.disabled = runtime.loading;
    updateSelectionUI();
    requestAnimationFrame?.(() => {
      if (elements.grid && runtime.restoreScroll) {
        elements.grid.scrollTop = secondary().scrollTop;
        runtime.scrollTop = elements.grid.scrollTop;
        runtime.restoreScroll = false;
      }
    });
  }

  function listingParams(state) {
    const display = adapter?.display?.() || {};
    const hidden = display.showHidden ? '1' : '0';
    const params = {
      path: state.path,
      limit: String(display.limit || 220),
      sort: state.sort,
      q: state.query,
      recursive_depth: state.query.trim() ? state.recursiveDepth : '0',
      folders_first: String(display.foldersFirst !== false),
      show_hidden: hidden,
      show_system: hidden,
      listing_meta: '1',
    };
    if (state.appMode === 'gallery') {
      params.media_filter = state.mediaFilter === 'all' ? 'media' : state.mediaFilter;
    }
    return params;
  }
  function listingCacheKey(state) {
    return 'B:' + Object.values(listingParams(state)).join('|');
  }
  async function fetchList(reset = true, options = {}) {
    if (!model?.snapshot().open || !adapter?.fetch) return false;
    const state = secondary();
    const perfCache = window.LanternPerfCache?.caches?.listingState;
    if (reset && !options.fresh && perfCache) {
      const cached = perfCache.get(listingCacheKey(state));
      if (cached) {
        runtime.items = cached.items; runtime.offset = cached.offset;
        runtime.total = cached.total; runtime.hasMore = cached.hasMore;
        runtime.error = ''; runtime.loading = false; runtime.restoreScroll = true;
        selection?.replace?.(state.selection, { notify: false });
        render();
        window.LanternPerfCache.timings.record('pane-b-cached-listing', 0);
        announce();
        // Show the cached page at once, then revalidate it quietly.
        if (cached.offset <= Number(listingParams(state).limit)) {
          void fetchList(true, { fresh: true, background: true });
        }
        return true;
      }
    }
    const generation = ++loadGeneration;
    loadController?.abort?.();
    loadController = new AbortController();
    if (reset && !options.background) {
      runtime.items = [];
      runtime.offset = 0;
      runtime.total = 0;
      runtime.hasMore = false;
      runtime.restoreScroll = true;
    }
    runtime.loading = true;
    runtime.error = '';
    if (!options.background) setStatus('Loading...');
    const params = new URLSearchParams({
      ...listingParams(state),
      offset: String(reset ? 0 : runtime.offset),
    });
    if (reset) params.set('fresh', '1');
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
      perfCache?.set(listingCacheKey(state), {
        items: runtime.items, offset: runtime.offset, total: runtime.total,
        hasMore: runtime.hasMore,
      });
      render();
      return true;
    } catch (error) {
      if (error?.name === 'AbortError') return false;
      if (generation !== loadGeneration) return false;
      if (options.background) return false;
      runtime.error = String(error?.message || error || 'Network error');
      render();
      return false;
    } finally {
      if (generation === loadGeneration) {
        runtime.loading = false;
        if (elements.loadMoreButton) elements.loadMoreButton.disabled = false;
        updateSelectionUI();
        announce();
      }
    }
  }

  // Every way of changing pane B's folder lands here, so an open file never
  // stays on top of a folder that moved behind it.
  async function showHistoryStep(step) {
    if (step() === null) return false;
    window.LanternPanes?.hideFile?.('B');
    selection.replace(secondary().selection, { notify: false });
    applyShell();
    return fetchList(true);
  }
  function backInPane() {
    if (window.LanternPanes?.fileBack?.('B')) return Promise.resolve(true);
    return showHistoryStep(() => model.backSecondary());
  }
  function forwardInPane() {
    if (window.LanternPanes?.fileForward?.('B')) return Promise.resolve(true);
    return showHistoryStep(() => model.forwardSecondary());
  }
  function parentInPane() {
    const path = secondary().path;
    return path ? navigateSecondary(path.split('/').slice(0, -1).join('/')) : Promise.resolve(false);
  }
  function setSecondary(options) {
    const before = secondary();
    model.setSecondaryOptions(options);
    applyShell();
    const refetch = ['sort', 'query', 'recursiveDepth', 'appMode', 'mediaFilter']
      .some(key => before[key] !== secondary()[key]);
    updateHistoryButtons();
    if (refetch) return fetchList(true);
    render();
    return Promise.resolve(true);
  }
  // Pane B tab switch: the whole per-tab state comes back, not just a path.
  function restoreSecondaryTab(state) {
    model.restoreSecondary(state);
    selection.replace(secondary().selection, { notify: false });
    applyShell();
    return fetchList(true);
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
    model.setSecondarySelection([]);
    if (secondary().path !== before.path) model.setSecondaryOptions({ query: '' });
    window.LanternPanes?.hideFile?.('B');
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
    // Panel is panel: every file displays inside panel B.
    setActivePane('B', { focus: false });
    if (window.LanternPanes?.openInPanel) {
      return window.LanternPanes.openInPanel('B', descriptor.rel, { kind: descriptor.kind });
    }
    window.open?.(fileUrl(item.rel), '_blank', 'noopener');
    return true;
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
    const display = adapter?.display?.() || {};
    // A new split starts as two equal, identical panes.
    model.open(path === undefined ? primary : path, primary,
      { view: display.view, sort: display.sort });
    model.setRatio(DEFAULT_RATIO);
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

  function selectAll() {
    selection.replace(visibleItems().filter(item => !item.special).map(item => item.rel),
      { reason: 'select-all' });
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
      if (target.closest('[data-split-parent]')) {
        void parentInPane();
        return;
      }
      const card = target.closest('.split-item[data-rel]');
      if (!card) return;
      const rel = card.dataset.rel || '';
      if (target.closest('.split-check')) {
        selection.toggle(rel, { reason: 'click-check' });
        return;
      }
      if (event.ctrlKey || event.metaKey) {
        selection.toggle(rel, { reason: 'click-ctrl' });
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
    grid.addEventListener('contextmenu', event => {
      const card = event.target instanceof Element ? event.target.closest('.split-item[data-rel]') : null;
      if (!card) return;
      setActivePane('B', { focus: false });
      window.openContextMenu?.(event, card);
    });
    grid.addEventListener('focusin', () => setActivePane('B', { focus: false }));
    grid.addEventListener('scroll', () => {
      runtime.scrollTop = grid.scrollTop;
      if (runtime.hasMore && !runtime.loading
          && grid.scrollHeight - grid.scrollTop - grid.clientHeight < 900) void fetchList(false);
      clearTimeout(runtime.scrollTimer);
      runtime.scrollTimer = setTimeout(() => {
        model.setSecondaryOptions({ scrollTop: runtime.scrollTop });
      }, 100);
    }, { passive: true });
    grid.addEventListener('keydown', event => {
      // Page keys must scroll only this pane. Letting the browser's native
      // PageDown default escape the split grid can advance both sibling grids.
      if (event.key === 'PageDown' || event.key === 'PageUp') {
        event.preventDefault();
        const distance = Math.max(1, Math.floor(grid.clientHeight * 0.9));
        const maxScroll = Math.max(0, grid.scrollHeight - grid.clientHeight);
        const delta = event.key === 'PageDown' ? distance : -distance;
        grid.scrollTop = Math.max(0, Math.min(maxScroll, grid.scrollTop + delta));
        return;
      }
      if (event.key === 'a' && (event.ctrlKey || event.metaKey)) {
        event.preventDefault();
        event.stopPropagation();
        selectAll();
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
      // Split is a toggle: clicking again closes B so the single pane
      // returns to full width (Duong 2026-12-17: stuck half-width).
      if (model.snapshot().open) close();
      else void open(undefined, { activate: true });
    });
    elements.aButton?.addEventListener('click', () => setActivePane('A'));
    elements.bButton?.addEventListener('click', () => setActivePane('B'));
    elements.copyButton?.addEventListener('click', () => void transferToOther('copy'));
    elements.moveButton?.addEventListener('click', () => void transferToOther('move'));
    elements.swapButton?.addEventListener('click', () => void swap());
    elements.closeButton?.addEventListener('click', close);
    elements.backButton?.addEventListener('click', () => void backInPane());
    elements.forwardButton?.addEventListener('click', () => void forwardInPane());
    elements.upButton?.addEventListener('click', () => void parentInPane());
    elements.parentButton?.addEventListener('click', () => void parentInPane());
    elements.sort?.addEventListener('change', () => void setSecondary({ sort: elements.sort.value }));
    elements.viewButtons?.forEach(b => b.addEventListener('click', () => void setSecondary({ view: b.dataset.view })));
    elements.address?.addEventListener('keydown', event => {
      if (event.key === 'Enter') {
        event.preventDefault();
        void navigateSecondary(elements.address.value);
      } else if (event.key === 'Escape') {
        elements.address.value = secondary().path;
        elements.grid?.focus?.();
      }
    });
    elements.loadMoreButton?.addEventListener('click', () => void fetchList(false));
    elements.primaryGrid?.addEventListener('pointerdown', () => {
      if (model.snapshot().open) setActivePane('A', { focus: false });
    }, { passive: true });
    elements.primaryGrid?.addEventListener('focusin', () => {
      if (model.snapshot().open) setActivePane('A', { focus: false });
    });
    window.addEventListener('lantern:operation-completed', () => {
      if (model?.snapshot().open) void fetchList(true, { fresh: true });
    });
    window.addEventListener('resize', () => applyShell(), { passive: true });
    bindDivider();
  }

  function bindDivider() {
    const divider = elements.divider;
    if (!divider || divider.dataset.bound === '1') return;
    divider.dataset.bound = '1';
    let dragging = false;
    let dragStartX = 0;
    let lastTapAt = 0;
    let lastTapX = 0;
    const ratioFromClientX = clientX => {
      const aRect = document.getElementById('paneAContainer')
        ?.getBoundingClientRect?.();
      const total = panelTotalWidth();
      if (!aRect || total <= 0) return model.snapshot().ratio;
      return clampRatioForWidth((clientX - aRect.left) / total, total);
    };
    divider.addEventListener('pointerdown', event => {
      if (event.button !== undefined && event.button !== 0) return;
      dragging = true;
      dragStartX = event.clientX;
      divider.classList.add('dragging');
      document.body?.classList?.add('split-resizing');
      try { divider.setPointerCapture(event.pointerId); } catch (_) {}
      // Prevents native drag/selection stealing the pointer
      // (pointercancel mid-drag); double-click is detected manually
      // in endDrag because this also suppresses the dblclick event.
      event.preventDefault();
    });
    divider.addEventListener('dragstart', event => event.preventDefault());
    divider.addEventListener('pointermove', event => {
      if (!dragging) return;
      event.preventDefault();
      const ratio = ratioFromClientX(event.clientX);
      elements.pane?.parentNode?.style
        ?.setProperty('--lantern-split-ratio', String(ratio));
      divider.setAttribute('aria-valuenow', String(Math.round(ratio * 100)));
    });
    const endDrag = (event, commit) => {
      if (!dragging) return;
      dragging = false;
      divider.classList.remove('dragging');
      document.body?.classList?.remove('split-resizing');
      // pointercancel carries clientX=0; committing it would slam the
      // ratio to the minimum. Cancel reverts to the persisted ratio.
      if (commit && event?.clientX !== undefined) {
        const now = Date.now();
        const isTap = Math.abs(event.clientX - dragStartX) < 4;
        if (isTap && now - lastTapAt < 450
            && Math.abs(event.clientX - lastTapX) < 8) {
          lastTapAt = 0;
          setRatio(DEFAULT_RATIO);
        } else if (isTap) {
          // A tap must not commit a new ratio: converting the tap x
          // back through the tree/divider geometry shifts the divider
          // ~8px, so the second tap of a double-click misses it and
          // the 50/50 reset never fires (REG-PANEL-RESIZE).
          lastTapAt = now; lastTapX = event.clientX;
          applyRatio();
        } else {
          setRatio(ratioFromClientX(event.clientX));
        }
      } else {
        applyRatio();
      }
    };
    divider.addEventListener('pointerup', event => endDrag(event, true));
    divider.addEventListener('pointercancel', event => endDrag(event, false));
    divider.addEventListener('dblclick', event => {
      event.preventDefault();
      setRatio(DEFAULT_RATIO);
    });
    divider.addEventListener('keydown', event => {
      const step = event.shiftKey ? 0.1 : 0.02;
      const current = model.snapshot().ratio;
      let next = null;
      if (event.key === 'ArrowLeft') next = current - step;
      else if (event.key === 'ArrowRight') next = current + step;
      else if (event.key === 'Home') next = RATIO_MIN;
      else if (event.key === 'End') next = RATIO_MAX;
      else if (event.key === 'Enter' || event.key === '0') next = DEFAULT_RATIO;
      if (next === null) return;
      event.preventDefault();
      setRatio(next);
    });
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
      loading: false, error: '', restoreScroll: true, scrollTop: 0, scrollTimer: 0,
    };
    selection = createSelection();
    selection.replace(model.snapshot().secondary.selection, { notify: false });
    longPress = window.LanternSelection?.createLongPressController?.({
      onLongPress: (rel, point) => {
        selection.selectOnly(rel, { reason: 'long-press' });
        setActivePane('B', { focus: false });
        const card = elements.grid.querySelector(`.split-item[data-rel="${CSS.escape(rel)}"]`);
        if (card && point) {
          window.openContextMenu?.({ preventDefault() {}, stopPropagation() {},
            clientX: point.clientX, clientY: point.clientY }, card,
          { includeSelectionControls: true, triggerEl: card });
        }
      },
    }) || null;
    bindControls();
    bindGridEvents();
    initialized = true;
    initializeMarkdownWorkspace();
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

  // Each Markdown iframe is a real independent editor document. The existing
  // Explorer tab model owns pane identity; this module owns presentation only.
  let markdownWorkspace = null;
  let markdownPaneContainer = null;
  let markdownWorkspaceOpen = false;
  let markdownRenderQueued = false;
  const markdownFrames = new Map();
  const MARKDOWN_WORKSPACE_KEY = 'lantern:markdown-workspace-open';

  function isMarkdownDocument(path) {
    const clean = cleanPath(path);
    return /\.(?:md|markdown)$/i.test(clean) &&
      clean.split('/').every(part => part && part !== '.' && part !== '..');
  }

  function markdownDocumentUrl(path, paneId) {
    return '/api/plugin/preview?p=' + encodeURIComponent(path)
      + '&paneInstanceId=' + encodeURIComponent(paneId) + '&embedded=1';
  }

  function rememberMarkdownFrame(record) {
    const tabs = window.LanternExplorerTabs;
    const tab = tabs?.snapshot?.()?.tabs?.find(item => item.id === record.tabId);
    if (!tab) return;
    const modelPane = tab.panes.find(
      pane => pane.paneInstanceId === record.paneInstanceId
    );
    if (!modelPane || modelPane.path !== record.path) return;
    try {
      const win = record.frame.contentWindow;
      const editor = win?.__lanternMdVisual?.state;
      const mode = ['preview', 'visual', 'source'].includes(editor?.mode)
        ? editor.mode : modelPane.mode;
      const container = mode === 'visual' ? win.document.querySelector('.md-visual-host')
        : mode === 'source' ? win.document.querySelector('.cm-scroller') : null;
      const offsets = {
        top: win.scrollY || 0, left: win.scrollX || 0,
        nestedTop: container?.scrollTop || 0, nestedLeft: container?.scrollLeft || 0,
      };
      tabs.setPaneState(record.paneInstanceId, {
        mode,
        sourceRevision: editor?.paneBaseVersion || editor?.realVersion || modelPane.sourceRevision,
        scroll: {[mode]:offsets},
      }, record.tabId);
    } catch (_) {
      // A frame that is navigating may not have readable editor state yet.
    }
  }

  let markdownSyncGuard = 0;
  function markdownScrollBox(record) {
    try {
      const win = record.frame.contentWindow;
      return win?.document?.querySelector('.md-visual-host,.cm-scroller') || win?.document?.scrollingElement || null;
    } catch (_) { return null; }
  }
  function bindMarkdownSync(record) {
    const box = markdownScrollBox(record);
    if (!box || box.dataset?.lanternMdSync) return;
    if (box.dataset) box.dataset.lanternMdSync = '1';
    box.addEventListener('scroll', () => {
      if (Date.now() < markdownSyncGuard) return;
      const ratio = box.scrollHeight > box.clientHeight
        ? box.scrollTop / (box.scrollHeight - box.clientHeight) : 0;
      for (const other of markdownFrames.values()) {
        if (other === record || other.path !== record.path || other.role === record.role) continue;
        const target = markdownScrollBox(other);
        if (!target) continue;
        markdownSyncGuard = Date.now() + 80;
        target.scrollTop = ratio * Math.max(0, target.scrollHeight - target.clientHeight);
      }
    }, { passive: true });
  }
  function createMarkdownFrame(tabId, pane) {
    const section = document.createElement('section');
    section.className = 'md-workspace-pane';
    section.dataset.paneInstanceId = pane.paneInstanceId;
    section.setAttribute('aria-label', 'Markdown pane');
    const header = document.createElement('div');
    header.className = 'md-workspace-pane-header';
    const label = document.createElement('span');
    label.className = 'md-workspace-pane-label';
    const back = document.createElement('button');
    const forward = document.createElement('button');
    const filename = document.createElement('input');
    const close = document.createElement('button');
    for (const button of [back, forward, close]) {
      button.type = 'button';
      button.className = 'btn small';
    }
    back.textContent = '←'; back.setAttribute('aria-label','Pane history back');
    forward.textContent = '→'; forward.setAttribute('aria-label','Pane history forward');
    close.textContent = '×'; close.setAttribute('aria-label','Close Markdown pane');
    filename.type = 'text';
    filename.className = 'md-workspace-path';
    filename.setAttribute('aria-label', 'Markdown file path');
    filename.spellcheck = false;
    const frame = document.createElement('iframe');
    frame.className = 'md-workspace-frame';
    frame.title = 'Markdown editor';
    frame.setAttribute('loading','eager');
    header.append(label, back, forward, filename, close);
    section.append(header, frame);
    const record = {tabId, paneInstanceId:pane.paneInstanceId, section, frame,
      label, back, forward, filename, close, path:null};
    const navigate = index => {
      rememberMarkdownFrame(record);
      window.LanternExplorerTabs?.navigatePane?.(record.paneInstanceId, '', {historyIndex:index});
    };
    back.addEventListener('click', () => {
      const active = window.LanternExplorerTabs?.activeTab?.()?.panes.find(
        p => p.paneInstanceId === record.paneInstanceId);
      if (active && active.historyIndex > 0) navigate(active.historyIndex - 1);
    });
    forward.addEventListener('click', () => {
      const active = window.LanternExplorerTabs?.activeTab?.()?.panes.find(
        p => p.paneInstanceId === record.paneInstanceId);
      if (active && active.historyIndex < active.history.length-1) navigate(active.historyIndex+1);
    });
    filename.addEventListener('keydown', event => {
      if (event.key !== 'Enter') return;
      const path = cleanPath(filename.value);
      if (!isMarkdownDocument(path)) {
        event.preventDefault();
        adapter?.toast?.('Choose a relative .md or .markdown path inside the project');
        return;
      }
      rememberMarkdownFrame(record);
      window.LanternExplorerTabs?.navigatePane?.(record.paneInstanceId, path);
    });
    close.addEventListener('click', () => {
      rememberMarkdownFrame(record);
      window.LanternExplorerTabs?.closePane?.(record.paneInstanceId);
    });
    section.addEventListener('focusin', () => {
      window.LanternExplorerTabs?.setActivePane?.(record.paneInstanceId);
    });
    frame.addEventListener('load', () => {
      const paneNow = window.LanternExplorerTabs?.activeTab?.()?.panes.find(
        p => p.paneInstanceId === record.paneInstanceId
      );
      if (!paneNow) return;
      const offsets = paneNow.scroll?.[paneNow.mode];
      try {
        frame.contentWindow?.requestAnimationFrame(() => {
          if (offsets) {
            frame.contentWindow.scrollTo(offsets.left || 0, offsets.top || 0);
            const container = paneNow.mode === 'visual'
              ? frame.contentDocument.querySelector('.md-visual-host')
              : paneNow.mode === 'source' ? frame.contentDocument.querySelector('.cm-scroller') : null;
            if (container) {
              container.scrollTop = offsets.nestedTop || 0;
              container.scrollLeft = offsets.nestedLeft || 0;
            }
          }
        });
        frame.contentWindow?.addEventListener('pagehide', () => rememberMarkdownFrame(record));
        const markFocused = () => {
          window.LanternExplorerTabs?.setActivePane?.(record.paneInstanceId);
          scheduleMarkdownWorkspaceRender();
        };
        frame.contentWindow?.addEventListener('focus', markFocused);
        frame.contentDocument?.addEventListener('pointerdown', markFocused, { passive: true });
        bindMarkdownSync(record);
        if (paneNow.mode !== 'preview') {
          // Restore the stored mode in this one iframe; never move another
          // pane's editor or keyboard focus across tab/workspace reloads.
          const action = paneNow.mode === 'visual' ? 'visual-edit' : 'mode-source';
          frame.contentDocument?.querySelector('[data-action="' + action + '"]')?.click();
        }
      } catch (_) {}
    });
    return record;
  }

  function renderMarkdownWorkspace() {
    if (!markdownWorkspace || !markdownWorkspaceOpen) return;
    const tabs = window.LanternExplorerTabs;
    const snapshot = tabs?.snapshot?.();
    const active = tabs?.activeTab?.();
    if (!snapshot || !active) return;
    const valid = new Set(snapshot.tabs.flatMap(tab =>
      tab.panes.map(pane => tab.id + ':' + pane.paneInstanceId)
    ));
    for (const [key, record] of markdownFrames) {
      if (valid.has(key)) continue;
      record.section.remove();
      markdownFrames.delete(key);
    }
    // LRU bound: keep-alive editor iframes are heavy; cap at 9, evicting
    // oldest frames that are not in the active tab (state already saved
    // by rememberMarkdownFrame on hide/pagehide).
    const activeKeys = new Set(active.panes.map(p => active.id + ':' + p.paneInstanceId));
    while (markdownFrames.size > 9) {
      const oldest = [...markdownFrames.keys()].find(k => !activeKeys.has(k));
      if (!oldest) break;
      const record = markdownFrames.get(oldest);
      rememberMarkdownFrame(record);
      record.section.remove();
      markdownFrames.delete(oldest);
    }
    const add = markdownWorkspace.querySelector('#mdWorkspaceAdd');
    if (add) add.disabled = active.panes.length >= 3;
    const targetSelect = markdownWorkspace.querySelector('#mdWorkspaceTarget');
    if (targetSelect) {
      const wanted = targetSelect.value || 'active';
      targetSelect.innerHTML = '<option value="active">Active pane</option><option value="new">New pane</option>'
        + active.panes.map((p,i) => '<option value="' + p.paneInstanceId + '">Pane ' + (i+1) + '</option>').join('');
      targetSelect.value = [...targetSelect.options].some(o => o.value === wanted) ? wanted : 'active';
    }
    syncSharedMarkdownToolbar(active);
    for (const [index, pane] of active.panes.entries()) {
      const key = active.id + ':' + pane.paneInstanceId;
      let record = markdownFrames.get(key);
      if (!record) {
        record = createMarkdownFrame(active.id, pane);
        markdownFrames.set(key, record);
        markdownPaneContainer.appendChild(record.section);
      }
      record.section.hidden = false;
      record.section.style.order = String(index);
      record.section.classList.toggle('active', active.activePaneId === pane.paneInstanceId);
      record.label.textContent = 'Pane ' + (index + 1) + ' \u00b7 ' + (pane.mode === 'preview' ? 'Preview' : 'Editor');
      record.role = pane.mode === 'preview' ? 'preview' : 'editor';
      if (document.activeElement !== record.filename) record.filename.value = pane.path;
      record.back.disabled = pane.historyIndex <= 0;
      record.forward.disabled = pane.historyIndex >= pane.history.length-1;
      record.close.disabled = active.panes.length <= 1;
      if (pane.path !== record.path) {
        record.path = pane.path;
        if (isMarkdownDocument(pane.path)) {
          record.frame.hidden = false;
          record.frame.src = markdownDocumentUrl(pane.path, pane.paneInstanceId);
        } else {
          record.frame.hidden = true;
        }
      }
    }
    for (const [key, record] of markdownFrames) {
      if (!key.startsWith(active.id + ':')) record.section.hidden = true;
      else if (!active.panes.some(p => p.paneInstanceId === record.paneInstanceId)) {
        record.section.hidden = true;
      }
    }
  }

  function scheduleMarkdownWorkspaceRender() {
    if (markdownRenderQueued || !markdownWorkspaceOpen) return;
    markdownRenderQueued = true;
    window.requestAnimationFrame(() => {
      markdownRenderQueued = false;
      renderMarkdownWorkspace();
    });
  }

  function showMarkdownWorkspace(path, options = {}) {
    // Compat alias: open markdown inside the focused panel.
    const mdTarget = cleanPath(path || '') ||
      uniquePaths(adapter?.selectedPrimary?.() || []).find(isMarkdownDocument) || '';
    if (!mdTarget) { adapter?.toast?.('Select a Markdown file first'); return false; }
    const panel = options.panel || activePane();
    if (window.LanternPanes?.openInPanel) {
      return window.LanternPanes.openInPanel(panel, mdTarget, { kind: 'markdown', mode: options.mode });
    }
    const tabs = window.LanternExplorerTabs;
    if (!markdownWorkspace || !tabs?.activeTab?.()) return false;
    let target = cleanPath(path || '');
    if (!target) {
      target = uniquePaths(adapter?.selectedPrimary?.() || [])
        .find(isMarkdownDocument) || '';
    }
    if (!target) {
      target = tabs.activeTab().panes.find(p => isMarkdownDocument(p.path))?.path || '';
    }
    if (!isMarkdownDocument(target)) {
      adapter?.toast?.('Select a Markdown file in Explorer, then open Markdown panes');
      return false;
    }
    const active = tabs.activeTab();
    const selector = markdownWorkspace.querySelector('#mdWorkspaceTarget');
    const wanted = options.targetPaneId || selector?.value || 'active';
    const existing = active.panes.find(p => p.path === target);
    let pane;
    if (wanted === 'new') {
      pane = existing || tabs.openPane({path: target}) || active.panes[0];
    } else if (wanted !== 'active') {
      pane = active.panes.find(p => p.paneInstanceId === wanted) || existing || active.panes[0];
      if (!existing && pane.path !== target) tabs.navigatePane(pane.paneInstanceId, target);
    } else {
      // Markdown opens as a tab in the active pane; never duplicate the same
      // document identically in another pane.
      pane = existing || active.panes.find(p => p.paneInstanceId === active.activePaneId) || active.panes[0];
      if (!existing && pane.path !== target) tabs.navigatePane(pane.paneInstanceId, target);
    }
    tabs.setActivePane(pane.paneInstanceId);
    markdownWorkspaceOpen = true;
    markdownWorkspace.hidden = false;
    document.body?.classList.add('md-workspace-open');
    try { window.sessionStorage?.setItem(MARKDOWN_WORKSPACE_KEY, '1'); } catch (_) {}
    renderMarkdownWorkspace();
    markdownWorkspace.querySelector('#mdWorkspaceClose')?.focus();
    return true;
  }

  function hideMarkdownWorkspace() {
    for (const record of markdownFrames.values()) rememberMarkdownFrame(record);
    markdownWorkspaceOpen = false;
    if (markdownWorkspace) markdownWorkspace.hidden = true;
    document.body?.classList.remove('md-workspace-open');
    try { window.sessionStorage?.setItem(MARKDOWN_WORKSPACE_KEY, '0'); } catch (_) {}
    elements?.openButton?.focus?.();
  }


  /* ---------- Shared Markdown toolbar (one, for the focused pane) ----------
   * Shared vs per-pane: content/tab/path/history/mode/scroll/draft are
   * per-pane state (tabs model + one iframe document per pane). Controls
   * cannot be operated on both sides at once, so mode/save/terminal/
   * split/wrap/version/formatting exist ONCE here and act on the focused
   * pane by proxy-clicking the same control inside that pane's document.
   * Embedded pane documents hide their own bar/ribbon (plugin.py). */
  let sharedMdToolbar = null;
  function focusedMarkdownRecord() {
    const active = window.LanternExplorerTabs?.activeTab?.();
    if (!active) return null;
    return markdownFrames.get(active.id + ':' + active.activePaneId) || null;
  }
  function clickInFocusedMarkdown(selector) {
    try {
      const el = focusedMarkdownRecord()?.frame?.contentDocument?.querySelector(selector);
      if (!el) return false;
      el.click();
      return true;
    } catch (_) { return false; }
  }
  function syncSharedMarkdownToolbar(active) {
    if (!sharedMdToolbar || !active) return;
    const pane = active.panes.find(p => p.paneInstanceId === active.activePaneId) || active.panes[0];
    const label = sharedMdToolbar.querySelector('#mdWorkspaceTabLabel');
    if (label && pane) {
      const index = active.panes.indexOf(pane);
      label.textContent = 'Pane ' + (index + 1) + '/' + active.panes.length + ' · ' + pane.path;
      label.title = pane.path;
    }
    for (const btn of sharedMdToolbar.querySelectorAll('[data-shared-md-mode]')) {
      btn.setAttribute('aria-pressed', String(btn.dataset.sharedMdMode === (pane?.mode || 'preview')));
    }
    const wrapBtn = sharedMdToolbar.querySelector('[data-shared-md-wrap]');
    if (wrapBtn) {
      let on = true;
      try { on = localStorage.getItem('lantern-md-source-wrap') !== 'off'; } catch (_) {}
      wrapBtn.textContent = on ? '↵ Wrap: ON' : '→ Wrap: OFF';
      wrapBtn.setAttribute('aria-pressed', String(on));
    }
  }
  function buildSharedMarkdownToolbar(toolbar) {
    sharedMdToolbar = toolbar;
    const mk = (label, title, onClick, dataset = {}) => {
      const b = document.createElement('button');
      b.type = 'button'; b.className = 'btn small md-shared-btn';
      b.textContent = label; b.title = title;
      for (const [k, v] of Object.entries(dataset)) b.dataset[k] = v;
      // Keep the focused pane's text selection: do not steal focus.
      b.addEventListener('mousedown', ev => ev.preventDefault());
      b.addEventListener('click', onClick);
      return b;
    };
    const group = (label, buttons) => {
      const g = document.createElement('span');
      g.className = 'md-shared-group'; g.setAttribute('role', 'group');
      g.setAttribute('aria-label', label);
      g.append(...buttons);
      return g;
    };
    const proxy = selector => () => { clickInFocusedMarkdown(selector); };
    const modes = group('Markdown mode (focused pane)', [
      ['preview', 'mode-preview', 'Preview'],
      ['visual', 'visual-edit', 'Edit'],
      ['source', 'mode-source', 'Source'],
    ].map(([mode, action, label]) => mk(label, label + ' (focused pane)', () => {
      const active = window.LanternExplorerTabs?.activeTab?.();
      if (active) window.LanternExplorerTabs.setPaneState(active.activePaneId, { mode });
      clickInFocusedMarkdown('[data-action="' + action + '"]');
      syncSharedMarkdownToolbar(window.LanternExplorerTabs?.activeTab?.());
    }, { sharedMdMode: mode })));
    const doc = group('Document (focused pane)', [
      mk('Save', 'Save focused pane (Ctrl+S)', proxy('[data-action="md-save"]')),
      mk('⌨️ Terminal', 'Toggle shared terminal drawer (Ctrl+`)', () => {
        // One shared terminal drawer in the parent, bound to active pane.
        if (typeof window.toggleTerminal === 'function') window.toggleTerminal();
        else clickInFocusedMarkdown('#mdTerminalBtn');
      }),
      mk('🕒 Version ▾', 'Versions of focused pane document', proxy('#mdVersionDiffBtn')),
    ]);
    const splitModes = group('Parallel split (focused pane)', [
      ['off', '1 Pane'], ['E-P', 'E ∥ P'], ['S-P', 'S ∥ P'], ['S-E', 'S ∥ E'],
    ].map(([id, label]) => mk(label, 'Parallel split: ' + label,
      proxy('[data-action="split-' + id + '"]'))).concat([
      mk('⇄ Swap L/R', 'Swap left/right in parallel split', proxy('[data-action="split-swap"]')),
      mk('↵ Wrap: ON', 'Toggle source wrap', () => {
        clickInFocusedMarkdown('[data-action="source-wrap"]');
        syncSharedMarkdownToolbar(window.LanternExplorerTabs?.activeTab?.());
      }, { sharedMdWrap: '1' }),
    ]));
    const format = group('Formatting (focused pane)', [
      ['undo', '↶'], ['redo', '↷'], ['block-p', 'P'], ['block-h1', 'H1'],
      ['block-h2', 'H2'], ['block-h3', 'H3'], ['block-quote', '❝'],
      ['block-code', '</>'], ['bold', 'B'], ['italic', 'I'], ['strike', 'S'],
      ['inline-code', '<>'], ['highlight', '🖍'], ['link', '🔗'],
      ['ul', '• List'], ['ol', '1. List'], ['task', '☑ Task'],
      ['insert-table', '⊞ +Table'], ['insert-hr', '―'], ['insert-p', '＋ Block'],
      ['toggle-raw-block', '⌨ Hybrid'],
    ].map(([cmd, label]) => mk(label, 'Format focused pane: ' + cmd,
      proxy('[data-docx-cmd="' + cmd + '"]'))).concat(
      [['up', '↑'], ['down', '↓'], ['dup', '⧉'], ['del', '🗑']].map(([cmd, label]) =>
        mk(label, 'Block ' + cmd + ' (focused pane)', proxy('[data-docx-blk="' + cmd + '"]')))));
    toolbar.append(modes, doc, splitModes, format);
  }

  function initializeMarkdownWorkspace() {
    // Markdown workspace concept removed: markdown follows the panel
    // (gallery_panes panel content). No overlay, no Markdown panes button.
    return;
    if (markdownWorkspace || !elements?.openButton) return;
    const button = document.createElement('button');
    button.id = 'openMarkdownWorkspaceBtn';
    button.type = 'button';
    button.className = 'btn small';
    button.textContent = 'Markdown panes';
    button.setAttribute('aria-label', 'Open one to three Markdown editor panes');
    button.addEventListener('click', () => showMarkdownWorkspace());
    elements.openButton.insertAdjacentElement('afterend', button);
    markdownWorkspace = document.createElement('section');
    markdownWorkspace.id = 'markdownPaneWorkspace';
    markdownWorkspace.className = 'md-workspace';
    markdownWorkspace.setAttribute('role', 'dialog');
    markdownWorkspace.setAttribute('aria-modal', 'true');
    markdownWorkspace.setAttribute('aria-label', 'Independent Markdown panes');
    markdownWorkspace.hidden = true;
    const toolbar = document.createElement('div');
    toolbar.className = 'md-workspace-toolbar';
    const title = document.createElement('strong');
    title.id = 'mdWorkspaceTabLabel';
    const scrollToPane = change => {
      const tabs = window.LanternExplorerTabs;
      const state = tabs?.activeTab?.();
      if (!state) return;
      const paneWidth = markdownPaneContainer?.querySelector('.md-workspace-pane:not([hidden])')?.offsetWidth;
      const index = paneWidth
        ? Math.round(markdownPaneContainer.scrollLeft / (paneWidth + 5))
        : state.panes.findIndex(item => item.paneInstanceId === state.activePaneId);
      const target = state.panes[Math.max(0, Math.min(state.panes.length - 1, index + change))];
      if (!target) return;
      tabs.setActivePane(target.paneInstanceId);
      markdownFrames.get(state.id + ':' + target.paneInstanceId)?.section?.scrollIntoView?.({
        block: 'nearest', inline: 'start', behavior: 'smooth',
      });
    };
    const prevPane = document.createElement('button');
    prevPane.id = 'mdWorkspacePrev';
    prevPane.type = 'button';
    prevPane.className = 'btn small';
    prevPane.textContent = 'Previous pane';
    prevPane.addEventListener('click', () => scrollToPane(-1));
    const nextPane = document.createElement('button');
    nextPane.id = 'mdWorkspaceNext';
    nextPane.type = 'button';
    nextPane.className = 'btn small';
    nextPane.textContent = 'Next pane';
    nextPane.addEventListener('click', () => scrollToPane(1));
    const add = document.createElement('button');
    add.id = 'mdWorkspaceAdd'; add.type = 'button';
    add.className = 'btn small';
    add.textContent = 'Editor + Preview';
    add.addEventListener('click', () => {
      const tabs = window.LanternExplorerTabs;
      const current = tabs?.activeTab?.();
      const existing = current?.panes.find(p => p.paneInstanceId === current.activePaneId);
      const path = isMarkdownDocument(existing?.path) ? existing.path :
        current?.panes.find(p => isMarkdownDocument(p.path))?.path;
      if (!path || !current) return;
      const same = current.panes.filter(p => p.path === path);
      const editor = same.find(p => p.mode !== 'preview');
      const preview = same.find(p => p.mode === 'preview');
      if (editor && preview) { tabs.setActivePane(preview.paneInstanceId); return; }
      if (!editor && preview) tabs.setPaneState(preview.paneInstanceId, {mode:'visual'});
      const created = tabs.openPane({path});
      if (created) {
        tabs.setPaneState(created.paneInstanceId, {mode:'preview'});
        window.requestAnimationFrame(() => {
          markdownFrames.get(current.id + ':' + created.paneInstanceId)?.section?.scrollIntoView?.({
            block:'nearest', inline:'start', behavior:'auto',
          });
        });
      }
    });
    const close = document.createElement('button');
    close.id = 'mdWorkspaceClose'; close.type = 'button';
    close.className = 'btn small'; close.textContent = 'Close workspace';
    close.addEventListener('click', hideMarkdownWorkspace);
    const targetSelect = document.createElement('select');
    targetSelect.id = 'mdWorkspaceTarget';
    targetSelect.className = 'select compact md-workspace-target';
    targetSelect.setAttribute('aria-label', 'Open Markdown in pane');
    targetSelect.innerHTML = '<option value="active">Active pane</option><option value="new">New pane</option>';
    toolbar.append(title);
    buildSharedMarkdownToolbar(toolbar);
    toolbar.append(targetSelect, prevPane, nextPane, add, close);
    markdownPaneContainer = document.createElement('div');
    markdownPaneContainer.className = 'md-workspace-columns';
    const swipeStrip = document.createElement('div');
    swipeStrip.id = 'mdWorkspaceSwipe';
    swipeStrip.className = 'md-workspace-swipe';
    swipeStrip.textContent = 'Swipe left or right to move between panes';
    swipeStrip.tabIndex = 0;
    swipeStrip.setAttribute('role','group');
    swipeStrip.setAttribute('aria-label','Swipe or use arrow keys to navigate Markdown panes');
    let touchOrigin = null;
    swipeStrip.addEventListener('touchstart', event => {
      if (event.touches.length !== 1) return;
      const current = window.LanternExplorerTabs?.activeTab?.();
      touchOrigin = {
        x:event.touches[0].clientX, y:event.touches[0].clientY,
        left:markdownPaneContainer.scrollLeft,
        index:Math.max(0, (() => {
          const width = markdownPaneContainer.querySelector('.md-workspace-pane:not([hidden])')?.offsetWidth;
          return width ? Math.round(markdownPaneContainer.scrollLeft / (width + 5))
            : (current?.panes.findIndex(pane => pane.paneInstanceId === current.activePaneId) ?? 0);
        })()),
      };
      // Mandatory scroll snap must not quantize every intermediate touchmove.
      markdownPaneContainer.style.scrollSnapType = 'none';
    }, {passive:true});
    swipeStrip.addEventListener('touchmove', event => {
      if (!touchOrigin || event.touches.length !== 1) return;
      const dx = touchOrigin.x - event.touches[0].clientX;
      const dy = touchOrigin.y - event.touches[0].clientY;
      if (Math.abs(dx) < 8 || Math.abs(dx) < Math.abs(dy)) return;
      markdownPaneContainer.scrollLeft = touchOrigin.left + dx;
      event.preventDefault();
    }, {passive:false});
    swipeStrip.addEventListener('touchend', event => {
      const start = touchOrigin;
      touchOrigin = null;
      markdownPaneContainer.style.scrollSnapType = '';
      const tabs = window.LanternExplorerTabs;
      const state = tabs?.activeTab?.();
      const paneWidth = markdownPaneContainer.querySelector('.md-workspace-pane:not([hidden])')?.offsetWidth;
      if (!state || !paneWidth) return;
      const dx = start ? start.x - (event.changedTouches[0]?.clientX ?? start.x) : 0;
      const dy = start ? start.y - (event.changedTouches[0]?.clientY ?? start.y) : 0;
      const deliberateSwipe = Math.abs(dx) >= 48 && Math.abs(dx) > Math.abs(dy);
      const index = Math.max(0, Math.min(state.panes.length - 1,
        deliberateSwipe ? start.index + (dx > 0 ? 1 : -1)
          : Math.round(markdownPaneContainer.scrollLeft / (paneWidth + 5)),
      ));
      tabs.setActivePane(state.panes[index].paneInstanceId);
      markdownPaneContainer.scrollLeft = index * (paneWidth + 5);
    }, {passive:true});
    swipeStrip.addEventListener('touchcancel', () => {
      touchOrigin = null;
      markdownPaneContainer.style.scrollSnapType = '';
    }, {passive:true});
    swipeStrip.addEventListener('keydown', event => {
      if (event.key === 'ArrowRight') { event.preventDefault(); scrollToPane(1); }
      if (event.key === 'ArrowLeft') { event.preventDefault(); scrollToPane(-1); }
    });
    markdownWorkspace.append(toolbar, swipeStrip, markdownPaneContainer);
    document.body.appendChild(markdownWorkspace);
    window.addEventListener('lantern:explorer-tabs-updated', scheduleMarkdownWorkspaceRender);
    window.addEventListener('pagehide', () => {
      for (const record of markdownFrames.values()) rememberMarkdownFrame(record);
    });
    try {
      if (window.sessionStorage?.getItem(MARKDOWN_WORKSPACE_KEY) === '1') {
        showMarkdownWorkspace();
      }
    } catch (_) {}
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
    setRatio,
    resetRatio: () => setRatio(DEFAULT_RATIO),
    normalizeRatio,
    clampRatioForWidth,
    openInOtherPane,
    openMarkdownWorkspace: showMarkdownWorkspace,
    closeMarkdownWorkspace: hideMarkdownWorkspace,
    refreshSecondary: () => fetchList(true, { fresh: true }),
    // Pane B as seen by the shared toolbar, selection bar, menus and shortcuts.
    backInPane, forwardInPane, parentInPane, navigateSecondary, restoreSecondaryTab,
    setSecondary, syncHistoryButtons: updateHistoryButtons,
    selectedSecondary: () => selection?.values?.() || [],
    selectSecondaryOnly: rel => selection?.selectOnly?.(rel, { reason: 'context-menu' }),
    selectAllSecondary: selectAll,
    clearSecondarySelection: () => selection?.clear?.({ reason: 'clear' }),
    secondaryItem: itemForPath,
    secondaryCount: () => runtime?.total || 0,
    secondaryShown: () => ({
      shown: (runtime?.items || []).filter(item => !item.special).length,
      total: runtime?.total || 0, hasMore: Boolean(runtime?.hasMore),
    }),
    renderSecondary: render,
    copyToOther: () => transferToOther('copy'),
    moveToOther: () => transferToOther('move'),
  };
})();
