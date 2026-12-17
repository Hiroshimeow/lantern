# Spec 005 — Lantern Upgrade Convergence

**Status:** Draft / Spec Kit documentation round prepared for owner review. Implementation remains incomplete.
**Spec Kit CLI:** 1.0.6, initialized on G6 using the generic integration and bundled Python scripts.
**Feature selector:** `.specify/feature.json` points to `specs/005-lantern-upgrade-convergence`.
**Git branch:** Existing `feat/lantern-main-pi-cross-platform`; the CLI feature number does not create or switch Git branches.

## Full document set

1. [Constitution](../../.specify/memory/constitution.md) — candidate principles, owner ratification pending.
2. [Feature specification](spec.md) — US1–US8, FR-001–022, SC-01–15.
3. [Clarification record](clarification.md) — 12 resolved defaults and four explicit owner gates.
4. [Implementation plan](plan.md) — phased architecture, ownership, dependencies and release gates.
5. [Research](research.md) — observed source behavior, alternatives and open investigations.
6. [Data model](data-model.md) — entities, lifecycle and state ownership.
7. [Contracts](contracts/) — HTTP/browser, client state, independent Markdown panes and native Pi terminal/session contracts; see [markdown-panes.md](contracts/markdown-panes.md) for P07.
8. [Quickstart](quickstart.md) — commands and non-destructive verification.
9. [Checklists](checklists/) — requirements-quality review and release evidence gates.
10. [Tasks](tasks.md) — T001–T041, preserving T001–T035 and adding T036–T041 for P07.
11. [Analyze](analysis.md) — FR/SC traceability, contradictions, gaps and verdict.
12. [Verification](verification.md) — document-round inventory and test limitations.

## Analysis result

- 22/22 functional requirements and 15/15 success criteria are mapped in the analysis.
- 41 unique implementation tasks; T001–T035 retain their original IDs and T036–T041 add P07.
- Local Markdown links and task IDs validated on G6; `git diff --check` clean.
- No implementation, full test suite or native OS/browser certification was claimed by this document round.

## Critical release blockers

- **DEC-001:** Spec 004 requires native Pi TUI over PTY/ConPTY; current launcher uses RPC. Owner decision and actual Pi parity tests required.
- **DEC-003:** Native macOS/Linux and real WebKit/Safari evidence/runner assignment missing.
- Favorites, Properties semantics and versioned Settings remain implementation work.
- Owner ratification of constitution, settings sync scope and performance budget pending.

Do not run `/speckit.implement` or mark the upgrade DONE until G0 scope approval and required native proof are available. The next workflow step is to complete P01 T001–T004 with fresh evidence; P07 (T036–T041) follows P06 and precedes native Pi P08.
