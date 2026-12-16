# Cross-Artifact Analysis — Spec 005

**Date:** 2026-12-05 | **Stage:** post-tasks Spec Kit analyze
**Result:** Draft artifacts are internally aligned for owner review. Product/release remains BLOCKED by explicit gates. This analysis does not certify implementation.

## 1. Requirement-to-task traceability

| Requirement | Scenario | Task(s) | Contract / data model | Acceptance evidence |
|---|---|---|---|---|
| FR-001 Listing snapshots and opt-in metadata | US1 | T002, T005, T006 | contracts/http-api.md; DirectorySnapshot | tests.test_listing_service, tests.test_listing_http, tests.test_list_refresh_e2e |
| FR-002 Pagination/error/reset/invalidation | US1 | T002, T005, T006 | contracts/http-api.md | HTTP invalid offset/limit, generation mismatch, mutation and external churn E2E |
| FR-003 SQLite search/watcher/performance | US1 | T002, T008, T031, T033 | data-model SearchIndexRecord | tests.test_search_index/service/watcher; 10k/100k benchmark |
| FR-004 Path/mutation/copy/move/rollback | US1 | T007, T031, T034 | FileRevision/OperationRecord | tests.test_path_policy/file_mutations/operation_queue/http |
| FR-005 Responsive browser tabs/panes/keyboard/touch | US2, US8 | T022, T023, T032, T036, T040 | contracts/browser-state.md; contracts/markdown-panes.md | Explorer and Markdown panes, tabs/split/selection/dragdrop/QuickLook and real browser tests |
| FR-006 Favorites versioning/missing/rebase | US3 | T009–T013 | FavoriteEnvelope/Store | test_gallery_favorites_frontend + Chrome/Edge reload/mobile E2E |
| FR-007 Properties bounded scan/time semantics | US4 | T014–T017, T031 | PropertiesResult | new service/HTTP tests on NTFS/ext4/APFS; POSIX ctime and birth-time checks |
| FR-008 Browser settings/host config separation | US5 | T018–T021 | BrowserSettings/HostSettings | new Node/browser migration tests; YAML unchanged; API contract |
| FR-009 Native Pi TUI and terminal parity | US6 | T004, T024–T029 | contracts/pi-session.md | real PTY parity table, >=12 operations incl extension UI/IME |
| FR-010 Session identity/ownership/reconnect | US6 | T024–T029 | NativePiSession | concurrent sessions, writer/viewer, stale generation, reconnect |
| FR-011 Pi runtime/context/transcript separation | US6 | T024–T029 | NativePiSession / transcript | native TUI integration plus existing RPC regression |
| FR-012 Markdown source/draft/CAS integrity | US1, US6, US8 | T007, T027, T033, T037, T039, T041 | FileRevision / PaneDraft | live Markdown, diff/source mapping, same-file pane CAS and Pi file edits |
| FR-013 No unapproved LAN policy changes | US5, US6 | T021, T028, T034 | LanAccessSettings | API unauthorized POST regression; code/security review |
| FR-014 Native OS/WebKit evidence | US7 | T030–T033 | TestEvidence | actual Windows/Ubuntu/macOS + WebKit run artifacts |
| FR-015 Requirement/task/test traceability | US7 | T003, T033, T035 | TestEvidence | complete matrix and fresh evidence ledger |
| FR-016 Preserve WIP/live data | US7 | T001, T035 | Git state / owner gate | before/after dirty path comparison; no reset/stash/clean/restart |
| FR-017 Independent 1–3 pane workspaces | US8 | T036, T037 | PaneWorkspace / TabWorkspace | stable pane identity, two distinct Markdown docs, same-file pair and all three modes |
| FR-018 Pane-local editor and lifecycle state | US8 | T037, T038 | PaneWorkspace / pane generation | caret, selection, undo, focus, nested scroll and close/reopen isolation |
| FR-019 Same-file pane draft CAS | US8 | T039 | PaneDraft / document FileRevision | stale pane write returns 409, preserves both drafts and original bytes |
| FR-020 Async response and global-service targeting | US8 | T038, T039, T041 | pane generation / explicit context target | reordered response discarded; Pi/LanternBot cannot retarget on focus change |
| FR-021 Real pane scroll and responsive input | US8 | T040 | per-container scroll state | real wheel/touch/keyboard on desktop, 320px and 390px with numeric offsets |
| FR-022 Pane/tab lifecycle and E2E evidence | US8 | T038, T040, T041 | TabWorkspace / AcceptanceEvidence | browser traces, exact SHA, 1/2/3 panes, Back/Forward/refresh/resize/close |
 
