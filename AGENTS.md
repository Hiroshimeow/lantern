# Lantern — Development rules

These rules apply to every agent and contributor working in this repository.

## Git layout

- The canonical checkout is the repo root; `main` owns Markdown/Preview/Edit/Crop.
- **ALL linked Git worktrees must be inside `<repo>/.wt/<feature-name>/`.** Never create sibling directories in `E:\git-project` or another parent workspace for Lantern. `.wt/` is Git-ignored.
- Use `git worktree list`, `git worktree move`, and `git worktree remove`. Inspect branch/status first; never delete a dirty worktree or run destructive `reset`/`stash`/`clean` without explicit owner approval.
- Prefer a single long-lived feature worktree `.wt/lantern-bot` for Pi native harness; do not create disposable clones/worktrees for each small task.
- Fetch and rebase a clean feature branch on the latest `main` **before starting development** and **before merging**. Verify tests/review after rebase; integrate with `git merge --ff-only`. Never overwrite concurrent work.

## Engineering and quality

1. Correctness, acceptance and mature upstream parity first; reliability, UX, performance and maintainability next. Simplicity is valuable only when behavior is fully preserved. Delivery speed/token savings are last.
2. Modules must own distinct responsibilities and be independently testable. Do not split by line count or add wrappers, duplicate state, provisional compatibility entrypoints or shadow implementations.
3. Lock behavioral characterization before structural refactors; run real unit/contract/browser evidence, protect user drafts and live services. Do not rewrite tests to make degraded code appear correct.
4. The `.md` on disk is the live source of truth for edits from Lantern, Pi or other editors. `md_temp` is the accepted diff snapshot. Keep precise revision/CAS and source mapping; no guessed or approximate replacement locations.
5. LanternBot uses native interactive Pi TUI/PTY for full command, skill and extension parity; sessions are identified by opaque session ID, not file path/browser tab. No new security/LAN quota enforcement until separately approved.
6. Baseline/architecture/Markdown/Pi design: `specs/002-lantern-foundation/`, `specs/003-markdown-fidelity/`, `specs/004-pi-native-harness/`. The documents are **DRAFT**: implementation gates and user approval still apply.
7. Do not deploy, restart a user's live Lantern process, merge functional refactors, or claim completion without fresh verification and owner authorization.

## Lantern v9.24 Architecture Invariants (Multi-Agent Alignment)

1. **Three Markdown Modes (`Preview`, `Edit visually`, `Source`) — Zero Milkdown**:
   - **Mode 1 (`Preview`)**: Fast HTML Preview with **In-Cell Table Diff** (`tryRenderTableHunkInPlace`) and quick 1-click inline editing (`mountPreviewLiveEditor`).
   - **Mode 2 (`Edit visually`)**: **Hybrid Option 1 + Option 3 DOCX-Style Visual Studio** (`createDocxHybridVisualEditor` in `static/markdown_visual_shell.js`). Completely replaces Milkdown/ProseMirror with a Word/DOCX-inspired visual page canvas, sticky formatting ribbon (`P`, `H1..H3`, `Quote`, `Callout`, `Code`, `Bold`, `Italic`, `Strike`, `Inline Code`, `Highlight`, `Link`, `Bullet/Number/Task Lists`, `+Table`, `Rule`, `+Block`), contextual **Table Studio** (`+Row ↑/↓`, `−Row`, `+Col ←/→`, `−Col`, `Align L/C/R`), block reordering (`↑`/`↓`/`⧉`/`🗑`), and **Option 1+3 Hybrid Raw Block Syntax toggle (`⌨ Hybrid Syntax` / `Alt+M`)**.
   - **Mode 3 (`Source`)**: Raw Markdown editor in CodeMirror 6 (`static/vendor/lantern-source-editor.min.js`).
   - All user edits before `Ctrl+S` MUST write to `temp_user` (`.user_draft.md` via `/api/work/write` or `/api/work/patch` with `userDraft: true`).
2. **Lanbot = Core Pi + Lantern Display + Native Terminal Display (`v9.24`)**:
   - **Retired `Todo` Mode**: The legacy Todo button/popover (`#lcTodoBtn`, `#lcTodoPopover`) is removed.
   - **Single-Line `[skill]` Display**: Skills render strictly as a compact 1-line summary in `.lc-work-box-summary` (`[skill] <skill list> · ⚡ N tool call(s)`) and a single 1-line `.lc-pi-skill-card` inside `.lc-work-box-body` (`[skill] <skill list> (ctrl+o to expand)`), without duplicate outer skill stacks or false-positive matches from directory listings.
   - **Per-Tab (`#bot1`, `#bot2`) Model Isolation & Rapid Switch Stability**: Each `#bot` worker tab (`clientSessionId`) and saved session (`sessionId`) maintains its own independent `provider / model` selection (`_pinned_model` & `sessionModels`) and absorbs background WebSocket state/history/stream packets without race conditions during rapid tab switching.

## Release screen-check gate (Duong, 2026-12-18)

- **No feature before regression.** Fix degrade/regression first; do not ship a new feature while known UX regressions remain.
- **Screen-check every release** with scripted real-user Playwright screenshots + geometry at desktop, half-screen (~900px), and phone (390px). Look at the screenshots before push; DOM assertions alone are not a screen check.
- **Panes are symmetric independent browsers:** balanced default widths, identical Back/Forward/Up + address + Parent folder controls (same size/order) in every pane, own tabs/tree/scroll/selection. No visible `Pane A`/`Pane B` labels or label row.
- **Views: Grid / Details only.** No Large (and no List button). Details columns stay aligned. Icons stay small (grid file icon <=14px, split <=13px); do not grow cards/icons without owner approval.
- **Workspace UX is simple:** one tap switches machine, auto-route LAN > Tailscale > relay with only a route badge visible; pair once per machine; rename/route/delete/manual diagnostics hide behind a menu, never a config form on the main surface.
- **Bot/status:** On desktop/tablet (>480px) the Lantern bot pushes UI aside; only Auto-hide overlays fullscreen. On phones (<=480px) the bot is a full-screen chat app (owner-approved 2026-12-19): the X button returns to the Explorer, and the bot never covers the bottom status line. Bot/dock/terminal never cover the bottom status line; CPU/RAM/temperature stay visible.
- **Every button click-tested** in scripted E2E (real clicks, hit-test) at desktop/half/phone. Every owner-found bug becomes a `REG-*` case; never delete/weaken REG cases.
