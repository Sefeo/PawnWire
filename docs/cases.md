# Repeatable checks

A case is a small JSON file that drives the game and judges the result. Write one for a bug once, then run it again after every fix. The answer is a verdict and a saved receipt that you or your agent can read.

There are two kinds. **Version 1** is for one player. **Version 2** is for [two or more players](multiplayer.md). Case files end in `.pw.json`.

## From a recorded bug to a test

Start with a [private draft](recording.md). Confirm the project, short map name and full `package` such as `/Game/ThirdPerson/Lvl_ThirdPerson`. Keep only the starting fields that matter in `start_samples`. Preserve each fact's full schema and version. Review each press and its duration in ticks. Presses which overlap or touch are drafted as one [`inputs` step](#simultaneous-controls), so check each start and length there. Add `wait_before` in seconds for an intentional gap. After a pause in the recording, the next press has `gap_before` in seconds. Copy it into `wait_before` where the game needs the time. Review splits a wait longer than four seconds.

A case replays ticks, not seconds, so a hold lasts longer at a lower frame rate. Record at the rate at which the case will run, or cap both with the console command `t.MaxFPS`. Review writes a single press longer than 60 ticks as an `inputs` step, like overlapping presses. A case with such a step keeps the rate of the recording as `recorded_fps`, in frames for each second of game time. When a replay differs from it by more than a quarter, the result adds a `notice` and keeps its verdict. In one test, W held for the same 35 ticks moved the player 409 cm at 47 fps and 814 cm at 25 fps. The time limit of a drafted case allows for 30 fps, up to 60 seconds. Past that, review names the frame rate which the case needs. One step runs at most 30 s, so review also names it when one press is over 870 ticks.

Check `wait_after` on the last press. The draft suggests 1.5 times the recorded delay from release to the last observed change, with a minimum of 0.25 seconds. Edit the delay in seconds or remove it for an immediate check. Review splits waits longer than four seconds and counts each part toward the 48-step limit. Older drafts without this field still work.

Mouse motion, stick motion and the wheel are not replayed, and the draft says so. It keeps the keys held meanwhile. Check whether the result depends on aiming. An input reset discards only presses still held at the reset. Check focus and recording gaps for missing actions.

Keep the desired `check_candidates` and supply an `op` of `==` or `!=` and a typed `expected` value for each. If a single press used two charges, leave `observed` at 2 and set `expected` to 1. Resolve every issue, then set `issues` and `review` to empty arrays. Use new output paths.

```powershell
./pw.cmd review use.pwdraft.json --output Cases/use.pw.json
./pw.cmd case Cases/use.pw.json --output evidence.json
```

Review is offline and requires the full CLI. The resulting v1 case starts with `guard start`. A Bridge with `start_guard` and Play and control checks up to 16 fields across four queryable facts in a clean standalone Play, then checks again immediately before input. A mismatch gives `wrong_start` and an inconclusive verdict. Check the phase and one-based fact index. The guard cannot reset a game or prove that unobserved state is correct.

## Run a folder unattended

Use a trusted, closed project with a built Bridge or Both installation. Use one complete map package per folder. Starting Unreal runs project code. **Fresh Play worlds can share saved games, static variables and external services.** Use disposable game data, guard important starting facts and verify persistent state separately. The runner never clears saves.

Initialize a fresh project before taking a comparison baseline. Unreal plugins can write configuration on first launch. For example, Android File Server can add settings to `Config/DefaultEngine.ini`. Keep generated credentials private. Compare project inputs and gameplay saves before and after both runs.

```powershell
./pw.cmd suite Cases --project WireTest.uproject --map /Game/ThirdPerson/Lvl_ThirdPerson --output Run01
```

