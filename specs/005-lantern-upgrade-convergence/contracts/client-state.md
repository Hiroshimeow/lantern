# Browser State Contract — Spec 005

## Favorites (FR-006)

`window.LanternFavorites.FavoritesStore`: `add(path,meta)`, `get(path)`, `has(path)`, `list()`, `remove(path)`, `toggle(path,meta):boolean`, `mark(path,status,meta)`, `markMissing(paths)`, `updatePath(old,new)`. A version 1 JSON object is stored in browser localStorage. Store decoded, root-relative logical paths, not URL encodings, absolute paths or traversal. Managed rename/move rebases exact path and descendants. Missing bookmarks stay visible until removed. Deleting bookmark never removes the file.

Required existing integration points: `lantern/views.py` loads `gallery_favorites.js` before `gallery_app.js`; `lantern/http/routes/files.py` includes Favorites button/badge/panel/backdrop/status/list and context action; `gallery_app.js` calls initialization, updatePath and markMissing. Existing pending test `tests/test_gallery_favorites_frontend.py` describes these expectations. Add accessible touch controls and focus management.

## Settings (FR-008)

Proposed `BrowserSettingsStore` uses versioned, root-scoped JSON for view/sort/page limits/visibility/thumbnail fit/language and presentation-only preferences. Read validated per-key legacy `lanDrive:` state and migrate without erasing originals. Unknown schema versions must not be overwritten. Invalid values fall back to host defaults. Explicitly distinguish YAML-owned host defaults and `/api/lan-settings` privilege settings, which are NOT browser-local preferences. Storage errors expose persistence warning.

## Markdown pane isolation (FR-017–FR-022; P07)

The existing Explorer tab model and split-pane model remain the navigation owners. Extend them to one, two or three stable pane instances per tab; a visual slot or current focus is not identity. Every pane owns its own Markdown mode/path/revision/draft/caret/selection/undo/focus/scroll/history and async generation. See [markdown-panes.md](markdown-panes.md) for the pane-aware draft and 409 CAS contract. Existing global services require explicit target binding and must not infer the latest focused pane.

## Navigation and pane isolation (FR-005)

Existing `gallery_tabs.js` session tab state and `gallery_split.js` Pane B state remain independently owned. Switching tabs or panes must not swap model/session, selection, sort, scroll or path accidentally; failed navigation rolls back the attempted transition. Combined listing pages must have matching generation and total without duplicates. Touch users have non-drag alternatives for copy/move.
