# Aim, frame and drag

Use `aim` by mesh, never by picture. Examples omit `./pw.cmd --world TOKEN` and need drive permission. Add `--pid PID` for multiple matching editors.

For one drag use `gesture`. In a plan, read before and after input, with `adapter wait GAME.event` for a registered event. After damage, open the image. Report “no change seen” with strength and distance tried.

~~~powershell
find --name Rock --limit 5
aim --mesh HANDLE --point 0.1,0.85
aim --at 1200,-340,90
nearby --instances MESH --limit 8
aim --mesh MESH --instance-at 1200,-340,90
plan 'aim --mesh HANDLE; expect GAME.selection hovered=item:1 within=1; key E'
~~~

Use a mesh from `find`, `surfaces` or a direct adapter read’s `subject.mesh`. Or use `--watch ID` or a unique material, component or class substring within 150 m. `ambiguous_mesh` leaves the camera still.

`--at` turns to coordinates. `--instance-at` needs one origin within 50 cm of the listed position, even after renumbering. A replacement there counts. `--instance N` takes today’s slot occupant.

`walk 1200,-340,90` walks toward a place with the move action, stops 100 cm short and faces it, keeping the camera's pitch. `--range CM` changes the distance and `--nav` follows the navmesh. `walk --at X,Y,Z` is the same. It takes no jump or key. `traverse ACTOR --range CM` walks to an actor.

- **Cover.** `in_way` blocks a following key, stroke or action until another aim, walk or mouse move. Only use `--allow-miss` to hit cover. Try `--point occupied` on an arch.
- **`crosshair=target_no_collision`, `hit_behind_target` or `nothing_hit`.** The trace missed. It ignores your character. Use `shot` to check visibility. Add `--require-hit` to block the next action on a miss.
- **No look action of that name.** The default is `IA_MouseLook`. The answer lists this game's own: pass `--look NAME`, and `--pitch-sign 1` if up and down are inverted.
- **`look_ignored`.** The view did not turn. Turn with `mouse DX DY`, at most 200 on each axis per step, then `read p1 camera`.
- **`view_stopped`.** The view turned, then stopped `error_deg` short: a pitch limit, or the game holds the camera. Move first, or `read p1 camera`.

## Keep a mesh bound

`track RockMesh` or `track --mesh HANDLE` returns a watch ID for later `aim --watch ID`, `shape ID` and `plan --watch ID`. `track --under-crosshair` binds a unique match at the center, `track --last` the last appearance. A plan can bind, aim and measure together: `plan 'track --mesh HANDLE; traverse @watch --point occupied --look IA_MouseLook --pitch-sign -1; shape --fine'`. `await mesh FILTER --timeout 3` also binds. `shape HANDLE` takes a find handle directly, alone or as a plan step, and binds it.

For a procedural or dynamic mesh, `form` favors the one you tracked or measured, even if it lost faces without changing bounds. Lost or ambiguous focus can omit the line. Without focus it favors the largest deformation. `size_cm` gives engine bounds. `measured_size_cm` uses surviving points. Read `width` and `bow` in the fixed frame. Before/after pairs need a prior measurement. `approx(...)` values cannot satisfy exact checks. See `contour_quality` and use `collect ID --json` for all recorded changes.

- A nested `@(find ...)` selects a mesh: `track --mesh '@(find --tag Panel --nearest)'`. Filters include `--material`, `--physmat`, `--class`, `--tag` and `--name`. Use `--nearest` only when the closest candidate is intended.
- Rebind after changes to world, possession, mappings or setup. After placement, reuse a mesh handle only if `identity_verified` is true, and use the new target token.
- Keep mesh, actor, action and watch handles distinct.

`aim --watch ID --point occupied` tries up to eight interior points in the current view, then checks the final hit after turning. Missing usable triangles or a miss blocks the following key. Check `steer_tick` for earlier steering. For local effects try `left`, `right`, `top`, `bottom` or `--point 0.25,0.5` from the reference box’s upper left. Those samples may be hidden. `traverse HANDLE --pitch-deg -10` sets absolute pitch.

## Frame a picture

`frame` turns and walks until a mesh fills part of the view. It takes the same target as `aim`, supports only the center, and needs `--fill` from 0.05 to 0.9 (default 0.45) to walk.

| Allowed action | Command |
|---|---|
| Keep the current view | `shot --width 1920` |
| Look without walking | `frame RockMesh --avoid-pawn --look-only --shots` |
| Walk and aim when safe and authorized | `frame RockMesh --fill .45 --avoid-pawn --avoid-hud --shots --width 1920` |

`--shots` requests a capture, and a fresh `--output FILE.png` implies it. Avoidance uses the projected pawn height and detected Slate label centers, so check actual occlusion in the image. After a framing failure inspect the recovery status before changing the view again. `shot --no-hud` leaves Canvas overlays visible. For another anchor, frame first without a capture, then use `aim --watch ID --point POINT`.

## Drag on a mesh

Inside a plan, `aim` and `gesture` share the plan watch and enable cursor and displacement guards.

`gesture RockMesh --hold KEY --drag=-2,0,8` aims, holds the key, drags, restores the view and reports what changed. The deltas repeat **per tick**, so this example sends -2 horizontal units in each of eight ticks. It takes `--mesh` and `--watch` as `aim` does. Check alignment, `camera_restored` and `residual_error_deg`. Restoring the view leaves the edit in place. `--hold` takes one key. For a drag with Shift use `aim --mesh HANDLE; stroke 0,2,14 --hold LeftMouseButton --overlay 0:LeftShift:14`, where 14 is the drag's ticks. For one press with a modifier use `key Shift+Three`.

- Without a mesh, use `stroke --restore-view --hold KEY -- -2,0,8`. For an uninterrupted path use `stroke 3,0,8/0,2,4 --hold KEY`: each segment is dx,dy,ticks, 300 ticks in total at most. dx,dy are per tick; with `--total` they are the whole distance of the segment. `--seconds` or `--ticks` resample the whole path. On `probe` only, `--hold` means seconds.
- Save a direction across calls with `view mark home` and return with `view restore home --look IA_MouseLook --pitch-sign -1`. This cannot undo walking.

For reversible trials and measured edits see [experiments](experiments.md) (frozen).
