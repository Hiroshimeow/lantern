# Quickstart — Review and Verify Spec 005 on G6

Worktree: `E:\git-project\lantern\.wt\lantern-main-pi-cross-platform`, existing branch `feat/lantern-main-pi-cross-platform`. This branch has pre-existing dirty changes. Do not reset, stash, clean, switch branches, restart user services, merge, push or deploy during spec review.

## Review artifacts in order

1. `.specify/memory/constitution.md`
2. `specs/005-lantern-upgrade-convergence/spec.md` and `clarification.md`
3. `research.md`, `plan.md`, `data-model.md`, `contracts/`
4. `checklists/requirements.md`, `tasks.md`, `analysis.md`, `verification.md`

## Run current focused baseline (PowerShell)

```powershell
git status --short --branch
git log -1 --oneline
uv lock --check
uv run --locked python -m unittest -v tests.test_listing_service tests.test_listing_http tests.test_search_service tests.test_search_watcher
uv run --locked python -m unittest -v tests.test_app_architecture tests.test_app_http_contract
node --check static/gallery_app.js
node --check static/gallery_split.js
git diff --check
```

The existing `tests.test_gallery_favorites_frontend` is expected to fail before Favorites is implemented. Run it as a RED characterization, not a green claim.

## After feature slices

```powershell
uv run --locked python -m unittest -v tests.test_gallery_favorites_frontend
uv run --locked python -m unittest -v tests.test_file_mutations tests.test_file_mutation_http tests.test_operation_queue tests.test_operation_http tests.test_path_policy
uv run --locked python -m unittest -v tests.test_gallery_tabs_frontend tests.test_gallery_split_frontend tests.test_gallery_selection_frontend tests.test_gallery_dragdrop_frontend tests.test_gallery_quicklook_frontend
uv run --locked python scripts/run_ci.py
```

For browser E2E inspect the existing harness first; `LANTERN_E2E=1` and `LANTERN_E2E_CHANNEL=msedge` are existing flags. Use temporary roots and independent ports; do not connect acceptance runs to user data. A Windows Chromium 390px viewport does not count as iOS/WebKit.
## P07 Markdown pane isolation (after T036–T039 implementation)

```powershell
uv run --locked python -m unittest -v tests.test_markdown_pane_state tests.test_markdown_pane_lifecycle tests.test_live_markdown_panes tests.test_markdown_panes_http
LANTERN_E2E=1 LANTERN_E2E_CHANNEL=chrome uv run --locked --with playwright python -m unittest -v tests.test_markdown_panes_e2e
LANTERN_E2E=1 LANTERN_E2E_CHANNEL=msedge uv run --locked --with playwright python -m unittest -v tests.test_markdown_panes_e2e
```

These are planned test modules, not evidence that P07 has been implemented. Use the isolated-root/cache/work/session/port harness; record same-file stale 409, both preserved drafts, actual scroll offsets, browser versions and traces. DOM-only checks are not acceptance.

## Native Pi real-world gate

```powershell
pi.cmd --version
```

Use `pi.cmd` rather than the PowerShell script shim when blocked by machine execution policy; do not modify security policy. Current `lantern/pi_chat.py` launches Pi in RPC mode and is not native TUI parity. Run actual interactive Pi with PTY/ConPTY, extension UI, IME and reconnect before marking SC-07 PASS.

## Release qualification

Require recorded native Windows/Linux/macOS filesystem and real WebKit/Safari evidence with OS/browser/revision/command/log. Sign-off is separate from documentation completion and owner must authorize merge/deployment.
