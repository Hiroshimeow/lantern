# Data Model — Spec 005

**Date:** 2026-12-05. Existing versus proposed fields are differentiated. This document does not migrate live files.

## E1. DirectorySnapshot and DirectoryPage (FR-001, FR-002)

Owner: `lantern/files/listing.py` and `FileService`. Snapshot key = canonical root-contained directory + normalized sort/query/filter/visibility. Data: bounded LRU rows, `generation`, `freshness`, stat signature. A page has `items, nextOffset, total, hasMore, errors`, with opt-in `listing.cacheHit/generation/freshness`. Lifecycle: absent -> built -> cached -> invalidated -> rebuilt. Client must not append pages across generations.

## E2. SearchIndexRecord (FR-003)

Owner: `lantern/search/`, SQLite metadata. Key: exact decoded logical path with original Unicode identity; additional normalized search key for casefold/NFC matching, never name rewriting. File bytes remain authoritative; watcher/mutation hints and periodic reconciliation update derived index. Deleting derived SQLite data must never delete user files.

## E3. FileRevision and DurableOperation (FR-004, FR-012)

FileRevision: logical path + content identity/hash/stat for compare-and-swap; concurrent stale edits -> 409, retaining browser draft and original bytes. OperationRecord: opaque id, type, source/destination, progress bytes/items, current state, conflict policy, staged backup/manifest, error and recovery decision. Transitions: queued -> running -> paused/waiting-conflict -> running -> completed, or failed/cancelled/needs-retry. Never mark an interrupted operation completed without commit evidence.

## E4. FavoritesEnvelope v1 (FR-006) — proposed

Owner: `static/gallery_favorites.js`; stored in browser localStorage with root-specific namespace where possible. Example:

```json
{"version":1,"updatedAt":1796428800000,"items":[{"path":"Docs/Đặc biệt #1 & 100%/日本.txt","kind":"file","label":"日本.txt","status":"available","addedAt":1796428800000}]}
```

`path` is decoded and root-relative, never an encoded URL, absolute path, `..` traversal or outside-root link. Deduplicate by exact logical identity. `status` = available / missing / unverified; network outage -> unverified, not missing. Managed parent rename/move replaces exact `old` prefix including descendants via boundary `old + "/"`; external relocation is not guessed. Removing a favorite never removes the filesystem item. Storage denial -> explicit session-only mode warning.

## E5. PropertiesResult (FR-007) — additive to existing API

Existing fields: `ok,name,rel,fullPath,isDir,kind,ext,size,sizeText,mtime,mtimeText,ctime,ctimeText`; folder `files,folders,truncated`; file `mime` and optional image dimensions. Proposed additions: `birthTimeAvailable` boolean; optional `birthTime,birthTimeText`, `changeTime,changeTimeText`, `scanLimit`, `countsExact`, `partialReason`. POSIX ctime is metadata-change time, not necessarily creation. Created shown only when birth is supported. Recursive scan bounded (currently 5000), partial counts/size visibly marked as lower bound; avoid following symlinks outside root.

## E6. BrowserSettingsEnvelope v1 (FR-008) — proposed

Owner: new browser preferences module `static/gallery_settings.js` integrated from `gallery_app.js`:

```json
{"version":1,"updatedAt":1796428800000,"preferences":{"view":"list","sort":"name","page_limit":100,"folders_first":true,"thumb_fit":"contain","lang":"en"}}
```

Allowlist: view, sort, page limit, folders_first, thumbnail fit, preview pane, hidden visibility, language, interaction defaults. Precedence: valid v1 local > validated legacy `lanDrive:` keys > host defaults. Future schema version or parse failure must not cause destructive overwrite. Never store passwords, provider keys, access rights or privileged LAN settings here.

## E7. HostSettings / LANSettings (FR-008, FR-013)

HostConfig is YAML owned by `AppConfig` and `/api/config`, not by browser settings. LANSettings is existing guarded `/api/lan-settings`; localhost-only mutation semantics retained. No silent browser-to-YAML propagation, no privilege escalation by client-persisted values.

## E8. NativePiSession (FR-009, FR-010, FR-011) — planned, not RPC current state

Opaque `sessionId` independent of browser tab, WebSocket or document path. Pi-native `sessionFile` is source of history. Root-contained `contextRef`, PTY process identity, processGeneration, session state, viewers, and at most one writer/resize owner. Lifecycle created -> attached -> detached/reattached -> exited/recoverable; browser reload cannot replay command input; host restart can restore saved history without pretending in-flight tool processes survived. Existing extracted RPC manager modules must not be mistaken for this native PTY behavior.

## E9. PaneWorkspace and PaneDraft (FR-017–FR-022) — proposed for P07

`TabWorkspace` owns ordered `paneInstanceIds` and `activePaneId`. `PaneWorkspace` owns opaque UUID `paneInstanceId`, root-contained `documentId`, decoded logical path, mode (`preview|visual|source`), source `baseVersion`, pane-local `draftHash`, draft content, editor/undo/caret/selection/focus state, per-container scroll offsets, navigation history, lifecycle and monotonically increasing generation. Slot A/B/C is presentation order only, never identity.

`PaneDraft` is keyed by `(documentId,paneInstanceId)` and stores `content,draftHash,baseVersion,updatedAt`. The accepted `md_temp` baseline remains document-scoped; pane drafts are independent. Pane-aware API writes validate UUID identity and compare exact document revision; stale writes return 409 without changing original bytes or deleting either pane draft. Legacy calls without pane identity keep the existing compatibility behavior. Browser IndexedDB recovery keys include origin, documentId and paneInstanceId.

Async requests carry `tabId,paneInstanceId,documentId,generation,expectedRevision`; responses apply only if all still match. Terminal/LanternBot are explicit global owners; document-affecting turns pin immutable pane context at start.

## E10. AcceptanceEvidence (FR-014, FR-015)

Record `requirementId, scenarioId, testId, exactCommand, sourceSHA, host/OS, browser/Pi versions, timestamp, result(PASS/FAIL/SKIP/BLOCKED), logArtifact`. Prior evidence from the ledger is separately labeled historical. No release DONE status when required real OS/browser/Pi evidence is missing.
