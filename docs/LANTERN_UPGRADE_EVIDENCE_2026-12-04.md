# Lantern Main + Pi Cross-Platform Upgrade Evidence Ledger

Updated: 2026-12-04 (Asia/Tokyo)

## Branch and baseline identity

| Item | Evidence |
|---|---|
| Branch | `feat/lantern-main-pi-cross-platform` |
| Worktree | `E:\git-project\lantern\.wt\lantern-main-pi-cross-platform` |
| Fetched `origin/main` / branch base | `25f2f23ef6eca2cb723d8d91ff7ac16ed9fd2d4e` |
| Merge-base invariant | `merge-base(HEAD, origin/main) = 25f2f23ef6eca2cb723d8d91ff7ac16ed9fd2d4e` |
| Parity reference | `safety/file-manager-arke-parity-pre-rebase` / `865ab1502cb7e93e16eca6db12814efadb3c95d0` |
| Parity replay check | `865ab15` is not an ancestor of the candidate branch (`git merge-base --is-ancestor` exit 1) |
| Existing conflicted root | Observed and left untouched; no reset, stash, clean, deletion, or conflict resolution performed |
| Protected local paths | `.runtime/`, `lantern_plugin/`, old worktrees and reference branches left untouched |
| Comparison endpoints observed | `9998` and `9999` listeners present before candidate startup; no existing process restarted |

## Toolchain

| Tool | Version / result |
|---|---|
| Host | Windows (current execution host) |
| Python on PATH | `3.14.1` |
| Project requirement | `>=3.12`; CI pins `3.12.10` |
| uv | `0.11.8` |
| Node | `22.22.2` |
| npm | `11.17.0` |
| Pi CLI | `1.7.0` |

## Baseline test ledger

| Gate | Command / evidence | Result | Classification |
|---|---|---|---|
| Clean worktree | `git status --short --branch` | PASS | Baseline |
| Unit/full discovery | `uv run --locked --with pillow --with playwright python scripts/run_ci.py` | 508 run: 362 pass, 144 opt-in skip, 2 fail | Baseline failures classified below |
| Pi/LanternBot focused | `uv run --locked python -m unittest -v tests.test_bot_config tests.test_bot_usage tests.test_chat_ui tests.test_pi_chat tests.test_pi_chat_ws tests.test_pi_reconnect_e2e tests.test_pi_sessions tests.test_pi_tui_e2e tests.test_pi_working_copy_guard tests.test_pi_ws_contract` | PASS: 97 run, 89 pass, 8 opt-in skip | Windows baseline |
| File Manager | Full discovery with Pillow installed | PASS for File Manager tests; no File Manager failure/error | Windows baseline |
| Browser mandatory cases | Exact CI browser selection from `.github/workflows/ci.yml` | PASS: 52 run, 52 pass, 0 fail/error/skip in 457.929s | Windows Chromium + real Edge baseline |
| JavaScript syntax + Python compile | `scripts/run_ci.py` stages 1-2 | PASS | Windows baseline |
| Full CI runner | Same full discovery command | FAIL: 2 pre-existing failures, 0 errors | Baseline classification |
| Candidate port 9995 | `uv run --locked main.py --config .test-artifacts/upgrade-2026-12-04/candidate-9995.yaml` | PASS: `/api/info` and empty-root `/api/list` return 200 | Isolated loopback runtime; 9998/9999 remained available |

### Baseline failure classification

1. `tests.test_app_http_contract.AppHttpContractTests.test_refactor_matches_frozen_legacy_server_oracle` — pre-existing fixture drift: the current `static/chatbot.js` SHA-256 is `ca013027...`, while the frozen legacy oracle expects `b38fde99...`. HTTP status/content headers remain equal.
2. `tests.test_v792_stress_and_upgrades.V792StressAndUpgradesTests.test_lanbot_multi_tab_newchat_no_ghost_sessions_and_2level_fork_tree` — pre-existing performance failure: 25 session switches took `6957.7 ms` against the `<2500 ms` assertion.

Raw logs are written under ignored `.test-artifacts/upgrade-2026-12-04/`; durable conclusions and exact commands are recorded here.

## Feature evidence

Status vocabulary: `NOT_STARTED`, `IN_PROGRESS`, `BLOCKED`, `DONE`, `DROPPED_WITH_REASON`.

