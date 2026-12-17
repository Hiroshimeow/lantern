# Tasks: Lantern Upgrade Convergence — Spec 005

**Source:** [spec.md](spec.md), [plan.md](plan.md), [research.md](research.md), [data-model.md](data-model.md), [contracts/](contracts/).
**Date:** 2026-12-05 | **Status:** Draft; tasks are NOT implementation-complete merely because documents exist.
**Format:** `[ID] [P?] [US#] Action with exact repository path, acceptance proof`; [P] denotes independent file ownership and possible parallel execution, **not** authorization to work on a concurrent dirty file. No blanket checkboxes are pre-checked based on historical evidence.

## Phase 1 — Baseline and environment (shared blocking)

- [ ] T001 [US7] Snapshot Git HEAD, branch, modified/untracked paths, existing live-service boundaries and tests in `docs/LANTERN_UPGRADE_EVIDENCE_2026-12-04.md`. Verify no reset/stash/clean or live-root writes. [FR-015, FR-016; SC-10]
- [ ] T002 [US1] Run `tests/test_listing_service.py`, `tests/test_listing_http.py`, `tests/test_search_service.py`, `tests/test_search_watcher.py` on current dirty tree; record exact command+pass/fail/skip, including Windows SQLite cleanup and `tests/test_app_http_contract.py`. [FR-001–003; SC-01]
- [ ] T003 [P] [US7] Record current HTTP/WS/browser contracts, test environment flags and before-change baselines in `specs/005-lantern-upgrade-convergence/verification.md`; use current `lantern/http/routes/files.py`, `lantern/http/routes/app.py`, `lantern/ws.py`. [FR-015; SC-10]
- [ ] T004 [US6] Resolve DEC-001 from `clarification.md`: owner ratifies mandatory native Pi TUI and RPC transition policy or explicitly amends `specs/004-pi-native-harness/spec.md`; no assumption of approval. [FR-009, FR-011, FR-013; SC-07]

**Gate:** Existing behavior and known failures characterized, user-data safety preserved; DEC-001 must be resolved before native Pi cutover.

## Phase 2 — US1: Safe browse, search and queued file operations (P1)

**Independent test:** Root with 2,000 Unicode/special files and external mutation, invalid pagination input and cancellation/conflict recovery.

- [ ] T005 [US1] Review/finish `lantern/files/listing.py`, `lantern/filesystem.py`, `lantern/search/service.py`, `lantern/http/routes/files.py`: bounded cache, correct snapshot generations, watcher invalidation, legacy wire default and controlled 400; retain old mutable work until tests pass. [FR-001–003; SC-01]
- [ ] T006 [P] [US1] Extend `tests/test_listing_service.py`, `tests/test_listing_http.py`, `tests/test_list_refresh_e2e.py` to verify 2,000 pages, fresh reset, external create/delete/rename, bad offsets, Unicode, stale-metadata recovery in both `static/gallery_app.js` and `static/gallery_split.js`. [FR-001, FR-002; SC-01]
- [ ] T007 [US1] Run/fix regression in `tests/test_file_mutations.py`, `tests/test_file_mutation_http.py`, `tests/test_operation_queue.py`, `tests/test_operation_http.py`, `tests/test_path_policy.py`; include external-process publication races and crash/retry recovery without loss of bytes. [FR-004; SC-03]
- [ ] T008 [US1] Re-run `tools/benchmark_search_index.py` or actual discovered benchmark tool and record 10k real-tree plus 100k synthetic index p50/p95/memory on a reproducible host; compare with measured pre-change baseline, not estimated numbers. [FR-003; SC-02]

**Gate US1:** Stable listing pages, safe mutations and bounded indexed search verified on same SHA; Windows frozen oracle differences classified without weakening tests.

## Phase 3 — US3: Favorites (P1)

**Independent test:** In-browser add/reload/rename parent/delete externally, including Unicode, missing and phone panel.

