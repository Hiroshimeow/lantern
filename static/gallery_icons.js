/* File-type icons and Windows-style listing helpers shared by both panes.
 * One SVG sprite; every card only references a symbol, so 1000 cards stay light.
 */
(() => {
  'use strict';
  const PAGE = '<path d="M9 3h21l9 9v33H9z" fill="#f3f5f8"/><path d="M30 3v9h9z" fill="#c3c9d2"/>';
  const FOLDER = '<path d="M3 10c0-1.700 1.300-3 3-3h11l5 5h20c1.700 0 3 1.300 3 3v5H3z" fill="#e0a526"/><path d="M3 17h42v21c0 1.700-1.300 3-3 3H6c-1.700 0-3-1.300-3-3z" fill="#ffd35c"/>';
  const label = (text, color, size = 13) => `${PAGE}<text x="24" y="33" text-anchor="middle" font-family="Segoe UI,system-ui,sans-serif" font-weight="700" font-size="${size}" fill="${color}">${text}</text>`;
  const band = (text, color) => `${PAGE}<rect x="5" y="24" width="38" height="14" rx="2" fill="${color}"/><text x="24" y="35" text-anchor="middle" font-family="Segoe UI,system-ui,sans-serif" font-weight="700" font-size="11" fill="#fff">${text}</text>`;
  const SYMBOLS = {
    folder: FOLDER,
    archive: `${FOLDER}<path d="M29 15h3v3h-3zM32 18h3v3h-3zM29 21h3v3h-3zM32 24h3v3h-3zM29 27h3v3h-3z" fill="#8a6414"/><rect x="28.5" y="31" width="7" height="7" rx="1.5" fill="#8a6414"/>`,
    file: PAGE,
    text: `${PAGE}<path d="M14 18h20M14 24h20M14 30h20M14 36h12" stroke="#8b95a3" stroke-width="2"/>`,
    json: label('{ }', '#9a9413', 16),
    code: label('&lt;/&gt;', '#4a6fb5', 12),
    markdown: `${PAGE}<path d="M20 17h8v10h6L24 38 14 27h6z" fill="#3d87a8"/>`,
    python: label('Py', '#2f6ea5', 16),
    script: `${PAGE}<path d="M14 20l6 5-6 5M23 31h10" fill="none" stroke="#3f4855" stroke-width="2.500"/>`,
    web: '<circle cx="24" cy="24" r="20" fill="#1f8fd6"/><path d="M4 24h40M24 4c-13 11-13 29 0 40M24 4c13 11 13 29 0 40" fill="none" stroke="#d6f0ff" stroke-width="2"/>',
    pdf: band('PDF', '#d3302f'),
    word: band('DOC', '#2b579a'),
    sheet: band('XLS', '#1f7244'),
    slides: band('PPT', '#c8472b'),
    image: '<rect x="4" y="8" width="40" height="32" rx="3" fill="#e9f3fb"/><circle cx="15" cy="18" r="4" fill="#f6b73c"/><path d="M7 37l11-13 8 8 6-6 9 11z" fill="#4a9bd1"/>',
    video: '<rect x="4" y="8" width="40" height="32" rx="3" fill="#33415c"/><path d="M19 16l14 8-14 8z" fill="#fff"/>',
    audio: `${PAGE}<path d="M20 35V19l11-3v15" fill="none" stroke="#b04fc0" stroke-width="2.500"/><circle cx="17.500" cy="35" r="3.500" fill="#b04fc0"/><circle cx="28.500" cy="31" r="3.500" fill="#b04fc0"/>`,
    app: '<rect x="4" y="7" width="40" height="34" rx="3" fill="#dfe6ee"/><path d="M4 10c0-1.700 1.300-3 3-3h34c1.700 0 3 1.300 3 3v5H4z" fill="#3f7fc4"/><path d="M10 22h14M10 28h20M10 34h10" stroke="#8b95a3" stroke-width="2.500"/>',
    up: '<path d="M24 8L10 23h9v16h10V23h9z" fill="#7db4ff"/>',
  };
  // extension list -> [symbol, name in the Type column]
  const TYPES = [
    ['json', 'JSON file', 'json jsonl json5 ipynb'], ['markdown', 'Markdown file', 'md markdown mdx'],
    ['python', 'Python file', 'py pyw pyi'], ['script', 'Script', 'sh bash zsh bat cmd ps1'],
    ['web', 'HTML document', 'html htm xhtml'], ['pdf', 'PDF document', 'pdf'],
    ['word', 'Word document', 'doc docx odt rtf'], ['sheet', 'Spreadsheet', 'xls xlsx xlsm ods csv tsv'],
    ['slides', 'Presentation', 'ppt pptx odp'], ['archive', 'Compressed folder', 'zip rar 7z tar gz tgz bz2 xz zst'],
    ['app', 'Application', 'exe msi apk appimage dmg deb rpm'], ['text', 'Text document', 'txt log'],
    ['text', 'Configuration file', 'ini cfg conf toml yaml yml env'],
    ['code', 'Source file', 'js mjs cjs ts tsx jsx css scss c h cc cpp hpp cs go rs java kt swift php rb lua sql xml vue svelte'],
  ];
  const BY_EXT = new Map(TYPES.flatMap(([symbol, name, list]) => list.split(' ').map(ext => ['.' + ext, [symbol, name]])));
  const BY_KIND = { image: 'image', video: 'video', audio: 'audio', archive: 'archive', text: 'text', pdf: 'pdf', office: 'word' };

  const extOf = item => String(item.ext || (/\.[^.]+$/.exec(item.name || '') || [''])[0]).toLowerCase();
  const use = symbol => `<svg class="ficon" viewBox="0 0 48 48" aria-hidden="true" focusable="false"><use href="#fi-${symbol}"></use></svg>`;

  function symbolFor(item) {
    if (item.special === 'back') return 'up';
    if (item.is_dir) return 'folder';
    if (['image', 'video', 'audio'].includes(item.kind)) return item.kind;
    return BY_EXT.get(extOf(item))?.[0] || BY_KIND[item.kind] || 'file';
  }

  function typeName(item) {
    if (item.is_dir) return 'File folder';
    const ext = extOf(item);
    const media = { image: 'image', video: 'video', audio: 'audio' }[item.kind];
    if (media) return `${ext.slice(1).toUpperCase()} ${media}`.trim();
    return BY_EXT.get(ext)?.[1] || (ext ? `${ext.slice(1).toUpperCase()} file` : 'File');
  }

  /* Date headings, like Windows: only shown in Details (CSS) and only for a date sort. */
  function dateGroup(item, now = new Date()) {
    const at = Number(item.mtime) * 1000;
    if (!at) return 'Unknown date';
    const day = offset => new Date(now.getFullYear(), now.getMonth(), now.getDate() + offset).getTime();
    const weekStart = day(-((now.getDay() + 6) % 7));
    if (at >= day(1)) return 'Later';
    if (at >= day(0)) return 'Today';
    if (at >= day(-1)) return 'Yesterday';
    if (at >= weekStart) return 'Earlier this week';
    if (at >= weekStart - 7 * 864e5) return 'Last week';
    if (at >= new Date(now.getFullYear(), now.getMonth(), 1).getTime()) return 'Earlier this month';
    if (at >= new Date(now.getFullYear(), now.getMonth() - 1, 1).getTime()) return 'Last month';
    if (at >= new Date(now.getFullYear(), 0, 1).getTime()) return 'Earlier this year';
    return 'A long time ago';
  }

  /** Card HTML for `items`, with a heading wherever the group changes. `after` is the last heading on screen. */
  function rows(items, card, { sort = '', foldersFirst = false, after = '' } = {}) {
    if (!sort.startsWith('mtime')) return items.map(card).join('');
    let current = after;
    return items.map(item => {
      if (item.special) return card(item);
      const group = foldersFirst && item.is_dir ? 'Folders' : dateGroup(item);
      const heading = group === current ? '' : `<div class="group-head" data-group="${group}">${group}</div>`;
      current = group;
      return heading + card(item);
    }).join('');
  }

  function install() {
    if (document.getElementById('fileIconSprite')) return;
    const holder = document.createElement('div');
    holder.innerHTML = `<svg id="fileIconSprite" width="0" height="0" style="position:absolute" aria-hidden="true">${Object.entries(SYMBOLS).map(([id, body]) => `<symbol id="fi-${id}" viewBox="0 0 48 48">${body}</symbol>`).join('')}</svg>`;
    if (holder.firstElementChild) document.body.prepend(holder.firstElementChild);
  }

  window.LanternIcons = { html: item => use(symbolFor(item)), typeName, dateGroup, rows };
  install();
})();