| Area | Status | Implementation / API | Test evidence | OS/browser evidence | Performance / limitations |
|---|---|---|---|---|---|
| Phase A clean baseline | DONE | Isolated branch/worktree from latest fetched `origin/main`; candidate on 9995 | Full + Pi + mandatory browser baselines recorded | Windows host, Chromium and real Edge | Full baseline has 2 classified pre-existing failures; Linux/macOS remain later matrix gates |
| Pi runtime split | IN_PROGRESS | Extracted `PendingRequestRegistry`, `PiEventDecoder`, `PiTransport`, `PiProcessSupervisor`, and composed `PiRuntime`; `LanternBotManager` now delegates process lifecycle, JSONL framing/decoding, response correlation, timeout ownership, serialized writes, restart and shutdown while retaining product retry/session policy | Focused runtime/manager/websocket suite 61/61 pass; Pi subsystem 130 run, 122 pass, 8 documented opt-in skips | Windows host; injected Windows/Linux/macOS lifecycle semantics, Unicode JSONL, concurrent writes, fake-Pi and websocket/session contracts | Native Linux/macOS runners and opt-in native Pi reconnect/TUI proofs remain; session/context/tool responsibilities are tracked separately |
| Pi sessions/transcripts | IN_PROGRESS | Added injectable `SessionRepository`, `SessionService`, `SessionSharingService` and `TranscriptPipeline`; centralized atomic UTF-8/LF persistence, bounded JSONL cache, scope normalization/inference, contained session discovery, Unicode rename/delete metadata, local-only shared-session registry, synchronized runtime owner/viewer bindings, message parsing, chronological tool/subagent reconstruction, deterministic RPC/local reconciliation and bounded history pagination; manager children share all four components while legacy entry points remain compatibility wrappers | Session-layer unit 23/23; focused manager/session 41/41; shared host/LAN flows 4/4; Pi/session/WebSocket subsystem 133 run, 126 pass, 7 documented opt-in skips | Windows host; injected roots/components, local/LAN scope inference, Unicode registry/content, outside/stale/LAN-path filtering, CRLF repair, legacy surrogate sizing and shared runtime isolation covered | Native Linux/macOS runners and opt-in native Pi reconnect/TUI proofs remain; manager still owns runtime selection/creation policy by design |
| Pi context/tools/skills/MCP/model/subagent | IN_PROGRESS | Added injectable `ContextBuilder` and per-runtime `TurnController`; centralized root-contained Unicode context, prompt/history hydration, atomic turn admission/identity, stale-lock recovery, streaming state, abort/reset and FIFO steer ownership while preserving manager compatibility facades | Turn/context focused 26/26; broad Pi/session/multi-tab/Markdown subsystem 193 run, 185 pass, 8 documented opt-in skips | Windows host; Unicode/special paths, traversal rejection, concurrent single-winner admission, scope isolation, preparation-failure recovery, slash-command bypass and Markdown flows covered | Native Linux/macOS runners remain pending; skills, MCP, model, canonical tool/subagent event ownership and further manager decomposition remain open |
| Browse/navigation/pagination/cache | NOT_STARTED | Current-main behavior to characterize first | None | None | None |
| Large-folder performance | IN_PROGRESS | Added bounded-memory SQLite crawl, batched transactions and indexed recursive pagination; reproducible benchmark tool covers real trees and synthetic metadata | Search/index focused 27/27; File Manager/Gallery subsystem 72 run, 70 pass, 2 documented skips | Windows 11 host; native Linux/macOS datasets remain pending | 10,100 real entries: 17.85 s crawl, 0.591 MiB Python peak, 5.20 MiB DB; warm indexed search p50 23.33 ms versus 259.71 ms filesystem traversal. 100k synthetic rows: 24.90 s insert, warm p50 147.02 ms, 38.01 MiB DB |
| Unicode/special paths | IN_PROGRESS | Added `lantern.files.PathPolicy`; separated decoded logical paths from URL paths; centralized containment, symlink escape checks, staging prefixes, exact URL encoding and Windows destination rules | Red: 9 failures + 1 error before delegation; green: 15 focused tests (14 pass, 1 Windows symlink privilege skip); File Manager subsystem: 69 pass, 2 documented skips | Windows host; Windows/Linux/macOS semantics exercised by injected platform policy | Actual Linux/macOS filesystem and NFC/NFD volume evidence still pending |
| Create/edit/save/rename | IN_PROGRESS | Added `FileMutationService`; FileService and HTTP routes now delegate exclusive Unicode-safe file/folder creation, exact-revision text CAS, lexical destination validation, case-only rename through hidden operation staging, and transactional batch rename swaps/cycles with rollback; plain-text editor now carries revisions while legacy save requests remain CAS-protected | Mutation unit 8/8; live HTTP 2/2; focused path/mutation 26 run, 25 pass, 1 Windows symlink-privilege skip; subsystem 43 run, 42 pass, 1 documented skip | Windows host with real HTTP/filesystem behavior; Windows/Linux/macOS filename policies remain injected; Unicode/Japanese/emoji paths, CRLF+BOM, stale LAN-client save, case-only spelling and protected config destinations covered | Native Linux/macOS filesystem gates, adversarial external-process destination races, queued move execution and mobile editor evidence remain open |
| Copy/move/overwrite safety | IN_PROGRESS | Hardened chunked-upload publication receipts; added staged copy and move publication with durable same-directory manifests/backups, overwrite rollback, self-nesting/overlapping-source rejection, symlink avoidance, persistent progress and post-commit search/working-copy notifications; Gallery clipboard copy/move now submits to the durable queue instead of synchronous request-bound endpoints | Operation queue unit 14/14; HTTP operation 4/4; operation-center focused 20/20; full Gallery/Explorer 34/34; upload receipt stress 20/20 | Windows 11 real filesystem plus Chrome and Windows Edge; desktop and mobile Chromium viewports 390x844 and 320x700 pass | Native Linux/macOS gates, actual WebKit/Safari execution and adversarial external-process destination races remain pending |
| Operation queue/progress/recovery | IN_PROGRESS | Added SQLite `OperationRepository`, bounded `OperationManager`, staged copy and transactional move executors, durable FIFO/history, byte/item progress, pause/resume/cancel/retry, persistent conflicts and recovery; modular `gallery_operations.js` exposes polling, progress, conflict and control UI with stale-response rejection and bounded backoff | Queue 14/14; HTTP 4/4; UI contract/state-machine 2/2; live JS 1/1; full Gallery/Explorer 34/34 | Windows host; Chrome and real Edge desktop/mobile E2E, 44px touch targets and full-width mobile operation sheet verified | Active process restart still requires explicit retry; native Linux/macOS and actual WebKit/Safari remain pending |
| Conflict handling | IN_PROGRESS | Text saves return revision-aware 409 conflicts; rename/batch rename reject duplicate targets and roll back staged work; queued copy/move persist ask/overwrite/rename/skip decisions; operation center exposes touch-accessible Overwrite, Keep both and Skip actions | Mutation 8/8; queue 14/14; HTTP 4/4; UI contract/state-machine 2/2; persisted copy/move wait/resolve and unchanged-source/target checks pass | Windows host; real Chrome/Edge queue flow and mobile panel geometry verified | Native Linux/macOS conflict gates and actual WebKit/Safari remain open |
| Watcher | IN_PROGRESS | Added `SearchIndexWatcher` with cross-platform watchdog adapter, canonical create/modify/delete/move hints, debounce/coalescing, internal/excluded-path filtering and periodic reconciliation fallback | 5 watcher tests pass, including live observer create/rename/delete convergence; missed-event reconciliation regression passes | Native Windows observer verified; raw event-count parity is intentionally not asserted | Native Linux/macOS watcher gates remain pending; reconciliation is authoritative when watcher startup/events fail |
| Network/error boundaries | IN_PROGRESS | Operation center uses abortable requests, monotonic request sequencing, stale-result rejection, exponential polling backoff, offline/online refresh, visible stale/error state and terminal event isolation | UI contract/state-machine 2/2, including injected network failure and stale state; live JS 1/1; full Gallery/Explorer 34/34 | Chrome and Windows Edge real-browser pass; mobile Chromium viewports pass | Broader API retry taxonomy, offline mutation replay and actual WebKit/Safari evidence remain pending |
| Quick Look/preview | IN_PROGRESS | Added modular `gallery_quicklook.js` with bounded text range previews, PDF/plugin iframes, media delegation, request cancellation, focus restoration, Space/Escape handling and a touch-accessible modal; selection bar and context actions now provide non-hover preview entry points | Quick Look contract/state machine 2/2; focused tab/operation/live-JS 9/9; Gallery/Explorer subsystem 40 run, 39 pass, 1 documented environment skip | Windows Chrome and real Edge desktop plus 390x844 and 320x700 mobile Chromium viewports pass; text selection action, raw range fetch, modal geometry and 44px close target verified | Actual WebKit/Safari and iPhone-sized WebKit execution remain open because Playwright/WebKit is not installed; richer format-specific renderers remain plugin-dependent |
| Selection | IN_PROGRESS | Added modular `SelectionModel` shared by click, Ctrl/Cmd toggle, Shift range, keyboard cursor/range movement, Select All and action bars; cards expose listbox/option ARIA state and roving focus; touch/pen long-press selects and opens actions without swallowing later unrelated clicks | Selection contract/state-machine 2/2; live production JS 1/1; Gallery/Explorer 34 run, 33 pass, 1 documented no-browser skip; explicit Chrome 1/1 and Windows Edge 1/1 | Windows Chrome and real Edge desktop plus 390x844 and 320x700 Chromium viewports; actual 44px checkbox geometry, ARIA selection, keyboard range and touch long-press verified | Native Linux/macOS browser gates and actual WebKit/Safari/iPhone-sized WebKit remain pending |
| Context menu | IN_PROGRESS | Existing pointer menu now has keyboard `ContextMenu`/Shift+F10 entry, roving-focus target selection, touch/pen long-press entry and the mobile selection More action; all menu buttons retain 44px touch targets | Selection contract/state-machine 2/2; Chrome 1/1; Windows Edge 1/1 | Desktop keyboard and touch-pointer flows verified in Chrome/Edge; mobile control geometry verified at 390x844 and 320x700 | Full menu-command audit, native WebKit/Safari and screen-reader matrix remain open |
| Drag/drop | IN_PROGRESS | Added modular versioned logical-path drag payloads shared by cards, tree rows and the other split pane; Ctrl/Cmd/Alt copy vs default move uses the durable operation queue, rejects same-target/self-nesting/same-parent moves, preserves external OS-file upload drops, and keeps touch users on long-press plus copy/cut/paste actions. Chat attachments use a separate MIME and no longer overwrite File Manager payloads | Drag/drop + chat focused 7/7; split/browser focused 12/12; Gallery/Explorer 35 run, 33 pass, 2 documented skips; Chrome E2E 1/1; Windows Edge E2E 1/1 | Windows Chrome and real Edge desktop verify card/tree/split-pane transfers; full E2E also covers 390x844 and 320x700 Chromium touch alternatives | Actual WebKit/Safari and native Linux/macOS browser execution remain open |
| Tabs | IN_PROGRESS | Added modular `gallery_tabs.js`; session-scoped tabs persist independent path, navigation history/index, search, recursion depth, sort, layout, Explorer/Gallery mode, media filter, hidden visibility and scroll state. Context-menu folders can open in a new tab. Workspaces were not ported. Tab transitions commit only after restore succeeds and roll back partial UI state on open/switch/close failures | Tab state/contract 2/2; operation + tab focused 5/5; live production JS 1/1; Gallery/Explorer subsystem 38 run, 37 pass, 1 documented environment skip | Windows Chrome and real Edge desktop plus Android-sized 390x844 and 320x700 Chromium viewports pass; mobile select/new/duplicate/close controls are >=44px | Actual WebKit/Safari and iPhone-sized WebKit execution remain pending because no WebKit runner/package is installed; native Linux/macOS browser gates remain open |
| Split panes | IN_PROGRESS | Added modular `gallery_split.js` with versioned session persistence; Pane B owns independent path/history/sort/view/search/selection/scroll state, desktop side-by-side layout, narrow-phone A/B switcher, open/swap/close/open-in-other actions, internal drop target and copy/move through the durable operation queue | Split/state + dependent browser modules 12/12; Gallery/Explorer 35 run, 33 pass, 2 documented environment skips; Chrome E2E 1/1; Windows Edge E2E 1/1 | Windows Chrome and real Edge verify desktop dual-pane geometry, independent navigation, copy button, primary-to-secondary drag copy, swap, close, reload state and 390x844 phone switching with >=44px controls | Native Linux/macOS browser execution and actual WebKit/Safari/iPhone-sized WebKit remain pending |
| Search/index | IN_PROGRESS | Added modular `SQLiteMetadataIndex`, `SearchIndexService` and `SearchIndexWatcher`; persistent versioned schema, NFC+casefold search values, exact logical identity, scopes/filters/sort/pagination, cancellation, corruption recovery, watcher + mutation updates, periodic reconciliation and graceful shutdown | 27/27 focused; 72 subsystem run, 70 pass, 2 documented skips; full post-change Gallery/Explorer 34/34 | Windows 11 live watchdog, live JS, Chrome and real Edge; Android-sized Chromium viewports pass | 10k/100k benchmark recorded; native Linux/macOS and actual WebKit/Safari still required; broad substring LIKE remains O(n) |
| Favorites | NOT_STARTED | Persistence/versioning planned | None | None | None |
| Properties | NOT_STARTED | Cross-platform metadata contract planned | None | None | None |
| Settings | NOT_STARTED | Versioned persistence and mobile UI planned | None | None | None |

