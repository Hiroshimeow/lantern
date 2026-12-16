# Feature Specification: Lantern Main + Pi Cross-Platform Upgrade Convergence

**Feature ID:** 005-lantern-upgrade-convergence
**Implementation branch (existing):** `feat/lantern-main-pi-cross-platform`
**Created:** 2026-12-05 | **Status:** Draft, implementation approval/independent acceptance pending
**Input:** Finish the current Lantern full upgrade plan; produce one complete Spec Kit round before claiming implementation is done.
**Source of truth:** AGENTS.md; specs/002–004; docs/LANTERN_UPGRADE_EVIDENCE_2026-12-04.md; current application/routes/tests. This umbrella specification supplements (does not replace) specialized Markdown and native Pi specifications.

## Scope and outcome

Converge the partly implemented File Manager and Pi refactor into a safe, testable, native Windows/Linux/macOS Lantern release. Already-present functions require verification, not reinvention; three remaining user-facing File Manager slices are Favorites, Properties hardening, and Settings. Browser-native Pi TUI parity, platform matrix, and documented CI remain release gates rather than implied by Windows RPC tests.

**Out of scope:** changing Markdown's three approved modes; new LAN authorization or quota system; cross-device/cloud preference synchronization; automatic background maintenance; treating a simulated OS policy or Chromium mobile viewport as real macOS/WebKit; deployment/merge/push without consent.

## User Scenarios & Testing

### US1 — Reliable browsing and data operations (P1)

**Independent test:** On a temporary root containing 2,000 mixed files, Unicode names and directories, page through results; mutate files from another process; copy/move with conflicts and restart the worker. Existing content and saved Markdown must remain intact.

1. **Given** a cached listing, **when** a file is created, moved or deleted, **then** refresh and watcher invalidation show the new truth without duplicate/missing pages.
2. **Given** a transient browser connection failure or aborted operation, **when** the user resumes, **then** operation records expose an accurate durable state; an active incomplete operation cannot silently become a success.
3. **Given** two clients editing a file, **when** the older revision saves, **then** receive a visible 409 and retain a recoverable draft; no overwrite of newer disk data.
4. **Given** an encoded path containing #, %, &, CJK, emoji or a symlink escape, **when** opening or mutating it, **then** valid names resolve exactly once and escape attempts are rejected.

### US2 — Browser productivity on desktop and phone (P1)

**Independent test:** Open Explorer and Gallery with Chrome/Edge, exercise Quick Look, selection and shift range, context menu, drag/drop, tabs, dual pane and touch alternatives.

1. **Given** two panes/tabs, **when** navigation/sort/selection changes in B, **then** A's state remains unchanged.
2. **Given** drag-to-folder or copied selection, **when** the target conflicts, **then** durable queue asks for a decision; default move never drops a file.
3. **Given** a viewport 320–390 px wide, **when** opening panels, **then** all actionable controls remain reachable without hover and critical tap targets are at least 44 px.

### US3 — Favorites that survive navigation (P1)

**Independent test:** Add Unicode file/folder, reload, rename a containing folder, remove an entry, and delete its target externally.

1. **Given** a favorite path, **when** browser reloads, **then** the same logical path remains listed with no duplicate records.
2. **Given** a parent favorite and nested child, **when** that folder is renamed/moved by Lantern, **then** both favorites rebase to new relative paths (not percent-encoded URL text).
3. **Given** a stale or outside-root favorite, **when** opening Favorites, **then** it is shown as missing/unavailable and never used to navigate outside root; deleting the favorite never deletes the target.
4. **Given** phone mode, **when** opening Favorites, **then** the full-width panel and accessible close/remove/navigation controls work by touch and keyboard.

### US4 — Accurate, bounded Properties (P1)

**Independent test:** Inspect files, images, directories >5,000 children, restricted files and symlinks on each native OS.

1. **Given** a file, **when** Properties opens, **then** name/type/size/modified time are accurate, visible and accessible.
2. **Given** a directory that exceeds the scan cap, **when** Properties opens, **then** counts and bytes are explicitly partial (not represented as exact).
3. **Given** POSIX or Windows, **when** Properties opens, **then** creation/birth time is displayed only if truly supported; `st_ctime` is not mislabeled Created on POSIX.
4. **Given** a missing or root-escaping item, **when** queried, **then** a controlled not-found/forbidden response is returned, without absolute external data disclosure.

