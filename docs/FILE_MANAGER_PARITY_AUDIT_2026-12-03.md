# File Manager parity audit — Lantern vs Arke behavior

Date: 2026-12-03
Scope: `E:\git-project\lantern`
Rule: behavior/architecture parity only. No Arke AGPL source is copied.

## Checklist

| ID | Status | Evidence |
|---|---|---|
| T1 | DONE | Audit maps Explorer UI (`lantern/views.py`) → HTTP dispatch/routes (`lantern/http/server.py`, `lantern/http/routes/files.py`, media/plugin routes) → filesystem/operations (`lantern/filesystem.py`, `lantern/file_operations.py`) → watcher/work-store integration (`lantern/directory_watch.py`, `lantern/application.py`). Every parity row below names implementation and test evidence. |
| T2 | DONE | Matrix below covers Browse/navigation, operations/recycle/undo-redo/conflicts, preview, selection/context/DnD, tabs/split/workspaces, search/favorites/properties/details, settings/themes, with Lantern file/API evidence and Arke behavior-module evidence. Required File Manager rows are DONE; Markdown is explicitly NOT-APPLICABLE and classified separately in full CI. |
| T3 | DONE | P0 end-to-end is implemented: persistent recycle/restore, copy/move operation queue with progress/pause/cancel/retry/recovery, conflict resolution, overwrite-safe Undo/Redo, CAS save semantics, large-folder snapshot reuse with directory-signature invalidation, network boundaries, and watcher invalidation. Evidence: final affected backend/security suite 44/44 OK; integrated Edge `tests.test_list_refresh_e2e` = 36/36 OK. |
| T4 | DONE | P1/P2 implemented and tested: Quick Look; range/keyboard selection; context menu; internal DnD; tabs/split/workspaces; indexed whole-root search; favorites; server-backed properties; resizable/reorderable detail columns; settings; light/dark/system themes and density. Full Explorer Edge suite = 36/36 OK after integration fixes. |
| T5 | DONE | Final validation: affected backend/security suite 44/44 OK; integrated Edge Explorer 36/36 OK; embedded Explorer `node --check=0`; compileall=0; `git diff --check=0`. Full CI final = 357 tests, 14 failures, 1 error, 9 skipped; every remaining failure/error/skip is classified below and none is File Manager/parity. |
| T6 | DONE | Final matrix has no required File Manager MISSING/PARTIAL rows. This ledger records the exact File Manager evidence plus the remaining repo-wide non-File-Manager failures/skips, so completion is scoped truthfully rather than claiming repo-wide CI is green. |

## Parity matrix

Status meanings: **DONE** = implemented and regression-tested; **PARTIAL** = useful implementation exists but Arke-equivalent behavior is incomplete; **MISSING** = no equivalent implementation found; **NOT-APPLICABLE** = intentionally not applicable to Lantern's web/server model.

