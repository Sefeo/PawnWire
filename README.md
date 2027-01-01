![PawnWire — Player one is your agent](docs/assets/banner.svg)

# Forget the MCP back-and-forth. Give your agent a direct wire.

PawnWire lets a coding agent play your Unreal Engine game, see what really happened inside it and check whether a fix works. One command can press the keys, wait for the effect and report the result from the running game.

It is also a recorder for you. When you hit a bug, press **F9**. Your agent can then study up to the last ten minutes with Unreal closed, and turn the bug into a test that runs on its own.

Keep your editing tools for assets and Blueprints. Use PawnWire when you press Play. [Install it](#install-the-release-candidate) or [see it work](#see-it-work).

**For agents setting this up** — read [agent setup](docs/agent-setup.md) and nothing else here.

## What it is good at

- **Real input with exact timing.** An agent can use keys, the mouse, a simulated gamepad, Enhanced Input and your menus. It can hold W, jump and push a stick together, [each on its own tick](docs/cases.md#simultaneous-controls). The steps run inside Unreal, so a slow reply from the model does not spoil them.
- **Facts before pictures.** It reads Blueprint-visible values, the HUD, nearby actors, menus and errors. It also says [when each effect or animation began and where](docs/visuals.md). A screenshot is for how things look.
- **The bug you saw only once.** Switch history on once and keep playing. In our test, [ten busy minutes fit into a 5 MB clip with no row lost](Benchmarks.md#how-much-of-a-busy-game-can-a-recording-keep).
- **Recorded bugs become tests.** Draft a test from a clip, review it, then [run a whole folder unattended](docs/cases.md#run-a-folder-unattended) with JUnit reports. One such test [told a broken game from the fixed one in 60 of 60 runs](Benchmarks.md#does-a-recorded-bug-become-a-reliable-test).
- **Multiplayer in one editor.** Drive [up to three players at the same moment](docs/multiplayer.md), add lag and compare what the server and each client see. PawnWire also suggests why they differ, such as a value that does not replicate.
- **Hard situations on demand.** In single player, [Lab mode](docs/reusable-lab-tests.md) can pause a moment, change one value or check the starting state before input. With a small C++ editor module it also places temporary actors and removes them afterward.
- **Verdicts that admit doubt.** An interrupted run, a wrong starting state or an unexpected error gives [`INCONCLUSIVE` with the reason](docs/cases.md#read-the-verdict), not a pass.
- **Your game as it is.** PawnWire works with C++ and Blueprint-only projects on Unreal Engine 5.7, 5.8 and 5.9. It can play and record characters, vehicles and other pawns. For values that Blueprints cannot see, add a small [adapter](docs/adapters.md).

## See it work

**Drive and check.** In the test project, F triggers a cast. This [staged interruption](docs/validation.md#a-staged-cast-interruption) stopped the montage 66 ms after it began. The effect still fired 200 ms after the key press. The screenshot shows how to run the command from the source repository. `PID` and `TOKEN` stand for the editor process ID and world token.

![F triggers a cast. The montage starts at 17 ms, stops at 83 ms and the effect activates at 200 ms.](docs/assets/terminal.svg)

**Record a bug.** Choose **PawnWire → Full**, start Play and reproduce the bug. Click in the game view and press **F9**. That saves the last 30 seconds, or up to 10 minutes if you choose a longer window. Under **Saved clips**, review the tracks, select the clip and choose **Copy command**. Paste the command into your agent chat. For everyday use, choose **Lite**. [Recording guide](docs/recording.md)

![Press F9, review the saved clip, copy its command and paste it into the agent chat.](docs/assets/record.svg)

**Turn it into a test.** For a single-player bug, record with **Keys** on. The test also needs one value that your game reports through an [adapter](docs/adapters.md), so that it has something to judge. [Draft it from the clip, state the result you expect and review it](docs/cases.md#from-a-recorded-bug-to-a-test). Then close the project and run the folder:

```powershell
./Plugins/PawnWire/CLI/pw suite Cases --project MyGame.uproject --map /Game/Maps/MyMap --output Run01
```

PawnWire starts Unreal, gives each test a fresh Play, closes the editor and writes the report.

**Ask what each player sees.** This reads one value on the server and on every client for three seconds. It shows where they differ and when each one changed. [Multiplayer guide](docs/multiplayer.md)

```powershell
./Plugins/PawnWire/CLI/pw compare 'pawn(@c2):Health' --seconds 3
```

![Two players see the same floating gem from opposite sides.](docs/assets/multiplayer.svg)

## Install the release candidate

**PawnWire 1.5 RC1** runs on Windows x64 with Unreal Engine 5.7, 5.8 and 5.9. One [source wheel](docs/install.md#choosing-an-engine) builds against the engine selected by your project. C++ and Blueprint-only projects both need the C++ build tools and the Windows SDK. Allow 4 GB for the build.

Close the project in Unreal. With [uv](https://docs.astral.sh/uv/) installed, run this in PowerShell from the project folder. Use the path to your local RC1 wheel. If you have the source checkout, you can run its `pw.cmd` instead of `uvx --from ... pw`.

```powershell
uvx --from "C:\Downloads\pawnwire-1.5.0rc1-py3-none-any.whl" pw install --project .
```

This copies PawnWire into `Plugins/PawnWire`, enables it in your `.uproject` and builds it.

| Choose | When you want to |
|---|---|
| Both (default) | Play through an agent and save bugs yourself |
| `--modules bridge` | Let an agent drive and inspect the game |
| `--modules recorder` | Save clips without live control |
| `--modules reader` | [Read shared clips](docs/install.md#choices) without Unreal or a compiler, from any folder with a `.uproject` file |

To let an agent play, choose **Tools → PawnWire → Live access → Play and control** and start Play. Then ask for something concrete, such as "check that the door in front of me opens with E". Access turns off again when you close the editor.

**Updating?** [Recordings keep much more of a busy game](docs/recording.md#limits) in 1.5 and saved clips are much smaller. PawnWire 1.4 and older cannot read the new clips, so update the plugin, CLI and Reader together. See [installation](docs/install.md) for a preview, updates and removal.

## Benchmarks

![The PawnWire mascot strains to lift a barbell loaded with code brackets.](docs/assets/benchmarks.svg)

### PawnWire on its own

Scripted tests of 1.5 RC1 on one PC with Unreal Engine 5.9, 1 January 2027. Stock MCP was not run on them.

| Question | Result | Conditions |
|---|---|---|
| [How much of a busy game can a recording keep?](Benchmarks.md#how-much-of-a-busy-game-can-a-recording-keep) | The full 10 minutes, no row lost | Two players, about 325 rows a second, two runs. Busier games can lose rows, and the clip then says how many |
| [Does a recorded bug become a reliable test?](Benchmarks.md#does-a-recorded-bug-become-a-reliable-test) | 30 of 30 runs failed on the broken game, 30 of 30 passed on the fixed one | One planted bug in one sample game, recorded and reviewed by a script |
| [Does the same multiplayer test give the same answer?](Benchmarks.md#does-the-same-multiplayer-test-give-the-same-answer) | 840 checks passed in 80 runs | One healthy case, two players, listen and dedicated servers, with and without lag |
| [Does recording hold up in a long session?](Benchmarks.md#does-recording-hold-up-in-a-long-session) | 90 of 90 clips complete, no row lost | 20 short sessions and one of 30 minutes, two players, light load |
| [What does recording cost?](Benchmarks.md#what-does-recording-cost) | About 0.1 ms a frame with two players, about 0.16 ms for Full history with one | 30 fps cap. One of three two-player runs added 0.236 ms and missed its 0.2 ms limit while the PC was in use |

### PawnWire vs. stock Unreal MCP

**PawnWire reached the same diagnosis sooner and with half the commands.** In the [28 December 2026 blind rerun](Benchmarks.md#historical-investigation-trials-on-28-december-2026), three fresh agents per route investigated why a door opened for the host alone. Agents with PawnWire could drive the joined player, compare the door on the client and the server, and see the warning for the rejected call.

| Door investigation | PawnWire | Stock Unreal MCP |
|---|---:|---:|
| Correct diagnoses | 3 of 3 | 3 of 3 |
| Median time | 63.8 s | 98.9 s |
| Shell commands across three attempts | 25 | 51 |
| Visible transcript tokens across three attempts | 31,822 | 62,090 |
| All model tokens across three attempts, with repeated context | 660,022 | 1,582,853 |

These agents used a development build before the final CLI changes in `1.0.0-rc.2`, and the trial was not repeated on 1.5. Visible counts include discovery using `o200k_base`. The tool shortened one discovery reply in each stock attempt. Billing was unavailable. In the [earlier campaign](Benchmarks.md#blind-agent-trials), under other conditions, stock was faster and used fewer visible tokens in every pair.

## Good to know

- **Editor only.** PawnWire cannot test a packaged game, and the installer keeps it out of Shipping builds.
- **Walking and jumping commands** need Character Movement. Other pawns are driven with keys, the gamepad or mapped actions.
- **Recorded tests** replay keys and buttons, not mouse or stick motion.
- **Clips hold no pictures,** and a crash loses the history that was not saved.
- **A fourth player and Iris** are previews.
- **Most tests ran on Epic's templates and test projects.** [Limits](docs/limits.md) says what was never tried, and the [roadmap](docs/roadmap.md) what comes next.

## Privacy

PawnWire opens no network port and uploads nothing. Live access is off until you turn it on, and clips stay local until you share them. A cloud agent can send what it reads to its service.

Turn **Keys** off before typing secrets. Filtering can miss custom text fields. Review clips, logs and screenshots before sharing. See [security](SECURITY.md).

PawnWire is licensed under [Apache 2.0](LICENSE). It is an independent project. Epic Games does not make or endorse it.

[License](LICENSE) · [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md)
