# Operator decisions — Lantern P01 PAUSE resolution (2026-12-16)

Authority: parent operator instruction 2026-12-16 to resolve PLAN_turn19 PAUSE directly, implement/commit clean slices, and resume or close with evidence. These are operator dispositions for integration; they do not fabricate historical authorship.

## T001 ownership slices
- Accept the 114-path inventory (manifest SHA-256 51ab503db6cb0463baf52fe379b00610e54b3899f727f29346823c858eeba671) as the integration snapshot.
- Historical whole-file authorship remains UNKNOWN where AUDIT_turn1 found no proof; do not claim it.
- Integration scope approved by functional slice: (1) evidence/spec docs, (2) backend + dependency + backend tests, (3) frontend static + frontend tests, (4) remaining E2E/contract tests.
- `.specify/**` (36 paths) is unrelated tooling scaffold: preserve untracked, exclude from Lantern commits.
- No path is reverted.

## Ledger discrepancy
- Authoritative current ledger: `docs/LANTERN_UPGRADE_EVIDENCE_2026-12-04.md`, 56,139 bytes, SHA-256 81620b436c503f15639786886d87adf4868c1da4681a545215f7d884593f0849, zero NUL bytes.
- The 55,647-byte figure in the task brief is the earlier restore checkpoint; the current file additionally contains the restore note and P01 checkpoint appended after that checkpoint. Do not truncate/normalize to 55,647.
- Accepted loss from the 2026-12-15 zero-overwrite remains as recorded in the ledger.

## T002 frozen oracle
- Approve the documented compatibility exception in `tests/test_app_http_contract.py`: frozen 2026-11-22 oracle chat_asset SHA b38fde99881fb14126fcd83225ce2b27eded3c5049bcfc3566eba9a324ed2de0 is preserved as historical observation; committed chatbot.js SHA c0d1e171c972f8694b9bea9e3b68b3b5f694ac0117c1161f1b09aba2d02d2c2f (819fd2c) is asserted explicitly. No silent oracle refresh.

## T003 pane/Markdown/perf
- Accept current implementation evidence for P01 integration: pane-contains-tabs, per-pane tree state with one focused drawer, keep-alive/cache, drag-drop pane-to-pane, topbar overflow, Markdown editor+preview without identical duplication, terminal remembered per pane, listing rendered cache and thumbnail fixes.
- Remaining non-blocking follow-ups: real-mouse drag E2E, full fingerprint Edge+Chrome rerun, WebKit/Safari matrix, representative many-image perf profile. These do not block committing the tested slices; they block claiming full cross-platform DONE.

## T004 DEC-001
- Recommendation ratified for implementation direction: native Pi TUI over PTY/ConPTY is the target; RPC remains temporary compatibility only; native Pi access localhost-only until separately approved.
- This ratifies direction/policy for continued work. It does not claim native parity acceptance; >=12 native parity scenarios remain required before RPC removal/release DONE.
