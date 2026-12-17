# Requirements Quality Checklist — Lantern Upgrade Convergence

**Created:** 2026-12-05 | **Spec:** [../spec.md](../spec.md)
**Scope:** Spec Kit requirements review, **NOT** implementation acceptance. An [x] means the requirement text meets the stated quality check; not that the code was tested. Missing owner/host evidence stays unchecked.

## Completeness and traceability

- [x] CHK001 Every user scenario US1–US8 has priority, independent test and observable acceptance steps. [spec.md]
- [x] CHK002 FR-001–FR-022 have identifiable components, nonfunctional constraints and plausible tests. [spec.md, tasks.md]
- [x] CHK003 Every success criterion SC-01–SC-15 names measurable evidence/host or verification action. [spec.md]
- [x] CHK004 Existing functionality vs proposed enhancements is separated (listing, Properties, Settings, Pi RPC vs native). [research.md, contracts]
- [x] CHK005 No mandatory requirement depends on an undocumented new service, cloud account or unowned database. [plan.md, data-model.md]
- [x] CHK006 The task breakdown references actual repository modules, acceptance criteria and test paths. [tasks.md]

## Clarity, compatibility and safety

- [x] CHK007 Root-contained decoded logical paths, Unicode and single URL encoding are explicit. [spec.md FR-004/006]
- [x] CHK008 400/403/404/409 outcomes and existing vs optional HTTP fields are distinguished. [contracts/http-api.md]
- [x] CHK009 Frozen Markdown CAS, original-byte ownership and browser drafts are explicit nonregression contracts. [spec.md FR-012]
- [x] CHK010 Favorites folder descendants, stale records and non-destructive remove behavior are defined. [contracts/client-state.md]
- [x] CHK011 Properties bounded scan, partial counts, POSIX ctime/birth-time limitations are stated. [data-model.md]
- [x] CHK012 Settings differentiate browser local vs host YAML vs privileged LAN access, with migration and invalid-version rules. [data-model.md]
- [x] CHK013 Explorer tabs, 1–3 panes, selection, keyboard, drag/touch alternatives and mobile target size are testable. [spec.md US2/US8, contracts/browser-state.md]

## Architecture and verification rigor

- [x] CHK014 Native Pi TUI requirement is not lowered to RPC HTML parity, and 12+ actual commands are specified. [spec.md US6, contracts/pi-session.md]
- [x] CHK015 Pi opaque session IDs, single writer, reconnect, restart and context independence are unambiguous. [contracts/pi-session.md]
- [x] CHK016 Native Windows/Linux/macOS and real WebKit are separate acceptance gates, not simulated PASS. [spec.md FR-014]
- [x] CHK017 Performance compares same-host baselines and labels proposed limits rather than measured guarantees. [research.md, plan.md]
- [x] CHK018 Prior Windows evidence is clearly distinguished from future fresh release evidence. [research.md, verification.md]
- [x] CHK019 Existing dirty worktree, data, live services and no-merge rules are preserved. [constitution, quickstart]
- [x] CHK023 Markdown pane identity separates tabId, paneInstanceId, documentId and visual slot; each pane owns its editor/draft/revision/focus/scroll/async lifecycle. [contracts/markdown-panes.md, data-model.md]
- [x] CHK024 Same-file pane writes define exact source revision CAS/409, preserve stale drafts and original bytes, and pin global Pi/LanternBot targets explicitly. Real Chrome/Edge 1/2/3-pane acceptance is distinguished from unit/DOM checks. [contracts/markdown-panes.md, contracts/http-api.md, spec.md US8]

## Review/approval gaps (remain open)

- [ ] CHK020 Owner has ratified the candidate constitution and DEC-001 native Pi adoption/migration plan. **BLOCKED: explicit owner decision pending.**
- [ ] CHK021 Owner has confirmed preference storage/sync and performance degradation budgets (DEC-002, DEC-004). **PENDING owner signoff.**
- [ ] CHK022 Actual macOS, Linux, WebKit and Pi custom extension environments are available and assigned to test owners. **PENDING evidence/runner allocation.**

## Checklist decision

**Requirements are internally draft-ready**, subject to CHK020–022. These are approval/environment gates, not hidden unknowns. All implementation tasks stay unchecked until verified on the final revision.
