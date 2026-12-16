# Markdown Pane Isolation Contract — Spec 005 / US8 / P07

**Status:** Proposed P07 contract. This document defines acceptance and ownership; it does not claim that multi-pane Markdown is implemented or approved for release.

## Identity and ownership

- **TabWorkspace** is one browser tab's workspace. It owns an ordered list of one, two or three panes and one **activePaneId**. Tab identity survives refresh in the existing tab-state persistence.
- **paneInstanceId** is an opaque UUID v4 created once for each pane. It survives navigation, resize, reorder and refresh of that tab. It is not derived from the file path, visual slot (A/B/C) or current focus. A newly created pane receives a new ID; swapping panes changes layout order, never identity.
- **documentId** is the canonical root-contained document identity: configured root plus decoded logical relative path. It is not a URL, encoded path or absolute path.
- Each pane owns its document/path, Markdown mode, source revision, unsaved draft and draft revision, editor instance, selection, caret, undo/history, per-container scroll offsets, focus target, pending asynchronous generation and lifecycle state. **activePaneId** controls presentation/focus only; it is never an implicit write target.
- Existing Explorer tab and split-pane models remain the state owners to extend. P07 must not introduce a competing tab store or a second global Markdown editor.

## Markdown mode and navigation

The three user-visible modes are **preview**, **visual** (Edit visually) and **source**. Each pane preserves its own state when changing modes. A paged editor is an implementation detail of a mode, not a fourth shared mode.

Opening another document in a pane increments that pane's generation and saves the prior document's state in that pane's history. Back/Forward and tab switching restore the state belonging to the same pane. Two panes may open the same document, but they never share editor instances, drafts, caret, selection, undo stack, scroll position or focus.

Scroll state is keyed by stable scroll-container identity, not only by window.scrollY; it includes independent vertical and horizontal offsets for the preview, visual editor, source editor and any nested content scroller.

## Draft persistence and document revision

- Browser draft recovery keys include browser origin, **documentId** and **paneInstanceId**. A legacy path-only draft key may be migrated once into the primary pane; it must not be copied into every pane or silently discarded.
- Pane-aware server drafts use the existing Markdown working-copy/temp-user ownership, scoped by **paneInstanceId** under the document's existing **md_temp** identity. The logical namespace is **md_temp/<documentId>/panes/<paneInstanceId>/**; validate the UUID before using it in a filesystem path. Keep the existing accepted **md_temp** snapshot document-scoped and shared; it is not a pane draft.
- Every unsaved pane edit remains a **userDraft** until the explicit save/accept action. The pane draft records **content**, **draftHash**, **baseVersion** (exact source revision) and **updatedAt**. **expectHash** identifies the pane's draft; **baseVersion** identifies the original document revision.
- All pane-aware GET/write/patch/save/accept-hunk/discard operations carry the same **paneInstanceId**. Discarding one pane cannot delete another pane's draft.
- For a pane-aware save, compare the pane's **baseVersion** with the current original file revision. A stale revision returns HTTP 409, leaves the original bytes unchanged and preserves the stale pane draft for explicit conflict resolution. No last-writer-wins or automatic speculative merge is allowed for the pane-aware path.
- Existing requests without **paneInstanceId** retain the legacy single-pane compatibility slot until an owner-approved migration changes that behavior. P07 must not silently change existing single-pane write-through, draft or merge semantics. The discrepancy between the current binding AGENTS.md, older Spec 003 text and current implementation must be characterized and recorded before any global write-policy change.

## Asynchronous work and lifecycle

Every asynchronous load, render, diff, save, selection update and response is tagged with **tabId**, **paneInstanceId**, **documentId**, the pane generation and the expected source revision. A response is applied only if all identity fields still match the live pane. Cancellation is useful but does not replace identity/generation checks.

Navigation, fast mode toggles, tab changes, resize, close, Back/Forward and refresh must not move a response or focus target into another pane. Closing a pane checkpoints its draft and leaves it recoverable; only an explicit discard may destroy that pane's draft. Reopening the same file in a newly created pane must not attach another pane's draft.

## Explicit targeting for global services

Terminal and LanternBot may remain intentionally global services. Any action/turn that reads or edits a pane's document must pin an explicit context target containing **paneInstanceId**, **documentId** and **sourceRevision** when the action starts. Changing active pane or tab cannot retarget an in-flight action. If no target was selected, the service must request an explicit target rather than guessing the latest focused pane.

## Acceptance matrix

P07 requires independent evidence for:

1. One, two and three panes, including two distinct .md documents and the same .md open in two panes.
2. Preview, Edit visually and Source in every pane, with independent path, draft, revision, undo/history, caret, selection, focus and scroll.
3. Same-file stale save: visible 409; newer disk bytes and both pane drafts remain recoverable; no cross-save or silent merge.
4. Fast switching, reordered async responses, refresh, Back/Forward, resize and close/reopen with no stale response, lost draft or misrouted focus.
5. Real Chrome and Microsoft Edge, desktop plus 320 px and 390 px layouts, actual wheel/touch/keyboard input, nested vertical and horizontal scroll, and numeric before/after scroll measurements.
6. Browser name/version, viewport, exact source SHA and dirty-diff fingerprint, screenshots plus trace/video, console/network errors, and isolated temporary root/cache/work/session directories and test port.

DOM-only fixtures, unit tests or HTTP 200 responses alone cannot satisfy the real-user acceptance gates.
