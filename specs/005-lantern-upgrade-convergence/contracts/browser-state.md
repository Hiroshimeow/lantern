# Browser State Contract — Spec 005

**Status:** Design for new Favorites/Settings; tabs/panes already implemented and must be preserved.

## Favorites (FR-006)

Public module `window.LanternFavorites`, `FavoritesStore` class exposing `add(path,meta)`, `remove(path)`, `has(path)`, `get(path)`, `list()`, `toggle(path,meta)`, `mark(path,status,metadata)`, `markMissing(paths)`, `updatePath(old,new)`. Store versioned JSON `{version:1,updatedAt,items}` in localStorage, preferably scoped to configured root identity. Paths must be decoded root-relative Unicode, not URLs or absolute paths, and cannot escape the configured root. Rename/move rebases matching parent and descendants only at slash boundaries. External deletion or root mismatch yields a visible missing record, not automatic deletion. Network errors mean unverified. Storage errors require visible warning and a temporary in-memory fallback.

Existing red test: `tests/test_gallery_favorites_frontend.py`. UI slots: favoritesBtn, favoritesBadge, favoritesBackdrop, favoritesPanel, favoritesList, favoritesStatus, context `data-act="favorite"`. JS loaded before gallery_app.js. Keyboard focus return; Escape and backdrop close; phone width 100vw at <=900px; controls >=44px.

## Settings (FR-008)

BrowserPreferencesStore v1 uses one JSON envelope, validated per-key allowlist (view, sort, page_limit, folders_first, thumb_fit, preview state, language and similar existing UI-only fields). Migration: valid envelope wins; otherwise validate old per-key `lanDrive:` entries; fallback to server defaults; persist one versioned envelope, preserve old keys for rollback. Do not clobber a newer schema version. A corrupt value cannot silently become `true` via string truthiness. LocalStorage denial shows a warning and retains session-only state.

Configuration ownership: host YAML remains AppConfig via existing /api/config; LAN privilege via existing localhost-guarded /api/lan-settings; never automatically propagate browser UI preference changes to host YAML. Verify responsive Settings UI, keyboard and 44px touch targets.

## Markdown pane workspaces (FR-017–FR-022; P07)

See [markdown-panes.md](markdown-panes.md) for the normative identity, draft, CAS/409, lifecycle and E2E contract. Extend the existing tab/split models; do not create a second store. Each tab owns 1–3 pane instance IDs and active pane ID. Each pane independently owns document, three-mode editor state, draft, revision, cursor/selection, undo/history, focus, scroll containers and async generation. A pane's slot label and active focus never identify a write target. Pane-aware draft recovery is scoped by document plus pane UUID; same-file stale writes return 409 and preserve both drafts. Global Pi/terminal actions pin explicit immutable pane/document/revision context.

## Existing UI states (FR-005)

Gallery tabs and Pane B persist versioned independent path, history, search, sort, view, selection and scroll. Quick Look returns focus; drag/drop reuses operation queue and keyboard/touch alternative; stale async responses cannot overwrite newer navigation. New modules must coordinate through existing public hooks instead of duplicating state.
