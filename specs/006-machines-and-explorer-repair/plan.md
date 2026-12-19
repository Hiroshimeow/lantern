# 006 — Machines and Explorer repair (owner feedback, 2026-12-19)

Source: owner's trial of `develop` on port 9999. Each item becomes a `REG-*` test.

## Root causes

| Symptom | Cause |
|---|---|
| Clicking a machine leaves G6 | `dashboard.js machineRoute()`: `auto` resolves to `direct` between http pages, which does `location.assign(machine.url)` |
| "Any code pairs, even a wrong one" | `/api/machines/add` persists the machine *before* the code is checked. A wrong code leaves an unpaired entry that shows metrics and opens directly |
| Dashboard on the other machine lists only itself | The page came from B, so it read B's registry |
| Multi-GPU shows one GPU, no VRAM | `/api/health` copies only `primaryGpu` and drops VRAM; `/api/sysstats` already has `gpus[]` |
| Rename/Remove do nothing | To be reproduced (see M5) |
| "Move zip-review-vi to //" asks for a decision | A move into the item's own folder is accepted and conflicts with itself |
| Image viewer lost prev/next | Files open inside a pane (`openInPanel`); that host has no prev/next. The old modal viewer still has it |
| Fake G6/G8/A5/FJP list | `DEFAULT_WORKSPACES` hard-coded in `gallery_workspace.js`, not the registry |

## M — Machines (lead)

- M1 Opening a machine always stays on this origin: `/m/<id>/`. Never navigates to the machine's URL.
- M2 Access: an *admin* user of A (localhost/Tailscale) is proxied without `X-Lantern-Via`, so B applies its own
  rule to A's address: Tailscale peer = trusted, no code; LAN peer = needs a device token. Every other user of A is
  still demoted with `X-Lantern-Via` and needs a token. No new power: that admin could already type B's URL.
- M3 `POST /api/machines/connect {url, name?, code?}` decides before saving anything:
  - `{status:"added", machine}` — trusted network, saved at once
  - `{status:"code_required", remote_name}` — nothing saved
  - `{status:"pending", pairing_id, remote_name, fingerprint}` — code accepted, nothing saved until approved
  - 400 `{error}` — wrong code, unreachable, already added, or this machine itself; nothing saved
  - `POST /api/machines/connect/finish {pairing_id}` -> `{status: paired|pending|rejected|expired|unknown, machine?}`
- M4 Inside `/m/<id>/`, Dashboard, `/api/machines*` and `/m/*` address the hub (A), not B.
- M5 `/api/health` carries `gpus:[{index,name,percent,vramUsedGb,vramTotalGb,vramPercent,tempC}]`. For a machine on an
  older build the hub reads the list from `/api/sysstats`. Health results carry `access: "trusted"|"paired"|"none"`.

## D — Dashboard and tray (agent 1)

- D1 Coloured cards: status dot, bars (green/amber/red) for CPU, RAM, disk, every GPU with VRAM and temperature.
- D2 Rename and remove work, inline (no `prompt`).
- D3 Add machine: address + name first; code field appears only on `code_required`.
- D4 Clicking the CPU bar in the status line opens a tray popover listing this machine and all added machines.
- D5 The workspace mock-up and its route engine go away. Access/pairing administration moves into the Dashboard.
- D6 A visible "you are on <machine>" chip with a way back to this machine, while inside `/m/<id>/`.

## E — Explorer (agent 2)

- E1 Header: no `LD`, no duplicate Dashboard/Lantern buttons; Dashboard lives in the tree head beside Folders.
- E2 Search half as wide; Upload quiet; Favorites = heart icon, Options = gear icon at the far right.
- E3 Split: one toggle button; `✕ Split` removed.
- E4 Both panes have the same controls in the same place; one Up button per pane, no `Parent folder` text button;
  Grid/Details, sort for each pane.
- E5 Tab action buttons small and square.
- E6 An open file is a tab in the pane's strip, with its own ✕; the strip's ✕ never means something else.
- E7 Images/videos in a pane: previous/next buttons, arrow keys, counter.
- E8 Operations: title says what, from where, to where; same-folder move rejected; conflict names the folder.

## Gates

Targeted tests, full Python suite, e2e, screenshots at 1600/900/390 viewed, then a real click into the two machines.
