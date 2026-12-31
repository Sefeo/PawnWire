![PawnWire — Player one is your agent](docs/assets/banner.svg)

# Forget the MCP back-and-forth. Give your agent a direct wire.

PawnWire lets an agent playtest your Unreal Engine game from the command line. One command can press a key, wait for the effect and report what happened inside the running game. Keep your editing tools for assets and Blueprints. Use PawnWire when you press Play.

PawnWire is licensed under [Apache 2.0](LICENSE). The installer enables it only for editor targets, keeping it out of Shipping builds.

PawnWire is an independent project. Epic Games does not make or endorse it.

**For agents setting this up** — read [agent setup](docs/agent-setup.md) and nothing else here.

## Install the release candidate

**PawnWire 1.4 RC1** targets Windows x64 and Unreal Engine 5.7, 5.8 and 5.9. One [source wheel](docs/install.md#choosing-an-engine) builds against the engine selected by your project. In single player, record pawn changes and [combine keyboard, mouse button and simulated gamepad inputs](docs/cases.md) on a tick schedule. Walking checks require Character Movement. Multiplayer supports up to three players in one editor. See [limits](docs/limits.md) for other pawn types and experimental features.

New in 1.4 RC1, [turn a recorded bug into a test](docs/cases.md#from-a-recorded-bug-to-a-test). Review the recorded inputs, choose the expected result and [run a folder unattended](docs/cases.md#run-a-folder-unattended) with JUnit reports.

In standalone Play, [reuse a Lab setup](docs/reusable-lab-tests.md) across cases. Check the starting state before input and remove temporary actors afterward. Creating actors requires a project C++ editor module.

The default install copies PawnWire into `Plugins/PawnWire`, enables it in your `.uproject` and builds it. Both C++ and Blueprint-only projects need C++ build tools and the Windows SDK.

Close the project in Unreal. With [uv](https://docs.astral.sh/uv/) installed, run this in PowerShell from the project folder. Use the path to your local RC1 wheel. If you have the source checkout, you can run its `pw.cmd` instead of `uvx --from ... pw`. Allow 4 GB for the build.

```powershell
uvx --from "C:\Downloads\pawnwire-1.4.0rc1-py3-none-any.whl" pw install --project .
```

| Choose | When you want to |
|---|---|
| Both (default) | Play through an agent and save bugs yourself |
| `--modules bridge` | Let an agent drive and inspect the game |
| `--modules recorder` | Save clips without live control |

Just reading a shared clip? [Install the reader](docs/install.md#choices) in a folder containing a `.uproject` file. The installer uses that folder to place the reader. You can read locally shared clips by ID without Unreal Engine or a compiler. See [installation](docs/install.md) for a preview, updates and removal.

## Try it in Play

For live commands, choose **Tools → PawnWire → Live access → Play and control** and start Play. Access resets when you close the editor. Keys and mouse work without Enhanced Input. See [input limits](docs/limits.md) for commands that require it.

**Drive and check.** In the test project, F triggers a cast. This [staged interruption](docs/validation.md#a-staged-cast-interruption) stopped the montage 66 ms after it began. The effect still fired 200 ms after the key press. The screenshot shows how to run the command from the source repository. `PID` and `TOKEN` stand for the editor process ID and world token.

![F triggers a cast. The montage starts at 17 ms, stops at 83 ms and the effect activates at 200 ms.](docs/assets/terminal.svg)

**Record a bug.** Choose **PawnWire → Full**, start Play and reproduce the bug. Click in the game view and press **F9** to save up to the last 30 seconds. Under **Saved clips**, review the tracks, select the clip and choose **Copy command**. Paste the command into your agent chat. It includes the clip ID so the agent can read that clip with Unreal closed. Diagnostics are excluded by default. [Recording guide](docs/recording.md)

Use **Lite** for everyday history. It samples movement less often than **Full**, which captures more detail for troubleshooting. [Compare recording modes](docs/recording.md#choose-how-much-to-keep).

![Press F9, review the saved clip, copy its command and paste it into the agent chat.](docs/assets/record.svg)

**Ask where the effect appeared.** In a second test, the effect was attached to the hand but displaced. Run the same action on a project that binds F to a cast.

```powershell
./Plugins/PawnWire/CLI/pw plan --art --delta off "key F; wait .8"
```

The reply included `50ms activated CastBurst #1 offset_cm=27`. See [visual checks](docs/visuals.md) for what a timeline or image can prove.

## Where it fits

Use [cases](docs/cases.md) for repeatable checks and [multiplayer](docs/multiplayer.md) to compare what different players see in one editor. An [adapter](docs/adapters.md) can expose game-specific values. Lab mode can prepare a situation, but stopping Play cannot undo saves your game wrote.

![Two players see the same floating gem from opposite sides.](docs/assets/multiplayer.svg)

PawnWire runs in the editor. It cannot test a packaged game, and a screenshot alone cannot establish why an action failed. See [limits](docs/limits.md) and the [roadmap](docs/roadmap.md).

## Benchmarks

![The PawnWire mascot strains to lift a barbell loaded with code brackets.](docs/assets/benchmarks.svg)

### PawnWire vs. stock Unreal MCP

**PawnWire took fewer commands to reach the same diagnosis.** Agents could drive the joined player, compare door state on the client and server, and inspect the ownership warning for the rejected call. All three PawnWire agents used direct trials without writing a case file.

In the [28 December 2026 blind rerun](Benchmarks.md#historical-investigation-trials-on-28-december-2026), three fresh agents per route investigated why the door opened for the host alone. They used a development build before the final CLI changes in `1.0.0-rc.2`.

| Door investigation | PawnWire | Stock Unreal MCP |
|---|---:|---:|
| Correct diagnoses | 3 of 3 | 3 of 3 |
| Median time | 63.8 s | 98.9 s |
| Shell commands across three attempts | 25 | 51 |
| Visible transcript tokens across three attempts | 31,822 | 62,090 |

Visible counts include discovery using `o200k_base`. The tool shortened one discovery reply in each stock attempt. Billing was unavailable. Stock was faster and used fewer visible tokens in every pair of the [earlier campaign](Benchmarks.md#blind-agent-trials).

### PawnWire on its own

In a [separate First Person investigation](Benchmarks.md#agent-runs), one PawnWire agent verified a jump and an unchanged score in 28 seconds. Stock MCP was not run on that task or the general tests below.

| Question | Result | Conditions |
|---|---|---|
| [What did recording cost?](Benchmarks.md#what-does-recording-cost) | +0.100 ms of game-thread time per frame on average | One Lite run on ThirdPerson, dedicated server and two clients, 30 fps cap. Each of 60 comparisons paired three seconds of recording with three seconds paused. |
| [Did the same test repeat?](Benchmarks.md#does-the-same-multiplayer-test-give-the-same-answer) | 840 checks passed in 80 runs | One healthy case, two players, listen and dedicated servers, with and without lag |

## Privacy

Clips stay local until shared. A cloud agent can send what it reads to its service.
Turn **Keys** off before typing secrets. Filtering can miss custom text fields.
Review clips, logs and screenshots before sharing. See [security](SECURITY.md).

[License](LICENSE) · [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md)
