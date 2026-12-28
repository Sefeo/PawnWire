# PawnWire benchmarks

These scripted checks and blind agent trials ran on Windows 11 with Unreal Engine 5.9.0. A result applies to the workload shown. The [validation record](docs/validation.md) keeps the build details, failures and earlier runs.

## Results at a glance

The first three rows are scripted PawnWire tests without stock MCP. The last row is a historical comparison by blind agents.

| Workload | Result | Conditions and limits |
|---|---|---|
| [Recording cost](#what-does-recording-cost) | **+0.100 ms** of game-thread time per frame on average | One Lite run on ThirdPerson, 60 recording/paused pairs, dedicated server and two clients at a 30 fps cap. |
| [Two-player repeatability](#does-the-same-multiplayer-test-give-the-same-answer) | **840/840 checks passed** across 80 runs | One healthy case on listen and dedicated servers, with and without lag. No planted fault. |
| [Lyra respawn without an adapter](#can-an-agent-drive-lyra-without-a-game-adapter) | **3/3** with standard replication, **0/3** with Iris preview | Warmed editors only. Two startup attempts timed out before scoring. |
| [Blind door investigation, 28 December 2026](#historical-investigation-trials-on-28-december-2026) | Both diagnosed **3/3**. Median time was **63.8 s** with PawnWire and **98.9 s** with stock MCP. | Before the final RC2 CLI changes. [Stock was faster in the earlier run](#blind-agent-trials). |

Across the three door chats per route, cumulative provider usage was **660,022 tokens for PawnWire** and **1,582,853 for stock MCP**. These totals include repeated context. Billing was unavailable. See [agent runs](#agent-runs) for visible transcript counts and shortened discovery replies.

## General benchmarks

Stock MCP was not run for these tests. They measure PawnWire on its own.

### What does recording cost?

**0.100 ms more game-thread time per frame on average** in one run of Lite history. The estimated 95% interval was 0.0415 to 0.1586 ms. This measures a dedicated server and two clients in one editor at a 30 fps cap on the ThirdPerson level. Other projects, recording settings and hardware can differ.

| Measure | Result |
|---|---:|
| 60 pairs, recording minus paused | +0.100 ms |
| 30 control pairs, both paused | +0.0423 ms (−0.0460 to +0.1305 ms) |
| Peak tagged memory | 2.6 MiB |
| Peak memory budget for admitted work | 22.125 MiB |

<details>
<summary>Pass rule, workload and command</summary>

The control interval had to include zero, the recording interval's upper end had to stay below 0.2 ms and each memory peak below 64 MiB. All passed. The [script](tests/recorder_blocks.py) compared matched three-second blocks in randomized order, with the same pawn and camera motion. Low graphics settings, offscreen rendering, Recorder only. No garbage collection occurred in the measured frames. The memory figures cover tracked allocations and the admission budget, not the whole process.

```powershell
py -3 -m tests.recorder_blocks --engine ENGINE --project HOST --evidence OUTPUT
```

See the [saved report summary](docs/validation.md#recording-cost-on-27-december) for the timing breakdown, build and hashes.

</details>

### Does the same multiplayer test give the same answer?

**80 runs, 840 checks passed.** In a single WireTest editor session, one player walked, took damage, died, respawned and walked again while another player moved. The case checked motion, state, waits and agreement between players. Added lag was 80 ms on each sender.

| Two-player setup | Runs | Checks passed | Widest gap |
|---|---:|---:|---:|
| Listen server | 20 | 200 of 200 | 51.4 ms |
| Listen server with lag | 20 | 200 of 200 | 54.4 ms |
| Dedicated server | 20 | 220 of 220 | 59.5 ms |
| Dedicated server with lag | 20 | 220 of 220 | 53.6 ms |

**Limits.** One healthy case on one machine. It does not test detection of a planted fault. The additional four-client check ran only once and had a 248.6 ms gap. Earlier four-client runs were unreliable.

<details>
<summary>Pass rule, command and additional runs</summary>

Before the run, each check had to keep its verdict across its group of 20 with no FAIL. Count every unjudged check. None changed and none was unjudged. Each group kept one match. The [case](tests/repeat_live.py) moves the first player aside to avoid colliding with the respawned player. Before that correction, seven runs in an earlier series failed. No threshold changed.

```powershell
py -3 -m tests.warm --open --engine ENGINE --project HOST --close repeat_live
```

In separate single runs a one-player listen server passed 6 checks, one dedicated client passed 8 and four dedicated clients passed 11. A wait on the fourth client was already satisfied. The [saved summary](docs/validation.md#repeatability-on-27-december) identifies the build and hashes.

</details>

### Can an agent drive Lyra without a game adapter?

**Two startup attempts timed out before any gameplay was scored.** After a separate warm-up match in each editor, the script exercised Epic's Lyra sample on L_Expanse with a dedicated server, two clients and three bots. Stock MCP was not run.

| Step | Standard replication | Iris preview |
|---|---:|---:|
| Join, move, damage, death and rejoin | 3 of 3 each | 3 of 3 each |
| Respawn | 3 of 3 | **0 of 3** |

Iris reported a Blueprint error on every respawn and rejected RPCs in one match. All three Iris commands exited with a failure. These results describe gameplay in an already warmed editor on one machine. They do not establish reliable startup.

<details>
<summary>Pass rule, commands and reproduction</summary>

Each required step had to pass at least twice in three matches with no FAIL. Respawn was required on standard replication. The known Iris respawn error was recorded separately under the original rule. All required steps met the rule. The [validation record](docs/validation.md#lyra-on-27-december) includes the startup attempts, hashes and identity checks.

On a disposable Lyra project built with Both, run the first command once, the second three times and the last once. Repeat with `--iris` on the first two commands.

```powershell
py -3 -m tests.lyra_live --project PROJECT --only join
py -3 -m tests.lyra_live --project PROJECT
py -3 -m tests.lyra_live --close
```

</details>

## Agent runs

### Historical investigation trials on 28 December 2026

The agents tested a development build before the changes to JSON summaries, standalone observations and action parsing in `1.0.0-rc.2`. The release candidate itself was not benchmarked. See [the seven scores, counting method, prompts, commands and answers](docs/validation.md#investigation-discovery-on-28-december-2026).

Three fresh gpt-6.3-astra medium chats per route used equivalent launcher hints, a ten-minute limit and fresh listen matches in one UE 5.9 editor. Each had to reproduce the difference between the joined player and host and identify the dropped RPC and ownership reason.

| Door investigation | PawnWire | Stock Unreal MCP |
|---|---:|---:|
| Correct diagnoses | 3 of 3 | 3 of 3 |
| Median elapsed seconds | 63.814 | 98.895 |
| Median seconds to the shell block sending first input | 37.427 | 61.367 |
| Shell commands across all three chats | 25 | 51 |
| Observed transcript tokens across all three chats | 31,822 | 62,090 |

All three PawnWire agents used direct trials without case files. Visible transcript counts use `o200k_base` for prompts, commands, delivered replies including discovery, progress and final answers. The tool shortened one discovery reply per stock agent, so the full unshortened transcript totals are unknown. The [earlier campaign](docs/validation.md#blind-door-agents-on-28-december-2026) favored stock on time and visible tokens in every pair under different conditions.

| Cumulative provider tokens across three door chats per route | PawnWire | Stock Unreal MCP |
|---|---:|---:|
| Input | 657,599 | 1,577,532 |
| Of which cached | 606,491 | 1,498,947 |
| Output | 2,423 | 5,321 |
| Of which reasoning | 16 | 115 |
| **Total input + output** | **660,022** | **1,582,853** |

These sums use the final `total_token_usage` counter from each door chat and include repeated context. Cached input and reasoning are already included in their respective totals. The counters are independent of the transcript reader. Billing was unavailable.

One separate First Person investigation with PawnWire verified airborne motion and an unchanged score in 28.122 s and 2,599 visible tokens. One syntax retry. Stock MCP was not run for that question.

No final-code agent comparison is quoted. The [earlier playtests](docs/validation.md#historical-agent-runs) and [frozen crescent observations](docs/validation.md#frozen-crescent-agent-runs) had different builds or conditions.

## Comparisons with stock MCP

The [28 December rerun](#historical-investigation-trials-on-28-december-2026) appears above. The earlier runs below used different builds or capture conditions.

### Earlier scripted comparisons on 27 December 2026

The [27 December rematch](docs/validation.md#scripted-rematch-on-27-december-2026) tested stock MCP with reusable Python scripts. The old six-question savings claim has been withdrawn. The tables there include losses, ties, unjudged video and the earlier image harness failure. The [comparison rule](AGENTS.md#public-benchmarks) sets the threshold for final-code claims.

The [multiplayer door rematch](docs/validation.md#door-comparison-on-27-december) also fell short of the comparison threshold. Both routes identified the dropped call. Stock used fewer estimated tokens.

### Blind agent trials

In the [earlier six door investigations](docs/validation.md#blind-door-agents-on-28-december-2026), both routes diagnosed the fault in all three attempts. Stock MCP used fewer visible transcript tokens and less wall time in every pair. The build and capture conditions changed between campaigns.

### Setup costs, paid once per session

The entry guide has changed since the [27 December setup measurement](docs/validation.md#scripted-rematch-on-27-december-2026). The earlier figures remain in the validation record.
