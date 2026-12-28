# Menus and Play control

`PID` is the editor's process in the live prefix `./pw.cmd --pid PID`. Replace placeholders with values verified in the session.

## Start and stop Play

With drive permission, `play start`, `play stop` and `play restart` control Play; `play status` works with read access. `describe.capabilities.play` says whether it is available.

```powershell
./pw.cmd --pid PID play start
./pw.cmd --pid PID play restart
./pw.cmd --pid PID play stop
```

- `play start` returns when the game answers, with the new `world`. Every old `world`, target and handle is stale after it.
- It uses the user's play settings. `note` means several players: ask which they want, or `--single` for one standalone player.
- For multiplayer, `--players 1..4 --server listen|dedicated` starts them on a copy of the settings, in one process. The reply lists each seat with `ready` and `reason`. See [Multiplayer](multiplayer.md).
- `started_elsewhere`: someone else started this Play. Stop it with `--any` only if the user says so.
- `blueprint_errors` names up to 8 Blueprints and `startup_failed` gives Unreal's reason. Report them; do not edit assets to get past them unless that is the task.
- `request_lost` or `start_timeout`: read `play status` before trying again. `editor_blocked`: ask the user to look at the editor.

## Menus

`ui` lists up to 128 interactive widgets of the game's own Slate layer: buttons (CommonUI too), checkboxes, sliders, text fields, scroll areas and combo boxes. It needs no pawn or cursor and works while the game is paused. It does not see widgets in the 3D world, separate windows, open dropdown lists or Canvas drawing.

```powershell
./pw.cmd --pid PID ui
./pw.cmd --pid PID ui click 'New Game'
./pw.cmd --pid PID ui type PlayerName 'Ada' --commit
./pw.cmd --pid PID ui scroll LevelList 5
./pw.cmd --pid PID ui key Down
```

- **Name a widget** by its label, its UMG name or an `id` from the last `ui`. Two enabled widgets with one name give `ambiguous_widget` with their ids. A click uses the ids up.
- **Long lists:** off-screen buttons of one scroll box share a line, `offscreen scroll=BOX n=COUNT: "TEXT", …`. Click one by that text. `--json` has every row. `truncated` means that some widgets are left out, off-screen ones first.
- **Read the reply.** Actions answer after the game has had a few frames: `changed`, `paused`, `world`, and `widget` as it is now (`checked`, `value`, `length`). After a level loads, `previous_world` appears and old handles are refused.
- **Dropdowns:** `ui click Difficulty`, then `ui key Down` or `Up` and `ui key Enter`. The open entries are not listed, so check `value` afterwards.
- **Sliders:** `ui click Volume --at 0.75`. **Scroll:** `ui click` scrolls a scroll box to an `offscreen` entry itself and answers `scrolled=1`. It answers `scrolled_out` when it cannot, as with a covered box. `ui scroll` moves by wheel notches, positive toward the end. A list view makes rows only for what it shows, so scroll until the row appears.
- **Not covered:** dragging and the entries of an open dropdown. Use stock MCP's widget tools for those, if connected.
- **Refusals:** `disabled_widget`, `blocked_widget` (something lies over it), `password_field`, `use_ui_type`, `user_busy` (someone is typing in the editor) and `private_input` (console open). Do not work around them.
- **`hover_changed`:** nothing was clicked, because the widget lost hover or the mouse. Read `ui` again and try once more.
- **Typed text** is never returned. While a game text field holds the focus, only buttons show labels and other commands answer `private_input`; `ui type` gives the focus back.
- **Opening a pause menu:** use its mapped action with `do`, or `key Escape`, which the bridge keeps from the editor's Stop. `key` needs an unpaused game; close the menu with `ui click` or `ui key`. `ui key` takes Up, Down, Left, Right, Tab, Enter, Space and gamepad DPad and FaceButton names, never Escape.