- [ ] T009 [P] [US3] Treat `tests/test_gallery_favorites_frontend.py` as red characterization; add edge coverage for corrupted storage, unsupported version, unavailable localStorage, per-root isolation and false 404 vs transient error. [FR-006; SC-04]
- [ ] T010 [US3] Implement `static/gallery_favorites.js` `FavoritesStore` with v1 logical-path record and required public methods, validated parent-prefix rebase, missing/unverified retention, persisted dedupe and non-destructive remove. [FR-006; SC-04]
- [ ] T011 [US3] Wire module include before `gallery_app.js` in `lantern/views.py`; add button/badge/context action/backdrop/panel/list/status to `lantern/http/routes/files.py`. [FR-006; SC-04]
- [ ] T012 [US3] Connect `LanternFavorites.initialize/updatePath/markMissing` to managed browser mutation and stale paths in `static/gallery_app.js`; check existence via encoded `/api/properties?p=`, prevent stale network updates. [FR-006; SC-04]
- [ ] T013 [US3] Add `.favorites-panel` and mobile responsive full-width styles in `static/gallery.css`; verify keyboard focus, Escape, touch 44px and no hover-only commands in Chrome and real Edge on 320/390px. [FR-005, FR-006; SC-04, SC-08]

**Gate US3:** Node store and browser E2E green, reload and root-scope behavior observed, no target deletion from favorites.

## Phase 4 — US4: Properties (P1)

**Independent test:** Inspect file, image, 5k+ folder, inaccessible item and symlink on each native filesystem.

- [ ] T014 [P] [US4] Add `tests/test_properties_http.py` / `tests/test_properties_service.py` characterizing `GET /api/properties` legacy fields, 404/403, bounded counts, case/Unicode, non-followed symlinks and partial errors. [FR-007; SC-05]
- [ ] T015 [US4] Update `lantern/filesystem.py` metadata computation to distinguish `st_ctime` change time from supported birth time and to expose additive `birthTimeAvailable/birthTime/changeTime/scanLimit/countsExact/partialReason` without removing legacy keys. [FR-007; SC-05]
- [ ] T016 [US4] Update `static/gallery_app.js` Properties modal to label timestamp by actual OS meaning, announce partial count/bytes, retain keyboard focus, escape untrusted labels, avoid stale async response. [FR-007; SC-05, SC-08]
- [ ] T017 [US4] Run native Windows/Linux/macOS properties fixtures (NTFS, ext4, APFS when available), document timestamp/permissions/symlink differences and skip reasons, not simulated PASS. [FR-007, FR-014; SC-05, SC-09]

**Gate US4:** API compatibility preserved and actual per-OS timestamp semantics verified or gate BLOCKED.

## Phase 5 — US5: Versioned Settings (P1)

**Independent test:** Migrate `lanDrive:` legacy preferences, reload mobile, inject malformed/future envelopes and exercise localhost-only LAN settings.

- [ ] T018 [P] [US5] Inventory keys/defaults/precedence across `static/gallery_app.js`, `lantern/config.py`, `lantern/http/routes/app.py`; write tests `tests/test_gallery_settings_frontend.py` and `tests/test_settings_http.py` for migration and authorization boundary. [FR-008, FR-013; SC-06]
- [ ] T019 [US5] Implement typed v1 browser preferences in `static/gallery_settings.js` (or scoped distinct-owner module), safe legacy migration, unknown-version handling, storage failure indicator and root isolation. [FR-008; SC-06]
- [ ] T020 [US5] Integrate Settings UI and application defaults with `static/gallery_app.js`, `static/gallery.css`, `lantern/views.py`, `lantern/http/routes/files.py`; separate presentation prefs from YAML-host settings; test 320/390px keyboard/touch. [FR-008; SC-06, SC-08]
- [ ] T021 [US5] Verify `/api/lan-settings` localhost-only POST remains enforced and `/api/config` compatibility/security scope is explicitly documented; no unapproved new policy or browser-held privileges. [FR-008, FR-013; SC-06]

**Gate US5:** Versioned persistence plus migration proves no lost prefs or unexpected YAML/LAN changes.

## Phase 6 — US2: Integrated browser productivity (P1)

**Independent test:** Two tabs and panes with separate navigation/sort/selection, keyboard + touch copy/move, operation conflict and Quick Look.