### US5 — Predictable and safe Settings (P1)

**Independent test:** Update a user preference, reload and reopen on mobile; test malformed legacy localStorage values and API permissions.

1. **Given** supported UI preferences, **when** saved, **then** one versioned browser-owned record persists and old `lanDrive:` keys are read/migrated once without losing existing values.
2. **Given** an invalid value or unknown schema version, **when** Settings loads, **then** valid defaults are applied, failure is visible when relevant, and unrelated stored data is left intact.
3. **Given** a device-specific preference, **when** changed, **then** it does not secretly rewrite host-wide YAML or LAN security settings.
4. **Given** LAN access, **when** attempting privileged settings changes, **then** existing localhost-only access controls still apply; mobile Settings remains operable.

### US6 — Real native Pi and isolated sessions (P1)

**Independent test:** Run actual installed Pi in an interactive PTY, use extension selection/custom UI and IME, reload a browser, reconnect and compare two sessions.

1. **Given** Pi's installed environment, **when** entering /help, /model, /settings, /goal, skills and extension custom UI, **then** native interactive functionality is available without Lantern reimplementing it as RPC HTML.
2. **Given** two distinct Pi sessions, **when** one changes model/context or stops, **then** the other remains unaffected; same-session viewers have one documented writer/resize owner.
3. **Given** browser reload during a Pi turn, **when** reattached, **then** output/input are not duplicated and session identity survives; host restart distinguishes stored transcript from lost in-flight process.
4. **Given** a Markdown document with external changes, **when** Pi edits it, **then** exact on-disk bytes and diff/draft safety are preserved.
5. **Given** a Pi CLI upgrade or extension change, **when** a new native session starts, **then** it uses installed Pi capabilities without a duplicated Lantern command catalog.

### US7 — Reproducible platform qualification and handoff (P1)

**Independent test:** Run scripted gates for Windows G6, Linux, macOS, Chrome/Edge and WebKit where available; inspect CI results.

1. **Given** a code revision, **when** verification runs, **then** unit, contracts, browser, search/index and Pi gates record exact commands, commit, host, pass/fail/skip.
2. **Given** an unavailable platform, **when** evidence is reviewed, **then** that gate is BLOCKED/UNVERIFIED, not PASS.
3. **Given** a failed or cancelled check, **when** planning merge/deploy, **then** release remains blocked and worktree/user data are unchanged.

### US8 — Independent full Markdown/file workspaces in 1–3 panes (P1; CDPA P07)

**Independent test:** Using real Chrome and Edge against a disposable filesystem root, open two distinct `.md` files in two panes, then three panes, and then the same `.md` in two panes. Exercise Preview, Edit visually and Source independently in every pane. Repeat with tabs, asynchronous file loads and mobile 320/390 px layouts.

1. **Given** panes A/B/C, **when** B switches file or Markdown mode, scrolls, edits or starts async rendering, **then** A/C retain their own document/path, mode, scroll, selection, caret, unsaved draft, revision and history without cross-write or shared focus.
2. **Given** the same file opened in two panes at different revisions, **when** the stale pane writes, **then** exact revision/CAS produces visible HTTP 409, preserves both the disk's newer bytes and the stale pane's recoverable draft; no last-writer-wins or accidental save to the active pane's unrelated path.
3. **Given** fast pane/tab switches, resize, close, Back/Forward, F5 and delayed responses, **when** work continues, **then** response/generation identity fences prevent stale results from replacing another pane; explicit lifecycle transitions preserve drafts and keyboard target.
4. **Given** nested Markdown pages, wide tables, galleries and mobile viewports, **when** wheel, touch, keyboard and horizontal/vertical scrolling are used, **then** only the intended scroll container moves, with measurable before/after and restored scroll position. DOM-only fixture assertions are insufficient.
5. **Given** a global terminal/LanternBot, **when** its document target changes, **then** that targeting is explicit and versioned; it must not silently inherit a different pane's path or edit draft.

