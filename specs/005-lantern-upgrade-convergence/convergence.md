# Converge — Spec 005

**Date:** 2026-12-05 | **Spec Kit CLI:** 1.0.6 | **Integration:** generic
**Stage:** document convergence baseline only; implementation convergence not run.

## 1. Spec Kit workflow status

| Step | Artifact | Result |
|---|---|---|
| Initialize | `.specify/`, templates/scripts/workflows | COMPLETE; G6 local CLI scaffold |
| Constitution | `.specify/memory/constitution.md` | DRAFT COMPLETE; owner ratification pending |
| Specify | `spec.md` | DRAFT COMPLETE: 8 user stories, 22 FR, 15 SC |
| Clarify | `clarification.md` | COMPLETE AS DRAFT: 12 clarifications and 4 owner decisions |
| Plan / Research | `plan.md`, `research.md` | COMPLETE AS DRAFT |
| Design | `data-model.md`, `contracts/`, `quickstart.md` | COMPLETE AS DRAFT |
| Tasks | `tasks.md` | COMPLETE AS DRAFT: 41 tasks grouped by stories and dependencies (T001–T035 preserved; T036–T041 added for P07) |
| Checklist | `checklists/requirements.md` | Requirements-quality review complete, 21 criteria reviewed; 3 owner/environment gates open |
| Acceptance checklist | `checklists/acceptance.md` | Created, all release gates remain unchecked |
| Analyze | `analysis.md` | PASS WITH BLOCKERS; FR/SC-to-task/evidence map, contradictions and risk review |
| Converge | this file | DOCUMENT BASELINE COMPLETE; implementation convergence pending |

Spec Kit CLI scaffolding is official and used; the agent authored the artifacts using its installed templates/workflow and repository evidence. No slash-command runner was available in the generic integration, so this is not falsely described as an automatically executed command transcript.

## 2. Material issues caught

1. **Pi native TUI vs RPC:** The code still uses `--mode rpc`; historical spec 004 requires native PTY TUI. Explicit DEC-001 and T004 block migration/release.
2. **POSIX Properties timestamp:** `st_ctime` is not a creation time on POSIX. Add true birth-time availability and distinguish change time.
3. **Settings authority:** Browser localStorage and host YAML/privileged LAN APIs are different owners. New preferences cannot silently change server config or LAN policy.
4. **Platform claims:** Windows G6/Chrome/Edge does not prove native Linux/macOS or real WebKit/Safari.
5. **Historical evidence:** Existing test ledger results are prior runs; fresh same-revision verification is required.
6. **Markdown pane isolation:** the shared Markdown `view` and document-keyed `.user_draft.md` cannot provide independent same-file drafts to two panes. P07 defines pane identity and draft CAS without silently changing the legacy single-pane path.

## 3. Document consistency

- [x] Spec requirements use stable FR-001..FR-022 IDs.
- [x] Success criteria use SC-01..SC-15.
- [x] Tasks T001–T035 are preserved; P07 adds T036–T041 with FR/SC and concrete source/test paths.
- [x] Data ownership and API compatibility are defined.
- [x] Native Pi requirement is not downgraded to RPC.
- [x] Checklists distinguish requirements quality from product acceptance.
- [x] Dirty worktree/live services preservation is explicit.
- [ ] Owner ratifies constitution and DEC-001/002/004.
- [ ] Native macOS/Linux/WebKit runners are assigned and available.
- [ ] Implementation tasks and real acceptance evidence are complete.

## 4. Decision gates

| Decision | Default in this draft | Owner action | Blocks |
|---|---|---|---|
| DEC-001 Pi | Native Pi TUI remains mandatory; keep RPC compatibility only as approved transition | Confirm migration/transition and local-only behavior | Pi implementation and release |
| DEC-002 settings sync | Device/browser local; no cloud or cross-profile sync | Confirm scope | Settings UX finalization |
| DEC-003 platforms | Native OS and real WebKit evidence required | Assign Mac/WebKit runner | Full cross-platform DONE |
| DEC-004 performance | Same-host before/after; <=20% p95 and <=25% RSS proposed | Ratify or replace budget | Performance acceptance |

