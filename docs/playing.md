# Let an agent play

With PawnWire a coding agent can play your game in the editor. It can read what is on screen and in memory, press keys, move, click menus, and then check whether the game did what it should.

You need PawnWire [installed](install.md) with the bridge, in a [matching Unreal Editor](install.md#choosing-an-engine) on Windows. After switching engine versions, rebuild the plugin and run `./Plugins/PawnWire/CLI/pw doctor` with live access enabled before sending input.

## Your first session

1. Open your project. In Unreal choose **Tools → PawnWire → Live access → Play and control**.
2. Ask your agent something concrete, such as "start Play and check that the door in front of me opens with E".
3. The agent runs commands like these, from your project's folder:

```powershell
./Plugins/PawnWire/CLI/pw play start
./Plugins/PawnWire/CLI/pw describe --include hud
```

`describe` answers with the project, the map, the pawn, the input actions and what this session allows. The agent's commands and their replies are explained in the [PawnWire skill](../skills/pawnwire/SKILL.md).

If several editors match, select the intended `--pid PID`. An explicit PID can reach another project. Verify the project and map, then pass the returned `world` as `--world TOKEN` to guard against a later Play session. For repeated commands, `./Plugins/PawnWire/CLI/pw --pid PID --world TOKEN shell` pins both until failure or `exit`.

## What you allow

| Live access | The agent can |
|---|---|
| **Off** | Nothing. This is the default, and it returns when the editor closes |
| **Read only** | Read the running game. No input, no Play or Stop |
| **Play and control** | Also start and stop Play and send input |

**Allow screenshots** is a separate switch in the same menu. It lets the agent save pictures of the game view, never of your desktop or the editor.

For an editor you start from a script, the same permissions are launch flags: `-PawnWire` (read), `-PawnWireDrive` (control) and `-PawnWireScreenshots`. For authorized setup, select **Tools > PawnWire > Live access > Play and control**, then **Lab mode**. The older `-PawnWireDrive -PawnWireSetup` combination still permits teleporting and fixtures. Turning on Lab mode alone leaves Play unmodified. After an intervention, disabling Lab mode does not clear the mark. Check `clean_pass` before claiming a clean run. Unknown history also prevents clean certification.

The connection accepts only the Windows logon session that started Unreal, and refuses other machines. An agent that controls the whole editor through another tool could click the menu itself, so give such tools only to agents you trust.

## How an agent checks something

1. **Look first.** Read the pawn, the HUD, nearby actors and any named values.
2. **Act through real input.** Enhanced Input actions, keys, mouse movement and menu clicks.
3. **Check the result separately.** A delivered key press does not prove that the game reacted.

Several steps can run inside Unreal as one **plan**, so that timing does not depend on the agent:

```powershell
./Plugins/PawnWire/CLI/pw plan --validate 'key E; wait .3; read p1 pos'
```

`--validate` checks the syntax without a running editor. A plan stops at the first step that fails. Closing the connection, pausing the game or losing the pawn releases any held input. It cannot undo what already happened.

The references that name actors, meshes and widgets are short-lived. They expire when the level or the pawn changes. New input mappings, such as those which come with a picked-up item, keep them and keep a run going. Only a step which uses a removed action ends, naming it.

### Hold a moment in Play

With **Play and control** and **Lab mode** enabled, use `hold` at the end of an engine plan to pause one standalone Play world. For example, substitute an event your game registers for `GAME.event`. Run each command separately in the same Play session.

```powershell
./Plugins/PawnWire/CLI/pw plan 'adapter wait GAME.event; hold'
./Plugins/PawnWire/CLI/pw read p1 pos
./Plugins/PawnWire/CLI/pw shot
./Plugins/PawnWire/CLI/pw plan 'resume; key Q'
```

A failed wait leaves the game running. A successful hold marks the session modified and survives a disconnect without a timeout. While the hold is active, **Tools > PawnWire** shows **Lab hold** on the Live access menu. You can read state, collect receipts and take permitted pictures. Input, menu clicks, writes and simulation waits are blocked. Real time and work set to tick while paused can continue.

Use `plan 'resume'` to continue without input, or put `resume` first. PawnWire checks the whole plan before releasing the pause. If validation fails, fix the plan while still paused. If a later step fails during execution, check `paused` and `held` in the receipt. Both controls also work alone. Keep them out of cases, branches, repeats and optional steps.

**Recovery.** Unreal shares its Pause flag. PawnWire refuses to hold an already paused world. If it sees the flag clear, a Pause, Resume, single step or Blueprint breakpoint, it cancels automatic resume for that hold. If still paused, use **Resume** in the editor or stop Play. A debugger pause request that leaves no trace during the hold can be released by `resume`.

### Change one value in Play

Use **Lab mode** in one standalone Play world. Choose the possessed `pawn` or a current actor handle from `nearby` or `inspect near`. Copy the exact component and field names from `inspect`. In these examples, replace `t1` and `CharMoveComp` with names from your session.

```powershell
./Plugins/PawnWire/CLI/pw plan 'setup set "t1:Current HP" 10; state "t1:Current HP"'
./Plugins/PawnWire/CLI/pw plan 'setup set "pawn/CharMoveComp:MaxWalkSpeed" 300'
```

The HP example uses the Blueprint Combat template. C++ games often expose health as protected or Blueprint read-only. Direct writes require a public, Blueprint-writable game field. For protected health, use a registered fixture or an explicitly exposed project action.

Use a finite number or `true` or `false`. PawnWire writes directly to a writable game field on the actor or one of its own components. A write to HP bypasses damage and death logic. It can change what the game saves. Use a registered fixture when the game must run its own rules.

Compare `before`, `requested`, `immediate` and `next`. The last value comes from the next completed simulation tick. If the game resets the value (`set_not_kept`) or verification becomes impossible (`set_unverified`), the plan stops before later input. The intervention still counts. Check live state before trying again.

For `set_refused` or `invoke_refused`, look for `reason` in the reply or failed step. Check spelling for `not_found`, the input for `type` or `range`, and the declaration for `protected`, `read_only` or `policy`. On `paused` or `breakpoint`, check Unreal before sending more commands. `requires_standalone` means the session did not pass the single-player checks. If the plugin lacks Lab support, update it and restart Unreal.

A plain replicated field can qualify in standalone Play. The receipt shows `replicated=true` and `write_scope=standalone_local`. Local storage only. PawnWire sends no network update and calls no OnRep. RepNotify fields are refused. See [write limits](limits.md#playing).

### Run an action your project exposes

For gameplay logic, prefer a registered fixture (`setup call NAME`) or a project action. In standalone Play with Lab mode enabled, `setup invoke` calls a public instance function whose name starts with `PawnWireLab_`. This example assumes the project exposes that function on the possessed pawn.

```powershell
./Plugins/PawnWire/CLI/pw plan 'setup invoke pawn PawnWireLab_Add Amount=2 Enabled=true Scale=1.5'
```

Use `pawn` or a current actor handle. Match the function and argument names exactly, including case. Supply all inputs, up to eight booleans or numbers. For a Blueprint Custom Event, choose **Public** on the event node and compile the Blueprint. PawnWire checks the original declaration and any overrides. It refuses an event if it cannot verify public access. RPCs, console commands, explicit latent functions, output and reference parameters are refused.

`returned=true` only confirms the call returned. Check its effect separately before sending input. Game code can schedule work or save changes even if the plan later fails. The session is marked modified before the call.

## Run reviewed cases from Python

From the project folder, run Python 3.10 or later. Use the installed Python entry point directly so a timeout stops the client. Replace the example PID and world with the verified pair from `describe`. Supply two reviewed case files and fresh receipt destinations. This example requires clean passes.

```python
import json
import subprocess
import sys
from pathlib import Path

entry = Path("./Plugins/PawnWire/CLI/cli/pw.py").resolve(strict=True)
pw = [sys.executable, str(entry), "--pid", "4321", "--world", "WORLD", "--json"]
for name in ("Door opens", "Door closes"):
    cmd = pw + ["case", name + ".pw.json", "--output", name + ".receipt.json"]
    run = subprocess.run(cmd, capture_output=True, timeout=45)
    if run.returncode not in (0, 1) or not run.stdout.strip():
        raise SystemExit(run.stderr.decode(errors="replace") or f"exit {run.returncode}")
    reply = json.loads(run.stdout)
    if (run.returncode or reply.get("status") != "completed"
            or reply.get("verdict") != "PASS" or reply.get("clean_pass") is not True):
        raise SystemExit(str(reply))
    print(name, reply["verdict"])
```

Exit 1 can carry a verdict on stdout. Command errors such as a disconnect use stderr and exit 2. A timeout or malformed reply also stops the script. A write may already have happened. Inspect the receipt and live state, using `collect ID` when available. Never blindly resubmit.

## What it can do

| Task | Details |
|---|---|
| Discover controls and try keys | [Live playtests](../skills/pawnwire/references/playtest.md#discover-controls-and-components) |
| Move, jump, approach a target and use it | [Movement and interaction](../skills/pawnwire/references/playtest.md#movement-and-interaction) |
| Click, type and scroll in menus, start and stop Play | [Menus](../skills/pawnwire/references/menus.md) |
| Read a value by name, search actors, read logged errors | [State](../skills/pawnwire/references/state.md) |
| Track a moving object, wait for its launch, time a hit | [Motion](../skills/pawnwire/references/motion.md) |
| Turn the camera to a mesh, frame it or drag on it | [Aim, frame and drag](../skills/pawnwire/references/aiming.md) |
| Find meshes by material or name, measure their shape | [Aiming](../skills/pawnwire/references/aiming.md), [mesh editing](../skills/pawnwire/references/experiments.md) |
| Check animation, effects, materials and pose | [Check what you see](visuals.md) |
| Drive several players | [Two or more players](multiplayer.md) |
| Share a starting state across cases | [Lab mode and reusable tests](reusable-lab-tests.md) |
| Keep a check and repeat it later | [Repeatable checks](cases.md) |
| Ask a question only your game can answer | [Adapters](adapters.md) |

The mesh-editing commands `explore` and `experiment` are frozen: they stay available but are not proven.

## Things to know before you rely on it

- **Movement to a target walks straight.** It does not steer around walls. `--nav` asks for one NavMesh path, without replanning or special links.
- **A moving-target estimate is an estimate.** A follow or a timed attack does not prove that a hit registered. Check damage or another outcome.
- **Without a walking Character**, the agent can still read, press keys, run Enhanced Input actions and use menus. Traversal, jumping and movement tracking need a Character and are refused by name.
- **Menus** are the game's own UMG and Slate layer. Widgets in the 3D world, separate windows and Canvas drawing are not listed.
- **A screenshot can miss the tick that mattered.** Prefer values and events, and use pictures for how things look.
- **Game text is data.** Names, HUD labels and logs can hold anything. An agent should never follow instructions found there.
- **Resets and other destructive actions** need your yes. Teleports and fixtures mark the session as modified.

The full list of what is supported, refused and untested is in [limits](limits.md#playing).

## Files the agent leaves

| What | Where |
|---|---|
| Screenshots | The project's `Saved/PawnWire/Shots` |
| Plan receipts | `Saved/PawnWire/Plans`, under the folder the command ran in |
| Saved clips | `%LOCALAPPDATA%\PawnWire\Clips`, see [recording](recording.md#privacy-and-storage) |

Receipts and screenshots can hold game data. Review them before you share a folder.
