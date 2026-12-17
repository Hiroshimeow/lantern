# Native Pi PTY Contract — Spec 005

**Status: PROPOSED, NOT VERIFIED.** The current `lantern/pi_chat.py` starts `--mode rpc` and must not be reported as real interactive Pi TUI. Upstream binding document: `specs/004-pi-native-harness/spec.md`.

## Session ownership

One opaque stable `sessionId` per native Pi process/PTY and Pi-native session file. It is independent of file path, tab, browser WS and context reference. Exactly one writer/resize owner per session, with optional read-only viewers and explicit ownership transfer. Process generation rejects stale outputs. Two tabs may attach one session or have separate sessions on the same document.

## Transport contract

Use existing `lantern/terminal.py` PTY/ConPTY and `lantern/ws.py` terminal stream with xterm.js display; preserve raw interactive terminal behavior, not flattened RPC HTML tool events. CJK IME, AltGr, bracketed paste, keyboard, extension custom UI, upstream slash commands and model picker must work in the real Pi installation. Do not use naïve ANSI-tail slicing that corrupts terminal mode/screen; test replay on actual native terminal.

## Context and lifecycle

Context reference carries `kind, logicalPath, sourceRevision?, selection?` with root policy applied. Attach context through supported Pi hook/extension only after actual verification; no simulated keystrokes injected into PTY. Browser reload detaches/re-attaches without re-sending prompt or killing a running Pi process. Host restart may lose in-flight process but saved native session history can be reopened with clear state. Pi writes original Markdown via its tools, subject to the existing diff/draft/revision model.

## Native acceptance matrix — record PASS/FAIL/BLOCKED per operation

| ID | Operation |
|---|---|
| PTY-01 | /help interactive |
| PTY-02 | /model picker |
| PTY-03 | /settings |
| PTY-04 | /goal installed extension |
| PTY-05 | installed skill |
| PTY-06 | extension custom UI picker/dialog |
| PTY-07 | long tool output and stdout order |
| PTY-08 | Japanese/Chinese IME and AltGr |
| PTY-09 | clipboard/bracketed paste |
| PTY-10 | Ctrl+C while running |
| PTY-11 | Ctrl+P/model cycling |
| PTY-12 | /new or /fork native identity |
| PTY-13 | resume Pi session |
| PTY-14 | two parallel sessions isolated |
| PTY-15 | browser F5 reconnect without repeated input |
| PTY-16 | same-session writer/resize owner with viewer |

At least 12 actual interactions must PASS, including extension UI and reconnection; an unavailable extension test is BLOCKED rather than silently counted. Log exact Pi version, host, extension, browser and revision.

## Approval boundary

Owner decision DEC-001 must resolve native Pi migration and any temporary RPC compatibility. Native Pi LAN access and new security policy are excluded until separately authorized; no developer may equate an RPC regression suite with interactive TUI acceptance.
