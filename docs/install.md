# Install PawnWire

PawnWire goes into one Unreal project. It runs in the editor only and stays out of your Shipping build.

Run every command on this page in PowerShell, from your project's folder (the one with the `.uproject` file). The installed `./Plugins/PawnWire/CLI/pw` commands also work as written in Git Bash.

## What you need

- 64-bit Windows and a matching Unreal Editor installation for the plugin. The offline reader needs neither Unreal nor a compiler.
- A C++ compiler and the Windows SDK, also for a project with only Blueprints: in the Visual Studio Installer, add **Desktop development with C++**. The free Build Tools are enough.
- About 4 GB of free space on the project's drive.
- [uv](https://docs.astral.sh/uv/), for the commands that start with `uvx`. The installed tool needs Python 3.10 or newer, or uv.
- This project **closed** in Unreal, and no `%`, `!` or `^` in its path: Unreal's build script cannot handle them.

## Choosing an engine

| Project version | Patch used for testing | Installer availability |
|---|---|---|
| 5.9 | 5.9.0 | 1.6 RC1 and 1.0 RC2 |
| 5.8 | 5.8.4 | 1.6 RC1 |
| 5.7 | 5.7.4 | 1.6 RC1 with a [Combat example limitation](limits.md#your-project) |

Use the same local 1.6 RC1 wheel on all three versions. Verify its SHA-256 against the checksum supplied with the candidate. Rebuild the plugin for each engine. A DLL built for another editor may have an incompatible BuildId.

The installer reads the project's `EngineAssociation` and checks the engine's own version file. If discovery fails, add `--engine "E:\Unreal Engine\UE_5.8"` to the install command for a 5.8 project. Use the matching installation folder on your machine. A known association that points to another engine is refused. The installer leaves the association unchanged.

Compare the detected version with the tested patch in the dry run. Other patches on the same minor line may build, but need testing on your project. Use MSVC 14.50.35732 and Windows SDK 10.0.26100.0 to match the tested setup. Avoid MSVC 14.51. After switching a project to another supported engine, close Unreal and [rebuild the installed source](#update) against that engine. If your installed version only supports the old engine, update from a compatible wheel first.

The installer backs up the existing build before rebuilding. When the recorded engine version differs or is missing, it requires fresh PawnWire editor DLLs and a fresh module receipt. Keep these files in the project, including when compiling in a separate folder.

## Install

Put the path of your wheel file in place of the example, and keep the file's own name. First look at what would happen. This writes nothing:

```powershell
uvx --from "C:\Downloads\pawnwire-1.6.0rc1-py3-none-any.whl" pw install --project . --dry-run
```

It shows the engine and compiler it found, the change to your `.uproject`, every file, and what would stop the install. If it says `Agent guides: not copied`, add `--skills` as under [Choices](#choices). Then install:

```powershell
uvx --from "C:\Downloads\pawnwire-1.6.0rc1-py3-none-any.whl" pw install --project .
```

It builds PawnWire with your project, which the installer says usually takes 2 to 5 minutes. It ends with `Installed: ...`. If the build fails, what it wrote is taken away again.

If it copied the agent guides, open a **new** agent chat before you use them, because a chat that was already running may not see them. Then the guides named `pawnwire` are missing from its list of skills.

The candidate version is `1.6.0-rc.1`. Python spells it `1.6.0rc1`. The examples use a local wheel and do not require a published tag.

**If you are an agent:** give the install at least 10 minutes or run it in the background. Add `--json` to get one reply with `status` and, if something is wrong, `reason` and `message`. `next` is a step for you: after a `failed` run the repair, and after a first install sometimes [the last step](#last-step-decide-about-an-adapter). Do not turn live access on yourself. Ask the user.

## Last step: decide about an adapter

Some games keep what decides an outcome where PawnWire cannot read it, such as in a plain C++ member or a number drawn only on the HUD. An [adapter](adapters.md) reports such values. The cheapest time to add one is now, while Unreal is closed: later it also takes a restart, in the middle of a task.

**If you are an agent:** before you report the install as done, follow [After an install](../skills/pawnwire-adapter/SKILL.md#after-an-install). It ends in one question to the user, or in none.

**If you installed by hand:** give your agent this sentence, unless you installed `recorder` or `reader`:

```text
Read "After an install" in Plugins/PawnWire/CLI/skills/pawnwire-adapter/SKILL.md and do it for this project.
```

## Check it and turn on access

1. This prints the list of commands:

```powershell
./Plugins/PawnWire/CLI/pw --help
```

2. Open the project in Unreal. **To record a bug** (`both` or `recorder`): open **PawnWire** in the toolbar next to Play and choose **Full**, because history is off until you choose. Start Play, click in the game view and press F9. Then **PawnWire → Saved clips → Copy command** gives the command that opens that one clip. See [record a bug](recording.md).
3. **To let an agent play,** you choose **Tools → PawnWire → Live access → Play and control**. It is off again each time the editor closes. See [what you allow](playing.md#what-you-allow).
4. Then these three commands show that it works: `doctor` answers `status=ok` when the game is reachable, and `describe` lists the map, the pawn and the input actions.

```powershell
./Plugins/PawnWire/CLI/pw play start
```

```powershell
./Plugins/PawnWire/CLI/pw doctor
```

```powershell
./Plugins/PawnWire/CLI/pw describe --include hud
```

With the Recorder alone there is no live access, so only step 2 applies.

---

## Choices

| `--modules` | You get |
|---|---|
| `both` (default) | Live control and recording |
| `bridge` | Live control only: an agent reads and plays |
| `recorder` | Recording only: you save bugs, and no agent can control the game |
| `reader` | The offline clip reader still needs a project folder with a `.uproject` for installation. No plugin, engine or compiler required |

| Option | What it does |
|---|---|
| `--skills auto\|none\|PATH` | Where the agent guides are copied. `auto` picks `.claude/skills` if the project has `.claude` or `CLAUDE.md`, and `.agents/skills` for Codex or Copilot files. With neither, name the folder, such as `--skills .claude/skills`. The installed tool keeps its own copy in `Plugins/PawnWire/CLI/skills` |
| `--example minimal\|car\|combat\|strategy` | Also copies one [example adapter](../examples/README.md) and its case, at a first install only. Each is written for one of Epic's template levels, and `minimal` needs an input asset named `IA_Jump`. Leave it out for your own game |
| `--engine PATH` | The engine folder, if it is not found by the name in your project |
| `--build-elsewhere` | For a project without C++ whose path has letters outside A-Z, after the answer `path_not_ascii`. It builds in a temporary folder and copies the result. The project then asks about a missing plugin if `Plugins/PawnWire` is gone, and after an engine update you run `pw update` |

From a checkout of this repository, `./pw.cmd install --project C:\Games\MyGame` does the same as the wheel.

Before packaging a Blueprint-only project with a native example, [limit the example plugin to the editor](adapters.md#packaging-and-removal) in the project's `Plugins` list. Otherwise Unreal can stage the example's descriptor. The installer edits only the PawnWire entry.

## What gets written

- The plugin, in `Plugins/PawnWire`, and the command line tool inside it, in `Plugins/PawnWire/CLI`.
- `LICENSE` and `.gitignore` in `Plugins/PawnWire`.
- The agent guides, as above.
- One entry in your `.uproject` that enables PawnWire for editor targets only.
- A list of every file written, in `Plugins/PawnWire/install.json`. What differs per computer is beside it in `install.local.json`, which Git leaves out.

Installing does not turn on live access and does not change your game's files.

## Update

For 1.6 RC1, update the plugin, CLI and any standalone Reader together. Existing cases need no conversion, and clips of formats 1 to 3 stay readable. Clips are saved in format 4, which 1.5 reads too. A clip recovered after a crash is format 5 and needs the 1.6 CLI or Reader. Rebuild native providers for the selected engine.

**To a newer version:** close the project in Unreal and run the newer wheel. Add `--dry-run` first to look.

```powershell
uvx --from "C:\Downloads\pawnwire-1.6.0rc1-py3-none-any.whl" pw update --project .
```

Plugins outside the project folder are neither copied nor restored. The update keeps your choice of modules, unless you give `--modules`. If the build fails, the previous version comes back. If something stops the update halfway, run the same command again: it first puts the previous version back. Installed files that you changed, also while the update ran, are saved in `PawnWireKept` before they are replaced. In your `.uproject`, only PawnWire's own entry changes. If you edited that entry meanwhile, the file stays as it is and the answer says where the earlier one is saved. A changed example adapter stays as it is, and may need changes to build against the new version. If a guide's own folder is a link, nothing is written there, and the answer names it.

**To build again what is already there,** after a Git clone, an engine update or deleted `Binaries`, close Unreal and run:

```powershell
./Plugins/PawnWire/CLI/pw update
```

This changes no source file and no module choice. A reader-only install has no `update` or `uninstall`: run them from the wheel.

## Teams and Git

**Commit** `Plugins/PawnWire`, your `.uproject`, the `pawnwire` guide folders if teammates' agents should have them, and what your team wrote: `.pawnwire/`, and your companion plugin's source if you have [adapters](adapters.md). The `.gitignore` inside `Plugins/PawnWire` already leaves out what a computer builds there. Your own file needs only what is left:

```gitignore
PawnWireKept/
Saved/
```

Ignore the `Binaries` and `Intermediate` of your companion plugin too. Receipts and screenshots in `Saved` can hold game data.

**To share ready-built files,** add them with `git add -f Plugins/PawnWire/Binaries`, and again after an update. They load only in the same engine build as the one that made them. We have not tried this on a second computer.

**A teammate** needs the same engine and compiler, and runs this before opening the project for the first time:

```powershell
./Plugins/PawnWire/CLI/pw update
```

Without that step, a Blueprint project opens without PawnWire and Unreal says nothing about it. A C++ project that Unreal rebuilds as it starts runs without PawnWire that time: close it and open it once more. The rebuild changes no file that you commit.

**Someone who does not have `Plugins/PawnWire` at all** can open the project as usual, because the `.uproject` entry is optional. There are two exceptions: a project installed with `--build-elsewhere` asks about the missing plugin, and a companion plugin that uses PawnWire does not work without it.

## Remove

Close the project in Unreal. Your own code that uses PawnWire must go first: delete or move each companion plugin, or set `"Enabled": false` for it in the `.uproject`. An example added by `--example` is removed with PawnWire.

```powershell
./Plugins/PawnWire/CLI/pw uninstall --dry-run
```

```powershell
./Plugins/PawnWire/CLI/pw uninstall
```

The dry run lists the files, and the build folders that go. The uninstall removes what the install wrote and what Unreal's build made for it. Files you changed or added there are moved to `PawnWireKept`. **These stay:**

| What | Where |
|---|---|
| Recordings, not encrypted, and session files | `%LOCALAPPDATA%\PawnWire` |
| Receipts, case results and screenshots | The project's `Saved` folder |
| Your adapters and cases | The project's `.pawnwire` folder |
| About 8 MB of Unreal's build caches, in a Blueprint project | `Intermediate/Build` |
| Build files, if the project has C++ or another plugin with built files | `Binaries` and `Intermediate` |
| Files that Unreal's editor build did not make, such as a DLL of your own or a packaged game. The answer names them | The project's `Binaries` |

## When a command refuses

A refused or failed command names a code. From `install`, `update` and `uninstall`:

| Code | Meaning | What to do |
|---|---|---|
| `no_engine`, `engine_version` | The engine is missing, unsupported or mismatched | Check [engine selection](#choosing-an-engine) and give the matching `--engine PATH` |
| `no_compiler`, `no_space`, `python_missing` | Something under [What you need](#what-you-need) is missing | Add it, open a new terminal and try again |
| `no_project` | Not exactly one `.uproject` here | Give `--project` the folder or the file |
| `editor_open` | The project is open, or an editor's project cannot be seen | Close Unreal |
| `in_use` | A program or terminal holds something in the plugin's folder. Nothing was changed | Close it and try again |
| `other_drive` | `Plugins` or `Saved` is a link to another drive, so an update cannot move the previous version. Nothing was changed | Put both on one drive, or uninstall and install |
| `other_project` | You typed one project's `pw` inside another project | Name the project with `--project` |
| `write_failed`, `remove_failed` | Windows refused to read, write or delete a file | Close the program that uses it, and run the same command again |
| `install_running` | Another install or its build is still running | Wait for it to end |
| `already_installed`, `not_installed` | The wrong command for what is there | `pw update`, or `pw install` |
| `folder_not_ours` | Unexpected files, a linked `Plugins/PawnWire` folder, linked PawnWire editor outputs during an installed rebuild or an `install.json` that points outside the plugin | Check the paths and back up unexpected files before moving them. Use local binaries for the rebuild. For a guide folder, `--skills none` also works |
| `not_a_bundle` | This copy of the tool, often the installed one, cannot do this | Run the command from the wheel or a checkout |
| `plugins_need_pawnwire` | Removing it would break these plugins or code | Remove or disable them first, as under [Remove](#remove) |
| `build_failed` | The build failed, and the run was undone | Read the log the answer names |
| `path_characters` | The path of the project or the engine has `%`, `!` or `^` in it | Rename or move that folder. For a project without C++, `--build-elsewhere` also works |
| `project_build_failed` | Your own code does not build | Fix it so that the project builds alone, then try again |
| `adapter_build_failed` | A plugin that uses PawnWire does not build against this version | Fix it, or disable it in the `.uproject` |
| `path_not_ascii` | The compiler cannot open a path with letters outside A-Z | Move the project, or add `--build-elsewhere` |

Other codes say in their message what to do. From the commands that talk to the game:

| Code | Meaning | What to do |
|---|---|---|
| `no_session` | Live access is off, or no editor runs this project | Turn on **Tools → PawnWire → Live access** |
| `plugin_not_built` | Installed, but Unreal cannot load it | Close Unreal, then `pw update` |
| `restart_needed` | Unreal built the project while it started, so it runs without PawnWire | Close Unreal and open the project again |
| `install_incomplete` | An install stopped halfway | Run `pw install` again from the wheel |
| `recorder_only` | Only the Recorder is installed. Clips work | `pw update --modules both`, from the wheel |
| `version_mismatch` | The tool and the plugin are different versions. Nothing was sent | Use the tool in that project's `Plugins/PawnWire/CLI`, or update the older one and restart Unreal |