| Area | Status | Lantern evidence | Arke behavior evidence | Test evidence / gap |
|---|---|---|---|---|
| Folder/file listing, pagination, sort | DONE | `FileService.list_entries_page`; `FilesRoutes.api_list`; `performListUpdate` / `requestListUpdate` | explorer listing/view/layout modules | `tests/test_list_refresh_e2e.py`: deep pagination, sort race, > server limit; pagination disappearance regression in `test_file_operations.py`. |
| Navigation + scroll/cache preservation | DONE | `hydrateCache`, `captureListViewport`, `restoreListViewport`, `openItem` | `navigation.rs`, selection/view state | Browser E2E cache restoration, focus refresh, rename/delete deep-page. |
| Watcher invalidation | DONE | `DirectoryWatchService`; `/api/watch`; `watchFolderChanges` | Arke watcher/event-driven refresh behavior | `test_directory_watch.py`; browser `test_watcher_revalidates_external_change_without_focus`. |
| Create folder/file | DONE | `api_mkdir`, `api_newfile`; `mkdir()`, `newFile()` | basic Explorer operations | HTTP raw-path create regression and browser mkdir deep-page test. |
| Generic text edit/save conflict safety | DONE | `read_text_snapshot`, `save_text_cas`; `api_save`; editor sends `version` | conflict-aware operation semantics | `test_save_requires_version_and_rejects_stale_writer`; `test_text_file.py`. |
| Rename | DONE | `FileService.rename_item`; `api_rename`; `renameOne()` | file operation + selection refresh | Unicode/special-path and Windows case-only tests; browser rename deep-page test. |
| Copy/move atomic overwrite | DONE | `_copy_to_stage`, `_publish_overwrite`, `copy_item`, `move_item` | `ops.rs` safe file operations | success/failure overwrite regressions in `test_file_operations.py`. |
| Copy/move operation manager: queue/progress/pause/cancel/retry/recovery | DONE | `FileOperationManager`; `/api/operations*`; operation drawer; persistent interrupted-job recovery | Arke `ops.rs`, `op_view.rs`: queued/running jobs, progress, cancel, retry, pause queue | `test_file_operation_manager.py` plus browser operation-center tests; queue/progress/pause/cancel/retry/recovery covered. |
| Recycle Bin delete | DONE | `FileOperationManager.recycle/restore/purge`; `/api/recycle*`; delete UI + Recycle drawer; Shift+Delete remains permanent | Arke recycle operation + operation notices | Persistent recycle/restore restart test and Edge delete→Recycle→Restore test pass. |
| Restore/Undo/Redo operations | DONE | persistent recycle restore plus operation Undo/Redo; overwrite Undo preserves/restores the previous destination via hidden same-volume backup; Redo re-queues the original operation | Arke `ops.rs::UndoHistory`, redo stack, operation-center Undo/Redo | `test_file_operation_manager.py` proves copy Undo→Redo and overwrite-safe Undo; Edge operation-center test proves Undo→Redo from UI. |
| Conflict policy | DONE | operation start detects destination conflicts and enters `waiting_conflict`; UI offers Keep both/Skip/Overwrite; upload keeps ask/overwrite/skip/rename | Arke `conflicts.rs`, `conflict_dialog.rs` per-job conflict scan/user choice | Unit conflict wait/resolve test and Edge explicit-choice conflict test pass. |
| Large-folder responsiveness | DONE | lazy pagination, AbortController, viewport preservation, bounded watcher, per-folder sorted snapshot reuse, directory mtime/ctime invalidation | virtualized/async Explorer behavior | 500-entry deep-page suite, 1205-entry continuation, insert-before-cursor repair and `scandir` reuse/invalidation regression pass. |
| Network/error boundaries | DONE | list retry state/abort/coalescing, operation polling backoff/error surface, upload errors, HTTP validation | async job/error surfaces in operation center | Browser append/later-page failure tests and operation-poll 503 recovery test pass. |
| Media/file preview pane | DONE | side preview + modal media viewer + `openQuickLook`; Space toggles Quick Look; text/plugin preview is embedded without losing file context | Arke `preview.rs` Quick Look with keyboard/media/PDF controls | Edge context-menu Quick Look and Space-open/close/context-preservation tests pass. |
| Markdown Editor/Preview | NOT-APPLICABLE | separate Markdown product surface; must remain unchanged by File Manager parity work | not used as source for File Manager parity | Full-CI Markdown renderer failures classified separately below. |
| Multi-selection | DONE | checkbox/Ctrl/meta toggle, Shift range, keyboard cursor/range extension, select-visible, Ctrl-drag selection | Arke `selection.rs`: shift ranges, keyboard cursor, page moves, toggle cursor | Edge `test_shift_and_keyboard_range_selection` passes. |
| Context menu | DONE | `openContextMenu`/`contextAction` cover open, Quick Look, open-new-tab, split pane, edit, favorite, properties, rename, share, extract, batch rename, copy/move/duplicate/archive/download/delete; viewport-safe positioning handles synthetic/keyboard events | Arke `menu.rs` context-aware actions | Edge Quick Look/context tests and special-path Favorite regression pass; context-menu positioning regression covers apostrophe/# path. |
| File drag/drop move/copy | DONE | internal MIME drag payload, folder drop target, move by default / copy with modifier, routed through operation queue; upload DnD remains separate | Arke `dnd.rs`, `drop_policy.rs` | Edge `test_internal_drag_drop_moves_via_operation_queue` passes. |
| Tabs | DONE | explorer session bar with persisted tabs; context action opens folder in new tab; independent active path | Arke navigation/selection includes OpenInNewTab | Edge `test_explorer_tabs_open_folder_and_switch_back` passes. |
| Split panes | DONE | second explorer pane uses isolated embedded directory view; independent navigation plus swap/close actions | Arke pane split behavior referenced throughout `details.rs`, `selection.rs`, layout | Edge `test_split_pane_navigates_independently_and_swaps` passes. |
| Workspaces/session layouts | DONE | versioned local workspace store persists tabs, active tab and split path; create/switch/delete workspace UI | Arke workspace integration | Edge `test_workspaces_persist_split_across_reload_and_switch` passes. |
| Search in current/subfolders | DONE | current/depth/subfolder search plus whole-root `search_root=1`; whole-root queries use a lazy in-memory metadata index (15s TTL) reused across queries and invalidated by application mutations/watcher callback | Arke `search.rs` subfolder + global index | HTTP whole-root contract, Edge sibling-root search, and unit index reuse/invalidation test pass. Index is intentionally in-memory rather than copied/persistent Arke implementation. |
| Favorites/bookmarks | DONE | persisted browser Favorites store, toolbar drawer, context Favorite/Unfavorite, Open/Remove actions; paths are carried through data attributes rather than inline JS | Arke shell/sidebar behavior | Edge special-path `O'Brien # notes.txt` Favorite→reload→Open regression passes. |
| Properties/details dialog | DONE | GET `/api/properties` returns path/type/size/timestamps/MIME/read/write and immediate folder counts; Properties drawer/context action renders server-backed metadata | Arke details/properties surfaces | HTTP file/folder properties contract and Edge special-path Properties regression pass. |
| Details columns customization | DONE | Name/Date/Type/Size headers remain sortable and now support desktop resize, drag reorder, persisted order/widths and reset; mobile keeps the existing responsive subset | Arke `details.rs`: resize/reorder/multi-column behavior | Edge reorder→resize→reload persistence regression passes. |
| Settings | DONE | Explorer Settings drawer exposes theme, density, default view, page size, search scope, folders-first, upload conflict and reset controls, on top of existing thumbnail/folder-preview/sort prefs | Arke app-wide explorer settings | Edge settings/search-scope/theme/density persistence test passes; dependency/config tests remain green. |
| Themes/density | DONE | dark/light/system theme and comfortable/compact density are persisted and applied to Explorer surfaces; system theme follows media-query changes | Arke theme/density behavior | Edge reload persistence test passes; embedded Explorer JS passes `node --check`. |

