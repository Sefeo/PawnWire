# PawnWire benchmarks

Each result comes from a run on one Windows 11 PC with Unreal Engine 5.9.0 and applies to the workload shown. The [validation record](docs/validation.md) keeps the builds, file hashes, failures and earlier runs.

## Results at a glance

**PawnWire 1.5 RC1, measured on 1 January 2027.** Scripted tests of PawnWire on its own. Stock MCP was not run.

| Question | Result | Conditions and limits |
|---|---|---|
| [How much of a busy game can a recording keep?](#how-much-of-a-busy-game-can-a-recording-keep) | **The full 10 minutes, no row lost.** About 325 rows a second, 5 MB a clip | Two players, one planted load at about 25 ticks a second, two runs |
| [Does a recorded bug become a reliable test?](#does-a-recorded-bug-become-a-reliable-test) | **30 of 30** runs failed on the broken game, **30 of 30** passed on the fixed one | One planted bug in one sample game. A script recorded and reviewed it |
| [Does the same multiplayer test give the same answer?](#does-the-same-multiplayer-test-give-the-same-answer) | **840 of 840 checks passed** in 80 runs | One healthy case, two players, listen and dedicated servers, with and without lag |
| [Does recording hold up in a long session?](#does-recording-hold-up-in-a-long-session) | **90 of 90 clips complete, no row lost** | 20 short sessions and one of 30 minutes, two players, light load |
| [What does recording cost?](#what-does-recording-cost) | **About 0.1 ms** a frame with two players, **about 0.16 ms** for Full history with one | 30 fps cap. One of three two-player runs added 0.236 ms and missed its 0.2 ms limit while the PC was in use |

**Earlier builds, not repeated on this version**

| Question | Result | Conditions and limits |
|---|---|---|
| [Blind door investigation](#historical-investigation-trials-on-28-december-2026), 28 December 2026 | Both diagnosed **3 of 3**. Median time was **63.8 s** with PawnWire and **98.9 s** with stock MCP | Before the final 1.0 RC2 CLI changes. [Stock was faster in the earlier run](#blind-agent-trials) |
| [Lyra without an adapter](#can-an-agent-drive-lyra-without-a-game-adapter), 27 December 2026 | Respawn passed **3 of 3** with standard replication, **0 of 3** with the Iris preview | Warmed editors only. Two startup attempts timed out before scoring |

Across the three door chats per route, cumulative provider usage was **660,022 tokens for PawnWire** and **1,582,853 for stock MCP**. These totals include repeated context. Billing was unavailable. See [agent runs](#agent-runs) for visible transcript counts and shortened discovery replies.

## General benchmarks

Stock MCP was not run for these tests. They measure PawnWire on its own. `HOST` is a disposable test project, and [contributing](CONTRIBUTING.md#check-it-in-unreal) shows how to make one.

### How much of a busy game can a recording keep?

**All ten minutes that were asked for, with no row lost.** Two players on a dedicated server. For each player, four project reports with three fields changed on every tick, and one mapped button went down or up on every tick. That is about 325 rows a second. The busiest clip from real play we had seen held 293.

| Measure | Memory tracking on | Memory tracking off |
|---|---:|---:|
| History kept in each of two clips | 600 s, 600 s | 600 s, 600 s |
| Rows in each clip | 196,869 and 196,988 | 193,929 and 194,029 |
| Rows lost | 0 | 0 |
| Size of each clip | 5.1 MB | 5.0 MB |
| Time to open a clip with `clip show` | 0.24 s | 0.23 s |
| Time to write each clip | 18.6 s and 33.0 s | **4.3 s and 4.2 s** |
| Peak of the 64 MiB recorder budget | 51.7 MiB | 28.3 MiB |
| Peak memory the recorder held | 22.8 MiB | Not measured |

Unreal's memory tracking slows down every allocation. It is off in normal use, so expect the right-hand column. The second clip was asked for five seconds after the first, and with tracking on it had to wait for it.

A clip is written in the background, while you play on. In the run without tracking, ticks stayed 39 ms apart on average and 47 ms at most while the first clip was written, against 40 and 64 ms before it.

**Limits.** One planted load at about 25 ticks a second, one run each way. Reports have their own ceiling: about 250 changed rows a second of this kind, for all reports and players together. That is four reports which change every tick at 60 fps. In a pilot above it, with ten such reports, about 2% of their rows were lost and the clips gave the number. No limit was set for the writing time before the runs.

<details>
<summary>Pass rule and commands</summary>

Fixed before the runs: both clips hold 600 s, no row is lost, each memory figure stays below 64 MiB, both clips open, and known bookmarks at the start, middle and end are found in each. Both runs passed. The load was fixed after four pilots of 20 seconds.

```powershell
py -3 -m tests.long_run --engine ENGINE --project HOST --evidence OUTPUT
py -3 -m tests.long_run --engine ENGINE --project HOST --evidence OUTPUT2 --untracked
```

See the [saved results](docs/validation.md#ten-busy-minutes-on-1-january) for the pilots, build and hashes.

</details>

### Does a recorded bug become a reliable test?

**Every one of 120 answers was right.** In a small sample game one press of F should use an object once. A planted fault makes it count twice. The bug was recorded once, drafted into a test and reviewed once. That single test file then ran on the broken and the fixed game in turn, each time in a fresh Play.

| Game | Runs | Expected | Result |
|---|---:|---|---:|
| Broken | 30 | `FAIL`: 2 uses | 30 of 30 |
| Fixed | 30 | `PASS`: 1 use | 30 of 30 |
| Either, with the object already used | 60 | Refused before any input | 60 of 60 |

All 120 runs together took 87.5 s in one open editor.

**Limits.** One planted bug in one sample game. The test script recorded and reviewed it, not a person. No wrong answer in 30 runs means that the true rate of wrong answers is probably below about 10%.

<details>
<summary>Pass rule and commands</summary>

Fixed before the run: 30 of 30, 30 of 30 and 60 of 60. The [test guide](tests/README.md) explains how to stage the sample game and switch its fault.

```powershell
py -3 -m tests.warm --open --no-setup --engine ENGINE --project HOST --map ThirdPerson/Lvl_ThirdPerson bug_live
py -3 -m tests.warm --map ThirdPerson/Lvl_ThirdPerson bug_repeat_live
py -3 -m tests.warm --close
```

See the [saved results](docs/validation.md#a-recorded-bug-as-a-test-on-1-january).

</details>

### Does the same multiplayer test give the same answer?

**80 runs, 840 checks passed.** In a single editor session, one player walked, took damage, died, respawned and walked again while another player moved. The case checked motion, state, waits and agreement between players. Added lag was 80 ms on each sender.

| Two-player setup | Runs | Checks passed | Widest gap |
|---|---:|---:|---:|
| Listen server | 20 | 200 of 200 | 62.8 ms |
| Listen server with lag | 20 | 200 of 200 | 66.4 ms |
| Dedicated server | 20 | 220 of 220 | 60.7 ms |
| Dedicated server with lag | 20 | 220 of 220 | 61.5 ms |

**Limits.** One healthy case on one machine. It does not test detection of a planted fault. The additional four-client check ran only once and had a 187.4 ms gap. Earlier four-client runs were unreliable.

<details>
<summary>Pass rule, command and additional runs</summary>

Before the run, each check had to keep its verdict across its group of 20 with no FAIL. Count every unjudged check. None changed and none was unjudged. Each group kept one match. The [case](tests/repeat_live.py) moves the first player aside to avoid colliding with the respawned player. Before that correction, seven runs in an earlier series failed. No threshold changed.

```powershell
py -3 -m tests.warm --open --engine ENGINE --project HOST --close repeat_live
```

In separate single runs a one-player listen server passed 6 checks, one dedicated client passed 8 and four dedicated clients passed 11. A wait on the fourth client was already satisfied. The [saved results](docs/validation.md#repeatability-on-1-january) identify the build and hashes.

</details>

### Does recording hold up in a long session?

**90 clips saved, all complete, with no row lost.** Two players on a dedicated server, with a report read on every tick while Full history or a recording ran.

| Part | What it did | Result |
|---|---|---|
| 20 short sessions | Started and stopped Play 20 times in one editor and saved a clip in each | 20 of 20 clips complete |
| One session of 30 minutes | Kept a 10-minute history, made an 11-minute recording beside it, then kept changing the recording mode | 70 of 70 clips complete |

- The save at second 615 held the full 600 seconds while the long recording was still running.
- The long recording held 658 seconds with 19,729 reports for each player and not one tick missing.
- After the 30 minutes the recorder let go of its memory down to 0.07 MiB.

**Limits.** UE 5.9 only, with a light load of about 30 ticks a second. It does not cover a crash, an exit during Play or single player.

<details>
<summary>Pass rule and command</summary>

Fixed before the run: every clip passes its checksums and holds what it should, no row is lost, the save at second 615 holds at least 599 seconds, and the memory the recorder still holds after emptying has grown by at most 1 MiB over the 20 sessions and is at most 2 MiB after the long one. It grew by 0.02 MiB.

```powershell
./tools/Test-RecorderStress.ps1 -EngineRoot ENGINE -HostRoot HOST
```

See the [saved results](docs/validation.md#long-session-on-1-january).

</details>

### What does recording cost?

**About 0.1 ms of game-thread time a frame in a two-player match, and about 0.16 ms for Full history in single player.** For scale, a frame at 60 fps lasts 16.7 ms. Each run compared three seconds of recording with three seconds paused, in random order, at a 30 fps cap.

| Run | Added to a frame (95% range) | The recorder's own work | Limit | Verdict |
|---|---:|---:|---:|---|
| Two players, Lite | +0.236 ms (0.132 to 0.340) | 0.107 ms | 0.2 ms | **Missed** |
| Two players, Lite, repeated | +0.100 ms (0.060 to 0.140) | 0.108 ms | 0.2 ms | Met |
| Two players, set to Full | +0.095 ms (0.044 to 0.147) | 0.110 ms | 0.5 ms | Met |
| One player, Full | +0.080 ms (0.008 to 0.152) | **0.161 ms** | 0.5 ms | Met |

- **The first run missed its limit.** The PC was in use during it, and its repeat on a quiet PC met the limit. That is the likely cause, not a proven one. The recorder's own work was the same in both.
- **Full samples the players of a multiplayer match as Lite does.** The third run's clips hold the same rows as the first two, so it counts as a third run of the same work.
- **For Full in single player, trust the larger number.** The recorder's own timers read 0.161 ms on average and at most 0.43 ms in 95% of frames. The PC was in use during part of that run, so the comparison of whole frames is the less exact of the two.

**Limits.** One PC, two test scenes and averages only. The single-player scene had ten moving lights and one button press a second. Do not compare its number with the two-player ones. While paused, log lines, hits and effect events still reach the recorder, so their cost is not in the difference.

<details>
<summary>Pass rule, control runs, memory and commands</summary>

Fixed before the runs: the range of a control, with both sides paused, includes zero, the upper end of the recording range stays below the limit, and each memory peak stays below 64 MiB.

| Run | Pairs | Control (95% range) | Peak memory held | Peak of the 64 MiB budget |
|---|---:|---:|---:|---:|
| Two players, Lite | 30 | −0.009 ms (−0.069 to 0.052) | 0.6 MiB | 20.2 MiB |
| Two players, Lite, repeated | 30 | +0.002 ms (−0.048 to 0.052) | 0.7 MiB | 20.2 MiB |
| Two players, set to Full | 30 | +0.013 ms (−0.041 to 0.067) | 0.6 MiB | 20.2 MiB |
| One player, Full | 200 | −0.106 ms (−0.273 to 0.060) | 1.4 MiB | 21.0 MiB |

The budget figure includes 20 MiB which the recorder always reserves. The [script](tests/recorder_blocks.py) sets the number of pairs from the spread of the control. Low graphics settings, offscreen rendering, Recorder only. No garbage collection occurred in the measured frames. Unreal's memory tracking was on. Its effect on these numbers was not measured.

```powershell
py -3 -m tests.recorder_blocks --engine ENGINE --project HOST --evidence OUTPUT
py -3 -m tests.recorder_blocks --engine ENGINE --project HOST --evidence OUTPUT2 --history Full --single
```

See the [saved results](docs/validation.md#recording-cost-on-1-january).

</details>

### Can an agent drive Lyra without a game adapter?

**Measured on 27 December 2026, before 1.0.0-rc.2, and not repeated since.**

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
