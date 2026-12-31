# Changelog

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
