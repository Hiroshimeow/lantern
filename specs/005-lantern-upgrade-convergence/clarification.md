# Clarification Record — Spec 005

**Date:** 2026-12-05 | **Method:** Inferred defaults from binding AGENTS.md, specs/002–004, current source; no owner response fabricated. Questions with material product impact remain approval gates.

| ID | Question | Resolution/default for planning | Evidence / owner gate |
|---|---|---|---|
| CL-01 | Is this a fresh feature or completion of existing upgrade? | Completion umbrella; preserve 39 committed changes and current uncommitted work. | Existing branch/evidence ledger; no reset. |
| CL-02 | Should RPC LanternBot count as native Pi parity? | **No.** Native TUI via PTY is the binding 004 requirement. RPC can stay as an independently tested compatibility layer pending explicit decision. | `specs/004-pi-native-harness/spec.md` and `lantern/pi_chat.py` launching `--mode rpc`. Owner must approve any deviation. |
| CL-03 | Where are favorites stored? | Versioned client localStorage, decoded root-relative logical paths; no new server database. | Existing browser pattern; narrowest no-cloud scope. |
| CL-04 | What if favorite target is renamed externally? | Retain record and label missing; no guessed inode-based rebase. On Lantern-managed rename/move, update exact path and descendants. | Prevent false identity; propose user confirmation for future smart relocation. |
| CL-05 | What does Properties 'Created' mean? | Display birth time only when OS/filesystem exposes it; `ctime` on POSIX is metadata-change time, never creation. | Existing `get_item_properties` labels ctime Created incorrectly across POSIX. |
| CL-06 | How to cap recursive directory size? | Keep hard cap (currently 5,000 entries) and mark counts/bytes as partial, not precise. | `FileService.get_item_properties(max_scan=5000)`. |
| CL-07 | What owns settings? | Browser owns view/interaction preferences; YAML/API owns server defaults; localhost-only LAN settings remain separately guarded. | Existing `/api/config`, `/api/lan-settings`, `lanDrive:` storage. |
| CL-08 | Do existing stored preferences migrate automatically? | Lazy read legacy keys, validate, write v1 envelope only on successful migration; leave unknown keys unmodified and support rollback. | Avoid loss from older clients and corrupted data. |
| CL-09 | Can Windows simulated Linux/macOS behavior satisfy platform gates? | No. Only native OS process/filesystem and real WebKit/Safari count. | Distinguishes unit policy injection from platform verification. |
| CL-10 | What constitutes full spec-cycle completion? | All 005 documents present and cross-checked, with open implementation gates explicitly marked. No invented approvals or test PASS. | Spec Kit templates + user request. |
| CL-11 | Is production deployment/merge in scope now? | No; documents and non-destructive test evidence only until owner authorizes. | AGENTS.md and existing constitution gates. |
| CL-12 | Can spec/plan refactor Markdown source? | No. Only freeze invariants from 003 and test cross-domain interactions. | Avoid broadening file-browser/Pi upgrade. |

## Remaining owner decisions (not blockers to planning, blockers to release)

1. **DEC-001 Native Pi migration:** confirm 004 native TUI is still required; whether to retain RPC chat temporarily during migration, and whether TUI access is strictly local.
2. **DEC-002 Settings propagation:** should appearance/layout settings remain device-local or eventually synchronize across browser profiles? Default local.
3. **DEC-003 Cross-platform certification:** availability of macOS and real WebKit/Safari runners; no release claim until observed.
4. **DEC-004 Performance budgets:** baseline p95/RSS tolerance; proposal is <=20% latency and <=25% RSS regression unless explicitly approved (002 suggested these, not a measured PASS).

## Clarify pass result

No unresolved ambiguity prevents a **draft implementation plan and task decomposition**. DEC-001 is a blocking choice before Pi implementation/release; DEC-003 blocks cross-platform DONE. Any owner decision must amend spec/plan/contracts/tasks, not only this file.
