# Implementation Plan: Lantern Upgrade Convergence

**Feature:** 005-lantern-upgrade-convergence | **Date:** 2026-12-05
**Branch:** `feat/lantern-main-pi-cross-platform` (existing G6 worktree; no new branch)
**Spec:** [spec.md](spec.md) | **Status:** DRAFT — ready for owner plan review; no implementation/release approval implied

## Summary

Close the residual File Manager work (Favorites, portable Properties semantics, versioned Settings), preserve the completed/partly completed browse/search/mutation/operation/gallery improvements, and close the independent native Pi TUI plus real-platform qualification gates. Execute in coherent vertical slices with characterization, rollback, real browser/OS tests, and evidence ledger updates. Do not equate RPC test success with native Pi TUI parity.

## Technical Context

| Axis | Current verified fact / plan |
|---|---|
| Language | Python >=3.12, JavaScript and browser DOM, HTML/CSS; locked `uv.lock`; Node 22 in CI |
| Runtime | Local Python HTTP + WebSocket app, filesystem root, optional native PTY/ConPTY, locally installed Pi CLI |
| Dependencies | PyYAML, watchdog, pywinpty on Windows; SQLite stdlib, browser tests with Playwright/Pillow opt-in |
| Storage | Actual local files; SQLite search/operations cache; YAML server config; browser localStorage/sessionStorage for view state |
| Interfaces | `lantern/http/routes/files.py`, `lantern/http/routes/app.py`, `lantern/http/server.py`, `lantern/ws.py` |
| Browser | Chrome and Windows Edge known E2E; macOS/WebKit still unproven |
| Testing | `uv run --locked python -m unittest`, `scripts/run_ci.py`, Node contract tests, real browser E2E and per-host logs |
| Scale | Direct browse >=2k files; recursive metadata benchmarks >=10k actual, 100k synthetic rows |
| Constraints | No service restart/deploy/merge; preserve local root, drafts, client API, operation persistence and existing user state |

## Constitution Check

| Rule | Design response | Gate |
|---|---|---|
| Observable parity | Preserve existing response fields and golden tests; opt-in new data. | G1/G3 |
| Single state owner | ListingService vs SearchIndexService vs operation queue vs UI stores vs native Pi session/PTY. | G2 |
| Data and Unicode safety | FileService path policy, guarded relative paths, CAS, staged writes, no speculative relocation. | G2/G3 |
| Native Pi != RPC | Separate native TUI adapter and explicit acceptance suite; do not call current RPC DONE. | G4 / DEC-001 |
| OS and WebKit realism | Native matrix with visible unsupported/skipped cells. | G5 / DEC-003 |
| Live process safety | Tests isolated on temp roots/ports; no touch 9998/9999 or owner data. | G1/G6 |
| Approval | Plan ready for owner review; changes to security/merge need another authorization. | G0/G6 |

## Design architecture

```mermaid
flowchart TB
  Browser["Browser Files / Gallery / Pi TUI"] --> HTTP["HTTP + WS adapters"]
  HTTP --> App["Application lifecycle"]
  App --> Files["FileService: PathPolicy, mutation, listing"]
  App --> Ops["Durable operation manager"]
  App --> Search["SQLite search index + watcher"]
  HTTP --> Config["YAML server config API"]
  Browser --> Prefs["Versioned local preferences + favorites"]
  HTTP --> Pi["Session registry (opaque ID)"]
  Pi --> PTY["TerminalManager PTY / ConPTY"]
  PTY --> Native["Installed interactive Pi TUI"]
  Pi -. "separate characterized legacy path" .-> RPC["Existing RPC Pi harness"]
  Files --> Disk["User files and .md originals"]
  Search --> Disk
  Ops --> Disk
```

**Ownership:** `lantern/files/listing.py` owns bounded direct-directory snapshots; `lantern/search/` owns persistent recursive index; `lantern/files/operations.py` and related storage own copy/move queue; `static/gallery_favorites.js` and `static/gallery_settings.js` own browser preference schema; `lantern/filesystem.py` exposes portable Properties; `lantern/terminal.py`, `lantern/ws.py` and a new Pi session TUI adapter own interactive Pi.

**Implementation caution:** current `lantern/pi_chat.py` invokes `--mode rpc`. A draft native Pi registry is a proposed design, not an existing capability. Do not replace RPC until upstream/extension/native TUI checks, browser transport compatibility, and owner decision DEC-001.

## Repository structure and planned changes

```text
.specify/memory/constitution.md             adopted Spec Kit rules (draft)
specs/005-lantern-upgrade-convergence/
  spec.md clarification.md plan.md research.md
  data-model.md quickstart.md tasks.md analysis.md
  contracts/  checklists/
lantern/files/listing.py                     existing WIP, finish/verify
lantern/filesystem.py                        Properties portable metadata
lantern/http/routes/files.py                 list + Properties API; favorites shell
lantern/http/routes/app.py                   preserve YAML/LAN setting boundary
lantern/views.py                             versioned module asset wiring
lantern/config.py                            host config validation/migration only if required
lantern/agent/                               current RPC runtime/session; native Pi adapter TBD
lantern/terminal.py + lantern/ws.py          reuse PTY and WS
static/gallery_favorites.js                  proposed favorites module
static/gallery_settings.js                   proposed versioned browser preferences
static/gallery_app.js + static/gallery.css   UX integration, mobile/accessibility
tests/test_gallery_favorites_frontend.py     existing red contract, not yet implementation
tests/test_listing*.py + tests/test_*       existing and new tests
.github/workflows/ci.yml                     native OS/browser matrix
docs/LANTERN_UPGRADE_EVIDENCE_2026-12-04.md  evidence only, never claim unsupported PASS
```

