# Repeatable checks

A case is a small JSON file that drives the game and judges the result. Write one for a bug once, then run it again after every fix. The answer is a verdict and a saved receipt that you or your agent can read.

There are two kinds. **Version 1** is for one player. **Version 2** is for [two or more players](multiplayer.md). Case files end in `.pw.json`.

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

In 1.2 RC1 with the `inputs` capability, use the same command alone, in a plan or as one version 1 case step. Check the game's bindings with `describe` first.

```powershell
./pw.cmd inputs --ticks 36 --button Gamepad_LeftShoulder --axis Gamepad_LeftY=0.8 --axis 'Gamepad_RightX=-0.6@6+20'
```

The shoulder and left stick are active for 36 simulation ticks. The right stick starts at tick 6 and lasts 20 ticks, through tick 25. It returns to zero at 26. The clock starts at 0. Use 1–300 ticks and up to 16 intervals. A control can have several intervals if they do not overlap. Use `inputs --help` for supported buttons and axes. Sticks take values from −1 to 1. Triggers take 0 to 1 on the analog axes only. A digital-only trigger binding needs a different mapping.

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

## What a case can and cannot prove

- A delivered key press does not prove the game accepted it. Check an outcome.
- In a multiplayer case, a check for an event fails when a complete watch saw none. A broken watch is INCONCLUSIVE, not FAIL.
- Errors that arrive after the run ends are not counted.
- A trajectory measured from samples is an estimate. Only a game event proves a hit.
- One passing run does not prove the game is free of the bug. Run it several times, and in variants that should fail.

## Examples of what passes and fails

On the test project, [a gesture that moves a panel too little](examples/panel-receipts.json) ends FAIL at its `world_change>30` check, and the longer gesture ends PASS. Both used a fixture, so neither is a `clean_pass`.

See also the [test record](validation.md#single-player-driving-and-verdicts) and [limits](limits.md#cases).
