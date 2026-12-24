/* Lantern pane architecture (2026-12-16).
 *
 * Decision: PANE CONTAINS TABS (not tab contains panes).
 * A pane is a fully independent Lantern instance: own tab strip, folder
 * tree state, view/sort/search, selection, scroll, Markdown tab and
 * terminal session hint. Two panes sit side by side like two Lanterns;
 * shared tools (upload, operations, terminal drawer, Lantern bot) act on
 * the ACTIVE (focused) pane. Tab-contains-panes was rejected: switching a
 * tab would tear down both panes, breaking the "terminal coding in one
 * pane, folder ops in the other" use case and forcing re-renders.
 *
 * Tree: state is per pane, but there is ONE drawer UI for the active
 * pane only (area is expensive). Switching panes swaps cached tree DOM
 * (keep-alive fragment) + state instantly, no refetch. The tree SHOWS in
 * split mode (narrow docked 200px on wide, overlay on narrow/mobile).
 * Opening split leaves it as the user left it, open or collapsed.
 *
 * Perf rules: keep-alive DOM (hide, never destroy), LRU-bounded caches,
 * no polling (MutationObserver on body attrs + events only), rAF-batched
 * work, content-visibility on cards. Cached pane/tree switch target <50ms.
 */
(() => {
  'use strict';

  /* ---------- pure helpers (unit-tested) ---------- */
  class LruCache {
    constructor(limit = 24) { this.limit = limit; this.map = new Map(); }
    get(key) {
      if (!this.map.has(key)) return undefined;
      const value = this.map.get(key);
      this.map.delete(key); this.map.set(key, value);
      return value;
    }
    set(key, value) {
      if (this.map.has(key)) this.map.delete(key);
      this.map.set(key, value);
      while (this.map.size > this.limit) {
        const oldest = this.map.keys().next().value;
        const evicted = this.map.get(oldest);
        this.map.delete(oldest);
        if (evicted && typeof evicted.dispose === 'function') evicted.dispose();
      }
      return value;
    }
    delete(key) { return this.map.delete(key); }
    invalidatePrefix(prefix) {
      for (const key of [...this.map.keys()]) {
        if (key.startsWith(prefix)) this.map.delete(key);
      }
    }
    get size() { return this.map.size; }
  }

  const cleanPath = v => String(v || '').replace(/\\/g, '/').replace(/^\/+|\/+$/g, '');
  const parentOf = p => { const c = cleanPath(p); const i = c.lastIndexOf('/'); return i < 0 ? '' : c.slice(0, i); };
  const titleOf = p => cleanPath(p).split('/').filter(Boolean).pop() || 'Root';
  // Drag decision: move by default, copy with Ctrl/Meta/Alt (matches
  // LanternDragDrop.requestedMode). Pure for tests.
  const dragMode = ev => (ev && (ev.ctrlKey || ev.metaKey || ev.altKey)) ? 'copy' : 'move';
  // Markdown pairing: never two identical md panes by default. Same file
  // on both sides is only allowed as complementary editor+preview.
  function mdPairPlan(existingPaths, target, choice) {
    const clean = cleanPath(target);
    if (choice === 'editor-preview') {
      // One pane, split inside: Preview left, Source right (never a second pane).
      return { panes: [{ path: clean, mode: 'source', split: 'E-P' }], complementary: false, inPane: true };
    }
    if (choice === 'other-pane' && existingPaths.map(cleanPath).includes(clean)) {
      return { panes: [{ path: clean, mode: 'visual' }], complementary: false, deduped: true };
    }
    return { panes: [{ path: clean, mode: 'visual' }], complementary: false };
  }

  if (typeof window === 'undefined' || !window.document) {
    if (typeof module !== 'undefined') module.exports = { LruCache, dragMode, mdPairPlan, cleanPath };
    return;
  }

  const $ = id => document.getElementById(id);
  const split = () => window.LanternSplitPanes;
  const tabsApi = () => window.LanternExplorerTabs;
  const isSplitOpen = () => Boolean(split()?.snapshot?.()?.open);
  const activePaneId = () => (isSplitOpen() ? (split().snapshot().activePane || 'A') : 'A');
  const panePath = pane => pane === 'B'
    ? cleanPath(split()?.snapshot?.()?.secondary?.path || '')
    : cleanPath(typeof window.currentPath === 'function' ? window.currentPath() : (window.APP?.currentPath || ''));

  /* ---------- caches ---------- */
  const perf = window.LanternPerfCache;
  const treeDomCache = perf?.caches?.treeDom || new LruCache(8);
  const listingDomCache = perf?.caches?.listingDom || new LruCache(24);
  const tabStateCache = perf?.caches?.tabState || new LruCache(32);
  const mdStateCache = perf?.caches?.mdState || new LruCache(16);
  const timings = { lastPaneSwitchMs: null, lastTreeToggleMs: null };

  function invalidateFsCaches(paths) {
    perf?.invalidateFs?.(paths);
    for (const raw of paths || []) {
      const p = cleanPath(raw);
      listingDomCache.invalidatePrefix('A:' + parentOf(p));
      listingDomCache.invalidatePrefix('B:' + parentOf(p));
      listingDomCache.delete('A:' + p); listingDomCache.delete('B:' + p);
    }
    // Tree nodes are shared fs data; drop cached DOM so next open re-syncs
    // only the affected pane, keep the other pane's cache warm.
    treeDomCache.delete(activePaneId());
  }

  /* ---------- pane B tabs: the same behaviour as pane A's tabs ----------
   * Each tab owns its folder, history, sort, view, search, selection and
   * scroll (the split model's "secondary" state). The active tab follows
   * the pane as the user navigates, and an open split always has a tab. */
  const B_TABS_KEY = 'lantern:pane-b-tabs:v2';
  const B_TABS_MAX = 12;
  let bTabs = { tabs: [], activeId: null };
  try { bTabs = JSON.parse(sessionStorage.getItem(B_TABS_KEY) || 'null') || bTabs; } catch (_) {}
  if (!Array.isArray(bTabs.tabs)) bTabs = { tabs: [], activeId: null };
  const saveBTabs = () => { try { sessionStorage.setItem(B_TABS_KEY, JSON.stringify(bTabs)); } catch (_) {} };
  const activeBTab = () => bTabs.tabs.find(t => t.id === bTabs.activeId) || null;
  const secondaryState = () => split()?.snapshot?.()?.secondary || null;
  let bTabsOpen = false;
  let bTabsSignature = '';

  function makeBTab(path, state = null) {
    return { id: 'b-' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6),
             path: cleanPath(path), state };
  }
  function captureBTab() {
    const tab = activeBTab(), state = secondaryState();
    if (!tab || !state) return;
    tab.path = cleanPath(state.path); tab.state = state;
  }
  let bTabsSaveTimer = 0;
  function syncBTabs() {
    // The split model owns the focused pane; follow it when split opens,
    // closes or swaps without a click inside a pane.
    if (activePaneId() !== lastActivePane) activatePane(activePaneId());
    if (!isSplitOpen()) { bTabsOpen = false; return; }
    const path = panePath('B');
    if (!bTabsOpen && activeBTab()?.path !== path) {
      // Split just opened on this folder: reuse its tab or add one.
      let tab = bTabs.tabs.find(t => t.path === path);
      if (!tab) { tab = makeBTab(path); bTabs.tabs.push(tab); trimBTabs(); }
      bTabs.activeId = tab.id;
    }
    bTabsOpen = true;
    captureBTab(); renderBTabs();
    clearTimeout(bTabsSaveTimer);
    bTabsSaveTimer = setTimeout(saveBTabs, 150);
  }
  window.addEventListener('pagehide', () => { if (isSplitOpen()) { captureBTab(); saveBTabs(); } });
  function trimBTabs() {
    while (bTabs.tabs.length > B_TABS_MAX) bTabs.tabs.shift();
  }
  function switchBTab(tab) {
    const t0 = performance.now();
    if (tab.id !== bTabs.activeId) captureBTab();
    bTabs.activeId = tab.id; saveBTabs(); renderBTabs();
    hideFile('B');
    activatePane('B');
    const done = split()?.restoreSecondaryTab?.(tab.state || { path: tab.path });
    timings.lastPaneSwitchMs = performance.now() - t0;
    perf?.timings?.record('pane-b-tab-switch', timings.lastPaneSwitchMs);
    return done;
  }
  function addBTab(tab) {
    captureBTab();
    bTabs.tabs.push(tab);
    trimBTabs();
    void switchBTab(tab);
    return tab;
  }
  function closeBTab(tab) {
    if (bTabs.tabs.length === 1) {
      // Closing the last tab resets to a fresh Root tab, like pane A.
      const { view, sort } = secondaryState() || {};
      bTabs.tabs = [];
      addBTab(makeBTab('', { path: '', view, sort }));
      return;
    }
    const at = bTabs.tabs.findIndex(t => t.id === tab.id);
    bTabs.tabs.splice(at, 1);
    if (bTabs.activeId === tab.id) void switchBTab(bTabs.tabs[Math.min(at, bTabs.tabs.length - 1)]);
    else { saveBTabs(); renderBTabs(); }
  }

  function newBTab(path) {
    // Every + click adds a tab on the current folder with its own history;
    // an open file steps aside so the new tab is what the user sees.
    const { path: here = '', view, sort } = secondaryState() || {};
    const target = cleanPath(typeof path === 'string' ? path : here);
    const tab = makeBTab(target, { path: target, view, sort });
    captureBTab();
    bTabs.tabs.push(tab); trimBTabs();
    bTabs.activeId = tab.id;
    void switchBTab(tab);
    return tab;
  }

  function renderBTabs() {
    const list = $('paneBTabList'); if (!list) return;
    const signature = bTabs.activeId + '|' + bTabs.tabs.map(t => t.id + ':' + t.path).join('|');
    // Rebuilding the strip between press and release would swallow the click.
    if (signature === bTabsSignature && list.childNodes.length) return;
    bTabsSignature = signature;
    list.textContent = '';
    const select = $('paneBTabSelect');
    if (select) select.textContent = '';
    for (const tab of bTabs.tabs) {
      const active = tab.id === bTabs.activeId;
      const label = titleOf(tab.path);
      const item = document.createElement('div');
      item.className = 'explorer-tab pane-tab' + (active ? ' active' : '');
      item.dataset.paneTabPath = tab.path;
      const main = document.createElement('button');
      main.type = 'button'; main.className = 'explorer-tab-main';
      main.title = '/' + tab.path;
      main.setAttribute('role', 'tab');
      main.setAttribute('aria-selected', String(active));
      const icon = document.createElement('span');
      icon.className = 'explorer-tab-icon'; icon.textContent = '\u{1F4C1}';
      icon.setAttribute('aria-hidden', 'true');
      const text = document.createElement('span');
      text.className = 'explorer-tab-label'; text.textContent = label;
      main.append(icon, text);
      main.addEventListener('click', () => {
        // The active tab returns an open file to its folder.
        if (tab.id === bTabs.activeId) showFolderInPanel('B');
        else void switchBTab(tab);
      });
      const close = document.createElement('button');
      close.type = 'button'; close.className = 'explorer-tab-inline-close pane-tab-close';
      close.textContent = '\u2715'; close.title = 'Close tab';
      close.setAttribute('aria-label', 'Close ' + label);
      close.addEventListener('click', () => closeBTab(tab));
      item.addEventListener('auxclick', ev => { if (ev.button === 1) { ev.preventDefault(); closeBTab(tab); } });
      item.append(main, close);
      list.appendChild(item);
      if (select) select.add(new Option(label, tab.id, active, active));
      if (active) item.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
    }
  }

  // Same strip as pane A's #explorerTabsBar: tabs, the open file's tab, then + (and close-current, phones only).
  function buildBTabStrip() {
    const strip = document.createElement('div');
    strip.id = 'paneBTabStrip'; strip.className = 'pane-tab-strip explorer-tabs-bar';
    strip.setAttribute('aria-label', 'Explorer tabs');
    const list = document.createElement('div');
    list.id = 'paneBTabList'; list.className = 'explorer-tabs-list';
    list.setAttribute('role', 'tablist');
    const select = document.createElement('select');
    select.id = 'paneBTabSelect'; select.className = 'explorer-tab-select';
    select.setAttribute('aria-label', 'Active Explorer tab');
    select.addEventListener('change', () => {
      const tab = bTabs.tabs.find(t => t.id === select.value);
      if (tab) void switchBTab(tab);
    });
    const actions = document.createElement('div');
    actions.className = 'explorer-tab-actions';
    const action = (id, text, title, cls) => {
      const btn = document.createElement('button');
      btn.type = 'button'; btn.id = id; btn.textContent = text; btn.title = title;
      btn.className = 'btn small icon-only explorer-tab-action' + cls;
      btn.setAttribute('aria-label', title);
      actions.appendChild(btn);
      return btn;
    };
    const add = action('paneBTabNewBtn', '+', 'New tab', ' pane-tab-add');
    add.addEventListener('click', () => newBTab());
    action('paneBTabCloseBtn', '\u2715', 'Close current tab', ' explorer-tab-close-current').addEventListener('click', () => {
      const tab = activeBTab(); if (tab) closeBTab(tab);
    });
    strip.append(list, select, actions);
    return strip;
  }

  /* ---------- pane containers ---------- */
  const SORT_OPTIONS = [['name-asc', 'Name A\u2192Z'], ['name-desc', 'Name Z\u2192A'], ['mtime-desc', 'Newest'],
    ['mtime-asc', 'Oldest'], ['size-desc', 'Largest'], ['size-asc', 'Smallest'], ['type-asc', 'Type A\u2192Z'],
    ['ext-asc', 'Extension A\u2192Z']].map(([v, t]) => '<option value="' + v + '">' + t + '</option>').join('');
  function buildPaneContainers() {
    const browserArea = $('browserArea');
    const grid = $('grid');
    const paneB = $('splitPaneB');
    if (!browserArea || !grid || $('paneAContainer')) return;
    const paneA = document.createElement('section');
    paneA.id = 'paneAContainer';
    paneA.className = 'lantern-pane';
    paneA.dataset.pane = 'A';
    paneA.setAttribute('aria-label', 'Folder pane');
    const headA = document.createElement('div');
    headA.className = 'lantern-pane-head';
    headA.innerHTML = '';
    // Small single-pane screens have no top nav cluster: Back / Forward /
    // Up sit in front of the tabs instead of costing another row (CSS).
    const headNav = document.createElement('div');
    headNav.className = 'pane-head-nav';
    headNav.setAttribute('role', 'group');
    headNav.setAttribute('aria-label', 'Folder history');
    for (const [id, text, title, run] of [
      ['paneAHeadForwardBtn', '\u2192', 'Forward', () => window.navHistoryForward?.()],
      ['paneAHeadUpBtn', '\u2191', 'Parent folder', () => window.navParentFolder?.()]]) {
      const btn = document.createElement('button');
      btn.type = 'button'; btn.id = id; btn.className = 'btn small icon-only';
      btn.textContent = text; btn.title = title; btn.setAttribute('aria-label', title);
      btn.addEventListener('click', run);
      headNav.appendChild(btn);
    }
    headA.appendChild(headNav);
    const tabsBar = $('explorerTabsBar');
    if (tabsBar) headA.appendChild(tabsBar); // A's own tab strip lives in pane A
    // Panel A is an independent browser like Panel B: in split mode it gets
    // its own compact nav row (back/forward/up, address, sort, view),
    // mirroring Panel B's head. Hidden in single mode (topbar owns nav),
    // so no row is wasted there (Duong bug 2026-12-16).
    const navA = document.createElement('div');
    navA.id = 'paneANav'; navA.className = 'pane-nav-row';
    navA.innerHTML = '<div class="split-pane-nav" role="group" aria-label="Folder history">'
      + '<button id="paneAForwardBtn" class="btn small icon-only" type="button" title="Forward" aria-label="Forward">&#8594;</button>'
      + '<button id="paneAUpBtn" class="btn small icon-only" type="button" title="Parent folder" aria-label="Parent folder">&#8593;</button>'
      + '</div>'
      + '<input id="paneAAddress" class="split-pane-address pane-a-address" type="text" spellcheck="false" autocomplete="off" aria-label="Folder path" placeholder="Folder path">'
      + '<select id="paneASort" class="select split-pane-sort" title="Sort this panel" aria-label="Sort this panel">' + SORT_OPTIONS + '</select>'
      + '<div id="paneAView" class="view-toggle pane-a-view" role="group" aria-label="View layout for this panel">' + (document.querySelector('.split-pane-view')?.innerHTML || '') + '</div>';
    grid.parentNode.insertBefore(paneA, grid);
    paneA.append(headA, navA, grid);
    bindPaneANav();
    if (paneB) {
      paneB.classList.add('lantern-pane');
      paneB.dataset.pane = 'B';
      const headB = document.createElement('div');
      headB.className = 'lantern-pane-head';
      headB.innerHTML = '';
      headB.appendChild(buildBTabStrip());
      paneB.insertBefore(headB, paneB.firstChild);
      renderBTabs();
    }
    for (const [el, pane] of [[paneA, 'A'], [paneB, 'B']]) {
      if (!el) continue;
      el.addEventListener('pointerdown', () => activatePane(pane), { capture: true, passive: true });
      el.addEventListener('focusin', () => activatePane(pane));
    }
  }

  function syncPaneANav() {
    const addr = $('paneAAddress');
    if (addr && document.activeElement !== addr) addr.value = panePath('A');
    const mirror = (id, topId) => {
      const btn = $(id), top = $(topId);
      if (btn && top) btn.disabled = Boolean(top.disabled);
    };
    mirror('paneAForwardBtn', 'navFwdBtn'); mirror('paneAHeadForwardBtn', 'navFwdBtn');
    const upOff = !panePath('A');
    const sort = $('paneASort'), top = $('sortSelect');
    if (sort && top && sort.value !== top.value) sort.value = top.value;
    for (const id of ['paneAUpBtn', 'paneAHeadUpBtn']) {
      if ($(id)) $(id).disabled = upOff;
    }
  }
  function bindPaneANav() {
    // navHistory*/navParentFolder deal with an open file themselves.
    const go = fn => () => { fn?.(); syncPaneANav(); };
    $('paneAForwardBtn')?.addEventListener('click', go(() => window.navHistoryForward?.()));
    $('paneAUpBtn')?.addEventListener('click', go(() => window.navParentFolder?.()));
    $('paneASort')?.addEventListener('change', ev => { window.changeSort?.(ev.target); syncPaneANav(); });
    $('paneAView')?.addEventListener('click', ev => {
      const btn = ev.target.closest?.('[data-view]');
      if (btn) window.setView?.(btn.dataset.view);
    });
    const addr = $('paneAAddress');
    addr?.addEventListener('keydown', ev => {
      if (ev.key === 'Enter') {
        ev.preventDefault();
        void window.navigateToFolder?.(cleanPath(addr.value));
        addr.blur();
      } else if (ev.key === 'Escape') { syncPaneANav(); addr.blur(); }
    });
    // Path/history changes re-render breadcrumbs + topbar buttons; mirror
    // them into Panel A's row (observer only, no polling).
    const crumbs = $('crumbsBar');
    if (crumbs) new MutationObserver(syncPaneANav).observe(crumbs, { childList: true });
    syncPaneANav();
  }
  function syncTreeHead() {
    const title = $('treeHeadTitle');
    if (title) title.textContent = 'Folders';
  }

  // Focusing a pane can show or hide toolbar rows. Doing that on pointerdown
  // moves the button away from under the pointer and the click is lost, so
  // chrome updates wait until the press ends.
  let pointerHeld = false;
  let afterPress = [];
  function whenReleased(fn) {
    if (!pointerHeld) { fn(); return; }
    if (!afterPress.includes(fn)) afterPress.push(fn);
  }
  window.addEventListener('pointerdown', () => { pointerHeld = true; }, { capture: true, passive: true });
  for (const type of ['pointerup', 'pointercancel', 'dragend']) {
    window.addEventListener(type, () => {
      if (!pointerHeld) return;
      pointerHeld = false;
      setTimeout(() => { const run = afterPress; afterPress = []; run.forEach(fn => fn()); }, 0);
    }, { capture: true, passive: true });
  }

  let lastActivePane = 'A';
  const terminalByPane = (() => { try { const v = JSON.parse(sessionStorage.getItem('lantern:terminal-by-pane') || '{}'); return v && typeof v === 'object' && !Array.isArray(v) ? v : {}; } catch (_) { return {}; } })();
  function saveTerminalForPane(pane) {
    const id = window.__lanternTerminalScm?.state?.active;
    if (id) { terminalByPane[pane] = id; try { sessionStorage.setItem('lantern:terminal-by-pane', JSON.stringify(terminalByPane)); } catch (_) {} }
  }
  function restoreTerminalForPane(pane) {
    const id = terminalByPane[pane];
    if (id && window.__lanternTerminalScm?.selectTerminal?.(id) === false) { delete terminalByPane[pane]; try { sessionStorage.setItem('lantern:terminal-by-pane', JSON.stringify(terminalByPane)); } catch (_) {} }
  }
  function activatePane(pane) {
    syncTreeHead();
    if (pane === lastActivePane && document.body.dataset.activePane === pane && activePaneId() === pane) return;
    const t0 = performance.now();
    const prev = lastActivePane;
    if (pane !== prev) { saveTreeForPane(prev); saveTerminalForPane(prev); }
    lastActivePane = pane;
    document.body.dataset.activePane = pane;
    if (isSplitOpen()) split()?.setActivePane?.(pane, { focus: false });
    document.body.dataset.activePanePath = panePath(pane);
    if (pane !== prev) { restoreTreeForPane(pane); restoreTerminalForPane(pane); }
    whenReleased(syncSharedToolbar);
    timings.lastPaneSwitchMs = performance.now() - t0;
    perf?.timings?.record('pane-switch', timings.lastPaneSwitchMs);
    window.dispatchEvent(new CustomEvent('lantern:pane-activated', {
      detail: { pane, path: panePath(pane), previous: prev },
    }));
  }

  /* ---------- tree drawer: one UI, per-pane state+DOM cache ---------- */
  function treeStateSnapshot() {
    const s = window.LanternTree?.state; if (!s) return null;
    return {
      expanded: [...(s.expanded || [])], activePath: s.activePath || '',
      focusedPath: s.focusedPath || '', scrollTop: $('treeBody')?.scrollTop || 0,
    };
  }
  function saveTreeForPane(pane) {
    const body = $('treeBody'); if (!body || !body.childNodes.length) return;
    if (perf?.caches?.treeDom) {
      perf.caches.treeDom.capture(pane, body, { state: treeStateSnapshot() });
      return;
    }
    const fragment = document.createDocumentFragment();
    while (body.firstChild) fragment.appendChild(body.firstChild);
    treeDomCache.set(pane, { fragment, state: treeStateSnapshot() });
  }
  function restoreTreeForPane(pane) {
    const body = $('treeBody'); if (!body) return;
    const s = window.LanternTree?.state;
    if (perf?.caches?.treeDom) {
      const entry = perf.caches.treeDom.restore(pane, body);
      if (entry) {
        const saved = entry.meta?.state;
        if (s && saved) {
          s.expanded = new Set(saved.expanded);
          s.activePath = saved.activePath;
          s.focusedPath = saved.focusedPath;
        }
        // The cached rows show the folder this pane was last in; the tree follows the pane's folder now.
        void window.LanternTree?.syncToPath?.(panePath(pane));
        body.scrollTop = saved?.scrollTop || entry.scrollTop || 0;
        return;
      }
    }
    const cached = treeDomCache.get?.(pane);
    if (cached && cached.fragment?.childNodes?.length) {
      body.textContent = '';
      body.appendChild(cached.fragment);
      if (s && cached.state) {
        s.expanded = new Set(cached.state.expanded);
        s.activePath = cached.state.activePath;
        s.focusedPath = cached.state.focusedPath;
      }
      void window.LanternTree?.syncToPath?.(panePath(pane));
      body.scrollTop = cached.state?.scrollTop || 0;
      treeDomCache.delete(pane);
      return;
    }
    // Cold pane: lazy sync only this pane's path (children load on expand).
    void window.LanternTree?.syncToPath?.(panePath(pane));
  }
  function toggleTreeDrawer() {
    const t0 = performance.now();
    window.toggleTreePane?.();
    timings.lastTreeToggleMs = performance.now() - t0;
  }
  function bindTreeDrawer() {
    // Tree row activation routes to the ACTIVE pane, not always primary.
    $('treeBody')?.addEventListener('click', ev => {
      if (activePaneId() !== 'B') return;
      const row = ev.target.closest?.('.tree-row[data-tree-rel]');
      if (!row || ev.target.closest('.tree-twist')) return;
      ev.preventDefault(); ev.stopPropagation();
      // Folder navigation inside panel B: no tab is created. Tabs are
      // only created explicitly (+ button) or by opening a file.
      void split()?.openInOtherPane?.(row.dataset.treeRel || '');
    }, { capture: true });
    document.addEventListener('keydown', ev => {
      if ((ev.ctrlKey && ev.key === '\\') || (ev.altKey && ev.key.toLowerCase() === 't')) {
        ev.preventDefault(); toggleTreeDrawer();
      }
    });
  }

  /* ---------- drag & drop pane <-> pane ---------- */
  function dropDestinationFor(el) {
    if (!el) return null;
    const folder = el.closest?.('[data-rel][data-isdir="1"], .tree-row[data-tree-rel]');
    if (folder) return folder.dataset.rel ?? folder.dataset.treeRel ?? '';
    const tab = el.closest?.('[data-pane-tab-path]');
    if (tab) return tab.dataset.paneTabPath;
    const pane = el.closest?.('.lantern-pane');
    if (pane) return panePath(pane.dataset.pane);
    return null;
  }
  async function performDrop(entries, destination, mode) {
    const sources = entries.map(e => e.path);
    if (!sources.length || destination === null) return;
    // Conflict policy 'ask' -> operations conflict dialog (existing UI).
    const op = await window.LanternOperations?.submit?.(mode, sources, destination, 'ask', { open: true });
    if (op) invalidateFsCaches([...sources, destination]); // undo toast: gallery_dragdrop operation-completed listener (real targets)
    // Refresh only affected pane listing, never full re-render both.
    if (activePaneId() === 'B' || destination === panePath('B')) void split()?.refreshSecondary?.();
  }
  function bindDragDrop() {
    let dropHighlight = null;
    const setDropHighlight = el => {
      if (dropHighlight === el) return;
      dropHighlight?.classList.remove('pane-drop-target');
      dropHighlight = el || null;
      dropHighlight?.classList.add('pane-drop-target');
    };
    document.addEventListener('dragover', ev => {
      const dest = dropDestinationFor(ev.target);
      if (dest === null) { setDropHighlight(null); return; }
      ev.preventDefault();
      if (ev.dataTransfer) ev.dataTransfer.dropEffect = dragMode(ev);
      setDropHighlight(ev.target.closest?.('.lantern-pane, .tree-row, [data-pane-tab-path]'));
    });
    document.addEventListener('dragleave', ev => { if (!ev.relatedTarget) setDropHighlight(null); });
    document.addEventListener('drop', ev => {
      setDropHighlight(null);
      const paneFileRaw = ev.dataTransfer?.getData?.('application/x-lantern-pane-file');
      if (paneFileRaw) {
        const paneEl = ev.target.closest?.('.lantern-pane');
        if (paneEl) {
          ev.preventDefault(); ev.stopPropagation();
          try {
            const data = JSON.parse(paneFileRaw);
            const target = paneEl.dataset.pane === 'B' ? 'B' : 'A';
            if (target === 'B' && !isSplitOpen()) void split()?.open?.(panePath('A'));
            openInPanel(target, data.path, { kind: data.kind, mode: data.mode });
            activatePane(target); syncSharedToolbar();
          } catch (_) {}
          return;
        }
      }
      const dest = dropDestinationFor(ev.target);
      if (dest === null) return;
      const entries = window.LanternDragDrop?.readInternalEntries?.(ev.dataTransfer) || [];
      if (!entries.length) return; // external files: existing upload handler owns it
      ev.preventDefault(); ev.stopPropagation();
      void performDrop(entries, dest, dragMode(ev));
    }, { capture: true });
    // Touch fallback: long-press a card, drag ghost, release on target.
    let touchDrag = null;
    document.addEventListener('pointerdown', ev => {
      if (ev.pointerType !== 'touch') return;
      const card = ev.target.closest?.('[data-rel]');
      if (!card) return;
      const timer = setTimeout(() => {
        const scope = card.closest('.lantern-pane, #grid, #splitPaneGrid') || document;
        const selected = [...scope.querySelectorAll('[aria-selected="true"][data-rel]')]
          .map(el => ({ path: el.dataset.rel, isDir: el.dataset.isdir === '1' }));
        const entries = selected.length ? selected : [{ path: card.dataset.rel, isDir: card.dataset.isdir === '1' }];
        const ghost = document.createElement('div');
        ghost.className = 'pane-drag-ghost';
        ghost.textContent = entries.length + ' item(s)';
        document.body.appendChild(ghost);
        touchDrag = { entries, ghost };
      }, 450);
      card.addEventListener('pointerup', () => clearTimeout(timer), { once: true });
      card.addEventListener('pointermove', () => clearTimeout(timer), { once: true });
    }, { passive: true });
    document.addEventListener('pointermove', ev => {
      if (!touchDrag) return;
      touchDrag.ghost.style.left = ev.clientX + 'px';
      touchDrag.ghost.style.top = ev.clientY + 'px';
    }, { passive: true });
    document.addEventListener('keydown', ev => {
      if (ev.key === 'Escape' && touchDrag) {
        touchDrag.ghost.remove(); touchDrag = null; setDropHighlight(null);
        ev.preventDefault();
      }
    });
    document.addEventListener('pointerup', ev => {
      if (!touchDrag) return;
      const { entries, ghost } = touchDrag; touchDrag = null; ghost.remove();
      const dest = dropDestinationFor(document.elementFromPoint(ev.clientX, ev.clientY));
      if (dest !== null) void performDrop(entries, dest, 'move');
    }, { passive: true });
  }

  /* ---------- top bar declutter ---------- */
  // Daily: back/root/search/upload/favorites/terminal/split/settings.
  // Everything else moves (DOM node, events preserved) into overflow.
  const KEEP_TOP = new Set(['treeToggleBtn', 'navFwdBtn', 'navUpBtn',
    'addressWrap', 'searchCluster', 'favoritesBtn', 'splitPaneBtn', 'optionsBtn']);
  function declutterTopBar() {
    const header = $('topHeader'); if (!header || $('topOverflowBtn')) return;
    const overflow = document.createElement('div');
    overflow.id = 'topOverflowMenu'; overflow.className = 'top-overflow-menu'; overflow.hidden = true;
    const btn = document.createElement('button');
    btn.id = 'topOverflowBtn'; btn.type = 'button'; btn.className = 'btn small';
    btn.textContent = '⋯'; btn.title = 'More tools';
    btn.setAttribute('aria-haspopup', 'menu');
    btn.addEventListener('click', () => { overflow.hidden = !overflow.hidden; });
    document.addEventListener('click', ev => {
      if (!overflow.hidden && !overflow.contains(ev.target) && ev.target !== btn) overflow.hidden = true;
    });
    document.addEventListener('keydown', ev => {
      if (ev.key === 'Escape' && !overflow.hidden) {
        ev.preventDefault(); ev.stopPropagation();
        overflow.hidden = true; btn.focus?.();
      }
    }, true);
    let moved = 0;
    for (const el of [...header.querySelectorAll('button, a.btn')]) {
      if (el.closest('#explorerTabsBar')) continue;
      if (el.closest('#splitPaneControls') &&
          ['splitPaneAButton', 'splitPaneBButton'].includes(el.id)) continue;
      if (!el.id || KEEP_TOP.has(el.id) || /upload|terminal/i.test(el.id)) continue;
      overflow.appendChild(el); moved++;
    }
    if (moved) header.append(btn, overflow);
  }


  /* ---------- Panel content: panel is panel ----------
   * No explorer-panel vs markdown-panel split and no Markdown workspace.
   * Each panel shows either its folder listing or one file (markdown /
   * image / video / edit / preview) inside itself; the other panel is
   * untouched. Content/path/mode/scroll are per-panel; ONE shared toolbar
   * (in the existing toolbar row) acts on the focused panel. A file tab
   * chip appears only when a file is explicitly opened; folder navigation
   * never creates a tab. */
  /* File tabs (owner 2026-12-20): each pane keeps an ordered list of file tabs,
   * at most MAX_FILE_TABS. panelContent[pane] is the pane's active tab (the same
   * object as in panelTabs[pane]). The pane has ONE viewer, re-rendered on a
   * swap; a text tab's unsaved text is kept on the tab so a swap never loses it. */
  const PANEL_TABS_KEY = 'lantern:panel-tabs:v2';
  const LEGACY_PANEL_CONTENT_KEY = 'lantern:panel-content:v1';
  const MAX_FILE_TABS = 8;
  const TAB_KEYS = ['id', 'path', 'kind', 'mode', 'paneId', 'showing', 'leftAt', 'stepped', 'used'];
  const panelTabs = { A: [], B: [] };
  const panelContent = { A: null, B: null };
  const panelHosts = {};
  let sharedToolbar = null;
  let tabSeq = 0;
  let useSeq = 0;
  const tabsOf = panel => panelTabs[panel === 'B' ? 'B' : 'A'];
  // Writes v2; returns false when storage refuses (the caller keeps v1 then).
  function savePanelContent() {
    const out = { v: 2 };
    for (const p of ['A', 'B']) {
      out[p] = {
        active: panelContent[p]?.id || null,
        tabs: panelTabs[p].map(t => Object.fromEntries(TAB_KEYS.filter(k => t[k] !== undefined).map(k => [k, t[k]]))),
      };
    }
    try { sessionStorage.setItem(PANEL_TABS_KEY, JSON.stringify(out)); return true; } catch (_) { return false; }
  }
  const extOf = p => (cleanPath(p).split('.').pop() || '').toLowerCase();
  function panelFileKind(path, hint) {
    const e = extOf(path);
    if (e === 'md' || e === 'markdown') return 'markdown';
    if (['png','jpg','jpeg','gif','webp','bmp','svg','avif','ico'].includes(e)) return 'image';
    if (['mp4','webm','mov','m4v','ogv'].includes(e)) return 'video';
    if (['mp3','wav','ogg','m4a','flac'].includes(e)) return 'audio';
    if (['pdf','docx','xlsx','xlsm','csv','tsv'].includes(e)) return 'preview';
    if (hint === 'preview') return 'preview';
    if (hint === 'text' || ['txt','py','js','ts','json','html','css','log','yml','yaml','toml','ini','cfg','sh','ps1','java','go','rs','c','cpp','h','xml','env'].includes(e)) return 'text';
    return hint && hint !== 'folder' ? hint : 'file';
  }
  const fileUrlFor = p => '/' + cleanPath(p).split('/').map(encodeURIComponent).join('/');
  loadPanelTabs();
  function panelContainer(panel) {
    return panel === 'B' ? $('splitPaneB') : $('paneAContainer');
  }
  function buildPanelHosts() {
    for (const panel of ['A', 'B']) {
      const box = panelContainer(panel);
      if (!box || panelHosts[panel]) continue;
      const host = document.createElement('div');
      host.className = 'panel-content';
      host.dataset.panelContent = panel;
      host.hidden = true;
      host.innerHTML = '<iframe class="panel-content-frame" title="Panel file"></iframe>'
        + '<img class="panel-content-media" alt="" hidden>'
        + '<video class="panel-content-media" controls hidden></video>'
        + '<audio class="panel-content-audio" controls hidden></audio>'
        + '<div class="panel-content-empty" hidden></div>';
      box.appendChild(host);
      // File tabs live in the pane's own strip, right after the folder tabs.
      const strip = box.querySelector('.explorer-tabs-bar');
      panelHosts[panel] = {
        host, strip,
        frame: host.querySelector('iframe'),
        img: host.querySelector('img'),
        video: host.querySelector('video'),
        audio: host.querySelector('audio'),
        empty: host.querySelector('.panel-content-empty'),
      };
      panelHosts[panel].viewer = window.LanternMedia?.createPaneViewer?.(host, { onStep: d => { void stepPaneMedia(panel, d); } }) || null;
      const frame = panelHosts[panel].frame;
      frame.addEventListener('load', () => {
        try {
          const doc = frame.contentDocument;
          // Text editor page: shared toolbar owns Back/Terminal/Save.
          if (doc?.querySelector('.editorbar')) {
            const st = doc.createElement('style');
            st.textContent = '.editorbar{display:none!important}.editor{height:100dvh}.editarea{height:100%!important}';
            doc.head.appendChild(st);
          }
          const mark = () => { activatePane(panel); closeToolPopovers(); };
          row2State[panel].collapsed = false; scrollTrack[panel] = null;
          bindFrameScroll(panel, frame, doc);
          frame.contentWindow?.addEventListener('focus', mark);
          doc?.addEventListener('pointerdown', mark, { passive: true });
          frame.dataset.loadedSrc = frame.dataset.src || '';
          // Restore per-panel MD mode after (re)load.
          const cur = panelContent[panel];
          applyMdLock(panel);
          if (cur?.kind === 'text' && loadedTextEditor(frame, textSrcOf(cur))) bindTextTab(panel, cur, doc);
          if (cur?.kind === 'markdown' && cur.mode && cur.mode !== 'preview') {
            doc?.querySelector('[data-action="' + (cur.mode === 'visual' ? 'visual-edit' : 'mode-source') + '"]')?.click();
          }
          applyMarkdownSplit(panel, doc);
        } catch (_) {}
        syncSharedToolbar();
      });
    }
  }
  function setPanelListingVisible(panel, visible) {
    const box = panelContainer(panel);
    if (!box) return;
    const targets = panel === 'B'
      ? box.querySelectorAll('#splitPaneGrid,.split-pane-footer')
      : box.querySelectorAll('#grid');
    targets.forEach(el => { el.hidden = !visible; });
    box.classList.toggle('panel-showing-file', !visible);
  }
  // Replacing the frame's document keeps it out of the browser history, so
  // Back leaves the file instead of stepping through earlier files in it.
  function setFrameUrl(frame, src) {
    if (frame.dataset.src === src) return;
    frame.dataset.src = src;
    try {
      const win = frame.contentWindow;
      if (win && frame.getAttribute('src') && win.location.href !== 'about:blank') {
        win.location.replace((window.LanternBase || { url: x => x }).url(src));
        return;
      }
    } catch (_) {}
    frame.src = src;
  }
  function renderPanelContent(panel) {
    const rec = panelHosts[panel];
    const cur = panelContent[panel];
    if (!rec) return;
    renderFileChips(panel);
    if (!cur) {
      rec.host.hidden = true;
      setPanelListingVisible(panel, true);
      return;
    }
    if (cur.showing === false) {
      rec.host.hidden = true;
      setPanelListingVisible(panel, true);
      return;
    }
    setPanelListingVisible(panel, false);
    rec.host.hidden = false;
    const url = fileUrlFor(cur.path);
    const showOnly = el => [rec.frame, rec.img, rec.video, rec.audio, rec.empty]
      .forEach(x => {
        x.hidden = x !== el;
        // A hidden player must not keep playing sound from the previous tab.
        if (x.hidden && (x === rec.video || x === rec.audio)) x.pause();
      });
    if (cur.kind === 'image') {
      showOnly(rec.img);
      if (rec.img.dataset.path !== cur.path) { rec.img.src = url + (cur.stepped ? '' : '?v=' + Date.now()); rec.img.dataset.path = cur.path; }
    } else if (cur.kind === 'video') {
      showOnly(rec.video);
      if (rec.video.dataset.path !== cur.path) { rec.video.src = url; rec.video.dataset.path = cur.path; }
    } else if (cur.kind === 'audio') {
      showOnly(rec.audio);
      if (rec.audio.dataset.path !== cur.path) { rec.audio.src = url; rec.audio.dataset.path = cur.path; }
    } else if (cur.kind === 'markdown' || cur.kind === 'preview') {
      showOnly(rec.frame);
      // MD shell requires a UUID pane identity (per-panel draft isolation).
      if (!cur.paneId) {
        cur.paneId = window.LanternPaneIdentity.makePaneId();
        savePanelContent();
      }
      const src = '/api/plugin/preview?p=' + encodeURIComponent(cur.path)
        + '&paneInstanceId=' + encodeURIComponent(cur.paneId) + '&embedded=1';
      setFrameUrl(rec.frame, src);
    } else if (cur.kind === 'text') {
      showOnly(rec.frame);
      setFrameUrl(rec.frame, url + '?edit=1&embedded=1');
    } else {
      showOnly(rec.empty);
      rec.empty.innerHTML = '';
      const msg = document.createElement('p');
      msg.textContent = cur.path;
      const dl = document.createElement('a');
      dl.href = url + '?download=1'; dl.textContent = 'Download'; dl.className = 'btn';
      rec.empty.append(msg, dl);
    }
    syncPaneViewer(panel);
  }

  /* ---------- previous / next for an image or video shown in a pane ----------
   * The sequence is the pane's own loaded listing, in its current sort, same kind.
   * Stepping swaps the file inside the same tab and replaces (never pushes) the
   * history entry, so Back still returns to the folder. */
  function mediaSequence(panel) {
    const cur = panelContent[panel];
    if (!cur || cur.showing === false || (cur.kind !== 'image' && cur.kind !== 'video')) return null;
    const b = panel === 'B';
    const all = b ? (split()?.secondaryItems?.() || []) : (window.LanternAppState?.items || []);
    const items = all.filter(it => !it.special && !it.is_dir && panelFileKind(it.rel, it.kind) === cur.kind);
    const index = items.findIndex(it => cleanPath(it.rel) === cur.path);
    if (index < 0) return null;
    const hasMore = b ? Boolean(split()?.secondaryShown?.().hasMore) : Boolean(window.LanternAppState?.hasMore);
    return { items, index, total: items.length, hasMore };
  }
  function syncPaneViewer(panel) {
    const rec = panelHosts[panel], viewer = rec?.viewer;
    if (!viewer) return;
    const seq = mediaSequence(panel);
    if (rec.viewerPath !== panelContent[panel]?.path) { viewer.reset(); rec.viewerPath = panelContent[panel]?.path; }
    viewer.update(seq);
    if (seq && panelContent[panel].kind === 'image') {
      viewer.preload([-2, -1, 1, 2].map(d => seq.items[seq.index + d]).filter(Boolean).map(it => fileUrlFor(it.rel)));
    }
  }
  function replaceFile(panel, path) {
    const cur = panelContent[panel];
    if (!cur) return;
    // Stepping onto a file another tab already shows: that tab would be a duplicate. Media never holds edits.
    const dup = tabsOf(panel).find(t => t !== cur && t.path === path);
    if (dup) removeFileTab(panel, dup);
    cur.path = path; cur.stepped = true;
    savePanelContent();
    const state = window.history.state;
    if (state?.lanternFile?.panel === panel) {
      const entry = { panel, path, kind: cur.kind };
      try { window.history.replaceState({ ...state, lanternFile: entry }, '', window.location.href); fileEntry = entry; } catch (_) {}
    }
    renderPanelContent(panel);
    syncSharedToolbar();
  }
  let stepping = false;
  async function stepPaneMedia(panel, delta) {
    if (stepping) return false;
    stepping = true;
    try {
      let seq = mediaSequence(panel);
      if (!seq) return false;
      for (let n = 0; delta > 0 && seq.index + delta >= seq.total && seq.hasMore && n < 5; n++) {
        await (panel === 'B' ? split()?.secondaryLoadMore?.() : window.loadMore?.(false));
        seq = mediaSequence(panel) || seq;
      }
      const target = seq.items[seq.index + delta];
      if (!target) return false;
      replaceFile(panel, cleanPath(target.rel));
      return true;
    } finally { stepping = false; }
  }
  const isTyping = el => Boolean(el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName || '')));
  function bindMediaKeys() {
    document.addEventListener('keydown', ev => {
      if ((ev.key !== 'ArrowLeft' && ev.key !== 'ArrowRight') || ev.defaultPrevented
          || ev.altKey || ev.ctrlKey || ev.metaKey || ev.shiftKey) return;
      if (isTyping(ev.target) || isTyping(document.activeElement) || document.activeElement?.tagName === 'VIDEO') return;
      if ($('modal')?.classList.contains('show')) return;
      const f = focusedPanelContent();
      if (!f || !mediaSequence(f.panel)) return;
      ev.preventDefault(); ev.stopPropagation();
      void stepPaneMedia(f.panel, ev.key === 'ArrowLeft' ? -1 : 1);
    }, true);
  }
  function showPanelContent(panel, showing, { activate = true } = {}) {
    const cur = panelContent[panel];
    if (!cur) return false;
    cur.showing = showing !== false;
    // Forward reopens the file while the pane is still where Back left it.
    cur.leftAt = cur.showing ? '' : folderPosition(panel);
    savePanelContent();
    renderPanelContent(panel);
    if (activate) activatePane(panel);
    syncSharedToolbar();
    if (cur.showing) pushFileEntry(panel); else dropFileEntry(panel);
    syncFileNav();
    return true;
  }

  /* Back / Forward treat an open file as one step on top of its folder: Back
   * returns to that folder's listing in the same pane, Forward reopens the
   * file. Browser history gets the same step, so the browser's (and the
   * phone's) Back button behaves the same way. */
  function folderPosition(panel) {
    if (panel === 'B') {
      const s = secondaryState() || {};
      return [bTabs.activeId, s.path, s.historyIndex, s.history?.length].join('|');
    }
    const a = window.LanternAppState || {};
    return [tabsApi()?.activeTab?.()?.id, panePath('A'), a.navIndex, a.navHistory?.length].join('|');
  }
  const fileShowing = panel => Boolean(panelContent[panel] && panelContent[panel].showing !== false);
  const canReopenFile = panel => Boolean(panelContent[panel]?.leftAt
    && panelContent[panel].leftAt === folderPosition(panel));
  function fileBack(panel) {
    return fileShowing(panel) && showPanelContent(panel, false);
  }
  function fileForward(panel) {
    return canReopenFile(panel) && showPanelContent(panel, true);
  }
  // The pane moved to another folder: the file steps aside for good.
  function hideFile(panel) {
    if (!fileShowing(panel)) return;
    showPanelContent(panel, false, { activate: false });
    panelContent[panel].leftAt = '';
    savePanelContent(); syncFileNav();
  }
  function syncFileNav() {
    window.updateNavButtons?.();
    split()?.syncHistoryButtons?.();
  }
  let fileEntry = window.history.state?.lanternFile || null;
  const sameFile = (a, b) => Boolean(a && b && a.panel === b.panel && a.path === b.path);
  function pushFileEntry(panel) {
    const cur = panelContent[panel];
    const entry = { panel, path: cur.path, kind: cur.kind };
    if (sameFile(window.history.state?.lanternFile, entry)) { fileEntry = entry; return; }
    const state = { ...(window.history.state || {}), lanternPath: panePath('A'), lanternFile: entry };
    try { window.history.pushState(state, '', window.location.href); fileEntry = entry; } catch (_) {}
  }
  function dropFileEntry(panel) {
    const state = window.history.state;
    if (state?.lanternFile?.panel !== panel) return;
    const { lanternFile, ...folder } = state;
    try { window.history.replaceState(folder, '', window.location.href); fileEntry = null; } catch (_) {}
  }
  /* popstate: true when the step was only about a file, so the folder
   * listing behind it must not navigate. */
  function handleHistory(state) {
    const left = fileEntry;
    const next = state?.lanternFile || null;
    fileEntry = next;
    let handled = false;
    if (next?.path) {
      if (!fileShowing(next.panel) || panelContent[next.panel].path !== next.path) {
        openInPanel(next.panel, next.path, { kind: next.kind });
      }
      handled = true;
    }
    const gone = left && !sameFile(left, next) && fileShowing(left.panel) ? left.panel
      : (!left && !next && fileShowing(activePaneId()) ? activePaneId() : null);
    if (gone && gone !== next?.panel) { showPanelContent(gone, false); handled = true; }
    const path = typeof state?.lanternPath === 'string' ? state.lanternPath
      : decodeURIComponent((window.LanternBase ? window.LanternBase.pathname() : location.pathname));
    return handled && cleanPath(path) === panePath('A');
  }
  // Opens a file as a tab in the pane. An open tab for the same path is reused.
  // Returns false when the file cannot be opened; when the pane is full and an
  // unsaved text tab must be asked about, the open finishes after the answer.
  function openInPanel(panel, path, options = {}) {
    const clean = cleanPath(path);
    if (!clean) return false;
    buildPanelHosts();
    const target = panel === 'B' ? 'B' : 'A';
    // Explicit open revalidates media (external overwrite must show).
    if (panelHosts[target]?.img) panelHosts[target].img.dataset.path = '';
    const existing = tabsOf(target).find(t => t.path === clean);
    if (existing) {
      existing.kind = panelFileKind(clean, options.kind);
      const modeChanged = existing.kind === 'markdown' && Boolean(options.mode) && options.mode !== existing.mode;
      if (existing.kind === 'markdown' && options.mode) existing.mode = options.mode;
      if (existing.kind === 'markdown' && options.split) existing.split = options.split;
      if (existing.kind !== 'markdown') existing.mode = 'preview';
      const shown = selectFileTab(target, existing);
      // The tab's page is reused (no reload), so a new mode is applied to it here.
      if (modeChanged) applyMarkdownMode(target);
      return shown;
    }
    const room = makeRoom(target);
    if (room === true) return addFileTab(target, clean, options);
    if (room === false) return false;
    void room.then(ok => { if (ok) addFileTab(target, clean, options); });
    return true;
  }
  // One-shot: the split is a view state owned by the page, so once the click lands it is forgotten
  // here and a later Close inside the page is never undone by a reload of the tab.
  function applyMarkdownSplit(panel, doc) {
    const tab = panelContent[panel];
    if (!tab || tab.kind !== 'markdown' || !tab.split) return;
    try {
      const targetDoc = doc || panelHosts[panel]?.frame?.contentDocument;
      if (!targetDoc) return;
      const params = new URL(targetDoc.URL).searchParams;
      if (params.get('p') !== tab.path || params.get('paneInstanceId') !== tab.paneId) return;
      const button = targetDoc.querySelector('[data-action="split-' + tab.split + '"]');
      if (button) { button.click(); tab.split = ''; }
    } catch (_) {}
  }
  function applyMarkdownMode(panel) {
    const tab = panelContent[panel];
    if (!tab || tab.kind !== 'markdown' || !tab.mode || tab.mode === 'preview') return;
    try {
      panelHosts[panel]?.frame?.contentDocument
        ?.querySelector('[data-action="' + (tab.mode === 'visual' ? 'visual-edit' : 'mode-source') + '"]')?.click();
    } catch (_) {}
  }
  function addFileTab(panel, clean, options) {
    const prev = panelContent[panel];
    const tab = {
      id: 't' + (++tabSeq),
      path: clean,
      kind: panelFileKind(clean, options.kind),
      mode: options.mode || prev?.mode || 'preview',
      split: options.kind === 'markdown' || panelFileKind(clean, options.kind) === 'markdown' ? (options.split || '') : '',
      showing: true,
      used: 0,
    };
    if (tab.kind !== 'markdown') tab.mode = 'preview';
    tabsOf(panel).push(tab);
    setActiveTab(panel, tab);
    return showPanelContent(panel, true);
  }
  function selectFileTab(panel, tab) {
    setActiveTab(panel, tab);
    return showPanelContent(panel, true);
  }
  function setActiveTab(panel, tab) {
    const prev = panelContent[panel];
    if (prev === tab) return;
    // Keep the text the previous tab's editor holds, so coming back restores it.
    if (prev) { const draft = draftOf(panel, prev); if (draft !== null) prev.draft = draft; }
    panelContent[panel] = tab;
    tab.used = ++useSeq;
  }
  // Closing the active tab moves to its right neighbour, then its left one.
  // The pane goes back to its folder listing when no tab is left.
  function removeFileTab(panel, tab) {
    const list = tabsOf(panel);
    const i = list.indexOf(tab);
    if (i < 0) return;
    const wasActive = panelContent[panel] === tab;
    list.splice(i, 1);
    tab.draft = undefined;
    if (!wasActive) { savePanelContent(); renderFileChips(panel); syncSharedToolbar(); return; }
    const next = list[i] || list[i - 1] || null;
    if (!next) {
      clearPanelHost(panel);
      panelContent[panel] = null;
      savePanelContent();
      renderPanelContent(panel);
      dropFileEntry(panel);
    } else {
      panelContent[panel] = next;
      next.used = ++useSeq;
      next.showing = true;
      next.leftAt = '';
      savePanelContent();
      renderPanelContent(panel);
      pushFileEntry(panel);
    }
    syncSharedToolbar();
    syncFileNav();
  }
  // Room for one more tab: clean inactive tabs go first (least recently used),
  // then unsaved ones, which are asked about. true / false / Promise<boolean>.
  function makeRoom(panel) {
    const tabs = tabsOf(panel);
    if (tabs.length < MAX_FILE_TABS) return true;
    const candidates = tabs.filter(t => t !== panelContent[panel])
      .sort((a, b) => (Number(isDirtyTab(panel, a)) - Number(isDirtyTab(panel, b))) || ((a.used || 0) - (b.used || 0)));
    const victim = candidates[0];
    if (!victim) return false;
    if (!isDirtyTab(panel, victim)) { removeFileTab(panel, victim); return true; }
    return closeFileTab(panel, victim);
  }
  // Resolves true when the tab may close: clean, discarded, or saved.
  async function closeFileTab(panel, tab) {
    if (isDirtyTab(panel, tab) && !(await resolveDirtyTab(panel, tab))) return false;
    removeFileTab(panel, tab);
    return true;
  }
  function closePanelContent(panel) {
    const target = panel === 'B' ? 'B' : 'A';
    const cur = panelContent[target];
    if (!cur) return false;
    void closeFileTab(target, cur);
    return true;
  }
  function clearPanelHost(panel) {
    const rec = panelHosts[panel];
    if (rec?.video) { rec.video.pause(); rec.video.removeAttribute('src'); rec.video.dataset.path = ''; }
    if (rec?.audio) { rec.audio.pause(); rec.audio.removeAttribute('src'); rec.audio.dataset.path = ''; }
    if (rec?.frame) { rec.frame.removeAttribute('src'); rec.frame.dataset.src = ''; rec.frame.dataset.loadedSrc = ''; }
  }

  /* Unsaved text: the editor's text compared with the text the file had when
   * its page loaded (or was last saved). */
  const textSrcOf = tab => fileUrlFor(tab.path) + '?edit=1&embedded=1';
  // A pending iframe navigation changes data-src before the old document goes away.
  // Match the committed document, including a possible Lantern machine prefix.
  function loadedTextEditor(frame, src) {
    try {
      const doc = frame.contentDocument;
      if (!doc) return null;
      const expected = new URL(window.LanternBase?.url(src) || src, document.baseURI);
      const actual = new URL(doc.URL);
      if (actual.origin !== expected.origin || actual.pathname !== expected.pathname ||
          actual.search !== expected.search) return null;
      return doc.getElementById('editarea');
    } catch (_) { return null; }
  }
  function liveText(panel, tab) {
    const rec = panelHosts[panel];
    if (panelContent[panel] !== tab || !rec || rec.frame.dataset.src !== textSrcOf(tab)) return null;
    return loadedTextEditor(rec.frame, textSrcOf(tab))?.value ?? null;
  }
  function draftOf(panel, tab) {
    if (tab.kind !== 'text') return null;
    const live = liveText(panel, tab);
    if (live !== null) return live;
    return typeof tab.draft === 'string' ? tab.draft : null;
  }
  function isDirtyTab(panel, tab) {
    const draft = draftOf(panel, tab);
    return draft !== null && typeof tab.baseline === 'string' && draft !== tab.baseline;
  }
  // Called on each (re)load of a text tab: restores its kept text and tracks saves.
  function bindTextTab(panel, tab, doc) {
    const editor = doc?.getElementById('editarea');
    if (!editor) return;
    tab.baseline = editor.value;
    if (typeof tab.draft === 'string') editor.value = tab.draft;
    const status = doc.getElementById('saveStatus');
    if (status && window.MutationObserver) {
      new MutationObserver(() => { if (status.textContent === 'Saved') tab.baseline = editor.value; })
        .observe(status, { childList: true, characterData: true, subtree: true });
    }
  }
  function waitForTextTab(panel, tab) {
    const rec = panelHosts[panel];
    const src = textSrcOf(tab);
    return new Promise(resolve => {
      if (loadedTextEditor(rec.frame, src)) { resolve(); return; }
      const onLoad = () => {
        if (!loadedTextEditor(rec.frame, src)) return;
        rec.frame.removeEventListener('load', onLoad);
        resolve();
      };
      rec.frame.addEventListener('load', onLoad);
    });
  }
  async function saveTextTab(panel, tab) {
    selectFileTab(panel, tab);
    await waitForTextTab(panel, tab);
    const win = panelHosts[panel]?.frame?.contentWindow;
    if (typeof win?.saveEdit !== 'function') return false;
    await win.saveEdit();
    return panelHosts[panel].frame.contentDocument?.getElementById('saveStatus')?.textContent === 'Saved';
  }
  // Save / Discard / Cancel. Resolves true when the tab may leave the pane.
  async function resolveDirtyTab(panel, tab) {
    const dialog = window.LanternDialog;
    if (!dialog?.choose) return false;
    const choice = await dialog.choose(`"${titleOf(tab.path)}" has unsaved changes.`, [
      { label: 'Save', value: 'save', kind: 'primary' },
      { label: 'Discard', value: 'discard', kind: 'danger' },
      { label: 'Cancel', value: 'cancel' },
    ]);
    if (choice?.value === 'discard') return true;
    if (choice?.value !== 'save') return false;
    return saveTextTab(panel, tab);
  }
  // One chip per file tab, after the folder tabs; rebuilt on every change.
  function renderFileChips(panel) {
    const strip = panelHosts[panel]?.strip;
    if (!strip) return;
    strip.querySelectorAll('.panel-file-tab').forEach(el => el.remove());
    const anchor = strip.querySelector('.explorer-tab-select');
    let activeChip = null;
    for (const tab of tabsOf(panel)) {
      const chip = makeFileChip(panel, tab);
      strip.insertBefore(chip, anchor || null);
      if (panelContent[panel] === tab) activeChip = chip;
    }
    // The strip scrolls sideways on narrow screens: keep the active file tab in view.
    if (activeChip && strip.scrollWidth > strip.clientWidth) {
      const s = strip.getBoundingClientRect(), c = activeChip.getBoundingClientRect();
      if (c.left < s.left) strip.scrollLeft -= s.left - c.left;
      else if (c.right > s.right) strip.scrollLeft += c.right - s.right;
    }
  }
  function makeFileChip(panel, tab) {
    const chip = document.createElement('div');
    chip.className = 'explorer-tab panel-file-tab';
    chip.dataset.tabId = tab.id;
    chip.innerHTML = '<button type="button" class="explorer-tab-main panel-file-tab-main" role="tab"><span class="explorer-tab-icon" aria-hidden="true"></span><span class="explorer-tab-label"></span></button>'
      + '<button type="button" class="explorer-tab-inline-close panel-file-tab-close">\u2715</button>';
    const name = titleOf(tab.path);
    const active = panelContent[panel] === tab && tab.showing !== false;
    chip.querySelector('.explorer-tab-icon').textContent = tab.kind === 'image' ? '\u{1F5BC}' : tab.kind === 'video' ? '\u{1F3AC}' : '\u{1F4C4}';
    chip.querySelector('.explorer-tab-label').textContent = name;
    chip.title = '/' + tab.path + ' (drag to the other panel to open it there)';
    chip.classList.toggle('active', active);
    const main = chip.querySelector('.panel-file-tab-main');
    main.setAttribute('aria-selected', String(active));
    main.setAttribute('aria-label', 'File ' + name);
    const closeBtn = chip.querySelector('.panel-file-tab-close');
    closeBtn.title = 'Close ' + name; closeBtn.setAttribute('aria-label', 'Close ' + name);
    main.addEventListener('click', () => selectFileTab(panel, tab));
    closeBtn.addEventListener('click', ev => { ev.stopPropagation(); void closeFileTab(panel, tab); });
    chip.addEventListener('auxclick', ev => { if (ev.button === 1) { ev.preventDefault(); void closeFileTab(panel, tab); } });
    chip.draggable = true;
    chip.addEventListener('dragstart', ev => {
      ev.dataTransfer?.setData('application/x-lantern-pane-file',
        JSON.stringify({ path: tab.path, kind: tab.kind, mode: tab.mode, from: panel }));
      if (ev.dataTransfer) ev.dataTransfer.effectAllowed = 'copyMove';
    });
    return chip;
  }
  // Restores the saved tabs of both panes. v1 (one file per pane) becomes one tab;
  // v1 is removed only after v2 was written.
  function loadPanelTabs() {
    let v2 = null, legacy = null;
    try { v2 = JSON.parse(sessionStorage.getItem(PANEL_TABS_KEY) || 'null'); } catch (_) {}
    if (!v2 || typeof v2 !== 'object') {
      try { legacy = JSON.parse(sessionStorage.getItem(LEGACY_PANEL_CONTENT_KEY) || 'null'); } catch (_) {}
    }
    let migrated = false;
    for (const p of ['A', 'B']) {
      let raws = [], activeId = null;
      if (v2 && Array.isArray(v2[p]?.tabs)) { raws = v2[p].tabs; activeId = v2[p].active || null; }
      else if (legacy && typeof legacy[p]?.path === 'string') { raws = [legacy[p]]; migrated = true; }
      const tabs = [];
      for (const raw of raws.slice(0, MAX_FILE_TABS)) {
        const clean = typeof raw?.path === 'string' ? cleanPath(raw.path) : '';
        if (!clean || tabs.some(t => t.path === clean)) continue;
        const kind = panelFileKind(clean, typeof raw.kind === 'string' ? raw.kind : undefined);
        const savedId = typeof raw.id === 'string' && /^t\d+$/.test(raw.id) ? raw.id : null;
        const tab = {
          id: savedId || 't' + (++tabSeq),
          path: clean,
          kind,
          mode: kind === 'markdown' && typeof raw.mode === 'string' ? raw.mode : 'preview',
          paneId: typeof raw.paneId === 'string' ? raw.paneId : undefined,
          showing: raw.showing !== false,
          leftAt: typeof raw.leftAt === 'string' ? raw.leftAt : '',
          stepped: Boolean(raw.stepped),
          used: Number(raw.used) || 0,
        };
        if (savedId) tabSeq = Math.max(tabSeq, Number(savedId.slice(1)));
        useSeq = Math.max(useSeq, tab.used);
        tabs.push(tab);
      }
      panelTabs[p] = tabs;
      if (migrated && legacy?.[p]?.path) panelContent[p] = tabs[0] || null;
      else panelContent[p] = tabs.find(t => t.id === activeId) || null;
    }
    if (migrated && savePanelContent()) { try { sessionStorage.removeItem(LEGACY_PANEL_CONTENT_KEY); } catch (_) {} }
  }
  function showFolderInPanel(panel) {
    const target = panel === 'B' ? 'B' : 'A';
    if (fileShowing(target)) showPanelContent(target, false);
    else syncSharedToolbar();
  }
  // Lock is one setting per browser tab (sessionStorage: kept over reload, never shared with
  // another tab). It covers every Markdown file open in either pane. Default on.
  const MD_LOCK_KEY = 'lantern-md-lock';
  function mdLockOn() {
    try { return sessionStorage.getItem(MD_LOCK_KEY) !== 'off'; } catch (_) { return true; }
  }
  function applyMdLock(panel) {
    const cur = panelContent[panel];
    if (!cur || cur.kind !== 'markdown') return;
    try {
      panelHosts[panel]?.frame?.contentWindow?.__lanternMdVisual?.setLock?.(mdLockOn());
    } catch (_) {}
  }
  function setMdLock(on) {
    try { sessionStorage.setItem(MD_LOCK_KEY, on ? 'on' : 'off'); } catch (_) {}
    for (const panel of ['A', 'B']) applyMdLock(panel);
  }
  function focusedPanelContent() {
    const panel = activePaneId();
    const cur = panelContent[panel];
    return cur && cur.showing !== false ? { panel, cur } : null;
  }
  function clickInFocusedPanel(selector) {
    const f = focusedPanelContent();
    if (!f) return false;
    try {
      const el = panelHosts[f.panel]?.frame?.contentDocument?.querySelector(selector);
      if (!el) return false;
      el.click(); return true;
    } catch (_) { return false; }
  }
  /* ---------- shared toolbar: row 1 always, row 2 (formatting) in Edit ---------- */
  const ROW2_IGNORE_MS = 250, ROW2_UP_PX = 12, ROW2_DOWN_PX = 6;
  const row2State = { A: { collapsed: false, mode: '' }, B: { collapsed: false, mode: '' } };
  const scrollTrack = { A: null, B: null };
  const scrollBoundDocs = new WeakSet();
  let toolbarRaf = 0;
  const toolbarShown = { save: '', image: '', imageClass: '', imageTitle: '', status: '', statusKind: '', statusTitle: '' };

  function shellOf(panel) {
    try { return panelHosts[panel]?.frame?.contentWindow?.__lanternMdVisual || null; } catch (_) { return null; }
  }
  function closeToolPopovers() {
    for (const panel of ['A', 'B']) {
      try { shellOf(panel)?.closeToolPopovers?.(); } catch (_) {}
    }
  }
  function toggleToolPopover(kind, btn) {
    const f = focusedPanelContent(); if (!f) return;
    const frame = panelHosts[f.panel]?.frame; if (!frame) return;
    const b = btn.getBoundingClientRect(), fr = frame.getBoundingClientRect();
    // Frame-viewport coordinates (the button sits above the frame, so bottom is negative).
    const anchor = { left: b.left - fr.left, right: b.right - fr.left, top: b.top - fr.top, bottom: b.bottom - fr.top };
    try { shellOf(f.panel)?.toggleToolPopover?.(kind, anchor); } catch (_) {}
  }
  function setRow2Collapsed(panel, collapsed) {
    const st = row2State[panel];
    if (st.collapsed === collapsed) return;
    st.collapsed = collapsed;
    const t = scrollTrack[panel];
    if (t) { t.ignoreUntil = performance.now() + ROW2_IGNORE_MS; t.last = t.el ? t.el.scrollTop : null; t.up = 0; t.down = 0; }
    if (panel === activePaneId()) syncSharedToolbar();
  }
  // The shared toolbar listens to scrolling inside the frame (window or an inner
  // scroller such as .cm-scroller). Capture + passive; one listener per document.
  function bindFrameScroll(panel, frame, doc) {
    if (!doc || scrollBoundDocs.has(doc)) return;
    scrollBoundDocs.add(doc);
    const track = scrollTrack[panel] = { last: 0, up: 0, down: 0, ignoreUntil: 0, el: doc.scrollingElement || doc.documentElement };
    // A relayout can reset the frame to the top while scroll events are
    // ignored. An explicit upward wheel at that boundary emits no scroll
    // event, but should still restore the formatting controls.
    doc.addEventListener('wheel', ev => {
      if (!ev.isTrusted || ev.ctrlKey || ev.deltaY >= 0
          || panel !== activePaneId() || scrollTrack[panel] !== track
          || !row2State[panel].collapsed) return;
      const root = doc.scrollingElement || doc.documentElement;
      if (track.el === root && root && root.scrollTop <= 4) setRow2Collapsed(panel, false);
    }, { capture: true, passive: true });
    doc.addEventListener('scroll', ev => {
      if (panel !== activePaneId() || scrollTrack[panel] !== track) return;
      const t = ev.target;
      const root = doc.scrollingElement || doc.documentElement;
      const el = (t === doc || t === doc.documentElement || t === doc.body) ? root : (t && t.nodeType === 1 ? t : null);
      if (!el) return;
      // Small nested scrollers (tables, code blocks) are not the document.
      if (el !== root && el.clientHeight < (frame.clientHeight || 0) * 0.5) return;
      const top = el.scrollTop;
      if (track.el !== el || track.last === null || performance.now() < track.ignoreUntil) {
        track.el = el; track.last = top; track.up = 0; track.down = 0; return;
      }
      const delta = top - track.last; track.last = top;
      if (top <= 4) { track.up = track.down = 0; setRow2Collapsed(panel, false); return; }
      if (delta > 0) {
        track.up = 0; track.down += delta;
        if (track.down >= ROW2_DOWN_PX) setRow2Collapsed(panel, true);
      } else if (delta < 0) {
        track.down = 0; track.up += -delta;
        if (track.up >= ROW2_UP_PX) setRow2Collapsed(panel, false);
      }
    }, { capture: true, passive: true });
  }
  function scheduleToolbarRefresh() {
    if (toolbarRaf) return;
    toolbarRaf = requestAnimationFrame(() => { toolbarRaf = 0; refreshToolbarState(); });
  }
  function imageLabel(img) {
    const { referenced = 0, missing = 0, unused = 0 } = img;
    const parts = [String(referenced)];
    if (missing > 0) parts.push(missing + ' missing');
    if (unused > 0) parts.push(unused + ' unused');
    if (!missing && !unused) parts.push('\u2713');
    return parts.join(missing || unused ? ' \u00b7 ' : ' ');  // after "icon Image "; phones hide the word
  }
  // Cheap, focused-pane-only: Save busy/dirty, Image state, document status line.
  function refreshToolbarState() {
    if (!sharedToolbar) return;
    const f = focusedPanelContent();
    if (!f || f.cur.kind !== 'markdown') return;
    let state = null;
    try { state = shellOf(f.panel)?.toolbarState?.() || null; } catch (_) {}
    const save = sharedToolbar.querySelector('[data-shared-md-save]');
    if (save) {
      const key = state ? (state.saving ? 'saving' : (state.pendingHunks > 0 ? 'dirty' : 'idle')) : 'idle';
      if (key !== toolbarShown.save) {
        toolbarShown.save = key;
        save.textContent = key === 'saving' ? 'Saving\u2026' : 'Save';
        save.classList.toggle('is-dirty', key === 'dirty');
        if (key === 'saving') save.setAttribute('aria-busy', 'true'); else save.removeAttribute('aria-busy');
        save.title = key === 'dirty' ? 'Save focused panel (Ctrl+S) - pending changes' : 'Save focused panel (Ctrl+S)';
      }
    }
    const imgBtn = sharedToolbar.querySelector('[data-shared-md-images]');
    if (imgBtn) {
      const img = state?.images || null;
      const text = img ? imageLabel(img) : '\u2026';
      const cls = !img ? '' : img.missing > 0 ? 'img-missing' : img.unused > 0 ? 'img-unused' : 'img-ok';
      const title = !img ? 'Images: not loaded yet'
        : 'Images: ' + img.referenced + ' embedded, ' + img.missing + ' missing, ' + img.unused + ' unused (click for details)';
      if (text !== toolbarShown.image) {
        toolbarShown.image = text;
        const word = document.createElement('span');
        word.className = 'img-word'; word.textContent = 'Image ';
        imgBtn.replaceChildren('\u{1F5BC} ', word, text);
      }
      if (cls !== toolbarShown.imageClass) {
        imgBtn.classList.remove('img-ok', 'img-unused', 'img-missing');
        if (cls) imgBtn.classList.add(cls);
        toolbarShown.imageClass = cls;
      }
      if (title !== toolbarShown.imageTitle) { toolbarShown.imageTitle = title; imgBtn.title = title; }
      imgBtn.disabled = !img;
    }
    const st = sharedToolbar.querySelector('#panelSharedStatus');
    if (st) {
      const text = state?.status?.text || '', kind = state?.status?.kind || 'info';
      if (text !== toolbarShown.status) { toolbarShown.status = text; st.textContent = text; st.title = text; }
      if (kind !== toolbarShown.statusKind) { toolbarShown.statusKind = kind; st.dataset.kind = kind; }
    }
  }
  window.addEventListener('lantern:md-toolbar', ev => {
    const f = focusedPanelContent();
    const id = ev.detail?.paneInstanceId;
    if (f && (!id || id === f.cur.paneId)) scheduleToolbarRefresh();
  });

  function buildSharedToolbar() {
    const bar = $('subToolbar');
    if (!bar || sharedToolbar) return;
    sharedToolbar = document.createElement('div');
    sharedToolbar.id = 'panelSharedToolbar';
    sharedToolbar.className = 'panel-shared-toolbar';
    sharedToolbar.hidden = true;
    const mk = (label, title, onClick, dataset = {}) => {
      const b = document.createElement('button');
      b.type = 'button'; b.className = 'btn small md-shared-btn';
      b.textContent = label; b.title = title;
      for (const [k, v] of Object.entries(dataset)) b.dataset[k] = v;
      b.addEventListener('mousedown', ev => ev.preventDefault());
      b.addEventListener('click', onClick);
      return b;
    };
    const group = (label, buttons, cls = '') => {
      const g = document.createElement('span');
      g.className = 'md-shared-group ' + cls;
      g.setAttribute('role', 'group'); g.setAttribute('aria-label', label);
      g.append(...buttons); return g;
    };
    const proxy = sel => () => { clickInFocusedPanel(sel); };
    const row1 = document.createElement('div');
    row1.className = 'panel-shared-row panel-shared-row1';
    row1.setAttribute('role', 'toolbar');
    row1.setAttribute('aria-label', 'Shared file toolbar (focused panel)');
    const label = document.createElement('strong');
    label.id = 'panelSharedLabel'; label.className = 'panel-shared-label';
    const back = mk('\u2190 Folder', 'Back to the folder (Alt+Left)', () => {
      const f = focusedPanelContent(); if (f) showPanelContent(f.panel, false);
    });
    const modes = group('Markdown mode (focused panel)', [
      ['preview', 'mode-preview', 'Preview'],
      ['visual', 'visual-edit', 'Edit'],
      ['source', 'mode-source', 'Source'],
    ].map(([mode, action, text]) => mk(text, text + ' (focused panel)', () => {
      const f = focusedPanelContent(); if (!f) return;
      f.cur.mode = mode; savePanelContent();
      clickInFocusedPanel('[data-action="' + action + '"]');
      syncSharedToolbar();
    }, { sharedMdMode: mode })), 'md-only');
    const splitBtn = mk('E \u2225 P', 'Split this Markdown pane: Preview | Source', () => {
      const f = focusedPanelContent();
      if (!f || f.cur.kind !== 'markdown') return;
      if (!clickInFocusedPanel('[data-action="split-E-P"]')) return;
      f.cur.mode = 'source';
      savePanelContent();
      syncSharedToolbar();
    }, { sharedMdSplit: '1' });
    // REG-MD-LOCK: Lock ON (red, default) autosyncs user edits to the original
    // file after a short debounce; AI edits stay as the green pending diff.
    const lockBtn = mk('\u{1F512} Lock', 'Lock ON: your edits autosync to the original file', () => {
      const f = focusedPanelContent(); if (!f) return;
      setMdLock(!mdLockOn());
      syncSharedToolbar();
    }, { sharedMdLock: '1' });
    lockBtn.classList.add('md-lock-btn');
    const saveBtn = mk('Save', 'Save focused panel (Ctrl+S)', () => {
      const f = focusedPanelContent(); if (!f) return;
      if (f.cur.kind === 'text') {
        try { panelHosts[f.panel].frame.contentWindow.saveEdit(); } catch (_) {}
      } else clickInFocusedPanel('[data-action="md-save"]');
      scheduleToolbarRefresh();
    }, { sharedMdSave: '1' });
    const termBtn = mk('\u2328\uFE0F Terminal', 'Toggle shared terminal drawer (Ctrl+`)', () => {
      if (typeof window.toggleTerminal === 'function') window.toggleTerminal();
      else clickInFocusedPanel('#mdTerminalBtn');
    });
    const popBtn = (text, title, kind) => {
      const b = mk(text, title, () => toggleToolPopover(kind, b), { sharedToolPop: kind });
      b.setAttribute('aria-haspopup', 'true');
      return b;
    };
    const versionBtn = popBtn('\u{1F552} Version \u25BE', 'Versions (focused panel)', 'version');
    const imagesBtn = popBtn('\u{1F5BC} Image \u2026', 'Embedded images', 'images');
    imagesBtn.dataset.sharedMdImages = '1';
    const wrapBtn = mk('\u21B5 Wrap', 'Toggle source wrap', () => {
      clickInFocusedPanel('[data-action="source-wrap"]'); syncSharedToolbar();
    }, { sharedMdWrap: '1' });
    const wrapGroup = group('Source wrap', [wrapBtn], 'md-only md-source-only');
    const imageOps = group('Image (focused panel)', [
      mk('\u2702 Crop', 'Open image viewer / crop for focused panel', () => {
        const f = focusedPanelContent(); if (!f) return;
        const name = String(f.cur.path).split('/').pop() || f.cur.path;
        window.openPreview?.('image', fileUrlFor(f.cur.path), name, f.cur.path);
      }),
    ], 'image-only');
    const status = document.createElement('span');
    status.id = 'panelSharedStatus'; status.className = 'panel-shared-status';
    status.setAttribute('role', 'status'); status.dataset.kind = 'info';
    row1.append(back, label, modes, group('Markdown split', [splitBtn], 'md-only'),
      group('Document (focused panel)', [lockBtn, saveBtn, termBtn, versionBtn, imagesBtn], 'md-only'),
      wrapGroup, imageOps, status);

    // Row 2: formatting. Buttons proxy [data-docx-cmd] / [data-docx-blk] in the
    // frame, which exist only in visual Edit mode, so the row shows only there.
    const row2 = document.createElement('div');
    row2.id = 'panelSharedFormatRow';
    row2.className = 'panel-shared-row panel-shared-row2';
    row2.hidden = true;
    row2.setAttribute('role', 'toolbar');
    row2.setAttribute('aria-label', 'Formatting (focused panel)');
    const format = group('Formatting (focused panel)', [
      ['undo','\u21B6'],['redo','\u21B7'],['block-p','P'],['block-h1','H1'],['block-h2','H2'],
      ['block-h3','H3'],['block-quote','\u275D'],['block-code','</>'],['bold','B'],
      ['italic','I'],['strike','S'],['inline-code','<>'],['highlight','\u{1F58D}'],
      ['link','\u{1F517}'],['ul','\u2022 List'],['ol','1. List'],['task','\u2611'],
      ['insert-table','\u229E +Table'],['insert-hr','\u2015'],['insert-p','\uFF0B'],
      ['toggle-raw-block','\u2328 Hybrid'],
    ].map(([cmd, text]) => mk(text, 'Format focused panel: ' + cmd,
      proxy('[data-docx-cmd="' + cmd + '"]'))).concat(
      [['up','\u2191'],['down','\u2193'],['dup','\u29C9'],['del','\u{1F5D1}']].map(([cmd, text]) =>
        mk(text, 'Block ' + cmd, proxy('[data-docx-blk="' + cmd + '"]')))), 'md-only');
    row2.append(format);
    sharedToolbar.append(row1, row2);
    bar.appendChild(sharedToolbar);
    // Popovers render in this page; a press anywhere else closes them (a press
    // on their own buttons or inside a popover is handled by that control).
    document.addEventListener('pointerdown', ev => {
      const t = ev.target;
      if (t?.closest?.('.md-tool-popover, [data-shared-tool-pop]')) return;
      closeToolPopovers();
    }, true);
    document.addEventListener('keydown', ev => {
      if (ev.key !== 'Escape' || !document.querySelector('.md-tool-popover:not([hidden])')) return;
      closeToolPopovers(); ev.preventDefault();
    });
  }
  function syncSharedToolbar() {
    if (!sharedToolbar) return;
    const f = focusedPanelContent();
    sharedToolbar.hidden = !f;
    document.body.classList.toggle('panel-file-focused', Boolean(f));
    if (!f) return;
    const label = sharedToolbar.querySelector('#panelSharedLabel');
    if (label) {
      const fileName = String(f.cur.path).split('/').pop() || f.cur.path;
      const text = f.panel + ' \u00b7 ' + fileName + (f.cur.kind === 'markdown' ? ' \u00b7 ' + (f.cur.mode || 'preview') : '');
      if (label.textContent !== text) label.textContent = text;
      label.title = f.cur.path + ' (Esc: back to folder)';
    }
    const isMd = f.cur.kind === 'markdown';
    const mode = f.cur.mode || 'preview';
    sharedToolbar.querySelectorAll('.md-only').forEach(el => { el.hidden = !isMd; });
    sharedToolbar.querySelectorAll('.image-only').forEach(el => { el.hidden = f.cur.kind !== 'image'; });
    // Wrap only changes the Source editor, so it shows only there.
    sharedToolbar.querySelectorAll('.md-source-only').forEach(el => { el.hidden = !isMd || mode !== 'source'; });
    // Row 2 proxies the visual editor's ribbon: Edit only (absent in Preview and Source).
    const row2 = sharedToolbar.querySelector('#panelSharedFormatRow');
    const st = row2State[f.panel];
    if (st.mode !== mode || !isMd) { st.mode = mode; st.collapsed = false; }
    if (row2) {
      row2.hidden = !(isMd && mode === 'visual');
      row2.classList.toggle('is-collapsed', st.collapsed);
      row2.setAttribute('aria-hidden', String(st.collapsed));
      row2.toggleAttribute('inert', st.collapsed);
    }
    sharedToolbar.dataset.row2 = row2 && !row2.hidden && !st.collapsed ? 'shown' : 'hidden';
    for (const btn of sharedToolbar.querySelectorAll('[data-shared-md-mode]')) {
      btn.setAttribute('aria-pressed', String(btn.dataset.sharedMdMode === mode));
    }
    const lockBtn = sharedToolbar.querySelector('[data-shared-md-lock]');
    if (lockBtn && isMd) {
      const on = mdLockOn();
      lockBtn.textContent = on ? '\u{1F512} Lock' : '\u{1F513} Lock';
      lockBtn.setAttribute('aria-pressed', String(on));
      lockBtn.title = on
        ? 'Lock ON: your edits autosync to the original file (click to stage only)'
        : 'Lock OFF: your edits stage in user_temp until Save (click to autosync)';
    }
    const wrapBtn = sharedToolbar.querySelector('[data-shared-md-wrap]');
    if (wrapBtn) {
      let on = true;
      try { on = localStorage.getItem('lantern-md-source-wrap') !== 'off'; } catch (_) {}
      wrapBtn.setAttribute('aria-pressed', String(on));
      wrapBtn.title = on ? 'Wrap long lines: ON (click to turn off)' : 'Wrap long lines: OFF (click to turn on)';
    }
    scheduleToolbarRefresh();
  }

  /* ---------- Markdown: follows the panel (no separate concept) ---------- */
  function openMarkdown(path, choice) {
    // Markdown follows the panel: it opens as a file tab inside the
    // focused panel (or the other panel / editor+preview across the two
    // panels). There is no Markdown workspace or Markdown pane concept.
    const focused = activePaneId();
    const other = focused === 'A' ? 'B' : 'A';
    if (choice === 'editor-preview') {
      // Splits this one Markdown pane (Preview | Source). No second gallery pane is opened.
      const shown = openInPanel(focused, path, { kind: 'markdown', mode: 'source', split: 'E-P' });
      applyMarkdownSplit(focused);
      return shown;
    }
    return openInPanel(choice === 'other-pane' ? other : focused, path,
      { kind: 'markdown' });
  }
  function syncMdScroll() {
    // Complementary panes: editor scroll drives preview (rAF, no polling).
    let queued = false;
    const frames = [...document.querySelectorAll('.md-workspace-frame')];
    if (frames.length < 2) return;
    const [editor, preview] = frames;
    try {
      editor.contentWindow?.addEventListener('scroll', () => {
        if (queued) return; queued = true;
        requestAnimationFrame(() => {
          queued = false;
          const ew = editor.contentWindow, pw = preview.contentWindow;
          if (!ew || !pw) return;
          const max = Math.max(1, ew.document.body.scrollHeight - ew.innerHeight);
          const ratio = ew.scrollY / max;
          pw.scrollTo(0, ratio * Math.max(0, pw.document.body.scrollHeight - pw.innerHeight));
        });
      }, { passive: true });
    } catch (_) {}
  }
  function bindMarkdownSelector() {
    document.addEventListener('click', ev => {
      const btn = ev.target.closest?.('#openMarkdownWorkspaceBtn');
      if (!btn) return;
      const selected = [...document.querySelectorAll('[aria-selected="true"][data-rel]')]
        .map(el => el.dataset.rel).find(p => /\.(md|markdown)$/i.test(p));
      if (!selected) return; // let existing handler toast
      ev.preventDefault(); ev.stopPropagation();
      const menu = document.createElement('div');
      menu.className = 'md-open-selector';
      menu.innerHTML = '<strong>Open Markdown</strong>';
      const choices = [
        ['active-pane', 'In active pane tab'],
        ['other-pane', 'In other pane'],
        ['new-tab', 'In new tab'],
        ['editor-preview', 'Editor + Preview (split)'],
      ];
      for (const [choice, label] of choices) {
        const item = document.createElement('button');
        item.type = 'button'; item.textContent = label;
        item.addEventListener('click', () => { menu.remove(); openMarkdown(selected, choice); });
        menu.appendChild(item);
      }
      document.body.appendChild(menu);
      const rect = btn.getBoundingClientRect();
      menu.style.left = rect.left + 'px'; menu.style.top = (rect.bottom + 4) + 'px';
      setTimeout(() => document.addEventListener('click', () => menu.remove(), { once: true }), 0);
    }, { capture: true });
  }

  /* ---------- init ---------- */
  function init() {
    buildPaneContainers();
    buildPanelHosts();
    buildSharedToolbar();
    renderPanelContent('A');
    if (isSplitOpen()) renderPanelContent('B');
    syncSharedToolbar();
    // Clicking the tab that is already active returns that panel to its
    // folder; every other tab action navigates and steps aside by itself.
    $('paneAContainer')?.addEventListener('click', ev => {
      if (ev.target.closest?.('[data-tab-switch]')) showFolderInPanel('A');
    });
    window.addEventListener('lantern:split-state', syncBTabs);
    bindTreeDrawer();
    syncTreeHead(); syncPaneANav();
    bindDragDrop();
    // No ⋯ overflow row: top bar stays one compact row (labels hide
    // on small screens via CSS); nothing is moved into a second row.
    bindMarkdownSelector();
    bindMediaKeys();
    // Panel-file exit: Esc returns focused panel to its folder (clear exit,
    // never a trap). Typing targets and open menus keep their own Esc.
    document.addEventListener('keydown', ev => {
      if (ev.key !== 'Escape' || ev.defaultPrevented) return;
      const t = ev.target;
      if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName || ''))) return;
      const menuOpen = [...document.querySelectorAll('.options-menu, .ctx-menu, .modal')]
        .some(e => e.getClientRects().length && getComputedStyle(e).display !== 'none');
      if (menuOpen) return;
      const f = focusedPanelContent();
      if (!f) return;
      ev.preventDefault();
      showPanelContent(f.panel, false);
    });
    window.addEventListener('message', ev => {
      if (ev.origin !== window.location.origin) return;
      if (!ev.data || ev.data.type !== 'lantern-md-esc-exit') return;
      // Esc with focus in the frame closes an open Version/Images popover first.
      if (document.querySelector('.md-tool-popover:not([hidden])')) { closeToolPopovers(); return; }
      const f = focusedPanelContent();
      if (f) showPanelContent(f.panel, false);
    });
    document.body.dataset.activePane = activePaneId();
    lastActivePane = activePaneId();
    window.addEventListener('lantern:operation-submitted', ev => {
      const op = ev.detail || {};
      invalidateFsCaches([...(op.sources || []), op.destination || '']);
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();

  window.LanternPanes = {
    activePane: activePaneId, activePath: () => panePath(activePaneId()),
    activatePane, toggleTreeDrawer, openMarkdown, invalidateFsCaches,
    openInPanel, closePanelContent, showFolderInPanel, newBTab, syncPaneANav, stepPaneMedia, mediaSequence,
    fileShowing, canReopenFile, fileBack, fileForward, hideFile, handleHistory, whenReleased,
    panelContent: () => JSON.parse(JSON.stringify(panelContent)),
    fileTabs: () => JSON.parse(JSON.stringify({ A: panelTabs.A.map(t => ({ ...t, draft: undefined })), B: panelTabs.B.map(t => ({ ...t, draft: undefined })) })),
    caches: { treeDomCache, listingDomCache, tabStateCache, mdStateCache },
    timings, _test: { LruCache, dragMode, mdPairPlan },
  };
})();
