# What comes after v1.0.0

This page shows where PawnWire is going. The most useful work comes first. Nothing here is a promise or a date.

**What sets the order:**

1. How many people it helps. A tool that does not run in your project is worth nothing to you.
2. Whether PawnWire is the right tool for it. Editing assets and Blueprints stays with your other tools.
3. How sure we are that it works, and how much it costs to find out.

Later versions must keep reading v1.0 clips and both v1 and v2 cases.

**Your reports change the order.** We updated the order on 28 December 2026. On 1 January 2027 longer recordings became v1.5 and the later versions moved up by one. Recording in packaged games and on Linux servers now comes before larger multiplayer, because we expect it to help more teams. Before both, a new v1.8 makes recordings show more, so that testers outside Unreal get that from the start. We will revisit it after the first month of public use and before each version starts. Priorities after v1.3 are especially open to change. One real project with a problem counts more than an idea on this page.

**Bigger teams.** From v1.9 on, PawnWire should also fit a studio with its own engine build, Perforce, testers without Unreal and separate servers. We would like one such team to try it before we fix the design of v1.9. If that could be you, open an issue.

| Version | What you will be able to do |
|---|---|
| [**v1.1**](#v11--engine-compatibility) | Use one source wheel on Unreal Engine 5.7, 5.8 and 5.9 (RC1) |
| [**v1.2**](#v12--works-in-your-project) | Use gamepads and simultaneous inputs, record vehicles and custom pawns, and check Mover compatibility (RC1) |
| [**v1.3**](#v13--extended-lab-mode) | Reuse Lab setups and create and remove test objects with project approval (RC1) |
| [**v1.4**](#v14--turn-a-bug-into-a-test) | Turn a recorded bug into a test that runs without you (RC1) |
| [**v1.5**](#v15--longer-recordings) | Keep much more of a busy game in a recording (RC1) |
| [**v1.6**](#v16--recordings-that-survive-a-crash) | See what led up to a crash (RC1) |
| [**v1.7**](#v17--every-menu) | Let the agent use inventories, lists and menus inside the world. Planned as the first stable release |
| [**v1.8**](#v18--see-hear-and-replay-a-bug) | See and hear what the player did, and turn bugs that need aiming into tests |
| [**v1.9**](#v19--recordings-from-a-packaged-game) | Record a bug in a packaged development build |
| [**v1.10**](#v110--linux-game-servers) | See what a Linux game server did when a player hit a bug |
| [**v1.11**](#v111--larger-multiplayer) | Test four players and newer networking with confidence, and record on a full server |
| [**v2.0**](#v20--outside-the-editor) | Test packaged games and separate servers automatically |

## v1.1 · Engine compatibility

**1.1.0-rc.1** adds UE 5.7 and 5.8 alongside 5.9 on Windows x64. The [installer](install.md#choosing-an-engine) checks the project association and builds for the selected engine. Shared clips can be read on Windows without Unreal.

The [compatibility results](validation.md#engine-compatibility-in-11-rc1) cover installation, gameplay, recording and Shipping exclusion. Before stable release, revisit the UE 5.7 fixed-position Combat example. The enemy can move out of range between placement and attack. A timeout leaves the hit unconfirmed.

## v1.2 · Works in your project

**1.2.0-rc.1** follows possession changes in single-player recordings. Use [`inputs`](cases.md) to hold buttons and gamepad axes together or start them on different ticks.

[Tests on all three engines](validation.md#pawn-and-input-checks-in-12-rc1) covered a vehicle, simulated gamepad input and the MoverExamples character. Physical controller testing remains open. Walking checks still need Character Movement.

## v1.3 · Extended Lab mode

The goal is to recreate a difficult situation, try several variations and clean up each time. You decide which setup actions the project allows.

| | Player mode | Lab mode |
|---|---|---|
| **Use it for** | "Does this work for a real player?" | Reaching a situation quickly, and trying many variations |
| **It may** | Send real input | Also prepare a scene through permitted setup steps and registered game actions |
| **Its result** | Can demonstrate player reachability in a fresh Play | A modified Play can show what happens from the prepared state |
| **Who switches it on** | You grant control in Unreal | You tick Lab mode in Unreal. The existing setup launch flag retains its previous permissions |

- **In RC1**, Lab mode supports checked writes to individual values, deliberate project actions, a pause for inspection and a script that reproduces an encounter. A script runs outside Unreal and remains responsible for its own time limits.
- **1.3.0-rc.1** adds [reusable setups](cases.md#guard-a-starting-state-and-remove-temporary-actors) for standalone Play. A C++ editor module can register temporary actors. Cases check declared facts and report whether cleanup succeeded.
- **What persists.** Stopping Play ends the session. It cannot undo a save the game wrote. A new Play should check its starting conditions before sending input.

**Done when** a test can prepare the same starting conditions twice, refuse an unexpected state and clean up the test objects it created.

## v1.4 · Turn a bug into a test

In **1.4.0-rc.1**, turn a shared clip into a reviewed single-player case and run it in a Windows editor project.

- [Draft a test](recording.md#draft-a-test-from-a-shared-clip) from recorded inputs and project facts. Review the timing and supply the expected result. A draft never counts as a pass.
- [Guard the start](cases.md#from-a-recorded-bug-to-a-test) with facts the game exposes. If the case requires a closed door and finds it open, it refuses input.
- [Run a folder unattended](cases.md#run-a-folder-unattended) on one map. PawnWire starts Unreal, runs each case in a fresh Play session, closes the editor and writes JUnit XML.

**Done when** a recorded bug becomes a test that fails before the fix, passes after it, and runs overnight with nobody at the computer.

## v1.5 · Longer recordings

**1.5.0-rc.1** keeps more of what happened before you save.

- **History is compressed,** so a busy game keeps far more of it within the same memory.
- **A clip is one small file.** Update the plugin, CLI and Reader together to read it.
- **A long recording which hits a limit keeps what fit,** instead of losing everything.
- **Tests press several inputs and mouse buttons at once,** so more recorded bugs can become tests. One such test [told the broken game from the fixed one in 60 of 60 runs](../Benchmarks.md#does-a-recorded-bug-become-a-reliable-test).
- **A new input mapping,** such as one which comes with a picked-up item, no longer ends a test.

## v1.6 · Recordings that survive a crash

**1.6.0-rc.1** brings back what a crash would have taken. After an interruption, open **Check interrupted recordings** to see what reached disk. In [forced-exit tests](validation.md#recovery-and-saving-in-16), the Reader could open the verified part of a recording and show where the evidence ended.

- **Rescue a started recording.** Parts that were already saved can be read after a crash and stay private until you share them.
- **Optional disk history** keeps up to 30 seconds within 32 MiB. It starts off each editor session and is removed when Play ends normally.

We also [saved ten busy minutes](../Benchmarks.md#how-much-of-a-busy-game-can-a-recording-keep) twice in one session without losing a row. A recovered clip can have a missing end. It cannot establish the crash time or cause.

## v1.7 · Every menu

Buttons, text fields, sliders and scrolling work in v1.0.0. These are missing, or were never tested in a real game:

- Entries of an open dropdown, and long lists that load while you scroll.
- Drag and drop, such as moving an item to another slot.
- Menus that float in the 3D world.
- Menus and aiming for one chosen player in multiplayer.

**Done when** an agent moves an item in an inventory at three window sizes, the game confirms that the right item moved, and a cancelled drag leaves nothing held.

**v1.7 is planned as the first stable release.** Until then every version is a release candidate.

## v1.8 · See, hear and replay a bug

Today a clip is text, and a test drafted from it leaves out mouse and stick motion. With this version a clip shows more of what the player saw and heard, and more bugs can become tests.

- **Tests that aim.** A drafted test turns the camera the way the player did, and repeats stick motion.
- **Sounds.** A clip lists which sounds started, when and where, next to the animations and effects. Sounds that bypass Unreal's own audio, as Wwise and FMOD usually do, are not listed.
- **Small pictures of the last seconds,** so you can still see a glitch that is gone when you press save. Off by default and with its own permission, because a picture can show names and chat. We will add it only if it does not slow the game down noticeably.
- **A clip as a page.** Open it in a browser, with pictures, sounds, effects and inputs on one timeline. It is one local file, and you need no agent to read it.
- **Animation events,** and the animations of one other character, such as the enemy that hit you.

**Done when** a bug that needs aiming becomes a test which fails before the fix and passes after it. A clip also reveals a planted late sound and a planted short flash, and a healthy copy shows neither.

## v1.9 · Recordings from a packaged game

Today PawnWire runs only inside the Unreal Editor. With this version, a tester without Unreal can save a clip when a bug happens. You open it and work from there.

- Recording only, in a single-player Windows build. PawnWire does not control a packaged game yet.
- For Development and Test builds, off until you switch it on for each. The tester can see that it is recording. Use it with your own testers, not in a public beta.
- **Your game's own facts come along.** [Adapters](adapters.md) will work in these builds too.
- **A clip is one file** which you can attach to a bug report. Log messages can hold addresses or account names, and pictures can show names and chat, so both stay out unless you add them. A Reader that is too old says which version it needs.
- **One file in your project sets the limits:** how much access PawnWire may get, what it never records and how long clips are kept. Launch options cannot go past them.
- **Fits a studio's setup:** checked on an engine built from source, with a guide for Perforce.
- **Shipping stays clean.** A Shipping build that includes PawnWire fails, and a command checks your finished package, including the game's executable.

**Done when** a clip from a packaged game opens on another computer with the game's own facts in it. The package check finds planted PawnWire code and passes a clean Shipping build.

## v1.10 · Linux game servers

Many studios run their game servers on Linux while everyone works on Windows.

- Record on a Linux test server and read the clip on Windows.
- Record a player in a packaged multiplayer game, and put both clips side by side to see what each side knew and when. If two events are too close to call, PawnWire says so.
- Choose whom to record. The clip says what was left out. We will test it with a few players first. Full servers follow in v1.11.
- The server opens no extra network port. Its clips can hold data about every player, so this is for test servers only.

**Done when** the two clips reveal a planted server fault, a healthy copy passes, and uneven network delay never leads to a wrong order.

## v1.11 · Larger multiplayer

v1.0.0 supports up to three players in one editor. A fourth player and Unreal's newer networking system, Iris, are previews.

- Four players, reliably, on an ordinary computer.
- Iris as a supported choice.
- Recording one player on a full server, at a cost with a fixed limit.
- Show when the game corrected a player's position, and tell a late update from a wrong one.
- Checks under bad connections: loss, duplicates and changed order while players move.

**Done when** the checks pass repeated runs on a real multiplayer game and find a planted fault beside a healthy copy. Recording one player among 64 moving characters stays within the limit.

## v2.0 · Outside the editor

Versions 1.9 and 1.10 only record outside the editor. Controlling a packaged game, and testing a server and its clients as separate programs, needs new safety rules. That is why it is a new main version.

- First control of a development build of one game, switched on by hand.
- Then a separate Linux server with two clients, where one of them can disconnect without a false pass.
- Unreal's own test tool, Gauntlet, starts the server and the clients. PawnWire plugs into it.

**Shipping builds stay excluded, always.**

## In every version

- Recordings and test cases made with an earlier 1.x version keep working, or a tool converts them.
- Install, update and removal are rehearsed on the release files.
- New claims about speed or cost need a published [benchmark](../Benchmarks.md). Comparisons with stock MCP that nobody has run yet come first. A feature that turns out worse than the usual tools is improved, narrowed or removed.
- PawnWire sends nothing home. What we know about problems comes from the reports you choose to write.

## Only if someone needs it

These ideas wait for a real project with a problem that PawnWire cannot solve today:

- Rapid pictures of very short effects, and comparing two pictures under the same light.
- Checks of foot placement and animation blending.
- Aiming arcing shots, such as grenades, at moving targets, and steering vehicles along a path.
- Text that a game draws straight onto the screen.
- Unreal's AI and navigation log inside a recording.
- Prebuilt plugins, subject to distribution rights and maintenance capacity.
- Mac, and the editor on Linux.
- Pausing and stepping frame by frame.
- Shortening a failing test to the fewest steps that still fail. This needs the replay of v1.8 first.

If one of these would help you, open an issue and describe the bug you could not find.

## Not planned

- **Consoles.** Their development tools are under NDA and cannot be part of a public project. We keep platform code in one place, so a studio with access can add its own.
- **What Unreal's own tools already do:** looking inside Niagara systems, models, textures and Blueprints, and comparing screenshots with an approved picture.
- **Load tests.** Other tools create hundreds of players. PawnWire should only keep recording while they play.
- **A cloud service, dashboards or bug tracker links.** PawnWire stays on your computers, and a clip is a file you can attach anywhere.
