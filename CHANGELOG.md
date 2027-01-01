# Changelog

## 1.6.0-rc.1

For Windows x64 with Unreal Editor 5.7, 5.8 and 5.9. See [what was tested](docs/validation.md#recovery-and-saving-in-16).

- Recover a recording after Unreal crashes or is closed by force. **Check interrupted recordings** in the PawnWire menu checks what reached the disk, and recovers it as a private clip or discards it. The clip says that its end is missing.
- **Recovered clips are format 5. PawnWire 1.5 and older cannot read them.** All other clips stay format 4. Update the plugin, CLI and standalone Reader together.
- Optionally keep a disk copy of up to the last 30 seconds of history, for a crash that comes before you press a key. It is off each time the editor starts, unencrypted, limited to 32 MiB and deleted when Play ends normally.
- `clip show` on a recovered clip lists up to five chosen rows before the verified end.
- A save which could not be finished is tried again for up to 3 seconds when Unreal closes. What remains can be recovered.
- Recordings now skip values whose names look private by the same rule as live reading. This adds names with `Email`, `Auth` or `Credential`, so a switch such as `bHasAuthority` is no longer recorded. Saved clips do not change.
- A clip no longer contains an input reset from before the first pawn, which the Reader refused.

## 1.5.0-rc.1

- Save much smaller clips, faster. The same ten minutes of test rows took 5.6 MB in 2 files instead of 44.8 MB in 4,575. Every clip is now format 4: one compressed `blocks.bin` beside `manifest.json`. **PawnWire 1.4 and older cannot read clips saved by this version.** Update the plugin, CLI and standalone Reader together. Clips of formats 1 to 3 stay readable.
- Existing cases need no conversion. The live protocol and adapter interfaces are unchanged.
- Keep much more of a busy game within the same 64 MiB. In one test [ten minutes at about 325 rows a second](Benchmarks.md#how-much-of-a-busy-game-can-a-recording-keep) fit with no row lost. History older than two seconds is compressed in memory, and a detailed row counts its real size instead of at least 6 KiB.
- Save after a storm of lost rows instead of refusing the clip. A loss count can then read as **at most**, and the Reader adds `drops_at_most`, `lost_at_most` or `adapter_drops_at_most`.
- A manual recording which reaches the block limit, the 2 GiB store or the memory limit, or hits a write error, stops there and keeps what fit, instead of losing the whole recording. The panel says so, and the Reader adds `ended_early`. A rolling save which does not fit is still refused.
- A recorded number which is not finite is left out of its row, which lists it under `invalid`.
- The average and 95th percentile sampling time now include sealing history, so they can read higher than before.
- `inputs` now holds every key that `key` accepts, the left, right, middle and thumb mouse buttons, and Shift, Control and Alt, and works in guarded, Lab and suite cases. Overlapping presses in a recording draft as one `inputs` step, so a run-and-jump can become a test.
- Two presses of one button in an `inputs` schedule now need at least one tick between them. Touching presses would reach the game as one long press.
- `inputs` holds up to 1,200 ticks, up from 300, and a draft turns a press longer than 60 ticks into an `inputs` step.
- A drafted case allows for a replay at 30 fps, and review says which frame rate it needs when 60 seconds are not enough. A `wait_before` over four seconds is split.
- A case drafted with an `inputs` step keeps the frame rate of the recording. A replay more than a quarter faster or slower adds a notice to the case and suite result and keeps the verdict.
- A draft keeps held keys across the wheel, mouse and stick motion, and keys which `inputs` cannot press. Its `fix` text says what to change.
- New input mappings, such as those which come with a picked-up item, no longer end a running action, goal, key, `inputs` or Lab step. The receipt adds `mapping_changed`, and only a step which uses a removed action fails, naming it. An action which is removed and added back keeps its handle. A recording notes `mapping_changed` and writes a `reset` naming each held action which was removed, so it no longer reads as stuck movement.
- Guarded cases and suites accept `allow_errors`, so a game which logs a harmless error can still pass them.
- The combat example adapter no longer reads a destroyed object when Unreal exits, which could crash the editor on the way out. `pw update` replaces an example which the installer copied. In a copy made by hand, add `UObjectInitialized() &&` to the condition in `ShutdownModule`.
- At the recorder's memory limit, a save no longer throws away the unsaved history. The seconds which pass while it is written can be missing, later clips report them, and a tail ends early.
- Repeated contacts now share a row even with object snapshots off. Duplicate Enhanced Input names produce a notice naming skipped actions and no longer inflate the drop count.
- Movement hints can resume between separate gaps in a long recording.

## 1.4.0-rc.1

- Draft a standalone regression test from a shared recording. Review timing and expected values with the full CLI before promoting the draft to a version 1 case.
- Check declared starting facts again at input dispatch with Play and control. A wrong start stops the case before it sends a key.
- Run checked folders in a dedicated unattended editor on Windows with UE 5.7, 5.8 or 5.9. Import JUnit results and check for confirmed shutdown. A handled keyboard interruption returns 130.
- Update the plugin, CLI and standalone Reader together. Existing cases and clips need no conversion. The live protocol and adapter interfaces are unchanged.

## 1.3.0-rc.1

- Reuse a version 1 case setup with `--lab-setup` in standalone Play on UE 5.7.4, 5.8.4 and 5.9.0. Verify starting facts before input and inspect cleanup separately from the gameplay result.
- Register temporary actors in a C++ editor module. Lab mode and `--allow-setup` are required. Use gameplay keys, waits and project facts in the case. Direct targeting of a new actor is unsupported.
- Update the plugin and CLI together. Existing clips, cases and adapter registrations need no migration. The live protocol and clip schemas are unchanged.

## 1.2.0-rc.1

- Record movement and mapped actions across single-player pawn changes, including vehicles and the tested Mover example on UE 5.7.4, 5.8.4 and 5.9.0. Walking-only checks still require Character Movement.
- Use `inputs` to hold gameplay buttons and gamepad axes together for a fixed number of simulation ticks. Check the result for release confirmation. The command supports analog trigger axes only.
- Update the plugin, CLI and standalone Reader together. Existing schema 1 clips remain readable. Clips that need possession or pad data use schema 2 and require the new Reader. Live protocol 1 and both case formats remain compatible.

## 1.1.0-rc.1

This Windows x64 release candidate adds UE 5.7 and 5.8 alongside 5.9. See [tested patches](docs/install.md#choosing-an-engine) and [validation](docs/validation.md#engine-compatibility-in-11-rc1).

- Use one source wheel for C++ and Blueprint projects. The installer checks the engine association and requires fresh build outputs when retargeting.
- Close Unreal and [update](docs/install.md#update) the plugin and CLI together. Rebuild native adapters against the selected editor. Live protocol 1, schema-1 clips and both case formats remain compatible.
- On UE 5.7 the bundled Combat example can time out after a completed attack input. Use the [relative Lab setup](examples/README.md#reproduce-one-hit-with-lab-mode) for a controlled check and inspect the hit and health receipts.

## 1.0.0-rc.2

Windows x64, Unreal Engine 5.9. Update the CLI and plugin together to use multiplayer trials and timed mapped actions. Existing case and clip formats are unchanged.

- Investigate gameplay with `observe --trial`, read-only preflight and optional cross-machine state comparisons. Specify a mapped action value before or after its hold.
- Use `--brief --json` for a structured summary, or `observe --include pawn --brief` for a snapshot. Saved plan receipts retain the captured trace. Inspect motion, changes and run errors offline.
- Distinguish recent Play history from warnings collected during one run. A client-local actor name does not establish server identity.

## 1.0 release candidate

PawnWire runs in Unreal Editor on Windows with Unreal Engine 5.9. See [installation](docs/install.md) for the four module choices and [known limits](docs/limits.md) before upgrading.

- Save recent gameplay or record longer clips, inspect them offline and select tracks to share.
- Inspect the running game and drive input from the command line when the user enables live access. The setting resets when the editor closes.
- Run single-player and multiplayer cases. Compare replicated state, player movement and events across machines in one editor.
- Inspect animation, effects and material changes during a sequence. Use an editor-only companion plugin for game-specific facts.
- Use Lab mode to prepare a situation with checked writes and project actions. Stopping Play cannot undo saves made by the game.

### Recheck existing tests

Mesh dimensions now use vertices referenced by drawn triangles. Removing triangles can change the measured width or bow even if the mesh keeps its points and bounds. Review thresholds for those meshes.

Blocked aim also guards input in client-run plans, including a mouse button held for a drag. Aim again before proceeding or explicitly allow the obstruction when the test calls for it.