- [ ] T022 [US2] Run `tests/test_gallery_tabs_frontend.py`, `tests/test_gallery_split_frontend.py`, `tests/test_gallery_selection_frontend.py`, `tests/test_gallery_dragdrop_frontend.py`, `tests/test_gallery_quicklook_frontend.py`, `tests/test_gallery_operations_frontend.py` and browser E2E, fixing only observed regressions in `static/gallery_*.js`. [FR-005; SC-08]
- [ ] T023 [US2] Verify actual Chrome/Edge 320/390px and desktop panel widths, focus, 44px targets, keyboard navigation, selection multi-range and no duplicate async listing pages; log screenshot/browser versions in evidence ledger. [FR-005; SC-08]

**Gate US2:** Visible desktop and phone interactions pass, including non-drag alternatives.

## Phase 7 — US8: Independent Markdown workspaces (P07; FR-017–FR-022; SC-11–SC-15)

**Contract:** [contracts/markdown-panes.md](contracts/markdown-panes.md). This phase follows Explorer integration (P06) and precedes native Pi (P08). It extends the existing tab/split owners; it does not add another global editor or tab store.

**Independent test:** Real Chrome and Edge, isolated temporary root, two distinct Markdown files plus the same file open in two panes; 1/2/3 panes, all three modes, tabs, stale same-file save and actual scroll input.

- [ ] T036 [US8] Characterize and define stable identity/state ownership in `static/gallery_tabs.js` and `static/gallery_split.js`: per-tab `tabId`, per-pane UUID `paneInstanceId`, ordered 1–3 pane IDs, activePaneId, documentId and pane generation. Extend `tests/test_gallery_tabs_frontend.py` and `tests/test_gallery_split_frontend.py`; preserve current tab and A/B state and refresh compatibility. [FR-017, FR-022; SC-11, SC-13]
- [ ] T037 [US8] Isolate Markdown mode and editor state in `static/markdown_visual_shell.js` and `static/markdown_paged_editor.js`: Preview/Edit visually/Source, document path/revision, editor instance, draft, undo/history, caret/selection, focus and per-container horizontal/vertical scroll. Add focused tests under `tests/test_markdown_pane_state.py` and extend `tests/test_md_mode_switch_e2e.py`; no cross-pane save or focus. Characterize AGENTS.md v9.24, Spec003 and current write semantics before altering any legacy behavior. [FR-017, FR-018; SC-11, SC-15]
- [ ] T038 [US8] Add pane lifecycle and async generation fencing to existing tab/split/editor modules: open/switch/back/forward/resize/close/reopen, stale fetch/render/diff/save response, focus restoration and tab refresh. Add `tests/test_markdown_pane_lifecycle.py`; delayed responses must match tabId, paneInstanceId, documentId, generation and expected revision or be discarded. [FR-018, FR-020, FR-022; SC-13]
- [ ] T039 [US8] Extend `lantern/live_markdown.py` and `lantern/http/routes/markdown.py` with optional validated pane identity for GET/write/patch/save/accept-hunk/discard. Store pane drafts under document-scoped `md_temp` pane namespace; keep accepted baseline shared and legacy no-pane route compatible. Add `tests/test_live_markdown_panes.py` and `tests/test_markdown_panes_http.py` for distinct drafts, same-file concurrency, stale source revision 409, unchanged original bytes, preserved drafts and discard isolation. [FR-019, FR-020; SC-11, SC-13, SC-15]
- [ ] T040 [US8] Build `tests/test_markdown_panes_e2e.py` as real user E2E for 1/2/3 panes and tab combinations with two distinct .md files and one same-file pair; all three modes per pane; 320/390px and desktop; actual wheel/touch/keyboard, nested horizontal/vertical scrolling and restored offsets. Reproduce existing scroll issue with numeric before/after scrollTop/scrollLeft and container IDs. Use real Chrome and Edge; record browser versions, screenshots/video/traces, console/network errors, exact SHA and isolated root/cache/work/session/port. DOM-only tests are not acceptance. [FR-021, FR-022; SC-11, SC-12, SC-14]
- [ ] T041 [US8] Run the existing Markdown source-mapping, roundtrip, draft/diff, save-only, editor and Pi/terminal compatibility suites against the integrated pane implementation. Measure resource/lifecycle cleanup for the required 1–3 panes and detect leaked editors/listeners/timers. Audit global Terminal/LanternBot target pinning so in-flight work cannot retarget on focus change. Update evidence ledger and analyze traceability; no performance threshold is invented without owner ratification. [FR-020–FR-022; SC-13–SC-15]