## Milestone log

### 2026-12-04 — clean branch/worktree created

- Fetched `origin/main`; recorded full SHA.
- Created `feat/lantern-main-pi-cross-platform` directly from `origin/main` in the required `.wt` path.
- Verified clean status, exact merge-base, and that parity commit was not replayed.
- Inspected but did not alter the conflicted root worktree or protected local/reference state.

### 2026-12-04 — Phase A baseline completed

- Pi-focused baseline: 97 tests, 89 pass, 8 documented opt-in skips.
- Full repository baseline: 508 tests, 362 pass, 144 documented opt-in skips, 2 pre-existing failures classified above, 0 errors.
- Mandatory Windows browser baseline: 52/52 pass with Chromium and real Edge, including touch crop behavior and deep-list refresh/navigation.
- Candidate started independently at `http://127.0.0.1:9995`; `/api/info` and `/api/list` verified while 9998/9999 stayed available.
- Phase A is closed; implementation begins with a tested File Manager path-policy seam.

### 2026-12-04 — File Manager path-policy vertical slice

- Reproduced the current defects before integration: traversal was silently collapsed, null bytes were accepted, operation staging paths were public, outside-root URLs were guessed, and destination names were silently rewritten.
- Added `lantern/files/path_policy.py` and delegated `FileService` URL/logical conversion, root containment, relative URL generation, destination component validation, and staging protection to it.
- Focused regression run: 15 tests, 14 pass, 1 skip because this Windows account lacks symlink creation privilege (`WinError 1314`).
- File Manager subsystem run: 69 tests pass, 2 documented skips; traversal now returns HTTP 403 while Unicode/special-character CRUD remains green.
- Raw logs: `path_policy_red.log`, `path_policy_green.log`, `path_policy_subsystem.log`, and `path_policy_file_manager.log`.

### 2026-12-04 - Pi pending-request registry vertical slice

- Added `lantern/agent/runtime/pending_requests.py` and moved Pi RPC request correlation out of `LanternBotManager`.
- The registry now owns registration, exact timeout ownership, response completion, individual failure, and atomic fail-all behavior.
- Fixed the response-at-timeout race so a completion that wins the deadline cannot be misreported as a timeout.
- Focused manager/websocket run: 31/31 pass. Broader Pi subsystem: 104 run, 96 pass, 8 documented opt-in skips, 0 failures/errors.
- Raw logs: `pending_registry_red.log`, `pending_registry_unit.log`, `pending_registry_focused.log`, and `pending_registry_pi.log`.

### 2026-12-04 — Pi event decoder vertical slice

