# Security and privacy

PawnWire lets a coding agent see and control a game that runs in Unreal Engine on your own PC. This page says what protects you, what does not, and how to report a problem.

## What is protected

**Live access**

- **Off until you allow it.** You turn it on in Unreal under **Tools > PawnWire > Live access**, or with a launch flag. The menu setting is off again when the editor closes.
- **Each kind of access is separate.** Reading does not allow input. Screenshots, input, and changes to the game's state each need their own permission.
- **Lab mode.** Under **Play and control**, turn on **Lab mode** only for a project you trust. This lets local callers move the player, run registered fixtures and change simulated network conditions. Closing live access, switching to read access or quitting the editor clears the tick. The separate `-PawnWireSetup` launch grant still allows those operations with drive access even when Lab mode is off. Restart without that flag to remove the launch grant. A game can save changes during Play.
- **Pausing Play.** Only the Lab mode tick with control access enables [hold and resume](docs/playing.md#hold-a-moment-in-play). A hold can outlast the agent. Use the editor to resume or stop Play. A debugger pause request that leaves no trace during a hold may be released by the agent's `resume`.
- **Field writes.** Lab mode also permits [direct scalar writes](docs/playing.md#change-one-value-in-play) in standalone Play. They bypass gameplay logic and may affect saves. Plain replicated variables can change locally. The legacy launch flag alone cannot authorize these writes.
- **Project actions.** Lab mode lets local callers invoke eligible public `PawnWireLab_*` functions on live game actors. Reserve that prefix for [deliberate test actions](docs/playing.md#run-an-action-your-project-exposes). They run project code and can save data or schedule effects after a plan ends.
- **Only this PC, only your Windows session.** The connection is a Windows pipe. It refuses other computers and other logged-in users, and every request needs a random ticket. PawnWire opens no network port and sends nothing over the network.
- **Nothing in a packaged game.** The live tools and the recorder are part of the editor only.
- **Turn Keys off before typing secrets.** PawnWire blocks game input and key capture while the Unreal console is active or a recognized text field has keyboard focus. It can miss custom login and chat fields.

**Projects, clips and cases from other people**

- **A case file** can only run PawnWire's own steps. It cannot start programs or choose where files are written, and it needs the same permissions as you do.
- **An adapter file** in `.pawnwire/adapters` can only name values to read. An adapter in C++ is a normal plugin: it can do anything.
- **A clip** is read as data. File names and links that lead out of its folder are refused.
- **`pw install`, `update` and `uninstall`** change only the project's own files that belong to PawnWire. They do not follow records or links that lead somewhere else, with one exception: if you linked the whole `Plugins`, `.claude` or `.agents` folder, or the `skills` folder in one of the last two, they work in the folder behind that link. Installed files that you changed are moved to `PawnWireKept`, not deleted. Files in `Binaries` that Unreal's editor build did not make are not deleted either.

## What is not protected

- **Programs that run as you.** Any program in your Windows session can read the ticket, your clips and your screenshots, and can use live access while it is on.
- **Clips are saved unencrypted.** Their blocks are compressed, which protects nothing. They hold positions, the names of actors and maps, your notes, and what your adapters report. With **Keys on**, they also hold the keys you pressed. Look at a clip before you give it to anyone.
- **Turn Keys off before typing secrets.** `PrivateField` recognizes the active Unreal console and keyboard focus on `SEditableText`, `SMultiLineEditableText`, `SEditableTextBox` and `SMultiLineEditableTextBox`. It can miss other text fields, including custom login and chat controls. Custom cannot disable this protection. Turning Keys off leaves earlier keys in history.
- **The disk copy of recent history** is off until you tick it, in every editor session. While it is on, up to 30 seconds of history are on disk, unencrypted, and with **Keys on** they include the keys you pressed. After a crash the copy stays until you recover or discard it. Deleting means normal file deletion: it does not overwrite the disk.
- **Names are only a hint.** PawnWire hides values whose names contain words such as `Password`, `Token` or `Email`. A secret with another name is shown.
- **Screenshots show everything in the game view,** also a chat or a player's name.
- **Text from a game can try to steer your agent.** Names, widgets and log lines come from the project. The guides tell the agent to treat them as data, but that is advice and not a barrier. Do not give an agent more access than the task needs.
- **Opening someone else's Unreal project runs its code.** Its build files, plugins and Blueprints can do anything that you can, before PawnWire is involved. `pw install` and `pw update` build the project, so they run its build files too. The same is true of Git: a repository in a downloaded folder can name programs in its own settings. Use only projects that you trust.

## What is kept, and where

| What | Where | Until |
|---|---|---|
| Clips | `%LOCALAPPDATA%\PawnWire\Clips` | You delete them. At 2 GiB, new saves are refused and a running recording stops and keeps what fit |
| Disk copy of recent history, if you turn it on | `%LOCALAPPDATA%\PawnWire\Clips` | Play ends normally, or you turn it off. After a crash it stays until you recover or discard it |
| Interrupted recordings | `%LOCALAPPDATA%\PawnWire\Clips` | You recover or discard them |
| Session files with the ticket | `%LOCALAPPDATA%\PawnWire\Sessions` | Live access ends. After a crash the file stays, but its ticket no longer works |
| Screenshots | `Saved\PawnWire\Shots` in the project | You delete them |
| Results, evidence and command counts | `Saved\PawnWire` in the project or in the folder where the command ran, or `%TEMP%\PawnWire` | You delete them |
| Your own versions of installed files | `PawnWireKept` in the project | You delete them |
| Output of a failed build | `%TEMP%\pawnwire-build-*.log` | You delete it |

`pw uninstall` leaves the first seven where they are and names the folder of the clips.

## Report a problem

**A security problem:** open the repository's **Security** tab and choose **Report a vulnerability**. Only the maintainer can read that report. Please do not open a public issue for it.

**Before you post anything in public:**

1. Look for your Windows user name and replace it. Error messages and build logs often name whole paths, and the folder after `Users` is your user name.
2. Replace the names of your project, maps and actors if they are not public. `doctor` prints the project, the map, the player's pawn and your adapters.
3. Do not attach clips, screenshots or whole logs. Copy the few lines that show the problem.
4. Never post a file from `%LOCALAPPDATA%\PawnWire\Sessions`.

## Supported versions

Only the newest release gets fixes.
