# Lantern — Development rules

Applies to every agent and contributor. Keep this file short; details live in `specs/` and the code.

## Git

- Linked worktrees live only in `<repo>/.wt/<name>/` (Git-ignored). Never create sibling directories. Reuse a long-lived worktree instead of one per small task.
- Rebase on the latest `main` before starting and before merging; verify tests after the rebase; merge with `--ff-only`. Never overwrite concurrent work.
- Never delete a dirty worktree or run destructive `reset`/`clean`/bare `stash` without owner approval. Do not touch the root checkout from a worktree.

## Safety

- Push, merge to `main`, deploy, or restart a user's live Lantern process only when the owner says so. Say what you did and what you did not verify.
- Do not claim "done" without fresh test or browser evidence. Protect user drafts and live services.
- Raise conflicting or wrong requirements to the owner instead of forcing them.

## Engineering

1. Correctness and parity first; then reliability, UX, performance, maintainability. Speed of delivery is last.
2. One responsibility per module, independently testable. No wrappers, duplicate state, compatibility shims or shadow implementations.
3. Characterise behaviour with tests before refactoring. Never edit a test to make degraded code pass; change a test only when the owner changes the requirement.
4. The `.md` on disk is the source of truth for edits. `md_temp` is the accepted diff snapshot. Use revision/CAS and exact source mapping, never guessed locations. Edits before `Ctrl+S` go to the user draft (`userDraft: true`).
5. Markdown has three modes: `Preview`, `Edit visually` (`createDocxHybridVisualEditor`), `Source` (CodeMirror 6). No Milkdown.
6. LanternBot runs the native Pi TUI/PTY. Sessions use an opaque session ID; each `#bot` tab keeps its own provider/model. No new LAN quota enforcement without approval.
7. Design drafts are in `specs/002-lantern-foundation/`, `specs/003-markdown-fidelity/`, `specs/004-pi-native-harness/`. They are DRAFT: gates and owner approval still apply.
8. Keyboard: never intercept Ctrl+F or Ctrl+K. The browser's find must work in the gallery and in every file viewer (owner, 2026-12-20). Plain `/` opens the app's search.

## Release gate (owner, 2026-12-18)

- Fix regressions before shipping new features. Every owner-found bug becomes a `REG-*` test; never delete or weaken one.
- Screen-check each release with scripted Playwright screenshots at desktop, ~900px and 390px, and look at them. DOM assertions alone are not a screen check. Click-test every button with real clicks.
- Panes are symmetric, independent browsers (own tabs, tree, scroll, selection, sort and view). No `Pane A/B` labels.
- Three views like Windows Explorer (owner, 2026-12-19): Details (date groups when sorted by date), Medium icons, Large icons; the same sizes in both panes. No Gallery mode.
- Questions (Delete, Rename, New folder, conflicts) are asked in the page with `LanternDialog`, never with native `confirm`/`prompt`: embedded browsers suppress those.
- Workspace UX: one tap switches machine; only a route badge is visible; pair once; rename/route/delete live in a menu.
- Bot: on >480px it pushes the UI aside (only Auto-hide overlays). On phones (<=480px) it is a full-screen chat and the X returns to the Explorer. Nothing ever covers the bottom status line (CPU/RAM/temperature).