- Reproduced the missing runtime seam first: the focused test failed because `lantern.agent.runtime.event_decoder` did not exist.
- Added `PiEventDecoder` for JSONL framing, bounded malformed-line warnings, response-frame identification and compatible text/thinking delta extraction.
- `LanternBotManager` now delegates reader decoding while retaining a small compatibility wrapper for existing callers.
- Focused run: 37/37 pass. Broader Pi subsystem: 110 run, 102 pass, 8 documented opt-in skips, 0 failures/errors.
- Raw logs: `pi_event_decoder_red.log`, `pi_event_decoder_focused.log`, and `pi_event_decoder_pi.log`.

### 2026-12-04 — Pi transport vertical slice

- Reproduced the missing transport seam first: the focused test failed because `lantern.agent.runtime.transport` did not exist.
- Added `PiTransport` as the single owner of compact Unicode-safe JSONL framing and serialized stdin writes.
- `LanternBotManager` now delegates both request/response frames and fire-and-forget control frames; request failures still remove the exact pending registration.
- Focused runtime/manager/websocket run: 43/43 pass. Broader Pi subsystem: 116 run, 108 pass, 8 documented opt-in skips, 0 failures/errors.
- Raw logs: `pi_transport_red.log`, `pi_transport_focused.log`, and `pi_transport_pi.log`.
### 2026-12-04 — Pi process supervisor vertical slice

- Reproduced the missing lifecycle seam first: the focused test failed because `lantern.agent.runtime.process_supervisor` did not exist.
- Added `PiProcessSupervisor` for UTF-8 process creation, hidden Windows startup metadata, bounded early-exit probing, Windows process-tree termination, POSIX terminate/kill fallback, and deterministic stream cleanup.
- `LanternBotManager` now delegates startup, running-state checks, restart and shutdown mechanics while retaining retry/session-repair policy.
- Focused runtime/manager/websocket run: 52/52 pass. Broader Pi subsystem: 125 run, 117 pass, 8 documented opt-in skips, 0 failures/errors.
- Raw logs: `pi_process_supervisor_red.log`, `pi_process_supervisor_unit.log`, `pi_process_supervisor_focused.log`, and `pi_process_supervisor_pi.log`.
### 2026-12-04 — Pi runtime composition vertical slice

- Reproduced the missing composition seam first: the focused test failed because `lantern.agent.runtime.runtime` did not exist.
- Added `PiRuntime` to compose process supervision, transport, event decoding and pending-request ownership without absorbing retry, session repair, model, turn or UI policy.
- Migrated `LanternBotManager` process lifecycle, reader response claiming, stream delta extraction, control sends, RPC waits, runtime-exit failure propagation, restart and shutdown through the runtime boundary.
- Added regression coverage for registration-before-send, exact timeout cleanup, send failure cleanup, fail-all wakeup, explicit IDs, malformed protocol lines, best-effort controls, lifecycle delegation and preservation of an injected empty registry.
- Focused runtime/manager/websocket suite: 61/61 pass. Pi subsystem: 130 run, 122 pass, 8 documented opt-in skips, 0 failures/errors.
- Raw logs: `pi_runtime_red.log`, `pi_runtime_focused.log`, `pi_runtime_pi.log`, and `pi_runtime_pi_full.log`.

### 2026-12-04 - Pi session repository vertical slice

- Reproduced the missing persistence seam first: `tests.test_session_repository` failed because `lantern.agent.session` did not exist.
- Added `SessionRepository` with explicit injected roots, same-directory atomic replacement, UTF-8/LF policy, transient replace retries, Unicode-safe session names, defensive JSONL caching, session-id extraction and deterministic repair.
- Routed manager persistence, name metadata, message loading and repair through the injected repository; child managers inherit the root repository. Static manager helpers remain only as compatibility entry points for existing callers.
- Added regression coverage for CRLF/trailing-newline normalization, malformed JSON, nested/direct message records, cache copy isolation/invalidation and Windows-style transient file locks.
- Tests: repository unit 10/10; manager/websocket focused 35/35; session/share/WebSocket contracts 77/77; Pi subsystem 130 run, 122 pass, 8 documented opt-in skips, 0 failures/errors.
- Raw logs: `session_repository_red.log`, `session_repository_unit.log`, `session_repository_focused.log`, `session_repository_sessions.log`, and `session_repository_pi.log`.

### 2026-12-04 - Pi transcript pipeline vertical slice

- Reproduced the missing ownership seam first: `tests.test_transcript_pipeline` failed because `lantern.agent.session.transcript` did not exist.
- Moved structured Pi message parsing and task-notification parsing out of `LanternBotManager`; added injectable `TranscriptPipeline` for chronological block reconstruction, assistant/tool-result coalescing, deterministic RPC/local reconciliation, bounded history pagination and exact full-output retrieval.
- Manager children inherit the parent transcript pipeline. Existing `_coalesce_transcript_list`, `_reconcile_transcript`, parser imports and history APIs remain compatibility entry points, avoiding a giant rewrite.
- Added regression coverage for Unicode text/thinking/tool data, tool-call/result/final-text ordering, deterministic source selection, count/byte bounds, non-destructive previews, before-index paging, exact full output and legacy UTF-16 surrogate sizing without crashes.
- Tests: transcript unit 6/6; repository/transcript/manager/WebSocket focused 41/41; v4 upgrade regression 30/30; Pi subsystem 136 run, 128 pass, 8 documented opt-in skips, 0 failures/errors.
- Raw logs: `transcript_pipeline_red.log`, `transcript_pipeline_unit.log`, `transcript_pipeline_focused.log`, `transcript_pipeline_upgrade.log`, and `transcript_pipeline_pi.log`.

### 2026-12-04 - persistent search/index and watcher vertical slice

- Reproduced the missing index boundary first: focused tests initially failed because `lantern.search.index` and `lantern.search.watcher` did not exist.
- Added a versioned persistent SQLite metadata index with exact logical paths, Unicode NFC + casefold search values, scoped/filterable paginated queries, SQL cancellation, corruption quarantine/rebuild, restart persistence, bounded-memory batched reconciliation and incremental subtree updates.
- Added `SearchIndexService` so `FileService` delegates index startup, mutation queueing, periodic reconciliation, native watcher ownership, status and deterministic shutdown instead of owning another long-lived subsystem.
- Added `SearchIndexWatcher` to normalize watchdog events into product-level upsert/remove/move hints; duplicate/raw platform events are coalesced and periodic reconciliation repairs dropped events.
- Wired create/upload/save/mkdir/rename/copy/move/archive/extract/delete mutations at the lowest responsible service/route boundary. Recursive File Manager search now uses the persistent index after readiness; zero-result queries remain index-only, while watcher hints and periodic reconciliation recover external changes without repeated full-tree scans.
- Focused search suite: 27/27 pass. File Manager/Gallery subsystem with Pillow: 72 run, 70 pass, 2 documented environment skips, 0 failures/errors. Live watchdog create/rename/delete state and live frontend JavaScript integration pass on Windows.
- Windows benchmark (`tools/benchmark_search_index.py`): 10,100 real entries crawled in 17.85 s with 0.591 MiB Python peak and 5.20 MiB SQLite file; warm indexed query p50 23.33 ms versus 259.71 ms filesystem traversal; create/rename/delete convergence 12.65/29.00/13.84 ms. 100k synthetic metadata rows inserted in 24.90 s; warm query p50 147.02 ms; database 38.01 MiB; reopen 240.55 ms.
- Raw logs: `search_watcher_red.log`, `search_index_focused.log`, `search_index_subsystem.log`, and `search_index_benchmark_windows.log`. Native Linux/macOS watcher/filesystem gates and the post-change browser matrix remain open.
- The broad Windows rerun exposed an independent upload-outcome receipt sharing race; the following vertical slice reproduces and fixes it at the publication boundary rather than hiding it in search behavior.