All 22 FRs and 15 SCs require explicit task/evidence mapping. Original SC-01..SC-10 retain their mappings below. New US8 mappings: FR-017 -> T036/T037; FR-018 -> T037/T038; FR-019 -> T039; FR-020 -> T038/T039/T041; FR-021 -> T040; FR-022 -> T038/T040/T041. SC-11 -> T036–T041; SC-12 -> T040; SC-13 -> T038/T039/T041; SC-14 -> T040/T041; SC-15 -> T037/T039/T041. Original SC-01..SC-10 map to the same task ranges: SC-01 T005/T006; SC-02 T008/T033; SC-03 T007/T031; SC-04 T009..T013; SC-05 T014..T017/T031; SC-06 T018..T021; SC-07 T024..T029; SC-08 T013/T020/T022/T023/T032; SC-09 T030..T033; SC-10 T001/T003/T034/T035.

## 2. Contradiction and ambiguity review

| ID | Finding | Resolution |
|---|---|---|
| A-01 | Existing `/api/list` clients expect legacy payload; snapshot metadata is opt-in. | Spec/contracts preserve default shape; metadata opt-in. |
| A-02 | Existing RPC Pi code conflicts with native TUI acceptance in spec 004. | Not hidden: DEC-001 and T004 block native migration/release. |
| A-03 | `st_ctime` label "Created" is incorrect on POSIX. | Add birth-time capability, keep legacy fields and correct UI label. |
| A-04 | `/api/config` persists YAML, while browser localStorage owns UI defaults. | Explicit owner split; no implicit browser->YAML write. |
| A-05 | Browser mobile viewport isn't Safari/WebKit. | Actual WebKit runner is required; missing runner is BLOCKED. |
| A-06 | Existing evidence reports prior green tests but not same-SHA after future changes. | Freshness rule and verification ledger required. |
| A-07 | Favorites are local to browser and may be unavailable. | Visible persistence warning; no destructive fallback. |
| A-08 | Native Pi host restart may lose in-flight PTY while saved session persists. | Report stored history vs process state separately. |

## 3. Constitution recheck

- Principles I–III and VI–VII are reflected in the spec and task order: correctness, single owner, root safety, no new LAN policy, non-destructive Git.
- Principle IV is not yet met: current implementation remains RPC and must pass native TUI PTY proof.
- Principle V is not yet met: actual Linux/macOS/WebKit test runs missing.
- Therefore **design is consistent; product release is not ready**.

## 4. Risk/coverage gaps

1. No owner signoff on DEC-001 (native Pi migration/temporary RPC retention).
2. No native macOS or WebKit runner assignment (DEC-003).
3. Performance budget remains proposal (DEC-004).
4. Root-scoped Favorites storage key needs actual root identity from browser shell; if it cannot be exposed safely, make scope explicit in UI and test cross-root.
5. Windows external-process destination races and abrupt SQLite handles require actual regression runs.
6. Existing test inventory includes optional tests that must be classified as opt-in versus mandatory; CI cannot silently pass by skipping required browser coverage.
7. **Resolved in DEV/TEST turn 2 and approved by REVIEW turn 1:** the document-level Explorer scroll layout now makes body overflow visible while preserving modal-specific locks. Independent Chrome/Edge tests passed real wheel, PageDown, ArrowDown and touch input at desktop, 390px and 320px; measured offsets and modal lock/restore are recorded in `verification.md`. The original failure remains as pre-fix evidence.
8. **Resolved in DEV/TEST turn 2 and approved by REVIEW turn 1:** the deep-scroll restoration defect was traced to tab rendering moving the active tab button into view after the cached viewport had been restored. The final restore now runs after tab rendering and two animation frames, then persists the resulting viewport. Independent Chrome/Edge toolbar Back, native Back, Forward and repeated-history cases pass with a 0px anchor delta and the 500-item cache intact. Keep this separate from the root wheel/touch fix; pre-fix traces remain available.

