# Research and Decisions — Spec 005

**Date:** 2026-12-05. Research on the G6 Windows worktree. This is source inspection, not a new native-platform qualification run.

## R1. Existing work is substantial

The working branch `feat/lantern-main-pi-cross-platform` is 39 commits ahead of origin/main (observed HEAD `78731f1`) with dirty listing, search, app, frontend and test work. The preexisting evidence ledger reports 25/25 focused listing tests and 74/74 affected Windows/browser tests; these are previously recorded results, not newly run during this documentation round. Listing snapshots and invalidation, SQLite recursive search, durable operations, Quick Look, tabs, split panes, selection and drag/drop are implemented at varying evidence levels. Do not rebuild them indiscriminately. Preserve all dirty files without reset/stash/clean.

## R2. Direct listing and recursive search have separate owners

`lantern/files/listing.py` owns bounded LRU directory snapshots; `lantern/search/` owns indexed recursive search and watcher reconciliation. `/api/list` offers opt-in `listing_meta=1` generation/freshness and `fresh=1`, while preserving old payloads by default. Browse frontend and split pane reject mixed generations. Native filesystem case/Unicode and high-churn evidence remain required. Proposed strategy: retain independent owners, test snapshot invalidation against external writes and controlled invalid pagination.

## R3. Favorites belongs to browser state

New untracked `tests/test_gallery_favorites_frontend.py` specifies `FavoritesStore`, localStorage versioning, decoded Unicode paths, in-app folder rename rebasing, missing status, and mobile accessible panel. Existing `GET /api/properties` can validate favorites without new backend write endpoints. Decision: per-root client-local versioned records, no cloud sync; missing entries remain visible. Avoid guessing external moves by inode. If storage denied, show an in-memory-only warning.

## R4. Properties already exists but timestamps need correction

`FileService.get_item_properties` returns `mtime`, `ctime` and scans folders up to `max_scan=5000`, exposing `truncated`. Browser `openPropertiesModal` currently renders `ctimeText` as Created. POSIX ctime represents metadata change; it is not reliable birth time. Decision: preserve legacy JSON but add birth-time availability and status-change metadata, display Created only when supported; mark bounded/inaccessible directory statistics partial.

## R5. Settings cross two ownership boundaries

`static/gallery_app.js` stores independent `lanDrive:` preferences; `POST /api/config` writes host YAML; `POST /api/lan-settings` checks localhost before privileged mutation. Decision: separate versioned browser-only preferences and migration from legacy keys from existing host-owned configuration. Do not permit localStorage to mutate LAN authorization or rewrite YAML implicitly. Existing config authorization merits a distinct audit, not an unreviewed security change.

## R6. Native Pi vs current RPC is a genuine conflict

`specs/004-pi-native-harness/spec.md` mandates native interactive Pi TUI via PTY/ConPTY including custom extension UI and 12 parity operations. Current `lantern/pi_chat.py` still launches `--mode rpc` (around line 2142) and builds a browser chat renderer. Extracted runtime/session/context/turn modules improve structure but do not satisfy native TUI parity. Decision: keep 004 binding, propose native PTY spike on an isolated host with existing `lantern/terminal.py` and `lantern/ws.py`; obtain owner decision DEC-001 before cutover. On G6 PowerShell, calling `pi` resolved to blocked `pi.ps1` due policy; test `pi.cmd` without altering machine policy.

## R7. Native platform CI is unproven

`.github/workflows/ci.yml` presently uses an Ubuntu 24.04 job with pinned Python/uv/Node and Chromium/Edge browser tests. This does not prove Windows/macOS native filesystem or WebKit/Safari. Decision: add matrix jobs and run them; YAML alone is not a PASS. Use exact run URI/revision/browser/host logs, with blocked/skip states explicit.

## R8. Performance and data-safety evidence

Existing ledger records 10,100-entry crawl and 100k synthetic indexed search, and durable staged copy/move/conflict handling. Native host parity, adversarial external file races, and abrupt Windows SQLite cleanup deserve fresh tests. Compare p50/p95 and memory on matching fixtures; foundation's proposed <=20% p95 and <=25% RSS regression budgets await owner ratification.

## Open research probes

1. Current Pi CLI and extension API on actual target hosts; interactive custom UI, IME and reconnect.
2. Windows/Linux/macOS directory signatures, ctime/birthtime, symlink/UNC/NFC/NFD behavior.
3. Live browser WebKit runner and CI availability.
4. Exact permissions of host-owned `/api/config`; do not modify policy without scoped decision.
5. Current baseline cleanup of SQLite search handles and unrelated HTML oracle asset hashes.

**Alternatives rejected:** URL-encoded favorites identifiers, global UI settings in YAML, RPC-as-native Pi equivalence, simulated WebKit-as-Safari, rewriting stable subsystems to eliminate existing interfaces.