### 2026-12-04 - durable upload outcome receipt vertical slice

- Reproduced two Windows publication races: a concurrent reader could briefly receive `PermissionError` after atomic replacement, and `os.replace` itself could transiently fail with a sharing violation. The abort-before-publication regression exposed both under repeated execution.
- Hardened `_read_upload_outcome` with bounded retries for transient I/O/JSON visibility failures. Hardened `_write_upload_outcome` with UTF-8 write, flush + fsync, same-directory atomic replacement, bounded `PermissionError` retry, and post-publication parse/readback verification before returning.
- Preserved the existing cancellation contract: cancellation requested before the overwrite commit wins, the previous destination bytes remain unchanged, and completion returns the explicit `aborted-before-publication` state.
- Added focused regressions for transient replace denial and transient read denial. The abort/publication race passed 20/20 repeated iterations after the fix.
- Tests: receipt unit 2/2; combined path/search/watcher/File Manager/Gallery suite 78 run, 76 pass, 2 documented browser-environment skips, 0 failures/errors.
- Raw logs: `upload_receipt_stress_after_replace_retry.log` and `upload_outcome_full_subsystem_after_retry.log`.

### 2026-12-04 - Pi session service vertical slice

- Reproduced the missing orchestration seam first: `tests.test_session_service` failed because `SessionService` was not exported or implemented.
- Added `SessionService` for normalized local/LAN roots, contained path hints, direct/suffix/header-ID discovery, deterministic scope inference, Unicode-safe display-name metadata and alias removal. Persistence remains delegated to `SessionRepository`.
- `LanternBotManager` now shares the service across child managers and delegates scope directories, session lookup, rename scope/metadata and delete scope/metadata while retaining runtime switching, list presentation and UI event policy.
- Added manager regression coverage for LAN session rename and deletion with Unicode content and opaque filenames, plus service-level coverage for explicit/path/unique-ID scope selection and outside-path hint rejection.
- Tests: session-layer unit 20/20; Pi discovery 114 run, 106 pass, 8 documented opt-in skips, 0 failures/errors.
- Raw logs: `session_service_unit.log`, `session_service_focused.log`, and `session_service_pi_discovery.log`.

### 2026-12-04 - Pi session sharing service vertical slice

- Reproduced the missing ownership seam first: `tests.test_session_sharing_service` failed because `SessionSharingService` was not implemented or exported.
- Added a local-only durable registry with atomic UTF-8/LF persistence, stale/outside/LAN-path filtering and direct-session fallback, plus synchronized runtime-owner and viewer-binding maps.
- `LanternBotManager` now injects and shares this service across child managers. Existing `_shared_bots`, `_shared_bindings`, `shared_sessions()` and `_save_shared_sessions()` remain compatibility aliases/wrappers, while runtime selection and creation policy stay in the manager to avoid a giant rewrite.
- Added service regressions for Unicode registry keys, atomic share/unshare, unsafe-path rejection, owner cleanup and LAN-only unbinding; existing host/LAN share, reload, shared prompt broadcast and host-leave isolation flows remain green.
- Tests: sharing unit 3/3; focused session/manager 41/41; shared-session integration 4/4; Pi/session/WebSocket subsystem 133 run, 126 pass, 7 documented opt-in skips, 0 failures/errors.
- Raw logs: `session_sharing_unit.log`, `session_sharing_focused.log`, `session_sharing_v4.log`, and `session_sharing_pi_subsystem.log`.

### 2026-12-04 - stale Pi reader exception propagation fix

- Reproduced an unexpected decoder failure being suppressed when a stale Pi reader exited: `return` inside the reader `finally` block overrode the active exception.
- Removed control-flow exit from `finally`; stale readers still avoid mutating the replacement process, while unexpected failures remain observable instead of disappearing.
- Added a regression that replaces the process during decode and verifies the decoder error propagates without touching the replacement process.
- Tests: focused regression 1/1; session/manager focused 42/42; Pi WebSocket/reconnect/TUI/working-copy/session subsystem 66 run, 58 pass, 8 documented opt-in skips, 0 failures/errors; `py_compile -W error` clean.
- Raw logs: `pi_reader_cleanup_focused.log` and `pi_reader_cleanup_subsystem.log`.

### 2026-12-04 - Pi context builder vertical slice

- Reproduced the missing seam first: `tests.test_context_builder` failed because `lantern.agent.context.ContextBuilder` did not exist.
- Added a pure `ContextBuilder` for root-contained logical context, Unicode and special-path normalization, bounded selection/line/attachment input, duplicate attachment removal, Markdown upload/copy rejection, stable Pi prompt envelopes and bounded history hydration.
- `LanternBotManager` now injects and shares the builder across child managers. `normalize_context`, `build_prompt` and `_build_history_hydration_block` remain compatibility facades; Markdown working-copy baselines, turn locking and transport remain at their existing responsible layers.
- Regression coverage includes traversal, null-safe path conversion, Unicode folders, punctuation, attachment aliases, slash-command bypass, prompt size bounds, original-file Markdown policy and last-16-turn hydration.
- Tests: context unit 5/5; Pi/v2/v4/Markdown focused 71/71; Pi runtime/session/WebSocket subsystem 150 run, 142 pass, 8 documented opt-in skips, 0 failures/errors; `py_compile -W error` clean.
- Raw logs: `context_builder_focused.log` and `context_builder_pi_subsystem.log`.

### 2026-12-04 - Pi turn controller vertical slice

- Reproduced the missing seam first: `tests.test_turn_controller` failed because `lantern.agent.turn.TurnController` did not exist.
- Added one controller per Pi runtime for atomic turn admission, active scope/session identity, streaming/in-progress timestamps, bounded stale/orphan recovery, explicit reset/finalization and FIFO steer ownership. Child managers keep independent controllers even while sharing durable session services.
- Closed a real concurrent-prompt race by claiming the turn before context and working-copy side effects; preparation failures now release both the turn claim and any work locks. Injected controller scope must match the manager runtime scope.
- `LanternBotManager` retains compatibility properties and product orchestration, while new/fork/reset/abort/prompt/steer/summary paths delegate lifecycle state to the controller rather than duplicating mutable fields.
- Tests: controller unit 5/5; controller + manager focused 26/26; broad Pi/runtime/session/WebSocket/multi-tab/Markdown subsystem 193 run, 185 pass, 8 documented opt-in skips, 0 failures/errors; `py_compile -W error` clean.
- Raw logs: `turn_controller_focused.log` and `turn_controller_pi_subsystem.log`.

