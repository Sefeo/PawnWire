# Running playtests

For agents that test PawnWire itself. **Open one editor, keep it open and run everything in it.** On the development machine a new editor takes about 30 seconds, plus the build. Restarting Play in an open one takes 2–3 seconds and gives the next test a clean level.

Use a separate project folder per engine minor. Keep the project, editor executable and build root together when switching. Group [affected checks](../../tests/README.md#testing-across-engine-versions) in one invocation, for example `py -3 -m tests.warm surface_live pose_live`. A named match group such as `match_live:new_mapping` must be spelled exactly. Bare `match_live` runs every match check.

## The loop

1. **Create the project once** and keep it for the whole job. `-Full` adds Epic's car and combat maps and example adapters. Add `-WithMCP` for stock comparisons. For compatibility, `-Full` enables both stock tools automatically when present. Pass `-WithMCP:$false` for a host without the optional server.

```powershell
./tools/New-TestHost.ps1 -EngineRoot 'E:\Unreal Engine\UE_5.9' -Destination "$HOME\Documents\PWTest" -Full -WithMCP
```

When compiler selection needs a pin, build first with `./tools/Build-TestHost.ps1 -EngineRoot $engine -HostRoot $hostRoot -CompilerVersion 14.50.35732` (example for a verified 5.8.4 installation). Check the actual toolchain line, exclude MSVC 14.51 and omit `-Build` or `--build` when opening the host. Use the compiler version from the build log, which can differ from the folder name.

For 5.7, use `-WithMCP:$false` and the local resets below. The 5.7 warm host disables Chromium with `-nocef` so its cache locks cannot prevent the menu privacy scan. This session does not test embedded browsers. Run `py -3 -m tests.warm ensure_live scenario_live` on the 5.7 Both host with fault tests and setup enabled. Use `match_live:new_mapping,mapping_priority,kill_respawn_move` on both 5.7 and a newer control.

The stock server uses `ModelContextProtocolEngine` settings on 5.8 and `ModelContextProtocol` on 5.9. Regenerate older disposable hosts if the listener is absent. Warm resets pass explicit Play options. If PythonScriptingTools is missing on 5.8, the runner uses SceneTools and verifies the current map before starting Play.

With the server disabled, rebuild the host with the current fixtures. The warm launcher selects local resets at startup. The unattended host can restart the current level or load Third Person, Vehicle and Combat by their exact paths below. It waits for a different Play world and a pawn. A failed stock connection still fails the test. Checks that call editor Python directly need the stock scripting tool, including `match_live:setups,separate_process`, `peer_state_live:left_and_back`, Iris setup and `example_live`.

To check recovery, run `py -3 -m tests.warm mesh_live surface_live` on Third Person. Require the wrong-map assertion, a passing surface check and a nonzero process exit. Load Combat for the healthy mesh check. On Third Person, run `warm_reset_live:stopped`, then `--map ThirdPerson/Lvl_ThirdPerson warm_reset_live:match`, then `--map ThirdPerson/Lvl_ThirdPerson warm_reset_live:external` through the same runner. This tests restarting from no Play world and returning from two seats to one externally started Play session.

2. **Open the editor in the background before you need it,** then write your test while it starts. The command runs until the editor closes. Leave out `-Build` if the C++ has not changed.

```powershell
./tools/Start-WarmHost.ps1 -EngineRoot 'E:\Unreal Engine\UE_5.9' -HostRoot "$HOME\Documents\PWTest" -Build
```

3. **Run tests.** The runner finds the editor, waits up to 150 seconds for it (`--wait 600` during a first build), restarts Play after each test and runs the rest even if one fails. It prints one line per test and keeps the full output in `Saved/PawnWire/Warm`.

```powershell
py -3 -m tests.warm surface_live pose_live pie
```

4. **After a Python change, run it again.** Nothing needs restarting.
5. **After C++ changes, one command replaces the editor:** it closes the old one, builds, opens a new one, returns when it is ready and then runs what you name. The open editor locks the files that the build replaces, so finish every C++ edit you already know about first.

```powershell
py -3 -m tests.warm --open --build --engine 'E:\Unreal Engine\UE_5.9' --project "$HOME\Documents\PWTest" surface_live
```

Add `--private` to keep clips and sessions out of your own PawnWire folder. They then go to a new folder in the test project, and later commands find it by themselves. Without it, each command names the folder it writes to.

`py -3 -m tests.warm --close` only closes it. Both work in any state: one player, a multiplayer match or between Play sessions. The editor opened this way stays until you close it, 12 hours at most, and its launcher writes to `Saved/PawnWire/Warm/launcher.log`.

**One checkout holds the editor.** It runs the plugin of the checkout (main folder or worktree) that opened it, so `tests.warm` refuses to use, replace or close it from another one. A second `Start-WarmHost.ps1` waits 60 seconds and then stops, also while the first is still building. Nothing has to be unlocked after a crash. If a chat stopped and left its editor open, close it with `py -3 -m tests.warm --close --take`, but first make sure that chat is not working. `Build-TestHost.ps1` and `Test-PIE.ps1` do not check this when you run them directly, so run them only from the chat that holds the machine.

Where a module names its checks, `py -3 -m tests.warm match_live:join_and_leave` runs only those, separated by commas.

Several players need no other editor: `tests.match_live`, `tests.peers_live` and `tests.peer_state_live` start each setup with `play restart --players N --server listen|dedicated` in the open one. A module which leaves a multiplayer match open ends with `play restart --single`, so that the single-player tests which follow get the level they expect.

`py -3 -m tests.lyra_live` opens Lyra once and keeps it open for the next attempt. Close it with `py -3 -m tests.lyra_live --close`.

Use `--map` for another level, for example `--map VehicleTemplate/Maps/Lvl_VehicleBasic` or `--map Variant_Combat/Lvl_Combat`. The level stays until you change it. Return with `--map ThirdPerson/Lvl_ThirdPerson`. [mesh_live.py](../../tests/mesh_live.py) needs the combat level.

## One session, many checks

- **Write one module per stage, not one per check.** Give it `verify(pid)`. End with `finish_benchmark`, as [surface_live.py](../../tests/surface_live.py) does.
- **Order the checks from harmless to destructive:** reads, refusals, input, spawned fixtures, then destroying the pawn. Restart Play only when the next check needs a level you can no longer restore.
- **Let one action answer several questions.** One key press can test the wait, the receipt, the value before and after, and the picture.
- **Collect failures and report them together.** Stop early only when later results would mean nothing.
- **Wait for a condition** with `until`, `expect` or `await`, never for a guessed time.
- **While fixing, rerun only what failed.** Run the full list once, on the final code.

## Lab mode

Use a disposable `-Full` host with Both. With the editor closed, copy [WireCombat](../../examples/combat/WireCombat) to `Plugins/WireCombat` if absent. The Combat map needs that adapter. For `invoke`, `callback` and `car` also copy [LabActionProbe.h](../../tests/fixtures/LabActionProbe.h) into `Plugins/WireCombat/Source/WireCombat/Private` before building. A missing header produces `probe_not_staged`. Keep the probe out of the example itself.

For the native game-field check in `native_fields`, copy [LabGame](../../tests/fixtures/LabGame) to `Source/LabGame`. Save the original `WireTest.uproject` outside the host and add the top-level member shown here to a temporary copy used in its place.

```json
{ "Modules": [{"Name": "LabGame", "Type": "Runtime", "LoadingPhase": "Default"}] }
```

Use only a content-only host with no existing Modules entry or other game source. Refuse any file collision. Record hashes of the files you stage, including the temporary descriptor. Start without the old setup permission to test the Lab switch alone.

```powershell
py -3 -m tests.warm --open --build --no-setup --engine E:/UE_5.9 --project PATH --wait 600 lab_live:menu,optional,history,network access_checks
py -3 -m tests.warm lab_live:hold,resume,values,native_fields,denials,invoke
py -3 -m tests.warm lab_live:long_hold
py -3 -m tests.warm --map VehicleTemplate/Maps/Lvl_VehicleBasic lab_live:car
py -3 -m tests.warm --map Variant_Combat/Lvl_Combat lab_live:recipe,controls,hp,preconditions
py -3 -m tests.warm --close
```

`lab_live` exercises product commands. `long_hold` records a three-minute pause and samples editor memory. For the underlying pause experiment use `py -3 -m tests.warm lab_trial:probe,clock,external` on ThirdPerson. Run `lab_live:legacy,callback` in a normal warm launch with the old setup grant. In that same launch run `py -3 -m tests.warm --map Variant_Combat/Lvl_Combat lab_live:compatibility` for the unchanged Combat case. Neither automated run replaces a person checking the real menu and debugger.

After closing the editor, verify staged hashes before removing your copies. Restore the exact original descriptor and rebuild with `./tools/Build-TestHost.ps1 -EngineRoot E:/UE_5.9 -HostRoot PATH -Profile Both`. Leave existing adapters and changed files alone.

Run `adapters` in the shared editor. For `click_live`, keep another window in front of Unreal throughout the check, even on an unattended machine.

`Test-Recorder.ps1` also works on a `Both` host. Add `-Ticks` to check that only approved reports enter every-tick recordings. `Test-ClipPanel.ps1` checks the text of **Copy command**. Pressing the button still needs a manual check.

### Interrupted recordings

`Test-Interruption.ps1` needs a `Recorder` host and an idle PC. It starts a test editor, holds it at a chosen point and kills it. `-Phase` picks from `Unsaved`, `DuringTail`, `PauseBeforePublish`, `PauseAfterPublish` and `Record`, which kills real Editor Play with a recording and the disk copy running. All phases share the store named in its first line.

`-ExitTrial` checks normal exits instead, and one map change with the disk copy on.

Pass that store to `Test-ClipPanel.ps1 -KilledStore`. A new editor recovers every recording in it. The script then compares them with the rows which the killed editors had written down separately, and reads them with both Readers.

```powershell
./tools/Test-Interruption.ps1 -EngineRoot $engine -HostRoot $project
./tools/Test-ClipPanel.ps1 -EngineRoot $engine -HostRoot $project -JournalTrial -KilledStore "$project/Interrupt-<id>"
```

Two measurements run only when asked for. `Test-ClipPanel.ps1 -Backlog` compares a busy writer without and with the disk copy. `py -3 -m tests.recorder_blocks --safety` measures what the disk copy costs per frame; try it with `--pilot` first.

**Every script here that starts an editor turns off Unreal's crash and usage reports for it,** and stops if it cannot prove that. By default Unreal sends a report to Epic when an unattended editor is killed. A new script needs the same block from `tools/ReportBlock.ps1` or `tests/report_block.py`. A test fails without it.

### Managed Lab actor checks

For Third Person, copy [Workshop](../../examples/groups/Workshop) and [LabWorkshop](../../examples/lab/LabWorkshop) to separate, previously absent folders under the disposable host's Plugins directory before building either Both or Bridge Only. The example game owns inventory and selection. Its editor module registers a temporary crate using [PawnWireLab.h](../../PawnWire/Source/PawnWireBridge/Public/PawnWireLab.h). Use a dedicated project because Workshop binds T, E and F.

Open with `--no-setup`. Run the following in that warm editor. Each selector restarts Play unless it already changed worlds. Named Lab selectors save their own logs under `Saved/PawnWire/Warm`.

```powershell
py -3 -B -m tests.warm lab_ownership_live lab_setup_live lab_setup_live:repeat
py -3 -B -m tests.warm lab_setup_live:provider lab_setup_live:deadline lab_setup_live:access
py -3 -B -m tests.warm lab_setup_live:after lab_setup_live:double lab_setup_live:shutdown
py -3 -B -m tests.warm lab_setup_live:disconnect lab_setup_live:revoke lab_setup_live:record lab_setup_live:possession lab_setup_live:travel
```

Use `py -3 -B -m tests.warm --lab-close --close` last on a fresh standalone Play. It verifies W is held, requests a real editor close and collects the terminal receipt on the original connection. Check the resulting `lab-close-*.json` and the editor log for a clean exit. World teardown must release input and report unconfirmed actor cleanup. A disconnect alone proves neither.

The recorder check requires Both. Leave it out on Bridge Only. The provider replaces itself under the same name during initialization. The deadline check moves the cleanup deadline into the past during release. The access check injects the stop callback while the grant still appears valid. The shutdown check runs the terminal path twice in the open editor. None of these unloads a module. The double fault combines failed readiness with failed release.

Group the remaining checks with a legacy-enabled test run on the same build. Omit `--no-setup` at launch. The existing console and script fault fixtures need the legacy grant and the script fixture needs `-NoCrashReports`, which the fault host sets.

```powershell
py -3 -B -m tests.warm lab_live:legacy lab_setup_live:repeat lab_setup_live:private lab_setup_live:script
```

These tests exercise the native batch interface and the case client. The same setup file drives both Workshop variants and the changed-start refusal. A separate guard-only case must give a clean pass before any intervention. A case can interact with the temporary crate through gameplay keys and observe project facts. Direct aim, traversal, tracking and state paths to a new actor are unsupported. Guard values use exact booleans, case-sensitive strings and safe integers. Expose a boolean for physical tolerances. The no-use control leaves the crate at 100 HP. Using the press reduces the crate to 75 HP and steam to 90. Cleanup removes the crate and clears selection. Steam stays spent, so the same starting guard must refuse another attempt. Revocation denies further project callbacks. End that Play before continuing.

## What still needs its own editor

| Test | Why | Command |
|---|---|---|
| `traversal`, read-only access | They check refusals that need permissions left out at launch | `Test-PIE.ps1 -Traversal`, `-ReadOnly` |
| `aim_live:minimized` | An editor that draws off screen has no window to minimize. It shows one on the desktop for a few seconds | `py -3 -m tests.warm --open --visible --engine E:/UE_5.9 --project PATH aim_live:minimized` |
| `click_live` | Whether a click counts while Unreal is not the foreground window shows only with a window on the screen. It answers inconclusive if Unreal is in front | `py -3 -m tests.warm --open --visible --engine E:/UE_5.9 --project PATH click_live` |
| Recorder Only or Bridge Only | A project accepts one build profile, and this one is `Both` | A new project each, `Build-TestHost.ps1 -Profile Recorder`, then `Test-Recorder.ps1` |
| `recorder_pawns`: a clip across a pawn change | It starts its own game, about 15 s, on a `Both` or `Recorder` project | `py -3 -m tests.recorder_pawns --engine E:/UE_5.9 --project PATH` |
| An editor used by a person | Test editors run unattended | Start it by hand with `-PawnWireTestHost -PawnWireAttended`, which allow the fixtures and no access |
| Numbers for [Benchmarks.md](../../Benchmarks.md) | The shared editor also loads fault helpers and example adapters | `Test-PIE.ps1 -Benchmark` on a plain project |

Run these once, at the end, on the final code. The first row uses the same project, after you close the open editor.

## Planted faults

These checks plant a fault and pass only if PawnWire does not report success. Repeat them on a release build. Run [Test-PIE.ps1](../../tools/Test-PIE.ps1) three times on the same disposable WireTest host: with `-Scenario Generic` for [single-player faults](../../tests/scenario_live.py), with `-Multiplayer` for [peer faults](../../tests/peers_live.py), and with neither for [lifecycle and recording](../../tests/pie.py). The Generic run logs a script warning and an ensure on purpose.

| Planted fault | What must happen |
|---|---|
| A Blueprint script exception on the pawn | FAIL `script_error`, although the fact check passes |
| A real `ensureAlwaysMsgf` | INCONCLUSIVE `unscoped_error` once, and no stale error in the next run |
| A capability is replaced, or a mapping added, during a long key hold | Interrupted with `adapter_changed` or `target_changed`, one press and one release, the next press skipped |
| The pawn is destroyed and respawns | Old target and action handles refused; a repeated submission returns the first answer |
| A network profile is edited while it is active | Input released, `restore_failed`, and the other edit survives |
| A hit predicted locally is rejected by the server | A check for server acceptance FAILs |
| One client does not apply a replicated result | That client's check FAILs |

## A test host to drive by hand

After `Build-TestHost.ps1`, this leaves an offscreen standalone game running with live access and drive permission, for CLI commands of your own:

```powershell
./tools/Start-TestHost.ps1 -EngineRoot 'E:\Unreal Engine\UE_5.9' -HostRoot "$HOME\Documents\PWTest"
```

Add `-Setup` or `-Screenshots` only when authorized. Reuse the printed PID. Never relaunch a project to change permissions. To close a test game that you own, check its PID and put it in place of `N`:

```powershell
py -3 -c "from tests.live import session; ctx=session(N); print(ctx.__enter__()('exit_test_host'))"
```
