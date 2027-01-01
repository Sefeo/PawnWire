# Single-player cases (version 1)

A case is a JSON file, `NAME.pw.json`, that runs steps and judges them. For multiplayer use [version 2](multiplayer-cases.md). Examples omit the live prefix `./pw.cmd --pid PID`.

1. Read the case first, without Unreal.
2. Check the host with `doctor --require batch scenario`. Add `setup`, `motion` or project adapter names when the case needs them.
3. Run `case NAME.pw.json --output NEW.json` with a new file name each time. Add `--variant NAME` to choose one. Use a fresh Play session for each variant.
4. Read the run status and every check. Look for drops and setup markers.

Add `--allow-setup` only for authorized setup on a disposable project, and `--frames` only when captures are allowed.

## Write a case

```json
{
  "version": 1,
  "project": "MyGame",
  "requires": ["motion"],
  "steps": [
    "bind start ps:Score",
    "motion arm r --class Rock --include spawned",
    {"main": "key Q", "empty": "wait .1"},
    "motion report @r",
    "bind end ps:Score"
  ],
  "variants": {"main": {}, "empty": {"checks": [["end", "==", "$start"]]}},
  "checks": [["end", ">", "$start"]]
}
```

| Field | Meaning |
|---|---|
| `project`, `map`, `requires`, `timeout` | What must match before any input, and the time limit. `map` is the level's short name, such as `Lvl_Combat` |
| `steps` | Plan steps in order. A step can be an object with one entry per variant and `*` for the rest |
| `variants` | Named runs. Checks inside a variant replace the default ones |
| `checks` | `[value, operator, value]` with `==`, `!=`, `<` or `>`. `$name` is a value that `bind` kept. `true` is not `1` |
| `allow_errors` | Errors the case expects, by the [rules for errors](state.md#errors) |
| `motion_index`, `trajectory` | Which moving object to judge |

The answer is `PASS`, `FAIL`, `UNAVAILABLE` or `INCONCLUSIVE`. Limits: 48 steps after expansion and 4,096 characters.

- `expect NAME field=value within=.5` waits up to ten seconds for an exact match. `bind before NAME` keeps a value. `adapter wait NAME` takes an event that has already arrived.
- Every actor and path is looked up before the first step, so a case cannot name an actor that spawns while it runs. Check such an actor through a fact that reports it, or after the case.
- Every step holds one instruction. To choose a branch, use the steps `if_fact NAME ready=true`, `key E`, `else`, `wait .1` and `end`.
- `inputs --ticks 36 --button W --axis Gamepad_RightX=-0.6@6+20` holds W throughout and turns during ticks 6–25. Version 1 only. Require the inputs capability, inspect bindings, then check gameplay separately. Up to 16 nonoverlapping intervals per request across 1–1,200 ticks; `key` stops at 300. The same control may recur in disjoint intervals, with at least one tick between two presses of one button. Buttons are the keys `key` accepts, mouse buttons, Shift, Control, Alt and gamepad buttons. Use analog trigger axes only. Guarded, Lab and suite cases accept these steps, written without quotes. A drafted case keeps the recording's `recorded_fps`; a result `notice` means it replayed at a rate more than a quarter away, so distances may differ.
- `stroke 0,0,4/1,0,4 --hold LeftMouseButton --overlay 0:LeftShift:3` presses a second key during a stroke using start tick, key and length. Up to 16 overlays.

**A path between two objects.** Put `sample NAME` before the trigger and `finish_series` after it, once per plan. The adapter must give a position in cm and a field that stays the same during one flight. In `trajectory`, `where` selects rows, `identity` guards the flight, `last` picks the final fields, `target` names a bound position and `obstacle` names two bound objects with their radii. Lost samples, a changed identity or gaps above 150 ms make the result inconclusive. Clearance is measured from above and is approximate. Only a game event proves a hit.

## Set up the scene

Get the user's permission. With **Play and control**, ask them to tick **Lab mode** under **Tools > PawnWire > Live access**. For placement and registered fixtures, `-PawnWireSetup` with drive access also works. `setup` is a step in a plan or a case, not a command: `plan 'setup place x=0 y=100 z=240 floor=true; read p1 pos'`. Only `case` takes `--allow-setup`. Put setup before the first observation and before the first step that picks a mesh (`aim`, `gesture`, `track`, `shape`).

| Step | Behavior |
|---|---|
| `setup save home`, `setup restore home`, `setup inspect` | Keep, restore or read the position and view. Game state is not saved |
| `setup face yaw=90 pitch=-5` | Turn to these angles in degrees |
| `setup place x=0 y=100 z=240 floor=true` | Move to a point in cm, and down to walkable floor. Compare the requested and the actual position |
| `bind anchor NAME`, then `setup place relative=anchor x=300 y=0 z=260` | Move relative to an observed position |
| `setup call lab.reset` | Run a fixture that the project registered |
| `setup set "pawn/CharMoveComp:MaxWalkSpeed" 300` | Lab mode only, one standalone world. Copy the actual component name from `inspect` |
| `setup invoke pawn PawnWireLab_Add Amount=2 Enabled=true Scale=1.5` | Lab mode only. Use a public project action on a current actor. Match case and supply all named scalar inputs, at most eight. Verify the effect separately |

For `setup set` use `pawn` or a current actor handle and a single boolean or finite number. Quote paths with spaces. Direct storage writes bypass gameplay logic. Compare `immediate` and `next` before relying on the value. A replicated field is local only and never calls OnRep. RepNotify is refused. Use the game's fixture for side effects.

On `set_refused` or `invoke_refused`, check `reason` in the reply or failed step. A pause can return a status directly. Check earlier steps and the current world before taking any further action.

| Reason or status | Next check |
|---|---|
| `not_found` | Refresh the actor handle and check the exact component, field or action spelling |
| `protected`, `read_only` | Use an authorized public action or registered fixture for this operation |
| `type` | Check the scalar type and the exact names and number of inputs |
| `range` | Check the game's permitted bounds and number precision |
| `policy` | Check the project declaration and Lab restrictions. Do not probe for hidden fields |
| `paused`, `breakpoint` | Ask the operator to resolve the pause or breakpoint. Use `resume` only for an intact Lab hold. Avoid holds during debugging because a second pause request can be invisible to PawnWire. |
| `requires_standalone` | Verify one local player in one standalone Play world |
| `lab_unavailable`, `lab_disabled` | For missing support, update the project plugin. For disabled access, ask the owner to enable Lab mode |

Setup changes the target token and marks the run `setup=fixture`. A failed case can leave its changes behind, so stop Play for a clean start. Never use such a run to claim that a player can reach a place.

## Managed Lab setup

For standalone single-player PIE, review both files and the selected variant. Require Play and control plus Lab mode and the `prepare` capability. Use `case NAME.pw.json --lab-setup FILE --allow-setup --output NEW.json`. The legacy launch flag is insufficient.

Use a separate UTF-8 JSON file up to 16 KiB. For a guard alone, adapt this example to the actual project, map and zero-argument facts.

```json
{"lab_setup":1,"project":"MyGame","map":"Range","before":[["range.state","active",0]],"create":[],"ready":[["range.state","active",0]]}
```

For actors, use up to eight entries like `{"type":"range.target","args":{"slot":1}}` from `describe --json` under `lab_types`. Set `ready` to the expected prepared state and add required `after` guards for removal. Each phase checks 1 to 16 unique fact and field pairs across at most four facts. Expect booleans, case-sensitive strings or safe integers. Use a project boolean for tolerances.

Use at most 47 ticks-based keys, waits or zero-argument fact reads and binds. Check project facts for a new actor. Direct targeting, tracking, state paths, other setup, frames, trajectories and error allowances are unavailable. Only trusted C++ editor providers can register actor types. They must release external resources even after partial creation and handle teardown independently.

Review `execution_status`, `lab_objects`, `cleanup` and the verdict. Check `lab_failure_phase` for the first failure and `lab_cleanup_error` for a separate removal or verification failure. Actor removal leaves Play modified and gameplay effects may persist. Collect the same ID after uncertain delivery. If cleanup is unconfirmed, stop Play and verify a fresh start.

## Plot saved results

```powershell
./pw.cmd plot main.json empty.json --contact game.contact --output paths.svg
```

This works without Unreal, for up to four results of one project and map, as `.svg`, `.png` or `.txt`. It shows the path from above and from the side. Compare only the time that all runs share, and read the reported differences in placement first.