## Phases and ordering

### P01 — Baseline and governance (T001–T004; G1)
- Capture SHA, `git status`, dirty diff, current test matrix and live ports. Preserve all uncommitted work.
- Re-run focused listing/HTTP/search/watcher and frozen HTTP contract; isolate historical asset hash differences.
- Capture Pi version using `pi.cmd` on PowerShell if `pi.ps1` is blocked; confirm actual CLI native TUI/extension behavior on appropriate host.
- Verify no branch rebase/reset of dirty state. Save logs in existing ignored test artifacts.

### P02–P06 — Browse, Favorites, Properties, Settings and Explorer UX (T005–T023)
1. **P02 / T005–T008, Browse/Search/Mutation:** review listing snapshots, pagination, watcher invalidation, safe mutations and measured 10k/100k search performance; run isolated Chrome/Edge tests and commit only owned reviewed paths.
2. **P03 / T009–T013, Favorites:** client v1 store and UI, stale/rename handling, accessibility/mobile, Node contract and Chrome/Edge E2E.
3. **P04 / T014–T017, Properties:** portable size/time/type schema with explicit partial scan, symlink containment, bounded traversal and error states; preserve old fields with documented meaning, add new fields opt-in or backward compatible.
4. **P05 / T018–T021, Settings:** versioned local prefs/migration; UI, localhost/LAN boundary tests; prevent accidental host YAML mutation.
5. **P06 / T022–T023, Integrated Explorer UX:** tabs, split panes, selection, drag/drop, Quick Look, real scroll regression and keyboard/touch workflows; preserve Markdown CAS and operation recovery.

### P07 — US8: Independent Markdown workspaces (T036–T041)

1. Extend the existing `gallery_tabs.js` and `gallery_split.js` state owners with stable tab/pane identities and one-to-three pane layout; do not add a competing workspace store.
2. Isolate each pane's Markdown editor instance, mode, path, source revision, draft, undo, caret/selection, focus, scroll containers and async generation. Keep the accepted document snapshot and global services intentionally shared only where their owner contracts say so.
3. Extend `LiveMarkdownStore` and `/api/work/*` with validated pane identity and pane-scoped draft storage while preserving the legacy no-pane request path. Use exact source revision CAS and HTTP 409 for stale pane saves; never discard the stale draft or overwrite the newer original.
4. Run independent unit/API and real Chrome/Edge user E2E for one/two/three panes, distinct and same-file documents, all three modes, 320/390 px and desktop, real scroll input, async reorder, close/reopen and explicit Pi target binding.
5. Update the ledger with exact SHA, browser versions, screenshots/traces, console/network errors and isolated root/cache/work/session/port. P07 cannot claim acceptance from DOM-only tests.

### P08 — Native Pi parity and architecture (US6; T024–T029; G4)
1. Owner resolution DEC-001 (native TUI vs RPC lifecycle); research actual Pi version/flags & extension UI on target hosts.
2. Define opaque native session registry, attach/one-writer/resize-owner protocol and process lifecycle; integrate via existing PTY/WS without duplicate parser.
3. Real Pi spawn/reconnect/IME/custom extensions; keep compatibility read paths only as justified; delete duplicate owners after proof, not before.
4. Verify Markdown/draft boundaries, two-session isolation, transient disconnect/restart semantics; preserve normal terminal and prior RPC contract tests.
5. Native parity matrix >=12 user operations; record observed output on Pi-capable host.

### P09 — Native cross-platform and release readiness (US7; T030–T035; G5/G6)
1. Extend CI matrix to Windows, Ubuntu and macOS (locked Python, node, dependencies, core unit/API/WS).
2. Add browser lanes: Chrome/Edge Windows, Chromium Linux, and real WebKit on supported platform; macOS Safari/WebKit if available. Record any missing runner as BLOCKED.
3. Repeat key file operations on native Linux/macOS: Unicode NFC/NFD, symlinks, folder timestamps, external edits and watcher; benchmark on comparable host.
4. Run entire affected regression, analyze failures, update docs/README/architecture and produce owner-review handoff. Do not merge/deploy autonomously.

## Release gate and rollback

- **No DONE without:** G1–G5 hard tests, no unexplained failures, no hidden skips, 100% FR→task→evidence mapping, external data protection, owner review for DEC-001/003/004 and merge/deploy.
- **Rollback:** maintain backwards-compatible HTTP fields, do not overwrite existing browser data during settings migration; gate new Pi view behind an explicit local-only feature switch until proven, keep previous terminal functional; queue uses durable manifests/retry not blind resets.
- **Known WIP:** currently 39 commits ahead of origin/main and uncommitted browse/listing, tests and evidence doc; local Windows G6 tests do **not** establish native macOS/WebKit parity.

## Post-design constitution recheck

Design passes principles I–III and V–VII **as a plan**; principle IV remains **BLOCKED for implementation** until a real native Pi flow exists. G0 owner approval, G4 native TUI proof, G5 native platforms, G6 merge are not satisfied merely by completing this documentation.