Use reviewed guarded cases or simple checked v1 controls with `key T --ticks 3` or [`inputs`](#simultaneous-controls) steps, optional waits and final zero-argument fact bindings. Controls have no start guarantee. Put drafts elsewhere. The runner checks the folder recursively, including variants, before launching one unattended editor with offscreen rendering, sound and the embedded browser disabled. Each case gets its own standalone Play. Browser-dependent games, Lab, screenshots and multiplayer are outside this workflow.

Use `--startup-timeout` for editor readiness (180 seconds by default) and `--total-timeout` for the run including startup (1,800 seconds by default). After the total expires, the runner allows up to 60 more seconds to release input, stop Play and close the editor. An unresponsive editor may still require forced shutdown.

An inconclusive receipt keeps the run at exit 2. Later cases can run after a confirmed stop, an idle editor and a fresh clean Play. A lost editor or unconfirmed stop blocks the remaining cases. Guarded cases and ordinary suite cases accept the same `allow_errors` entries described below. In a suite, a failed check beside an error which no entry names ends as `error` (`diagnostics_uncertain`, exit 2), not as a gameplay failure.

Keep receipts and the journal private. Import `junit.xml` for CI. Exit 0 requires clean passes and confirmed shutdown, 1 means a verified gameplay failure, and 2 means a blocked or unreliable run. A handled keyboard interruption returns 130. A missing `complete` file means the run did not finish normally. Use a fresh report folder outside the case directory on every invocation.

## A first case

This version 1 case checks that pressing Q raises the player's score.

```json
{
  "version": 1,
  "project": "MyGame",
  "steps": [
    "bind start ps:Score",
    "key Q",
    "wait .5",
    "bind end ps:Score"
  ],
  "checks": [["end", ">", "$start"]]
}
```

Start Play, then run it from your project's folder. The result file must be new each time.

```powershell
./Plugins/PawnWire/CLI/pw case score.pw.json --output score-1.json
```

A case can also run named variants, such as one that casts a spell and one that only waits, so you can show that the effect needs the input. The full syntax, which your agent reads, is in the [case reference](../skills/pawnwire/references/cases.md). Two working examples are [panel.pw.json](../examples/cases/panel.pw.json) and [projectile.pw.json](../examples/cases/projectile.pw.json), made for the PawnWire test project.

## Simultaneous controls

With the `inputs` capability, use the same command alone, in a plan or as a version 1 case step, including in guarded, Lab and suite cases. Check the game's bindings with `describe` first.

```powershell
./pw.cmd inputs --ticks 36 --button Gamepad_LeftShoulder --axis Gamepad_LeftY=0.8 --axis 'Gamepad_RightX=-0.6@6+20'
```

The shoulder and left stick are active for 36 simulation ticks. The right stick starts at tick 6 and lasts 20 ticks, through tick 25. It returns to zero at 26. The clock starts at 0. Use 1 to 1,200 ticks and up to 16 intervals. `key` stops at 300. Over 300 ticks the default time limit grows to at most 30 seconds, so 1,200 ticks need at least 40 fps. A control can have several intervals if they do not overlap.

Buttons are the keys that `key` accepts, the left, right, middle and thumb mouse buttons, Shift, Control and Alt, and the gamepad buttons. Escape, the console key, function keys, the command keys and the mouse wheel are refused. Leave at least one tick between two presses of one button, because touching presses would reach the game as one long press. An axis may change its value where two intervals touch. In a case, write the step without quotes, such as `inputs --ticks 6 --button W@0+6 --button SpaceBar@2+3`.

With Unreal's default settings, Semicolon opens the debug camera and Apostrophe the gameplay debugger, where Tab removes the pawn.

Sticks take values from −1 to 1. Triggers take 0 to 1 on the analog axes only. A digital-only trigger binding needs a different mapping.

A delivered schedule confirms raw input processing. Check movement or game state separately. If cleanup is false, check that the controls have returned to neutral before any further run.

## Read the verdict

| Verdict | Meaning |
|---|---|
| **PASS** | The checks passed, and nothing made the run doubtful |
| **FAIL** | A check failed, or your game raised a Blueprint exception during the run |
| **INCONCLUSIVE** | The run or its evidence cannot settle the question. This is not a pass and not a failure |
| **OBSERVED** | Nothing was checked. The case only explored |

The rules apply in this order, and the first that matches decides:

1. PawnWire could not release input or clean up → **INCONCLUSIVE**, even if a check failed.
2. A condition written in a step failed → **FAIL**.
3. The run did not finish, for example it timed out or the game paused → **INCONCLUSIVE**.
4. A case with checks saw a Blueprint exception → **FAIL**.
5. A step or a piece of evidence is missing → **INCONCLUSIVE**.
6. The case has no checks → **OBSERVED**.
7. A check failed → **FAIL**.
8. A check could not be answered → **INCONCLUSIVE**.
9. An unexplained error or an ensure appeared, or PawnWire could not watch for them → **INCONCLUSIVE**.
10. Otherwise → **PASS**.

The receipt names the reason in `verdict_reason` and the failing check in `first_failure`. A single check can read PASS while the run is INCONCLUSIVE, so read the run's verdict. In version 1 a check whose value never arrived reads `UNAVAILABLE`.

**Use `clean_pass` to gate automation.** It is true only for a PASS in a world that PawnWire did not modify with setup, fixtures or a network profile. It cannot tell that the game started from a fresh save, or that an adapter told the truth. Check your starting conditions in the case.

The command exits with 0 for PASS or OBSERVED, 1 for FAIL or INCONCLUSIVE and 2 when the command itself fails.

**A pawn change ends a single-player case.** When the player takes another pawn, for example by entering a vehicle or respawning, the case stops with `target_changed`. See [the limits](limits.md#cases).

## Expected errors

One error line that the case did not expect turns a PASS into INCONCLUSIVE. If your game logs a harmless error, name it in the case:

```json
"allow_errors": [{"category": "LogMyGame", "contains": "Missing optional table"}]
```

Ensures, Blueprint exceptions and fatal errors can never be excused. The exact rules are in the [state guide](../skills/pawnwire/references/state.md). Plans cannot excuse errors. Only cases can.

## Set up a scene

A case may need the player in a particular place or an object reset by the game. In a test project, select **Tools > PawnWire > Live access > Play and control** and tick **Lab mode**. Run the case with `--allow-setup` as well. For placement and registered fixtures, an editor launched with `-PawnWire -PawnWireDrive -PawnWireSetup` also grants setup permission.

Changing the scene marks that Play as modified. Later runs in the same Play inherit the mark even after a respawn, level change or reconnect. They cannot give a `clean_pass`. Start a fresh Play without setup to test whether a player can reach the same place. Turning Lab mode on by itself leaves the run unmodified.

A version 1 case can use [`setup set`](playing.md#change-one-value-in-play) or [`setup invoke`](playing.md#run-an-action-your-project-exposes) with both Lab mode and `--allow-setup`. The legacy setup flag alone cannot authorize a field write. Review the selected variant. Use a current handle and quote a path with spaces inside the JSON string, for example `"setup set \"t1:Current HP\" 10"`. Resolve the handle again for each new Play. Writes cannot be optional or conditional. `--frames` grants capture separately. Keep `hold` and `resume` in interactive plans outside cases.

For a version 1 case prepared for one player, pass `--target TOKEN` using the current target from `describe` and keep `--pid` and `--world` pinned. If the player changes, the case stops before sending input. A placement can change the target token. The [Combat example](../examples/README.md#reproduce-one-hit-with-lab-mode) resolves the current enemy and uses the new player token for the attack case.

For your own reset or spawn actions, register a fixture from your game's code with [PawnWireFixture.h](../PawnWire/Source/PawnWireBridge/Public/PawnWireFixture.h). Your module must depend on `PawnWireBridge`. A fixture declares its inputs and outputs, and its owner is responsible for cleanup. Use separate read-only [adapters](adapters.md) for evidence.

### Guard a starting state and remove temporary actors

Start with [Lab mode and reusable tests](reusable-lab-tests.md) for a walkthrough of two variants, a changed starting state and a guard-only case.

In standalone single-player PIE, pair a version 1 case with a separate reviewed setup file. Both Lab mode and Play and control must be on. The legacy launch grant alone cannot authorize this. The [Workshop setup](../examples/lab/crate.setup.json) and [case](../examples/lab/crate.pw.json) need the [Workshop test project](dev/playtests.md#managed-lab-actor-checks).

```powershell
./pw.cmd case examples/lab/crate.pw.json --lab-setup examples/lab/crate.setup.json --allow-setup --variant control --output control.json
./pw.cmd case examples/lab/crate.pw.json --lab-setup examples/lab/crate.setup.json --allow-setup --output hit.json
```

The control selects the temporary crate. The main variant also presses F. Expect 100 HP in the control and 75 HP after the hit. Both remove the crate and clear selection. Steam stays spent after the hit, so repeating the main variant refuses the changed start before any key.

- Use a UTF-8 JSON object up to 16 KiB with `lab_setup` set to 1, exact `project` and `map` names, `before`, `create` and `ready`. For a guard alone use `"create": []` and omit `after`. Otherwise include `after` and up to eight registered types with up to eight scalar arguments each. See `describe --json` for `lab_types` and `adapters --json` for fact signatures.
- Each phase requires 1 to 16 unique `[fact, field, value]` triples across at most four zero-argument facts. They must match together. Use exact booleans, case-sensitive strings or integers from -9007199254740991 to 9007199254740991. For a tolerance expose an in-range boolean. PawnWire skips recording internal guard queries. Ordinary reads and recording subscriptions can still capture the same facts.
- Use up to 47 body steps with ticks-based keys, waits, `adapter read` or `bind` on zero-argument facts. Check gameplay through those facts. Direct aim, traversal, tracking and state paths to a new actor are unavailable. Leave out frames, other setup commands, branches, motion, trajectories and error allowances.
- The receipt counts preparation as step 1. On a body failure, `case_step` points back to the original file. Inspect `execution_status`, checks, `lab_objects` and `cleanup` separately. The first failure has a `lab_failure_phase` once the managed run starts. For example, `ready` means the prepared state failed and `input_check` means it failed the recheck just before input. A separate `lab_cleanup_error` preserves a second failure. A failure confined to disposal or the final checks has no case step. Uncertain delivery requires collecting the same ID before repeating. If removal is unconfirmed, stop Play and verify the starting state in a fresh Play.

Project authors register trusted C++ callbacks in an editor module using [PawnWireLab.h](../PawnWire/Source/PawnWireBridge/Public/PawnWireLab.h). See the example [plugin descriptor](../examples/lab/LabWorkshop/LabWorkshop.uplugin), [module dependencies](../examples/lab/LabWorkshop/Source/LabWorkshop/LabWorkshop.Build.cs) and [crate provider](../examples/lab/LabWorkshop/Source/LabWorkshop/Private/LabWorkshop.cpp). Check the token returned by `RegisterLabDefinition`. Zero means registration failed. The provider must keep the class loaded because the registry holds a weak reference. Use a concrete, nonreplicated actor other than a pawn or controller.

`BeginPlay` can run before `Initialize`. Keep the transform stable through the first input check. The Bridge checks `Ready` after the world advances and again just before the first input. Each call must return true immediately. The Bridge does not poll for readiness. The Bridge calls `Release` before destroying a surviving actor when cleanup is safe. Keep placement and readiness read-only, avoid autonomous effects, and release resources even if initialization failed or the actor is already gone. Unregister before unload and handle world teardown independently. Lost permission or a missing provider can prevent release callbacks. Cleanup covers only owned actors and declared checks. It cannot undo arbitrary gameplay.

## What a case can and cannot prove

- A delivered key press does not prove the game accepted it. Check an outcome.
- In a multiplayer case, a check for an event fails when a complete watch saw none. A broken watch is INCONCLUSIVE, not FAIL.
- Errors that arrive after the run ends are not counted.
- A trajectory measured from samples is an estimate. Only a game event proves a hit.
- One passing run does not prove the game is free of the bug. Run it several times, and in variants that should fail.

## Examples of what passes and fails

On the test project, [a gesture that moves a panel too little](examples/panel-receipts.json) ends FAIL at its `world_change>30` check, and the longer gesture ends PASS. Both used a fixture, so neither is a `clean_pass`.

See also the [test record](validation.md#single-player-driving-and-verdicts) and [limits](limits.md#cases).