**Authority caveat:** Current `AGENTS.md` v9.24 requires `temp_user` staging before Ctrl+S and a zero-Milkdown visual editor. Older draft spec 003 describes immediate write-through and Milkdown. Do not silently choose one implementation from this conflict: characterize current behavior, preserve current approved safety/diff/CAS guarantees and record the owner-facing discrepancy before changing write semantics.

## Functional Requirements

- **FR-001:** Direct folder listing uses a bounded snapshot/cache with stable sort/filter semantics, generation and freshness metadata; metadata is opt-in to preserve legacy `/api/list` payloads.
- **FR-002:** Pagination rejects invalid offset/limit with controlled 400; a changed generation triggers reset, not silent append; mutation/watcher invalidates caches.
- **FR-003:** Search uses an indexed bounded-memory path for large trees, Unicode normalization for search while preserving original filename identity, cancellation and reconciliation.
- **FR-004:** CRUD/upload/copy/move/rename/overwrite/zip preserve root containment, revision checks, rollback, accurate durable operation states and non-destructive conflicts.
- **FR-005:** Tabs and Pane B persist versioned independent navigation, selection and scroll state; drag/drop and Quick Look maintain keyboard and touch alternatives.
- **FR-006:** Favorites keep versioned client-local records of decoded relative paths, de-duplicate, rebase descendants on rename/move, mark stale targets and never mutate files on favorite removal.
- **FR-007:** Properties returns stable file/folder metadata; bounded traversal must report partial results; timestamps distinguish modified, change-time and supported birth-time.
- **FR-008:** Settings defines browser-owned vs host-owned keys explicitly; migration, validation and reload persistence do not weaken existing LAN permissions.
- **FR-009:** Native Pi uses interactive PTY/ConPTY and existing terminal transport, preserving upstream commands, extensions, skills, models, IME, paste and terminal display.
- **FR-010:** Pi session identity is opaque and distinct from browser tab/file path, with single-writer policy, attach/replay, reconnect and crash semantics.
- **FR-011:** Pi context/turn/transcript/runtime management is independently testable; RPC work already implemented cannot itself satisfy FR-009.
- **FR-012:** Existing Markdown source/draft/accepted-diff ownership, exact CAS and source mapping remain intact.
- **FR-013:** No new LAN auth/policy changes or native Pi exposure without separate owner authorization.
- **FR-014:** Native Windows/Linux/macOS and real WebKit/browser test lanes are mandatory to claim full platform parity.
- **FR-015:** Every requirement has executable acceptance or a named manual proof; results are linked in the evidence ledger, with deviations explained.
- **FR-016:** Existing dirty changes, live servers and unrelated user content remain untouched by Spec Kit setup and release workflow.

- **FR-017:** Each of one, two or three file panes is a complete independently addressable File/Markdown workspace. Each owns document/path identity, all three modes (Preview / Edit visually / Source), revision, draft, and pane-local navigation/history; tabs contain panes without implicitly sharing them.
- **FR-018:** Pane and tab state ownership includes scroll offsets per nested container, selection, caret, focus, undo context, transient edits, async rendering/generation identity, resize and close lifecycle. Switching pane B/C never rewrites or resets pane A unless explicitly requested.
- **FR-019:** Same-file multi-pane edits use exact disk revision/CAS and 409 on stale writes, with visible conflict resolution and preserved recoverable draft. No cross-save, path/selection confusion, silent last-writer-wins or speculative merge. Preserve the binding Markdown/diff/source-mapping requirements and record draft semantics disagreement rather than changing them implicitly.
- **FR-020:** Every asynchronous file fetch/render/edit/selection response is scoped to pane ID, document identity, revision and generation, and stale responses are discarded. Cross-pane service events and global terminal/LanternBot targeting require an explicit target/owner, not the latest focused pane by accident.
- **FR-021:** Each pane independently supports actual wheel/touch/keyboard and horizontal/vertical scrolling, scroll restoration, reachable controls and focus. Test desktop plus 320/390 px responsive layouts with real Chrome/Edge user interactions, not synthetic DOM-only success.
- **FR-022:** Pane/tab combinations, back/forward/refresh, rapid mode toggles, async file switches, resize/close and independent 1/2/3-pane lifecycle are characterized and regression-tested with traceable screenshots/video/traces, network/console errors, exact SHA and disposable files. Global shared services remain explicitly global only where documented.

