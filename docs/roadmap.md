# What comes after v1.0.0

This page shows where PawnWire is going. The most useful work comes first. Nothing here is a promise or a date.

**What sets the order:**

1. How many people it helps. A tool that does not run in your project is worth nothing to you.
2. Whether PawnWire is the right tool for it. Editing assets and Blueprints stays with your other tools.
3. How sure we are that it works, and how much it costs to find out.

Later versions must keep reading v1.0 clips and both v1 and v2 cases.

**Your reports change the order.** We updated the order on 28 December 2026. On 1 January 2027 longer recordings became v1.5 and the later versions moved up by one. We will revisit it after the first month of public use and before each version starts. Priorities after v1.3 are especially open to change. One real project with a problem counts more than an idea on this page.

| Version | What you will be able to do |
|---|---|
| [**v1.1**](#v11--engine-compatibility) | Use one source wheel on Unreal Engine 5.7, 5.8 and 5.9 (RC1) |
| [**v1.2**](#v12--works-in-your-project) | Use gamepads and simultaneous inputs, record vehicles and custom pawns, and check Mover compatibility (RC1) |
| [**v1.3**](#v13--extended-lab-mode) | Reuse Lab setups and create and remove test objects with project approval (RC1) |
| [**v1.4**](#v14--turn-a-bug-into-a-test) | Turn a recorded bug into a test that runs without you (RC1) |
| [**v1.5**](#v15--longer-recordings) | Keep much more of a busy game in a recording (RC1) |
| [**v1.6**](#v16--recordings-that-survive-a-crash) | See what led up to a crash |
| [**v1.7**](#v17--every-menu) | Let the agent use inventories, lists and menus inside the world |
| [**v1.8**](#v18--larger-multiplayer) | Test four players and newer networking with confidence |
| [**v2.0**](#v20--outside-the-editor) | Test a packaged development build and separate servers |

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

- **History is compressed,** so a busy game keeps far more of it within the same memory. In our test, [ten busy minutes fit with no row lost](../Benchmarks.md#how-much-of-a-busy-game-can-a-recording-keep).
- **A clip is one small file.** Update the plugin, CLI and Reader together to read it.
- **A long recording which hits a limit keeps what fit,** instead of losing everything.
- **Tests press several inputs and mouse buttons at once,** so more recorded bugs can become tests. One such test [told the broken game from the fixed one in 60 of 60 runs](../Benchmarks.md#does-a-recorded-bug-become-a-reliable-test).
- **A new input mapping,** such as one which comes with a picked-up item, no longer ends a test.

## v1.6 · Recordings that survive a crash

The last 30 seconds matter most when the game crashes, and today they are lost with it.

- **Rescue a started recording.** Parts that were already saved can be read after a crash and stay private until you share them.
- **Optional safety copies of the last seconds,** written to disk while you play. Off by default, limited in size, and deleted when you close Unreal normally.

**Done when** Unreal is killed in the middle of a recording and the clip opens up to the last good part, with the missing end clearly marked. It never claims to show the exact moment of the crash.

## v1.7 · Every menu

Buttons, text fields, sliders and scrolling work in v1.0.0. These are missing, or were never tested in a real game:

- Entries of an open dropdown, and long lists that load while you scroll.
- Drag and drop, such as moving an item to another slot.
- Menus that float in the 3D world.
- Menus and aiming for one chosen player in multiplayer.

**Done when** an agent moves an item in an inventory at three window sizes, the game confirms that the right item moved, and a cancelled drag leaves nothing held.

## v1.8 · Larger multiplayer

v1.0.0 supports up to three players in one editor. A fourth player and Unreal's newer networking system, Iris, are previews.

- Four players, reliably, on an ordinary computer.
- Iris as a supported choice.
- Show when the game corrected a player's position, and tell a late update from a wrong one.
- Checks under bad connections: loss, duplicates and changed order while players move.

**Done when** each of these passes repeated runs on a real multiplayer game and finds a planted fault beside a healthy copy.

## v2.0 · Outside the editor

PawnWire runs only inside the Unreal Editor and stays out of released games. Testing a packaged development build, or a server and clients as separate programs, needs new safety rules. That is why it is a new main version.

- First a development build of one game, switched on by hand.
- Then a separate server with two clients, where one of them can disconnect without a false pass.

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
- A visual history of the last seconds.
- Unreal's AI and navigation log inside a recording.
- Prebuilt plugins, subject to distribution rights and maintenance capacity.
- Mac and Linux.
- Pausing and stepping frame by frame.

If one of these would help you, open an issue and describe the bug you could not find.
