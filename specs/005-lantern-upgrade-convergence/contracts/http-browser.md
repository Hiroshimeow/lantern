# HTTP and Browser Contracts — Spec 005

**Status:** Existing routes plus proposed additive fields. Do not equate design with deployed behavior.

## GET /api/list — existing (FR-001, FR-002)

Query: `path` decoded relative logical path; `offset >= 0`; `limit` integer 1..1000; `sort`, `q`, `recursive_depth`, `folders_first`, `show_hidden`, `show_system`, `media_filter`; optional `fresh=1`, `listing_meta=1`.

Legacy 200 keys: `items, nextOffset, hasMore, errors, total, sort, folders_first, recursive_depth`, optionally `media_filter`. Direct folder listing and `listing_meta=1` adds `listing: {generation, freshness, cacheHit}` with opaque identity tokens. The default response stays unchanged. First-page fresh rebuilds snapshot. On duplicate, total or generation disagreement, browser discards accumulated pages and restarts. Invalid cursor/limit -> controlled 400, outside root -> 403, non-folder -> 404. Recursive query does not claim direct-folder metadata.

## GET /api/properties?p=<encoded relative path> — existing/additive (FR-007)

Legacy keys: `ok,name,rel,fullPath,isDir,kind,ext,mtime,mtimeText,ctime,ctimeText,size,sizeText`, for directories `files,folders,truncated`, for files `mime` and optional `width,height,format`.

**Proposed additive fields:** `birthTimeAvailable:boolean`, `birthTime?:number`, `birthTimeText?:string`, `changeTime?:number`, `changeTimeText?:string`, `scanLimit?:integer`, `countsExact?:boolean`, `partialReason?:string`. `st_ctime` is metadata-change on POSIX, not birth. Do not label ctime 'Created' on POSIX. Directory recursion bounded at 5000; if truncated/inaccessible counts and size are lower bounds, clearly labeled. Missing -> 404, outside root -> 403; no other root's data exposed.

## Config routes — existing (FR-008, FR-013)

`GET/POST /api/config` accesses existing host YAML defaults and persists changes; existing `POST /api/lan-settings` checks localhost before privileged mutation. Browser appearance settings must **not** POST to server or privilege changes implicitly. Host config write access requires separate security audit; not silently changed by spec 005.

## FavoritesStore v1 — proposed (FR-006)

`window.LanternFavorites.FavoritesStore` methods `add(path,meta), remove(path), toggle(path,meta), has(path), get(path), list(), mark(path,status,meta), markMissing(paths), updatePath(old,new)`. Paths are decoded root-relative logical Unicode, not URL strings. localStorage contains a `version:1` envelope; folder move rebases exact parent and descendants with path boundary. Missing entries remain listed and can be removed without deleting target. Existence validation uses existing GET Properties with URL encoding exactly once; transient network failure -> unverified, 404 -> missing.

## Browser settings v1 — proposed (FR-008)

One versioned browser-only allowlisted preference envelope; migrate validated `lanDrive:` keys non-destructively. Precedence local v1 > legacy valid > host defaults; incompatible future versions not overwritten. Never include passwords, provider keys, or LAN policy. Responsive UI supports focus restore, Escape, keyboard and >=44px touch targets.

## Pane-aware Markdown endpoints (FR-017–FR-020; proposed for P07)

`GET /api/work?p=<encoded logical path>&paneInstanceId=<UUID>` returns the existing document baseline plus only that pane's draft. POST `/api/work/write`, `/patch`, `/save`, `/accept-hunk` and `/discard` accept the same `paneInstanceId`; requests without it preserve the legacy compatibility slot. Pane draft `expectHash` and original document `baseVersion` are distinct tokens. A stale save returns 409, never last-writer-wins, and leaves both original bytes and stale pane draft intact. UUID/path validation is mandatory. The pane contract defines exact response identity and stale-response fencing.

## Error and UI contracts

Every stale/failing fetch produces recoverable state; a superseded request cannot replace the current directory. No unescaped user labels in innerHTML. Dialogs have accessible label/role, keyboard focus and touch alternatives. Older clients continue using legacy endpoints without opt-in fields.
