(() => {
  'use strict';

  const MIME = 'application/x-lantern-paths';
  const PAYLOAD_VERSION = 1;
  let activeEntries = [];

  function normalizePath(value, { allowRoot = false } = {}) {
    const raw = String(value ?? '').replace(/\\/g, '/').replace(/^\/+|\/+$/g, '');
    if (!raw) {
      if (allowRoot) return '';
      throw new Error('logical path is required');
    }
    const parts = raw.split('/');
    if (parts.some(part => !part || part === '.' || part === '..' || part.includes('\0'))) {
      throw new Error('logical path contains an invalid component');
    }
    return parts.join('/');
  }

  function normalizeEntry(value) {
    const source = typeof value === 'string' ? { path: value } : value;
    if (!source || typeof source !== 'object') return null;
    const path = normalizePath(source.path);
    const isDir = Object.prototype.hasOwnProperty.call(source, 'isDir')
      ? Boolean(source.isDir)
      : null;
    return { path, isDir };
  }

  function normalizeEntries(values) {
    const result = [];
    const byPath = new Map();
    for (const value of Array.isArray(values) ? values : []) {
      let entry;
      try {
        entry = normalizeEntry(value);
      } catch (_) {
        continue;
      }
      if (!entry) continue;
      const existing = byPath.get(entry.path);
      if (existing) {
        if (existing.isDir === null && entry.isDir !== null) existing.isDir = entry.isDir;
        continue;
      }
      byPath.set(entry.path, entry);
      result.push(entry);
    }
    return result;
  }

  function cloneEntries(entries) {
    return entries.map(entry => ({ path: entry.path, isDir: entry.isDir }));
  }

  function encodePayload(entries) {
    return JSON.stringify({
      version: PAYLOAD_VERSION,
      paths: normalizeEntries(entries),
    });
  }

  function decodePayload(raw) {
    if (!raw) return [];
    const parsed = JSON.parse(String(raw));
    const values = Array.isArray(parsed)
      ? parsed
      : (parsed && Array.isArray(parsed.paths) ? parsed.paths : []);
    return normalizeEntries(values);
  }

  function requestedMode(event) {
    return event && (event.ctrlKey || event.metaKey || event.altKey) ? 'copy' : 'move';
  }

  function parentPath(path) {
    const index = path.lastIndexOf('/');
    return index < 0 ? '' : path.slice(0, index);
  }

  function prepareTransfer(entries, destination, mode = 'move') {
    const normalizedMode = mode === 'copy' ? 'copy' : 'move';
    const destinationPath = normalizePath(destination, { allowRoot: true });
    const normalized = normalizeEntries(entries);
    const rejected = [];

    // A selected folder already contains selected descendants. Sending both
    // would duplicate work and can produce confusing conflict prompts.
    const roots = normalized.filter(entry => !normalized.some(other => (
      other !== entry
      && other.isDir !== false
      && entry.path.startsWith(other.path + '/')
    )));

    const accepted = [];
    for (const entry of roots) {
      let reason = '';
      if (entry.path === destinationPath) {
        reason = 'same-target';
      } else if (
        entry.isDir !== false
        && destinationPath.startsWith(entry.path + '/')
      ) {
        reason = 'self-nesting';
      } else if (
        normalizedMode === 'move'
        && parentPath(entry.path) === destinationPath
      ) {
        reason = 'same-parent';
      }
      if (reason) {
        rejected.push({ ...entry, reason });
      } else {
        accepted.push(entry);
      }
    }

    return {
      kind: 'internal',
      accepted: accepted.length > 0,
      mode: normalizedMode,
      destination: destinationPath,
      entries: cloneEntries(accepted),
      paths: accepted.map(entry => entry.path),
      rejected,
    };
  }

  function transferTypes(dataTransfer) {
    try {
      return Array.from(dataTransfer?.types || []).map(value => String(value));
    } catch (_) {
      return [];
    }
  }

  function hasType(dataTransfer, type) {
    return transferTypes(dataTransfer).some(value => value.toLowerCase() === type.toLowerCase());
  }

  function readInternalEntries(dataTransfer) {
    let raw = '';
    try {
      raw = dataTransfer?.getData?.(MIME) || '';
    } catch (_) {}
    if (raw) {
      try {
        return decodePayload(raw);
      } catch (_) {
        return [];
      }
    }
    return cloneEntries(activeEntries);
  }

  function beginDrag(event, entries) {
    const dataTransfer = event?.dataTransfer;
    const normalized = normalizeEntries(entries);
    if (!dataTransfer || !normalized.length || typeof dataTransfer.setData !== 'function') {
      return {
        kind: 'internal',
        accepted: false,
        mode: 'move',
        destination: '',
        entries: [],
        paths: [],
        rejected: [],
      };
    }
    const payload = encodePayload(normalized);
    dataTransfer.setData(MIME, payload);
    try {
      dataTransfer.setData('text/plain', normalized.map(entry => entry.path).join('\n'));
    } catch (_) {}
    try {
      dataTransfer.effectAllowed = 'copyMove';
    } catch (_) {}
    activeEntries = cloneEntries(normalized);
    return {
      kind: 'internal',
      accepted: true,
      mode: 'move',
      destination: '',
      entries: cloneEntries(normalized),
      paths: normalized.map(entry => entry.path),
      rejected: [],
    };
  }

  function endDrag() {
    activeEntries = [];
  }

  function inspectDrag(event, destination) {
    const dataTransfer = event?.dataTransfer;
    const internal = activeEntries.length > 0 || hasType(dataTransfer, MIME);
    if (internal) {
      const entries = readInternalEntries(dataTransfer);
      if (!entries.length) {
        return {
          kind: 'internal',
          accepted: true,
          mode: requestedMode(event),
          destination: normalizePath(destination, { allowRoot: true }),
          entries: [],
          paths: [],
          rejected: [],
        };
      }
      return prepareTransfer(entries, destination, requestedMode(event));
    }
    if (hasType(dataTransfer, 'Files')) {
      return {
        kind: 'files',
        accepted: true,
        mode: 'copy',
        destination: normalizePath(destination, { allowRoot: true }),
        entries: [],
        paths: [],
        rejected: [],
      };
    }
    return {
      kind: '',
      accepted: false,
      mode: 'move',
      destination: normalizePath(destination, { allowRoot: true }),
      entries: [],
      paths: [],
      rejected: [],
    };
  }

  function readDrop(event, destination) {
    const dataTransfer = event?.dataTransfer;
    if (activeEntries.length > 0 || hasType(dataTransfer, MIME)) {
      const entries = readInternalEntries(dataTransfer);
      if (!entries.length) {
        return {
          kind: 'internal',
          accepted: false,
          mode: requestedMode(event),
          destination: normalizePath(destination, { allowRoot: true }),
          entries: [],
          paths: [],
          rejected: [{ path: '', isDir: null, reason: 'missing-payload' }],
        };
      }
      return prepareTransfer(entries, destination, requestedMode(event));
    }
    if (hasType(dataTransfer, 'Files')) {
      return {
        kind: 'files',
        accepted: true,
        mode: 'copy',
        destination: normalizePath(destination, { allowRoot: true }),
        entries: [],
        paths: [],
        rejected: [],
      };
    }
    return {
      kind: '',
      accepted: false,
      mode: 'move',
      destination: normalizePath(destination, { allowRoot: true }),
      entries: [],
      paths: [],
      rejected: [],
    };
  }


  const suppressUndoOperationIds = new Set();
  let highlightedDropElement = null;
  let undoToastElement = null;
  let undoToastTimer = 0;

  function toast(message) {
    if (typeof window.toast === 'function') window.toast(message);
  }

  function rejectedMessage(drop) {
    const reason = drop?.rejected?.[0]?.reason || '';
    if (reason === 'self-nesting') return 'Cannot place a folder inside itself';
    if (reason === 'same-parent') return 'Items are already in this folder';
    if (reason === 'same-target') return 'Source and destination are the same';
    if (reason === 'missing-payload') return 'Drag payload is unavailable';
    return 'No transferable items';
  }

  function currentPrimaryPath() {
    try {
      const raw = String(window.location?.pathname || '/');
      return normalizePath(decodeURIComponent(raw), { allowRoot: true });
    } catch (_) {
      return '';
    }
  }

  function secondaryPath() {
    try {
      return normalizePath(
        window.LanternSplitPanes?.snapshot?.()?.secondary?.path || '',
        { allowRoot: true },
      );
    } catch (_) {
      return '';
    }
  }

  // Resolve a drop destination from any pane surface. Folder cards and tabs
  // win over the pane background so dropping on a folder inside pane B does
  // not silently target pane B's current folder instead.
  function destinationForElement(target) {
    if (!target || typeof target.closest !== 'function') return null;
    const splitFolder = target.closest('.split-item[data-isdir="1"][data-rel]');
    if (splitFolder) {
      return { element: splitFolder, path: splitFolder.dataset.rel || '', kind: 'folder' };
    }
    // A tab strip never receives a move: dropping there opens a new tab.
    const strip = target.closest('.explorer-tabs-bar');
    if (strip) return { element: strip, path: '', kind: 'open-tab' };
    const cardFolder = target.closest('.card[data-isdir="1"][data-rel]');
    if (cardFolder) {
      return { element: cardFolder, path: cardFolder.dataset.rel || '', kind: 'folder' };
    }
    const treeRow = target.closest('.tree-row[data-tree-rel]');
    if (treeRow) {
      return { element: treeRow, path: treeRow.dataset.treeRel || '', kind: 'tree' };
    }
    const secondaryGrid = target.closest('#splitPaneGrid, #splitPaneB');
    if (secondaryGrid) {
      return { element: secondaryGrid, path: secondaryPath(), kind: 'pane' };
    }
    const primaryGrid = target.closest('#grid');
    if (primaryGrid) {
      return { element: primaryGrid, path: currentPrimaryPath(), kind: 'pane' };
    }
    return null;
  }

  function setDropHighlight(element) {
    if (highlightedDropElement === element) return;
    if (highlightedDropElement) {
      highlightedDropElement.classList?.remove('drop-target', 'pane-drop-target');
    }
    highlightedDropElement = element || null;
    if (highlightedDropElement) {
      highlightedDropElement.classList?.add('drop-target', 'pane-drop-target');
    }
  }

  function clearDropHighlight() {
    setDropHighlight(null);
  }

  // The one move confirmation: touch drag, mouse drop, Move to... and Cut/Paste
  // all pass here, so a stray drag never moves files silently.
  async function confirmMove(paths, destination) {
    const names = (paths || []).map(p => String(p).split('/').filter(Boolean).pop() || String(p));
    const where = String(destination || '').replace(/^\/+|\/+$/g, '') || 'Root';
    return Boolean(await window.LanternDialog.confirm(
      `Move ${names.length} item${names.length === 1 ? '' : 's'} to ${where}?`,
      { ok: window.LanternI18n?.t?.('move', 'Move') || 'Move', items: names },
    ));
  }

  async function submitTransfer(drop) {
    const operations = window.LanternOperations;
    if (!operations || typeof operations.submit !== 'function') {
      toast('Drag & drop error: File operation service unavailable');
      return null;
    }
    if (drop.mode === 'move' && !await confirmMove(drop.paths, drop.destination)) return null;
    try {
      // Conflict policy stays "ask": the operations panel owns the
      // overwrite / rename / skip decision for every pane-to-pane drop.
      const operation = await operations.submit(
        drop.mode,
        drop.paths,
        drop.destination,
        'ask',
        { open: true },
      );
      toast(`${drop.mode === 'copy' ? 'Copy' : 'Move'}: ${drop.paths.length} item${drop.paths.length === 1 ? '' : 's'} queued`);
      return operation;
    } catch (error) {
      toast(`Drag & drop error: ${error?.message || error}`);
      return null;
    }
  }

  function listingCachePrefix(path) {
    const clean = normalizePath(path, { allowRoot: true });
    const encoded = clean
      ? '/' + encodeURIComponent(clean).replace(/%2F/g, '/') + '/'
      : '/';
    return `lanDrive:list:${encoded}:`;
  }

  // Purge only the affected listing caches (source parents, destination and
  // the moved folders themselves). Existing operation-completed listeners
  // refresh both panes; this keeps other tabs/folders from serving stale
  // listings without forcing extra fetches here.
  function purgeListingCaches(operation) {
    const command = operation?.command || {};
    const folders = new Set();
    const addFolder = value => {
      try { folders.add(normalizePath(value, { allowRoot: true })); } catch (_) {}
    };
    addFolder(command.destination || '');
    for (const source of command.sources || []) {
      try {
        const clean = normalizePath(source);
        addFolder(parentPath(clean));
        addFolder(clean);
      } catch (_) {}
    }
    for (const target of [...(operation?.result?.moved || []), ...(operation?.result?.copied || [])]) {
      try {
        const clean = normalizePath(target);
        addFolder(parentPath(clean));
        addFolder(clean);
      } catch (_) {}
    }
    if (!folders.size) return 0;
    const prefixes = [...folders].map(listingCachePrefix);
    let removed = 0;
    try {
      for (const key of Object.keys(window.sessionStorage || {})) {
        if (prefixes.some(prefix => key.startsWith(prefix))) {
          window.sessionStorage.removeItem(key);
          removed += 1;
        }
      }
    } catch (_) {}
    return removed;
  }

  // Pure undo planning from the durable operation result. Result targets are
  // in planned-source order (skipped sources excluded), so a conflict rename
  // still maps back to the correct original parent folder.
  function buildUndoPlan(operation) {
    const kind = operation?.command?.kind;
    if (!['copy', 'move'].includes(kind)) return { kind: '', actions: [], count: 0 };
    const skipped = new Set((operation.result?.skipped || []).map(String));
    const sources = (operation.command.sources || [])
      .map(String)
      .filter(source => source && !skipped.has(source));
    const targets = (kind === 'move'
      ? operation.result?.moved
      : operation.result?.copied) || [];
    const pairs = [];
    for (let index = 0; index < Math.min(sources.length, targets.length); index += 1) {
      try {
        pairs.push({
          source: normalizePath(sources[index]),
          target: normalizePath(targets[index]),
        });
      } catch (_) {}
    }
    if (!pairs.length) return { kind, actions: [], count: 0 };
    if (kind === 'copy') {
      return {
        kind,
        count: pairs.length,
        actions: [{ kind: 'delete', paths: pairs.map(pair => pair.target), destination: '' }],
      };
    }
    const groups = new Map();
    for (const pair of pairs) {
      const destination = parentPath(pair.source);
      if (!groups.has(destination)) groups.set(destination, []);
      groups.get(destination).push(pair.target);
    }
    return {
      kind,
      count: pairs.length,
      actions: [...groups.entries()].map(([destination, paths]) => ({
        kind: 'move',
        paths,
        destination,
      })),
    };
  }

  async function executeUndoPlan(plan) {
    for (const action of plan.actions) {
      if (action.kind === 'move') {
        const operation = await window.LanternOperations.submit(
          'move',
          action.paths,
          action.destination,
          'ask',
          { open: true },
        );
        if (operation?.id) suppressUndoOperationIds.add(String(operation.id));
      } else if (action.kind === 'delete') {
        const response = await window.fetch('/api/delete', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ paths: action.paths }),
        });
        const body = await response.json().catch(() => ({}));
        if (!response.ok || body.error) {
          throw new Error(body.error || `HTTP ${response.status}`);
        }
        // Reuse the existing completed-operation listeners so both panes,
        // the tree and folder caches refresh exactly once.
        window.dispatchEvent(new window.CustomEvent('lantern:operation-completed', {
          detail: {
            operation: {
              id: `undo-copy-${Date.now()}`,
              undo: true,
              command: { kind: 'copy', sources: [], destination: '' },
              result: { copied: [], skipped: [] },
            },
          },
        }));
      }
    }
  }

  function dismissUndoToast() {
    if (undoToastTimer) window.clearTimeout(undoToastTimer);
    undoToastTimer = 0;
    undoToastElement?.remove?.();
    undoToastElement = null;
  }

  function showUndoToast(operation, plan) {
    if (typeof document === 'undefined' || !document.body) return;
    dismissUndoToast();
    const element = document.createElement('div');
    element.setAttribute('role', 'status');
    element.style.cssText = [
      'position:fixed', 'left:50%', 'bottom:18px', 'transform:translateX(-50%)',
      'z-index:1400', 'display:flex', 'align-items:center', 'gap:12px',
      'max-width:min(92vw,520px)', 'padding:10px 12px', 'border-radius:12px',
      'background:rgba(15,23,36,.97)', 'color:#e5edf7',
      'border:1px solid rgba(125,180,255,.45)',
      'box-shadow:0 12px 32px rgba(0,0,0,.45)', 'font-size:14px',
    ].join(';');
    const label = document.createElement('span');
    label.textContent = `${plan.kind === 'copy' ? 'Copied' : 'Moved'} ${plan.count} item${plan.count === 1 ? '' : 's'}`;
    const undo = document.createElement('button');
    undo.type = 'button';
    undo.textContent = 'Undo';
    undo.style.cssText = 'min-height:36px;padding:6px 14px;border-radius:9px;border:0;background:#2f81f7;color:white;font-weight:700;cursor:pointer';
    const close = document.createElement('button');
    close.type = 'button';
    close.textContent = '×';
    close.setAttribute('aria-label', 'Dismiss');
    close.style.cssText = 'min-width:36px;min-height:36px;border:0;background:transparent;color:inherit;font-size:20px;cursor:pointer';
    close.addEventListener('click', dismissUndoToast);
    undo.addEventListener('click', async () => {
      undo.disabled = true;
      undo.textContent = 'Undoing…';
      try {
        await executeUndoPlan(plan);
        dismissUndoToast();
        toast('Undo queued');
      } catch (error) {
        undo.disabled = false;
        undo.textContent = 'Undo';
        toast(`Undo failed: ${error?.message || error}`);
      }
    });
    element.append(label, undo, close);
    document.body.appendChild(element);
    undoToastElement = element;
    undoToastTimer = window.setTimeout(dismissUndoToast, 12000);
  }

  function openDroppedInTabs(entries, strip) {
    if (!entries?.length) return;
    const pane = strip?.id === 'paneBTabStrip' ? 'B' : 'A';
    window.dispatchEvent(new CustomEvent('lantern:open-dropped', { detail: { entries, pane } }));
  }

  function installDelegatedDropTargets() {
    // Capture phase: claim folder-card (pane B) and tab drops before the
    // pane-grid handler can reinterpret them as the pane's current folder.
    const claim = event => {
      const destination = destinationForElement(event.target);
      if (!destination || !['folder', 'open-tab'].includes(destination.kind)) return null;
      if (destination.element.classList?.contains('card')) return null;
      return destination;
    };
    document.addEventListener('dragover', event => {
      const destination = claim(event);
      if (!destination) return;
      if (destination.kind === 'open-tab') {
        if (!activeEntries.length && !hasType(event.dataTransfer, MIME)) return;
        event.preventDefault();
        event.stopPropagation();
        if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy';
        destination.element.classList.add('drop-open-tab');
        return;
      }
      const preview = inspectDrag(event, destination.path);
      if (!preview?.kind) return;
      event.preventDefault();
      event.stopPropagation();
      if (event.dataTransfer) {
        event.dataTransfer.dropEffect = preview.accepted ? preview.mode : 'none';
      }
      setDropHighlight(preview.accepted ? destination.element : null);
    }, true);
    document.addEventListener('dragleave', event => {
      const destination = claim(event);
      if (!destination) return;
      if (!event.relatedTarget || !destination.element.contains(event.relatedTarget)) {
        destination.element.classList.remove('drop-open-tab');
        if (highlightedDropElement === destination.element) clearDropHighlight();
      }
    }, true);
    document.addEventListener('drop', event => {
      const destination = claim(event);
      if (!destination) return;
      if (destination.kind === 'open-tab') {
        destination.element.classList.remove('drop-open-tab');
        if (!activeEntries.length && !hasType(event.dataTransfer, MIME)) return;
        event.preventDefault();
        event.stopPropagation();
        openDroppedInTabs(readInternalEntries(event.dataTransfer), destination.element);
        return;
      }
      const drop = readDrop(event, destination.path);
      if (!drop?.kind) return;
      event.preventDefault();
      event.stopPropagation();
      clearDropHighlight();
      if (drop.kind === 'files') {
        void window.LanternUpload?.handleDropToTarget?.(event, destination.path);
      } else if (drop.accepted && drop.paths.length) {
        void submitTransfer(drop);
      } else {
        toast(`Drag & drop error: ${rejectedMessage(drop)}`);
      }
    }, true);
    document.addEventListener('dragend', () => {
      clearDropHighlight();
      document.querySelectorAll('.drop-open-tab').forEach(el => el.classList.remove('drop-open-tab'));
    }, true);
  }

  function installUndoListener() {
    window.addEventListener('lantern:operation-completed', event => {
      const operation = event?.detail?.operation;
      if (!operation || operation.undo) return;
      purgeListingCaches(operation);
      if (operation.id && suppressUndoOperationIds.has(String(operation.id))) {
        suppressUndoOperationIds.delete(String(operation.id));
        return;
      }
      const plan = buildUndoPlan(operation);
      if (plan.count > 0) showUndoToast(operation, plan);
    });
  }

  // Touch/pen fallback: HTML5 drag-and-drop does not fire for touch. A
  // long-press arms the drag (matching the existing selection gesture);
  // movement before arming cancels so normal scrolling is untouched.
  function installTouchDrag() {
    let pending = null;
    let suppressClickUntil = 0;

    const entriesFor = card => {
      const container = card.closest('#grid, #splitPaneGrid');
      const selected = container
        ? [...container.querySelectorAll('.selected[data-rel]')]
        : [];
      const cards = card.classList.contains('selected') && selected.length
        ? selected
        : [card];
      return cards.map(item => ({
        path: item.dataset.rel || '',
        isDir: item.dataset.isdir === '1',
      })).filter(entry => entry.path);
    };

    const cleanup = () => {
      if (!pending) return;
      window.clearTimeout(pending.timer);
      pending.ghost?.remove?.();
      pending.card?.classList?.remove('drag-source');
      clearDropHighlight();
      pending = null;
    };

    const updateGhost = () => {
      if (!pending?.armed || !pending.ghost) return;
      pending.frame = 0;
      pending.ghost.style.transform = `translate(${pending.x + 14}px, ${pending.y + 14}px)`;
      const under = document.elementFromPoint(pending.x, pending.y);
      const destination = destinationForElement(under);
      const count = `${pending.entries.length} item${pending.entries.length === 1 ? '' : 's'}`;
      pending.ghost.textContent = destination?.kind === 'open-tab'
        ? 'Open in new tab'
        : `${pending.copy ? 'Copy' : 'Move'} ${count}`;
      if (destination?.kind === 'open-tab') {
        pending.openTab = destination;
        pending.destination = null;
        pending.preview = null;
        setDropHighlight(destination.element);
        return;
      }
      pending.openTab = null;
      const preview = destination
        ? prepareTransfer(pending.entries, destination.path, pending.copy ? 'copy' : 'move')
        : null;
      pending.destination = preview?.accepted ? destination : null;
      pending.preview = preview;
      setDropHighlight(pending.destination?.element || null);
    };

    document.addEventListener('pointerdown', event => {
      if (!['touch', 'pen'].includes(String(event.pointerType || ''))) return;
      if (pending?.armed && event.pointerId !== pending.pointerId) {
        pending.copy = true;
        updateGhost();
        return;
      }
      if (pending) return;
      const card = event.target?.closest?.('.card[data-rel], .split-item[data-rel]');
      if (!card || event.target.closest('.check, .split-check, input, select, textarea')) return;
      const entries = entriesFor(card);
      if (!entries.length) return;
      pending = {
        pointerId: event.pointerId,
        card,
        entries,
        startX: event.clientX,
        startY: event.clientY,
        x: event.clientX,
        y: event.clientY,
        armed: false,
        copy: Boolean(event.ctrlKey || event.metaKey || event.altKey),
        destination: null,
        preview: null,
        ghost: null,
        frame: 0,
        timer: window.setTimeout(() => {
          if (!pending) return;
          pending.armed = true;
          pending.card.classList.add('drag-source');
          const ghost = document.createElement('div');
          ghost.style.cssText = [
            'position:fixed', 'left:0', 'top:0', 'z-index:1500',
            'pointer-events:none', 'padding:8px 12px', 'border-radius:999px',
            'background:rgba(15,23,36,.95)', 'color:#e5edf7',
            'border:1px solid rgba(125,180,255,.6)', 'font-size:13px',
            'font-weight:700', 'will-change:transform',
          ].join(';');
          document.body.appendChild(ghost);
          pending.ghost = ghost;
          try { navigator.vibrate?.(10); } catch (_) {}
          updateGhost();
        }, 600),
      };
    }, { passive: true });

    document.addEventListener('pointermove', event => {
      if (!pending || event.pointerId !== pending.pointerId) return;
      pending.x = event.clientX;
      pending.y = event.clientY;
      if (!pending.armed) {
        if (Math.hypot(event.clientX - pending.startX, event.clientY - pending.startY) > 10) {
          cleanup();
        }
        return;
      }
      event.preventDefault();
      if (!pending.frame) {
        pending.frame = window.requestAnimationFrame(updateGhost);
      }
    }, { passive: false });

    const finish = event => {
      if (!pending || event.pointerId !== pending.pointerId) return;
      const wasArmed = pending.armed;
      const preview = pending.preview;
      const destination = pending.destination;
      const openTab = pending.openTab;
      const entries = pending.entries;
      cleanup();
      if (!wasArmed) return;
      suppressClickUntil = Date.now() + 500;
      if (openTab) {
        openDroppedInTabs(entries, openTab.element);
      } else if (destination && preview?.accepted && preview.paths.length) {
        void submitTransfer(preview);
      } else if (preview?.rejected?.length) {
        toast(`Drag & drop error: ${rejectedMessage(preview)}`);
      }
    };
    document.addEventListener('pointerup', finish, { passive: true });
    document.addEventListener('pointercancel', event => {
      if (pending && event.pointerId === pending.pointerId) cleanup();
    }, { passive: true });
    document.addEventListener('click', event => {
      if (Date.now() < suppressClickUntil) {
        event.preventDefault();
        event.stopPropagation();
      }
    }, true);
  }

  function install() {
    if (typeof document === 'undefined' || typeof window.addEventListener !== 'function') {
      return false;
    }
    if (window.__lanternDragDropInstalled) return true;
    window.__lanternDragDropInstalled = true;
    installDelegatedDropTargets();
    installUndoListener();
    installTouchDrag();
    return true;
  }

  window.LanternDragDrop = Object.freeze({
    MIME,
    PAYLOAD_VERSION,
    normalizePath,
    normalizeEntries,
    encodePayload,
    decodePayload,
    requestedMode,
    prepareTransfer,
    beginDrag,
    endDrag,
    inspectDrag,
    readDrop,
    destinationForElement,
    buildUndoPlan,
    purgeListingCaches,
    submitTransfer,
    confirmMove,
    install,
  });
  install();
})();