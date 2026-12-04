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
  });
})();