### 2026-12-04 - safe create/edit/save/rename vertical slice

- Reproduced the missing mutation boundary first: create/save/rename behavior lived in HTTP handlers, plain-text saves had no revision contract, case-only destinations were collapsed by resolved-path conversion, and batch renames could not safely swap names.
- Added `FileMutationService` for exclusive file/folder creation, lossless UTF-8/BOM/newline-preserving text snapshots and compare-and-swap saves, case-only rename through `.lantern-op-rename-*` staging, and transactional same-folder batch swaps/cycles with rollback and retained recovery artifacts only when rollback itself fails.
- Fixed `PathPolicy.destination()` to validate the resolved target while returning the requested lexical spelling, preserving case-only rename semantics on Windows and default case-insensitive macOS volumes without weakening containment or protected-config checks.
- Moved create/save/rename/batch orchestration into `FileService`; HTTP handlers now translate domain errors, return explicit 409/403 boundaries, update the persistent search index, and keep working-copy move notifications. The generic editor now sends exact revisions; legacy clients without a revision take a fresh snapshot and still publish through CAS.
- Added live HTTP regressions for Unicode/Japanese/emoji creation, legacy and revisioned saves, stale-version rejection without data loss, case-only rename, existing-target preservation, transactional batch swap and protected configuration destinations.
- Tests: mutation unit 8/8; focused path/mutation/HTTP 26 run, 25 pass, 1 Windows symlink-privilege skip; text/Markdown/security/search subsystem 43 run, 42 pass, 1 documented skip, 0 failures/errors; `py_compile` and `git diff --check` clean.
- Raw log: `file_mutation_subsystem.log`. The Pillow-dependent Gallery fixture is unavailable in this specific uv environment; no Gallery claim is added by this slice, and the earlier Pillow-enabled Gallery evidence remains separate.
- Remaining: native Linux/macOS filesystem runs, explicit external-process destination-race handling, copy/move operation persistence, pause/cancel/retry/recovery and browser/mobile editor evidence.

### 2026-12-04 - persistent copy operation queue vertical slice

- Reproduced the missing operation boundary first: copy work was request-bound and had no durable state, restart classification, byte/item progress, pause/cancel checkpoints, retry identity or persistent conflict decision.
- Added SQLite-backed `OperationRepository`, a bounded `OperationManager` worker pool and staged `CopyOperationExecutor`. Commands, progress, decisions, results, errors and retry counts survive browser disconnects and process reopen.
- Copy publication uses hidden same-directory stages plus durable manifests/backups. Recovery restores an interrupted overwrite backup and removes stages; startup marks active work interrupted and requires an explicit retry rather than guessing that an incomplete operation succeeded.
- Added operation-wide conflict preflight so an `ask` decision is reached before any source is published. HTTP endpoints now submit, poll/list, pause, resume, cancel, retry and resolve conflicts with explicit 202/200/404/409/400 boundaries.
- `FileService` owns the operation lifecycle lazily for compatibility with direct service tests; the real application starts workers explicitly and shutdown closes workers/repository before search resources.
- Tests: queue unit 8/8; live HTTP 3/3; combined operation/mutation/path/search suite 47 run, 46 pass, 1 documented Windows symlink-privilege skip; application architecture 2/2; `py_compile` and `git diff --check` clean.
- Raw logs: `operation_queue_focused.log` and `operation_queue_architecture.log`. A separate Gallery run in the current uv environment was dependency-blocked by missing Pillow and is not counted as product evidence; prior Pillow-enabled Gallery evidence remains unchanged.
- Remaining after this copy-only slice: queued move execution, operation-center desktop/touch UI, native Linux/macOS filesystem runs, and post-change browser matrix.

### 2026-12-04 - recoverable queued move vertical slice

- Reproduced the missing move boundary: `/api/move` was request-bound, move conflicts had no durable decision state, and an interrupted overwrite could leave the source, published target, backup and index/working-copy notifications inconsistent.
- Added `OperationCommand.move` and `MoveOperationExecutor`. Each move validates regular-file/directory sources, rejects symbolic links, special files, overlapping sources and self-nesting, copies to hidden same-directory staging, durably records publication/source-removal phases, and retains overwrite backups until the operation record is durably `COMPLETED`.
- Recovery rolls incomplete moves back in reverse order, restores overwritten targets, removes stages, and recognizes an all-committed manifest after process reopen so an explicit retry records completion without recopying a now-missing source. Cancel before publication preserves the source and destination.
- Added `/api/operations/move`; `FileService` now publishes search-index and Markdown working-copy move notifications only after durable completion. Failed finalization records are excluded from bounded-history pruning and retried idempotently on manager startup.
- Tests: operation queue 14/14; live HTTP 4/4; combined operation/mutation/path/search/text/architecture subsystem 76 run, 75 pass, 1 documented Windows symlink-privilege skip, 0 failures/errors; `py_compile -W error` and `git diff --check` clean.
- Raw log: `move_operation_subsystem.log`.
- Remaining: the existing browser client still uses the synchronous `/api/move` path; operation-center desktop/touch UI, native Linux/macOS filesystem gates, active automatic restart policy and post-change browser matrix remain open.

### 2026-12-04 - browser operation center vertical slice

- Migrated Gallery clipboard copy/move from synchronous `/api/copy` and `/api/move` requests to the persistent operation APIs; completion events now invalidate folder cache and refresh tree/list state only after durable terminal state.
- Added modular `static/gallery_operations.js` with list/status polling, progress, pause/resume/cancel/retry, durable conflict resolution, stale-response rejection, abortable refreshes, exponential backoff and online recovery. The desktop side panel becomes a full-width mobile bottom sheet.
- Conflict controls provide Overwrite, Keep both and Skip without hover/right-click. Real-browser checks verify the operation trigger, refresh and close controls are at least 44px and the panel remains within the CSS viewport at 390x844 and 320x700.
- Removed Pillow from Gallery test-fixture requirements by adding standard-library PNG generation and compact JPEG metadata fixtures; product behavior was not weakened or mocked.
- Tests: operation UI/HTTP/queue focused 20/20; live production JavaScript against the HTTP server 1/1; full Gallery/Explorer module 34/34; Chrome real-browser E2E 1/1; Windows Edge real-browser E2E 1/1; `node --check`, `py_compile` and `git diff --check` clean.
- Raw logs: `operation_center_focused.log`, `operation_center_live_js.log`, `operation_center_chrome_mobile.log`, `operation_center_edge_mobile.log`, and `operation_center_gallery_full_after_fixture.log`.
- Remaining: actual WebKit/Safari and iPhone-sized WebKit execution, native Linux/macOS operation execution, and automatic restart policy for actively interrupted operations.

