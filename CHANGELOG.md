# Changelog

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