## Full CI classification ledger

Command: `.\.venv\Scripts\python.exe scripts\run_ci.py`
Captured final log: `.test-artifacts/full-ci-final.log`
Final summary after File Manager remediation and added regressions: **357 tests; 14 failures; 1 error; 9 skipped**. A transient 15th failure in the prior run was the added `/api/list` response key `search_root`; that File Manager contract regression was removed and the frozen list contract now passes. The only remaining `test_refactor_matches_frozen_legacy_server_oracle` subfailure is `chat_asset`.

### Failures/errors

| Test | Classification | Root cause traced | File Manager action |
|---|---|---|---|
| `test_app_http_contract...chat_asset` | NON-FM / stale oracle | Frozen oracle hashes `static/chatbot.js`; actual hash differs while `static/chatbot.js` is not in current File Manager diff. | Keep as separate product-contract issue; do not mutate chatbot asset for FM parity. |
| `test_lanbot_v4_e2e...` | NON-FM / test isolation | Test constructs `make_application` without isolated bot `session_dir`; `LanternBotManager` defaults to `~/.lantern/pi-sessions`, so export can bind an existing session instead of fake `e2e-sess-1`. | Separate Lanbot test-isolation issue. |
| `test_v7_1_five_user_reported_bugs_fixed` | NON-FM / stale textual assertion | Test requires an old exact JS expression; current `chatbot.js` implements split/new/switch logic with different branches. | Separate chatbot contract issue. |
| `test_v79_harness_init_and_zero_reload_skill_discovery` | NON-FM / environment isolation | Test expects no skills, but `discover_skills()` intentionally discovers global `~/.pi/agent/skills`; this machine has ~50. | Separate Lanbot harness isolation issue. |
| `test_v79_unopened_unattached_markdown_edit...` | NON-FM / Windows newline expectation | Fixture writes with platform newline translation; store returns disk-preserved CRLF while assertion compares LF literal. | Separate Markdown working-copy portability issue; do not normalize file contents from FM. |
| `test_v791_slash_sync_multi_tab...` ERROR | NON-FM / Lanbot lifecycle leak | Test parks a child in `_running_session_bots`; `LanternBotManager.close()` closes only `_child_bots`, leaving a process whose cwd locks temp project on Windows. | Separate Lanbot lifecycle issue. |
| `test_table_321_rows_and_fences_have_stable_source_lines` | NON-FM / Markdown renderer | Test imports top-level `plugin.py`; expected table chunk anchors at 160-row boundaries are not produced. Current FM diff does not modify top-level renderer. | Separate Markdown Preview renderer issue. |
| `test_chat_prompt_and_controls` | NON-FM / stale protocol assertion | `lantern/ws.py` now includes `clientSessionId` in `chat_prompt_accepted`; test expects older payload. | Separate chat protocol test update. |
| `test_chat_prompt_forwards_markdown_work_hash_only` | NON-FM / stale protocol assertion | Same `clientSessionId` contract mismatch. | Separate chat protocol test update. |
| `test_gfm_table_continues_past_160_rows...` rows 161/320/321 | NON-FM / Markdown renderer | `plugin.py` renders one table instead of bounded continuation chunks. | Separate Markdown Preview renderer issue. |
| `test_large_gfm_table_70_kib...` | NON-FM / Markdown renderer | Same table-chunk behavior. | Separate Markdown Preview renderer issue. |
| `test_large_gfm_table_renders_completely_in_bounded_chunks` | NON-FM / Markdown renderer | Same table-chunk behavior. | Separate Markdown Preview renderer issue. |
| `test_table_continuation_stops_at_blank_or_fenced_block` | NON-FM / Markdown renderer | Same continuation/chunk parser behavior. | Separate Markdown Preview renderer issue. |