### 2026-12-04 - Explorer tabs vertical slice

- Implemented tabs as a standalone browser module loaded before `gallery_app.js`; no Workspaces code or parity branch merge was introduced.
- Each tab owns path, bounded back/forward history, sort, view, query, recursive search depth, folders-first mode, Explorer/Gallery mode, media filter, hidden visibility and scroll positions. State is versioned in `sessionStorage`, so a browser refresh restores the current tab set without making it a server-side workspace.
- Added desktop ARIA tabs, keyboard Left/Right/Home/End/Delete controls, folder context action ?Open in Explorer tab?, and a mobile select plus new/duplicate/close actions with 44px touch targets.
- Fixed a restore-boundary defect found during review: failed open/switch/close navigation now leaves the prior active tab intact and rolls back partially applied UI state instead of committing an inconsistent model.
- Tests: tab state/contract 2/2; combined tab/operation/live-JS 5/5; Gallery/Explorer subsystem 38 run, 37 pass, 1 documented environment skip; Chrome real-browser 1/1 and Windows Edge real-browser 1/1. Both browser runs cover desktop and 390x844 / 320x700 mobile viewports.
- `node --check`, Python compile and `git diff --check` pass. Playwright/WebKit is not installed on this host (`ModuleNotFoundError`), so actual Safari/WebKit and iPhone-sized WebKit evidence remains an explicit open gate rather than being inferred from Chromium.
- Raw logs: `gallery_tabs_focused.log`, `gallery_tabs_live_node.log`, `gallery_tabs_gallery_subsystem.log`, `gallery_tabs_chrome_e2e.log`, and `gallery_tabs_edge_e2e.log`.

### 2026-12-04 - Quick Look vertical slice

- Reproduced the missing preview seam first: `tests.test_gallery_quicklook_frontend` failed because no Quick Look module or modal existed.
- Added a dedicated, cancellable Quick Look module. Images/video/audio delegate to the existing media runtime; plain text uses a bounded `Range: bytes=0-199999` fetch with Unicode-safe rendering and truncation status; PDFs and plugin-supported documents use isolated iframes.
- Added focus restoration, Space/Escape dismissal, an explicit Open-original action, selection-bar and context-menu entry points, and mobile modal geometry with 44px controls. Double-click/editor navigation remains separate.
- Real Chrome exposed a classification bug where plugin capability caused `.txt` files to bypass bounded text preview. Classification now keeps plain text in the text renderer while Markdown can use the richer plugin preview.
- Tests: Quick Look contract/state machine 2/2; focused tab/operation/live-JS 9/9; Gallery/Explorer subsystem 40 run, 39 pass, 1 documented environment skip; Chrome E2E 1/1; Windows Edge E2E 1/1. Both browser runs cover desktop, 390x844 and 320x700 mobile viewports and zero uncaught JavaScript exceptions.
- `node --check`, Python compile and `git diff --check` pass. Playwright/WebKit is not installed on this Windows host (`ModuleNotFoundError`), so Safari/WebKit and iPhone-sized WebKit remain an explicit matrix gate.
- Raw logs: `quicklook_focused.log`, `quicklook_gallery_subsystem.log`, `quicklook_chrome_e2e.log`, and `quicklook_edge_e2e.log`.

### 2026-12-04 - unified Explorer selection and touch actions

- Added `gallery_selection.js` with a single selection model for toggle, contiguous range, visible-item select-all, reconciliation, cursor-only movement and keyboard range extension. Explorer cards now expose listbox/option semantics, `aria-selected`, roving `tabindex` and an explicit keyboard cursor.
- Added desktop keyboard parity for Arrow/Home/End, Shift range, Ctrl/Cmd cursor movement, ContextMenu and Shift+F10. Existing copy, cut, paste, rename, delete, properties, Quick Look and selection-bar actions consume the same selection source.
- Added touch/pen long-press selection and context actions. The initial browser regression showed a synthetic long press could leave one global click suppressed and block a later image preview; suppression is now scoped to the originating item and expires.
- Real Chrome also exposed a CSS-specificity defect: list/detail selectors reduced the mobile selection control to 20px despite the generic 44px rule. Mobile list/detail columns now reserve a real 44x44 target and a 52px row.
- Tests: selection contract/state-machine 2/2; live production JS 1/1; Gallery/Explorer module 34 run, 33 pass, 1 documented no-browser skip; explicit Chrome E2E 1/1; explicit Windows Edge E2E 1/1; `node --check`, `py_compile` and `git diff --check` clean. Both browser runs cover desktop, 390x844 and 320x700 Chromium viewports, ARIA state, roving focus, keyboard range, long-press menu and 44px touch geometry.
- Raw logs: `gallery_selection_full_final.log`, `gallery_selection_chrome_final.log`, `gallery_selection_edge_final.log`, and `gallery_selection_live_js.log`.
- Remaining: native Linux/macOS browser execution, actual WebKit/Safari/iPhone-sized WebKit, full screen-reader verification and cross-pane drag/drop once split panes land.

### 2026-12-04 - cross-platform internal drag/drop vertical slice

- Added `gallery_dragdrop.js` as the sole File Manager logical-path drag contract. Payloads are versioned, Unicode-safe and contain decoded logical paths rather than URLs; duplicate descendants, same-target drops, self-nesting folders and no-op same-parent moves are rejected before submission.
- Folder cards and tree rows now share the same inspection/drop path. Ctrl/Cmd/Alt requests copy, default drag requests move, and accepted transfers use the persistent operation queue rather than request-bound copy/move handlers. OS file drops still delegate to the upload subsystem.
- Reproduced and fixed a real integration bug in Chrome: the document-level LanternBot attachment listener overwrote the versioned File Manager MIME with a richer unversioned array. Chat preview metadata now uses `application/x-lantern-chat-attachments`; the shared logical-path MIME remains owned by File Manager and Chat can decode either representation without mutation.
- The browser test now waits on the durable operation record instead of treating target publication as move completion. This exposed and removed a race where later operation refreshes could clear the next selection assertion.
- Touch remains an explicit alternative rather than simulated desktop drag: long-press selection and 44px copy/cut/paste/context actions cover Android-sized Chromium clients.
- Tests: drag/drop contract/state machine plus Chat MIME regression 7/7; Gallery/Explorer subsystem 41/41; real Chrome E2E 1/1; real Windows Edge E2E 1/1; `node --check`, `py_compile` and `git diff --check` clean.
- Raw logs: `gallery_dragdrop_subsystem.log`, `gallery_dragdrop_chrome.log`, and `gallery_dragdrop_edge.log`.
- Remaining: actual WebKit/Safari and iPhone-sized WebKit, native Linux/macOS browser gates, and cross-pane transfer after split panes are implemented.

