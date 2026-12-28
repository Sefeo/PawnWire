# What comes after v1.0.0

This page shows where PawnWire is going. The most useful work comes first. Nothing here is a promise or a date.

**What sets the order:**

1. How many people it helps. A tool that does not run in your project is worth nothing to you.
2. Whether PawnWire is the right tool for it. Editing assets and Blueprints stays with your other tools.
3. How sure we are that it works, and how much it costs to find out.

Later versions must keep reading v1.0 clips and both v1 and v2 cases.

**Your reports change the order.** We updated the order on 28 December 2026. We will revisit it after the first month of public use and before each version starts. Priorities after v1.2 are especially open to change. One real project with a problem counts more than an idea on this page.

| Version | What you will be able to do |
|---|---|
| [**v1.1**](#v11--engine-compatibility) | Use PawnWire on Unreal Engine 5.8, then 5.7 if it passes the same checks |
| [**v1.2**](#v12--works-in-your-project) | Use gamepads and simultaneous inputs, record vehicles and custom pawns, and check Mover compatibility |
| [**v1.3**](#v13--extended-lab-mode) | Reuse Lab setups and create and remove test objects with project approval |
| [**v1.4**](#v14--turn-a-bug-into-a-test) | Turn a recorded bug into a test that runs without you |
| [**v1.5**](#v15--recordings-that-survive-a-crash) | See what led up to a crash |
| [**v1.6**](#v16--every-menu) | Let the agent use inventories, lists and menus inside the world |
| [**v1.7**](#v17--larger-multiplayer) | Test four players and newer networking with confidence |
| [**v2.0**](#v20--outside-the-editor) | Test a packaged development build and separate servers |

## v1.1 · Engine compatibility

The first priority after v1.0 is to let teams use PawnWire without upgrading their Unreal projects. The goal is one source wheel for Windows x64. The installer must build against the engine selected by the project and stop if it cannot identify a match.

1. **Qualify UE 5.8 alongside 5.9.** Check existing features on both versions. A team on 5.9 must be able to update without losing functionality.
2. **Evaluate UE 5.7 separately.** Include it in v1.1.0 if it passes in time. Otherwise ship 5.8 support first and publish the 5.7 result separately. Until a version passes, the installer continues to refuse it.

**Done when** each supported engine passes the same checks for installation, live input, recording and offline reading, Lab mode, multiplayer, updates, removal and exclusion from Shipping builds. Publish the exact engine builds tested and any limits.

## v1.2 · Works in your project

- **Recordings of any pawn.** In single player, a recording follows a walking Character. For a car, a ship or your own pawn class it should also hold movement and input.
- **Gamepad, and several inputs held together.** Sprint, steer and aim at the same time, as a player does.
- **More kinds of projects.** Projects built on Unreal's Mover system have never been tested. They either work or are refused with a clear reason.

**Done when** a car and a gamepad each pass one real example and catch one planted fault. Test a Mover pawn too. It must pass an example or give a clear reason for refusing it.

## v1.3 · Extended Lab mode

The goal is to recreate a difficult situation, try several variations and clean up each time. You decide which setup actions the project allows.

| | Player mode | Lab mode |
|---|---|---|
| **Use it for** | "Does this work for a real player?" | Reaching a situation quickly, and trying many variations |
| **It may** | Send real input | Also prepare a scene through permitted setup steps and registered game actions |
| **Its result** | Can demonstrate player reachability in a fresh Play | A modified Play can show what happens from the prepared state |
| **Who switches it on** | You grant control in Unreal | You tick Lab mode in Unreal. The existing setup launch flag retains its previous permissions |

- **In RC1**, Lab mode supports checked writes to individual values, deliberate project actions, a pause for inspection and a script that reproduces an encounter. A script runs outside Unreal and remains responsible for its own time limits.
- **For v1.3**, we will look at reusable setups and ways to create and remove test objects safely. A project may need its own initialization or cleanup code.
- **What persists.** Stopping Play ends the session. It cannot undo a save the game wrote. A new Play should check its starting conditions before sending input.

**Done when** a test can prepare the same starting conditions twice, refuse an unexpected state and clean up the test objects it created.

## v1.4 · Turn a bug into a test

Today an agent can read a recording, and it can run a test case that someone wrote. The step between them is manual.

- **A draft test from a recording.** PawnWire proposes the steps, the starting state and what to check. You or your agent review it. A draft never counts as a pass.
- **It notices a different start.** If the door is already open, the generated test reports the wrong starting state and cannot pass.
- **Run a whole folder of tests with one command.** It starts Unreal, opens the level, runs everything and closes again. The report has a standard format that build servers can read.

**Done when** a recorded bug becomes a test that fails before the fix, passes after it, and runs overnight with nobody at the computer.

## v1.5 · Recordings that survive a crash

The last 30 seconds matter most when the game crashes, and today they are lost with it.

- **Rescue a started recording.** Parts that were already saved can be read after a crash and stay private until you share them.
- **Optional safety copies of the last seconds,** written to disk while you play. Off by default, limited in size, and deleted when you close Unreal normally.

**Done when** Unreal is killed in the middle of a recording and the clip opens up to the last good part, with the missing end clearly marked. It never claims to show the exact moment of the crash.

## v1.6 · Every menu

Buttons, text fields, sliders and scrolling work in v1.0.0. These are missing, or were never tested in a real game:

- Entries of an open dropdown, and long lists that load while you scroll.
- Drag and drop, such as moving an item to another slot.
- Menus that float in the 3D world.
- Menus and aiming for one chosen player in multiplayer.

**Done when** an agent moves an item in an inventory at three window sizes, the game confirms that the right item moved, and a cancelled drag leaves nothing held.

## v1.7 · Larger multiplayer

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
