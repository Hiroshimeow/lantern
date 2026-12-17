# Native Pi Session/Terminal Contract — Spec 005

**Status: PROPOSED, NOT CURRENTLY IMPLEMENTED OR CERTIFIED.** Prior spec `specs/004-pi-native-harness/spec.md` takes precedence.

## Identity and lifecycle

Pi sessionId is opaque and persists independently of browser tab, clientSessionId, WebSocket and context path. A running session owns one native Pi interactive process and PTY/ConPTY. Multiple attached viewers are allowed; exactly one writer/resize owner. Attach and transfer ownership are explicit. Browser F5 detaches/reattaches without killing Pi or resending input. Host restart may terminate running process but retains Pi-owned session file; present transcript history accurately without pretending an unfinished tool call survived.

## Transport

Browser xterm.js <-> existing WS terminal framing/subscription <-> existing TerminalManager PTY/ConPTY <-> actual Pi interactive TUI. Route streams by session ID and process generation; reject stale outputs and mixed sessions. Preserve ANSI screen, picker, custom extension UI, paste, Ctrl/Alt/IME; do not concatenate a truncated arbitrary ANSI tail and claim correct screen replay. Keep existing terminal feature unchanged.

## Context and Markdown

ContextRef={kind, decodedLogicalPath, revision?, range?} is root-contained and versioned. Native Pi context hook must be formally supported by Pi extension semantics; do not send an XML wrapper by faking keystrokes into terminal. Pi writes original Markdown via real tools; md_temp and exact CAS/draft protection remain Lantern-owned as specified in 003.

## Native parity acceptance (FR-009/010/011, SC-07)

Record host, Pi version, extension list, PTY/browser revision, tool logs and PASS/FAIL/BLOCKED for at least:
1. /help
2. /model picker
3. /settings
4. installed /goal or equivalent custom command
5. skill invocation
6. extension custom selection/UI
7. command stdout/stderr
8. CJK/IME composition
9. clipboard/bracketed paste
10. Ctrl+C interruption
11. Ctrl+P/model switch
12. /new
13. resume session
14. simultaneous separate sessions
15. F5 reconnect during streaming with no repeated input
16. same-session viewer/writer and resize policy.

RPC `--mode rpc` event-handling tests **do not** count toward native TUI acceptance. If /goal/custom extension is not installed, that evidence gate is BLOCKED, not PASS.

## Security and owner decision

Keep native TUI localhost-only until separately approved. DEC-001 must settle native migration/temporary RPC compatibility before implementation cutover. No new auth/privilege engine or live-server restart from this spec.
