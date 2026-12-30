# Lab mode and reusable tests

Does selecting a crate damage it, or does the damage happen only when the player presses F? Run the same test twice with one difference. The control selects the crate. The second run also presses F. Both runs need a fresh crate and the same starting inventory.

PawnWire 1.3 lets you keep that starting state in a **setup file** and the player actions and expected results in a **case file**. Pass the two paths together each time you run the test. Reuse the files across Play sessions, even after rebuilding the game. PawnWire checks the live state each time.

| File | What to put there | When to change it |
|---|---|---|
| [crate.setup.json](../examples/lab/crate.setup.json) | Required starting facts, temporary actors, readiness and cleanup checks | Change the situation you want to test |
| [crate.pw.json](../examples/lab/crate.pw.json) | Player input, observations, variants and expected outcomes | Change what the player tries or what counts as success |
| `control.json` and `hit.json` | Receipts written by the two commands below | Choose new output names to keep earlier results |

**A setup checks only the conditions you declare.** It does not load a snapshot or rewind gameplay. In this example, removing the crate leaves spent steam spent.

## Run the Workshop example

Use the PawnWire source checkout. The example needs the [Third Person test project with Workshop and LabWorkshop](dev/playtests.md#managed-lab-actor-checks). An ordinary installation does not register the crate. Workshop binds T, E and F, so use a disposable project.

1. Open `WireTest` on `Lvl_ThirdPerson`. Start a fresh, standalone, single-player Play session with the Bridge enabled.
2. In Unreal, select **Tools → PawnWire → Live access → Play and control**, then enable **Lab mode**. The older setup launch flag alone cannot authorize a managed setup.
3. Review both JSON files. Run the commands below from the checkout root in PowerShell. Each `--allow-setup` approves that run. Neither command enables Lab mode for you.

### 1. Select the crate without using the press

```powershell
./pw.cmd case examples/lab/crate.pw.json --lab-setup examples/lab/crate.setup.json --allow-setup --variant control --output control.json
```

The control presses T three times and E, then reads `workshop.inventory`. Expect a selected crate with **100 HP and 100 steam**. Check that the verdict is `PASS` and `cleanup` is true before continuing in the same Play session.

### 2. Add one press of F

```powershell
./pw.cmd case examples/lab/crate.pw.json --lab-setup examples/lab/crate.setup.json --allow-setup --variant main --output hit.json
```

The setup creates another crate. The case adds F before reading the inventory. Expect **75 HP and 90 steam**. The case checks the crate while it still exists. The receipt also tells you whether PawnWire removed it afterward.

| What to compare | Control | Main |
|---|---:|---:|
| Inventory count before creation | 2 | 2 |
| Inventory count when ready | 3 | 3 |
| Crate HP after input | 100 | 75 |
| Steam after input | 100 | 90 |
| Inventory count after removal | 2 | 2 |

### 3. Check that the test refuses a changed start

Run the main variant again in that same Play session, this time with a separate output path.

```powershell
./pw.cmd case examples/lab/crate.pw.json --lab-setup examples/lab/crate.setup.json --allow-setup --variant main --output changed-start.json
```

Expect `lab_mismatch`, an `INCONCLUSIVE` verdict and exit code 1. The setup requires 100 steam and the game has 90. No crate should be allocated and no case input should be sent. This refusal is the expected result of this third check. Scripts should read the receipt’s `verdict` because both `FAIL` and `INCONCLUSIVE` return exit code 1.

To repeat the original comparison, stop Play, start again and confirm the starting conditions. If the game saved the spent steam, restore the intended test save first. Keep the control first so it leaves the required steam available for the main run.

## Write a setup for your game

Start with one fact that would invalidate the test if it were wrong. An [adapter](adapters.md) exposes a fact as a named read of game state. In the Workshop example, the triple `["workshop.inventory", "steam", 100]` means the inventory read must report exactly 100 steam.

With Lab mode enabled, inspect the project before writing the file. If you installed PawnWire in your project, open PowerShell in the project root, replace `./pw.cmd` with `./Plugins/PawnWire/CLI/pw.cmd` and use paths relative to that folder.

```powershell
./pw.cmd describe --json
./pw.cmd adapters --json
```

Use the project's exact name and the map name without the Play prefix such as `UEDPIE_0_`. Look under `lab_types` for approved actor types and arguments. Use zero-argument facts for guards and observations.

### Check a starting state without creating an actor

**Even with `"create": []`, you still need Play and control, Lab mode and `--allow-setup`.** An empty list skips actor creation. Omit `after` in this case.

If you ran the crate example, restart Play first. The hit left only 90 steam, and creating a crate marked that session as modified. For Workshop, save the following as `inventory.setup.json` in the source checkout root.

```json
{
  "lab_setup": 1,
  "project": "WireTest",
  "map": "Lvl_ThirdPerson",
  "before": [["workshop.inventory", "steam", 100]],
  "create": [],
  "ready": [["workshop.inventory", "count", 2]]
}
```

Pair it with a case that works with the original two objects. Save this as `inventory.pw.json`.

```json
{
  "version": 1,
  "project": "WireTest",
  "map": "Lvl_ThirdPerson",
  "steps": ["bind seen workshop.inventory"],
  "checks": [["seen.originals", "==", true]]
}
```

```powershell
./pw.cmd case inventory.pw.json --lab-setup inventory.setup.json --allow-setup --output inventory-result.json
```

This case reads the original objects without intervening. Expect `"clean_pass": true` if this case passes in an unmodified Play session with known history. An empty `create` list cannot clear a previous modification. The original crate case needs a third object, so it still needs the crate setup.

### Create temporary actors

Use the [complete crate setup](../examples/lab/crate.setup.json) as a starting point. Each phase answers a different question.

| Phase | What PawnWire does | Workshop example |
|---|---|---|
| `before` | Checks every required fact before creating anything | Two objects, clear selection and 100 steam |
| `create` | Requests only actor types registered by the project | Create one `workshop.crate` |
| `ready` | Checks the prepared scene after the world advances and again before first input | Three objects, new crate at 100 HP, originals intact |
| Case body | Sends input and reads facts for the verdict | Select the crate, optionally press F, then bind the inventory |
| `after` | Checks the declared facts after cleanup | Two objects, clear selection and originals intact |

If a condition must still hold immediately before input, include it in `ready`. A failed readiness check stops the run immediately. A wait in the case body runs too late to fix it.

### Reuse the steps or just the setup

Use variants when the runs share most steps. Here are the `variants` and `steps` fields from the [crate case](../examples/lab/crate.pw.json).

```json
{
  "variants": {
    "main": {},
    "control": {"checks": [["seen.selected", "==", true], ["seen.health", "==", 100], ["seen.steam", "==", 100]]}
  },
  "steps": [
    "key T --ticks 3", "key T --ticks 3", "key T --ticks 3", "key E --ticks 3",
    {"main": "key F --ticks 3"},
    "bind seen workshop.inventory"
  ]
}
```

Both variants run the plain strings. Only `main` presses F. The `control` variant skips that step. Its checks replace the top-level checks, so it expects 100 HP instead of 75.

For a different sequence, write a second `.pw.json` file and pass the same `--lab-setup` path. Give each run its own receipt. Never carry an actor handle from one run into another.

## Read the result and recover safely

- **Did gameplay pass?** Read the overall `verdict` and the individual `checks`. A passing check alone cannot certify the run.
- **Did input start?** Look for `first_input` and `lab_failure_phase`. A mismatch in `before` points to the starting state. A failure in `ready` or `input_check` points to the prepared state.
- **Was cleanup confirmed?** Check `cleanup`, `lab_objects` and `lab_cleanup_error`. If cleanup is unconfirmed, stop Play and verify the next start. If the reply was lost, collect the original request by ID before considering another submission.
- **Can a player reach this state unaided?** Creating an actor marks Play as modified. Even a successful cleanup leaves that mark. For a reachability claim, run a separate player-only case in fresh Play and require `"clean_pass": true`.

## Scope and related tools

Managed setups support **version 1 cases in standalone single-player Play**. The body can use plain ticks-based keys, waits and zero-argument fact reads or binds. To observe a newly created actor, expose a project fact. Direct aiming, traversal, tracking and state paths to that actor are unavailable. Internal guard reads skip recording, but ordinary reads and subscriptions can capture the same facts.

Creating actors requires a trusted C++ editor module. See the [registration contract and file limits](cases.md#guard-a-starting-state-and-remove-temporary-actors) and [example provider](../examples/lab/LabWorkshop/Source/LabWorkshop/Private/LabWorkshop.cpp). For a physical tolerance, expose a boolean such as `inRange` instead of checking exact floating-point equality.

For interactive investigation, Lab mode also lets you [pause and resume](playing.md#hold-a-moment-in-play), [change a value](playing.md#change-one-value-in-play) or [invoke a project action](playing.md#run-an-action-your-project-exposes). Keep those commands outside a managed case body.
