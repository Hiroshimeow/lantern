# HTTP Contract — Spec 005

## Existing GET /api/list (FR-001, FR-002)

Request: `path` decoded logical folder, `offset` integer >=0, `limit` integer 1..1000; optional sort/q/recursive_depth/folders_first/show_hidden/show_system/media_filter. `fresh=1` on offset zero requests rescan; `listing_meta=1` opts into additional listing metadata.

Legacy 200 response remains `items,nextOffset,hasMore,errors,total,sort,folders_first,recursive_depth` and optional `media_filter`. Opt-in direct browse response adds `listing:{generation,freshness,cacheHit}`. Never invent metadata for recursive indexed search. Invalid pagination returns 400, outside-root 403, missing/not-a-folder 404. Client discards pages if generation changes or duplicates appear. Generation/freshness are opaque: do not parse or infer global version order.

## Existing GET /api/properties?p=<encoded logical path> (FR-007)

Current response has `ok,name,rel,fullPath,isDir,kind,ext,size,sizeText,mtime,mtimeText,ctime,ctimeText`, `files,folders,truncated` for folders, and `mime` and image dimension fields when applicable. Current implementation uses st_ctime but does not distinguish creation from POSIX metadata-change time; *proposed additive* fields: `birthTimeAvailable`, optional `birthTime,birthTimeText`, `changeTime,changeTimeText`, `scanLimit`, `countsExact`, `partialReason`. Folder count/size is an explicit partial lower bound when scan capped/errors occur. Missing 404 and outside-root 403. Do not expose content outside root.

## Existing host configuration (FR-008/013)

GET/POST `/api/config` remains existing YAML-backed host settings contract; no new implicit browser-synced privilege keys. GET/POST `/api/lan-settings` keeps localhost-only POST guard. Security audit of legacy config POST separately required; do not assume client localStorage grants server privileges.

## Browser HTTP behavior (FR-005/006)

Favorites existence check uses encoded logical path in GET `/api/properties?p=`; a 404 marks a favorite missing, transient network failure marks unverified. All user-supplied strings rendered as text or HTML-escaped. Async response must belong to current panel/navigation generation. Browser controls for Favorites/Properties/Settings have keyboard activation, focus restoration and >=44px touch targets at 320/390px. No new favorites write API.

## Pane-aware Markdown working-copy APIs (FR-017–FR-020; proposed for P07)

Existing `/api/work` routes gain an optional validated `paneInstanceId` on GET, write, patch, save, accept-hunk and discard. Missing identity preserves the existing single-pane compatibility path. Pane-aware drafts are keyed by document and pane identity; accepted document baseline remains shared. Write/patch use `expectHash` for the pane draft and `baseVersion` for the source document. Save checks the exact current original revision; mismatch returns 409 and includes current revision metadata while preserving the stale draft and original bytes. Discard only removes the identified pane draft. UUID validation and root containment occur before filesystem path construction. See [markdown-panes.md](markdown-panes.md).

## Compatibility and error boundaries

No silent change to default GET /api/list wire shape, and no deletion of legacy Properties fields. File mutation exact-revision conflicts stay 409. Copy/move operations use durable queue and existing conflict resolution; no client-side unsafe overwrite fallback.
