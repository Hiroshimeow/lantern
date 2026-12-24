/* Lantern v9.25 — Windows-Grade File Explorer & Gallery Core */
(() => {
  'use strict';

  const $ = s => document.querySelector(s);
  const $$ = s => Array.from(document.querySelectorAll(s));
  const defaults = window.APP?.defaults || {};
  const t = (k, fb = '') => window.LanternI18n?.t?.(k, fb) || fb || k;
  const ask = window.LanternDialog;
  const isMobileViewport = () => Number(window.innerWidth || 1200) <= 900;

  function prefKey(k) { return 'lanDrive:' + k; }
  function pref(k, fallback) {
    if (window.LanternSettings) return window.LanternSettings?.get?.(k, fallback) ?? fallback;
    try { const v = localStorage.getItem(prefKey(k)); return v === null ? fallback : v; }
    catch (_) { return fallback; }
  }
  function setPref(k, value) {
    if (window.LanternSettings) { window.LanternSettings?.set?.(k, value); return; }
    try { localStorage.setItem(prefKey(k), String(value)); } catch (_) {}
  }

  // REG-VIEW-THREE: Details, Medium icons ('grid') and Large icons; older saved values map onto them.
  const listingView = v => (v === 'details' || v === 'list' ? 'details' : v === 'large' ? 'large' : 'grid');

  const state = {
    view: listingView(pref('view', defaults.default_view || 'grid')),
    sort: pref('sort', defaults.default_sort || 'name-asc'),
    limit: Number(pref('page_limit', pref('limit', String(defaults.page_limit || 220)))),
    foldersFirst: pref('folders_first', String(defaults.folders_first ?? true)) !== 'false',
    recursiveDepth: pref('recursive_depth', '0'),
    thumbFit: pref('thumb_fit', 'contain'),
    folderPreview: pref('folder_preview', String(defaults.folder_preview_enabled ?? true)) !== 'false',
    previewAnimation: pref('preview_animation', defaults.folder_preview_animation || 'fade'),
    previewPane: !isMobileViewport() && pref('preview_pane_enabled', 'false') === 'true',
    uploadConflict: pref('upload_conflict', defaults.upload_conflict || 'ask'),
    pluginEnabled: Boolean(window.APP?.plugin?.enabled),
    items: [],
    offset: 0,
    total: 0,
    hasMore: false,
    loading: false,
    selected: new Set(),
    lastSelectedRel: '',
    clipboard: null, // { mode: 'copy' | 'cut', paths: [...] }
    listPreview: null,
    suppressClick: false,
    searchTimer: 0,
    listingQuery: '', // query the current DOM listing was fetched with
    navHistory: [String(window.APP?.currentPath || '').replace(/^\/+|\/+$/g, '')],
    navIndex: 0,
    showHidden: Boolean(window.LanternTabState?.getShowHidden?.()),
    lang: pref('lang', 'en'),
    lastError: null,
  };
  const selection = window.LanternSelection
    ? window.LanternSelection.createModel()
    : null;
  if (selection) {
    state.selected = selection.selected;
    Object.defineProperty(state, 'lastSelectedRel', {
      configurable: true,
      enumerable: true,
      get: () => selection.anchor || '',
      set: value => { selection.anchor = String(value || ''); },
    });
  }
  window.LanternAppState = state;
  window.state = state;
  window.LanternSelectionModel = selection;

  const grid = $('#grid');
  const q = $('#q');
  const sidePreview = $('#sidePreview');
  const toastBox = $('#toast');

  /* ---- Focused pane: one toolbar, one selection bar, one search box ----
   * Pane A is this module's state, pane B is LanternSplitPanes. Every shared
   * control asks these helpers which pane the user is in. */
  const splitOpen = () => Boolean(window.LanternSplitPanes?.snapshot?.()?.open);
  const paneB = () => {
    const panes = window.LanternSplitPanes;
    const snap = panes?.snapshot?.();
    return snap?.open && snap.activePane === 'B' ? panes : null;
  };
  const focusedState = () => paneB()?.snapshot().secondary || state;
  const focusedPath = () => paneB()?.snapshot().secondary.path ?? currentPath();
  const focusedSelection = () => paneB()?.selectedSecondary() ?? selectedArray();
  function focusedCard(rel) {
    if (!rel) return null;
    const cards = paneB() ? '#splitPaneGrid .split-item' : '.card';
    return document.querySelector(`${cards}[data-rel="${CSS.escape(rel)}"]`);
  }
  function clearFocusedSelection(reason) {
    const b = paneB();
    if (b) b.clearSecondarySelection(); else clearSelection(reason);
  }
  // A file operation can change either listing, so both open panes refresh.
  function refreshPanes() {
    clearFolderCache();
    return Promise.all([softRefresh(), splitOpen() ? window.LanternSplitPanes.refreshSecondary() : null]);
  }
  // #q shows the focused pane's search text. Pane A keeps its own copy, so
  // a background refresh of A never searches with pane B's text.
  let queryOwner = 'A';
  let primaryQueryText = '';
  const primaryQuery = () => (queryOwner === 'A' ? (q?.value || '') : primaryQueryText);
  function setPrimaryQuery(value) {
    primaryQueryText = String(value || '');
    if (queryOwner === 'A' && q) q.value = primaryQueryText;
  }

  function escHtml(s) {
    return String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function enc(s) { return encodeURIComponent(String(s || '')).replace(/%2F/g, '/'); }
  // REG-SEARCH-MODE: highlight the matched substring in card names.
  function searchHighlight(name) {
    const raw = String(name ?? '');
    const kw = primaryQuery().trim();
    if (!kw) return escHtml(raw);
    const at = raw.toLowerCase().indexOf(kw.toLowerCase());
    if (at < 0) return escHtml(raw);
    return escHtml(raw.slice(0, at)) + '<mark class="search-hit">'
      + escHtml(raw.slice(at, at + kw.length)) + '</mark>'
      + escHtml(raw.slice(at + kw.length));
  }
  function currentPath() { return String(window.APP?.currentPath || '').replace(/^\/+|\/+$/g, ''); }
  let explorerTabRestoreInProgress = false;
  let explorerTabScrollTimer = 0;
  let pendingExplorerScrollRestore = null;

  function explorerUsesPaneScroll() {
    return true; // fluid shell: pane grid always owns scroll
  }

  function captureExplorerScroll() {
    return {
      scrollY: Math.max(0, Number(grid?.scrollTop || 0)),
      gridScrollTop: Math.max(0, Number(grid?.scrollTop || 0)),
    };
  }

  function restoreExplorerScroll(snapshot = {}) {
    // Preserve both adaptive viewport owners. The grid is not scrollable in
    // single-pane mode; document scrolling is disabled in split mode. Keeping
    // both offsets warm also survives split initialization after tab restore.
    // Fluid full-edge shell: the pane grid is the only scroll owner.
    if (grid) grid.scrollTop = Math.max(0, Number(snapshot.gridScrollTop ?? snapshot.scrollY ?? 0));
  }

  function resetExplorerScroll() {
    restoreExplorerScroll({ scrollY: 0, gridScrollTop: 0 });
  }

  function explorerTabTitle(path) {
    const clean = String(path || '').replace(/^\/+|\/+$/g, '');
    if (!clean) return 'Root';
    const parts = clean.split('/').filter(Boolean);
    return parts[parts.length - 1] || 'Root';
  }

  function captureExplorerTabState() {
    return {
      path: currentPath(),
      title: explorerTabTitle(currentPath()),
      navHistory: Array.isArray(state.navHistory) ? state.navHistory.slice() : [currentPath()],
      navIndex: Number.isInteger(state.navIndex) ? state.navIndex : 0,
      sort: state.sort,
      view: state.view,
      query: primaryQuery(),
      recursiveDepth: String(state.recursiveDepth || '0'),
      foldersFirst: Boolean(state.foldersFirst),
      showHidden: Boolean(state.showHidden),
      ...captureExplorerScroll(),
    };
  }

  async function restoreExplorerTabState(snapshot, meta = {}) {
    if (!snapshot) return false;
    explorerTabRestoreInProgress = true;
    try {
      state.navHistory = Array.isArray(snapshot.navHistory) && snapshot.navHistory.length
        ? snapshot.navHistory.slice()
        : [String(snapshot.path || '')];
      state.navIndex = Math.max(0, Math.min(
        state.navHistory.length - 1,
        Number.isInteger(snapshot.navIndex) ? snapshot.navIndex : state.navHistory.length - 1,
      ));
      state.sort = String(snapshot.sort || state.sort);
      state.view = listingView(snapshot.view || state.view);
      state.recursiveDepth = String(snapshot.recursiveDepth || '0');
      state.foldersFirst = snapshot.foldersFirst !== false;
      state.showHidden = Boolean(snapshot.showHidden);
      setPrimaryQuery(snapshot.query);
      const mobileQ = $('#mobileQ');
      if (mobileQ) mobileQ.value = q?.value || '';
      const showHidden = $('#showHiddenToggle');
      if (showHidden) showHidden.checked = state.showHidden;
      $('#searchClearBtn')?.classList.toggle('hidden', !(q?.value || ''));
      window.LanternTabState?.setShowHidden?.(state.showHidden);
      syncControls();
      applyView();
      updateNavButtons();
      // REG-URL-SESSION-OVERRIDE: a deep link / edited URL wins over the
      // restored session tab. Only the initial restore may be overridden;
      // explicit tab switches keep their stored path.
      let targetPath = snapshot.path || '';
      if (meta.initial) {
        let urlPath = '';
        try { urlPath = decodeURIComponent((window.LanternBase ? window.LanternBase.pathname() : location.pathname)).replace(/^\/+|\/+$/g, ''); } catch (_) {}
        if (urlPath !== String(targetPath).replace(/^\/+|\/+$/g, '')) {
          targetPath = urlPath;
          state.navHistory = state.navHistory.slice(0, state.navIndex + 1);
          if (state.navHistory[state.navHistory.length - 1] !== urlPath) state.navHistory.push(urlPath);
          state.navIndex = state.navHistory.length - 1;
          setPrimaryQuery('');
        }
      }
      const ok = await navigateToFolder(targetPath, {
        skipHistory: true,
        commitNavIndex: state.navIndex,
        keepSearch: true,
        fromExplorerTab: true,
        keepFile: Boolean(meta.initial), // a reload restores the open file too
      });
      if (!ok) return false;
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      if (meta.initial && meta.reason === 'reload') {
        // The primary grid is not scrollable until split-pane initialization
        // applies its shell. Keep the persisted tab offset out of the early
        // captureActive() pass, which would otherwise overwrite it with zero.
        pendingExplorerScrollRestore = {
          scrollY: Math.max(0, Number(snapshot.scrollY || 0)),
          gridScrollTop: Math.max(0, Number(snapshot.gridScrollTop || 0)),
        };
      } else {
        restoreExplorerScroll(snapshot);
      }
      return true;
    } finally {
      explorerTabRestoreInProgress = false;
    }
  }

  function syncExplorerTab(options = {}) {
    if (explorerTabRestoreInProgress) return null;
    return window.LanternExplorerTabs?.syncActive?.({ render: options.render !== false }) || null;
  }

  function scheduleExplorerTabSync() {
    clearTimeout(explorerTabScrollTimer);
    explorerTabScrollTimer = setTimeout(() => syncExplorerTab({ render: false }), 120);
  }

  function openExplorerTab(path, options = {}) {
    return window.LanternExplorerTabs?.openPath?.(path, {
      activate: options.activate !== false,
      preserveSearch: Boolean(options.preserveSearch),
      focus: options.focus !== false,
    }) || Promise.resolve(null);
  }

  function selectedArray() {
    return selection ? selection.values() : Array.from(state.selected);
  }

  function visibleCardPaths() {
    return $$('.card[data-rel]').map(card => card.dataset.rel).filter(Boolean);
  }

  function clearSelection(reason = 'clear') {
    if (selection) selection.clear({ notify: false, reason });
    else {
      state.selected.clear();
      state.lastSelectedRel = '';
    }
  }

  function replaceSelection(paths, options = {}) {
    const clean = Array.from(paths || []).filter(Boolean);
    if (selection) {
      selection.replace(clean, {
        anchor: options.anchor,
        cursor: options.cursor,
        active: options.active,
        notify: false,
        reason: options.reason || 'replace',
      });
    } else {
      state.selected = new Set(clean);
      state.lastSelectedRel = options.anchor || clean[0] || '';
    }
  }

  function selectOnly(rel, reason = 'select-only') {
    if (selection) selection.selectOnly(rel, { notify: false, reason });
    else {
      state.selected.clear();
      if (rel) state.selected.add(rel);
      state.lastSelectedRel = rel || '';
    }
  }

  function reconcileSelectionModel(paths, options = {}) {
    if (selection) {
      return selection.reconcile(paths, {
        notify: false,
        reason: options.reason || 'reconcile',
      });
    }
    const visible = new Set(paths || []);
    let changed = false;
    for (const rel of Array.from(state.selected)) {
      if (!visible.has(rel)) {
        state.selected.delete(rel);
        changed = true;
      }
    }
    if (state.lastSelectedRel && !visible.has(state.lastSelectedRel)) {
      state.lastSelectedRel = '';
    }
    return changed;
  }

  function selectionColumnCount() {
    const cards = $$('.card[data-rel]');
    if (cards.length < 2 || grid?.classList.contains('list') || grid?.classList.contains('view-details')) {
      return 1;
    }
    const firstTop = Math.round(cards[0].getBoundingClientRect().top);
    let columns = 0;
    for (const card of cards) {
      if (Math.abs(Math.round(card.getBoundingClientRect().top) - firstTop) > 3) break;
      columns += 1;
    }
    return Math.max(1, columns);
  }

  function focusSelectionCursor() {
    const rel = selection?.cursor || selectedArray()[0] || '';
    if (!rel) return false;
    const card = document.querySelector(`.card[data-rel="${CSS.escape(rel)}"]`);
    if (!card) return false;
    try { card.focus({ preventScroll: true }); } catch (_) { card.focus?.(); }
    card.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
    return true;
  }

  function moveSelectionCursor(event) {
    if (!selection) return false;
    const key = event?.key;
    if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(key)) return false;
    const ordered = visibleCardPaths();
    if (!ordered.length) return false;
    const target = selection.moveCursor(ordered, key, {
      columns: selectionColumnCount(),
      extendRange: Boolean(event.shiftKey),
      moveOnly: Boolean(event.ctrlKey || event.metaKey),
      notify: false,
      reason: 'keyboard',
    });
    if (!target) return false;
    updateSelectionUI();
    focusSelectionCursor();
    return true;
  }

  function fileUrl(rel) { return '/' + enc(rel); }
  function previewUrl(rel) { return '/api/plugin/preview?p=' + encodeURIComponent(rel); }
  function isMediaKind(kind) { return Boolean(window.LanternMedia?.isMediaKind?.(kind)); }
  function findLoadedItem(rel) { return state.items.find(it => !it.special && it.rel === rel) || null; }

  function toast(msg) {
    if (!toastBox) { console.log(msg); return; }
    const el = document.createElement('div');
    el.textContent = String(msg || '');
    toastBox.appendChild(el);
    setTimeout(() => el.remove(), 3200);
  }

  function pathHref(path) {
    const clean = String(path || '').replace(/^\/+|\/+$/g, '');
    return clean ? '/' + enc(clean) + '/' : '/';
  }
  function cachePrefixForPath(path) { return 'lanDrive:list:' + pathHref(path) + ':'; }
  function cachePrefix() { return cachePrefixForPath(currentPath()); }
  function cacheKeyForPath(path, queryOverride = null) {
    const query = queryOverride === null ? primaryQuery() : String(queryOverride);
    return cachePrefixForPath(path) + state.sort + ':' + state.limit + ':' + state.recursiveDepth + ':' + String(state.foldersFirst) + ':' + String(state.showHidden) + ':' + query;
  }
  function cacheKey() { return cacheKeyForPath(currentPath()); }
  function readListCacheForPath(path, queryOverride = null) {
    try {
      const raw = sessionStorage.getItem(cacheKeyForPath(path, queryOverride));
      const cached = raw ? JSON.parse(raw) : null;
      return cached && Array.isArray(cached.items) ? cached : null;
    } catch (_) {
      return null;
    }
  }
  function clearFolderCache() {
    try {
      const p = cachePrefix();
      Object.keys(sessionStorage).forEach(k => { if (k.startsWith(p)) sessionStorage.removeItem(k); });
    } catch (_) {}
  }

  function savePrefs(patch) {
    // UI preferences are browser-owned; host YAML and LAN access remain separate APIs.
    const keys = {
      default_view: 'view', default_sort: 'sort', page_limit: 'page_limit',
      folders_first: 'folders_first', thumb_fit: 'thumb_fit',
      folder_preview_enabled: 'folder_preview',
      folder_preview_animation: 'preview_animation',
      upload_conflict: 'upload_conflict',
    };
    for (const [key, value] of Object.entries(patch)) {
      if (Object.prototype.hasOwnProperty.call(keys, key)) setPref(keys[key], value);
    }
  }

  async function api(path, data) {
    const r = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data || {}),
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok || j.error) throw new Error(j.error || `HTTP ${r.status}`);
    return j;
  }

  // ---------------- SPA Navigation & Windows Address Bar ----------------
  function renderBreadcrumbs(relPath) {
    const bar = $('#crumbsBar');
    if (!bar) return;
    const clean = String(relPath || '').replace(/^\/+|\/+$/g, '');
    const parts = clean ? clean.split('/') : [];
    const html = [];
    html.push(`<a data-rel="" href="/">Root</a>`);
    const acc = [];
    for (const part of parts) {
      acc.push(part);
      const cur = acc.join('/');
      const href = '/' + enc(cur) + '/';
      html.push(`<span class="crumb-sep">/</span><a data-rel="${escHtml(cur)}" href="${href}">${escHtml(part)}</a>`);
    }
    bar.innerHTML = html.join('');
    updateNavButtons();
  }

  function updateNavButtons() {
    const fwdBtn = $('#navFwdBtn');
    const upBtn = $('#navUpBtn');
    const files = window.LanternPanes;
    if (fwdBtn) fwdBtn.disabled = state.navIndex >= state.navHistory.length - 1 && !files?.canReopenFile?.('A');
    if (upBtn) upBtn.disabled = !currentPath();
    files?.syncPaneANav?.();
  }

  let navGen = 0;
  let navAbortCtrl = null;

  function syncUrlToCurrentPath() {
    const cur = currentPath();
    const curHref = cur ? '/' + enc(cur) + '/' : '/';
    if ((window.LanternBase ? window.LanternBase.pathname() : location.pathname) !== curHref) {
      try { history.replaceState({ lanternPath: cur, lanternNavIndex: state.navIndex }, document.title, curHref); } catch (_) {}
    }
  }

  async function navigateToFolder(relPath, opts = {}) {
    const clean = String(relPath || '').replace(/^\/+|\/+$/g, '');
    const href = clean ? '/' + enc(clean) + '/' : '/';
    // Persist the outgoing entry before changing path. This is required for
    // both native and in-app Back/Forward so a deep scroll position survives
    // the round trip; the target cache is read independently below.
    saveListCache({ preserveDeep: true });
    const historyCache = (opts.fromPopstate || typeof opts.commitNavIndex === 'number')
      ? readListCacheForPath(clean, opts.keepSearch ? primaryQuery() : '')
      : null;
    const searchVal = opts.keepSearch ? primaryQuery() : '';
    const myNavGen = ++navGen;
    grid?.setAttribute('aria-busy', 'true');
    if (navAbortCtrl) { try { navAbortCtrl.abort(); } catch (_) {} }
    const ctrl = new AbortController();
    navAbortCtrl = ctrl;

    const params = new URLSearchParams({
      path: clean,
      offset: '0',
      limit: String(state.limit),
      sort: state.sort,
      q: searchVal,
      recursive_depth: searchVal.trim() ? state.recursiveDepth : '0',
      folders_first: String(state.foldersFirst),
      show_hidden: state.showHidden ? '1' : '0',
      show_system: state.showHidden ? '1' : '0',
      listing_meta: '1',
    });

    let data;
    try {
      const r = await fetch('/api/list?' + params.toString(), { cache: 'no-store', signal: ctrl.signal });
      data = await r.json().catch(() => ({}));
      if (myNavGen !== navGen) return false;
      if (!r.ok || data.error) {
        if (opts.fromPopstate) syncUrlToCurrentPath();
        toast(t('error') + ': ' + (data.error || `HTTP ${r.status}`));
        return false;
      }
    } catch (err) {
      if (err && err.name === 'AbortError') return false;
      if (myNavGen !== navGen) return false;
      if (opts.fromPopstate) syncUrlToCurrentPath();
      toast(t('error') + ': ' + String(err?.message || err || 'Network error'));
      return false;
    }

    if (myNavGen !== navGen) return false;

    listRevision++;
    if (window.APP) window.APP.currentPath = clean;
    clearSelection('navigate');
    if (!opts.keepSearch) setPrimaryQuery('');

    if (typeof opts.commitNavIndex === 'number') {
      state.navIndex = opts.commitNavIndex;
      if ((window.LanternBase ? window.LanternBase.pathname() : location.pathname) !== href) {
        try { history.replaceState({ lanternPath: clean, lanternNavIndex: state.navIndex }, document.title, href); } catch (_) {}
      }
    } else if (!opts.skipHistory) {
      const prev = state.navHistory[state.navIndex];
      if (prev !== clean) {
        state.navHistory = state.navHistory.slice(0, state.navIndex + 1);
        state.navHistory.push(clean);
        state.navIndex = state.navHistory.length - 1;
      }
      if ((window.LanternBase ? window.LanternBase.pathname() : location.pathname) !== href) {
        try { history.pushState({ lanternPath: clean, lanternNavIndex: state.navIndex }, document.title, href); } catch (_) {}
      }
    } else if ((window.LanternBase ? window.LanternBase.pathname() : location.pathname) !== href) {
      try { history.replaceState({ lanternPath: clean, lanternNavIndex: state.navIndex }, document.title, href); } catch (_) {}
    }

    // Whatever moved this pane's folder (new tab, tree, crumbs, address),
    // show the folder: it must never change behind an open file.
    if (!opts.keepFile) window.LanternPanes?.hideFile?.('A');
    renderBreadcrumbs(clean);
    syncUploadTarget();
    if (window.LanternTree?.syncToPath) void window.LanternTree.syncToPath(clean, false);

    const incoming = Array.isArray(data.items) ? data.items : [];
    const seen = new Set();
    state.items = incoming.filter(x => {
      if (x.special) return true;
      const k = x.rel || x.name;
      if (seen.has(k)) return false;
      seen.add(k);
      return true;
    });
    state.offset = Number(data.nextOffset || 0);
    state.hasMore = Boolean(data.hasMore);
    state.total = Number(data.total || 0);
    state.lastError = null;
    state.listingQuery = searchVal.trim();
    listDataKey = listContextKey();
    lastListFetchAt = Date.now();

    // Back/Forward must restore the loaded window before revalidation. A
    // first-page response alone silently drops deep-page context (and makes
    // native Back return 100 rows instead of the previously loaded 500).
    if (historyCache && Number(historyCache.offset || 0) > state.offset) {
      state.items = historyCache.items;
      state.offset = Number(historyCache.offset || state.offset);
      state.hasMore = Boolean(historyCache.hasMore);
      state.total = Number(historyCache.total || state.offset);
      listDataKey = listContextKey();
      render({ settled: true });
      restoreExplorerScroll(historyCache);
      await softRefresh();
      if (myNavGen !== navGen || currentPath() !== clean) return false;
      // Updating the active Explorer tab can re-render its tab button and
      // scroll that button into view. Capture the restored path first, then
      // reapply this path's viewport after the tab UI has settled.
      syncExplorerTab({ render: true });
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      if (myNavGen !== navGen || currentPath() !== clean) return false;
      restoreExplorerScroll(historyCache);
      saveListCache({ preserveDeep: true });
      syncExplorerTab({ render: false });
      return true;
    }
    grid?.removeAttribute('aria-busy');
    render({ settled: true });
    if (!historyCache) {
      resetExplorerScroll();
      saveListCache({ preserveDeep: true });
    }
    if (!getVisibleItems().length && state.hasMore) {
      await loadMore(false);
    }
    syncExplorerTab({ render: true });
    if (historyCache) {
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      if (myNavGen !== navGen || currentPath() !== clean) return false;
      restoreExplorerScroll(historyCache);
      saveListCache({ preserveDeep: true });
      syncExplorerTab({ render: false });
    }
    return true;
  }

  function navigateCrumb(ev, rel) {
    if (ev && (ev.ctrlKey || ev.metaKey || ev.button === 1)) return true;
    if (ev) { ev.preventDefault(); ev.stopPropagation(); }
    void navigateToFolder(rel);
    return false;
  }

  function navHistoryBack() {
    if (window.LanternPanes?.fileBack?.('A')) return;
    if (state.navIndex <= 0) return;
    const targetIdx = state.navIndex - 1;
    const target = state.navHistory[targetIdx];
    void navigateToFolder(target, { skipHistory: true, commitNavIndex: targetIdx });
  }

  function navHistoryForward() {
    if (window.LanternPanes?.fileForward?.('A')) return;
    if (state.navIndex >= state.navHistory.length - 1) return;
    const targetIdx = state.navIndex + 1;
    const target = state.navHistory[targetIdx];
    void navigateToFolder(target, { skipHistory: true, commitNavIndex: targetIdx });
  }

  // The Back tile steps back through this pane's history; with no history it goes up one folder.
  function navBackFromTile() {
    if (window.LanternPanes?.fileShowing?.('A') || state.navIndex > 0) navHistoryBack();
    else navParentFolder();
  }

  function navParentFolder() {
    const cur = currentPath();
    if (!cur) return;
    const parts = cur.split('/').filter(Boolean);
    parts.pop();
    void navigateToFolder(parts.join('/'));
  }

  function goParentFolder(ev, _href) {
    if (ev && (ev.ctrlKey || ev.metaKey || ev.button === 1)) return true;
    if (ev) { ev.preventDefault(); ev.stopPropagation(); }
    navParentFolder();
    return false;
  }

  function openAddressEditor() {
    if (splitOpen()) { // each pane has its own address box
      const own = $(paneB() ? '#splitPaneAddress' : '#paneAAddress');
      own?.focus(); own?.select();
      return;
    }
    const wrap = $('#addressWrap');
    const crumbs = $('#crumbsBar');
    const inp = $('#addressInput');
    if (!wrap || !crumbs || !inp) return;
    wrap.classList.add('editing');
    crumbs.classList.add('hidden');
    inp.classList.remove('hidden');
    inp.value = currentPath();
    inp.focus();
    inp.select();
  }

  function closeAddressEditor() {
    const wrap = $('#addressWrap');
    const crumbs = $('#crumbsBar');
    const inp = $('#addressInput');
    if (!wrap || !crumbs || !inp) return;
    wrap.classList.remove('editing');
    inp.classList.add('hidden');
    crumbs.classList.remove('hidden');
  }

  function initAddressBar() {
    const wrap = $('#addressWrap');
    const inp = $('#addressInput');
    if (!wrap || !inp) return;
    wrap.addEventListener('click', (ev) => {
      if (ev.target.closest('a')) return;
      openAddressEditor();
    });
    inp.addEventListener('blur', closeAddressEditor);
    inp.addEventListener('keydown', (ev) => {
      if (ev.key === 'Escape') { ev.preventDefault(); closeAddressEditor(); return; }
      if (ev.key === 'Enter') {
        ev.preventDefault();
        const target = inp.value.trim().replace(/^\/+|\/+$/g, '');
        closeAddressEditor();
        void navigateToFolder(target);
      }
    });
  }

  window.addEventListener('popstate', (ev) => {
    if (window.LanternPanes?.handleHistory?.(ev.state)) return;
    const p = ev.state && typeof ev.state.lanternPath === 'string'
      ? ev.state.lanternPath
      : decodeURIComponent((window.LanternBase ? window.LanternBase.pathname() : location.pathname)).replace(/^\/+|\/+$/g, '');
    const statedIdx = Number(ev.state?.lanternNavIndex);
    const targetIdx = Number.isInteger(statedIdx) && state.navHistory[statedIdx] === p
      ? statedIdx
      : state.navHistory.indexOf(p);
    void navigateToFolder(p, {
      skipHistory: true,
      fromPopstate: true,
      keepFile: ev.state?.lanternFile?.panel === 'A',
      ...(targetIdx >= 0 ? { commitNavIndex: targetIdx } : {}),
    });
  });

  // ---------------- View Modes, Selection & Status Bar ----------------
  function applyView() {
    if (!grid) return;
    const v = state.view;
    grid.classList.toggle('view-details', v === 'details');
    grid.classList.toggle('view-large', v === 'large');
    document.body.classList.toggle('view-list', v === 'details');
    document.body.classList.toggle('preview-pane', Boolean(state.previewPane));
    document.body.classList.remove('thumb-cover', 'thumb-contain');
    document.body.classList.add('thumb-' + (state.thumbFit === 'cover' ? 'cover' : 'contain'));
    syncViewButtons();
    const pb = $('#previewPaneBtn');
    if (pb) {
      pb.classList.toggle('active', Boolean(state.previewPane));
      pb.setAttribute('aria-pressed', state.previewPane ? 'true' : 'false');
      pb.textContent = state.previewPane ? `👁 ${t('preview')} ✓` : `👁 ${t('preview')}`;
    }
    setPref('view', v);
    if (state.previewPane) ensureSidePreview();
    else clearSidePreview();
  }

  function syncViewButtons() {
    const v = state.view; // toolbar view buttons always mean pane A; pane B has its own
    $$('.view-toggle:not(.split-pane-view) button').forEach(b => { const on = b.dataset.view === v; b.classList.toggle('active', on); b.setAttribute('aria-pressed', on ? 'true' : 'false'); });
  }
  function setView(v) {
    state.view = listingView(v); applyView(); savePrefs({ default_view: state.view }); syncExplorerTab({ render: false });
  }
  function togglePreviewPane() {
    state.previewPane = !state.previewPane;
    setPref('preview_pane_enabled', state.previewPane);
    applyView();
    syncSidePreview();
  }

  function syncControls() {
    const { recursiveDepth } = focusedState();
    const sort = state.sort; // toolbar sort is pane A's; pane B owns #splitPaneSort
    const s = $('#sortSelect'); if (s) s.value = sort;
    const os = $('#optSortSelect'); if (os) os.value = sort;
    const ps = $('#paneASort'); if (ps) ps.value = sort;
    const l = $('#limitSelect'); if (l) l.value = String(state.limit);
    const ff = $('#foldersFirst'); if (ff) ff.checked = state.foldersFirst;
    for (const id of ['#recursiveDepth', '#mobileRecursiveDepth']) {
      const rd = $(id); if (rd) rd.value = recursiveDepth;
    }
    const tf = $('#thumbFit'); if (tf) tf.value = state.thumbFit;
    const fp = $('#folderPreviewToggle'); if (fp) fp.checked = state.folderPreview;
    const pa = $('#previewAnim'); if (pa) pa.value = state.previewAnimation;
    const uc = $('#uploadConflict'); if (uc) uc.value = state.uploadConflict;
  }

  function isArchiveCard(card) { return Boolean(card && card.dataset.isdir === '0' && card.dataset.kind === 'archive'); }
  function selectedCards() { return focusedSelection().map(focusedCard).filter(Boolean); }


  function quickLookItem(card) {
    if (!card) return null;
    const rel = card.dataset.rel || '';
    const item = card.closest?.('#splitPaneB')
      ? window.LanternSplitPanes?.secondaryItem?.(rel) : findLoadedItem(rel);
    return {
      rel,
      name: item?.name || card.dataset.rawname || rel,
      kind: item?.kind || card.dataset.kind || 'file',
      url: item?.url || fileUrl(rel),
      canPreview: Boolean(item?.preview || item?.can_preview || card.dataset.preview === '1'),
    };
  }

  function cardCanQuickLook(card) {
    const item = quickLookItem(card);
    if (!item || card?.dataset?.isdir !== '0') return false;
    return Boolean(window.LanternQuickLook?.canOpen?.(item));
  }

  async function openQuickLook(card) {
    const item = quickLookItem(card);
    if (!item || !window.LanternQuickLook?.canOpen?.(item)) {
      toast(t('previewUnsupported'));
      return false;
    }
    // Quick Look also displays inside the panel in panel mode.
    if (window.LanternPanes?.openInPanel) {
      // Text Quick Look is read-only; ordinary panel navigation may open the editor.
      const panelKind = item.kind === 'text' ? 'preview' : item.kind;
      return window.LanternPanes.openInPanel(card.closest('#splitPaneB') ? 'B' : 'A', item.rel, { kind: panelKind });
    }
    return Boolean(await window.LanternQuickLook.open(item));
  }

  function updateStatusBar() {
    const b = paneB();
    const { shown, total, hasMore } = b ? b.secondaryShown() : {
      shown: state.items.filter(x => !x.special).length, total: state.total, hasMore: state.hasMore,
    };
    const stItems = $('#statusItems');
    if (stItems) stItems.textContent = `${shown}${hasMore ? '+' : ''} ${t('items')}${total > shown ? ` (${total} total)` : ''}`;

    const stSel = $('#statusSel');
    const chosen = focusedSelection();
    const n = chosen.length;
    if (stSel) {
      if (n > 0) {
        let selBytes = 0;
        for (const rel of chosen) {
          const it = b ? b.secondaryItem(rel) : findLoadedItem(rel);
          if (it && !it.is_dir && it.size) selBytes += Number(it.size);
        }
        const sz = selBytes > 0 && window.humanBytes ? ` · ${window.humanBytes(selBytes)}` : '';
        stSel.textContent = `${n} selected${sz}`;
        stSel.classList.remove('hidden');
      } else {
        stSel.classList.add('hidden');
      }
    }

    const stClip = $('#statusClip');
    if (stClip) {
      if (state.clipboard && state.clipboard.paths.length) {
        const verb = state.clipboard.mode === 'cut' ? 'Cut' : 'Copied';
        stClip.textContent = `📋 ${state.clipboard.paths.length} ${verb} — Ctrl+V`;
        stClip.classList.remove('hidden');
      } else {
        stClip.classList.add('hidden');
      }
    }
  }

  const baseOf = p => String(p || '').replace(/\/+$/, '').split('/').pop() || '/';
  const parentRel = p => String(p || '').replace(/^\/+|\/+$/g, '').split('/').slice(0, -1).join('/');
  const folderText = p => '/' + String(p || '').replace(/^\/+|\/+$/g, '');
  const itemsText = paths => (paths.length === 1 ? baseOf(paths[0]) : `${paths.length} items`);
  // The Paste button says what it will do and where.
  function syncPasteButton() {
    const btn = $('#pasteBtn'); if (!btn) return;
    const clip = state.clipboard;
    const has = Boolean(clip && clip.paths.length);
    btn.classList.toggle('hidden', !has);
    if (!has) return;
    const n = clip.paths.length;
    const label = btn.querySelector('span');
    if (label) label.textContent = `Paste ${n} item${n === 1 ? '' : 's'}`;
    const names = clip.paths.map(baseOf);
    const list = names.length > 3 ? names.slice(0, 3).join(', ') + ', ...' : names.join(', ');
    const text = `Paste ${clip.mode === 'cut' ? 'Move' : 'Copy'} of ${list} into ${folderText(focusedPath())} (Ctrl+V)`;
    btn.title = text; btn.setAttribute('aria-label', text);
  }

  function updateSelectionUI() {
    if (!grid) return;
    const cutSet = new Set(state.clipboard?.mode === 'cut' ? state.clipboard.paths : []);
    $$('.card').forEach(c => {
      const rel = c.dataset.rel;
      if (!rel) return;
      const isSel = state.selected.has(rel);
      const isCursor = Boolean(selection && selection.cursor === rel);
      c.classList.toggle('selected', isSel);
      c.classList.toggle('selection-cursor', isCursor);
      c.classList.toggle('is-cut', cutSet.has(rel));
      c.setAttribute('aria-selected', isSel ? 'true' : 'false');
      c.tabIndex = isCursor ? 0 : -1;
      const chk = c.querySelector('.check');
      if (chk) chk.setAttribute('aria-pressed', isSel ? 'true' : 'false');
    });
    updateSelectionBar();
    window.LanternSplitPanes?.syncPrimarySelection?.();
  }

  // The selection bar, status line and side preview belong to the focused pane.
  function updateSelectionBar() {
    const chosen = focusedSelection();
    const n = chosen.length;
    const selLabel = n ? `${n} ${t('selected')}` : '';
    const count = $('#selCount');
    if (count) count.textContent = selLabel;
    const mCount = $('#mobileSelCount');
    if (mCount) mCount.textContent = selLabel;
    document.body.classList.toggle('has-selection', n > 0);
    const live = $('#a11yLive');
    if (live && n > 0) live.textContent = selLabel;
    const one = n === 1 ? focusedCard(chosen[0]) : null;
    const oneFile = Boolean(one && one.dataset.isdir === '0');
    const canPreview = Boolean(oneFile && cardCanQuickLook(one));
    const canExtract = Boolean(one && isArchiveCard(one));

    syncPasteButton();
    $('#selectionBar')?.classList.toggle('hidden', n === 0);
    $('#deleteBtn')?.classList.toggle('hidden', !n);
    $('#downloadBtn')?.classList.toggle('hidden', !n);
    $('#archiveBtn')?.classList.toggle('hidden', !n);
    $('#copyBtn')?.classList.toggle('hidden', !n);
    $('#moveBtn')?.classList.toggle('hidden', !n);
    $('#duplicateBtn')?.classList.toggle('hidden', !n);
    $('#batchRenameBtn')?.classList.toggle('hidden', n < 2);
    $('#extractBtn')?.classList.toggle('hidden', !canExtract);
    $('#renameBtn')?.classList.toggle('hidden', n !== 1);
    $('#shareBtn')?.classList.toggle('hidden', n !== 1);
    $('#previewBtn')?.classList.toggle('hidden', !canPreview);
    updateStatusBar();
    syncSidePreview();
  }

  function toggleSelect(rel, ev) {
    if (ev) { ev.preventDefault(); ev.stopPropagation(); }
    closeContextMenu();
    if (!rel) return;
    if (selection) {
      selection.toggle(rel, {
        orderedPaths: visibleCardPaths(),
        extendRange: Boolean(ev?.shiftKey),
        preserveExisting: Boolean(ev?.shiftKey && (ev?.ctrlKey || ev?.metaKey)),
        notify: false,
        reason: ev?.shiftKey ? 'range' : 'toggle',
      });
    } else if (state.selected.has(rel)) {
      state.selected.delete(rel);
      state.lastSelectedRel = rel;
    } else {
      state.selected.add(rel);
      state.lastSelectedRel = rel;
    }
    updateSelectionUI();
  }

  function clearSel() {
    clearFocusedSelection('clear');
    updateSelectionUI();
  }

  function selectVisible() {
    const b = paneB();
    if (b) { b.selectAllSecondary(); return; }
    const paths = visibleCardPaths();
    if (selection) selection.selectVisible(paths, { notify: false });
    else {
      state.selected.clear();
      paths.forEach(rel => state.selected.add(rel));
      state.lastSelectedRel = paths[0] || '';
    }
    updateSelectionUI();
  }

  // ---------------- Rendering & Listing ----------------
  function sortDirFor(key, pane) { const cur = (pane === 'B' ? window.LanternSplitPanes?.snapshot?.().secondary.sort : state.sort) || 'name-asc'; return cur.startsWith(key + '-') && cur.endsWith('asc') ? 'desc' : 'asc'; }
  function sortByHeader(key, pane) { sortCards(key + '-' + sortDirFor(key, pane), pane); }
  function sortArrow(key, cur) { return cur.startsWith(key + '-') ? (cur.endsWith('asc') ? ' ▲' : ' ▼') : ''; }

  function listHeaderHTML(sort = state.sort || '', pane = '') {
    const p = pane ? `,'${pane}'` : '';
    return `<div class="list-head"><span></span><button onclick="sortByHeader('name'${p})">Name${sortArrow('name', sort)}</button><button class="col-mtime" onclick="sortByHeader('mtime'${p})">Date modified${sortArrow('mtime', sort)}</button><button class="col-type" onclick="sortByHeader('type'${p})">Type${sortArrow('type', sort)}</button><button class="col-size" onclick="sortByHeader('size'${p})">Size${sortArrow('size', sort)}</button></div>`;
  }

  // Back is the first tile of every folder (same card as a folder), hidden at the root.
  // One delegated click handler on the grid runs it; there is no inline onclick.
  function backTileHTML() {
    return `<article class="card special-back" data-name=".." data-action="back-tile" role="button" tabindex="0" aria-label="Back"><div class="card-main"><div class="thumbwrap"><span class="fileicon">${window.LanternIcons.html({ special: 'back' })}</span></div><div class="meta"><div class="name">Back</div><div class="sub">Previous folder</div></div><div class="detail-col col-mtime"></div><div class="detail-col col-type">Folder</div><div class="detail-col col-size"></div></div></article>`;
  }

  function cardHTML(it) {
    if (it.special === 'back') return backTileHTML();
    const rel = it.rel || '';
    const isDir = it.is_dir ? '1' : '0';
    const kind = it.kind || 'other';
    const ext = it.ext || (!it.is_dir && it.name && it.name.includes('.') ? '.' + it.name.split('.').pop().toLowerCase() : '');
    const sizeText = it.sizeText || it.size_text || '';
    const mtimeText = it.mtimeText || it.mtime_text || '';
    const canPreview = Boolean(it.preview || it.can_preview);
    const badge = it.is_dir ? 'DIR' : (ext ? ext.replace('.', '').toUpperCase() : kind.toUpperCase());
    const icon = `<span class="fileicon">${window.LanternIcons.html(it)}</span>`;
    let thumbHtml = icon;
    if (it.is_dir && state.folderPreview) {
      thumbHtml = `<div class="folder-mosaic" data-folder-preview="${escHtml(rel)}">${icon}</div>`;
    } else if (it.thumb) {
      const fallbackUrl = it.kind === 'image' ? escHtml(it.url || fileUrl(rel)) : '';
      thumbHtml = `<img class="thumb lazy-thumb-pending" loading="lazy" decoding="async" data-thumb-src="${escHtml(it.thumb)}" data-fallback="${fallbackUrl}" alt="${escHtml(it.name)}" onerror="if(this.dataset.fallback&&this.src.indexOf(this.dataset.fallback)<0){this.src=this.dataset.fallback;this.dataset.fallback='';}else{this.replaceWith(Object.assign(document.createElement('span'),{className:'fileicon',innerHTML:LanternIcons.html({kind:'${it.kind === 'video' ? 'video' : 'image'}'})}));}">`;
    }
    const subText = it.is_dir ? (mtimeText || 'Folder') : [sizeText, mtimeText].filter(Boolean).join(' · ');
    return `<article class="card" role="option" aria-selected="false" tabindex="-1" draggable="true" data-rel="${escHtml(rel)}" data-isdir="${isDir}" data-kind="${escHtml(kind)}" data-rawname="${escHtml(it.name)}" data-preview="${canPreview ? '1' : '0'}"><button type="button" class="check" aria-pressed="false" aria-label="Select ${escHtml(it.name)}"></button><div class="card-main"><div class="thumbwrap">${thumbHtml}<span class="badge">${escHtml(badge)}</span></div><div class="meta"><div class="name" title="${escHtml(it.name)}">${searchHighlight(it.name)}</div><div class="sub">${escHtml(subText)}</div></div><div class="detail-col col-mtime">${escHtml(mtimeText)}</div><div class="detail-col col-type">${escHtml(window.LanternIcons.typeName(it))}</div><div class="detail-col col-size">${escHtml(it.is_dir ? '' : sizeText)}</div></div></article>`;
  }

  const rowsHTML = (items, after = '') => window.LanternIcons.rows(items, cardHTML, { sort: state.sort, foldersFirst: state.foldersFirst, after });
  const lastGroup = () => Array.from(grid.querySelectorAll('.group-head')).pop()?.dataset.group || '';

  let loaderIO = null;
  function observeLoader() {
    if (loaderIO) loaderIO.disconnect();
    const ld = $('#loader');
    if (!ld || !state.hasMore) return;
    loaderIO = new IntersectionObserver(entries => {
      if (entries.some(e => e.isIntersecting) && !state.loading && state.hasMore) {
        void loadMore(false);
      }
    }, { rootMargin: '900px' });
    loaderIO.observe(ld);
  }

  function ensureLoader() {
    const old = $('#loader');
    if (old) old.remove();
    if (state.hasMore) grid.insertAdjacentHTML('beforeend', '<div id="loader" class="loader">Loading more...</div>');
    observeLoader();
  }

  let lastRenderSignature = '';
  let renderChunkToken = 0;
  function renderSignature(visibleList) {
    return [state.sort, state.folderPreview ? 1 : 0,
      visibleList.map(it => [it.rel || '', it.mtimeText || it.mtime_text || '',
        it.sizeText || it.size_text || '', it.thumb || ''].join(':')).join('|')].join('#');
  }
  function render(opts = {}) {
    if (!grid) return;
    const visibleList = getVisibleItems();
    if (state.lastError && !visibleList.length) {
      grid.innerHTML = `<div class="error-state" role="alert"><div style="font-size:34px">⚠️</div><b>${escHtml(t('loadError'))}</b><div class="sub">${escHtml(state.lastError)}</div><button type="button" class="btn small primary" onclick="loadMore(true)">↻ ${escHtml(t('retry'))}</button></div>`;
      updateSelectionUI();
      return;
    }
    if (!visibleList.length) {
      if (!opts.settled && (state.loading || state.hasMore)) {
        grid.innerHTML = `<div class="loader" role="status">${escHtml(t('loading'))}</div>`;
        updateSelectionUI();
        return;
      }
      grid.innerHTML = (currentPath() ? backTileHTML() : '') + `<div class="empty"><div><div style="font-size:38px;margin-bottom:8px">📂</div><b>${escHtml(t('emptyFolder'))}</b><div class="sub" style="margin-top:4px">${escHtml(t('emptyDropHint'))}</div></div></div>`;
      ensureLoader();
      updateSelectionUI();
      return;
    }
    const signature = renderSignature(visibleList);
    if (signature !== lastRenderSignature || !grid.querySelector('.card[data-rel]')) {
      lastRenderSignature = signature;
      const token = ++renderChunkToken;
      // Sync render up to 1000 cards (scroll-restore/selection read the
      // DOM immediately); chunk only huge restores to avoid one long task.
      const CHUNK = visibleList.length;
      grid.innerHTML = listHeaderHTML() + (currentPath() ? backTileHTML() : '') + rowsHTML(visibleList.slice(0, CHUNK));
      if (visibleList.length > CHUNK) {
        let at = CHUNK;
        const step = () => {
          if (token !== renderChunkToken || !grid.isConnected) return;
          const slice = visibleList.slice(at, at + CHUNK);
          at += CHUNK;
          const loader = $('#loader');
          const html = rowsHTML(slice, lastGroup());
          if (loader) loader.insertAdjacentHTML('beforebegin', html);
          else grid.insertAdjacentHTML('beforeend', html);
          wireGridCardDropTargets();
          if (at < visibleList.length) requestAnimationFrame(step);
          else { ensureLoader(); updateSelectionUI(); setupFolderPreviews(); }
        };
        requestAnimationFrame(step);
      }
    }
    ensureLoader();
    applyView();
    updateSelectionUI();
    setupFolderPreviews();
    wireGridCardDropTargets();
    window.LanternMdStatus?.refresh?.(grid, currentPath(), '.card[data-rel]');
  }

  function appendRender(newItems) {
    if (!grid) return;
    const old = $('#loader');
    if (old) old.remove();
    const added = newItems || [];
    if (!grid.querySelector('.list-head')) grid.innerHTML = listHeaderHTML() + (currentPath() ? backTileHTML() : '');
    if (added.length) grid.insertAdjacentHTML('beforeend', rowsHTML(added, lastGroup()));
    lastRenderSignature = renderSignature(getVisibleItems());
    ensureLoader();
    applyView();
    updateSelectionUI();
    setupFolderPreviews();
    wireGridCardDropTargets();
    window.LanternMdStatus?.refresh?.(grid, currentPath(), '.card[data-rel]');
  }

  let listWork = null;
  let pendingListUpdate = null;
  let listRevision = 0;
  let listDataKey = null;
  let listRetryRequired = false;
  let appendRepairUsed = false;
  let lastListFetchAt = 0;
  const MAX_AUTO_MEDIA_PAGES = 25;

  function listQuery() {
    const query = {
      path: currentPath(),
      sort: state.sort,
      q: primaryQuery(),
      recursive_depth: primaryQuery().trim() ? state.recursiveDepth : '0',
      folders_first: String(state.foldersFirst),
      show_hidden: state.showHidden ? '1' : '0',
      show_system: state.showHidden ? '1' : '0',
    };
    return query;
  }

  function listContextKey() {
    return JSON.stringify([listQuery(), state.limit]);
  }

  function saveListCache({ preserveDeep = false } = {}) {
    try {
      if (listDataKey !== listContextKey()) return;
      if (preserveDeep) {
        const existingRaw = sessionStorage.getItem(cacheKey());
        if (existingRaw) {
          const existing = JSON.parse(existingRaw);
          // A normal navigation fetch starts at page one. Keep a deeper cached
          // window until it is explicitly revalidated, otherwise a repeated
          // history entry loses the scrollable rows it must restore.
          if (Number(existing?.offset || 0) > Number(state.offset || 0)) return;
        }
      }
      sessionStorage.setItem(cacheKey(), JSON.stringify({
        items: state.items,
        offset: state.offset,
        hasMore: state.hasMore,
        total: state.total,
        ...captureExplorerScroll(),
        ts: Date.now(),
      }));
    } catch (_) {}
  }

  function hydrateCache() {
    try {
      const raw = sessionStorage.getItem(cacheKey());
      if (!raw) return false;
      const c = JSON.parse(raw);
      if (!Array.isArray(c.items)) return false;
      state.items = c.items;
      state.offset = c.offset ?? c.items.filter(it => !it.special).length;
      state.hasMore = Boolean(c.hasMore);
      state.total = Number(c.total || state.offset);
      listDataKey = listContextKey();
      render({ settled: true });
      restoreExplorerScroll(c);
      requestAnimationFrame(() => requestAnimationFrame(() => restoreExplorerScroll(c)));
      return true;
    } catch (_) {
      return false;
    }
  }

  function captureListViewport() {
    const visible = [];
    if (grid) {
      for (const card of grid.querySelectorAll('.card[data-rel]')) {
        const rect = card.getBoundingClientRect();
        if (card.dataset.rel && rect.bottom > 0 && rect.top < window.innerHeight) {
          visible.push({ rel: card.dataset.rel, top: rect.top });
        }
      }
    }
    return { ...captureExplorerScroll(), visible };
  }

  function restoreListViewport(viewport) {
    if (!viewport || !grid) return;
    for (const anchor of viewport.visible) {
      const card = grid.querySelector(`.card[data-rel="${CSS.escape(anchor.rel)}"]`);
      if (card) {
        const delta = card.getBoundingClientRect().top - anchor.top;
        if (explorerUsesPaneScroll()) grid.scrollTop += delta;
        else window.scrollBy(0, delta);
        return;
      }
    }
    restoreExplorerScroll(viewport);
  }

  function canLazyRefresh() {
    return !document.hidden
      && Boolean(grid)
      && !state.loading
      && !state.selected.size
      && !state.listPreview
      && !$('#modal')?.classList.contains('show')
      && !$('#uploadModal')?.classList.contains('show')
      && !$('#termDrawer')?.classList.contains('show');
  }

  function refreshWhenActive(minAgeMs = 5000) {
    if (canLazyRefresh() && Date.now() - lastListFetchAt >= minAgeMs) {
      void softRefresh();
    }
  }

  window.addEventListener('pagehide', () => {
    if (grid) {
      saveListCache();
      // Tab restore must not resurrect a stale deep scroll over the
      // explicit cached position (e.g. user scrolled back to top).
      syncExplorerTab({ render: false });
    }
  });
  window.addEventListener('pageshow', (e) => {
    if (grid && e.persisted) setTimeout(() => void softRefresh(), 0);
  });
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) refreshWhenActive();
  });
  window.addEventListener('focus', () => refreshWhenActive());
  setInterval(() => refreshWhenActive(30000), 30000);

  async function performListUpdate(kind, revision, autoDepth = 0) {
    const query = listQuery();
    const key = listContextKey();
    const isCurrent = () => revision === listRevision && key === listContextKey();
    const reset = kind === 'reset' || listDataKey !== key;
    const append = kind === 'append' && !reset;
    const target = append ? 0 : Math.max(state.limit, reset ? 0 : state.offset);
    let offset = append ? state.offset : 0;
    let next = append ? state.items.slice() : [];
    let more = true;
    let total = null;
    let listingGeneration = null;
    const appended = [];

    if (reset && autoDepth === 0) {
      state.lastError = null;
      // REG-SEARCH-MODE / REG-DIFF-NO-FLICKER: a search refresh keeps the
      // current listing on screen until results land (no blank flicker,
      // no full rescan flash per keystroke).
      if (!grid.querySelector('.card[data-rel]')) {
        grid.innerHTML = `<div class="loader" role="status">${escHtml(t('loading'))}</div>`;
      }
    }

    try {
      do {
        const limit = append ? state.limit : Math.min(1000, Math.max(20, target - offset));
        const params = new URLSearchParams({
          ...query,
          offset: String(offset),
          limit: String(limit),
          listing_meta: '1',
        });
        if (offset === 0 && (kind === 'reset' || kind === 'refresh')) params.set('fresh', '1');
        const r = await fetch('/api/list?' + params.toString(), { cache: 'no-store' });
        const j = await r.json().catch(() => ({}));
        if (!isCurrent()) return;
        if (!r.ok || j.error) throw new Error(j.error || `HTTP ${r.status}`);
        if (!Array.isArray(j.items)) throw new Error('Invalid listing response');
        const cursor = Number(j.nextOffset);
        if (!Number.isSafeInteger(cursor) || cursor < offset || (j.hasMore && cursor === offset)) {
          throw new Error('Invalid listing cursor');
        }
        if (total !== null && j.total !== total) {
          throw new Error('Directory changed during refresh; refresh again');
        }
        total = Number(j.total ?? cursor);
        const responseGeneration = Number(j.listing?.generation || 0) || null;
        if (listingGeneration !== null && responseGeneration !== null && responseGeneration !== listingGeneration) {
          throw new Error('Directory changed during pagination; refresh again');
        }
        if (listingGeneration === null && responseGeneration !== null) listingGeneration = responseGeneration;
        next.push(...j.items);
        appended.push(...j.items);
        offset = cursor;
        more = Boolean(j.hasMore);
      } while (!append && more && offset < target);

      if (!isCurrent()) return;
      const real = next.filter(it => !it.special);
      const paths = new Set(real.map(it => it.rel));
      if (paths.size !== real.length) {
        if (append && !appendRepairUsed) {
          appendRepairUsed = true;
          pendingListUpdate = 'refresh';
          return;
        }
        throw new Error('Directory changed during refresh; refresh again');
      }

      const wasBlocked = listRetryRequired;
      listRetryRequired = false;
      if (append) appendRepairUsed = false;
      state.lastError = null;

      const changed = JSON.stringify(state.items) !== JSON.stringify(next);
      const paginationChanged = state.hasMore !== more;
      const viewport = !reset && !append && changed ? captureListViewport() : null;
      const selected = reset ? [] : selectedArray();
      const previewBefore = state.listPreview && state.items.find(it => it.rel === state.listPreview);

      state.items = next;
      state.listingQuery = String(query.q || '').trim();
      state.offset = offset;
      state.hasMore = more;
      state.total = total ?? offset;
      listDataKey = key;
      replaceSelection(selected.filter(rel => paths.has(rel)), {
        anchor: selection?.anchor,
        cursor: selection?.cursor,
        active: selection?.active,
        reason: 'refresh',
      });
      reconcileSelectionToVisible(false);

      if (state.listPreview && !paths.has(state.listPreview)) clearSidePreview();

      if (changed || reset) {
        if (append) appendRender(appended);
        else render({ settled: true });
      } else if (paginationChanged || wasBlocked) {
        ensureLoader();
      }

      const previewAfter = state.listPreview && next.find(it => it.rel === state.listPreview);
      if (previewAfter && previewBefore?.url !== previewAfter.url && state.previewPane) {
        const card = [...grid.querySelectorAll('.card[data-rel]')].find(el => el.dataset.rel === state.listPreview);
        if (card) renderListPreview(card);
      }

      if (viewport) restoreListViewport(viewport);
      if (reset) {
        if (grid) grid.scrollTop = 0;
      }
      lastListFetchAt = Date.now();
      saveListCache();

      if (!getVisibleItems().length && state.hasMore && autoDepth < MAX_AUTO_MEDIA_PAGES) {
        await performListUpdate('append', revision, autoDepth + 1);
      }
    } catch (e) {
      if (isCurrent()) {
        listRetryRequired = true;
        if (loaderIO) loaderIO.disconnect();
        state.lastError = String(e?.message || e || 'Network error');
        const loader = $('#loader');
        if (loader) {
          loader.innerHTML = `<button type="button" class="btn small" onclick="refreshFolder()">↻ ${escHtml(t('retry'))}</button>`;
        } else if (reset || !getVisibleItems().length) {
          render();
        }
        toast(t('error') + ': ' + state.lastError);
      }
    }
  }

  function requestListUpdate(kind) {
    if (!grid) return Promise.resolve();
    if (kind === 'append') {
      if (listWork || !state.hasMore || listRetryRequired) return listWork || Promise.resolve();
    } else {
      listRevision++;
      appendRepairUsed = false;
    }
    if (kind === 'reset' || pendingListUpdate !== 'reset') pendingListUpdate = kind;
    if (listWork) return listWork;
    state.loading = true;
    updateSelectionUI();
    listWork = (async () => {
      try {
        while (pendingListUpdate) {
          const action = pendingListUpdate;
          pendingListUpdate = null;
          await performListUpdate(action, listRevision);
        }
      } finally {
        state.loading = false;
        listWork = null;
        updateSelectionUI();
        if (!listRetryRequired) observeLoader();
      }
    })();
    return listWork;
  }

  function loadMore(reset = false) { return requestListUpdate(reset ? 'reset' : 'append'); }
  function softRefresh() { return requestListUpdate('refresh'); }
  function refreshFolder() {
    const b = paneB();
    window.LanternTree?.refresh?.(focusedPath());
    if (b) return void b.refreshSecondary();
    clearFolderCache(); void softRefresh();
  }
  function sortCards(mode, pane) { if (pane === 'B') { void window.LanternSplitPanes?.setSecondary?.({ sort: mode }); return; } if (mode) state.sort = mode; syncControls(); savePrefs({ default_sort: state.sort }); syncExplorerTab({ render: false }); clearFolderCache(); void loadMore(true); }

  // ---------------- Internal Drag/Drop + OS Upload Drop ----------------
  function dragEntryForPath(path) {
    const rel = String(path || '').replace(/^\/+|\/+$/g, '');
    const card = rel
      ? document.querySelector(`.card[data-rel="${CSS.escape(rel)}"]`)
      : null;
    const item = state.items.find(candidate => String(candidate?.rel || '') === rel);
    let isDir = null;
    if (card) isDir = card.dataset.isdir === '1';
    else if (item && Object.prototype.hasOwnProperty.call(item, 'is_dir')) {
      isDir = Boolean(item.is_dir);
    }
    return { path: rel, isDir };
  }

  function dragEntriesForPaths(paths) {
    return (Array.isArray(paths) ? paths : []).map(dragEntryForPath);
  }

  function rejectedDropMessage(drop) {
    const reason = drop?.rejected?.[0]?.reason || '';
    if (reason === 'self-nesting') return 'Cannot place a folder inside itself';
    if (reason === 'same-parent') return 'Items are already in this folder';
    if (reason === 'same-target') return 'Source and destination are the same';
    if (reason === 'missing-payload') return 'Drag payload is unavailable';
    return 'No transferable items';
  }

  function clearDragVisuals() {
    grid?.classList.remove('drag', 'internal-drag');
    $$('.drag-source, .drop-target').forEach(element => {
      element.classList.remove('drag-source', 'drop-target');
    });
    $$('.tree-row.drag-over').forEach(element => element.classList.remove('drag-over'));
  }

  function wireGridCardDropTargets() {
    if (!grid) return;
    $$('.card[data-isdir="1"]:not([data-drop-wired])').forEach(card => {
      if (card.dataset.dropWired) return;
      card.dataset.dropWired = '1';
      const targetRel = card.dataset.rel || '';
      card.addEventListener('dragover', ev => {
        const preview = window.LanternDragDrop?.inspectDrag?.(ev, targetRel);
        if (!preview?.accepted) return;
        ev.preventDefault();
        ev.stopPropagation();
        if (ev.dataTransfer) ev.dataTransfer.dropEffect = preview.mode;
        card.classList.add('drop-target');
      });
      card.addEventListener('dragleave', ev => {
        if (!ev.relatedTarget || !card.contains(ev.relatedTarget)) {
          card.classList.remove('drop-target');
        }
      });
      card.addEventListener('drop', async ev => {
        card.classList.remove('drop-target');
        const drop = window.LanternDragDrop?.readDrop?.(ev, targetRel);
        if (!drop?.kind) return;
        ev.preventDefault();
        ev.stopPropagation();
        if (drop.kind === 'internal') {
          if (drop.accepted && drop.paths.length) {
            await transferPathsToFolder(drop.paths, targetRel, drop.mode);
          } else {
            toast(t('dragError') + ': ' + rejectedDropMessage(drop));
          }
          return;
        }
        if (drop.kind === 'files') {
          await window.LanternUpload?.handleDropToTarget?.(ev, targetRel);
        }
      });
    });
  }

  // Dropping on a tab strip opens folders as tabs and files as file tabs of that pane; it never moves anything.
  window.addEventListener('lantern:open-dropped', event => {
    const { entries = [], pane = 'A' } = event.detail || {};
    const folders = entries.filter(e => e.isDir);
    entries.filter(e => !e.isDir).forEach(entry => window.LanternPanes?.openInPanel?.(pane === 'B' ? 'B' : 'A', entry.path));
    folders.forEach((entry, i) => {
      const last = i === folders.length - 1;
      if (pane === 'B') window.LanternPanes?.newBTab?.(entry.path);
      else openExplorerTab(entry.path, { activate: last, focus: false });
    });
  });

  async function transferPathsToFolder(paths, destRel, mode = 'move') {
    const cleanDest = String(destRel || '').replace(/^\/+|\/+$/g, '');
    if (mode === 'move') {
      // Moving an item into the folder it already lives in changes nothing.
      const already = (paths || []).filter(p => parentRel(p) === cleanDest);
      if (already.length) {
        paths = paths.filter(p => !already.includes(p));
        if (!paths.length) {
          toast(`\u201c${baseOf(already[0])}\u201d is already in ${folderText(cleanDest)}`);
          return null;
        }
      }
    }
    const prepared = window.LanternDragDrop?.prepareTransfer?.(
      dragEntriesForPaths(paths),
      cleanDest,
      mode,
    );
    const filtered = prepared
      ? prepared.paths
      : (Array.isArray(paths) ? paths.filter(Boolean) : []);
    if (!filtered.length) {
      if (prepared?.rejected?.length) {
        toast(t('dragError') + ': ' + rejectedDropMessage(prepared));
      }
      return null;
    }
    // A move can be an accidental touch drag: confirm it, listing what moves.
    if (mode === 'move' && !await window.LanternDragDrop.confirmMove(filtered, cleanDest)) return null;
    try {
      if (!window.LanternOperations || typeof window.LanternOperations.submit !== 'function') {
        throw new Error('File operation service unavailable');
      }
      const operation = await window.LanternOperations.submit(
        mode,
        filtered,
        cleanDest,
        'ask',
        { open: true },
      );
      if (mode === 'move' && state.clipboard?.mode === 'cut') state.clipboard = null;
      clearFocusedSelection('transfer-submitted');
      updateSelectionUI();
      const label = mode === 'copy' ? t('copy') : t('move');
      toast(`${label}: ${filtered.length} item${filtered.length === 1 ? '' : 's'} queued`);
      return operation;
    } catch (err) {
      toast(`${t('error')} (${mode}): ` + err.message);
      return null;
    }
  }

  // ---------------- Windows Clipboard (Ctrl+C / Ctrl+X / Ctrl+V) ----------------
  function setClipboard(mode, paths = null) {
    const arr = paths || focusedSelection();
    if (!arr.length) return;
    state.clipboard = { mode, paths: [...arr] };
    updateSelectionUI();
    toast(mode === 'cut' ? `✂️ ${t('cutToast')} (${arr.length})` : `📋 ${t('copiedToast')} (${arr.length})`);
  }

  async function pasteClipboard(targetRel = null) {
    if (!state.clipboard || !state.clipboard.paths.length) return null;
    const dest = targetRel == null ? focusedPath() : targetRel;
    return transferPathsToFolder(
      state.clipboard.paths,
      dest,
      state.clipboard.mode === 'cut' ? 'move' : 'copy',
    );
  }

  // ---------------- File Operations & Properties ----------------
  async function mkdir(parentRel = null) {
    const name = await ask.prompt(t('promptNewFolder'), '', { ok: t('create', 'Create') });
    if (!name) return;
    const base = parentRel == null ? focusedPath() : parentRel;
    try {
      await api('/api/mkdir', { path: base, name });
      await refreshPanes();
      if (window.LanternTree?.refresh) void window.LanternTree.refresh(base);
    } catch (e) { toast(t('error') + ': ' + e.message); }
  }

  async function newFile() {
    const name = await ask.prompt(t('promptNewFile'), '', { ok: t('create', 'Create') });
    if (!name) return;
    try { const r = await api('/api/newfile', { path: focusedPath(), name }); location.href = (window.LanternBase || { url: x => x }).url(r.edit_url); }
    catch (e) { toast(t('error') + ': ' + e.message); }
  }

  async function renameOne() {
    const rel = focusedSelection()[0];
    if (!rel) return;
    const old = rel.split('/').pop();
    const name = await ask.prompt(t('promptRename'), old, { ok: t('rename'), selectStem: focusedCard(rel)?.dataset.isdir === '0' });
    if (!name || name === old) return;
    try {
      await api('/api/rename', { path: rel, name });
      window.LanternFavorites?.updatePath?.(rel, rel.includes('/') ? rel.slice(0, rel.lastIndexOf('/') + 1) + name : name);
      clearFocusedSelection('rename-completed');
      await refreshPanes();
      if (window.LanternTree?.refresh) void window.LanternTree.refresh(focusedPath());
    } catch (e) { toast(t('error') + ': ' + e.message); }
  }

  async function copySel() { setClipboard('copy'); }
  async function moveSel() {
    const arr = focusedSelection();
    if (!arr.length) return;
    const dest = await ask.prompt(t('promptMove'), focusedPath(), { ok: t('move') });
    if (dest === null) return;
    await transferPathsToFolder(arr, dest, 'move');
  }

  async function duplicateSel() {
    const arr = focusedSelection();
    if (!arr.length) return;
    try {
      const r = await api('/api/duplicate', { paths: arr, conflict: 'rename' });
      toast(`✓ ${t('duplicate')}: ${r.duplicated?.length || 0}`
        + (r.skipped ? ` · ${r.skipped} special file(s) skipped` : ''));
      await refreshPanes();
    } catch (e) { toast(t('error') + ': ' + e.message); }
  }

  async function batchRenameSel() {
    const arr = focusedSelection();
    if (arr.length < 2) { toast('Select at least 2 items for batch rename'); return; }
    const find = await ask.prompt(t('promptBatchFind'));
    if (find === null || find === '') return;
    const repl = await ask.prompt(t('promptBatchRepl'), '', { ok: t('rename') });
    if (repl === null) return;
    const items = arr.map(path => {
      const old = path.split('/').pop();
      return { path, name: old.split(find).join(repl) };
    }).filter(x => x.name && x.name !== x.path.split('/').pop());
    if (!items.length) { toast('No filenames changed'); return; }
    try {
      const r = await api('/api/batch_rename', { items });
      toast(`✓ ${t('rename')}: ${r.renamed?.length || 0}`);
      clearFocusedSelection('batch-rename-completed');
      await refreshPanes();
    } catch (e) { toast(t('error') + ': ' + e.message); }
  }

  async function extractSelected() {
    const arr = focusedSelection();
    const card = arr.length === 1 ? focusedCard(arr[0]) : null;
    if (!isArchiveCard(card)) { toast('Only archive files can be extracted'); return; }
    const dest = await ask.prompt(t('promptExtract'), focusedPath(), { ok: t('extract') });
    if (dest === null) return;
    try {
      const r = await api('/api/extract', { path: arr[0], dest, conflict: 'rename' });
      toast(`✓ ${t('extract')}: ${r.written || 0}`);
      await refreshPanes();
      if (window.LanternTree?.refresh) void window.LanternTree.refresh();
    } catch (e) { toast(t('error') + ': ' + e.message); }
  }

  function submitArchive(paths, format = 'zip', compression = 'compress') {
    const arr = paths || focusedSelection();
    if (!arr.length) return;
    const form = document.createElement('form');
    form.method = 'POST';
    form.action = '/api/archive';
    const input = document.createElement('input');
    input.name = 'payload';
    input.value = JSON.stringify({ paths: arr, format, compression });
    form.appendChild(input);
    document.body.appendChild(form);
    form.submit();
    form.remove();
  }

  async function archiveSelected() {
    const arr = focusedSelection();
    if (!arr.length) return;
    const pick = await ask.choose(t('promptArchiveFmt'), [
      { label: 'ZIP', value: 'zip', kind: 'primary' }, { label: 'TAR', value: 'tar' }, { label: 'Cancel', value: '' }]);
    if (pick?.value) submitArchive(arr, pick.value, 'compress');
  }

  async function downloadSelected() {
    const arr = focusedSelection();
    if (!arr.length) return;
    const cards = selectedCards();
    if (arr.length === 1 && cards[0]?.dataset.isdir === '0') {
      location.href = (window.LanternBase || { url: x => x }).url('/' + enc(arr[0]) + '?download=1');
      return;
    }
    submitArchive(arr, 'zip', 'compress');
  }

  function reconcileSelectionToVisible(updateUi = true) {
    const visible = getVisibleItems()
      .filter(item => !item.special && item.rel)
      .map(item => item.rel);
    const changed = reconcileSelectionModel(visible, { reason: 'visible-refresh' });
    if (changed && updateUi) updateSelectionUI();
    return changed;
  }

  async function deleteSel() {
    if (!paneB()) reconcileSelectionToVisible(true);
    const arr = focusedSelection();
    if (!arr.length) return;
    const names = arr.map(p => p.split('/').pop() || p);
    if (!await ask.confirm(`${t('confirmDelete')} (${arr.length})`, { ok: t('delete'), danger: true, items: names })) return;
    try {
      await api('/api/delete', { paths: arr });
      window.LanternFavorites?.markMissing?.(arr);
      clearFocusedSelection('delete-completed');
      await refreshPanes();
      if (window.LanternTree?.refresh) void window.LanternTree.refresh(focusedPath());
    } catch (e) { toast(t('error') + ': ' + e.message); }
  }

  async function shareOne() {
    const rel = focusedSelection()[0];
    if (!rel) return;
    const url = new URL('/' + enc(rel), location.href).href;
    try {
      if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(url); toast('✓ ' + t('linkCopied')); return; }
    } catch (_) {}
    await ask.prompt('Copy link:', url);
  }

  let propsReturnFocus = null;
  let propertiesRequestGeneration = 0;
  function closePropsModal() {
    propertiesRequestGeneration++;
    const modal = $('#propsModal');
    if (modal) modal.classList.remove('show');
    const ret = propsReturnFocus;
    propsReturnFocus = null;
    try { ret?.focus?.(); } catch (_) {}
  }
  async function openPropertiesModal(relPath = null) {
    propsReturnFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const requestGeneration = ++propertiesRequestGeneration;
    const target = relPath != null ? relPath : (focusedSelection()[0] ?? focusedPath());
    const modal = $('#propsModal');
    const title = $('#propsTitle');
    const body = $('#propsBody');
    if (!modal || !body) return;
    if (title) title.textContent = 'Properties — ' + (target || 'Root');
    body.innerHTML = `<div class="sub">${escHtml(t('loading'))}</div>`;
    modal.classList.add('show');
    $('#propsCloseBtn')?.focus?.();
    try {
      const r = await fetch('/api/properties?p=' + encodeURIComponent(target), { cache: 'no-store' });
      const p = await r.json();
      if (requestGeneration !== propertiesRequestGeneration || !modal.classList.contains('show')) return;
      if (!r.ok || !p.ok) throw new Error(p.error || 'Failed');
      const rows = [
        ['Name', p.name],
        ['Path', p.fullPath],
        ['Type', p.isDir ? 'Folder' : `${p.kind}${p.mime ? ` (${p.mime})` : ''}`],
        ['Size', p.sizeText],
      ];
      if (p.isDir) rows.push(['Contains', `${p.files} files, ${p.folders} folders${p.countsExact === false ? ' (partial, ' + (p.partialReason || 'scan incomplete') + ')' : ''}`]);
      if (p.width && p.height) rows.push(['Dimensions', `${p.width} × ${p.height} px${p.format ? ` (${p.format})` : ''}`]);
      rows.push(['Modified', p.mtimeText]);
      if (p.birthTimeAvailable && p.birthTimeText) rows.push(['Created', p.birthTimeText]);
      if (p.changeTimeAvailable && p.changeTimeText) rows.push(['Metadata changed', p.changeTimeText]);
      if (!p.birthTimeAvailable && !p.changeTimeAvailable) rows.push(['Timestamp', 'Creation and change times unavailable']);
      body.innerHTML = rows.map(([k, v]) => `<div class="props-row"><div class="k">${escHtml(k)}</div><div class="v">${escHtml(v)}</div></div>`).join('');
    } catch (err) {
      if (requestGeneration !== propertiesRequestGeneration) return;
      body.textContent = t('propsError') + ': ' + err.message;
    }
  }

  // ---------------- Side Preview & Item Open ----------------
  function closeSidePreview() {
    state.previewPane = false;
    state.listPreview = null;
    if (!isMobileViewport()) setPref('preview_pane_enabled', false);
    applyView();
  }
  function clearSidePreview() {
    const body = $('#sidePreviewBody');
    const title = $('#sidePreviewTitle');
    const acts = $('#sidePreviewActions');
    if (title) title.textContent = t('preview', 'Preview');
    if (acts) acts.textContent = '';
    if (body) body.innerHTML = `<div class="side-empty">${escHtml(t('selectToPreview'))}</div>`;
    state.listPreview = null;
  }
  function ensureSidePreview() {
    if (state.previewPane && !state.listPreview) clearSidePreview();
  }
  function listCanPreview(card) { return cardCanQuickLook(card); }
  const TEXT_PREVIEW_RE = /\.(md|markdown|txt|log|csv|tsv|json|jsonl|ya?ml|toml|ini|cfg|conf|env|xml|html?|css|js|jsx|ts|tsx|py|sh|bat|ps1|sql|rs|go|java|c|h|cpp|cs|rb|php)$/i;
  // Preview shows the one selected file of the focused pane.
  function syncSidePreview() {
    if (!state.previewPane || !sidePreview) return;
    const chosen = focusedSelection();
    const card = chosen.length === 1 ? focusedCard(chosen[0]) : null;
    if (!card || card.dataset.isdir !== '0') return;
    if (state.listPreview !== card.dataset.rel) renderListPreview(card);
  }

  function renderListPreview(card) {
    if (!sidePreview || !card) return;
    const rel = card.dataset.rel, kind = card.dataset.kind, name = card.dataset.rawname || rel, url = quickLookItem(card).url;
    state.listPreview = rel;
    const title = $('#sidePreviewTitle');
    const acts = $('#sidePreviewActions');
    const wrap = $('#sidePreviewBody');
    if (title) title.textContent = name;
    if (acts) acts.textContent = '';
    if (!wrap) return;
    wrap.innerHTML = '<button class="side-arrow side-prev" onclick="stepSidePreview(-1)" aria-label="Previous">‹</button><button class="side-arrow side-next" onclick="stepSidePreview(1)" aria-label="Next">›</button><div class="side-content"></div>';
    const body = wrap.querySelector('.side-content');
    if (kind === 'image') {
      body.innerHTML = `<div class="side-fit-bg" style="background-image:url('${url.replace(/'/g, '%27')}')"></div>`;
      const openBtn = document.createElement('button');
      openBtn.className = 'btn small';
      openBtn.textContent = '✂ Crop';
      openBtn.onclick = () => window.openPreview('image', url, name, rel);
      $('#sidePreviewActions')?.prepend(openBtn);
    } else if (kind === 'video') {
      body.innerHTML = `<div class="side-video-fit"><video class="side-video" src="${escHtml(url)}" controls preload="metadata" playsinline></video></div>`;
    } else if (kind === 'audio') {
      body.innerHTML = `<audio class="side-audio" src="${escHtml(url)}" controls preload="metadata"></audio>`;
    } else if (kind === 'text' || TEXT_PREVIEW_RE.test(name)) {
      // Text, Markdown and code show their source here: no iframe, so nothing can stay blank.
      body.innerHTML = '<pre class="side-text">Loading...</pre>';
      fetch(url, { headers: { Range: 'bytes=0-199999' } }).then(r => r.text()).then(txt => {
        if (state.listPreview !== rel) return;
        const pre = body.querySelector('pre');
        if (pre) pre.textContent = txt;
      }).catch(e => { body.textContent = t('previewError') + ': ' + e.message; });
    } else if (card.dataset.preview === '1') {
      body.innerHTML = `<iframe class="side-frame" src="${escHtml(previewUrl(rel))}"></iframe>`;
    }
  }

  // Pane B uses the same right-hand preview: a file card is shown there while Preview is on.
  window.LanternSidePreview = {
    show(card) {
      if (!state.previewPane || !card || !cardCanQuickLook(card)) return false;
      renderListPreview(card);
      return true;
    },
  };

  function stepSidePreview(delta) {
    const cards = $$(paneB() ? '#splitPaneGrid .split-item' : '.card[data-rel]').filter(listCanPreview);
    if (!cards.length) return;
    let i = cards.findIndex(c => c.dataset.rel === state.listPreview);
    i = i < 0 ? 0 : (i + delta + cards.length) % cards.length;
    renderListPreview(cards[i]);
  }

  function openItem(card, ev) {
    const rel = card?.dataset?.rel;
    if (!rel) return;
    if (card.closest?.('#splitPaneB')) { closeContextMenu(); card.querySelector('.split-item-main')?.click(); return; }
    if (state.suppressClick) { if (ev) { ev.preventDefault(); ev.stopPropagation(); } return; }
    if (ev && (ev.ctrlKey || ev.metaKey || ev.shiftKey)) { toggleSelect(rel, ev); return; }
    closeContextMenu();
    const kind = card.dataset.kind;
    const item = findLoadedItem(rel);
    const name = item?.name || card.dataset.rawname || rel;
    const url = item?.url || fileUrl(rel);
    if (kind === 'folder') {
      void navigateToFolder(rel);
      return;
    }
    // Preview on: the preview pane shows the file and the listing stays put.
    if (state.previewPane && cardCanQuickLook(card)) {
      renderListPreview(card);
      return;
    }
    // Panel is panel: markdown/image/video/edit/file all display inside
    // this panel; the other panel and its state are untouched. No
    // full-page navigation, lightbox or side-preview takeover.
    if (window.LanternPanes?.openInPanel) {
      window.LanternPanes.openInPanel('A', rel, {
        kind, canPreview: card.dataset.preview === '1',
      });
      return;
    }
    if (isMediaKind(kind)) window.openPreview(kind, url, name, rel);
    else if (card.dataset.preview === '1') location.href = (window.LanternBase || { url: x => x }).url(previewUrl(rel));
    else if (kind === 'text') location.href = (window.LanternBase || { url: x => x }).url(url + '?edit=1');
    else toast(t('previewUnsupported'));
  }

  // ---------------- Context Menu (WAI-ARIA Menu Pattern + 4-Edge Clamping) ----------------
  let ctxTreeTarget = null;
  let ctxTriggerEl = null;

  function visibleMenuItems(m) {
    return Array.from(m?.querySelectorAll?.('[role="menuitem"]:not(.hidden)') || []);
  }

  function positionMenuInViewport(m, clientX, clientY) {
    const vw = Number(window.innerWidth || 1200);
    const vh = Number(window.innerHeight || 800);
    const mw = m.offsetWidth || 200;
    const mh = m.offsetHeight || 260;
    const left = Math.max(8, Math.min(vw - mw - 8, Number(clientX || 8)));
    const top = Math.max(8, Math.min(vh - mh - 8, Number(clientY || 8)));
    m.style.left = left + 'px';
    m.style.top = top + 'px';
  }

  function closeContextMenu(restoreFocus = false) {
    const m = $('#ctxMenu');
    if (m) m.classList.add('hidden');
    $('#mobileMoreActBtn')?.setAttribute('aria-expanded', 'false');
    ctxTreeTarget = null;
    const ret = ctxTriggerEl;
    ctxTriggerEl = null;
    if (restoreFocus) {
      try { ret?.focus?.(); } catch (_) {}
    }
  }

  function focusFirstMenuItem(m) {
    const items = visibleMenuItems(m);
    if (items.length) items[0].focus();
  }

  function openContextMenu(ev, card, opts = {}) {
    ev.preventDefault();
    ev.stopPropagation();
    closeOptionsMenu(false);
    ctxTreeTarget = null;
    ctxTriggerEl = opts.triggerEl || (document.activeElement instanceof HTMLElement ? document.activeElement : null);
    const rel = card?.dataset?.rel || '';
    if (rel && !focusedSelection().includes(rel)) {
      const b = paneB();
      if (b) b.selectSecondaryOnly(rel); else selectOnly(rel, 'context-menu');
      updateSelectionUI();
    }
    const m = $('#ctxMenu');
    if (!m) return;
    const n = focusedSelection().length;
    const one = n === 1 ? card : null;
    const isFile = Boolean(one && one.dataset.isdir === '0');
    const isDirectory = Boolean(one && one.dataset.isdir === '1');
    const show = (act, ok) => m.querySelector(`[data-act="${act}"]`)?.classList.toggle('hidden', !ok);
    show('selectAll', Boolean(opts.includeSelectionControls));
    show('clearSel', Boolean(opts.includeSelectionControls) && n > 0);
    show('open', n === 1);
    show('openTab', n === 1 && isDirectory);
    show('openOtherPane', n === 1 && isDirectory);
    show('preview', isFile && cardCanQuickLook(one));
    show('edit', isFile && one.dataset.kind === 'text');
    show('rename', n === 1);
    show('download', n >= 1);
    show('copy', n >= 1);
    show('cut', n >= 1);
    show('paste', Boolean(state.clipboard && state.clipboard.paths.length));
    show('move', n >= 1);
    show('duplicate', n >= 1);
    show('batch', n >= 2);
    show('archive', n >= 1);
    show('extract', isArchiveCard(one));
    show('share', n === 1);
    show('properties', n <= 1);
    show('favorite', n === 1);
    show('snapshot', isDirectory || Boolean(isFile && /\.(md|markdown)$/i.test(one.dataset.rel || '')));
    show('delete', n >= 1);
    m.classList.remove('hidden');
    positionMenuInViewport(m, ev.clientX, ev.clientY);
    if (opts.triggerEl === $('#mobileMoreActBtn')) {
      $('#mobileMoreActBtn')?.setAttribute('aria-expanded', 'true');
    }
    focusFirstMenuItem(m);
  }

  function openTreeContextMenu(ev, treeRel) {
    ev.preventDefault();
    ev.stopPropagation();
    closeOptionsMenu(false);
    ctxTreeTarget = treeRel;
    ctxTriggerEl = ev.currentTarget instanceof HTMLElement ? ev.currentTarget : null;
    const m = $('#ctxMenu');
    if (!m) return;
    ['selectAll', 'clearSel', 'openOtherPane', 'preview', 'edit', 'rename', 'download', 'copy', 'cut', 'move', 'duplicate', 'batch', 'archive', 'extract', 'share', 'delete', 'snapshot'].forEach(a => m.querySelector(`[data-act="${a}"]`)?.classList.add('hidden'));
    m.querySelector('[data-act="open"]')?.classList.remove('hidden');
    m.querySelector('[data-act="openTab"]')?.classList.remove('hidden');
    m.querySelector('[data-act="openOtherPane"]')?.classList.remove('hidden');
    m.querySelector('[data-act="paste"]')?.classList.toggle('hidden', !(state.clipboard && state.clipboard.paths.length));
    m.querySelector('[data-act="properties"]')?.classList.remove('hidden');
    m.querySelector('[data-act="favorite"]')?.classList.remove('hidden');
    m.querySelector('[data-act="snapshot"]')?.classList.remove('hidden');
    m.classList.remove('hidden');
    positionMenuInViewport(m, ev.clientX, ev.clientY);
    focusFirstMenuItem(m);
  }

  $('#ctxMenu')?.addEventListener('keydown', (ev) => {
    const m = $('#ctxMenu');
    if (!m || m.classList.contains('hidden')) return;
    const items = visibleMenuItems(m);
    if (!items.length) return;
    const idx = items.indexOf(document.activeElement);
    if (ev.key === 'ArrowDown') {
      ev.preventDefault();
      items[(idx + 1 + items.length) % items.length].focus();
    } else if (ev.key === 'ArrowUp') {
      ev.preventDefault();
      items[(idx - 1 + items.length) % items.length].focus();
    } else if (ev.key === 'Home') {
      ev.preventDefault();
      items[0].focus();
    } else if (ev.key === 'End') {
      ev.preventDefault();
      items[items.length - 1].focus();
    } else if (ev.key === 'Escape') {
      ev.preventDefault();
      ev.stopPropagation();
      closeContextMenu(true);
    } else if (ev.key === 'Tab') {
      closeContextMenu(false);
    }
  });

  function contextAction(act) {
    const treeTarget = ctxTreeTarget;
    closeContextMenu(false);
    if (act === 'selectAll') { selectVisible(); return; }
    if (act === 'clearSel') { clearSel(); return; }
    const b = paneB();
    const openTab = path => (b ? window.LanternPanes?.newBTab?.(path) : openExplorerTab(path));
    if (treeTarget !== null) {
      if (act === 'open') void (b ? b.navigateSecondary(treeTarget) : navigateToFolder(treeTarget));
      else if (act === 'openTab') void openTab(treeTarget);
      else if (act === 'openOtherPane') void window.LanternSplitPanes?.openInOtherPane?.(treeTarget);
      else if (act === 'paste') void pasteClipboard(treeTarget);
      else if (act === 'properties') void openPropertiesModal(treeTarget);
      else if (act === 'favorite') window.LanternFavorites?.toggle?.(treeTarget, {kind:'folder'});
      else if (act === 'snapshot') void snapshotMarkdown(treeTarget);
      return;
    }
    const rel = focusedSelection()[0];
    const card = focusedCard(rel);
    if (act === 'open' && card) openItem(card);
    else if (act === 'openTab' && rel && card?.dataset.isdir === '1') void openTab(rel);
    else if (act === 'openOtherPane' && rel && card?.dataset.isdir === '1') void (b ? navigateToFolder(rel) : window.LanternSplitPanes?.openInOtherPane?.(rel));
    else if (act === 'preview' && card) void openQuickLook(card);
    else if (act === 'edit' && rel) location.href = (window.LanternBase || { url: x => x }).url(fileUrl(rel) + '?edit=1');
    else if (act === 'rename') void renameOne();
    else if (act === 'download') void downloadSelected();
    else if (act === 'copy') setClipboard('copy');
    else if (act === 'cut') setClipboard('cut');
    else if (act === 'paste') void pasteClipboard();
    else if (act === 'move') void moveSel();
    else if (act === 'duplicate') void duplicateSel();
    else if (act === 'batch') void batchRenameSel();
    else if (act === 'archive') archiveSelected();
    else if (act === 'extract') void extractSelected();
    else if (act === 'share') void shareOne();
    else if (act === 'properties') void openPropertiesModal();
    else if (act === 'favorite' && rel) window.LanternFavorites?.toggle?.(rel, {kind: card?.dataset.isdir === '1' ? 'folder' : 'file'});
    else if (act === 'snapshot' && rel) void snapshotMarkdown(rel);
    else if (act === 'delete') void deleteSel();
  }

  // Right-click a folder or a Markdown file > Snapshot: every .md directly in that folder gets an
  // accepted baseline (newest 50, no age limit, never overwriting an existing baseline).
  async function snapshotMarkdown(rel) {
    try {
      const r = await api('/api/md/cache', { path: rel });
      toast(`Snapshot: ${r.created} cached, ${r.existing} already cached`
        + (r.skippedOverLimit ? `, ${r.skippedOverLimit} over the 50-file limit skipped` : '')
        + (r.failed ? `, ${r.failed} could not be read` : ''));
      window.LanternMdStatus?.invalidate?.();
      window.LanternMdStatus?.refreshAll?.();
    } catch (err) {
      toast('Snapshot failed: ' + err.message);
    }
  }

  // ---------------- Folder Preview Mosaic ----------------
  let folderPreviewIOs = [];
  let folderPreviewTimers = [];
  const folderPreviewQueue = [];
  let folderPreviewActive = 0;

  function clearFolderPreviewTimers() { folderPreviewTimers.forEach(t => clearInterval(t)); folderPreviewTimers = []; }
  function renderFolderMosaic(el, items, start = 0) {
    if (!el || !Array.isArray(items) || !items.length) return;
    el.className = 'folder-mosaic ' + (state.previewAnimation || 'fade');
    el.textContent = '';
    for (let i = 0; i < 4; i++) {
      const it = items[(start + i) % items.length];
      const cell = document.createElement('div');
      cell.className = 'cell';
      if (it) {
        const img = document.createElement('img');
        img.loading = 'lazy'; img.decoding = 'async'; img.src = it.thumb || it.url; img.alt = it.name || '';
        cell.appendChild(img);
      }
      el.appendChild(cell);
    }
  }
  async function loadFolderPreview(el) {
    const rel = el.dataset.folderPreview;
    if (!rel || el.dataset.loaded) return;
    el.dataset.loaded = '1';
    try {
      const r = await fetch('/api/folder_preview?p=' + encodeURIComponent(rel), { cache: 'no-store' });
      const j = await r.json();
      if (!r.ok || j.error || !j.items?.length) return;
      renderFolderMosaic(el, j.items, 0);
    } catch (_) {}
  }
  function pumpFolderPreviewQueue() {
    while (folderPreviewActive < 3 && folderPreviewQueue.length) {
      const el = folderPreviewQueue.shift();
      if (!el || !document.body.contains(el) || el.dataset.loaded) continue;
      folderPreviewActive++;
      loadFolderPreview(el).finally(() => { folderPreviewActive--; pumpFolderPreviewQueue(); });
    }
  }
  function setupFolderPreviews() {
    clearFolderPreviewTimers();
    folderPreviewIOs.forEach(io => io.disconnect());
    folderPreviewIOs = [];
    folderPreviewQueue.length = 0;
    if (!state.folderPreview) return;
    for (const pane of [grid, $('#splitPaneGrid')]) {
      const els = pane ? Array.from(pane.querySelectorAll('.folder-mosaic[data-folder-preview]')) : [];
      if (!els.length) continue;
      const io = new IntersectionObserver(entries => {
        entries.forEach(e => {
          if (e.isIntersecting) {
            folderPreviewQueue.push(e.target);
            io.unobserve(e.target);
            pumpFolderPreviewQueue();
          }
        });
      }, { root: pane, rootMargin: '300px' });
      els.forEach(el => io.observe(el));
      folderPreviewIOs.push(io);
    }
  }
  window.LanternExplorerCards = { listHeaderHTML, setupFolderPreviews };

  // ---------------- System Telemetry ----------------
  async function refreshSysTelemetry() {
    const pill = $('#sysTelemetryPill');
    if (!pill) return;
    try {
      const r = await fetch('/api/sysstats', { cache: 'no-store' });
      const d = await r.json();
      if (!r.ok || !d) return;
      const gpu = d.gpu || d.primaryGpu || null;
      const ram = d.ram || d.memory || null;
      const cpu = d.cpu || null;
      const hasGpu = Boolean(d.hasGpu || (gpu && gpu.available && Number(gpu.vramTotalGb || 0) > 0));
      const barPct = hasGpu
        ? Math.min(100, Math.max(0, Number(gpu.vramPercent || 0)))
        : Math.min(100, Math.max(0, Number(ram?.percent || ram?.ramPercent || 0)));
      const barCls = barPct >= 88 ? 'danger' : (barPct >= 70 ? 'warn' : '');
      const parts = [];
      if (hasGpu) {
        parts.push(`VRAM ${Number(gpu.vramUsedGb || 0).toFixed(1)}/${Number(gpu.vramTotalGb || 0).toFixed(1)}G`);
        parts.push(`GPU ${Math.round(Number(gpu.gpuUtilPercent ?? gpu.utilPercent ?? 0))}%`);
      }
      if (cpu && typeof cpu.loadPercent === 'number') {
        parts.push(`CPU ${Math.round(cpu.loadPercent)}%`);
      }
      if (ram && Number(ram.totalGb || ram.ramTotalGb || 0) > 0) {
        const u = Number(ram.usedGb ?? ram.ramUsedGb ?? 0).toFixed(1);
        const t = Number(ram.totalGb ?? ram.ramTotalGb ?? 0).toFixed(1);
        parts.push(`RAM ${u}/${t}G`);
      }
      const tempVal = d.tempC ?? d.temperatureC ?? gpu?.tempC ?? gpu?.temperatureC ?? cpu?.tempC ?? cpu?.temperatureC;
      parts.push(tempVal !== null && tempVal !== undefined && Number.isFinite(Number(tempVal))
        ? `${Math.round(Number(tempVal))}°C` : 'Temp —');
      const label = parts.join(' · ') || 'System OK';
      pill.innerHTML = `<span>${hasGpu ? '🎮' : '💻'}</span><span class="sys-vram-bar"><span class="sys-vram-fill ${barCls}" style="width:${barPct}%"></span></span><span>${escHtml(label)}</span>`;
      pill.title = (hasGpu && gpu?.name ? `${gpu.name} · ` : '') + (cpu?.cores ? `${cpu.cores} cores · ` : '') + label;
      if (!(tempVal !== null && tempVal !== undefined && Number.isFinite(Number(tempVal)))) pill.title += ' · temperature sensor not readable on this machine';
    } catch (_) {}
  }

  // ---------------- Global Keyboard Shortcuts (Windows File Explorer Parity) ----------------
  // Ctrl+Shift+F belongs to the gallery only. It must never fire from a file viewer or editor
  // (Preview / Edit / Source): there the browser keeps its own shortcuts, and Ctrl+F / Ctrl+K are
  // never touched anywhere.
  function galleryHasFocus() {
    if (!$('#ctxMenu')?.classList.contains('hidden') || !$('#optionsMenu')?.classList.contains('hidden')
        || $('#propsModal')?.classList.contains('show')) return false;
    const el = document.activeElement;
    if (el && el !== document.body && el.tagName === 'IFRAME') return false;
    if (isTypingTarget(el) && el !== q) return false;
    const files = window.LanternPanes;
    const inB = Boolean(el?.closest?.('#splitPaneB'));
    const inA = Boolean(el?.closest?.('#paneAContainer'));
    if (inB) return !files?.fileShowing?.('B');
    if (inA) return !files?.fileShowing?.('A');
    return !files?.fileShowing?.('A') && !files?.fileShowing?.('B');
  }

  function isTypingTarget(el) { return Boolean(el && (['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName) || el.isContentEditable)); }

  document.addEventListener('keydown', (e) => {
    if (window.LanternQuickLook?.handleKeydown?.(e)) return;
    if (window.LanternMedia?.handleModalKeydown?.(e)) return;
    if (e.key === 'Escape') {
      if (!$('#ctxMenu')?.classList.contains('hidden')) { closeContextMenu(true); return; }
      if (!$('#optionsMenu')?.classList.contains('hidden')) { closeOptionsMenu(true); return; }
      if ($('#propsModal')?.classList.contains('show')) { closePropsModal(); return; }
      if (isMobileViewport() && document.body.classList.contains('tree-mobile-open')) { window.closeMobileTree?.(true); return; }
      if (isMobileViewport() && state.previewPane) { closeSidePreview(); return; }
      if (document.body.classList.contains('search-mode')) { exitSearchMode(); return; }
      if (!isTypingTarget(document.activeElement) && focusedSelection().length) clearSel();
      return;
    }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'l') { e.preventDefault(); openAddressEditor(); return; }
    if (e.altKey && e.key.toLowerCase() === 'd') { e.preventDefault(); openAddressEditor(); return; }
    if ((e.ctrlKey || e.metaKey) && e.shiftKey && !e.altKey && e.key.toLowerCase() === 'f') {
      if (galleryHasFocus()) { e.preventDefault(); enterSearchMode(); }
      return;
    }
    if (e.key === '/' && !isTypingTarget(document.activeElement)
        && !e.ctrlKey && !e.metaKey && !e.altKey) { e.preventDefault(); enterSearchMode(); return; }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'b') { e.preventDefault(); window.LanternTree?.togglePane?.(); return; }
    const b = paneB();
    if (e.altKey && e.key === 'ArrowLeft') { e.preventDefault(); if (b) void b.backInPane(); else navHistoryBack(); return; }
    if (e.altKey && e.key === 'ArrowRight') { e.preventDefault(); if (b) void b.forwardInPane(); else navHistoryForward(); return; }
    if (e.altKey && e.key === 'ArrowUp') { e.preventDefault(); if (b) void b.parentInPane(); else navParentFolder(); return; }
    if (e.key === 'F5') { e.preventDefault(); refreshFolder(); return; }

    if (isTypingTarget(document.activeElement)) return;
    if (!$('#ctxMenu')?.classList.contains('hidden')
        || !$('#optionsMenu')?.classList.contains('hidden')
        || $('#propsModal')?.classList.contains('show')) return;
    const selectionFocus = document.activeElement;
    const selectionKeyboardActive = !selectionFocus
      || selectionFocus === document.body
      || selectionFocus === grid
      || Boolean(selectionFocus.closest?.('.card[data-rel], #splitPaneGrid'));
    if (!selectionKeyboardActive) return;
    const chosen = focusedSelection();
    if (e.key === 'ContextMenu' || (e.shiftKey && e.key === 'F10')) {
      const rel = (b ? '' : selection?.cursor) || chosen[0] || '';
      const card = focusedCard(rel);
      if (card) {
        e.preventDefault();
        if (!b && !state.selected.has(rel)) {
          selectOnly(rel, 'keyboard-context-menu');
          updateSelectionUI();
        }
        const rect = card.getBoundingClientRect();
        openContextMenu(
          {
            preventDefault() {},
            stopPropagation() {},
            clientX: Math.max(8, rect.left + Math.min(rect.width, 28)),
            clientY: Math.max(8, rect.top + Math.min(rect.height, 28)),
          },
          card,
          { triggerEl: card },
        );
      }
      return;
    }
    if (!b && moveSelectionCursor(e)) { e.preventDefault(); return; }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'a') { e.preventDefault(); selectVisible(); return; }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'c' && chosen.length) { e.preventDefault(); setClipboard('copy'); return; }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'x' && chosen.length) { e.preventDefault(); setClipboard('cut'); return; }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'v' && state.clipboard?.paths?.length) { e.preventDefault(); void pasteClipboard(); return; }
    if (e.key === 'F2' && chosen.length === 1) { e.preventDefault(); void renameOne(); return; }
    if (e.key === 'Delete' && chosen.length) { e.preventDefault(); void deleteSel(); return; }
    if (e.key === 'Backspace') { e.preventDefault(); if (b) void b.parentInPane(); else navParentFolder(); return; }
    if (e.altKey && e.key === 'Enter') { e.preventDefault(); void openPropertiesModal(); return; }
    if (e.key === 'Enter' && chosen.length === 1 && !e.defaultPrevented) {
      const c = focusedCard(chosen[0]);
      if (c) { e.preventDefault(); openItem(c); }
      return;
    }
    if (e.key === ' ' && chosen.length === 1) {
      const c = focusedCard(chosen[0]);
      if (c && c.dataset.isdir === '0') { e.preventDefault(); void openQuickLook(c); }
    }
  });

  document.addEventListener('click', (e) => { if (!e.target.closest?.('#ctxMenu')) closeContextMenu(); });

  // Internal drag source plus background folder/OS upload target.
  if (grid) {
    grid.addEventListener('keydown', (e) => {
      if ((e.key === 'Enter' || e.key === ' ') && e.target instanceof Element && e.target.matches('.card.special-back')) {
        e.preventDefault();
        navBackFromTile();
        return;
      }
      // Split mode: Page keys scroll only pane A, instantly like pane B.
      // The native default animates (smooth) and can escape to siblings.
      if (!explorerUsesPaneScroll()) return;
      if (e.key !== 'PageDown' && e.key !== 'PageUp') return;
      e.preventDefault();
      const distance = Math.max(1, Math.floor(grid.clientHeight * 0.9));
      const maxScroll = Math.max(0, grid.scrollHeight - grid.clientHeight);
      const delta = e.key === 'PageDown' ? distance : -distance;
      grid.scrollTop = Math.max(0, Math.min(maxScroll, grid.scrollTop + delta));
    });
    grid.addEventListener('dragstart', (e) => {
      const card = e.target instanceof Element ? e.target.closest('.card[data-rel]') : null;
      const rel = card?.dataset?.rel || '';
      if (!card || !rel || !window.LanternDragDrop) {
        e.preventDefault();
        return;
      }
      if (!state.selected.has(rel)) {
        selectOnly(rel, 'dragstart');
        updateSelectionUI();
      }
      const started = window.LanternDragDrop.beginDrag(
        e,
        dragEntriesForPaths(selectedArray()),
      );
      if (!started.accepted) {
        e.preventDefault();
        return;
      }
      card.classList.add('drag-source');
      grid.classList.add('internal-drag');
    });
    grid.addEventListener('dragend', () => {
      window.LanternDragDrop?.endDrag?.();
      clearDragVisuals();
    });
    grid.addEventListener('dragover', (e) => {
      const preview = window.LanternDragDrop?.inspectDrag?.(e, currentPath());
      if (!preview?.accepted) return;
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = preview.mode;
      grid.classList.add('drag');
    });
    grid.addEventListener('dragleave', (e) => {
      if (e.target === grid && (!e.relatedTarget || !grid.contains(e.relatedTarget))) {
        grid.classList.remove('drag');
      }
    });
    grid.addEventListener('drop', async (e) => {
      grid.classList.remove('drag');
      const drop = window.LanternDragDrop?.readDrop?.(e, currentPath());
      if (!drop?.kind) return;
      e.preventDefault();
      e.stopPropagation();
      if (drop.kind === 'internal') {
        if (drop.accepted && drop.paths.length) {
          await transferPathsToFolder(drop.paths, currentPath(), drop.mode);
        } else if (drop.rejected?.some(item => item.reason !== 'same-parent')) {
          toast(t('dragError') + ': ' + rejectedDropMessage(drop));
        }
        return;
      }
      if (drop.kind === 'files') {
        await window.LanternUpload?.handleDropToTarget?.(e, currentPath());
      }
    });
  }

  q?.addEventListener('input', scheduleSearch);
  q?.addEventListener('focus', () => updateSearchModeUI());
  q?.addEventListener('blur', () => setTimeout(() => updateSearchModeUI(), 0));
  q?.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); exitSearchMode(); return; }
    if (e.key === 'Enter') {
      const first = firstSearchResult();
      if (first) { e.preventDefault(); openItem(first); }
      return;
    }
    if (e.key === 'ArrowDown') {
      const first = firstSearchResult();
      const b = paneB();
      if (first && b) {
        e.preventDefault();
        b.selectSecondaryOnly(first.dataset.rel);
        first.focus?.();
        first.scrollIntoView({ block: 'nearest' });
      } else if (first) {
        e.preventDefault();
        selectOnly(first.dataset.rel, 'search-arrow');
        updateSelectionUI();
        first.focus?.();
        first.scrollIntoView({ block: 'nearest' });
      }
    }
  });

  // Expose globals for inline handlers & Lanbot / Terminal integrations
  window.LanternChatContext = { kind: 'files', path: '', folder: () => focusedPath(), selected: () => focusedSelection() };
  window.currentPath = currentPath;
  window.focusedPath = focusedPath;
  window.updateNavButtons = updateNavButtons;
  window.selectedArray = selectedArray;
  window.toast = toast;
  window.cacheKey = cacheKey;
  window.clearFolderCache = clearFolderCache;
  window.reconcileSelectionToVisible = reconcileSelectionToVisible;
  window.loadMore = loadMore;
  window.softRefresh = softRefresh;
  window.refreshFolder = refreshFolder;
  window.navigateToFolder = navigateToFolder;
  window.openExplorerTab = openExplorerTab;
  window.navigateCrumb = navigateCrumb;
  window.navHistoryBack = navHistoryBack;
  window.navHistoryForward = navHistoryForward;
  window.navParentFolder = navParentFolder;
  window.goParentFolder = goParentFolder;
  window.setView = setView;
  // Toolbar and Options menu; a pane's own toggle is bound by its pane.
  $$('.view-toggle:not(.split-pane-view)').forEach(el => el.addEventListener('click', e => { const b = e.target.closest('[data-view]'); if (b) setView(b.dataset.view); }));
  window.togglePreviewPane = togglePreviewPane;
  window.changeSort = sel => sortCards(sel.value);
  window.sortByHeader = sortByHeader;
  window.changeLimit = sel => { state.limit = Number(sel.value || 220); savePrefs({ page_limit: state.limit }); clearFolderCache(); void loadMore(true); };
  window.changeFoldersFirst = el => { state.foldersFirst = Boolean(el.checked); savePrefs({ folders_first: state.foldersFirst }); syncExplorerTab({ render: false }); clearFolderCache(); void loadMore(true); if (splitOpen()) void window.LanternSplitPanes.refreshSecondary(); };
  window.changeRecursiveDepth = sel => { const b = paneB(); if (b) { void b.setSecondary({ recursiveDepth: String(sel.value || '0') }).then(() => updateSearchModeUI()); syncControls(); return; } state.recursiveDepth = String(sel.value || '0'); setPref('recursive_depth', state.recursiveDepth); const other = sel.id === 'recursiveDepth' ? $('#mobileRecursiveDepth') : $('#recursiveDepth'); if (other) other.value = state.recursiveDepth; syncExplorerTab({ render: false }); clearFolderCache(); void loadMore(true).then(() => updateSearchModeUI()); };
  window.changeThumbFit = sel => { state.thumbFit = sel.value === 'cover' ? 'cover' : 'contain'; savePrefs({ thumb_fit: state.thumbFit, folder_preview_fit: state.thumbFit }); applyView(); };
  // Render directly: a listing refresh with unchanged items skips
  // render(), so toggling the mosaic off/on never repainted the cards.
  window.toggleFolderPreview = el => { state.folderPreview = Boolean(el.checked); savePrefs({ folder_preview_enabled: state.folderPreview }); render(); if (splitOpen()) window.LanternSplitPanes.renderSecondary(); };
  window.changePreviewAnimation = sel => { state.previewAnimation = sel.value || 'fade'; savePrefs({ folder_preview_animation: state.previewAnimation }); setupFolderPreviews(); };
  window.changeUploadConflict = sel => { state.uploadConflict = sel.value || 'ask'; savePrefs({ upload_conflict: state.uploadConflict }); };
  window.selectVisible = selectVisible;
  window.clearSel = clearSel;
  window.toggleSelect = toggleSelect;
  window.openItem = openItem;
  window.openContextMenu = openContextMenu;
  window.openTreeContextMenu = openTreeContextMenu;
  window.contextAction = contextAction;
  window.stepSidePreview = stepSidePreview;
  window.transferPathsToFolder = transferPathsToFolder;
  window.pasteClipboard = pasteClipboard;
  window.mkdir = mkdir;
  window.newFile = newFile;
  window.renameOne = renameOne;
  window.copySel = copySel;
  window.moveSel = moveSel;
  window.duplicateSel = duplicateSel;
  window.batchRenameSel = batchRenameSel;
  window.extractSelected = extractSelected;
  window.archiveSelected = archiveSelected;
  window.downloadSelected = downloadSelected;
  window.deleteSel = deleteSel;
  window.shareOne = shareOne;
  window.previewSelected = () => { const card = focusedCard(focusedSelection()[0]); if (card) void openQuickLook(card); };
  window.openQuickLook = openQuickLook;
  window.addPreviewExtension = async () => {
    const raw = await ask.prompt(t('promptExt'));
    if (!raw) return;
    try { const j = await api('/api/plugin/extensions', { add: raw }); state.pluginEnabled = true; toast('Added: ' + (j.custom_patterns || []).join(', ')); clearFolderCache(); void loadMore(true); }
    catch (e) { toast(t('error') + ': ' + e.message); }
  };
  window.openPropertiesModal = openPropertiesModal;
  window.closePropsModal = closePropsModal;
  window.closeContextMenu = closeContextMenu;
  window.refreshSysTelemetry = refreshSysTelemetry;


  // ---------------- Options Popover, Mobile Search & EN/VI i18n ----------------
  function applyLanguage() {
    document.documentElement.lang = state.lang === 'vi' ? 'vi' : 'en';
    $$('[data-i18n]').forEach(el => {
      const key = el.getAttribute('data-i18n');
      if (key) el.textContent = t(key, el.textContent);
    });
    const ls = $('#langSelect');
    if (ls) ls.value = state.lang;
    const tb = $('#treeBody');
    if (tb) tb.setAttribute('aria-label', t('foldersNav', 'Folder navigation'));
    updateSelectionUI();
    updateStatusBar();
  }

  function setLanguage(lang) {
    state.lang = lang === 'vi' ? 'vi' : 'en';
    setPref('lang', state.lang);
    applyLanguage();
    render();
  }

  function getVisibleItems() {
    return state.items;
  }

  function closeOptionsMenu(restoreFocus = false) {
    const m = $('#optionsMenu');
    if (m) m.classList.add('hidden');
    $('#optionsBtn')?.setAttribute('aria-expanded', 'false');
    if (restoreFocus) $('#optionsBtn')?.focus?.();
  }
  function toggleOptionsMenu(ev) {
    if (ev) { ev.preventDefault(); ev.stopPropagation(); }
    closeContextMenu(false);
    const m = $('#optionsMenu');
    if (!m) return;
    const willOpen = m.classList.contains('hidden');
    m.classList.toggle('hidden', !willOpen);
    $('#optionsBtn')?.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
    if (willOpen) {
      const firstCtrl = m.querySelector('button:not([disabled]), select:not([disabled]), input:not([disabled])');
      firstCtrl?.focus?.();
    }
  }

  $('#optionsMenu')?.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape') {
      ev.preventDefault();
      ev.stopPropagation();
      closeOptionsMenu(true);
    }
  });

  function toggleShowHidden(el) {
    const on = Boolean(el?.checked);
    state.showHidden = on;
    window.LanternTabState?.setShowHidden?.(on);
    syncExplorerTab({ render: false });
    void softRefresh();
    if (splitOpen()) void window.LanternSplitPanes.refreshSecondary();
    if (window.LanternTree?.refresh) void window.LanternTree.refresh();
  }

  function toggleMobileSearch(force = null) {
    const bar = $('#mobileSearchBar');
    const inp = $('#mobileQ');
    if (!bar) return;
    const willOpen = force === null ? bar.classList.contains('hidden') : Boolean(force);
    bar.classList.toggle('hidden', !willOpen);
    $('#mobileSearchBtn')?.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
    if (willOpen && inp) {
      inp.value = q?.value || '';
      inp.focus();
    } else if (!willOpen) {
      $('#mobileSearchBtn')?.focus?.();
    }
  }

  /* ---- REG-SEARCH-MODE (Duong 2026-12-17) ----
   * "/" enters search (focused pane; Ctrl+F and Ctrl+K stay with the browser), scope Here/All/levels is
   * the existing recursive-depth select, typing is debounced and, when
   * the whole folder is already listed, filtered locally with NO
   * refetch per keystroke. Enter opens the first result, ArrowDown
   * jumps to it, Esc exits and restores the full listing. */
  function searchLocalEligible() {
    return state.recursiveDepth === '0' && !state.hasMore
      && !state.listingQuery && Boolean(grid?.querySelector('.card[data-rel]'));
  }
  function updateSearchModeUI(countOverride) {
    const kw = (q?.value || '').trim();
    const active = Boolean(kw) || document.activeElement === q;
    document.body.classList.toggle('search-mode', Boolean(kw));
    $('#searchCluster')?.classList.toggle('search-active', active);
    $('#searchClearBtn')?.classList.toggle('hidden', !kw);
    const el = $('#searchCount');
    if (el) {
      if (!kw) el.textContent = '';
      else {
        const b = paneB();
        const n = typeof countOverride === 'number' ? countOverride
          : (b ? b.secondaryCount() : (state.listingQuery ? state.total
             : $$('#grid .card[data-rel]:not(.hidden)').length));
        el.textContent = n === 0 ? 'No results' : `${n} result${n === 1 ? '' : 's'}`;
      }
    }
  }
  function applyLocalSearchFilter() {
    const kw = primaryQuery().trim().toLowerCase();
    let first = null;
    let count = 0;
    $$('#grid .card[data-rel]').forEach(c => {
      const nm = (c.dataset.rawname || c.dataset.rel || '').toLowerCase();
      const hit = !kw || nm.includes(kw);
      c.classList.toggle('hidden', !hit);
      c.classList.remove('search-first');
      const nameEl = c.querySelector('.name');
      if (nameEl && c.dataset.rawname) nameEl.innerHTML = searchHighlight(c.dataset.rawname);
      if (hit) { count++; if (!first) first = c; }
    });
    if (kw && first) first.classList.add('search-first');
    updateSearchModeUI(count);
    return first;
  }
  function searchPaneB(b, delay) {
    const query = q?.value || '';
    updateSearchModeUI();
    state.searchTimer = setTimeout(() => {
      void b.setSecondary({ query }).then(() => updateSearchModeUI());
    }, delay);
  }
  function scheduleSearch() {
    const mq = $('#mobileQ');
    if (mq && document.activeElement !== mq) mq.value = q?.value || '';
    clearTimeout(state.searchTimer);
    const b = paneB();
    if (b) { searchPaneB(b, Number(defaults.search_debounce_ms || 180)); return; }
    syncExplorerTab({ render: false });
    if (searchLocalEligible()) { applyLocalSearchFilter(); return; }
    updateSearchModeUI();
    state.searchTimer = setTimeout(() => {
      clearFolderCache();
      void loadMore(true).then(() => updateSearchModeUI());
    }, Number(defaults.search_debounce_ms || 180));
  }
  function enterSearchMode() {
    // One search box for both panes: it searches the focused one.
    if (isMobileViewport()) { toggleMobileSearch(true); return; }
    q?.focus(); q?.select();
    updateSearchModeUI();
  }
  function exitSearchMode() {
    clearTimeout(state.searchTimer);
    const wasLocal = searchLocalEligible();
    if (q) q.value = '';
    const mq = $('#mobileQ');
    if (mq) mq.value = '';
    const b = paneB();
    if (b) { searchPaneB(b, 0); $('#splitPaneGrid')?.focus?.(); return; }
    if (wasLocal) applyLocalSearchFilter();
    else { clearFolderCache(); void loadMore(true); }
    updateSearchModeUI();
    grid?.focus?.();
  }
  function firstSearchResult() {
    if (paneB()) return $('#splitPaneGrid .split-item[data-rel]');
    return $$('#grid .card[data-rel]:not(.hidden)')[0] || null;
  }

  function clearSearchInput() {
    const wasLocal = searchLocalEligible();
    if (q) q.value = '';
    const mq = $('#mobileQ');
    if (mq) mq.value = '';
    $('#searchClearBtn')?.classList.add('hidden');
    const b = paneB();
    if (b) { clearTimeout(state.searchTimer); searchPaneB(b, 0); return; }
    syncExplorerTab({ render: false });
    if (wasLocal) applyLocalSearchFilter();
    else { clearFolderCache(); void loadMore(true); }
    updateSearchModeUI();
  }

  function openMobileSelectionMenu(ev) {
    if (ev) { ev.preventDefault(); ev.stopPropagation(); }
    const card = focusedCard(focusedSelection()[0]);
    const trigger = $('#mobileMoreActBtn');
    const rect = trigger?.getBoundingClientRect?.() || { left: window.innerWidth - 210, top: window.innerHeight - 80 };
    openContextMenu(
      { preventDefault(){}, stopPropagation(){}, clientX: Math.max(8, rect.left - 120), clientY: Math.max(12, rect.top - 320) },
      card,
      { includeSelectionControls: true, triggerEl: trigger }
    );
  }

  const selectionLongPress = window.LanternSelection?.createLongPressController?.({
    holdMs: 560,
    moveTolerance: 12,
    onStateChange: (rel, active) => {
      const card = rel
        ? document.querySelector(`.card[data-rel="${CSS.escape(rel)}"]`)
        : null;
      card?.classList.toggle('long-press-pending', Boolean(active));
    },
    onLongPress: (rel, point) => {
      const card = document.querySelector(`.card[data-rel="${CSS.escape(rel)}"]`);
      if (!card) return;
      if (!state.selected.has(rel)) {
        selectOnly(rel, 'long-press');
        updateSelectionUI();
      }
      openContextMenu(
        {
          preventDefault() {},
          stopPropagation() {},
          clientX: point.clientX,
          clientY: point.clientY,
        },
        card,
        { includeSelectionControls: true, triggerEl: card },
      );
    },
  });

  // Event delegation on #grid (FILE-01)
  if (grid) {
    grid.addEventListener('pointerdown', (ev) => {
      const card = ev.target instanceof Element ? ev.target.closest('.card[data-rel]') : null;
      if (!card || !selectionLongPress) return;
      selectionLongPress.pointerDown(ev, card.dataset.rel);
    }, { passive: true });
    grid.addEventListener('pointermove', ev => selectionLongPress?.pointerMove(ev), { passive: true });
    grid.addEventListener('pointerup', ev => selectionLongPress?.pointerEnd(ev), { passive: true });
    grid.addEventListener('pointercancel', () => selectionLongPress?.cancel(), { passive: true });
    grid.addEventListener('click', (ev) => {
      const target = ev.target instanceof Element ? ev.target : null;
      if (!target) return;
      const clickedCard = target.closest('.card[data-rel]');
      if (selectionLongPress?.consumeSuppressedClick(clickedCard?.dataset?.rel || '')) {
        ev.preventDefault();
        ev.stopPropagation();
        return;
      }
      const checkBtn = target.closest('.check');
      if (checkBtn) {
        const card = checkBtn.closest('.card[data-rel]');
        if (card) toggleSelect(card.dataset.rel, ev);
        return;
      }
      const backCard = target.closest('.card.special-back');
      if (backCard) { navBackFromTile(); return; }
      const main = target.closest('.card[data-rel] .card-main');
      if (main) {
        const card = main.closest('.card[data-rel]');
        if (card) openItem(card, ev);
      }
    });
    grid.addEventListener('contextmenu', (ev) => {
      const card = ev.target instanceof Element ? ev.target.closest('.card[data-rel]') : null;
      if (card) openContextMenu(ev, card);
    });
  }

  // Event delegation on #crumbsBar
  const crumbsBar = $('#crumbsBar');
  if (crumbsBar) {
    crumbsBar.addEventListener('click', (ev) => {
      const a = ev.target instanceof Element ? ev.target.closest('a[data-rel]') : null;
      if (!a) return;
      if (ev.ctrlKey || ev.metaKey || ev.button === 1) return;
      ev.preventDefault();
      ev.stopPropagation();
      void navigateToFolder(a.dataset.rel || '');
    });
  }

  const mobileQ = $('#mobileQ');
  if (mobileQ) {
    mobileQ.addEventListener('input', () => {
      if (q) q.value = mobileQ.value;
      scheduleSearch();
    });
    mobileQ.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') { e.preventDefault(); exitSearchMode(); toggleMobileSearch(false); }
      else if (e.key === 'Enter') {
        const first = firstSearchResult();
        if (first) { e.preventDefault(); openItem(first); }
      }
    });
  }

  document.addEventListener('click', (e) => {
    if (!e.target.closest?.('#optionsMenu') && !e.target.closest?.('#optionsBtn')) closeOptionsMenu();
  });

  window.addEventListener('lantern:operation-completed', (event) => {
    const operation = event?.detail?.operation;
    if (!['copy', 'move'].includes(operation?.command?.kind)) return;
    if (operation.command.kind === 'move') {
      const destination = String(operation.command.destination || '').replace(/^\/+|\/+$/g, '');
      const moved = new Set(operation.result?.moved || []);
      const skipped = new Set(operation.result?.skipped || []);
      for (const source of operation.command.sources || []) {
        if (skipped.has(source)) continue;
        const name = String(source).split('/').pop();
        const target = destination ? destination + '/' + name : name;
        if (name && moved.has(target)) window.LanternFavorites?.updatePath?.(source, target);
        else window.LanternFavorites?.markMissing?.([source]); // Conflict rename: never guess a target.
      }
    }
    clearFolderCache();
    clearSelection('operation-completed');
    updateSelectionUI();
    void softRefresh();
    if (window.LanternTree?.refresh) void window.LanternTree.refresh();
    const sources = operation.command.sources || [];
    toast(`${operation.command.kind === 'copy' ? 'Copied' : 'Moved'} ${sources.length ? itemsText(sources) : 'items'} to ${folderText(operation.command.destination)}`);
  });

  window.addEventListener('lantern:operation-failed', (event) => {
    const operation = event?.detail?.operation;
    if (!['copy', 'move'].includes(operation?.command?.kind)) return;
    const label = operation.command.kind === 'copy' ? t('copy') : t('move');
    const detail = operation.error || operation.state || 'failed';
    toast(`${t('error')} (${label}): ${detail}`);
  });

  function syncUploadTarget() {
    const title = $('#uploadTargetTitle');
    if (title) title.textContent = '⬆️ Upload to: /' + focusedPath();
  }
  // Focus moved to the other pane, or the focused pane changed: the shared
  // search box, toolbar, selection bar and tree show that pane's state.
  let treePathB = null;
  function syncFocusedPane() {
    const b = paneB();
    const owner = b ? 'B' : 'A';
    const switched = owner !== queryOwner;
    if (switched && queryOwner === 'A') primaryQueryText = q?.value || '';
    const query = b ? b.snapshot().secondary.query : (switched ? primaryQueryText : (q?.value || ''));
    queryOwner = owner;
    if (q && (switched || document.activeElement !== q) && q.value !== query) q.value = query;
    const mq = $('#mobileQ');
    if (mq && document.activeElement !== mq) mq.value = q?.value || '';
    syncViewButtons();
    syncControls();
    syncPasteButton();
    updateSelectionBar();
    updateSearchModeUI();
    syncUploadTarget();
    const path = b ? focusedPath() : null;
    if (path !== null && path !== treePathB) void window.LanternTree?.syncToPath?.(path, false);
    treePathB = path;
  }
  window.addEventListener('lantern:split-state', () => {
    const later = window.LanternPanes?.whenReleased;
    if (later) later(syncFocusedPane); else syncFocusedPane();
  });

  window.toggleOptionsMenu = toggleOptionsMenu;
  window.closeOptionsMenu = closeOptionsMenu;
  window.toggleShowHidden = toggleShowHidden;
  window.setLanguage = setLanguage;
  window.closeSidePreview = closeSidePreview;
  window.toggleMobileSearch = toggleMobileSearch;
  window.clearSearchInput = clearSearchInput;
  window.enterSearchMode = enterSearchMode;
  window.exitSearchMode = exitSearchMode;
  window.openMobileSelectionMenu = openMobileSelectionMenu;

  // Boot
  if (grid) {
    void (async () => {
      syncControls();
      const sh = $('#showHiddenToggle'); if (sh) sh.checked = state.showHidden;
      applyLanguage();
      applyView();
      initAddressBar();
      updateNavButtons();
      window.LanternUpload?.init?.();
      window.LanternTree?.init?.();
      window.LanternOperations?.initialize?.();
      window.LanternFavorites?.initialize?.({navigate: (path, kind) => { if (kind === 'folder') void navigateToFolder(path); else location.href = (window.LanternBase || { url: x => x }).url(fileUrl(path)); }});
      window.addEventListener('scroll', scheduleExplorerTabSync, { passive: true });
      grid.addEventListener('scroll', scheduleExplorerTabSync, { passive: true });

      let restoredTabs = false;
      try {
        const tabs = await window.LanternExplorerTabs?.initialize?.({
          captureState: captureExplorerTabState,
          restoreState: restoreExplorerTabState,
          titleForPath: explorerTabTitle,
          onError: error => toast(`${t('error')}: ${error?.message || error}`),
        }, { maxTabs: 12 });
        restoredTabs = Boolean(tabs?.restored);
      } catch (error) {
        toast(`${t('error')}: ${error?.message || error}`);
      }
      if (!restoredTabs) {
        if (hydrateCache()) void softRefresh(); else void loadMore(true);
      }
      try {
        await window.LanternSplitPanes?.initialize?.();
      } catch (error) {
        toast(`${t('error')}: ${error?.message || error}`);
      }
      if (pendingExplorerScrollRestore) {
        const restoredScroll = pendingExplorerScrollRestore;
        pendingExplorerScrollRestore = null;
        await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        // The history cache already applied this offset during navigation.
        // If the pane has since been scrolled elsewhere (e.g. explicitly
        // back to the top) while this restore was pending, that newer
        // position wins: resurrecting the stale offset here would also
        // persist it over the explicit one on pagehide. A current offset
        // that is merely clamped by a not-yet-scrollable grid (range
        // smaller than the target) is not an explicit scroll, so the
        // restore still applies in that case.
        const targetScroll = Math.max(0, Number(
          restoredScroll.gridScrollTop ?? restoredScroll.scrollY ?? 0));
        const currentScroll = Math.max(0, Number(grid?.scrollTop || 0));
        const maxScroll = grid
          ? Math.max(0, grid.scrollHeight - grid.clientHeight) : 0;
        if (Math.abs(currentScroll - targetScroll) <= 2 || maxScroll < targetScroll) {
          restoreExplorerScroll(restoredScroll);
        }
        syncExplorerTab({ render: false });
      }
      void refreshSysTelemetry();
      setInterval(() => { if (!document.hidden) void refreshSysTelemetry(); }, 30000);
    })();
  }
})();
