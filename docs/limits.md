# What PawnWire supports, and what it does not

Read the part for what you want to do before you rely on a result. The words used here:

- **Supported:** tested as described.
- **Preview:** it works, but was tested less.
- **Refused:** PawnWire says no.
- **Never tried:** it may work or not.

The [validation record](validation.md) lists what was tested for each version. Most checks used Epic templates and test projects.

## Your project

**Recorded regression tests (preview).** [Draft and review](cases.md#from-a-recorded-bug-to-a-test) cover key and button presses, also overlapping ones, and queryable game facts in one standalone Play. Mouse and stick motion and the wheel are not replayed. Missing edges and ambiguous recordings need human review. Exact starting comparisons accept strings, booleans and safe integers. The Bridge samples the selected facts twice, including just before input. It cannot restore saves, reset external systems or prove that undeclared state matches the recording.

**Unattended folders (preview).** Use a disposable, already built Windows editor project and one level. The [suite runner](cases.md#run-a-folder-unattended) runs offscreen with sound and embedded Chromium disabled. Games that need browser widgets, sound output, multiplayer, Lab interventions or visual assertions need separate testing. Keep draft files out of the folder. A worker crash can leave an unfinished receipt. Require the completion file as well as the exit status.

**Multiplayer evidence.** A dropped call can identify a client actor without establishing its server counterpart. This happened intermittently on a dedicated server with Push Model enabled. If `server_actor` is absent, server attribution remains unknown. A comparison can include earlier warnings. Use the run diagnostics to check the current action. Iris can leave drop reporting unavailable.

**Visible editor startup.** On the test machine, Unreal reported graphics device loss shortly after Play began in 3 of 11 visible automated starts. Ten later starts at the original timing completed without device loss. The cause is unknown. If the editor crashes, keep its log and check the game state before repeating an action. See [the startup checks](validation.md#pre-freeze-verification-on-27-december-2026).

**1.6 RC1 targets** Win64 Unreal Editor 5.7, 5.8 and 5.9, Play in Editor, a possessed pawn and Enhanced Input. Walking checks need Character Movement. Gamepad tests used simulated input. Physical controllers and hot-plug behavior remain unverified.

**Refused:** packaged games. PawnWire's modules are excluded from Shipping builds, and that exclusion was checked at startup and registration, not by playing a packaged game.

**Without Enhanced Input:** `key` and `mouse` work. `do`, `jump` and `traverse` are refused and say why.

**Different versions:** the command line tool and the plugin must speak the same protocol, or nothing is sent. An adapter built with another version of `PawnWireAdapter.h` is refused until you rebuild.

See [tested patches and compiler selection](install.md#choosing-an-engine) before switching engines. Rebuild from source for the new editor. The 1.0 RC2 installer accepts only UE 5.9.

UE 5.7 and 5.8 lack the newer Play startup failure notification. PawnWire checks for cancellation and for a pending request that disappears. Cancellation and retry were tested on 5.8. A silent failure without a cancellation event or a status query remains unverified. After an uncertain start, inspect the editor and run `play status` before trying again.

On the UE 5.7.4 Combat template, the enemy can leave the attack area after activation. The bundled fixed-position case has timed out after a completed tap. For a controlled example, use the [relative Lab setup](../examples/README.md#reproduce-one-hit-with-lab-mode) and check the hit and health receipts.

UE 5.7 game UI inspection expects the standard viewport layer. A missing or ambiguous layer prevents inspection. Custom viewport layouts and embedded editor interactions still need verification. Ensure counts are process-wide and cannot identify the responsible world.

**Never tried:**

- A production game using Mover. Development tests used the MoverExamples character.
- A real project without Enhanced Input. One test pawn with direct key bindings was tried.
- A spectator, or a real title menu that never possesses a pawn.
- A new user's first try on a game that someone else maintains.

## Installing and updating

See [install](install.md).

**Know this:**

- The installer asks for 4 GB free. A build used about 3 GB in a new Blueprint project.
- A project whose path has letters outside A-Z, such as Cyrillic ones, did not build: Unreal's compiler could not open a file there. The install takes back what it wrote and answers `path_not_ascii`.
- A PawnWire checkout in a folder with `[` or `]` in its path cannot install: it stops while copying the files. A project in such a folder passed a preview, reader-only installation and an installed command. No build was tried there.
- A failed install is undone, but beside another plugin with built files, a DLL that the failed build made for your project stays in its `Binaries`.
- When build files are deleted, Unreal can start without PawnWire and say nothing. See [teams and Git](install.md#teams-and-git).
- An installer that is killed very early can leave an empty `Plugins` folder.

## The command line

- The installer refuses `%`, `!` and `^` in project paths.
- From PowerShell or Git Bash, a word without a space that holds `&`, `|`, `^`, `<` or `>` cannot pass through `pw.cmd`, and cmd.exe replaces `%NAME%`. The installed `pw`, run from Git Bash, passes all of these.
- In Git Bash, a checkout's `./pw.cmd` turns an argument such as `/Game/Maps/X` into a Windows path, and cannot take a quoted word when the checkout's path has a space. The installed `pw` keeps `/Game`, `/Engine` and `/Script`, but still rewrites a plugin's own content path.
- The installed tool drives only its own project's game. To drive another open editor on purpose, add `--pid`. A checkout's tool takes whichever single session is open.

## Playing

**Slow startup.** After 20 seconds without a successful control reply, Play can report `editor_blocked` even with a longer startup timeout. This happened twice while opening a Lyra match. Check the editor for a dialog or loading work, then read `play status` and `describe` before repeating anything. The match may already have started.

[Direct writes](playing.md#change-one-value-in-play) require one local standalone PIE world, one player and Lab mode. A readable field may still be protected. Choose a Blueprint-visible writable boolean or number on a game actor or its registered component. A Blueprint variable can have its instance-editable eye closed. Native fields need a public project runtime declaration. The only built-in engine exception is nonnegative `MaxWalkSpeed` on Character Movement.

PawnWire refuses nested paths, arrays, tags, ability attributes, private or read-only fields, configuration, setter or notification hooks and editor objects. Multiplayer and RepNotify writes are refused. Replacing an actor or component with one of the same name cannot transfer a pending write.

See [let an agent play](playing.md).

**Preview:**

- Play without a walking Character: tried on the template car, test pawns and a destroyed pawn.
- Reading game state by path. Tried on test projects and template levels. Ability attributes and tags on the player state were read only on Lyra, in multiplayer.
- Menus and other on-screen UI, turning live access on from the editor menu, and starting Play from a command.
- OCR can lose decimal points in HUD text. One reading turned `22.4` into `224`. Verify numbers against game state. Geometry estimates and specialist probes also need checking.
- `find` returns one handle for an instanced mesh. Inspect individual instances to distinguish their positions.

**Refused:** walking to a target, jumping and movement tracking without a walking Character.

**Never tried:**

- A physical keyboard and a visible cursor, live ability system abilities, custom text widgets and scenes heavy with effects.
- A real project's menu. Only test menus were used.
- Menus that float in the 3D world, separate windows, Canvas drawing, open dropdown lists and drag and drop.
- List views, multi-line or read-only fields and vertical sliders outside test menus. Slate widgets with no UMG class.
- A minimized editor, a single-player Play mode other than the level viewport, or Play that fails to start.

**Know this:**

- Movement to a target walks straight. `--nav` asks for one NavMesh path, without replanning or special links. Routes with several corners on a busy NavMesh are unverified.
- Following or timing a moving target does not prove a hit. No run confirmed that a game registered one. Aiming ahead assumes a constant speed in a straight line: no falling arcs, chasing or choosing between threats.
- `--delta` on a plan without a pawn is not refused. The plan runs and says `delta_unavailable: requires_pawn`.
- An agent with full control of the editor through another tool can click the access menu itself.
- The same input can give a different result next time. Reproduction is not guaranteed.
- Stopping or cancelling a run does not undo what it already did in the game.
- `nearby --limit` takes 1 to 15.
- Visibility flags, bounds and material names do not show that something can be seen. A ray or an animation alone does not show that a hit was accepted.
- Shape measurements from vertices work only on Unreal's stock procedural meshes. Hidden weapon traces and reused objects cannot be reliably recovered.

## Cases

See [repeatable checks](cases.md).

- **`already_true` proves nothing about the input.** A check that already held before the input still passes, and is only marked `already_true`. Read the mark.
- `clean_pass` cannot tell that the game started from a fresh save, or that an adapter told the truth.
- If your project's own automation test expects a message, PawnWire does not see it either.
- Error text has drive paths shortened. A network path, or a person's name in a message, is kept.
- A real fatal error was never run. After a hard crash there is no result to recover.
- A single-player case cannot go on after a pawn change, such as entering a vehicle or respawning. It ends with `target_changed`. Recordings do follow the new pawn.
- After a pawn change in a Lab case, PawnWire does not run your project's cleanup code. Cleanup stays blocked, and you need a fresh Play.
- A Lab case can read at most eight game facts in one frame. A setup that needs more fails.

## Recording

See [record a bug](recording.md).

**Refused:** packaged games, and recording without Editor Play.

Rolling history targets 1 to 600 seconds. The 64 MiB recorder budget includes reservations and shared work with pending saves. Total editor memory can be higher. Check the retained duration and track coverage separately. A grouped event crossing a window boundary can be omitted with a gap. The first seconds of a clip from history can lack state values, which are repeated about every 5 seconds.

**Single-player pawn recordings** follow possession. A car or custom pawn can supply position, reported velocity, view and mapped action values. Ground state and Character-specific probes still require a walking Character. Missing velocity is unknown. On UE 5.7, a pawn without a standard velocity provider can use an active Mover component's native velocity. The Mover example does not establish navigation or prediction support. Game-specific [adapter reports](adapters.md#record-state-in-clips) depend on the chosen recording detail. In Custom, select project reports and include samples when needed.

The [simultaneous controls](cases.md#simultaneous-controls) command requires drive access and one possessed local pawn. It sends gameplay viewport events. Physical controller discovery, hot-plugging and UI focus navigation are outside this check.

**Never tried, or not finished:**

- Exhaustive checks of privacy and focus, including what is recorded as the console opens and closes, and turning capture off during a recording.
- A physical keyboard, beyond a few attended checks of the save shortcut, loss of focus and a password box.
- Very large floods of spawns or logs, a full drive, and peak memory use.
- Frame rates above 60: the test computer could not hold 120.

**Know this:**

- A crash or forced exit cuts a recording off at its last checkpoint. You can [recover that part](recording.md#after-a-crash). Unsaved history is lost unless the disk copy was on. Session files can remain after a crash. Clips never expire automatically. At the 2 GiB storage quota a manual recording stops and keeps what fit, and a rolling save is refused.
- If Unreal exits while Play still runs (Ctrl+C, closing the log console, or code which forces the exit), the editor may crash on the way out. Unreal 5.7 does this without PawnWire too. A clip still being saved may then need recovery. End Play first.
- A recovered clip identifies its verified end. It cannot tell you exactly when or why Unreal stopped or how much was lost.
- The disk copy of recent history holds at most the last 30 seconds. All projects and editors together get 32 MiB for it. It can fall behind on a slow disk, and the menu then says so.
- After a crash more than about 30 seconds into a level load, the disk copy of the previous level is already gone.
- If a part of an interrupted recording is damaged after you started to recover it, the menu can refuse to discard it. Close Unreal and delete its folder by hand.
- If the writer falls behind for most of a minute during heavy play, for example on a stalled disk or with several ten-minute saves in a row on a slow PC, unsaved history can be lost.
- Two [ten-minute saves](../Benchmarks.md#how-much-of-a-busy-game-can-a-recording-keep) took 5.87 s and 6.57 s on the test PC. The second request overlapped the first. Play goes on meanwhile. Unreal waits for the save when you quit.
- At the recorder's memory limit, which only very busy games reach, the seconds which pass while a save is written can be lost. Older history stays, later clips report the gap, and a tail ends early.
- A manual recording which fails before its first block still shows REC until you press Stop.
- At the recorder's memory limit, Save can be refused during a manual recording.
- At that limit, a clip which starts just after a gap can miss a key which was already held, also when it reports no drops.
- Detailed rows have their own limit. One 2-second block of history held 499 changed rows of a small report with three fields, so about 250 a second for all reports and players together. Four such reports in all, so two for each of two players, which change every tick reach that at 60 ticks a second. Above it, rows are dropped and the clip gives the number: ten of them at about 25 ticks a second lost about 2%. A report with more or longer fields counts for more.
- There are no pictures in a clip.
- A clip saved in a format this version does not read is missing from the **Saved clips** window, without a message. The command line says `clip_format`.
- The recorder sees keys that reach the game's viewport and the events it watches. Input consumed before that is not seen, and a brief effect can leave no event.
- A missing row proves nothing. Sampling misses brief changes.
- Key filtering is best effort. Custom chat or login fields may be missed.
- One clip from a private test game had missing ticks. The cause was never confirmed.
- The [cost of recording](../Benchmarks.md#what-does-recording-cost) was measured as an average on one PC in two test scenes: Lite with two players and Full with one. The cost in a busy game, and of **Every-tick state**, was not.

## Visual checks

See [visual checks](visuals.md). They need a walking Character in single-player Play.

**Never tried:** multiplayer, packaged builds, another graphics card, memory use over a long session, and an effect that starts and ends inside one tick.

**Known to be wrong:**

- `--crop auto` can cut off part of an effect.
- Without a renderer (`-nullrhi`) effects never start, so a healthy effect looks as if it never fired.

## Multiplayer

See [multiplayer](multiplayer.md).

**Supported:** one editor process, a listen or dedicated server, up to three players with one local player each, the older replication system, version 2 cases, death, respawn, joining, leaving and added lag.

**Preview:**

- **A fourth player,** because it is not reliable on the test computer: two of six recorded runs passed, and one later run.
- **Iris.** On Lyra a respawn case cannot pass with it, because Lyra's own script error is raised as the new pawn arrives. Iris also drops a server call without a line PawnWire can list (`dropped_calls_unavailable`).
- **Duplication, reordering and loss above 1%.** They are set, read back and restored. No checked movement ran under them.

**Refused:** separate processes, split screen, more than four players, and clicking, typing, aiming or walking to a target on a chosen player.

**Tested less than it looks:**

- With three players, movement, input, events, joining and leaving were tested. Death, respawn and comparing state were tested with two players, and once each with one and with four.
- The only real game was Epic's Lyra, on a dedicated server. It crashed once in an engine assertion as a client left. No PawnWire code was on the call stack, but whether PawnWire plays a part was not tested.
- Everything ran on one computer.

**Know this:**

- "Ready" means that a player can be driven, not that the game accepts movement yet. On Lyra a new pawn began to walk 0.6 to 1.5 s after held input started with Iris, and 0.1 to 0.2 s with the older system. In later runs the pawn started as its controller stopped ignoring move input. What sets that, and why the older system starts sooner, is not proven. Let a case wait before it judges a new pawn's walk.
- One tick of old input may reach a new pawn that replaces another without a gap. This was not tried live.
- A player who joins during a run is not recorded in it.
- A value that a client is never sent can still fail a check if it is equal again at the end, and fail a wait.
- A wait for a pawn to be gone, read on another client, can end before that client's copy disappears.
- A wrong value type is noticed only once the object exists.
- Texts are compared by their first 160 characters.
- `#exists` looks for an actor every 200 ms, so an actor that lives for less can be missed.
- Classes and most object references cannot be read. A very long series of values is cut, and then the result is INCONCLUSIVE.
- The warning about dropped server calls does not say which client sent them.
- In one private test game a remote character once appeared about 31 m below its place on the server. The cause is unknown.

## Adapters

See [adapters](adapters.md). JSON adapters, actor reports and facts that point to an object are single-player. Of an adapter [laid out in groups](adapters.md#group-by-kind-of-evidence), multiplayer therefore has only the facts and events that opt in, never its lists.

**Tried, on Epic's templates:**

- Fresh agents, using the adapter skills, wrote a combat adapter and repaired the car adapter.
- The car and strategy [examples](../examples/README.md) are games without a walking Character.

**Never tried:**

- An adapter written or repaired by a person who did not write PawnWire.
- A real game decision with overlapping attempts, reused objects, or reloading code while Play runs.
- The cost of adapters for a whole frame.

**Know this:**

- A drift check compares names and types. It cannot notice that a value now means something else.
- A report cuts a list after 8 rows, so a fact by name or ID is what a case checks.
- A fact with arguments is not recorded in clips.
- There is no Blueprint node for events.
- With only the Recorder installed, a refused adapter is named only in the Output Log.