**Gate US8:** No task is accepted by unit/DOM tests alone. T039 requires stale 409 with both drafts preserved. T040 requires real Chrome/Edge interactions and artifacts. Missing real browser evidence is BLOCKED/UNVERIFIED.

## Phase 8 — US6: Native Pi TUI/session migration (P1; DEC-001 blocking)

**Independent test:** Real installed Pi in isolated PTY, extension custom UI, CJK IME, two independent sessions and reload while tool runs.

- [ ] T024 [US6] Audit `lantern/pi_chat.py` RPC `--mode rpc`, `lantern/agent/{runtime,session,context,turn}`, `lantern/terminal.py`, `lantern/ws.py`, `static/chatbot.js` versus `specs/004-pi-native-harness/spec.md`; add native compatibility characterization without weakening existing RPC tests. [FR-009–011; SC-07]
- [ ] T025 [US6] Verify `pi.cmd` or host-native Pi executable, extension model/skills API, ANSI replay feasibility using an isolated fake/native PTY harness; write `tests/test_pi_native_tui_contract.py` before adapting transport. [FR-009, FR-011; SC-07]
- [ ] T026 [US6] Implement native Pi session registry with opaque sessionId, distinct per-tab attach, one writer/resize owner and generation-safe PTY lifecycle, using existing terminal/WS service and Pi-native session file rather than a new proprietary transcript. [FR-009, FR-010; SC-07]
- [ ] T027 [US6] Bind root-validated context and Pi-owned model/provider, skill, extension and custom UI to actual terminal stream; do not inject commands as keyboard text or rewrite user's Markdown outside Pi tools and CAS/diff system. [FR-009–012; SC-07]
- [ ] T028 [US6] Add/verify browser UI native terminal attach/detach/resize/reconnect while preserving working RPC access during approved transition; no TUI exposure on LAN without separate permission. [FR-009, FR-010, FR-013; SC-07]
- [ ] T029 [US6] Run at least 12 real native Pi parity rows from `contracts/pi-session.md` (including extension custom UI/IME, Ctrl+C, two sessions, reconnect and /new) plus `tests/test_pi_tui_e2e.py`, `tests/test_pi_reconnect_e2e.py`, Markdown/terminal tests. Log each individual PASS/FAIL/BLOCKED. [FR-009–012; SC-07]

**Gate US6:** DEC-001 ratified and actual >=12 native parity scenarios proven; RPC-only tests are explicitly insufficient.

## Phase 9 — US7: Native platform and release evidence (P1)

**Independent test:** Exact source SHA passes required unit/contract/E2E in Windows/Ubuntu/macOS and real WebKit.

- [ ] T030 [P] [US7] Extend `.github/workflows/ci.yml` to explicit Windows, Ubuntu and macOS runtime lanes; install compatible interpreters and browser engines, enforce required vs opt-in test policy; do not count YAML as execution. [FR-014, FR-015; SC-09]
- [ ] T031 [US7] Run native OS filesystem watcher/symlink/NFC-NFD/stat/SQLite/copy-move/PTY tests in separate temp roots; store host, filesystem, command, SHA and results in evidence ledger. [FR-003, FR-004, FR-007, FR-014; SC-03, SC-05, SC-09]
- [ ] T032 [US7] Run actual WebKit/Safari browser tests on supported host, plus Windows Chrome/Edge and responsive keyboard/touch flows; no simulated Safari PASS. [FR-005, FR-014; SC-08]
- [ ] T033 [US7] Run full locked Python/Node CI plus Markdown/source/CAS, terminal, API/WS, crop, Pi session and search benchmarks; classify every FAIL/SKIP/BLOCKED and compare baseline regression. [FR-003–005, FR-011, FR-012, FR-015; SC-02, SC-09]
- [ ] T034 [US7] Perform security and root containment review of `lantern/http/routes/app.py`, `lantern/http/routes/files.py`, `lantern/files/` and native Pi connection boundary; document risk of legacy /api/config writes without unapproved behavior change. [FR-004, FR-013; SC-03, SC-10]
- [ ] T035 [US7] Reconcile all 22 FR and 15 SC in `specs/005-lantern-upgrade-convergence/analysis.md` and actual `docs/LANTERN_UPGRADE_EVIDENCE_2026-12-04.md`; independent review, actual clean release candidate, explicit owner approval before rebase/merge/deploy. [FR-015, FR-016; SC-10]

