# Set up PawnWire for a game

## Choose with the user

Ask which parts they want before checking the machine. Offer these choices.

| Choice | What it does |
|---|---|
| `both` | Let an agent play and let people save clips |
| `bridge` | Let an agent inspect and control Play |
| `recorder` | Record and read clips without live control |
| `reader` | Read shared clips offline without a compiler or engine |

Find the user's `.uproject`, including in subfolders. If several projects match, ask which one to use. Run all commands from the folder containing that file, even for Reader. For example, for `Game/MyGame.uproject`, change to `Game` first so `--project .` and the relative launcher paths point to the right place.

Close the project in Unreal. For the plugin, check Windows x64, a [matching Unreal version](install.md#choosing-an-engine), Visual Studio C++ build tools, Windows SDK and 4 GB free.

## Install and verify

Install [uv](https://docs.astral.sh/uv/) for `uvx`. The installed command needs Python 3.10 or newer, or uv.

Use PowerShell. Replace `CHOICE` with the user's selection. Replace the example wheel path after `--from` with the quoted path to the local wheel. Use the 1.6 RC1 wheel for UE 5.7, 5.8 or 5.9. Check the [tested patches](install.md#choosing-an-engine) and confirm the detected engine before building. The older 1.0 RC2 supports only 5.9. With a source checkout, substitute its absolute `pw.cmd` path for the whole `uvx --from ... pw` prefix.

```powershell
uvx --from "C:\Downloads\pawnwire-1.6.0rc1-py3-none-any.whl" pw install --project . --modules CHOICE --dry-run --json
```

Read the preview. If the user wants guides and auto-detection found no agent directory, specify the project's skill directory with `--skills` on both commands. Omit it for the reader.

For plugin builds, set the shell timeout to at least 10 minutes. If the tool has a shorter limit, start the install in the background and monitor it through completion. If the tool times out, check whether the build is still running before retrying.

```powershell
uvx --from "C:\Downloads\pawnwire-1.6.0rc1-py3-none-any.whl" pw install --project . --modules CHOICE --json
```

Read the status and follow `next`. On failure, resolve the reported cause before retrying. For live installs, follow [After an install](../skills/pawnwire-adapter/SKILL.md#after-an-install) before calling setup complete. Respect a declined adapter and continue verification.

The installed commands below use `./Plugins/PawnWire/CLI/pw`. PowerShell normally selects `pw.cmd`. If it cannot resolve the launcher, use `./Plugins/PawnWire/CLI/pw.cmd` explicitly.

With Unreal closed, run `./Plugins/PawnWire/CLI/pw doctor`. Expect `no_session` with live control or `recorder_only` with just the recorder. For the reader run `./Plugins/PawnWire/CLI/pw clip --help` instead.

## Ask separately about project instructions

Ask whether to add the matching block below to the existing project instruction file. Use the project's convention, such as `AGENTS.md` or `CLAUDE.md`. Offer `AGENTS.md` if neither exists. If the answer is no, leave the files untouched.

On approval, copy only the block, including both markers. Append at a line boundary. Preserve the file's encoding, line endings and original final newline. Remember any separator you added. On a repeat, leave an identical block alone. On a module change replace only the marked block. Stop if the markers are incomplete or ambiguous. Preserve surrounding edits when removing the block and its added separator.

### Both

```markdown
<!-- pawnwire:start -->
## PawnWire
- Run commands from the folder containing the project's `.uproject`.
- For gameplay checks use the pawnwire skill. If it is unavailable, read `Plugins/PawnWire/CLI/skills/pawnwire/SKILL.md`. Start with `./Plugins/PawnWire/CLI/pw describe`.
- On no_play_world use `./Plugins/PawnWire/CLI/pw play start`. If access is off, ask the user to enable it. Never enable it yourself.
- For a recorded bug use `./Plugins/PawnWire/CLI/pw clip show ID`. Unreal can be closed.
- After changing code listed in .pawnwire/maintenance.json, use pawnwire-maintain. If unavailable, read `Plugins/PawnWire/CLI/skills/pawnwire-maintain/SKILL.md`.
- Use the project's other Unreal tools for assets and Blueprints.
<!-- pawnwire:end -->
```

### Bridge

```markdown
<!-- pawnwire:start -->
## PawnWire
- Run commands from the folder containing the project's `.uproject`.
- For gameplay checks use the pawnwire skill. If it is unavailable, read `Plugins/PawnWire/CLI/skills/pawnwire/SKILL.md`. Start with `./Plugins/PawnWire/CLI/pw describe`.
- On no_play_world use `./Plugins/PawnWire/CLI/pw play start`. If access is off, ask the user to enable it. Never enable it yourself.
- After changing code listed in .pawnwire/maintenance.json, use pawnwire-maintain. If unavailable, read `Plugins/PawnWire/CLI/skills/pawnwire-maintain/SKILL.md`.
- Use the project's other Unreal tools for assets and Blueprints.
<!-- pawnwire:end -->
```

### Recorder

```markdown
<!-- pawnwire:start -->
## PawnWire
- Run commands from the folder containing the project's `.uproject`.
- For a recorded bug use `./Plugins/PawnWire/CLI/pw clip show ID`. Unreal can be closed.
<!-- pawnwire:end -->
```

### Reader

```markdown
<!-- pawnwire:start -->
## PawnWire
- Run commands from the folder containing the project's `.uproject`.
- Read shared clips offline with `./Plugins/PawnWire/CLI/pw clip --help`.
<!-- pawnwire:end -->
```

## Check live access

Only for Both or Bridge, ask the user to open the project and choose **Tools → PawnWire → Live access → Play and control**. Wait for them. Never change access yourself. Run `./Plugins/PawnWire/CLI/pw doctor` again. If it reports `no_play_world`, start Play with `./Plugins/PawnWire/CLI/pw play start`. Run `./Plugins/PawnWire/CLI/pw describe` and report the actual map, pawn and actions. If access stays off, report the live check as pending.

## Later changes

Follow [update](install.md#update) with the new wheel. Add `--modules CHOICE` to switch parts. For removal, preview `./Plugins/PawnWire/CLI/pw uninstall --dry-run`, then run without the preview flag. Use the wheel for a reader-only install. Remove only the approved instruction block. Report issues with the failing command, version, status and redacted error. Keep paths, logs and game data private. See [security](../SECURITY.md).
