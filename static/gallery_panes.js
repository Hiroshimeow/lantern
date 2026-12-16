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
 * (keep-alive fragment) + state instantly, no refetch. Default closed in
 * split mode; overlay on narrow/mobile, docked 240px on wide.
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
      return { panes: [{ path: clean, mode: 'visual' }, { path: clean, mode: 'preview' }], complementary: true };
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

  /* ---------- per-pane B tabs (pane contains tabs) ---------- */
  const B_TABS_KEY = 'lantern:pane-b-tabs:v1';
  let bTabs = { tabs: [], activeId: null };
  try { bTabs = JSON.parse(sessionStorage.getItem(B_TABS_KEY) || 'null') || bTabs; } catch (_) {}
  if (!Array.isArray(bTabs.tabs)) bTabs = { tabs: [], activeId: null };
  const saveBTabs = () => { try { sessionStorage.setItem(B_TABS_KEY, JSON.stringify(bTabs)); } catch (_) {} };

  function ensureBTab(path) {
    const clean = cleanPath(path);
    let tab = bTabs.tabs.find(t => t.path === clean);
    if (!tab) {
      tab = { id: 'b-' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6), path: clean };
      bTabs.tabs.push(tab);
      if (bTabs.tabs.length > 12) bTabs.tabs.splice(0, bTabs.tabs.length - 12);
    }
    bTabs.activeId = tab.id; saveBTabs(); renderBTabs();
    return tab;
  }

  function renderBTabs() {
    const strip = $('paneBTabStrip'); if (!strip) return;
    strip.textContent = '';
    for (const tab of bTabs.tabs) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'pane-tab' + (tab.id === bTabs.activeId ? ' active' : '');
      btn.textContent = titleOf(tab.path);
      btn.title = '/' + tab.path;
      btn.dataset.paneTabPath = tab.path;
      btn.addEventListener('click', () => switchBTab(tab));
      const close = document.createElement('span');
      close.className = 'pane-tab-close'; close.textContent = '×';
      close.addEventListener('click', ev => {
        ev.stopPropagation();
        bTabs.tabs = bTabs.tabs.filter(t => t.id !== tab.id);
        if (bTabs.activeId === tab.id) bTabs.activeId = bTabs.tabs.at(-1)?.id || null;
        saveBTabs(); renderBTabs();
        const next = bTabs.tabs.find(t => t.id === bTabs.activeId);
        if (next) switchBTab(next);
      });
      btn.appendChild(close);
      strip.appendChild(btn);
    }
    const add = document.createElement('button');
    add.type = 'button'; add.className = 'pane-tab pane-tab-add'; add.textContent = '+';
    add.title = 'New tab in pane B';
    add.addEventListener('click', () => ensureBTab(panePath('B')));
    strip.appendChild(add);
  }

  function switchBTab(tab) {
    const t0 = performance.now();
    const grid = $('splitPaneGrid');
    const fromPath = panePath('B');
    tabStateCache.set('B:' + fromPath, { scrollTop: grid?.scrollTop || 0, at: Date.now() });
    bTabs.activeId = tab.id; saveBTabs(); renderBTabs();
    if (grid && perf?.caches?.listingDom) {
      // Keep-alive swap: move real nodes, preserve listeners/decoded thumbs.
      const { hit } = perf.caches.listingDom.swap(
        grid, fromPath ? 'B:' + fromPath : null, 'B:' + tab.path);
      if (hit) grid.dataset.cacheKey = 'B:' + tab.path;
      timings.lastPaneSwitchMs = performance.now() - t0;
      perf.timings.record('pane-b-tab-switch', timings.lastPaneSwitchMs);
    }
    void split()?.openInOtherPane?.(tab.path);
  }

  /* ---------- pane containers ---------- */
  function buildPaneContainers() {
    const browserArea = $('browserArea');
    const grid = $('grid');
    const paneB = $('splitPaneB');
    if (!browserArea || !grid || $('paneAContainer')) return;
    const paneA = document.createElement('section');
    paneA.id = 'paneAContainer';
    paneA.className = 'lantern-pane';
    paneA.dataset.pane = 'A';
    paneA.setAttribute('aria-label', 'Pane A');
    const headA = document.createElement('div');
    headA.className = 'lantern-pane-head';
    headA.innerHTML = '<span class="lantern-pane-label">Pane A</span>';
    const tabsBar = $('explorerTabsBar');
    if (tabsBar) headA.appendChild(tabsBar); // A's own tab strip lives in pane A
    grid.parentNode.insertBefore(paneA, grid);
    paneA.append(headA, grid);
    if (paneB) {
      paneB.classList.add('lantern-pane');
      paneB.dataset.pane = 'B';
      const headB = document.createElement('div');
      headB.className = 'lantern-pane-head';
      headB.innerHTML = '<span class="lantern-pane-label">Pane B</span>';
      const strip = document.createElement('div');
      strip.id = 'paneBTabStrip'; strip.className = 'pane-tab-strip';
      headB.appendChild(strip);
      paneB.insertBefore(headB, paneB.firstChild);
      renderBTabs();
    }
    for (const [el, pane] of [[paneA, 'A'], [paneB, 'B']]) {
      if (!el) continue;
      el.addEventListener('pointerdown', () => activatePane(pane), { capture: true, passive: true });
      el.addEventListener('focusin', () => activatePane(pane));
    }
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
    if (pane === lastActivePane && document.body.dataset.activePane === pane) return;
    const t0 = performance.now();
    const prev = lastActivePane;
    saveTreeForPane(prev);
    saveTerminalForPane(prev);
    if (isSplitOpen()) split()?.setActivePane?.(pane, { focus: false });
    lastActivePane = pane;
    document.body.dataset.activePane = pane;
    document.body.dataset.activePanePath = panePath(pane);
    restoreTreeForPane(pane);
    restoreTerminalForPane(pane);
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
      void split()?.openInOtherPane?.(row.dataset.treeRel || '');
      ensureBTab(row.dataset.treeRel || '');
    }, { capture: true });
    document.addEventListener('keydown', ev => {
      if ((ev.ctrlKey && ev.key === '\\') || (ev.altKey && ev.key.toLowerCase() === 't')) {
        ev.preventDefault(); toggleTreeDrawer();
      }
    });
    // Default closed in split mode (area costly), once per split open.
    let wasOpen = isSplitOpen();
    new MutationObserver(() => {
      const open = isSplitOpen();
      if (open && !wasOpen && window.innerWidth > 900) {
        document.body.classList.add('tree-collapsed');
      }
      if (open) ensureBTab(panePath('B'));
      wasOpen = open;
    }).observe(document.body, { attributes: true, attributeFilter: ['class', 'data-split-active'] });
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
  const KEEP_TOP = new Set(['treeToggleBtn', 'navBackBtn', 'navFwdBtn', 'navUpBtn',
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
    let moved = 0;
    for (const el of [...header.querySelectorAll('button, a.btn')]) {
      if (el.closest('#explorerTabsBar')) continue;
      if (el.closest('#splitPaneControls') &&
          ['splitPaneAButton', 'splitPaneBButton', 'splitPaneCloseBtn'].includes(el.id)) continue;
      if (!el.id || KEEP_TOP.has(el.id) || /upload|terminal/i.test(el.id)) continue;
      overflow.appendChild(el); moved++;
    }
    if (moved) header.append(btn, overflow);
  }

  /* ---------- Markdown: tab in active pane + selector ---------- */
  function openMarkdown(path, choice) {
    const tabs = tabsApi(); if (!tabs?.activeTab?.()) return false;
    const active = tabs.activeTab();
    const plan = mdPairPlan(active.panes.map(p => p.path), path, choice);
    if (choice === 'new-tab') {
      tabs.newTab?.(cleanPath(path));
    }
    // Ensure panes per plan; complementary editor+preview for same file.
    while (tabs.activeTab().panes.length < plan.panes.length) {
      tabs.openPane?.({ path: plan.panes[tabs.activeTab().panes.length].path });
    }
    plan.panes.forEach((want, i) => {
      const pane = tabs.activeTab().panes[i];
      if (!pane) return;
      if (pane.path !== want.path) tabs.navigatePane?.(pane.paneInstanceId, want.path);
      tabs.setPaneState?.(pane.paneInstanceId, { mode: want.mode });
      mdStateCache.set(activePaneId() + ':' + want.path, { mode: want.mode });
    });
    split()?.openMarkdownWorkspace?.(cleanPath(path));
    if (plan.complementary) syncMdScroll();
    return true;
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
    bindTreeDrawer();
    bindDragDrop();
    declutterTopBar();
    bindMarkdownSelector();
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
    caches: { treeDomCache, listingDomCache, tabStateCache, mdStateCache },
    timings, _test: { LruCache, dragMode, mdPairPlan },
  };
})();