## Parallel opportunities

- [P] T003, T009, T014, T018 and T030 may be prepared independently **only when their file paths are not being edited by another worker**.
- `gallery_app.js`, `gallery.css`, `views.py` are shared integration points; serialize T012/T016/T020 and re-run combined browser suite.
- T004 decision gates T025–T029; T031–T035 depends on integrated code and relevant available native runners.

## P01 continuation checkpoint — 2026-12-09 (G6)

- T001 PARTIAL / OPEN: fresh HEAD, dirty paths, process boundaries and hashes captured; all pre-existing source ownership is not attributed. Original PLAN inventory count delta (65 to 66 untracked) is explained by the one new PLAN-authored `contracts/markdown-panes.md`; do not call it concurrent source drift. No checkbox.
- T002 FAIL / OPEN: fresh Turn 5 rerun executed 26 tests, 25 PASS, 1 FAIL in frozen `chat_asset` SHA oracle (`c0d1e171...` actual vs `b38fde99...` expected). The expected B38F hash matches `static/chatbot.js` at oracle-refresh commit `f241c8c` (2026-11-22); committed `819fd2c` (2026-12-04) subsequently changed that asset, and current `HEAD` has the same C0D1 hash as `819fd2c`. `static/chatbot.js` is clean in the worktree; this is committed asset drift, not a T003 edit. The frozen oracle remains unchanged and the failure is not waived; owner decision is needed before refreshing the compatibility baseline. Raw log `.test-artifacts/lantern-spec005-p01-continuation-20261209/t002-full-turn5.log`.
- T003 pre-fix baseline (PLAN turn 2): real Chrome 158.0.8127.108 and Edge 158.0.4370.61 reproduced Back restoration failure (anchor delta 20,436 px) and a separate wheel-root defect caused by `body { overflow:hidden }` at `static/gallery.css:27`. These findings were independently rechecked in TEST turn 1. The defects were subsequently repaired by DEV turn 2 and independently verified 20/20 in TEST turn 2; see the next bullets and `verification.md`. The T003 repair subgate is PASS and REVIEW turn 1 found no blocking code defect. The task checkbox remains open until the wider HTTP/WS/browser contract and before-change baseline evidence is complete.
- T003 TEST turn 1 is the pre-fix failure baseline: it independently reproduced the +20,436px Back anchor displacement, blocked wheel input in both browsers, and blocked 390px touch. The 320px hit point missed `#grid` and keyboard was not measured at that time. Its artifacts remain under `chrome-turn1/`, `edge-turn1/`, `mobile-chrome-turn1/`, `mobile-edge-turn1/` and the `*-turn1.json` logs. TEST turn 2 supersedes these failures with independent post-fix 20/20 PASS; retain turn 1 as before-change evidence.
- T003 DEV/TEST turn 2: DEV changed only `static/gallery.css`, `static/gallery_app.js` and `tests/test_list_refresh_e2e.py` for scroll root, sticky header, Back/Forward restore and isolated browser cleanup. TEST independently verified 20/20 real Chrome/Edge desktop/mobile cases: wheel +900px, PageDown +743px, ArrowDown +120px, touch +280/+575px Chrome and +336/+513px Edge at 390/320 widths; modal background lock/content scroll; toolbar Back/native Back/Forward/repeated history anchor delta 0px, 500 items and cache scroll equality. 25 listing/search tests PASS; py_compile, node --check and diff-check PASS. 20 JSONs have zero console/page/HTTP/network errors, each with screenshot and trace. No video in turn 2. Exact file hashes and test-scope fingerprint are in verification.md. T003 repair subgate PASS and REVIEW turn 1 PASS; the broader T003 task remains unchecked pending contract-baseline completion.
- T003 TEST turn 3: HTTP/WS/Markdown/terminal contract subset ran 168 tests, 167 PASS, 0 FAIL, 0 ERROR, 1 SKIP (Windows symlink privilege). The legacy Markdown E2E suite ran 67 methods: 10 PASS, 22 FAIL, 31 ERROR, 4 SKIP, plus one VisualMarkdownBrowserE2E teardown ERROR. Many assertions are stale against AGENTS.md v9.24: they expect real `.md` writes before Ctrl+S or `.ProseMirror`/Milkdown instead of `.user_draft.md` and the DOCX hybrid `.md-docx-studio`/`.md-docx-surface`. One current DOCX/userDraft Edge E2E independently passes 1/1. External-change diff/partial-accept, IME, large-document/paged and cleanup failures remain inconclusive and need current-contract replacement tests. See `verification.md`. T003 remains OPEN; route DEV for test-only modernization and targeted current-contract regression coverage, not production feature changes.
- T003 DEV turn 3: DEV corrected two stale Source-mode tests to assert `.user_draft.md` persistence before Ctrl+S and real `.md` acceptance afterward. Both targeted Edge tests PASS 1/1; current DOCX/userDraft smoke also PASS 1/1. No production source changed. Markdown fixture still hardcodes Edge and lacks run metadata/trace/cleanup records; the mode test does not yet assert save response or draft removal. Next DEV slice is limited to instrumenting the current-contract fixture, supporting Chrome and Edge, and closing those exact assertion gaps. T003 remains OPEN.
- T003 DEV/TEST turn 4: two current-contract methods now verify Source userDraft and DOCX hybrid userDraft lifecycle. Independent real Edge 158.0.4370.61 and Chrome 158.0.8127.108 runs: 4/4 PASS, 0 skips/errors/failures. All four metadata records match source SHA `78731f14d6bfd69a65263da62bcffa18d70cbc1e` and canonical 81-file fingerprint `947165287339ce1fbf9b206d5539d93df15e7d9ce23d89926879d83d8b2d9876`; 4/4 screenshots/traces and 4/4 cleanup records verified, zero browser/network/HTTP errors. Exact logs, artifact hashes and cleanup evidence in `verification.md`. T003 remains OPEN: full three-mode workflow, legacy current-contract replacements, external edit/mixed-EOL/IME/paged/crop/table and broader file operation E2E remain NOT_MEASURED. Next TEST should run the existing 29-method `tests.test_list_refresh_e2e.ListRefreshE2E` class on real Chrome and Edge with unique artifact directories to baseline Quick Look/open, rename/delete, mkdir/upload, navigation/history, refresh and async listing behavior; move/undo remain NOT_MEASURED.
- T004 OPEN: DEC-001 requires explicit owner decision; native Pi PTY/TUI remains binding and RPC is compatibility only. No approval inferred.
- Canonical 78-file dirty-manifest algorithm is recorded in `verification.md`; final digest is recorded in ignored `PLAN_turn6.md` and verified against ignored manifest file `dirty-manifest-turn6.txt`.
- No source changes, commit, service action or task checkbox change in this PLAN turn.