### Skips

| Skip | Classification | Reason |
|---|---|---|
| crop symlink test | ENVIRONMENT | Windows test environment cannot create required symlink. |
| thumbnail overwrite/cache test | ENVIRONMENT/PREVIEW | `/api/thumb` is unavailable in this environment so the test self-skips. P1 preview/Quick Look acceptance is independently covered by the 36/36 Edge Explorer suite; this remains a thumbnail-environment skip, not an untested Quick Look path. |
| 5 `MarkdownInteractionsBrowser` tests | OPT-IN NON-FM | Entire class requires `LANTERN_BROWSER_UNIT=1`; Markdown editor/preview interaction suite. |
| `MarkdownSourceMappingProofE2E.test_mapping_matrix` | OPT-IN NON-FM | Requires `LANTERN_E2E=1`; Markdown source mapping proof. |
| Windows launcher real background test | OPT-IN NON-FM | Requires `LANTERN_E2E=1`; launcher/bootstrap lifecycle, not File Manager. |

## Evidence commands

- `git status --short`
- `git diff --stat`
- `git diff --check`
- embedded explorer JS extracted from `lantern.views.JS` and checked with `node --check`
- `python -m compileall -q lantern ...`
- focused File Manager/working-copy/security suite
- Edge browser `tests.test_list_refresh_e2e`: 36/36 OK (`.test-artifacts/list-refresh-final.log`)
- final affected backend/security suite: 44/44 OK (`.test-artifacts/focused-final.log`)
- final full CI: `.test-artifacts/full-ci-final.log` → 357 tests; 14 failures; 1 error; 9 skipped, all remaining items classified as non-File-Manager/environment/opt-in above