## 5. No-op / readiness decision

**Spec Kit analyze: PASS WITH BLOCKERS.** No unlinked functional requirement was found. CHK020–022 remain open for owner approval/environment assignment. All implementation tasks are unchecked. Do not invoke `/speckit.implement` until owner approves G0 and DEC-001, and do not call the upgrade DONE until all release acceptance gates are evidenced.
## 2026-12-05 implementation delta / Analyze pass 2 (G6)

- FR-006 -> static/gallery_favorites.js, views.py, files.py, gallery_app.js, gallery.css -> tests.test_gallery_favorites_frontend (3/3). Versioned store, parent rebase, malformed/future storage read-only, per-key isolation, Unicode and controlled client UI implemented. Root identity upgraded to stable opaque APP.rootId derived from canonical root path, with client fallback rootName for old pages; test cross-root browser persistence before SC-04 closure. Browser E2E missing.
- FR-007 -> lantern/filesystem.py and gallery_app.js -> tests.test_properties_service (2/2). Legacy ctime retained, birthTimeAvailable/changeTimeAvailable and explicit scanLimit/countsExact/partialReason added. Windows legacy st_ctime is birth-time, not metadata change; changeTime is unavailable on Windows. Test inaccessible subtrees/native ext4/APFS and HTTP errors before acceptance.
- FR-004/FR-006 move integration checks exact moved target in operation.result.moved and skips operation.result.skipped. Conflict-generated names are not guessed: stale source favorite remains marked missing. A future source-to-target mapping in operation response would permit exact conflict rebase.
- Existing T003 baseline 42-test run failed only frozen chat asset hash mismatch already documented in 2026-12-04 ledger. Do not revise golden oracle solely to green this run.
- Traceability remains mapped but not acceptance-complete. G3/G4/G5 and DEC-001/003 remain blocking.
## Analyze pass 3 — browser and Settings convergence, G6 2026-12-05

- FR-006: APP.rootId is now an opaque 24-hex SHA-256 root fingerprint from canonical server root; JS store persists updatedAt and items, with explicit read-only future/corrupt envelope handling. Chrome + Edge 390px reload/external missing/removal E2E PASS. Full move/rename browser E2E and alternate-root migration remain gap (SC-04 PARTIAL).
- FR-008: static/gallery_settings.js v1 owns typed local preferences; legacy lanDrive migration validated with malformed value, unknown schema and localStorage-denial fallback. gallery_app.js savePrefs no longer POSTs host /api/config, which remains available for explicit host settings; no LAN control changes were introduced. Chrome + Edge 320px browser test verifies v1 reload and YAML unchanged. T021 API security test is still missing.
- New test module tests/test_gallery_favorites_e2e.py uses temporary root, isolated port, optional Playwright supplied by uv --with (no uv.lock edit). Chrome/Edge 2/2 each. The earlier Playwright BLOCKED note applied to locked default env only; an opt-in test environment is now verified.
- Combined 90-test suite: 89 PASS / 1 SKIP. Known frozen oracle SHA remains one separate FAIL from older 42-test run; not converted to PASS.
- DEC-001 Pi, DEC-003 macOS/WebKit and full T030–T035 remain open.
## Analyze pass 4 — full CI triage, G6 2026-12-05

- T033 full CI found 2 failures beyond skips: 1 expected stale frozen chat_asset SHA assertion, and 1 actual Pi RPC get_available_models timeout (test_v792_stress_and_upgrades.py, line 217). Focused reproduction of the same case did not time out on get_available_models, but failed 25-session-switch latency threshold (7057.0ms vs 2500.0ms, line 232). It cannot be marked environmental or fully resolved; investigate Pi process readiness, session switching cost, model inventory calls and RPC worker contention without weakening test or lowering native TUI acceptance.
- Full default CI 689 run = 539 PASS, 1 FAIL, 1 ERROR, 148 SKIP. Native Pi TUI acceptance is among skipped opt-in tests. No false cross-platform/native Pi claim.
