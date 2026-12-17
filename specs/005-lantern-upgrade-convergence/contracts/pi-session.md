# Native Pi Terminal Session Contract — Spec 005

**Status:** DESIGN ONLY, not current RPC parity. Upstream acceptance in `specs/004-pi-native-harness/spec.md` remains binding.

## Identity and lifecycle (FR-009, FR-010, FR-011)

- `sessionId`: opaque stable identity independent of client tab, document path and WebSocket. One live Pi process/PTY per native session; session file is Pi-owned.
- `processGeneration`: monotonically changing identity for a restarted process; stale packets ignored.
- `contextRef`: root-contained logical Unicode document identity, optional revision/selection, bound explicitly without injecting keyboard input into TUI.
- `writerOwner`: at most one attached browser client has input/resize authority. Other attached clients are viewers. Owner transfer explicit.
- State: created -> starting -> running -> detached/reattached -> exited/recoverable. Browser reload is not process shutdown. Host restart may lose in-flight work, while stored Pi session history can reopen.

## Native transport

```text
Browser xterm.js  <-- WS session/generation bytes --> Lantern TerminalManager
                                                          |
                                                     OS PTY/ConPTY
                                                          |
                                                   Installed Pi TUI
```

Reuse existing `lantern/terminal.py` and `lantern/ws.py` terminal contracts. Preserve control keys, bracketed paste, CJK/IME, extension-rendered TUI and resizing. Naive terminal tail slicing may break ANSI state; prove screen/replay reconstruction rather than assuming it. All traffic must route by session ID and generation.

## Native parity acceptance (at least 12 real operations, mandatory core)

| ID | Real Pi behavior |
|---|---|
| PTY-01 | /help and navigation |
| PTY-02 | /model picker |
| PTY-03 | /settings |
| PTY-04 | /goal in installed extension, or record blocker |
| PTY-05 | installed skill command |
| PTY-06 | extension custom UI/select |
| PTY-07 | tool output order and buffering |
| PTY-08 | CJK/IME, emoji/AltGr |
| PTY-09 | bracketed paste/clipboard |
| PTY-10 | Ctrl+C during active run |
| PTY-11 | Ctrl+P/provider switch |
| PTY-12 | /new or /fork session identity |
| PTY-13 | resume saved session |
| PTY-14 | concurrent sessions and model isolation |
| PTY-15 | F5 reconnect no replayed input |
| PTY-16 | single writer/resize owner with viewers |

Core scenarios must pass on a Pi-capable host with installed extensions; inability to run custom extension is BLOCKED, not auto-PASS. Record exact host, Pi version, extension, source commit and stdout/visual evidence. Legacy `--mode rpc` tests prove RPC compatibility only.

## File and security boundary

Pi edits actual Markdown bytes via tools; original, draft and accepted diff obey spec 003's CAS semantics. No auto-changing session context on browser tab switching. Keep native Pi localhost until separate LAN security decision; no new policy implementation here.

## Owner decision

**DEC-001:** confirm native TUI remains product requirement and decide transitional RPC UI lifetime before enabling or removing either implementation. This requirement cannot be waived through tests or documentation alone.