## Edge Cases

- Missing favorites, stale or corrupted localStorage, no storage permission, logical path vs encoded URLs; parent-folder rename including descendants; same-name case variants.
- Symlink escape, junction, UNC, NFC vs NFD filesystem, Windows reserved names, case-only rename, external actor mutating destination between check and publish.
- 100,000 synthetic search entries vs real 10,000-file crawl, changing directories during pagination, watcher crash, SQLite file handles on abrupt Windows shutdown.
- Pi custom extension UI, CJK IME/AltGr, split tab reconnect during stream, session fork/new, concurrent viewers with differing terminal sizes, native Pi executable absent.
- macOS lacks Windows st_ctime creation semantics; WebKit is not interchangeable with Chromium emulation; operating without optional Pillow/browser dependencies.

## Success Criteria

- **SC-01:** Direct listing 2,000 mixed entries paginates without duplicates/loss under stable generation; invalid cursors get 400 and refresh exposes external mutation.
- **SC-02:** 10k real-tree / 100k indexed search benchmark is recorded with p50/p95, RSS or bounded-memory measure, and a same-host baseline; any regression needs review.
- **SC-03:** Copy/move/cancel/conflict/restart and stale CAS scenarios preserve source and target bytes in real filesystem tests.
- **SC-04:** Favorites Unicode/move/missing/reload and mobile interaction tests PASS; no favorites loss after a supported migration.
- **SC-05:** Properties scan cap, timestamp semantics and errors are verified on native Windows/Linux/macOS.
- **SC-06:** Settings legacy migration, version validation and localhost-only privilege boundary pass API/browser tests.
- **SC-07:** Native Pi parity table includes at least 12 real operations and must PASS on a verified Pi-capable host; two sessions and reconnect tests PASS.
- **SC-08:** Mandatory browser gates PASS Chrome and Edge on Windows, plus real WebKit/Safari where available; 320/390 px touch/keyboard/accessibility checks recorded.
- **SC-09:** Fresh CI matrix results PASS on Windows, Ubuntu and macOS with explicit skip policy and no newly untriaged failures.
- **SC-10:** Requirement-to-task-to-test traceability 100%; Git diff reviewed, no unrelated files altered, owner-approved merge/deploy only.

- **SC-11:** Real Chrome/Edge E2E in 1/2/3-pane and tab combinations opens two distinct Markdown files and one same-file pair, traverses all three modes per pane, and observes zero cross-pane state bleed or wrong-target writes; stale same-file save yields visible 409 with both drafts/bytes preserved.
- **SC-12:** Reproduced scroll regression has a failing-before/fixed-after real wheel/touch/keyboard trace with numeric scrollTop/scrollLeft and container ID before/after; vertical, horizontal, nested and restored pane scroll all pass desktop 320/390 px workflows.
- **SC-13:** Repeated fast switching, async response reordering, refresh, back/forward, resize and pane close cause zero lost unsaved drafts, stale overwrites, misrouted focus/selection or unintended Pi targeting in instrumented user-level tests.
- **SC-14:** Chrome and real Edge each supply browser name/version, viewport, screenshots/trace or video, console/network failures, isolated temp root/cache/session/port and exact tested source+dirty diff fingerprint; optional native WebKit coverage remains mandatory for SC-08/SC-09 release.
- **SC-15:** Each pane preserves exact Markdown bytes, source mapping, diff/CAS, IME and undo across Preview/Edit visually/Source. Any conflict between legacy 003 write-through and current AGENTS.md draft staging must be documented and resolved before changing write policy, never converted to a silent PASS.

## Assumptions requiring confirmation

- A1: Favorites and non-privileged presentation preferences are per-browser, not shared across LAN clients (privacy-preserving default).
- A2: Keep current `/api/config` host-owned settings semantics for backward compatibility; do not let new browser Settings silently write YAML.
- A3: Preserve native Pi TUI acceptance from spec 004. If the owner deliberately selects RPC feature parity instead, update 004 and document a versioned scope decision first.
- A4: Full sign-off requires real macOS/WebKit execution; CI config alone cannot provide that evidence.

**See:** clarification.md, plan.md, contracts/, checklists/, tasks.md, analysis.md.
