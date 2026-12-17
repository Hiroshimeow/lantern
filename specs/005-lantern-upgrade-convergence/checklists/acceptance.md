# Release Acceptance Gate Checklist — Spec 005

**Distinct from requirements-quality checklist. All items remain unchecked until observed same-revision evidence exists.**

- [ ] AC-G0 Owner reviews spec/plan/tasks, resolves Pi TUI/RPC scope and approves implementation path.
- [ ] AC-G1 Snapshot git SHA/dirty state and run existing listing/full baseline without hidden failing tests.
- [ ] AC-G2 Windows filesystem/path/operations, external mutation, crash/recovery and 409 CAS suites PASS.
- [ ] AC-G3 Favorites Unicode/reload/move/missing/mobile tests PASS.
- [ ] AC-G4 Properties POSIX/Windows/macOS real timestamp and bounded scan tests PASS.
- [ ] AC-G5 Settings migration/invalid schema/privilege separation/browser mobile tests PASS.
- [ ] AC-G6 Quick Look, selection, tabs, split panes, drag/drop and operation center real browser tests PASS.
- [ ] AC-G7 Native Pi 12+ real command/extension UI/IME/reconnect checks PASS; RPC-only not accepted.
- [ ] AC-G8 Windows/Ubuntu/macOS native host tests and actual WebKit/Safari PASS.
- [ ] AC-G9 Search 10k real/100k index performance comparison, complete CI regression, frozen contracts PASS.
- [ ] AC-G10 Evidence ledger and independent code review complete, no unapproved security/access or user data changes; owner authorizes merge.
- [ ] AC-G11 P07 Markdown pane isolation passes real Chrome/Edge 1/2/3-pane E2E, all three modes, same-file stale 409 with both drafts preserved, async/lifecycle/focus/scroll isolation and 320/390px + desktop user input; exact SHA, browser versions and traces recorded. T036–T041 are individually evidenced. Unit/DOM-only checks are insufficient.

**No release DONE status until all mandatory gates have evidence.**