## 5. Implementation convergence

The CDPA campaign remains sequential: P01 T001–T004, P02 T005–T008, P03 T009–T013, P04 T014–T017, P05 T018–T021, P06 T022–T023, P07 T036–T041, P08 T024–T029, and P09 T030–T035. Each phase has one successor team and preserves current WIP. Implement one task slice at a time, run tests and update the ledger. The Spec Kit `converge` implementation pass must later inspect the final source tree, discover any requirements not yet met, append follow-up tasks, and rerun analyze. No task checkbox is pre-checked by historical evidence.

**Current final status:** Spec document round = COMPLETE (draft, with approval blockers). Software upgrade = INCOMPLETE. Merge/deploy = NOT AUTHORIZED.
## Implementation converge checkpoint — 2026-12-05 (G6)

Iteration 1 (Favorites) and iteration 2 (Properties) ran against branch HEAD 78731f1 with dirty work preserved. Added real source/test changes, not just documentation. T009–T017 are PARTIAL pending browser, HTTP and native platform acceptance; all checkboxes deliberately remain unchecked. File Manager/operation regression 59 run / 58 pass / 1 skip. Targeted Properties/Favorites/Listing 14/14 PASS. Prior frozen chatbot.js asset oracle difference still FAIL in 42-test baseline; not silently waived. Pending SC-04 root uniqueness, E2E, SC-05 cross-platform semantics, Settings T018 onward, actual Pi TUI T024 onward and full CI. No merge/deploy/restart.
## Converge checkpoint 2 — Settings and real browsers (G6 2026-12-05)

Implemented Favorites + Properties + typed Settings independently of Pi migration. G6 Windows real Chrome and Edge each passed 2 isolated E2E cases (Favorites and Settings); combined Python/Node/HTTP/operations 90 tests -> 89 PASS, 1 SKIP, zero FAIL. Security boundary improved by ending implicit UI-preference POST /api/config; explicit YAML API remains unchanged pending review. Browser 320px and 390px checked in separate cases, not yet complete UX matrix. All 41 tasks retain unchecked acceptance boxes pending their full individual criteria. Major gaps: native Pi PTY parity, native Linux/macOS, real WebKit, Properties API error boundary tests, full Settings LAN authorization test, benchmark, full CI and owner decisions.
## Converge checkpoint 3 — CI run, G6 2026-12-05

Full repository CI was executed and FAILED: 689 ran / 539 passed / 1 failed / 1 error / 148 skipped. Pi RPC timeout and independent session-switch latency are NOT converged, and frozen legacy chat asset checksum oracle is still unresolved. Native Pi TUI proof not performed. The earlier 90-test green slice and Chrome/Edge 2/2 E2E each remain valid limited evidence, not release proof. No owner signoff or merge/deploy.

## P01 continuation checkpoint — G6, 2026-12-09

- New task identity is independent of the historical blocked predecessor. The predecessor remains BLOCKED/provider_challenge and was not resumed or replayed.
- P01 T001 remains OPEN because dirty source WIP ownership is not fully attributed. The earlier inventory delta from 65 to 66 untracked files is explained by the PLAN-authored contracts/markdown-panes.md; no other source drift was inferred.
- T002 fresh focused run: 26 tests, 25 PASS, 1 FAIL due the frozen chat_asset SHA mismatch. Oracle was not changed.
- T003 real Chrome 158.0.8127.108 and Edge 158.0.4370.61: Back restoration assertion fails with a 20,436 px anchor delta. Separate real wheel probes show base body overflow:hidden blocks document-level wheel input; changing only that style in-browser allows 900 px wheel movement in both browsers. Back/Forward still fails with body overflow changed, so its restore/cache root cause remains separate and open.
- T004 DEC-001 remains owner-gated. No P01 task checkbox is marked complete. No source edit, commit, service restart or P02 successor creation occurred in this PLAN turn.