## MVP and stop conditions

- **MVP 1:** T001–T013 produces reliable listing and Favorites.
- **MVP 2:** T014–T023 yields bounded correct Properties, Settings and responsive File Manager.
- **MVP 3:** T024–T029 produces actual native Pi parity after owner decision.
- **Release:** T030–T035 plus all mandatory tests and owner signoff. Missing macOS/WebKit/Pi verification -> BLOCKED.
## Implementation checkpoint — 2026-12-05, G6, HEAD 78731f1

- T001–T003: PARTIAL. Confirmed host DESKTOP-B5E4IUE, dirty branch ahead 39, no destructive Git action; Windows focused baseline executed. No full live-process ownership inventory or complete contract baseline yet. Do not check boxes.
- T005/T006: existing Listing/Search code characterized, no new 2,000-entry browser run yet. Keep OPEN.
- T009–T013: PARTIAL implementation. New static/gallery_favorites.js v1 store, server-rendered drawer/menu, app rename/delete/queued-move integration, responsive CSS and 3/3 Node/Python contract tests. Root scoping now uses an opaque SHA-256-derived APP.rootId (24 hex), pending browser proof; missing real Chrome/Edge reload/touch E2E, keep OPEN.
- T014–T017: PARTIAL. Added tests/test_properties_service.py (2 PASS Windows), additive timestamp and partial count fields and stale-response-safe modal. HTTP 403/404 and native ext4/APFS evidence remain OPEN.
- DEC-001 remains owner-gated. No task marked [x] from incomplete acceptance.
- Regression: 42-test baseline = 41 PASS, 1 FAIL (pre-existing frozen chatbot.js SHA mismatch); separate 59-test File Manager/Operations = 58 PASS, 1 SKIP; new targeted 14/14 PASS.
## Implementation checkpoint 2 — 2026-12-05, G6 (same HEAD 78731f1)

