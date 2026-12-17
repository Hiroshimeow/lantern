/* Lantern Explorer selection model and touch long-press controller. */
(() => {
  'use strict';

  function cleanPath(value) {
    return String(value || '').replace(/^\/+|\/+$/g, '');
  }

  function uniquePaths(paths) {
    const seen = new Set();
    const out = [];
    for (const value of paths || []) {
      const path = cleanPath(value);
      if (!path || seen.has(path)) continue;
      seen.add(path);
      out.push(path);
    }
    return out;
  }

  class SelectionModel {
    constructor(options = {}) {
      this.selected = new Set();
      this.anchor = '';
      this.cursor = '';
      this.active = '';
      this._listeners = new Set();
      if (typeof options.onChange === 'function') this._listeners.add(options.onChange);
    }

    get size() {
      return this.selected.size;
    }

    has(path) {
      return this.selected.has(cleanPath(path));
    }

    values() {
      return Array.from(this.selected);
    }

    snapshot() {
      return {
        selected: this.values(),
        anchor: this.anchor,
        cursor: this.cursor,
        active: this.active,
      };
    }

    subscribe(listener) {
      if (typeof listener !== 'function') return () => {};
      this._listeners.add(listener);
      return () => this._listeners.delete(listener);
    }

    _emit(reason = 'selection') {
      const snapshot = this.snapshot();
      for (const listener of this._listeners) {
        try { listener(snapshot, reason); } catch (_) {}
      }
      return snapshot;
    }

    _replaceSelected(paths) {
      this.selected.clear();
      for (const path of uniquePaths(paths)) this.selected.add(path);
    }

    replace(paths, options = {}) {
      const ordered = uniquePaths(paths);
      this._replaceSelected(ordered);
      const first = ordered[0] || '';
      const last = ordered[ordered.length - 1] || '';
      this.anchor = cleanPath(options.anchor) || first;
      this.cursor = cleanPath(options.cursor) || last || this.anchor;
      this.active = cleanPath(options.active) || this.cursor;
      if (!ordered.length) this.anchor = this.cursor = this.active = '';
      if (options.notify !== false) this._emit(options.reason || 'replace');
      return this.snapshot();
    }

    clear(options = {}) {
      const changed = this.selected.size > 0 || this.anchor || this.cursor || this.active;
      this.selected.clear();
      this.anchor = '';
      this.cursor = '';
      this.active = '';
      if (changed && options.notify !== false) this._emit(options.reason || 'clear');
      return changed;
    }

    selectOnly(path, options = {}) {
      const clean = cleanPath(path);
      if (!clean) return this.clear(options);
      this._replaceSelected([clean]);
      this.anchor = clean;
      this.cursor = clean;
      this.active = clean;
      if (options.notify !== false) this._emit(options.reason || 'select-only');
      return this.snapshot();
    }

    setActive(path, options = {}) {
      const clean = cleanPath(path);
      if (!clean) return false;
      this.active = clean;
      if (options.cursor !== false) this.cursor = clean;
      if (!this.anchor && options.anchor !== false) this.anchor = clean;
      if (options.notify !== false) this._emit(options.reason || 'active');
      return true;
    }

    _range(orderedPaths, startPath, endPath) {
      const ordered = uniquePaths(orderedPaths);
      const start = ordered.indexOf(cleanPath(startPath));
      const end = ordered.indexOf(cleanPath(endPath));
      if (start < 0 || end < 0) return [];
      const low = Math.min(start, end);
      const high = Math.max(start, end);
      return ordered.slice(low, high + 1);
    }

    toggle(path, options = {}) {
      const clean = cleanPath(path);
      if (!clean) return this.snapshot();
      const ordered = uniquePaths(options.orderedPaths || []);
      if (options.extendRange) {
        const anchor = this.anchor && ordered.includes(this.anchor)
          ? this.anchor
          : (this.cursor && ordered.includes(this.cursor) ? this.cursor : clean);
        const range = this._range(ordered, anchor, clean);
        if (range.length) {
          const paths = options.preserveExisting
            ? uniquePaths([...this.selected, ...range])
            : range;
          this._replaceSelected(
            ordered.length ? ordered.filter(item => paths.includes(item)) : paths,
          );
          this.anchor = anchor;
          this.cursor = clean;
          this.active = clean;
          if (options.notify !== false) this._emit(options.reason || 'range');
          return this.snapshot();
        }
      }

      if (this.selected.has(clean)) this.selected.delete(clean);
      else this.selected.add(clean);
      this.anchor = clean;
      this.cursor = clean;
      this.active = clean;
      if (!this.selected.size && options.keepCursor !== true) {
        this.anchor = this.cursor = this.active = '';
      }
      if (options.notify !== false) this._emit(options.reason || 'toggle');
      return this.snapshot();
    }

    selectVisible(paths, options = {}) {
      const visible = uniquePaths(paths);
      this._replaceSelected(visible);
      this.anchor = visible[0] || '';
      this.cursor = visible[visible.length - 1] || '';
      this.active = this.cursor;
      if (options.notify !== false) this._emit(options.reason || 'select-visible');
      return this.snapshot();
    }

    reconcile(visiblePaths, options = {}) {
      const visible = uniquePaths(visiblePaths);
      const visibleSet = new Set(visible);
      const retained = visible.filter(path => this.selected.has(path));
      const changed = retained.length !== this.selected.size
        || retained.some((path, index) => path !== this.values()[index]);
      this._replaceSelected(retained);
      if (!retained.length) {
        this.anchor = '';
        this.cursor = '';
        this.active = '';
      } else {
        if (!visibleSet.has(this.anchor) || !this.selected.has(this.anchor)) {
          this.anchor = retained[0];
        }
        if (!visibleSet.has(this.cursor)) this.cursor = this.anchor;
        if (!visibleSet.has(this.active)) this.active = this.cursor;
      }
      if ((changed || options.forceNotify) && options.notify !== false) {
        this._emit(options.reason || 'reconcile');
      }
      return changed;
    }

    moveCursor(orderedPaths, key, options = {}) {
      const ordered = uniquePaths(orderedPaths);
      if (!ordered.length) return '';
      const columns = Math.max(1, Number(options.columns) || 1);
      let index = ordered.indexOf(this.cursor);
      if (index < 0) index = ordered.indexOf(this.active);
      if (index < 0 && this.selected.size) {
        const selected = this.values();
        index = ordered.indexOf(selected[selected.length - 1]);
      }
      const hasCurrent = index >= 0;
      if (!hasCurrent) index = 0;

      let targetIndex = index;
      if (!hasCurrent) {
        targetIndex = key === 'End' ? ordered.length - 1 : 0;
      } else if (key === 'ArrowLeft') targetIndex -= 1;
      else if (key === 'ArrowRight') targetIndex += 1;
      else if (key === 'ArrowUp') targetIndex -= columns;
      else if (key === 'ArrowDown') targetIndex += columns;
      else if (key === 'Home') targetIndex = 0;
      else if (key === 'End') targetIndex = ordered.length - 1;
      else return '';
      targetIndex = Math.max(0, Math.min(ordered.length - 1, targetIndex));
      const target = ordered[targetIndex];

      if (options.moveOnly) {
        this.cursor = target;
        this.active = target;
        if (!this.anchor) this.anchor = target;
        if (options.notify !== false) this._emit(options.reason || 'cursor');
        return target;
      }

      if (options.extendRange) {
        const anchor = this.anchor && ordered.includes(this.anchor)
          ? this.anchor
          : (ordered[index] || target);
        const range = this._range(ordered, anchor, target);
        this._replaceSelected(range);
        this.anchor = anchor;
        this.cursor = target;
        this.active = target;
        if (options.notify !== false) this._emit(options.reason || 'keyboard-range');
        return target;
      }

      this.selectOnly(target, {
        notify: options.notify,
        reason: options.reason || 'keyboard-select',
      });
      return target;
    }
  }

  function createLongPressController(options = {}) {
    const holdMs = Math.max(1, Number(options.holdMs) || 550);
    const moveTolerance = Math.max(0, Number(options.moveTolerance) || 10);
    const onLongPress = typeof options.onLongPress === 'function'
      ? options.onLongPress
      : () => {};
    const onStateChange = typeof options.onStateChange === 'function'
      ? options.onStateChange
      : () => {};
    let pending = null;
    let timer = null;
    let suppressedClick = null;

    function clearPending(active = false) {
      if (timer) clearTimeout(timer);
      timer = null;
      if (pending) {
        try { onStateChange(pending.item, active); } catch (_) {}
      }
      pending = null;
    }

    function pointerDown(event, item) {
      const pointerType = String(event?.pointerType || '');
      const button = Number(event?.button ?? 0);
      const clean = cleanPath(item);
      if (!clean || !['touch', 'pen'].includes(pointerType) || button !== 0) return false;
      clearPending(false);
      pending = {
        item: clean,
        pointerId: event.pointerId,
        clientX: Number(event.clientX || 0),
        clientY: Number(event.clientY || 0),
      };
      try { onStateChange(clean, true); } catch (_) {}
      timer = setTimeout(() => {
        if (!pending) return;
        const fired = pending;
        suppressedClick = {
          item: fired.item,
          expiresAt: Date.now() + Math.max(900, holdMs),
        };
        timer = null;
        pending = null;
        try { onStateChange(fired.item, false); } catch (_) {}
        try {
          onLongPress(fired.item, {
            clientX: fired.clientX,
            clientY: fired.clientY,
            pointerId: fired.pointerId,
          });
        } catch (_) {}
      }, holdMs);
      return true;
    }

    function pointerMove(event) {
      if (!pending || event?.pointerId !== pending.pointerId) return false;
      const dx = Number(event.clientX || 0) - pending.clientX;
      const dy = Number(event.clientY || 0) - pending.clientY;
      if (Math.hypot(dx, dy) > moveTolerance) {
        clearPending(false);
        return false;
      }
      return true;
    }

    function pointerEnd(event) {
      if (!pending || event?.pointerId !== pending.pointerId) return false;
      clearPending(false);
      return true;
    }

    function cancel() {
      clearPending(false);
    }

    function consumeSuppressedClick(item = '') {
      const pendingClick = suppressedClick;
      suppressedClick = null;
      if (!pendingClick || pendingClick.expiresAt < Date.now()) return false;
      const clean = cleanPath(item);
      return !clean || clean === pendingClick.item;
    }

    return {
      pointerDown,
      pointerMove,
      pointerEnd,
      cancel,
      consumeSuppressedClick,
      get activeItem() { return pending?.item || ''; },
    };
  }

  window.LanternSelection = {
    SelectionModel,
    createModel: options => new SelectionModel(options),
    createLongPressController,
  };
})();