### 2026-12-04 - persistent split panes vertical slice

- Reproduced the missing seam first: `tests.test_gallery_split_frontend` failed because no split-pane module or browser shell controls existed.
- Added `gallery_split.js` with a versioned `SplitPaneModel`. Pane B persists independently in `sessionStorage` and owns its own logical path, history/index, sort, view, query, selection and scroll state while sharing API, operations, preview, upload and drag contracts.
- Added desktop/tablet side-by-side layout and a narrow-phone explicit A/B switcher. All switch/copy/move/swap/close controls are at least 44px; no hover, right-click or desktop drag is required on touch.
- Open-in-other-pane works from folder and tree context menus. Cross-pane Copy/Move submits to `LanternOperations`; Pane B is also an internal drag target using the same `LanternDragDrop` payload and conflict path.
- Browser regressions exposed two timing defects in the tests rather than product code: a move target could publish before source removal completed, and terminal-operation refresh could race the next selection assertion. The E2E now waits on the authoritative operation record.
- Tests: split/state plus dependent browser modules 12/12; Gallery/Explorer 35 run, 33 pass, 2 documented environment skips; real Chrome E2E 1/1; real Windows Edge E2E 1/1; `node --check`, `py_compile` and `git diff --check` clean.
- Raw logs: `gallery_split_focused.log`, `gallery_split_full.log`, `gallery_split_chrome.log`, and `gallery_split_edge.log`.
- Remaining: actual WebKit/Safari and iPhone-sized WebKit execution plus native Linux/macOS browser lanes. These remain explicit matrix gates, not inferred from Chromium.


## Ledger restore note - 2026-12-15 18:53 JST (operator decision)

- The working-copy ledger was overwritten with 62,489 zero bytes at ~18:27 JST during a byte-error repair; zeroed file backed up as `LANTERN_UPGRADE_EVIDENCE_2026-12-04.md.zeroed-20261215-185607.bak`.
- Duong chose restore from git HEAD blob (51,833 bytes, branch feat/lantern-main-pi-cross-platform HEAD 78731f14d6bfd69a65263da62bcffa18d70cbc1e) + re-append the P01 checkpoint below.
- Accepted loss: uncommitted evidence between HEAD blob (51,833B) and pre-incident working copy (59,018B, SHA-256 74c2a43e...c48) is NOT recovered. Intended target was 62,492B SHA-256 de877a93...bb0.
- Gates unchanged: T001 PARTIAL/OPEN, T002 FAIL/OPEN, T003 PARTIAL/OPEN, T004 OPEN. No P01 DONE/P02 claim.

## P01 evidence checkpoint - 2026-12-15 (DEV successor)

- Dirty-WIP identity and historical inventory: worktree `E:\git-project\lantern\.wt\lantern-main-pi-cross-platform`, branch `feat/lantern-main-pi-cross-platform`, HEAD `78731f14d6bfd69a65263da62bcffa18d70cbc1e`; 15 modified tracked + 68 untracked = 83 paths, zero staged. The `985b3e727027d4f0834c8dd43ed9ce11338c8697c01e` fingerprint is the historical pre-document-checkpoint inventory / TEST_turn4 scope, not the current manifest: against the 81-path baseline it had 2 E2E tests added, 0 removed, 2 changed hashes (`static/gallery_app.js`, `tests/test_list_refresh_e2e.py`) and 79 unchanged. After the two checkpoint documents were appended, REVIEW_turn2 recomputed the then-current 83-record manifest as 8,827 bytes / SHA-256 `3de9f4dfd7d4d32321c0c61a8fb7df62e7f08480cbcdc34006819d8b7063db60`; its baseline delta was 2 added, 0 removed, 4 changed paths (the two checkpoint documents plus the two files above), and 77 unchanged. This REVIEW_turn2 digest is a historical pre-correction snapshot; because these documents are manifest inputs, this correction changes their hashes. PLAN_turn6 records the post-correction manifest. Attribution remains path/hunk-only; inherited ownership and safe whole-file commit scope remain unresolved. T001 PARTIAL/OPEN.
- DOCX three-mode userDraft: TEST_turn3 method `test_hybrid_draft_survives_source_preview_visual_and_explicit_save`, test SHA `cefbb86f33de6a16b7ce19f777741127c670aa2ee228cedf354477c82f790ba6`; Edge 159.0.4402.55 / port 54176 and Chrome 159.0.8154.58 / port 53099 each 1/1 PASS. Original bytes unchanged until explicit Save; draft survives Source/Preview/Visual; Save removes draft; zero browser/API errors and cleanup verified. Exact artifact hashes are in TEST_turn3.md and the two test-turn3 artifact directories.
- Explorer Move/conflict: DEV9/REVIEW9/TEST4/REVIEW10 method `test_explorer_move_and_conflict_cancel_keep_both`, test SHA `db598800edfb7a5a9db26d822956d057d1580c0db65ed43913e9972efff492e0`; Edge 159.0.4402.55 / port 53812 and Chrome 159.0.8154.58 / port 61210 each 1/1 PASS, 13 request/response pairs per browser, expected Move/Cancel/Keep-both results, byte checks, zero errors and verified cleanup. Edge IDs: Move `d7fb0442f773425b8548f87f0e9e2881`, Cancel `ab0b25ebf7b04dee9c926a74b4511b72`, Keep-both `f4f9a76ba2cd4eafa397e5fe09bbc873`. Chrome IDs: Move `355acaa590104ea68db4526b3d1f146a`, Cancel `dc248797042a4079ad2720d7fde6a900`, Keep-both `3d7fff5c43ab4554a81ddd968544dc49`. Root child set not asserted. Waiting-conflict Cancel is not rollback.
- Separate backend mid-stage rollback: TEST3 contract log SHA `cbc29f8e5a04b0b955ca39bb54779a1444c4f029864a8c846b2956bf5fbc1bcc`; 168 tests, 167 PASS, 0 FAIL, 0 ERROR, one Windows symlink-privilege SKIP; contains `test_cancelled_move_rolls_back_stage_and_preserves_source ... ok`. Not rerun here.
- Historical AUDIT_turn3 service snapshot only: 9997 no listener; 9998 PID 2316 separate gallery-explorer-chunked-upload worktree; 9999 tailscaled PID 10912; 9225 CDPA dashboard API PID 40392. Not current health. No Lantern production service restart was reported.
- Gates: T001 PARTIAL/OPEN; T002 FAIL/OPEN (frozen B38F chat_asset oracle versus committed C0D1 chatbot.js; no approved oracle update); T003 PARTIAL/OPEN (broader Markdown, 1/2/3-pane lifecycle and CAS/409, responsive/mobile/platform and WebKit/Safari remain incomplete/NOT_MEASURED); T004 OPEN (DEC-001 owner ratification absent). AC-G0..AC-G11 and CHK020-CHK022 remain unchecked. No P01 DONE/P02.
