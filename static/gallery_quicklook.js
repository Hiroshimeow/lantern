(() => {
  'use strict';

  const TEXT_PREVIEW_LIMIT = 200000;
  const TEXT_RANGE = 'bytes=0-199999';
  const MEDIA_KINDS = new Set(['image', 'video', 'audio']);

  let current = null;
  let requestSequence = 0;
  let controller = null;
  let returnFocus = null;

  const byId = id => document.getElementById(id);
  const modal = () => byId('quickLookModal');
  const title = () => byId('quickLookTitle');
  const meta = () => byId('quickLookMeta');
  const body = () => byId('quickLookBody');
  const closeButton = () => byId('quickLookCloseBtn');
  const openButton = () => byId('quickLookOpenBtn');

  function normalize(item) {
    const raw = item && typeof item === 'object' ? item : {};
    const rel = String(raw.rel || raw.path || '').replace(/^\/+|\/+$/g, '');
    const kind = String(raw.kind || (raw.isDir ? 'folder' : 'file')).toLowerCase();
    const name = String(raw.name || rel.split('/').pop() || rel || 'Preview');
    return {
      rel,
      kind,
      name,
      url: String(raw.url || ''),
      canPreview: Boolean(raw.canPreview ?? raw.can_preview ?? raw.preview),
    };
  }

  function encodedPath(rel) {
    return String(rel || '')
      .split('/')
      .filter(Boolean)
      .map(part => encodeURIComponent(part))
      .join('/');
  }

  function fileUrl(rel) {
    const media = window.LanternMedia;
    if (media && typeof media.fileUrl === 'function') return media.fileUrl(rel);
    return '/' + encodedPath(rel);
  }

  function pluginPreviewUrl(rel) {
    const media = window.LanternMedia;
    if (media && typeof media.previewUrl === 'function') return media.previewUrl(rel);
    return '/api/plugin/preview?p=' + encodeURIComponent(String(rel || ''));
  }

  function canOpen(item) {
    const normalized = normalize(item);
    if (!normalized.rel || normalized.kind === 'folder') return false;
    return MEDIA_KINDS.has(normalized.kind)
      || normalized.kind === 'text'
      || normalized.kind === 'pdf'
      || normalized.canPreview;
  }

  function replaceBody(node) {
    const target = body();
    if (!target) return;
    if (typeof target.replaceChildren === 'function') target.replaceChildren(node);
    else {
      target.textContent = '';
      if (node) target.appendChild(node);
    }
  }

  function setOpenLink(url) {
    const link = openButton();
    if (!link) return;
    link.href = url || '#';
    link.setAttribute?.('target', '_blank');
    link.setAttribute?.('rel', 'noopener');
  }

  function showModal(item, openUrl) {
    const dialog = modal();
    if (!dialog) return false;
    current = item;
    const active = document.activeElement;
    returnFocus = active && typeof active.focus === 'function' ? active : null;
    const heading = title();
    if (heading) heading.textContent = item.name;
    const details = meta();
    if (details) details.textContent = 'Quick Look';
    setOpenLink(openUrl);
    dialog.classList.add('show');
    dialog.setAttribute?.('aria-hidden', 'false');
    document.body?.classList?.add?.('quick-look-open');
    closeButton()?.focus?.();
    return true;
  }

  function renderState(message, className = 'quick-look-state') {
    const node = document.createElement('div');
    node.className = className;
    node.textContent = message;
    replaceBody(node);
    return node;
  }

  function renderFrame(url, label) {
    const frame = document.createElement('iframe');
    frame.className = 'quick-look-frame';
    frame.src = url;
    frame.setAttribute?.('title', label || 'File preview');
    frame.setAttribute?.('loading', 'eager');
    replaceBody(frame);
    return frame;
  }

  function textWasTruncated(response, text) {
    const contentRange = response?.headers?.get?.('content-range') || '';
    const match = /\/(\d+)\s*$/.exec(contentRange);
    if (match && Number(match[1]) > TEXT_PREVIEW_LIMIT) return true;
    return String(text || '').length >= TEXT_PREVIEW_LIMIT;
  }

  async function renderText(item, rawUrl, sequence) {
    controller?.abort?.();
    controller = new AbortController();
    renderState('Loading text preview...');
    try {
      const response = await fetch(rawUrl, {
        headers: { Range: 'bytes=0-199999' },
        signal: controller.signal,
        cache: 'no-store',
      });
      if (!response.ok && response.status !== 206) {
        throw new Error(`Preview request failed (${response.status})`);
      }
      const text = await response.text();
      if (sequence !== requestSequence || current?.rel !== item.rel) return false;
      const pre = document.createElement('pre');
      pre.className = 'quick-look-text';
      pre.textContent = text;
      replaceBody(pre);
      const details = meta();
      if (details) {
        details.textContent = textWasTruncated(response, text)
          ? 'Text preview ? first 200 KB shown ? truncated'
          : 'Text preview';
      }
      return true;
    } catch (error) {
      if (error?.name === 'AbortError') return false;
      if (sequence !== requestSequence) return false;
      renderState(`Preview unavailable: ${error?.message || error}`, 'quick-look-state error');
      const details = meta();
      if (details) details.textContent = 'Preview error';
      return false;
    }
  }

  async function open(item) {
    const normalized = normalize(item);
    if (!canOpen(normalized)) return false;

    if (MEDIA_KINDS.has(normalized.kind)) {
      const url = normalized.url || fileUrl(normalized.rel);
      if (window.LanternMedia && typeof window.LanternMedia.openPreview === 'function') {
        window.LanternMedia.openPreview(normalized.kind, url, normalized.name, normalized.rel);
        return true;
      }
      return false;
    }

    requestSequence += 1;
    const sequence = requestSequence;
    controller?.abort?.();
    controller = null;
    const rawUrl = normalized.url || fileUrl(normalized.rel);
    if (!showModal(normalized, rawUrl)) return false;

    if (normalized.kind === 'pdf') {
      const details = meta();
      if (details) details.textContent = 'PDF preview';
      renderFrame(rawUrl, `PDF preview: ${normalized.name}`);
      return true;
    }
    if (normalized.kind === 'text') {
      const markdown = /\.(?:md|markdown)$/i.test(normalized.rel);
      if (markdown && normalized.canPreview) {
        const details = meta();
        if (details) details.textContent = 'Markdown preview';
        renderFrame(pluginPreviewUrl(normalized.rel), `Preview: ${normalized.name}`);
        return true;
      }
      await renderText(normalized, rawUrl, sequence);
      return true;
    }
    if (normalized.canPreview) {
      const details = meta();
      if (details) details.textContent = 'Document preview';
      renderFrame(pluginPreviewUrl(normalized.rel), `Preview: ${normalized.name}`);
      return true;
    }
    close(false);
    return false;
  }

  function close(restoreFocus = true) {
    requestSequence += 1;
    controller?.abort?.();
    controller = null;
    const dialog = modal();
    const wasOpen = Boolean(dialog?.classList?.contains?.('show'));
    dialog?.classList?.remove?.('show');
    dialog?.setAttribute?.('aria-hidden', 'true');
    document.body?.classList?.remove?.('quick-look-open');
    const target = body();
    if (target && typeof target.replaceChildren === 'function') target.replaceChildren();
    current = null;
    const focusTarget = returnFocus;
    returnFocus = null;
    if (restoreFocus) {
      try { focusTarget?.focus?.(); } catch (_) {}
    }
    return wasOpen;
  }

  function isOpen() {
    return Boolean(modal()?.classList?.contains?.('show'));
  }

  function handleKeydown(event) {
    if (!isOpen()) return false;
    if (event.key === 'Escape' || event.key === ' ' || event.code === 'Space') {
      event.preventDefault?.();
      event.stopPropagation?.();
      close(true);
      return true;
    }
    return false;
  }

  closeButton()?.addEventListener?.('click', () => close(true));
  modal()?.addEventListener?.('click', event => {
    if (event.target === modal()) close(true);
  });

  window.LanternQuickLook = {
    canOpen,
    open,
    close,
    isOpen,
    handleKeydown,
    snapshot: () => ({ open: isOpen(), current: current ? { ...current } : null }),
  };
})();