- T009–T013 Favorites: Node contract 3/3, real Chrome and Edge E2E 2/2 per browser (including Settings); isolated server, reload, external missing file, removal, viewport 390px and 44px control. Added canonical-root-derived APP.rootId and versioned envelope updatedAt. Still requires complete rename/move browser scenario, inaccessible storage/device-root switching and 320px interaction checklist; remains PARTIAL, unchecked.
- T018–T021 Settings: implemented static/gallery_settings.js and migration tests/tests.test_gallery_settings_frontend (2/2), moved UI preference writes from per-key localStorage + implicit /api/config POST to one typed v1 client envelope, added options status, server host APIs remain unchanged. Chrome/Edge independent 320px E2E confirms persisted view and no YAML change. API LAN nonlocal denial has not been newly run; unchecked.
- Combined unit/integration command in verification.md: 90 run, 89 PASS, 1 SKIP, no FAIL. Actual Chrome and Edge: 2/2 each; logs recorded. Known frozen chatbot.js oracle SHA mismatch remains separately recorded, not included in green 90 run.
- T014–T017 Properties remains PARTIAL pending native Linux/macOS and HTTP contract; all release checkboxes remain open.
## CI failure checkpoint — 2026-12-05 (G6)

- T033 full default CI was executed: 689 tests, 539 PASS, 1 FAIL, 1 ERROR, 148 SKIP. FAIL is the pre-existing frozen chatbot.js SHA oracle mismatch, ERROR is Pi RPC get_available_models timeout at test_v792_stress_and_upgrades multi-tab test. Full CI remains FAILED, and T033 remains unchecked.
- Isolated rerun of that multi-tab case: 1 FAIL (25 switch latency 7057.0ms > 2500ms threshold), 52.650s total. Distinct observed symptom; not treated as PASS/flaky skip. Pi stability/latency is a blocker for T024+ and full CI.
- CI JavaScript syntax and 57 Python module compilation were PASS. Logs: .test-artifacts/upgrade_full_ci.log, .test-artifacts/pi_multitab_repro.log.

## P01 DEV turn 4 - T002 narrow frozen-oracle reconciliation, G6 2026-12-16

- The existing uncommitted `tests/test_app_http_contract.py` hunk was reviewed and verified (not attributed to this DEV turn). It preserves the frozen B38F oracle value, pins the current `static/chatbot.js` SHA to the exact C0D1 blob from intentional commit `819fd2ce02a2d5eb33e345a839427f2de0a1f84a`, and still exact-compares all other response fields plus all non-hash `chat_asset` fields. The fixture and production asset were not changed.
- Focused oracle method: 1/1 PASS. Exact T002 26-test suite (`tests.test_listing_service`, `tests.test_listing_http`, `tests.test_search_service`, `tests.test_search_watcher`, `tests.test_app_http_contract`): 26/26 PASS. Logs/output were captured in the DEV turn 4 tool execution; exact rationale and hashes are in `verification.md`.
- T002 DEV verification PASS; independent TEST and REVIEW remain required. No checkbox marked complete.