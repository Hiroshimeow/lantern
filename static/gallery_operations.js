/* Lantern File Manager - persistent operation center */
(() => {
  'use strict';

  const TERMINAL_STATES = new Set(['completed', 'failed', 'cancelled', 'interrupted']);
  const ACTIVE_STATES = new Set(['queued', 'running', 'paused', 'waiting_conflict']);
  const POLL_INITIAL_MS = 700;
  const POLL_MAX_MS = 10000;
  const SUBMIT_ENDPOINTS = Object.freeze({
    copy: '/api/operations/copy',
    move: '/api/operations/move',
  });
  const ACTION_ENDPOINTS = Object.freeze({
    pause: '/api/operations/pause',
    resume: '/api/operations/resume',
    cancel: '/api/operations/cancel',
    retry: '/api/operations/retry',
    resolve: '/api/operations/resolve',
  });

  const model = {
    initialized: false,
    autoRefresh: true,
    operations: new Map(),
    stale: false,
    error: '',
    requestSequence: 0,
    timer: 0,
    pollDelay: POLL_INITIAL_MS,
    abortController: null,
    listeners: [],
    terminalVersions: new Map(),
    seeded: false,
    cleared: new Set(),
  };
  const CLEARED_KEY = 'lantern:operations-cleared:v1';
  try { JSON.parse(localStorage.getItem(CLEARED_KEY) || '[]').forEach(id => model.cleared.add(String(id))); } catch (_) {}
  // A quick copy or move finishes before anyone needs the panel; it opens by itself
  // only for a decision, a failure, or work that is still running after this long.
  const ATTENTION_DELAY_MS = 1000;

  const byId = id => document.getElementById(id);
  const panel = () => byId('operationsPanel');
  const list = () => byId('operationsList');

  function escapeHtml(value) {
    return String(value ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function normalizeOperation(value) {
    const operation = value && typeof value === 'object' ? value : {};
    const command = operation.command && typeof operation.command === 'object'
      ? operation.command
      : {};
    const progress = operation.progress && typeof operation.progress === 'object'
      ? operation.progress
      : {};
    return {
      id: String(operation.id || ''),
      sequence: Number(operation.sequence || 0),
      command: {
        kind: String(command.kind || ''),
        sources: Array.isArray(command.sources) ? command.sources.map(String) : [],
        destination: String(command.destination || ''),
        conflict: String(command.conflict || 'ask'),
        options: command.options && typeof command.options === 'object' ? { ...command.options } : {},
      },
      state: String(operation.state || 'queued'),
      progress: {
        itemsTotal: Math.max(0, Number(progress.itemsTotal || 0)),
        itemsDone: Math.max(0, Number(progress.itemsDone || 0)),
        bytesTotal: Math.max(0, Number(progress.bytesTotal || 0)),
        bytesDone: Math.max(0, Number(progress.bytesDone || 0)),
        currentItem: String(progress.currentItem || ''),
      },
      result: operation.result && typeof operation.result === 'object' ? { ...operation.result } : {},
      conflict: operation.conflict && typeof operation.conflict === 'object' ? { ...operation.conflict } : {},
      error: String(operation.error || ''),
      retryCount: Math.max(0, Number(operation.retryCount || 0)),
      createdAt: Number(operation.createdAt || 0),
      updatedAt: Number(operation.updatedAt || 0),
      startedAt: operation.startedAt == null ? null : Number(operation.startedAt),
      finishedAt: operation.finishedAt == null ? null : Number(operation.finishedAt),
    };
  }

  // Decisions first, then newest. Finished operations the user cleared stay out of view.
  function sortedOperations() {
    const rank = operation => (operation.state === 'waiting_conflict' ? 0 : 1);
    return Array.from(model.operations.values())
      .filter(operation => !model.cleared.has(operation.id) || !TERMINAL_STATES.has(operation.state))
      .sort((a, b) => {
        if (rank(a) !== rank(b)) return rank(a) - rank(b);
        if (a.sequence !== b.sequence) return b.sequence - a.sequence;
        return b.updatedAt - a.updatedAt;
      });
  }

  function clearFinished() {
    for (const operation of model.operations.values()) {
      if (TERMINAL_STATES.has(operation.state)) model.cleared.add(operation.id);
    }
    try { localStorage.setItem(CLEARED_KEY, JSON.stringify(Array.from(model.cleared).slice(-300))); } catch (_) {}
    render();
  }

  function isPanelOpen() {
    const el = panel();
    return Boolean(el && !el.classList.contains('hidden'));
  }

  function hasActiveOperations() {
    return sortedOperations().some(operation => ACTIVE_STATES.has(operation.state));
  }

  function formatBytes(value) {
    const bytes = Math.max(0, Number(value || 0));
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
    return `${(bytes / (1024 * 1024 * 1024)).toFixed(1)} GB`;
  }

  function progressPercent(operation) {
    const progress = operation.progress;
    if (progress.bytesTotal > 0) {
      return Math.max(0, Math.min(100, Math.round(progress.bytesDone * 100 / progress.bytesTotal)));
    }
    if (progress.itemsTotal > 0) {
      return Math.max(0, Math.min(100, Math.round(progress.itemsDone * 100 / progress.itemsTotal)));
    }
    return TERMINAL_STATES.has(operation.state) && operation.state === 'completed' ? 100 : 0;
  }

  function stateLabel(state) {
    const labels = {
      queued: 'Queued',
      running: 'Running',
      paused: 'Paused',
      waiting_conflict: 'Needs a decision',
      completed: 'Completed',
      failed: 'Failed',
      cancelled: 'Cancelled',
      interrupted: 'Interrupted',
    };
    return labels[state] || state || 'Unknown';
  }

  const baseName = path => String(path || '').replace(/\/+$/, '').split('/').pop() || '/';
  const parentOf = path => String(path || '').replace(/^\/+|\/+$/g, '').split('/').slice(0, -1).join('/');
  // The root is "/", never "//".
  const folderLabel = path => '/' + String(path || '').replace(/^\/+|\/+$/g, '');

  function operationTitle(operation) {
    const kind = operation.command.kind === 'move' ? 'Move' : 'Copy';
    const sources = operation.command.sources;
    return sources.length === 1 ? `${kind} ${baseName(sources[0])}` : `${kind} ${sources.length} items`;
  }

  function operationFrom(operation) {
    const parents = new Set(operation.command.sources.map(parentOf));
    return parents.size === 1 ? folderLabel(Array.from(parents)[0]) : `${parents.size} folders`;
  }

  function finishedTime(operation) {
    const stamp = operation.finishedAt || operation.updatedAt;
    if (!stamp) return '';
    return new Date(stamp * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  }

  function renderActions(operation) {
    const id = escapeHtml(operation.id);
    const button = (action, label, extra = '') => (
      `<button type="button" class="btn small ${extra}" data-operation-action="${action}" data-operation-id="${id}">${label}</button>`
    );
    if (operation.state === 'waiting_conflict') {
      return [
        `<button type="button" class="btn small danger" data-operation-decision="overwrite" data-operation-id="${id}">Replace</button>`,
        `<button type="button" class="btn small" data-operation-decision="rename" data-operation-id="${id}">Keep both</button>`,
        `<button type="button" class="btn small ghost" data-operation-decision="skip" data-operation-id="${id}">Skip</button>`,
        button('cancel', 'Cancel', 'ghost'),
      ].join('');
    }
    if (operation.state === 'running') {
      return button('pause', 'Pause') + button('cancel', 'Cancel', 'ghost');
    }
    if (operation.state === 'paused') {
      return button('resume', 'Resume', 'primary') + button('cancel', 'Cancel', 'ghost');
    }
    if (operation.state === 'queued') {
      return button('cancel', 'Cancel', 'ghost');
    }
    if (['failed', 'cancelled', 'interrupted'].includes(operation.state)) {
      return button('retry', 'Retry', 'primary');
    }
    return '';
  }

  function renderOperation(operation) {
    const percent = progressPercent(operation);
    const progress = operation.progress;
    const current = progress.currentItem
      ? `<div class="operation-current" title="${escapeHtml(progress.currentItem)}">${escapeHtml(progress.currentItem)}</div>`
      : '';
    const conflict = operation.state === 'waiting_conflict'
      ? `<div class="operation-conflict">\u201c${escapeHtml(baseName(operation.conflict.target || ''))}\u201d already exists in ${escapeHtml(folderLabel(parentOf(operation.conflict.target || '')))}</div>`
      : '';
    const done = TERMINAL_STATES.has(operation.state) ? ` ${escapeHtml(finishedTime(operation))}` : '';
    const names = operation.command.sources.map(baseName).join(', ');
    const error = operation.error
      ? `<div class="operation-error">${escapeHtml(operation.error)}</div>`
      : '';
    const bytes = progress.bytesTotal > 0
      ? `${formatBytes(progress.bytesDone)} / ${formatBytes(progress.bytesTotal)}`
      : `${progress.itemsDone} / ${progress.itemsTotal || operation.command.sources.length} items`;
    return `<article class="operation-row state-${escapeHtml(operation.state)}" data-operation-id="${escapeHtml(operation.id)}">
      <div class="operation-row-head">
        <div class="operation-title" title="${escapeHtml(names)}">${escapeHtml(operationTitle(operation))}</div>
        <span class="operation-state">${escapeHtml(stateLabel(operation.state))}${done}</span>
      </div>
      <div class="operation-route"><span>From: ${escapeHtml(operationFrom(operation))}</span><span>To: ${escapeHtml(folderLabel(operation.command.destination))}</span></div>
      ${current}${conflict}${error}
      <div class="operation-progress" role="progressbar" aria-label="Operation progress" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${percent}">
        <span style="width:${percent}%"></span>
      </div>
      <div class="operation-meta"><span>${percent}%</span><span>${escapeHtml(bytes)}</span></div>
      <div class="operation-actions">${renderActions(operation)}</div>
    </article>`;
  }

  function render() {
    const operations = sortedOperations();
    const listEl = list();
    const emptyEl = byId('operationsEmpty');
    const statusEl = byId('operationsStatus');
    const badge = byId('operationsBadge');
    const button = byId('operationsBtn');
    const activeCount = operations.filter(operation => ACTIVE_STATES.has(operation.state)).length;

    if (listEl) listEl.innerHTML = operations.map(renderOperation).join('');
    if (emptyEl) emptyEl.classList.toggle('hidden', operations.length > 0);
    byId('operationsClearBtn')?.classList.toggle('hidden', !operations.some(operation => TERMINAL_STATES.has(operation.state)));
    if (badge) {
      badge.textContent = String(activeCount);
      badge.classList.toggle('hidden', activeCount === 0);
    }
    if (button) {
      button.classList.toggle('active', activeCount > 0);
      button.setAttribute('aria-label', activeCount > 0 ? `Operations, ${activeCount} active` : 'Operations');
    }
    if (statusEl) {
      if (model.stale) {
        statusEl.textContent = `Stale - ${model.error || 'connection unavailable'}`;
        statusEl.classList.add('stale');
      } else {
        statusEl.textContent = activeCount > 0
          ? `${activeCount} active operation${activeCount === 1 ? '' : 's'}`
          : `${operations.length} recent operation${operations.length === 1 ? '' : 's'}`;
        statusEl.classList.remove('stale');
      }
    }
    const panelEl = panel();
    if (panelEl) panelEl.classList.toggle('stale', model.stale);
  }

  function dispatch(type, operation) {
    try {
      window.dispatchEvent(new CustomEvent(type, { detail: { operation } }));
    } catch (_) {}
  }

  // `silent` records what the server already finished before this page loaded,
  // so a reload does not replay old completions (Undo toast, list refreshes).
  function notifyTerminal(operation, previous, silent = false) {
    if (!TERMINAL_STATES.has(operation.state)) return;
    const version = `${operation.state}:${operation.updatedAt}:${operation.finishedAt || ''}`;
    if (model.terminalVersions.get(operation.id) === version) return;
    model.terminalVersions.set(operation.id, version);
    if (silent && !previous) return;
    dispatch('lantern:operation-terminal', operation);
    if (['failed', 'interrupted'].includes(operation.state)) needAttention();
    if (operation.state === 'completed') {
      dispatch('lantern:operation-completed', operation);
    } else if (!previous || previous.state !== operation.state) {
      dispatch('lantern:operation-failed', operation);
    }
  }

  function upsert(operationValue, silent = false) {
    const operation = normalizeOperation(operationValue);
    if (!operation.id) return null;
    const previous = model.operations.get(operation.id) || null;
    if (!previous || operation.updatedAt >= previous.updatedAt || operation.state !== previous.state) {
      model.operations.set(operation.id, operation);
      if (operation.state === 'waiting_conflict' && !silent && previous?.state !== operation.state) needAttention();
      notifyTerminal(operation, previous, silent);
    }
    return model.operations.get(operation.id);
  }

  async function readJson(response) {
    const body = await response.json().catch(() => ({}));
    if (!response.ok || body.error) {
      const error = new Error(body.error || `HTTP ${response.status}`);
      error.status = response.status;
      throw error;
    }
    return body;
  }

  async function request(url, options = {}) {
    const response = await fetch(url, options);
    return readJson(response);
  }

  function clearPollTimer() {
    if (model.timer) {
      window.clearTimeout(model.timer);
      model.timer = 0;
    }
  }

  function schedulePoll(delay = model.pollDelay) {
    clearPollTimer();
    if (!model.initialized || !model.autoRefresh || document.hidden) return;
    if (!hasActiveOperations() && !isPanelOpen()) return;
    model.timer = window.setTimeout(() => {
      model.timer = 0;
      refresh({ throwOnError: false }).catch(() => {});
    }, Math.max(250, Number(delay || POLL_INITIAL_MS)));
  }

  async function refresh(options = {}) {
    const sequence = ++model.requestSequence;
    if (model.abortController) {
      try { model.abortController.abort(); } catch (_) {}
    }
    const controller = new AbortController();
    model.abortController = controller;
    try {
      const body = await request('/api/operations?limit=100', {
        cache: 'no-store',
        signal: controller.signal,
      });
      if (sequence !== model.requestSequence) return snapshot();
      const operations = Array.isArray(body.operations) ? body.operations : [];
      const silent = !model.seeded;
      model.seeded = true;
      operations.forEach(operation => upsert(operation, silent));
      model.stale = false;
      model.error = '';
      model.pollDelay = POLL_INITIAL_MS;
      render();
      schedulePoll(hasActiveOperations() ? POLL_INITIAL_MS : 2500);
      return snapshot();
    } catch (error) {
      if (error && error.name === 'AbortError') return snapshot();
      if (sequence !== model.requestSequence) return snapshot();
      model.stale = true;
      model.error = String(error?.message || error || 'operation polling failed');
      model.pollDelay = Math.min(POLL_MAX_MS, Math.max(POLL_INITIAL_MS, model.pollDelay * 2));
      render();
      schedulePoll(model.pollDelay);
      if (options.throwOnError !== false) throw error;
      return snapshot();
    } finally {
      if (model.abortController === controller) model.abortController = null;
    }
  }

  function needAttention() {
    if (!isPanelOpen()) open();
  }

  function open() {
    const panelEl = panel();
    const backdrop = byId('operationsBackdrop');
    if (panelEl) panelEl.classList.remove('hidden');
    if (backdrop) backdrop.classList.remove('hidden');
    byId('operationsBtn')?.setAttribute('aria-expanded', 'true');
    document.body?.classList?.add('operations-open');
    render();
    void refresh({ throwOnError: false });
    window.setTimeout(() => byId('operationsCloseBtn')?.focus?.(), 0);
  }

  function close(options = {}) {
    const panelEl = panel();
    const backdrop = byId('operationsBackdrop');
    if (panelEl) panelEl.classList.add('hidden');
    if (backdrop) backdrop.classList.add('hidden');
    byId('operationsBtn')?.setAttribute('aria-expanded', 'false');
    document.body?.classList?.remove('operations-open');
    if (options.restoreFocus !== false) byId('operationsBtn')?.focus?.();
    schedulePoll();
  }

  function toggle() {
    if (isPanelOpen()) close(); else open();
  }

  async function submit(kind, sources, destination, conflict = 'ask', options = {}) {
    const normalizedKind = String(kind || '').toLowerCase();
    if (!['copy', 'move'].includes(normalizedKind)) {
      throw new Error(`Unsupported operation kind: ${kind}`);
    }
    if (conflict && typeof conflict === 'object') {
      options = conflict;
      conflict = options.conflict || 'ask';
    }
    const paths = Array.isArray(sources) ? sources.map(String).filter(Boolean) : [];
    if (!paths.length) throw new Error('Select at least one item');
    const body = await request(SUBMIT_ENDPOINTS[normalizedKind], {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        paths,
        dest: String(destination || '').replace(/^\/+|\/+$/g, ''),
        conflict: String(conflict || 'ask'),
      }),
    });
    const operation = upsert(body.operation);
    model.stale = false;
    model.error = '';
    render();
    // Not opened here: see ATTENTION_DELAY_MS.
    if (options.open !== false && operation) {
      window.setTimeout(() => {
        const current = model.operations.get(operation.id);
        if (current && ACTIVE_STATES.has(current.state)) needAttention();
      }, ATTENTION_DELAY_MS);
    }
    schedulePoll(250);
    dispatch('lantern:operation-submitted', operation);
    return operation;
  }

  async function act(operationId, action, extra = {}) {
    const id = String(operationId || '');
    if (!id) throw new Error('Operation id is required');
    const endpoint = ACTION_ENDPOINTS[action];
    if (!endpoint) throw new Error(`Unsupported operation action: ${action}`);
    const body = await request(endpoint, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id, ...extra }),
    });
    const operation = upsert(body.operation);
    model.stale = false;
    model.error = '';
    render();
    schedulePoll(250);
    return operation;
  }

  function pause(id) { return act(id, 'pause'); }
  function resume(id) { return act(id, 'resume'); }
  function cancel(id) { return act(id, 'cancel'); }
  function retry(id) { return act(id, 'retry'); }
  function resolveConflict(id, decision) {
    const normalized = decision === 'keep-both' ? 'rename' : String(decision || '');
    return act(id, 'resolve', { decision: normalized });
  }

  async function waitForTerminal(operationId, options = {}) {
    const id = String(operationId || '');
    const timeoutMs = Math.max(100, Number(options.timeoutMs || 30000));
    const intervalMs = Math.max(100, Number(options.intervalMs || 250));
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const current = model.operations.get(id);
      if (current && TERMINAL_STATES.has(current.state)) return current;
      const body = await request(`/api/operations?id=${encodeURIComponent(id)}`, { cache: 'no-store' });
      const operation = upsert(body.operation);
      render();
      if (operation && TERMINAL_STATES.has(operation.state)) return operation;
      await new Promise(resolve => window.setTimeout(resolve, intervalMs));
    }
    throw new Error(`Operation ${id} did not finish within ${timeoutMs}ms`);
  }

  function snapshot() {
    return {
      operations: sortedOperations().map(operation => ({ ...operation })),
      stale: model.stale,
      error: model.error,
      requestSequence: model.requestSequence,
      panelOpen: isPanelOpen(),
    };
  }

  function onListClick(event) {
    const target = event.target?.closest?.('[data-operation-action], [data-operation-decision]');
    if (!target) return;
    event.preventDefault?.();
    const id = target.dataset.operationId || '';
    target.disabled = true;
    const promise = target.dataset.operationDecision
      ? resolveConflict(id, target.dataset.operationDecision)
      : act(id, target.dataset.operationAction);
    promise.catch(error => {
      model.stale = true;
      model.error = String(error?.message || error);
      render();
    }).finally(() => { target.disabled = false; });
  }

  function addListener(target, name, handler) {
    if (!target?.addEventListener) return;
    target.addEventListener(name, handler);
    model.listeners.push([target, name, handler]);
  }

  function initialize(options = {}) {
    if (model.initialized) return api;
    model.initialized = true;
    model.autoRefresh = options.autoRefresh !== false;
    addListener(byId('operationsBtn'), 'click', toggle);
    addListener(byId('operationsCloseBtn'), 'click', () => close());
    addListener(byId('operationsBackdrop'), 'click', () => close());
    addListener(byId('operationsRefreshBtn'), 'click', () => refresh({ throwOnError: false }));
    addListener(byId('operationsClearBtn'), 'click', clearFinished);
    addListener(list(), 'click', onListClick);
    addListener(document, 'visibilitychange', () => {
      if (!document.hidden) void refresh({ throwOnError: false });
      else clearPollTimer();
    });
    addListener(window, 'online', () => void refresh({ throwOnError: false }));
    addListener(window, 'keydown', event => {
      if (event.key === 'Escape' && isPanelOpen()) {
        event.preventDefault?.();
        close();
      }
    });
    render();
    if (model.autoRefresh) void refresh({ throwOnError: false });
    return api;
  }

  function destroy() {
    clearPollTimer();
    if (model.abortController) {
      try { model.abortController.abort(); } catch (_) {}
      model.abortController = null;
    }
    model.listeners.forEach(([target, name, handler]) => {
      try { target.removeEventListener?.(name, handler); } catch (_) {}
    });
    model.listeners = [];
    model.initialized = false;
  }

  const api = {
    initialize,
    init: initialize,
    destroy,
    refresh,
    submit,
    pause,
    resume,
    cancel,
    retry,
    resolveConflict,
    waitForTerminal,
    open,
    close,
    toggle,
    snapshot,
  };
  window.LanternOperations = api;
})();
