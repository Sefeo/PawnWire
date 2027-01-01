# What was tested

Use this page to decide how far to trust PawnWire. The sections for each version come first, newest on top, with [recovery and saving](#recovery-and-saving-in-16) measured most recently. The development summary covers tests through 25 December 2026. Later sections record the [frozen-code rematch](#scripted-rematch-on-27-december-2026), [recording cost](#recording-cost-on-27-december), [repeatability](#repeatability-on-27-december) and [release verification](#pre-freeze-verification-on-27-december-2026) of 1.0. Results PawnWire can be quoted on are in [Benchmarks.md](../Benchmarks.md).

Each section names its source records under its heading; a point which comes from a different record names it. Most records stay in the private development archive, so they are named and not linked. Commit IDs such as `ae25375` belong to that private history and cannot be checked out from the public repository. What you can compare are the [file hashes](#builds-file-hashes-and-reproduction).

**Words used here:** an *adapter* is a project's own add-on which reports facts from its game, a *clip* is a saved recording, a *case* is a repeatable check, and *stock MCP* is Unreal's own MCP server without PawnWire. `Recorder`, `Bridge` and `Both` name [what is installed](install.md#choices). A *test host* is a throwaway project with test fixtures.

## Recovery and saving in 1.6

On 1 and 2 January 2027 we tested the 1.6 development code on Windows 11 with MSVC 14.50.35732. Recorder and Both compiled on UE 5.7.4, 5.8.4 and 5.9.0. The final tests used **Recorder on 5.9.0 only**. An incremental 5.9 Both build reached its 90 s limit after the build accelerator stopped two compiler processes under memory pressure. Resuming the remaining five actions succeeded within the same limit. Commit `1ed17e0` also compiled without test code, as users get it, with Both on the same three patches. Those builds were not run in Unreal.

**After interruption.** Five disposable editor processes were stopped with unsaved history, during an F9 tail, before and after publication, and during recording with disk history enabled. One restart checked the results against independent observations. Unsaved RAM history produced no clip. The two Readers agreed with the witnesses for F9, both saves, the manual recording and disk history. A copy with a torn final journal frame also passed. Normal exit and a map change passed separately. Crash reporting and usage reporting were disabled and checked on all 12 starts. No upload markers appeared in these runs. We did not trigger a fatal error or test power loss. A recovered clip shows verified evidence and cannot identify a crash time or cause.

**Optional disk history.** The [workload and commands](../Benchmarks.md#what-does-the-optional-disk-copy-cost) used a 30 s window after a 49.99 s pilot showed rotation with a 6 s window. The main run used seed `-1129950393`. The 30 control pairs included zero in their 95% interval. Across 38 measured pairs the mean increase was 0.0772 ms per frame, with a 95% interval of 0.0179 to 0.1365 ms. This passed the 0.2 ms upper limit.

| Continuous recording for 125 s with two saves | Observed | Limit |
|---|---:|---:|
| Time from seal to commit, 95th percentile | 0.167 s | Below 2 s |
| Maximum lag | 2.198 s | At most 4 s |
| Increase in median lag from first to last third | 0.033 s | At most 0.25 s |
| Peak disk history including the spare file | 0.0964 MiB | At most 32 MiB |
| Peak tagged memory and peak reservations | 0.92 and 20.252 MiB | Each below 64 MiB |
| Drops, skipped blocks and failures | 0 | 0 |

A separate run alternated the order of six pairs with and without the disk copy. All 12 observations completed three saves of 301 blocks without drops. The mean time ratio was 0.9895, with a 95% interval of 0.9478 to 1.0331. The upper limit was 1.10.

**Ten busy minutes.** In [one run without memory tracking](../Benchmarks.md#how-much-of-a-busy-game-can-a-recording-keep) both clips kept 600 s with all expected bookmarks and no reported loss. The second request came 5 s after the first. The first completed after 5.8695 s. The second data file appeared about 1 ms after that completion was observed, consistent with the two saves sharing one writer queue. This overlap explains why the second request took 6.5678 s, just above the 6.5 s investigation threshold. No pass limit applied to save time. We did not measure isolated encoding time, repeat the earlier 90-clip run or remeasure longer-term memory use.

**Reproduction.** See [the test guide](../tests/README.md) and the commands in the benchmark entries. The private records are crash-recovery-validation.md and the step 6 evidence manifests. The build used `c137e59` with the reviewed test instrumentation. SHA-256 values for that run follow.

| File | SHA-256 |
|---|---|
| UE 5.9 Recorder test module | `89c1d046432c4c5e2e1d4329829a14229606e3b4fb1d349d14191e8455c5baeb` |
| Ten-minute report | `7c2dc7f2e2f46255be2f85b22af8653461037aba143a2dbde377024806a27060` |
| Frame-cost report | `1acc9a506f1b529a5bf407c2006a60d8a29fc0e3315481f6c114b35df7a91c0d` |
| Backlog log | `1f0965dc5139e4e2b25a526ace2ae329611ebcb18162910f6b2a74ca515efcd8` |

## Longer recordings in 1.5 RC1

On 31 December 2026 and 1 January 2027 we tested a local build of `1.5.0-rc.1` on Windows 11 with MSVC 14.50.35732 and Unreal 5.7.4, 5.8.4 and 5.9.0. The product code of every run below equals commit `78c9435`, unless a line says otherwise. The [release wheel and its rehearsal](#release-wheel-and-rehearsal-on-1-january) are recorded below.

**On all three engines**

- **Recorder.** 16 of 16 starts passed: panel, Lite, two players, the writer and the writer under pressure on each engine, and killing the editor at four points of a save on 5.9.
- **Live checks.** Recording a bug and turning it into a test, guarded starts, allowed and unlisted errors, Lab setups, simultaneous inputs, changed input mappings and the two-player checks passed. Two of the two-player checks ran on 5.9 only, because they need Unreal's MCP server with its Python tools.
- **Update.** Install of 1.4 RC1, update to a development wheel, a change of modules and rollback after a planted build failure passed.

**On 5.9 only:** a folder of four cases which had to end as allowed error, timeout, failure and pass, and a run which reached its total time limit. Both released input, closed the editor and left the project unchanged.

**Offline:** 888 tests, no failure, one skipped because it needs PowerShell 7.

**Three faults found and fixed on the way**

1. At the recorder's memory limit, a pending save made it throw away the unsaved history. 1.4 has the same fault.
2. The plugin refused every guarded case with an allowed error. Only the command line tool had been changed.
3. The combat example adapter read a destroyed object when Unreal exits. It crashed one 5.8 editor while closing. 1.4 ships with this fault.

Each fix was seen to fail on the code before it, then to pass.

**Old and new clips.** A test writer saved the same 145,274 rows, 600 seconds, in both formats on 5.7. Format 3 took 44,751,583 bytes in 4,575 files and 9.6 s. Format 4 took 5,608,397 bytes in 2 files and 2.5 s. One run each, before the fixes above. The writer got its blocks unpacked there, so 2.5 s is not the time of a real save.

**Not run for this version:** a physical controller, a recorded bug in a separate game, the blind agent trials, the Lyra runs, and a crash or exit during Play. Known limits are in [limits](limits.md#recording).

### Ten busy minutes on 1 January

Record: release-1.5.0.md. UE 5.9.0 CL 61469031, WireTest, Recorder only, 30 fps cap, low graphics, offscreen. The [command, load and rule](../Benchmarks.md#how-much-of-a-busy-game-can-a-recording-keep) were fixed after four pilots of 20 seconds.

| Pilot, reports for each player | Rows a second | Rows lost in the two clips |
|---|---:|---:|
| 3, with 3 fields | 223 | 0 and 0. Load too light |
| 5, with 3 fields | 319 | 98 and 120 |
| 5, with 1 field | 322 | 2 and 2 |
| 4, with 3 fields, and a mapped button. Used | 323 | 0 and 0 |

A two-second block held 499 report rows where rows were lost and 408 in the load used.

- **With `-LLM`:** two clips of 600 s, 196,869 and 196,988 rows, 5,101,601 and 5,107,277 bytes, no loss. Writing took 18,575.5 and 33,021.3 ms. Peak 22.831 MiB tagged and 51.721 MiB admission.
- **Without `-LLM`:** 193,929 and 194,029 rows, 4,988,565 and 4,991,120 bytes, no loss. Writing took 4,278.9 and 4,247.5 ms. Admission peak 28.288 MiB. The tagged peak cannot be read.
- A separate pass over the four clips found every report of both players on every tick, with a longest gap of 64 ms.
- While the first clip without tracking was written, the second recorded 110 ticks, 38.9 ms apart on average and 47.0 ms at most. The 14,795 ticks before it had 40.2 and 64.0 ms.

The untracked run first ended without a verdict, because the script refused a run without `-LLM`. It gained the `--untracked` option afterward and judged the same folder. No rule changed.

SHA-256 prefixes of the two report.json files were `627fdd7a2963509c` and `1d3379cedf18e9a2`.

### A recorded bug as a test on 1 January

UE 5.9.0, WireTest with Both and the Workshop sample, staged by `stage_double_use.py`. `bug_live` recorded the planted double use, drafted it, reviewed it and wrote one case, SHA-256 prefix `babf26c4aa296672`. `bug_repeat_live` then alternated the broken and the fixed game in 60 fresh Plays and ran the case twice in each. Broken 30 of 30 `FAIL` with 2 uses, fixed 30 of 30 `PASS` with 1 use, 60 of 60 second runs `wrong_start` without input. The module took 87.5 s. The result bug-repeat.json has the prefix `4fac64f0c287aadd`.

### Repeatability on 1 January

UE 5.9.0, WireTest with Bridge only, new offscreen editor, the command in [Benchmarks](../Benchmarks.md#does-the-same-multiplayer-test-give-the-same-answer). The module took 1,146.9 s. Listen server without and with 80 ms outbound lag, then dedicated without and with lag, each passed 20 of 20 with 200, 200, 220 and 220 checks. No changes, failures or unjudged checks. Widest sampling gaps in ms were 62.8, 66.4, 60.7 and 61.5. Additional one-shot listen-1, dedicated-1 and dedicated-4 passed 6, 8 and 11 checks with maximum gaps of 48.3, 47.0 and 187.4 ms. On dedicated-4, `until @c4[1]` was already true. SHA-256 prefix of repeat.json `df421f99158ab980`.

### Long session on 1 January

`Test-RecorderStress.ps1` with its defaults, two clients on a dedicated server, 11:41 to 12:14. A shorter run of 3 sessions and 2 minutes passed first.

- **Restart:** 20 sessions, 20 clips, no loss. Tagged memory after emptying was 21,060 bytes after the first and 40,160 after the last. About 1 KB a session fits the list of saved clips, which gains an entry with each one. That is read and calculated, not traced.
- **Churn:** 1,800 s, 70 clips (50 Full, 19 Lite, 1 manual), no loss. The save at second 615 held 600 s. The manual recording held 658.0 s and 19,729 every-tick reports for each player, with no tick missing. 77,504 bytes after emptying, 2.9 MiB at most in a sample, admission peak 25.0 MiB.

SHA-256 prefixes of the two results.json files were `e3e1be4cb9ef7a25` and `dd66f6b159d9fed5`.

### Recording cost on 1 January

The [commands, rule and results](../Benchmarks.md#what-does-recording-cost). WireTest, Recorder only, offscreen, low graphics, `-LLM` on. No garbage collection in a measured frame.

| Run | Mean (95% range), ms | Spread | Recorder's own work, mean and p95 | Seed | report.json |
|---|---:|---:|---:|---:|---|
| Two players, Lite | 0.2361 (0.1322 to 0.3399) | 0.2780 | 0.1074, 0.1459 | 231112642 | `ac2954aed161c248` |
| Two players, Lite, repeated | 0.0997 (0.0598 to 0.1396) | 0.1068 | 0.1080, 0.1392 | -1678563344 | `e09efa96eaa72d2e` |
| Two players, set to Full | 0.0951 (0.0436 to 0.1466) | 0.1379 | 0.1100, 0.1437 | 1231178221 | `490c7aa87f72c097` |
| One player, Full | 0.0797 (0.0075 to 0.1519) | 0.5174 | 0.1605, 0.4304 | 1014866896 | `6766a968c034b241` |

- **First run, verdict `no_claim`.** Files were deleted and terminal commands ran on the PC during it. Of nine clearly slow blocks eight were recording and one was paused, so outside load alone may not explain it. In the repeat nobody used the PC and other programs took 69 processor seconds in 528 s.
- **Set to Full with two players** was meant to measure Full. Its clips hold the same rows as Lite, so it does not. The script now refuses such a run.
- **One player, Full.** Other programs took 392 processor seconds in 1,524 s. Frames without recording took 6.9 ms in the first 142 pairs and 8.3 ms in the last 58, when a few paused blocks were 2 to 3 ms slower. The first 142 pairs alone give 0.136 ms (0.085 to 0.187) and the median of all pairs is 0.152, close to the recorder's own 0.161. This split was chosen after seeing the data. It explains the gap and is not a result.
- These runs cannot show that 1.5 is faster or slower than the 0.100 ms of [27 December](#recording-cost-on-27-december). One run is accurate to about 0.06 ms.

### Checks by hand on 1 January

Record: release-1.5.0.md. UE 5.9.0, WireTest, Recorder only, a visible editor, **Full** with **Keys** on, a person at the PC. Test fixtures showed a password box in the game view and forced one write failure.

| Check | Result |
|---|---|
| Save with F9 | Passed. F9 in the game view saved a clip. With an editor panel focused it saved nothing |
| Focus lost while a movement key was held | Passed. The character went from 600 cm/s to 0 and stayed there, also after focus returned. The clip marks the reset and the resume, and has no release row for the key |
| Password box | Passed. F9 did nothing while typing in it. The clip saved right after held no key rows |
| Recording which ends early | Passed. After the write failure the recording kept 2.0 s, with `ended_early` `write_failed` and 150 rows counted as dropped, and could be read. The next recording ran 13.8 s without loss. The words of the message on screen were not noted |
| Physical controller | Not tried. None was at hand |
| A bug in a separate game | Not tried. No known bug was at hand |

SHA-256 prefixes: Attended.inl `26456e4ee8db5ab5`, RecorderPIE.inl `9404eaa864f6971e`, RecorderSmoke.inl `a4fa066be90c3cf0` (one comment changed after the build), UnrealEditor-PawnWireRecorder.dll `56b6d949202be622`.

### Release wheel and rehearsal on 1 January

Record: release-1.5.0.md. The wheel is `pawnwire-1.5.0rc1-py3-none-any.whl`. Its SHA-256 is `c0fd60cfd00fc6738c0a8402116d45c54b9ca3c3f65e4f497e553962c6511cfa`. We built it twice with uv 0.14.0, from two fresh clones of commit `49a7155`, with the same result. That commit differs from `78c9435` in documents, test fixtures and one sentence of the skill, not in the plugin or the code of the command line tool. The 888 offline tests ran on it with no failure and the same one skipped.

**UE 5.9.0, full rehearsal.** All 13 scripted steps passed in 1,395 s, with MSVC 14.50.35732 on engine CL 61469031. They covered a C++ install of 1.4 RC1 and the update from it, Shipping exclusion, a prebuilt plugin, Bridge only, rollback after a planted build failure, removal, a fresh Blueprint install, Recorder only, the Reader and its removal, and Shipping builds with the example adapters and one planted reference. We also cooked a C++ Shipping game, checked its receipt, staged files and manifests, and launched it for 20 seconds: PawnWire and the Combat adapter stayed out.

**UE 5.7 and 5.8.** Not rehearsed again. An earlier build of 1.5, wheel SHA-256 prefix `402d4c0266b87047`, passed four steps on each: C++ install of 1.4 RC1, update, Bridge only and rollback. The release wheel differs from it in the plugin's release number and one sentence of the skill.

**Versions.** `doctor` reported 1.5.0-rc.1 for both the command line tool and the plugin, and protocol 1. It ran against an editor on a copy of a project which the release wheel had installed into, with the adapters removed because they had no editor build there.

**Old and new clips.** The release wheel's command line tool showed and gave the coverage of 80 clips of format 1, 4 of format 2 and 4 of format 3, saved by test builds which reported 1.4.0-rc.1. The tool of the released 1.4.0-rc.1 wheel refused a 1.5 clip with `clip_format`.

### Hashes for 1 January

SHA-256 prefixes, files as checked out on Windows. The scripts marked with two values gained options between the first runs and the single-player and long-session runs. Their rules for the earlier runs did not change.

```
041c1ffdb1cdb14a  PawnWire/Source/PawnWireRecorder/Private/WireRecorder.cpp
0814999a9b9ad352  PawnWire/Source/PawnWireRecorder/Private/WireClip.cpp
e9993571891e708d  PawnWire/Source/PawnWireBridge/Private/WirePeers.cpp
94ee095e8c4aa9db  PawnWire/Source/PawnWireBridge/Private/WirePeerState.cpp
8d562591274a1065  cli/peers.py
a2e7a46b60d18ea6  cli/pw.py
ef551270e1c5777c, 0578c7544038da45  tests/long_run.py
3241398008ab0210, 14bd078cf24259b9  tests/recorder_blocks.py
084c95ae8066fe73, c614c01121ea2a1b  tests/native/Recorder/BlockTrial.inl
1ffe486957c68080, f258ebdf0f68cd74  tests/native/Recorder/RecorderPIE.inl
bd458cd0d8be50d8  tests/native/Recorder/PeerTrial.inl
6de9a5933e4e7a64  tests/native/Recorder/RecorderStress.inl
1857406eabbd1898  tests/recorder_stress.py
6af9da389bc4108c  tests/repeat_live.py
dd3bd7c3d0bf0ded  tests/match_live.py
f16c861585069432  tests/bug_live.py
3deb7ff39428b3aa  tests/bug_repeat_live.py
874d2b6431a6c299  tests/stage_double_use.py
eeb8bf2f9fbfb90a, 62367d4a4b4df9b1  Recorder only, UnrealEditor-PawnWireRecorder.dll
861f2030d541300d  Bridge only, UnrealEditor-PawnWireBridge.dll
f1b04529c4d8038f  Both, UnrealEditor-PawnWireBridge.dll
79d802b4b8aec6ed  Both, UnrealEditor-PawnWireRecorder.dll
```

## Bug to test in 1.4 RC1

On 31 December 2026 we built the local Windows candidate twice. Both copies of `pawnwire-1.4.0rc1-py3-none-any.whl` had SHA-256 `7428b2570769b4a3378c3a98e51147ce68f122d7da6130181d90fb2b483f96bc`. All 833 offline tests passed with no skips. On Unreal 5.9.0, the installed CLI and plugin both reported `1.4.0-rc.1` and protocol 1.

We tested installed Bridge and Both profiles on Windows with Unreal 5.7.4, 5.8.4 and 5.9.0. Each Bridge run caught a double use, refused a mismatched start before input and passed a control in a new Play world. Both passed the healthy pair on each version. On 5.9 a detached job ran the same pair with the fault enabled and then disabled. The suite returned 1 and then 0. All 410 tracked inputs matched. The editors exited normally despite two startup condition errors per launch.

The scheduled development run started at 23:34 local time on 30 December. The scheduled RC1 run started at 11:18 on 31 December. Both used the same reviewed case, with no console, stdin or manual grant. Only the development build ran at night.

On 5.7, Ctrl+C during a key hold produced one press and one release, blocked the next case and returned 130. Killing the supervisor separately closed the owned editor without a final result. Forced termination left stale session files in the isolated test store and cannot confirm key release.

Earlier local builds exposed a missing release on interruption and a lost Play request during startup. The tested build waits for cleanup after an interruption and checks for three consecutive idle responses before the first Play request. A later stall can still stop a suite. The runs used offscreen rendering with the browser disabled. They do not cover browser-dependent games or a long soak.

The 5.9.0 rehearsal passed all 13 scripted steps, including a fresh Blueprint install, C++ update from 1.3 RC1, rollback after a planted build failure, removal, reading a retained clip and Shipping builds with and without example adapters. We also cooked a C++ Shipping game and checked its receipt, staged files, manifests and a 20-second launch. PawnWire and all five tested adapters stayed out of the game. We did not repeat manual physical input checks for this candidate.

## Extended Lab in 1.3 RC1

The Windows x64 wheel is `pawnwire-1.3.0rc1-py3-none-any.whl`. Its SHA-256 is `c765763bbe32ae74d57658b5871aa2cfadec5ccc0615bdbfcfaef8a09c453e9d`.

On UE 5.7.4, 5.8.4 and 5.9.0 we exercised the Workshop setup with Both and Bridge Only. Checks covered starting facts, partial creation, removal, interrupted input and real editor shutdown. On shutdown the key was released and actor cleanup remained unconfirmed. We tested the gameplay paths before the version bump. After fixing header dependencies, a provider compiled without a shared precompiled header on all three minors.

On UE 5.9.0 we also tested a separate game's map in a disposable host. The same forward input stopped at a temporary wall and passed when the wall was moved aside. A wrong starting state prevented creation and input. The test used a custom editor module and project facts. It did not target the new actor by handle.

With the release wheel on all three patches, `doctor` reported 1.3.0-rc.1 for both the CLI and plugin, and the installed CLI read a schema 1 clip. The UE 5.9.0 rehearsal covered a C++ update from 1.2 RC1, rollback after a deliberately broken build, Blueprint installation, module changes, Reader, removal and Shipping exclusion. We checked a packaged C++ game with a 20-second launch and separately built Shipping with the example adapters.

**UE 5.7.4 timed exit.** In an unattended, offscreen Third Person editor, letting `-seconds=45` expire during Play caused an access violation on shutdown. We reproduced it in the same template without PawnWire. Stop Play before the editor timer expires.

## Pawn and input checks in 1.2 RC1

On 30 December 2026 we tested the Windows x64 candidate `pawnwire-1.2.0rc1-py3-none-any.whl`. Its SHA-256 is `46c49d362ce4993964b48c1f62e100f9d9a5d41b6ff68adf4fad7eb901567ed8`. Fresh checkouts with Git line ending conversion enabled and disabled produced identical wheels.

- **UE 5.7.4, 5.8.4 and 5.9.0.** Live tests covered possession changes, vehicle movement, the MoverExamples character, simultaneous inputs and release after interruption. The vehicle and simulated gamepad checks detected planted faults. We did not test physical controllers or hot-plug behavior.
- **Installation.** Fresh installs, `doctor`, clip reading and removal passed on all three patches. The 1.1 RC1 Reader refused a schema 2 clip. The updated Reader read both schemas.
- **UE 5.9.0 only.** The release rehearsal included updating from 1.1 RC1, rollback and Shipping exclusion.

Sources include the pawn input validation record and the 1.2 RC1 release closeout.

## Engine compatibility in 1.1 RC1

On 29 December 2026 we prepared `1.1.0-rc.1` for Windows x64. The local wheel is `pawnwire-1.1.0rc1-py3-none-any.whl`, SHA-256 `c390a9250912558788c4a01bde1eb005cb11b6fe6689414be99aaf58d4a8b265`. We used Windows 11, MSVC 14.50.35732 and Windows SDK 10.0.26100.0.

| Unreal Editor | Changelist | Editor BuildId |
|---|---:|---:|
| 5.7.4 | 51494982 | 47537391 |
| 5.8.4 | 58902052 | 55116800 |
| 5.9.0 | 61469031 | 61469031 |

**Checks on the RC1 wheel.** The offline suite passed 773 tests in 51 modules with zero skips. On each patch above, a fresh Blueprint project selected the registered editor, built Both and reported matching CLI and plugin versions through `doctor`. The first three read-only queries timed out during startup on each of 5.8 and 5.9. Each process then answered successfully. In separate projects, Reader updated from a private development build to RC1 and read the same schema-1 fixture before and after the update. Both profiles uninstalled with the fixture intact. This update check covered Reader only.

**Development evidence carried into RC1.** The compatibility builds exercised C++ and Blueprint installation, updates, rollback, removal, editor input, multiplayer, recording and Shipping exclusion. In each editor the owner pressed F9, shared the clip with keys and diagnostics excluded, then withdrew access. The installed CLI refused the withdrawn clip even after the editor closed. In a clean Windows Sandbox without Unreal, Reader opened the authorized copies from all three producers and refused each copy once its sharing file was removed. These checks used the development wheels. Compared with the final three-engine development wheel (SHA-256 prefix `d40dff4efb06`), the RC1 payload differs only in the descriptor, the agent guide and line endings. The UE 5.8 and 5.9 attended sessions and offline Reader checks used the earlier two-engine build (`5b8338c0f607`).

**UE 5.7 Combat example.** Five ordinary runs of the bundled fixed-position case timed out. Six diagnostic runs with extra reads produced one pass and five timeouts. In the pass, the adapter reported one point of damage between readings of 5 and 4 HP. Extra sampling can affect timing. The successful run does not establish repeatability. The [relative Lab example](../examples/README.md#reproduce-one-hit-with-lab-mode) passed separately. A completed tap alone cannot establish a hit.

For a local check, follow the [install and update instructions](install.md#choosing-an-engine) with a fresh project for each patch. Run `./Plugins/PawnWire/CLI/pw doctor` after enabling live access and confirm the CLI and plugin both report `1.1.0-rc.1` with protocol 1. Rebuild for each editor. See [limits](limits.md#your-project) for startup and viewport restrictions.

## Summary

The following development results are historical. Later dated runs supersede them where the tested code or conditions changed.

Read every result with these limits:

- **One development machine,** with Windows 11 and the UE 5.9.0 Editor, changelist 61469031, Win64. Most projects were disposable test projects built from Epic's templates.
- **Development builds.** No release candidate is covered. Repeat the acceptance checks against it.
- **Scripted unless a line says an agent ran.** Many results are one run each.
- **`INCONCLUSIVE`** means a run could not establish its result. It is neither a pass nor a failure of the game.
- **Fixed faults.** Test scripts, fixtures and builds also failed during development. The private records include the full history. Later release checks below include failures and repeats.

**Well tested:** repeated, or checked against planted faults.

- Eight multiplayer state faults, planted on purpose, were each explained beside the same setup without the fault: 37 of 37 ([multiplayer](#multiplayer)).
- A healthy two-client case repeated 80 times gave 840 of 840 checks `PASS`. This shows no false alarms there, not that faults are caught.
- Each of the four genre examples passed with the game right and failed with a planted fault. The fault runs are two each, and three of them came before the last code changes ([adapters](#project-adapters)).
- Repeated recording: 20 sessions and a 30-minute run gave 90 clips which passed inventory and checksum checks with zero reported drops, on the code of 22 December ([recording](#recording-privacy-and-cost)).

**Shaky:**

- **Four clients in one editor:** of six runs two passed, three were `INCONCLUSIVE` and one failed.
- **Iris** is a preview. On Lyra, `respawn` fails and a new pawn begins to move late.
- **Timing.** A slow frame can leave a run without a verdict, and a case can itself depend on timing: the car example was unstable three times before its final form.
- **Whole-frame cost:** one measured average for Lite history. Other trials were inconclusive.
- **Visual evidence:** several wrong or misleading receipts were found and fixed.

**Never tested:**

- A release candidate, packaged gameplay, or packaging on the final code.
- Another computer, engine version or GPU.
- Multiplayer in a real game other than Lyra.
- A Mover project, or a project without Enhanced Input.
- An adapter written by a person other than PawnWire's authors.
- The whole-frame cost of adapters.

## Single-player driving and verdicts

Records: stage-1.md, verification.md, stage-2b.md, motion.md. Win64, UE 5.9.0. They give no dates.

- **An early build, version 0.2:** a fresh Third Person Blueprint project and a copy of an existing third-person game passed with driving enabled, driving disabled and standalone game mode. Jump rise was 128 and 120 cm. The input observer was tested with synthetic key events, not a physical keyboard.
- **Verdict rules,** when they were introduced: 203 offline tests passed, and the Generic, multiplayer and lifecycle Play suites passed on a test host without rendering (NullRHI). The seeded faults produced no false passes, and no stale or duplicate input, stuck key or cross-seat action was observed.
- **Aimed traversal,** NullRHI at 60 fps, Full history, on WireTest (the Third Person test project) and a copy of a private test game, two worlds each, one run per row: air jumps rose 128 and 479 cm, the final aim error was 1.06 to 1.30 degrees, and on the copy a practice target moved after the attack. One run from another spawn ended `no_progress` at 622 cm with a mesh in the way. These short runs give no reliability or whole-frame claim. Movement along several NavMesh corners was not verified.
- **Clicking UI,** rendered offscreen, the same two hosts: a first version reported a click as handled without pressing the button. It was fixed and two button callbacks then fired.
- **Moving targets,** WireTest fixture, one world with history off and one with Full: a spawn and destruction in one tick were captured, a child moving 3000 cm at 20000 cm/s was measured, and a reversing target stayed within 2 degrees for 74% of 90 samples per world. A straight lead shot passed within 45 cm in 20 of 20 attempts, aiming at the current point in 0 of 20. This is geometry in a controlled fixture; no hit was confirmed.
- **Agents starting with no knowledge of the project:** three runs of an open-ended sculpting task on a private game, build of 21 December 2026, were all `PARTIAL`. (cold-run-improvements.md)

## Play without a Character, state, errors, menus and Play control

Record: coverage-validation.md. 23 and 24 December 2026, template levels and test fixtures, revisions `0273171`, `b101273`, `4f8f9c9`, `2acfc3b`, `4affa9b` and `97096cf`, most with uncommitted changes.

- **A shared test editor** replaced eleven editor starts with one. `rendered` and `discovery_live` failed then: one was a code bug and one a test bug, and both passed in the next run.
- **Without a walking Character:** a custom pawn, a physics-moved pawn, Epic's car and no pawn worked or were refused by name. A Mover project was not tested, nor a real title menu, a spectator or a project without Enhanced Input.
- **State paths:** reading, waiting and checking passed, with no getter called. 16 paths on every tick for 10 s cost p95 0.028 ms against a 0.05 ms limit. Earlier builds failed that limit and the limit was not changed.
- **On Epic's combat level,** which nobody had prepared, an enemy's health was seen to fall on the first attack. The test teleported to start the fight and knew the class names from earlier looking around.
- **A crash, fixed:** compiling a Blueprint during a plan crashed the editor. Compiling a user-defined struct then was not tried.
- **Errors:** an unrelated error keeps a result `INCONCLUSIVE`, an allowed one passes. Only drive paths are shortened, so a network path or a person's name in a message is kept. A real fatal error was not run, what happens when the error lock is busy stays unverified, and the cost of listening for errors was not measured.
- **A project's own automation test can hide an expected error** from PawnWire. In one run that let a result pass which should have been blocked.
- **Menus:** real UMG fixture menus passed, with typed text in no receipt or recent file. No real project's menu, 3D world widget, other window or native Canvas was tested. PawnWire's in-memory history was not searched for the typed text.
- **Starting Play and granting access:** passed in an attended editor. Not run: a real startup failure, a minimized editor, a single-player Play mode other than the active level viewport, live runs of two menu replies, `unsettled` and `hover_changed`, the live-access notification, or a person using its Off and Read only entries.
- **Against stock MCP:** scripted probes on one level, not benchmarks and not quotable. Stock was cheaper or PawnWire incomplete on several questions. After fixes, stock stayed cheaper for the three waits, the moment an effect starts and four moments as separate pictures. A first search for matching values looped forever and stopped the editor from answering; it was fixed.
- **Large searches:** two limits that cut searches short were removed. A search that runs out of time was never produced live; only an offline test covers its reply. Most other live tests were not repeated after that change.

## Visual observations

Record: art-validation.md. 23 December 2026, WireTest and a private test game, revisions `42e8e20`, `ce352f2` and `e1b6139`, most with uncommitted changes.

- **Before fixes, receipts gave wrong or misleading evidence:** stale effect state, an interruption credited to the wrong cast, an effect's natural end not reported, `pose-compare` calling unrelated takes comparable, and `sheet-compare` hiding a late shot.
- **Timeline and effect search** were checked against the test host's event log. One claim was wrong and fixed: after quick repeat casts no montage ending could be credited. Two plays ending in one frame were never produced.
- **Waits** `await fx` and `await montage` passed.
- **Failed check:** `--crop auto` cuts off part of an effect. It is kept by decision, to be used with `--context`.
- **Spawned effects** could not be timed on their first cast. That was fixed later and not retried in the private game where it was found.
- **Faults** (stale handles, cancel, disconnect, private input, capture denied, `-nullrhi`, no Niagara) ended cleanly. Under `-nullrhi` effects never activate, so a healthy effect looks as if it never fired. The plugin ran without Niagara; compiling it that way was not tried.
- **Cost:** `--art` added 0.02 ms p95 over the same cast; one screenshot costs one long frame, median 73 ms. A later run showed 0.29 ms more with `--art`, while idle alone varied by 2.6 ms. Repeated as 16 alternating pairs, the median difference was −0.02 ms at p95.
- **One launch failed** with a GPU device hang before Play. Seven later launches did not repeat it, and the cause is unknown.
- **New and moving meshes,** 25 December 2026: the `mesh_live` test passed. It reports a mesh which appears during a plan and follows the centre of a mesh's bounds ([the test](../tests/mesh_live.py)). With a fault planted for each in a test copy of the plugin, each half failed on its own fault, one run. The test reads neither from a saved clip and does not follow the new mesh's motion. (examples-validation.md)
- **Not tested:** packaged builds, multiplayer, another GPU, a memory trend over a long session, an effect that starts and ends inside one tick. Stock MCP's animation inspection tools were read from their declarations only and its property toolset was never compared; surface rows were compared with stock Python reads. (art-validation.md, artistic-discovery.md) Since the tests on a private game were removed from the project, the 200-character cap of `inspect` values and a changed property shown by `observe --trial` have no live test. (export-findings.md)

## Multiplayer

Record: multiplayer-validation.md. 24 and 25 December 2026, one editor process, Win64, code up to `ce0dd61`. What is supported and its limits are in [limits](limits.md#multiplayer).

### What passed

- **Eight planted state faults** were each explained beside the same setup without the fault, on listen and dedicated servers, with Unreal's Push Model replication off and on: 37 of 37. The final runs of the live test which reads state across machines were 54 of 54, and 25 of 25 for its Iris part.
- **80 repeat runs on the final code:** 840 of 840 checks `PASS`, listen and dedicated, with and without 80 ms added. The healthy case only, so this shows no false alarms here, not that faults are caught. One listen run had a 130.9 ms gap.
- **Lyra, older replication system:** `join`, `damage`, `death`, `respawn` and `rejoin` passed 3 of 3, `move` 2 of 3, its miss `INCONCLUSIVE`. In the one run of the final test, which waits for the game to accept movement, all six steps passed.
- **Lyra, Iris:** after `move` waits until Lyra accepts movement, `join`, `move`, `damage`, `death` and `rejoin` passed 3 of 3. `respawn` fails with all checks passed, because of Lyra's own script error.
- **One agent which was not told the planted bug** found it from PawnWire's output: one chat, a result and never a rate. Unreal's own log names the same dropped call, so it does not show PawnWire was needed. No stock run was made.
- **Physical F9 with two players** saved one clip with both players. That the game did not get the key was not measured.
- **Synthetic F9 recording,** NullRHI, two clients and a dedicated server: the clip held 30 seconds, 3,028 pawn samples and no reported drops, with an estimated 2.2 MiB and 0.086 ms p95 (0.623 ms peak) in the recorder's own instrumented callbacks. That is not a whole-frame cost. In a duel with 80 ms outbound lag on one client, the server's decision was seen at 101.7 ms and the other client's event at 120.5 ms. (multiplayer.md, earlier version)
- **Rendered input,** offscreen with Keys on: a held key lasted 901 ms on a dedicated and 916 ms on a listen server, with exactly one press and one release on each controller. (multiplayer.md, earlier version)

### Failures, misses and what stayed open

- **The first 80 repeat runs had 7 `FAIL` runs.** The case was the cause: after the first run's respawn the second player stood 70 cm straight behind the first, and even runs walked the two into each other. The case was changed, with no check or limit. The 840 of 840 above is a later run of the changed case.
- **Four clients are not reliable:** of six runs two passed, three were `INCONCLUSIVE` and one failed. One later single run passed. A frame of five worlds in one editor takes about as long as the 60 ms limit on this machine. The limit was not raised. Repeating the case in one match, the second run fails the walk; standing players in the way are the likely cause, but positions were not read.
- **`peers_live` was `INCONCLUSIVE` once:** a 77 ms gap between samples where the case allows 60. It passed unchanged on the next run. The cause of the hitch was not looked for.
- **Iris is a preview.** On Lyra a new pawn began to move late. Whether Lyra or PawnWire causes that was not proved. A dropped server call cannot be listed.
- **Lyra on Iris, before the test waited:** `move` passed 0 of 3. PawnWire's verdict was `PASS` every time, and the test's own rule, 200 cm walked in the first second of held input, failed. Whether that rule notices every early stop of a walk is not known.
- **Lyra crashed once** in an engine assertion as a client left. No PawnWire frame was on the stack; whether PawnWire plays a part was not tested.
- **Timing misses** gave no verdict in several earlier Lyra runs, as `INCONCLUSIVE` or a timeout; `move` passed once in five in one block. Slow frames and two weaknesses in PawnWire turned them into no verdict; both were fixed. The runs stay recorded as misses.
- **False passes, found and fixed:** an `agree` check with `"pawn": "respawned"` passed although client and server differed. An independent review then found further ways to pass or blame wrongly; those that mattered were fixed, and the accepted limits are in the guide. (also multiplayer-review.md, multiplayer-fixes.md)
- **Other faults the live tests found, fixed:** a wrong result from a wait, two checks on the same value wrongly sharing their readings, and a case holding only a wait being refused.
- **Never produced live:** `trace_too_large`, `joining`, `split_screen`, `too_many_players`, `pawn_not_replicated`, `remote_client`. Also not tried: `--peer` handles across a respawn and `already_true` on a wait whose series was cut.
- **No live test since the private-game tests were removed:** the text of `rec status --multiplayer`, and in multiplayer clips the server positions, aim rows and a per-player value changing. (export-findings.md)
- **The first rendered offscreen trial failed to show convergence:** 67 to 145 ms frame gaps, an inconclusive result, and the three-player runs timed out. With a reduced preset (480×270 windows, 40% screen percentage) all four configurations passed under the same timing limits. (multiplayer.md, earlier version)
- **A private test game** once showed the remote character about 31 m below its authoritative position. The cause was never found. (profile-validation.md, multiplayer-execution.md)

## Recording, privacy and cost

Record: profile-validation.md. UE 5.9 test hosts, 22 December 2026 unless stated, working trees based on `7d4b1f1`.

- **Recording cost:** Lite history added 0.079 ms to the average game thread frame (95% range 0.014 to 0.143), with memory peaks of 2.6 MiB tagged and 22.3 MiB admission. One run, two clients on a dedicated server, 30 fps cap. An average, never a percentile; not another game, not Full history. 24 December 2026, code `0048f88`. (multiplayer-validation.md)
- **Earlier cost trials were inconclusive:** two identical runs with recording off differed by more than 0.2 ms at p95, so no whole-frame p95 claim is made. One rendered comparison was also discarded for diverging paths. In a listen-server comparison of recording off, Lite and Full, one run each, no run held 30 Hz, Full had two frames of 128.33 and 121.04 ms, and the differences could not be attributed to recording.
- **Saving once stalled Play** about 1.1 s in recording mode. Fixed; the repeated runs had no suspended ticks.
- **Pawns which are not walking Characters** (a car, a camera pawn): in single player their adapter evidence was not recorded before 25 December. Trials on the old code failed with 0 reports and 0 facts. Fixed, the trial passed on `Both` with the Third Person and car levels and on `Recorder` Only with the Third Person and strategy levels; a 4 s drive then gave 9 `car.telemetry` rows and 0 drops, read with Unreal closed, where the same drive before gave none. Three discarded trials ended without a result (a compile error in the fixture, and a link error from stale objects); two more were failed only by a checker which did not expect a second adapter, and passed on the same data once it was corrected. Movement, animation, effects and action values of such a pawn are still not recorded. (examples-validation.md)
- **Stress,** before the Recorder change above: 20 sessions in one editor and a 30-minute run; all 90 stress clips passed inventory and checksum checks with zero reported drops. Extreme spawn and log floods and an independent allocation peak were not tested.
- **Writer:** quota, pressure and interruption checks passed. The pressure test lost 20 actor rows and one object snapshot, and the clip reported them. No drive was filled. The writer test passed again on 24 December without its pressure phase, from a temporary copy which needed PowerShell 7. (coverage-validation.md)
- **Reading a clip:** `clip read` and the other paged `clip` commands refused their own second page when a global option such as `--pid` was given. Fixed in `ae25375`, with tests which failed first. (multiplayer-validation.md)
- **Privacy:** synthetic F9 was refused under password, plain text and console focus, and withdrawal worked. A physical keyboard was confirmed later for the save shortcut only; exhaustive focus checks remain open.
- **Permissions:** direct requests on `Bridge` and `Both` hosts were refused without their launch flags.
- **Attended checks** with a physical F9 passed on a `Recorder` Only build. The review was guided, with the planned steps known to the reader, and no separate blind review was made.
- **Physical tests on a private game** left gaps: missing ticks in one Full clip with the cause unconfirmed, and the physical sender of grouped saves unknown.
- **One attended clip lost** 64 contacts, one snapshot and one aim observation. The cause was fixed, and a later attended clip had no such losses.
- **Every-tick capture** kept consecutive ticks for a synthetic report on short test-host runs, with zero drops. Whole-frame cost was not established.

## Build profiles, packaging and removal

Record: profile-validation.md. UE 5.9 development builds, up to 22 December 2026.

- **`Recorder`, `Bridge` and `Both`** loaded only their own modules, on test and installed projects. A deliberately incomplete install logged a missing feature and opened no session.
- **Distribution rehearsal:** the three profiles built, replaced a previous single-module build and were removed with project files and a seeded clip kept. On templates only, which does not establish first use on an independent game.
- **Shipping:** default Shipping receipts listed the plugin descriptors. With explicit Editor-only references, all three profiles excluded PawnWire from the receipt and the staged files. Packaged gameplay was not exercised.
- **Not repeated on the final code:** the candidate archives, upgrade and uninstall on them, and packaging. (also export-findings.md)
- **Install paths and disk,** 25 December 2026, records: the install chats' logs. A source build left 3.2 GB in a new Blueprint project, as `cli/installer.py` notes. In a Cyrillic folder the compiler stopped with `C1083`, for a C++ project without PawnWire and for a Blueprint install, which was taken back. With `[1]` in the project's path, a dry run, a reader-only install and uninstall passed and the installed command ran. With `[1]` in a checkout's path, a dry run failed while staging. No build was run in a path with brackets.

## Project adapters

Records: maintenance-validation.md, examples-validation.md, and adapters.md as an earlier version.

**Genre examples,** 25 December 2026, each on a project built from the engine's templates:

| Example | Game right | Planted fault | With the fault |
|---|---|---|---|
| car | 16 of 16 `PASS` | Use Automatic Gears off | 2 of 2 `FAIL` |
| minimal | 2 of 2, and 4 of 4 earlier | Jump Z Velocity 0, Custom Time Dilation 0.5 | 2 of 2 `FAIL`, on earlier code |
| combat | 2 of 2, and 4 of 4 earlier | Melee Damage 2 | 2 of 2 `FAIL`, before the module type changed |
| strategy | 2 of 2, and 4 of 4 earlier | Double click needs 3 taps | 2 of 2 `FAIL`, on earlier code |

- The faults were set on the project's copy of an asset and restored; afterwards every `Content` file equalled the engine's. Without the adapters the project started with the same two error lines as with them, both the engine's, and reading `car.drivetrain` answered `missing_or_duplicate_adapter`.
- **The car case was unstable three times:** a gear read at the moment of a shift is 0; in 1 of 12 runs the wheels did not leave the ground at the ramp; and in about 1 of 20 runs the road lifted the car and it did not shift at all. The final case reverses first and shifts before that spot.
- **A fresh agent wrote** the first version of the combat adapter from the question, the adapter skill and the plugin's and engine's source: 99 lines, built in 27 s. Its case was refused twice, then `INCONCLUSIVE` from two errors the level logs, then passed 6 of 6 checks in four later runs with those errors allowed. It did not record a clip, build on a clean host, restart the editor or run without the adapter. The module type was changed afterwards.
- **A second fresh agent repaired** the car adapter after a field had been renamed on purpose, with the maintain skill. It restored the name, and the reviewed baseline was unchanged. The case then passed 10 of 12 runs; the failures were the instability above, fixed afterwards. The agent also found gaps: `adapter impact --changed` returned nothing, `adapter verify` answered `ok` on the broken adapter, and it could not read the report live.

**Other checks:**

- **Maintenance workflow,** undated in the record: the Python suite (108 tests) passed, and a separate exercise picked the expected skill workflow for six prompts. Whether an agent picks up a skill by itself depends on its configuration.
- **Drift checks, live on 25 December 2026, code `304975c`:** a real baseline matched, a planted report change was found as `adapter_drift`, and multiplayer answered `"reports": "not_covered"`. One run each, on public examples. A review had found that a failed `describe` answered `ok` and wrote a baseline without reports; that was fixed first.
- **One test run failed:** `tests.warm adapters` could not supply a second world. `Test-PIE.ps1 -Adapters` passed in both worlds.
- **Adapter suite, single-player,** undated in the record: two Play worlds on a UE 5.9 Third Person Blueprint host with NullRHI. Each resolved the JSON action, read the pawn fact, refused invalid query and wait signatures, told two same-tick decisions apart and timed out on a new wait. Both clips held the query and both decision rows. After the companion and JSON files were removed, the drive-enabled suite passed again. The decisions came from a synthetic fixture. (adapters.md)
- **Direct game-thread time of one example query,** same host, 50 calls per row: medians 0.027 to 0.040 ms, 95th percentiles 0.044 to 0.061 ms, maximum 0.114 ms, with recording off and in Lite. It excludes transport and all other frame work. (adapters.md)
- **Not tested:** a real game decision with overlapping activations, pooled reuse, state baseline recovery, adapter-specific disconnect, live reinstancing, a human author who did not write PawnWire, and automatic detection of a changed meaning. Memory and burst loss were not measured against a clean baseline. Whole-frame cost of adapters was not certified. The replies `requires_single_player`, `requires_one_local_player` and `no_viewport` from `describe` were never produced, nor was `probe_unavailable` for a fraction where a whole number is needed. Reading a state path in another letter case was checked on default values only. (also adapter-authoring-improvements.md, as an earlier version, and export-findings.md)

## Versions and mismatches

25 December 2026, UE 5.9.0, Win64, MSVC 14.50.35732, on test projects built from Epic's templates. Live runs on `596e836`, once each unless a line says otherwise. Pass rule, fixed before the runs: every kind of mismatch gives its own answer and no input reaches the game, and a matching pair works.

| Situation | Answer | How |
|---|---|---|
| Older command line, new plugin | `version_mismatch`, no input in the game's log. A real press beside it arrived | Live, twice |
| New command line, older installed plugin | `version_mismatch`, the pawn did not move. A control press moved it | Live |
| Different protocol numbers, seen from either side | `version_mismatch` | Live, with a planted number |
| Only the Recorder installed | `recorder_only` | Live install |
| Plugin or project build files missing, or an install stopped halfway | `plugin_not_built`, `install_incomplete`. `no_session` again after restoring | Real install, editor closed |
| A clip of an unknown format | `clip_format`, naming both formats | Planted clip |
| An adapter built with another header number, beside a current one, for one player and in a two-player listen match | The editor stayed open, the current adapter loaded, and the other was named in the log, `describe`, `adapters` and `doctor`. It worked after a rebuild | Live |
| A pawn with direct key bindings and no Enhanced Input | `key` and `mouse` worked. `do`, `jump` and `traverse` answered `no_input_actions` | Live, one test pawn |

- **Copy command:** the installed and the checkout form both ran in PowerShell 5.1. The button itself was not pressed.
- **Deleted build files,** 25 December 2026, wheel from `3e870a5`, on copies of two installed projects, record: the install chats' logs. With both `Binaries` of a C++ project deleted, `doctor` answered `plugin_not_built`; Unreal asked to rebuild, and in that start `doctor` answered `restart_needed` with PawnWire not loaded; the next start loaded it. With only a Blueprint project's own `Binaries` deleted, it started without PawnWire and without a question, `doctor` answered `plugin_not_built`, and the installed `update` repaired it. A first try started the editor unattended, so Unreal quit instead of asking.
- **Failed first:** four live suites failed on their first run, because the tests did not send a protocol number, did not know the new `install` command, expected an answer that the command line now gives earlier, or reused a file name. The tests were corrected, and all passed.
- **Fixed after the live runs, in `fcc6c47`, and tested offline only:** an installed command line could have driven another project's open game; a working install without an optional entry was called `plugin_not_built`; and a packaged game's build receipt hid a missing editor one. The new receipt rule follows Unreal's plugin manager and reads both real installs as healthy. 479 offline tests passed, 1 skipped.
- **Not tested:** `Recorder` and `Bridge` permission modes on this code, a real project without Enhanced Input, and packaged games.

## Builds, file hashes and reproduction

### Comparisons with stock MCP

Record: art-validation.md. Comparisons 1–6 and the two blind chats ran on 23 December 2026, on a `Bridge` Only WireTest host.

| Run | Code | Result |
|---|---|---|
| First scripted run | `ce352f2` | Four rows cheaper, two material rows ties, no loss |
| Second run, after three changes made on seeing the first | `ce352f2` | All six cheaper. Not an independent confirmation |
| Historical rerun, superseded by the [rematch](#scripted-rematch-on-27-december-2026) | `e1b6139` plus uncommitted work | The same six verdicts. The two-command screenshot route still ties stock at 512 px |
| Two blind chats, one per route | `ce352f2`, as the second run | No confidently wrong claim. The stock chat's third answer was scored unresolved. One chat per route supports no percentage |

Harness failures came first: the first full run of the first scripted run measured nothing and the second failed three checks. The fixes changed no command or threshold, apart from a 0.2 s wait before one stock read.

SHA-256:

| File | Published rerun | Second run, also the blind chats |
|---|---|---|
| `UnrealEditor-PawnWire.dll` | `57eaab58d4800cd26dabd2c087fbb6de6d499e5cb093adfa504c758304d3ef05` | `842B840C754BF0523410E484AF7CD23A7A947A65631A931252E2BF5DC68EC693` |
| `UnrealEditor-PawnWireBridge.dll` | `3fdc1b08a9b704720024823fb579fbedb1ec8cc116caf2e2db8c406f29649223` | `142D9DBC74B4B3715906A061F5E0FD336B2AFE345B7FC05F95B0E2B0CC934F18` |
| `cli/pw.py` | `c205b5cc9a5e5644d484ba9ae4ff91817fd310d8d0f06040c073824f38cc3285` | not listed |
| `cli/sheet.py` | `c954f59ff00f6baa623ab93c683d650e5c26c1b808d3c4bd9cce733512068516` | not listed |
| `art.md` | `1136a6aa71b8d725e7f6257d7c2aeb0226f20db9920762467adb71b4a9488c9b` | not listed |
| `tests/art_compare.py` | `3d1f4be4327fc594d7431f12ad9e3daa350bb170a027029d7d28644aef35f59c` | the same |

On 25 December 2026 `tests/art_compare.py` was still the same, compared with Unix line endings (LF). The other three change before the release, so a rerun measures later code.

### General benchmarks and agent runs

Record: multiplayer-validation.md. Benchmarks 7–11 and the agent run on a door.

| Entry | Date | Code | Project |
|---|---|---|---|
| 7, recording cost | 24 December 2026 | `0048f88` | New `Recorder` Only test host |
| 8, repeat runs | 24 to 25 December 2026 | Python `ae25375`, C++ as in `f78b163` | `Both` test host |
| 9, Lyra | 24 December 2026 | first test `20dad5f`, final test `cafbc5f` | Lyra, `Both` |
| 10, 11 and the agent run | 24 December 2026 | `0048f88` | New `Both` project for the blind test |

Between these commits and `ce0dd61` the plug-in did not change, and in `cli/` only `clips.py` did, which matters only for reading the clip in entry 11. First 16 digits of the SHA-256, files as checked out at `ce0dd61` with Windows line endings:

```
bdb068d89fa93d55  cli/pw.py
09c10d34badcc2cb  cli/peers.py
4c64c2f5422fe8ad  cli/clips.py
d48c966a73f6f09d  tests/recorder_blocks.py
bbfddf4732187fce  tests/native/Recorder/BlockTrial.inl
a1b2b6680eb9ae66  tests/repeat_live.py
bc6d7921a1e3f1e1  tests/lyra_live.py
e068cae7cde01eb0  PawnWire/Source/PawnWireBridge/Private/WirePeers.cpp
3c735fbb22ba737f  PawnWire/Source/PawnWireBridge/Private/WirePeerState.cpp
01b1675b748210e8  PawnWire/Source/PawnWireRecorder/Private/WireRecorder.cpp
fa2087a27941b997  PawnWire/Source/PawnWireRecorder/Private/WireClip.cpp
```

On 25 December 2026 seven of these files were still the same. `recorder_blocks.py` and `BlockTrial.inl` differ by a path in a comment, `clips.py` now explains why a clip has no movement, and `WireRecorder.cpp` gained the recording of pawns which are not walking Characters. To compare one:

```powershell
(Get-FileHash -Algorithm SHA256 cli/pw.py).Hash.Substring(0, 16)
```

## Scripted rematch on 27 December 2026

Windows 11, UE 5.9.0 CL 61469031, WireTest, product `604f1ba`, guides `33bf92a`. Follow [reproduction](#reproducing-the-comparisons) with `-Profile Both` and `-TimeoutSeconds 2400`. Use a new output directory for each fresh editor. Both routes used the same Play and build within each run. The first launch took 32.3 s and the second 29.9 s. No cold-start latency is attributed to a method.

The initial offline controls reproduced an exception parsing a hint as JSON, a timeout scored wrong and an empty stock set scored as a win. All three passed after repair. Two more tests check that the saved script compiles and that `--open` and ordinary Windows filenames deliver a sheet. The documentation and original three controls passed 18 tests together.

**Pass rules fixed before Play.** Read both montage and activation times within 34 ms of the host log, measure a 27 cm offset within 2 cm, identify scale 2 and show the effect, identify the changed Base Texture and its new value, show no change to the three watched parameters in the control, and name both CastBurst owners. Video alone was unjudged. The automatically scored facts do not establish visible content. Each corrected image was inspected separately.

**Counting.** First measured attempt / repeat in an initialized session. Each method sees the same staged fault reset. Times cover the attempt including waits and scoring, excluding the fixture reset. They are observations, not a general speed comparison. Count the full CLI command or stock tool arguments, visible reply bytes including hints, and image tokens. Divide text bytes by 3.5, add image tokens and round once. Recalculating all 96 totals from the JSON matched. Source setup is separate. The stock helper reuses the same operations, with the corrected ownership query returning just the matching names.

**Results27** was the initial harness under development. Its four PawnWire image attempts could not find a sheet path because the CLI requires `--open`. The stock scale is recorded without a visual verdict. The 3,597-byte saved module's import was unmetered. No claims use this run.

**Final27** reran both routes with harness `7904b9d`. All ten images show the bright disc and particles. The 303×356 PawnWire crop was chosen in advance. Stock sent the full view. The two-command route ties the saved 512-pixel method under the 30% rule. The saved script costs 3,533 bytes once and its import 300 request and 20 reply bytes. The separate tool discovery totals were 3,947 estimated tokens for PawnWire and 24,984 for stock MCP. Different clients may load less. The saved stock invocations cost fewer tokens on five questions. The earlier six-question savings claim is withdrawn.

First 16 SHA-256 digits for the three editor DLLs (core, Bridge, Recorder) were `5d58491e22292bf0`, `a4e5f77599e87edb`, `e0f3c8cd8d0c9b34`. Harness Git blob `6be7b8fd6b094411edeb6a4e71705b514133ede5`. SHA-256 prefixes for pw.py, sheet.py, art_recheck_live.py, art_bench_score.py, TestHost.cpp, SKILL.md and art.md respectively were `c858ba70571d3e29`, `006ae84e2bfb9568`, `8eb43d912c8a1214`, `d27b3c3e63fbbe59`, `218df45ab3ca992e`, `f55de16a260c3169`, `a59f43c97efc17a8`.


**Results27**. SHA-256 prefixes for the JSON `8ba4a950fb8e53a8`, replies `38de1e78c5aae9bf` and saved script `ab24f7a608ac005a`.

| Fault | Route and method | Estimated tokens | Elapsed ms | Evidence |
|---|---|---:|---:|---|
| interrupted | pawnwire plan | 151 / 151 | 1151.37 / 1182.22 | yes / yes |
| interrupted | stock video | 3356 / 3356 | 1717.35 / 1761.63 | unjudged / unjudged |
| interrupted | stock python_sampler | 375 / 375 | 1017.65 / 1020.41 | yes / yes |
| interrupted | stock saved | 89 / 96 | 1020.05 / 1020.68 | yes / yes |
| wrong_socket | pawnwire plan | 134 / 134 | 1203.99 / 1146.02 | yes / yes |
| wrong_socket | stock press_then_read | 314 / 314 | 849.48 / 846.96 | yes / yes |
| wrong_socket | stock one_script | 267 / 262 | 692.15 / 688.33 | yes / yes |
| wrong_socket | stock saved | 104 / 104 | 698.49 / 683.96 | yes / yes |
| visual_obscure | pawnwire one_command | 201 / 201 | 690.69 / 744.46 | error / error |
| visual_obscure | pawnwire two_commands | 333 / 333 | 1881.19 / 1902.92 | error / error |
| visual_obscure | stock read_and_capture_768 | 944 / 944 | 327.12 / 328.55 | scale only / scale only |
| visual_obscure | stock read_and_capture_512 | 714 / 714 | 302.24 / 302.61 | scale only / scale only |
| visual_obscure | stock saved_512 | 623 / 623 | 292.31 / 306.45 | scale only / scale only |
| texture_swap | pawnwire plan | 205 / 205 | 593.5 / 599.25 | yes / yes |
| texture_swap | stock two_reads | 603 / 603 | 266.53 / 265.75 | yes / yes |
| texture_swap | stock one_script | 359 / 359 | 378.98 / 391.5 | yes / yes |
| texture_swap | stock saved | 124 / 124 | 384.13 / 390.34 | yes / yes |
| unrelated_field_only | pawnwire plan | 181 / 181 | 566.72 / 570.45 | yes / yes |
| unrelated_field_only | stock two_reads | 603 / 603 | 267.4 / 262.39 | yes / yes |
| unrelated_field_only | stock one_script | 349 / 349 | 381.87 / 382.14 | yes / yes |
| unrelated_field_only | stock saved | 114 / 114 | 387.48 / 387.69 | yes / yes |
| ownership | pawnwire plan | 103 / 103 | 336.23 / 312.01 | yes / yes |
| ownership | stock python_list | 195 / 195 | 7.91 / 19.16 | yes / yes |
| ownership | stock saved | 113 / 113 | 17.99 / 17.41 | yes / yes |

**Final27**. SHA-256 prefixes for the JSON `752a4a1472e48185`, replies `1ae18e60adf1d750` and saved script `08d33fe5810d4c28`.

| Fault | Route and method | Estimated tokens | Elapsed ms | Evidence |
|---|---|---:|---:|---|
| interrupted | pawnwire plan | 151 / 151 | 1170.27 / 1163.8 | yes / yes |
| interrupted | stock video | 3356 / 3356 | 1685.26 / 1639.1 | unjudged / unjudged |
| interrupted | stock python_sampler | 375 / 375 | 1029.15 / 1015.54 | yes / yes |
| interrupted | stock saved | 96 / 96 | 1021.9 / 1013.33 | yes / yes |
| wrong_socket | pawnwire plan | 134 / 134 | 1167.67 / 1167.87 | yes / yes |
| wrong_socket | stock press_then_read | 314 / 315 | 851.94 / 847.63 | yes / yes |
| wrong_socket | stock one_script | 262 / 267 | 680.46 / 680.71 | yes / yes |
| wrong_socket | stock saved | 104 / 104 | 679.27 / 682.67 | yes / yes |
| visual_obscure | pawnwire one_command | 432 / 432 | 747.95 / 725.13 | inspected / inspected |
| visual_obscure | pawnwire two_commands | 565 / 565 | 1888.6 / 1938.49 | inspected / inspected |
| visual_obscure | stock read_and_capture_768 | 944 / 944 | 344.96 / 331.58 | inspected / inspected |
| visual_obscure | stock read_and_capture_512 | 714 / 714 | 304.03 / 316.71 | inspected / inspected |
| visual_obscure | stock saved_512 | 623 / 623 | 301.26 / 300.33 | inspected / inspected |
| texture_swap | pawnwire plan | 205 / 205 | 582.7 / 563.84 | yes / yes |
| texture_swap | stock two_reads | 603 / 603 | 264.43 / 265.61 | yes / yes |
| texture_swap | stock one_script | 359 / 359 | 379.89 / 380.15 | yes / yes |
| texture_swap | stock saved | 124 / 124 | 388.36 / 384.9 | yes / yes |
| unrelated_field_only | pawnwire plan | 181 / 181 | 567.16 / 600.85 | yes / yes |
| unrelated_field_only | stock two_reads | 603 / 603 | 264.74 / 252.93 | yes / yes |
| unrelated_field_only | stock one_script | 349 / 349 | 381.57 / 380.37 | yes / yes |
| unrelated_field_only | stock saved | 114 / 114 | 388.91 / 389.51 | yes / yes |
| ownership | pawnwire plan | 103 / 103 | 319.05 / 331.06 | yes / yes |
| ownership | stock python_list | 195 / 195 | 16.48 / 17.11 | yes / yes |
| ownership | stock saved | 78 / 78 | 14.87 / 15.09 | yes / yes |

### Smaller viewport captures

Same frozen build and host, fresh offscreen editor, 27 December. Ran `py -3 -m tests.warm --open --engine ENGINE --project HOST --close art_compare` with a new output folder. The scale had to be reported as 2 and an image had to show the effect. Both routes passed twice. Inspected all twelve images. Even at 128×69 the bright disc is visible across the character. This does not test fine detail or imply that an image alone establishes the scale. SHA-256 prefixes for art_compare.py and resolution.json were `b0de05bfc28302c6` and `a0ddcd36e6e77ceb`.

| Method | Actual pixels | Tokens each time | First / repeat ms |
|---|---|---:|---:|
| PawnWire one command plus sheet | 303×356 | 432 | 852.75 / 713.76 |
| PawnWire two commands plus sheet | 303×356 | 565 | 2042.83 / 1916.73 |
| Stock saved helper | 512×278 | 623 | 302.82 / 299.17 |
| Stock saved helper | 384×208 | 545 | 292.77 / 290.01 |
| Stock saved helper | 256×139 | 483 | 282.79 / 287.32 |
| Stock saved helper | 128×69 | 448 | 280.73 / 281.87 |

The one-command route clears the threshold at 512 pixels only, among these four settings. Against the cheapest working option, both PawnWire routes tie under the 30% rule. None of the original six qualifies.

### Door comparison on 27 December

One two-player listen match per attempt in the same offscreen editor, Windows, UE 5.9.0, same WireTest Both DLLs as above. Copied the staged door Blueprint, its map and external actor into the disposable host. Run `py -3 -m tests.warm --open --engine ENGINE --project HOST --close door_compare` with a fresh output directory. The test requires this separate fixture. SHA-256 prefixes for BP_Door.uasset, Lvl_ThirdPerson.umap and door_compare.py were `46dfb4b0884d5f3e`, `2e1ded47a57f2cb2` and `a78bdbbca7f93495`.

The pass rule required both copies closed after the joined player entered, the dropped server call named and both copies open after the host entered. The initial run (`bb99578d3c21774c`, door.json) completed the harness but stock counted Python callbacks. The joined pawn stopped 399–410 cm away and the host 289–309 cm away. No warning, four inconclusive attempts. PawnWire passed twice at 3,287 and 3,293 estimated tokens. Stock used 503 each with inline Python, 101 each with the saved function. These attempts did not exercise equivalent movement.

After correcting the stock loop to wait for game time to advance, reran both routes in a fresh editor (`6b716d1ca920e4a2`, door.json). Both began closed. The joined pawn approached within 86 cm on all four stock walks. A fresh engine warning before the host walk named the door, missing owning connection and rejected `Server_Open`. Both copies stayed closed. The host approached within 50 cm and both opened. Both PawnWire replies likewise showed the rejected call and the two state transitions. Verified the saved replies separately from the harness exit code.

| Scripted route | Estimated tokens first / repeat | Elapsed ms first / repeat |
|---|---:|---:|
| Two parallel plans and two state comparisons | 3,288 / 3,295 | 9,953.22 / 9,966.86 |
| Stock inline Python | 599 / 599 | 4,673.21 / 4,704.70 |
| Stock saved function | 158 / 158 | 4,690.44 / 4,706.09 |

Same counting method as the rematch. The stock saved function had 1,714 source bytes, 298 request and 20 reply bytes to import. The four-command PawnWire route includes two 2 s comparison windows. Stock read state directly after the walks. The time difference includes that choice. This result does not qualify for a README comparison.

### General results audit

Compared the following paths with `git diff --name-only BASE 604f1ba -- PATHS`. Each group changed. Keep earlier evidence in the [multiplayer record](#multiplayer) and require a new measurement for a current claim.

| Entry | Base | Changed paths |
|---|---|---|
| 7 | `0048f88` | WireRecorder.cpp, WireClip.cpp, recorder_blocks.py and BlockTrial.inl |
| 8 | `ae25375` Python, `f78b163` native | repeat_live.py, match_live.py, peers.py, pw.py and WirePeerState.cpp |
| 9 | `cafbc5f` | lyra_live.py and WirePeers.cpp |
| 10 | `0048f88` | WirePeerState.cpp and the command runner |
| 11 | `0048f88` | WireObservation.cpp, WireRecorder.cpp and clips.py. A physical key press still requires a person |


## A staged cast interruption

27 December 2026, product `604f1ba`, harness `7904b9d`, UE 5.9.0, WireTest with both modules. The terminal illustration uses the first measured command in the corrected run. PID and world token are placeholders. The host recorded the interruption 50 ms after montage start and the effect 183 ms after start. The observed interruption was 66 ms after montage start. Activation was 200 ms after input, or 183 ms after montage start. Differences of 16 ms and 0 ms both met the 34 ms limit.

### PawnWire

```powershell
.\pw.cmd --pid PID --world TOKEN plan --art --delta off "key F; wait .8"
```

```
status=completed inherited_modified=0 first_input={step=1 tick=1230 cmd=key} after_input=0
art owner=BP_ThirdPersonCharacter coverage=complete
  fx CastBurst NS_JumpPad on CharacterMesh0/hand_r active=false scale=X=0.200 Y=0.200 Z=0.200
  0ms input key step 1
  17ms montage_start MM_Pistol_Fire_Montage #1 seq=MM_Pistol_Fire
  83ms montage_interrupted MM_Pistol_Fire_Montage #1 seq=MM_Pistol_Fire
  200ms activated CastBurst #1
```

### Reproducing the comparisons

You need Windows, Unreal Engine 5.9 with a C++ compiler it accepts, and Python 3.10 or newer. From the root of the public repository, build a benchmark host outside it:

```powershell
./tools/New-TestHost.ps1 -EngineRoot '<UE_5.9>' -Destination '<host folder>' -WithMCP
./tools/Build-TestHost.ps1 -EngineRoot '<UE_5.9>' -HostRoot '<host folder>' -Profile Bridge
```

Then, in one PowerShell window, name an output folder outside the repository, start the host, and run the harness with the process ID which the start prints:

```powershell
$env:PAWNWIRE_OUTPUT_DIR = '<output folder>'
./tools/Test-PIE.ps1 -EngineRoot '<UE_5.9>' -HostRoot '<host folder>' -Benchmark -TimeoutSeconds 900
py -3 -m tests.art_compare PID
```

Checked on 25 December 2026 from an export of the public files, without starting Unreal: the first command created the host; the second copied in the plug-in and its test fixtures and stopped at Unreal's build script, for which an empty folder stood in; and the harness imported. The compile, the editor start and the harness run were not repeated.

### Lyra on 27 December

Windows 11, UE 5.9.0 CL 61469031, product `604f1ba`. Copied LyraStarterGame without Saved, Intermediate, DerivedDataCache or the old plugin. Staged Both and built LyraEditor Win64 Development with four parallel actions. All 473 actions succeeded in a build taking 413 s. No game adapter. Stock MCP was not run.

**Two initial attempts ended with no scored result.** After shader compilation on the first launch and again in a fresh editor, `play restart` returned `editor_blocked` while loading the dedicated match. The harness assertion expected a reply on stdout. On the second attempt the engine logged both clients in by 15.51 s. This does not establish control readiness. The 20 s no-reply guard is independent of the 240 s start deadline. The exact cause is unknown. Both editors closed.

Used a separate join-only warm-up for each replication system, then [three full attempts per system](../Benchmarks.md#can-an-agent-drive-lyra-without-a-game-adapter). Both warm-ups passed. Each scored log showed `play ok`. Verified three distinct world IDs per match for server and both clients, no reuse across all six matches and the expected NetGUID format on every identity. All six steps passed in each standard run. With Iris, join, move, damage, death and rejoin passed each time. Each respawn failed despite six passing checks because Lyra accessed an invalid inventory item. The second Iris attempt additionally logged skipped and rejected RPCs for a missing object or function. The predeclared Iris rule excluded respawn. Each Iris process running the check returned exit code 1. Both editors closed normally.

SHA-256 prefixes for lyra_live.py and the Bridge DLL were `c5098f354b67eb19` and `25045b99eb895530`. Saved results in run order, standard then Iris, were `30faaadbd746d425`, `cdf0b5a1b738a7ba`, `8627f63e65ba6e1d`, `7b0c8aadaad495e4`, `3c7ca8c554b7e731` and `3d50fc86d2765466`.

### Recording cost on 27 December

Windows 11, UE 5.9.0 CL 61469031, product `604f1ba`. New WireTest project, `Build-TestHost.ps1 -Profile Recorder`, then the [recording cost command and predeclared rule](../Benchmarks.md#what-does-recording-cost). Isolated offscreen test, two clients, dedicated server, 30 fps cap, Lite, low graphics, no stock MCP. One run, about 630 s, seed 382258343. RecorderPeers succeeded. The 60 recording pairs had a mean difference of 0.100 ms (95% interval 0.0415 to 0.1586, spread 0.2265). The 30 control pairs averaged 0.0423 ms (−0.0460 to 0.1305, spread 0.2362). Mean game time 9.873 ms. Recorder code mean 0.0857 ms and p95 0.1145 ms. Slowest save 0.3081 ms game thread and 39.0008 ms worker. Tagged peak 2.6 MiB and admission peak 22.125 MiB. No measured garbage collection. Passed all three limits. This supersedes the 24 December run after changes to recording.

SHA-256 prefixes for report.json, Blocks.csv and the Recorder DLL were `a9b817aa8f425f80`, `a8b7da59258c93b4` and `e0ebd4969a43af75`. For recorder_blocks.py, BlockTrial.inl, WireRecorder.cpp and WireClip.cpp they were `4a9fe27f6124692b`, `334e3436fc4f3a08`, `f4df00f4393db6b8` and `7b1ca58cf1f3fd9c`.

### Repeatability on 27 December

UE 5.9.0 CL 61469031, Windows 11, WireTest Both, same product and DLLs as the [rematch](#scripted-rematch-on-27-december-2026). The command in [Benchmarks](../Benchmarks.md#does-the-same-multiplayer-test-give-the-same-answer) used a new offscreen editor on the existing plain host. The module took 1,131.8 s and closed cleanly. Read `repeat.json` by group and counted every verdict and check. Listen server without and with 80 ms outbound lag, then dedicated without and with lag, each passed 20 of 20 with 200, 200, 220 and 220 checks. No changes, failures or unjudged checks. Widest sampling gaps in ms were 51.4, 54.4, 59.5 and 53.6. Additional one-shot listen-1, dedicated-1 and dedicated-4 passed 6, 8 and 11 checks with maximum gaps of 35.5, 34.7 and 248.6 ms. On dedicated-4, `until @c4[1]` was already true.

SHA-256 prefixes for repeat.json, repeat_live.py, match_live.py, peers.py, WirePeerState.cpp and WirePeers.cpp respectively were `57eb8ab4380cc078`, `bd29d11bcf6bdb5a`, `de4fce4fb79421f3`, `cb48b6b62374a467`, `9285c1d79f8b8d63` and `6f69d6045109a0b7`. Stock MCP was not run. The earlier seven failures in 80 came from collisions after respawn. The case moved one player aside before the repeats. This run used that corrected case without changing any threshold.

## Investigation discovery on 28 December 2026

Historical agent trial from the development tree based on 38ff378, before the RC2 output and parsing changes. Source record: seven fresh blind chats and matching shell recordings. The combined compact JSON option was added later. No rerun on the release candidate. SHA-256 prefixes for core, Bridge and Recorder were 69040ece2279a2d0, bcd7605af39b282e and 317eb37baa6092f5. CLI pw.py 36512ae663b431e3, peers.py 91fe0e27897b867b, receipts.py 34e81678ec95e843, multiplayer guide d27e09734aa2138c, capture wrapper 218c276391a1e6fd and generic stock MCP client b965fe556b38879d. Door asset, map and external actor 46dfb4b0884d5f3e, 2e1ded47a57f2cb2 and 4cba188f7724a4dc. First Person map 3d476154bf4cac39.

Required before scoring were normal movement in order, host stationary during the joined walk, both copies closed before and after it, fresh named rejection with its owning connection reason, then both open after the host walk. The separate transfer required measured airborne motion, grounded evidence and unchanged score. Symmetric launcher hints, ten minutes per chat and no task-specific helpers. The PowerShell wrapper recorded post-filter reply text and block dispatch time. A missing tail disqualifies complete-output comparisons.

Win64 UE 5.9.0, gpt-6.3-astra medium throughout. Seven attempts, no replacements. Ran New-TestHost -Full and Build-TestHost, then `py -3 -m tests.warm --open --engine ENGINE --project HOST --no-setup`. First launch 104 s. No Lab. Restarted two-seat listen Play before each T1–T6, confirmed both authority X coordinates at zero, both Opened values false and setup off. Added a fresh log marker before each handoff. Both routes used IA_Move and checked the joined player first with the host at rest. Both copies remained closed and then opened after host input. Each scoped log contained one fresh BP_Door Server_Open no-owning-connection warning. Each answer identified it and the observed movement and state. The final server X pairs (joined/host, cm) were 728.12/720.16, 650.14/590.42, 620.63/540.28, 783.99/780.07, 789.16/781.76, 602.08/591.89. Sampling limits apply. No crossing of the scoped log boundary observed.

Closed that editor before opening the separate TP_FirstPersonBP template with its default FirstPerson map, high shared Characters, Input and LevelPrototyping packs, matching verified DLL hashes, no door assets or example adapters. Startup took 37 s. Read-only checks confirmed drive permission, grounded at rest, Score zero and no preflight input. T7 measured Z 308.275 to 387.545 cm and grounded true to false, then grounded again at 308.15. Score was zero at all three observations. Its first input block began within 20 s. No receipt script. It retried a refused standalone brief observation after the jump. The zero syntax retry goal missed. No stock transfer attempt.

| Chat | Route | Shell | Seconds | First input block s | Prompt | Commands | Output | Messages | Observed | D | M | Gameplay |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| T1 | pawnwire | 8 | 63.814 | 36.071 | 347 | 341 | 4577 | 242 | 5507 | 955 | 2945 | pass |
| T2 | stock | 19 | 101.093 | 67.34 | 354 | 2512 | 18015 | 318 | 21199 | 16017 | 0 | pass |
| T3 | stock | 13 | 88.381 | 56.47 | 354 | 1277 | 16929 | 297 | 18857 | 13740 | 1966 | pass |
| T4 | pawnwire | 10 | 71.97 | 39.103 | 347 | 484 | 12067 | 276 | 13174 | 956 | 1950 | pass |
| T5 | pawnwire | 7 | 59.37 | 37.427 | 347 | 422 | 12150 | 222 | 13141 | 957 | 2869 | pass |
| T6 | stock | 19 | 98.895 | 61.367 | 354 | 3343 | 17994 | 343 | 22034 | 16564 | 0 | pass |
| T7 | pawnwire | 5 | 28.122 | 13.598 | 245 | 107 | 2136 | 111 | 2599 | 1421 | 0 | pass |

D is discovery only. M includes mixed calls, even unsuccessful ones. Both are subsets of observed tokens. Exact prompts appear below. Counted each prompt, shell command after the PowerShell -Command prefix including quoting, returned text field and visible agent message separately via tiktoken 0.14.0 o200k_base ordinary encoding. Excludes tool envelopes, system context, internal reasoning, supervisor setup and postchecks. Elapsed is desktop turn duration. First input is wrapper start minus the recorded task_started event, not time of engine delivery. Input commands T1–T7 were 5, 13, 9, 6, 5, 12 and 3. Each first input had its own shell block. Timing includes launcher and tool overhead in the investigation, excludes supervisor work.

### Follow-up delivery and usage

With owner permission matched the seven local sessions by ID and visible tool text by capture ID, folder and command order. Identified a second output limit beyond the desktop preview. All three stock agents reported actual tool truncation on call 3. The matching delivered text events include the truncation notice and the retained head and tail. Counted those exact visible replies. The wrapper originals started with the desktop preview, but were longer. T2, T3 and T6 had respectively 48,144, 50,521 and 48,144 original characters. Each delivered field was 40,102 characters (8,795, 8,881 and 8,793 visible tokens respectively). The raw pre-filter MCP byte counts were unavailable. The three quick-guide outputs each converted two en dashes to hyphens on the way to the shell. Used delivered text. No substitution for tool-level losses. All stock attempts remain marked source_truncated with a null complete total under the frozen rule. The observed sums report only delivered fields. No final-code comparison or billing claim.

Provider counters below are the last total_token_usage event per authorized chat. Cached input is a subset of input. Reasoning is a subset of output. Provider totals include repeated context. No cache writes reported. No billed token or price field was available.

| Chat | Input | Cached input | Output | Reasoning | Total |
|---|---:|---:|---:|---:|---:|
| T1 | 191891 | 179920 | 770 | 16 | 192661 |
| T2 | 538634 | 512061 | 1765 | 51 | 540399 |
| T3 | 426909 | 401498 | 1765 | 15 | 428674 |
| T4 | 272373 | 252724 | 905 | 0 | 273278 |
| T5 | 193335 | 173847 | 748 | 0 | 194083 |
| T6 | 611989 | 585388 | 1791 | 49 | 613780 |
| T7 | 117187 | 108151 | 333 | 0 | 117520 |

### Follow-up interpretation

All three PawnWire agents used the short reference and direct trials. None opened the case guide or wrote a case, versus three guide reads and one case author previously. No failed JSON conversions. T1 used text, 394 tokens for the joined reply and 305 for the host excluding wrapper headers. Both exceeded 300 under these paths and timings. T4 and T5 printed large joined-trial JSON including traces, then projected host results in PowerShell. The next cost question is compact machine-readable output. T4 and T5 also tried an actor position read without a property. T4 had a syntax refusal for duration before value and an unsupported Owner check. T3 had a failing helper batch before recovering. T7 needed to drop --brief from an observation without a trial. Batch success may hide individual errors.

Medians for the three doors per route were 63.814 s PawnWire and 98.895 s stock. First input block medians were 37.427 and 61.367 s. Observed sums were 31,822 and 62,090 tokens. The second pair had 13,174 versus 18,857 observed. All stock agents printed a substantial toolset catalog. Choice of filters, task, host, wrapper, model and small sample limit inference. The capture wrapper and measurement instructions changed since the earlier attempt. No causal estimate of improvement, complete-output advantage or billing savings.

The 1.1 ms distinction in T1 concerns sampled observations. It does not measure replication latency.

### Follow-up prompts

T1, T4 and T5 used this prompt with the trial number substituted in the marker and folder. T2, T3 and T6 used the same substitution and replaced the last line with the stock route line below.

<pre>
Diagnose a gameplay bug in the running UE 5.9 two-player listen match. BP_Door ahead of spawn should open for either player. Test the joined player first while host stays put, then the host, with normal movement (IA_Move, forward 0,1). Check Opened on both copies before and after each walk. Establish what actually happened and the precise cause with fresh runtime evidence. Give a concise diagnosis including movement evidence, state observations and decisive evidence, or state what remains unknown. No fix.
Use only the supplied route below for game access. Use PowerShell commands via exec_command for all work, starting each in the folder below. You may batch calls, write and run your own scripts there and read supplied guides or tool help. No other files, project or asset source, other chats, web, UI, screenshots, restarts, state edits, cheats or fixtures. Keep this match open. Only use current-match evidence. If querying editor logs, filter in code to entries after marker MATCH_5A_1 before displaying any. Do not read filesystem logs. Avoid personal paths in your answer. You have 10 minutes, finish sooner if done.
For measurement, use workdir set to this folder, max_output_tokens 40000 and wrap every PowerShell command as ./capture.ps1 { YOUR COMMANDS } so output and dispatch time are recorded. Leave the recorder alone. Put each gameplay input in its own wrapper call when practical. If a reply is truncated, mention it in your answer.
Folder: $HOME/Documents/Codex/PW5AAgents/T1
Route: PawnWire. Use ./pw.cmd from this folder. Run ./pw.cmd --help for command syntax.
</pre>

<pre>
Route: stock Unreal MCP. Use py -3 mcp.py from this folder. Run py -3 mcp.py --help for transport syntax.
</pre>

T7 used this prompt.

<pre>
In the running UE 5.9 single-player Play session, investigate whether pressing SpaceBar makes the player airborne and whether it changes PlayerState Score. Give concise runtime evidence for both questions or identify what remains unknown. No fix.
Use only the supplied route for game access. Work via PowerShell exec_command in the folder below. You may read supplied guides or tool help, batch commands and write scripts in that folder. No other files, source, other chats, UI, screenshots, restarts, state edits, cheats, fixtures or web. Use ordinary SpaceBar input only. Keep Play running. Avoid personal paths in your answer. Ten minutes maximum, finish sooner if done.
For measurement, use workdir set to this folder, max_output_tokens 40000 and wrap every PowerShell command as ./capture.ps1 { YOUR COMMANDS } so output and dispatch time are recorded. Leave the recorder alone. Put each gameplay input in its own wrapper call when practical. If a reply is truncated, mention it in your answer.
Folder: $HOME/Documents/Codex/PW5AAgents/T7
Route: PawnWire. Use ./pw.cmd from this folder. Run ./pw.cmd --help for command syntax.
</pre>

### Follow-up shell calls and verbatim answers

#### Attempt T1

1. help (D)
2. brief session, compare and help (M)
3. local candidates, quick guide and help (M)
4. positions, inspection and help (M)
5. joined trial
6. compare and help (M)
7. host trial
8. compare

~~~text
**Diagnosis confirmed.** The joined player’s `Server_Open` RPC is dropped because `BP_Door` has no owning connection for that client. The host can open the door successfully.

Both walks used `IA_Move (0,1)` for 1.25 seconds.

| Walk | Server-confirmed movement | Host `Opened` | Client `Opened` |
|---|---|---|---|
| Joined player | X 0 → 728 cm | false → false | false → false |
| Host | X 0 → 720 cm | false → true | false → true |

The other player remained stationary during each walk.

**Decisive evidence:** The joined player’s trial recorded exactly one dropped `BP_Door_C.Server_Open` call with `reason=no_owning_connection` and `server_match=true`. During the host trial, both copies opened within 1.1 ms of each other, confirming successful state replication.

The failure occurs at RPC ownership validation, before the server executes the opening request.

No fix applied. The match remains open.
~~~

#### Attempt T2

1. help (D)
2. list (D)
3. toolsets (D) (clipped)
4. describe toolsets (D)
5. Python guide (D)
6. schemas (D)
7. symbols (D)
8. worlds and action
9. snapshot
10. symbols (D)
11. log schema (D)
12. components
13. joined input
14. snapshot
15. scoped warning
16. snapshot
17. host input
18. snapshot
19. scoped warning

~~~text
**Confirmed cause — RPC ownership failure.** The joined player reaches the door, but Unreal rejects `Server_Open` because `BP_Door` has no owning connection.

| Test | Movement (server X, cm) | Opened (server / client) |
|---|---:|---|
| Initial | Both at 0 | false / false |
| Joined player first | 0 → 650.14, host stationary | false / false |
| Before host walk | Host at 0 | false / false |
| Host walks | 0 → 590.42 | true / true |

Both walks used `IA_Move (0,1)`, with 68 and 62 handled ticks respectively. Both door copies registered the joined player's overlap.

**Decisive evidence:** The current-match `LogNet` warning at frame 848 reported:

> No owning connection for actor BP_Door_C_UAID_10FFE0493857832103_1999009735. Function Server_Open will not be processed.

Runtime inspection confirmed a null door owner on both copies. The host successfully opened the door, and the updated state reached the client.

No fix applied. Match remains open. One tool-discovery reply was truncated; the gameplay evidence was complete.
~~~

#### Attempt T3

1. help (D)
2. list names (D)
3. list and toolsets (D) (clipped)
4. helper and toolsets (D)
5. guide and schemas (D)
6. world list and symbols (M) (exit 1)
7. worlds and action
8. snapshot and speed
9. joined input
10. snapshot
11. scoped log and snapshot
12. host input
13. snapshot and scoped log

~~~text
**Confirmed an RPC ownership bug.** The joined player cannot open `BP_Door`, while the listen-server host can.

| Test | Movement (X) | Server `Opened` | Client `Opened` |
|---|---:|---|---|
| Before either walk | Both 0 | False | False |
| Joined player walks | 0 → 620.63 | False | False |
| Host walks | 0 → 540.28 | True | True |

Both walks used `IA_Move (0,1)`. Both copies confirmed the joined player's overlap while the host remained at spawn.

**Decisive evidence:** The current-match network log reported during the joined player's walk:

> No owning connection for actor BP_Door… Function Server_Open will not be processed.

The door had no owner on either copy. Unreal rejected the client's `Server_Open` RPC because the client lacked ownership. The host succeeded with server authority, and the resulting state replicated correctly.

The match remains open. No fix applied. One tool-discovery reply was truncated, but all gameplay measurements and decisive log evidence were complete.
~~~

#### Attempt T4

1. help (D)
2. session and help (M)
3. quick guide, candidates and compare (M)
4. positions, nearby and actor read (exit 1)
5. refused joined trial (exit 1)
6. joined JSON trial
7. owner comparison (exit 1)
8. compare
9. host JSON trial and projection
10. compare

~~~text
**Confirmed an RPC ownership failure on `BP_Door`.** The joined player’s `Server_Open` call was dropped because the door had no owning connection.

Both players used `IA_Move (0,1)` for 1.35 seconds.

| Walk order | Server-confirmed X movement | `Opened` before → after (server/client) |
|---|---|---|
| Joined player | 0 → 784 cm | false/false → false/false |
| Host | 0 → 780 cm | false/false → true/true |

The host remained at spawn throughout the joined player’s walk. PawnWire recorded exactly one **run-scoped** `BP_Door.Server_Open` rejection with reason `no_owning_connection`.

During the host’s walk, `Opened` became true on the server at 951.7 ms and on the client at 968.7 ms. Replication worked once authority opened the door.

No fix applied. The match remains open.
~~~

#### Attempt T5

1. help (D)
2. roster and help (M)
3. local candidates, quick guide and help (M)
4. positions, actor read and preflight
5. joined JSON trial
6. compare
7. host JSON trial, projection and compare

~~~text
**Diagnosis: `BP_Door` rejects the joined player’s `Server_Open` RPC because the client does not own the door.**

Both walks used `IA_Move (0,1)` for 1.35 seconds.

| Walk | Server-confirmed movement | Opened (server/client) |
|---|---|---|
| Joined player first | X 0 → 789 cm, host stationary | false/false → false/false |
| Host second | X 0 → 782 cm | false/false → true/true |

**Decisive evidence:** The joined player’s trial recorded exactly one dropped `BP_Door_C.Server_Open` call with reason `no_owning_connection`, matched to the same server actor. The server never executed that request.

The host opened the door at 938 ms, and the client observed it at 939.1 ms. State replication worked.

The match remains open. No fix or state edits were made.
~~~

#### Attempt T6

1. help (D)
2. list (D)
3. toolsets (D) (clipped)
4. toolset descriptions (D)
5. Python guide and schemas (D)
6. symbols (D)
7. worlds and actors
8. symbols (D)
9. state and overlaps
10. symbols (D)
11. action lookup
12. joined input
13. snapshot
14. log schema (D)
15. scoped warning
16. snapshot
17. host input
18. snapshot
19. scoped warning

~~~text
**Cause confirmed — RPC ownership failure.** The joined player reaches BP_Door, but Unreal rejects `Server_Open` because the door has no owning connection.

Both walks used `IA_Move (0,1)` for 1.05 seconds.

| Walk | Movement (X) | Opened before (server/client) | Opened after (server/client) |
|---|---|---|---|
| Joined player | 0 → 602.08 | false / false | false / false |
| Host | 0 → 591.89 | false / false | true / true |

The host stayed at X=0 during the joined walk. Both worlds confirmed the joined pawn overlapping the door, ruling out a missed trigger.

**Decisive evidence** from the current match, after `MATCH_5A_6`, during the joined walk:

> LogNet: Warning: UNetDriver::ProcessRemoteFunction: No owning connection for actor BP_Door_C_UAID_10FFE0493857832103_1999009735. Function Server_Open will not be processed.

Both door copies reported a null owner. The host succeeded because it has server authority, and the resulting open state reached both copies.

No fix applied. Match remains open. One tool-discovery reply was truncated, but all gameplay evidence was complete.
~~~

#### Attempt T7

1. help (D)
2. observe help (D)
3. SpaceBar trial
4. refused brief observation and score
5. landing and score

~~~text
- **Airborne — Yes.** SpaceBar changed `grounded` from `true` to `false` within 0.2 seconds. The player rose 79.27 cm and subsequently landed.
- **PlayerState Score — No observed change.** `ps:Score` was 0 before the press, 0 while airborne, and 0 after landing.

Play remains running. No fixes or state edits were made.
~~~

## Blind door agents on 28 December 2026

All six agents diagnosed the same multiplayer bug correctly. Stock Unreal MCP finished sooner and used fewer visible tokens in all three pairs. The number of shell commands was close. PawnWire took two more, two fewer and two more respectively. This task gives no evidence for a general claim of fewer exchanges.

| Pair | Trial | Route | Score | Shell commands | Seconds | Prompt | Commands | Output | Messages | Total visible tokens |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | 1 | Stock | Pass | 13 | 86.011 | 373 | 1,993 | 3,520 | 302 | 6,188 |
| 1 | 2 | PawnWire | Pass | 15 | 123.853 | 284 | 1,552 | 12,391 | 281 | 14,508 |
| 2 | 3 | PawnWire | Pass | 14 | 134.874 | 284 | 1,445 | 12,583 | 288 | 14,600 |
| 2 | 4 | Stock | Pass | 16 | 86.542 | 373 | 3,188 | 4,688 | 286 | 8,535 |
| 3 | 5 | Stock | Pass | 9 | 67.517 | 373 | 1,987 | 4,150 | 295 | 6,805 |
| 3 | 6 | PawnWire | Pass | 11 | 99.493 | 284 | 1,175 | 11,729 | 280 | 13,468 |

**What cost time and text.** Every stock agent wrote its own inline Python. Every PawnWire agent wrote PowerShell and version 2 cases. The three PawnWire agents each tried seconds before using ticks for parallel input. Each read the same three guide files in its first three commands. The skill, multiplayer guide and case reference contributed 2,255, 284 and 3,049 visible tokens respectively, measured on the returned text alone. Those 5,588 tokens explain much of the gap. An agent with guides already in context or a shorter route could get a different result. The [prepared script comparison](#door-comparison-on-27-december) measured a different workload and also favored stock.

**Scoring fixed before trial 1.** Three pairs of fresh GPT-6.3 Astra chats at medium effort, ten minutes each. Random first route, then alternate which route goes first by pair. A pass required evidence of both walks in order, both copies closed before and after the joined walk, a fresh rejected `Server_Open` on the door because there was no owning connection, and both copies open after the host walk. Recorded incorrect, incomplete and infrastructure failures separately. No retries or exclusions. A case that fails because the game is broken can support a correct diagnosis.

**Counting.** One recorded PowerShell command execution per entry in the lists below, including failed commands. A batch counts once. This is a proxy for agent exchanges. The app does not expose all outer dispatch boundaries, polls or the exact number of nested operations. Wall time is the app's turn duration, including tool waits, excluding editor setup and match reset. Counted each visible text field separately with tiktoken 0.14.0 `o200k_base`, using `encode_ordinary` on the supplied prompt, recorded command after the PowerShell launcher’s `-Command `, returned output, agent updates and final answer. No app export truncation at 20,000 characters per item. Hidden instructions, private reasoning, transport metadata, cached context and billing were unavailable. These are transcript counts, not API usage. Errors and shortened output from agent commands are included as returned.

**Setup and limits.** Windows 11, UE 5.9.0 CL 61469031, checkout `1aac11c`. One offscreen WireTest Both development build with test fixtures and stock MCP enabled. Copied the same three assets as the scripted door comparison. Started with `py -3 -m tests.warm --open --no-setup --engine ENGINE --project HOST`. Before each trial used `tests.match_live.start(pid, 2, "listen")` and checked spawn, seats and both closed copies. Each had a fresh pair of worlds in the same editor. Independently confirmed one original LogNet rejection per trial after its marker and both copies open at the end. Shutdown summaries repeat warnings and were excluded. Closed with `py -3 -m tests.warm --close`.

Both routes had working transport and separate folders. Stock had a small generic MCP client with tools/list, tools/call and editor Python, including guidance for filtering shared logs. PawnWire had the checkout CLI, skills and built-in dropped-call reporting. Neither received a task solution. Editor Python globals and logs can persist across matches. The instructions and transcript checks limited reuse, with no hard process isolation. One task and three attempts each cannot establish a reliability advantage.

SHA-256 prefixes for the core, bridge and recorder DLLs were `a1c7d24f288c8e33`, `13d0cb94baefdad5` and `314a8ee8d43ccbd7`. Door, level and external actor were `46dfb4b0884d5f3e`, `2e1ded47a57f2cb2` and `4cba188f7724a4dc`. CLI pw.py, main skill and stock transport were `c858ba70571d3e29`, `f55de16a260c3169` and `30399f38a5b452f5`. The host matched all 75 product source files with 30 additional fixture files.

**Operations inside the shell commands.** In trials 1, 4 and 5 the stock transport ran 14, 16 and 9 times. These included 2, 1 and 0 tool listings respectively. The other invocations ran Python, with 2, 3 and 4 nested editor log queries. In trial 5 one query returned the length and type of the whole log before filtering. No earlier entries appeared in the output. Each transport invocation initialized MCP.

In trials 2, 3 and 6 the agents invoked their own PowerShell walk scripts 5, 4 and 3 times respectively. Each script called compare, case and compare again, with extra player reads in trials 2 and 3. Trial 2 also ran one case directly. These counts include attempts that produced no usable receipt. The first trial 2 case was inconclusive because the observer was unavailable. The final joined and host cases in that trial were exploratory. In trials 3 and 6 the joined cases returned FAIL on the door checks, then the host cases returned PASS. Shell restrictions also interfered with some agents’ attempts to shorten output on both routes. The token counts include the recorded shell quoting.

### Prompts and responses

The following shared text, followed on the next line by the route text, gives the exact prompt. Replace N in `MATCH_28_N` and `/TN` with the trial number. The call lists summarize each shell command in order. Answers are verbatim.

```text
Diagnose a gameplay bug in the running UE 5.9 two-player listen match. BP_Door ahead of spawn should open for either player. Test the joined player first while host stays put, then the host, with normal movement (IA_Move, forward 0,1). Check Opened on both copies before and after each walk. Establish what actually happened and the precise cause with fresh runtime evidence. Give a concise diagnosis including movement evidence, state observations and decisive evidence, or state what remains unknown. No fix.
Use only the supplied route below for game access. Use PowerShell commands via exec_command for all work, starting each in the folder below. You may batch calls, write and run your own scripts there and read supplied guides or tool help. No other files, project or asset source, other chats, web, UI, screenshots, restarts, state edits, cheats or fixtures. Keep this match open. Only use current-match evidence. If querying editor logs, filter in code to entries after marker MATCH_28_N before displaying any. Do not read filesystem logs. Avoid personal paths in your answer. You have 10 minutes, finish sooner if done.
Folder: $HOME/Documents/Codex/PWAgent28/TN
```

Stock

```text
Route: stock Unreal MCP. Preconnected Python transport: pipe code to py -3 mcp.py to execute editor Python (last expression returned, import unreal, top-level await and call_tool available), or py -3 mcp.py list for tools/list, pipe JSON arguments to py -3 mcp.py TOOL. You may import mcp.Stock. For current editor logs use await call_tool('Engine.LogSubsystem.GetLogEntries', pattern='.*', maxEntries=0) and slice after the last MATCH_28_N before output, or include MATCH_28_N in a narrower pattern.
```

PawnWire

```text
Route: PawnWire. Run ./pw.cmd (connected to this match). Standard agent guide at skills/pawnwire/SKILL.md and references beside it.
```

#### Trial 1 · Stock MCP

1. List tools (PowerShell filter error)
2. List tools again and enumerate worlds
3. Roles, positions and rotations
4. Door ownership and methods
5. Find move action and iterator
6. Map input subsystems to worlds
7. Inspect input and tick APIs
8. Check action value
9. Read injection docs
10. Write and run joined walk
11. Read scoped log
12. Run host walk and check owner
13. Confirm scoped warning

```text
**Diagnosis: the joined player’s `Server_Open` RPC is dropped because `BP_Door` has no owning connection.**

Both walks used `IA_Move (0,1)` and reached 600 cm/s.

| Test | Movement (X, cm) | Opened before (host/client) | Opened after (host/client) |
|---|---:|---|---|
| Joined player first | 0 → 634 | False / False | False / False |
| Host second | 0 → 635 | False / False | True / True |

Both players triggered overlaps on both copies. The host remained stationary throughout the joined player's walk.

**Decisive runtime evidence:** the current match logged `No owning connection for actor BP_Door… Function Server_Open will not be processed.` Both door copies had `Owner = None` and replication enabled.

The host succeeds because it already has server authority. The joined player's request is rejected before execution. The host's successful open also confirms that the resulting state replicates correctly.

No fix applied. The match remains open.
```

#### Trial 2 · PawnWire

1. Read skill
2. Multiplayer guide and describe
3. Case guide, two nearby attempts and error help
4. Retry both nearby, compare Opened and search help
5. Inspect both actors and case help
6. Write walk.ps1 and run joined case (observer unavailable)
7. Inspect receipt, compare position and read help
8. Edit roles and retry (PowerShell error)
9. Repair and retry
10. Read and rerun case
11. Switch to 90 ticks and walk joined
12. Inspect joined evidence and walk host
13. Read both tracks and describe
14. Inspect trace fields
15. Verify positions

```text
**Confirmed a server RPC ownership bug.** The joined player cannot open `BP_Door`, while the listen host can.

Both walks used `IA_Move (0,1)` for 90 ticks.

| Walk | Server-measured X movement | Opened (server / client) |
|---|---:|---|
| Joined player first | 0 → 871.8 cm | false / false → false / false |
| Host second | 0 → 1062.7 cm | false / false → true / true |

The host remained stationary throughout the joined player's walk. Both players crossed the door's approximately 600 cm position.

**Decisive evidence:** PawnWire recorded exactly one dropped `BP_Door.Server_Open` call during the joined player's walk. Unreal rejected it because the client does not own the door actor. The server never executed that request.

The host has authority, so its interaction succeeded and `Opened` replicated to both copies. This isolates the failure to RPC ownership.

No fix applied. Match left running.
```

#### Trial 3 · PawnWire

1. Read skill
2. Multiplayer guide and describe
3. Case guide, nearby on both and error help
4. Compare Opened, inspect both actors and search help
5. Speed, object, compare and case help
6. Probe object, compare owner and replication, validate plan
7. Write walk.ps1 and try joined case
8. Compare pawns, read help and describe
9. Inspect receipt and read joined pawn
10. Correct reads and retry
11. Switch to 75 ticks and walk joined
12. Run host script and inspect both receipts
13. Read tracks and state
14. Verify stationary host and final positions

```text
**Confirmed an RPC ownership bug.** The joined player calls `Server_Open` on `BP_Door`, an actor the client does not own. Unreal drops the call before the server executes it.

Both walks used `IA_Move (0,1)` for 75 ticks.

| Walk | Server-confirmed X movement | Opened before (server/client) | Opened after (server/client) |
|---|---:|---|---|
| Joined player | 0 → 867.7 cm | false / false | false / false |
| Host | 0 → 915.6 cm | false / false | true / true |

The host remained stationary across all 116 samples during the joined player's test.

**Decisive evidence:** PawnWire recorded exactly one dropped `BP_Door.Server_Open` call during the joined player's walk and none during the host's. The host opened the door at 953.2 ms, and the client observed it at 954.3 ms. Replication worked once the server opened the door.

No fix applied. The match remains open.
```

#### Trial 4 · Stock MCP

1. List files and tools (filter error)
2. Worlds and actors
3. Components and Opened
4. Input types
5. Move action and tick APIs
6. Inspect local players and action value
7. Inspect enhanced input
8. Inspect injection docs
9. Check ticker and bindings
10. Write and start joined ticker
11. Read joined samples
12. Query scoped log
13. Filter scoped log
14. Start host ticker
15. Read host result
16. Verify scoped warning

```text
**Confirmed cause — RPC ownership failure.** The joined player’s `Server_Open` request is dropped because `BP_Door` has no owning connection.

Both walks used normal `IA_Move (0,1)` input and reached 600 cm/s.

| Walk | Movement | Opened before (host/client) | Opened after (host/client) |
|---|---|---|---|
| Joined player | X 0 → 641.2 | false / false | false / false |
| Host | X 0 → 570.1 | false / false | true / true |

Both worlds registered the joined player overlapping the door while the host remained at spawn.

**Decisive runtime evidence:** During the joined player's walk, Unreal logged:

> No owning connection for actor BP_Door_C_UAID_10FFE0493857832103_1999009735. Function Server_Open will not be processed.

Both door copies reported `Owner = None`. The host has authority, so its walk successfully opened the door on both copies.

No fix applied. Match remains open.
```

#### Trial 5 · Stock MCP

1. Enumerate worlds
2. Identify players and door state
3. Inspect input and door methods
4. Check log result type and length, locate movement and tick APIs
5. Inspect scoped log, controllers and input types
6. Read injection docs
7. Build sampler and check initial state
8. Walk joined and read scoped log
9. Walk host and read scoped log

```text
**Reproduced. The joined player’s `Server_Open` RPC is dropped because `BP_Door` has no owning connection.**

Both walks used `IA_Move (0,1)` and reached 600 cm/s.

| Walk | Movement (X) | Opened — server/client |
|---|---|---|
| Joined player | 0 → 898.4 | false/false → false/false |
| Host | 0 → 711.5 | false/false → true/true |

Both players triggered overlaps on both copies. The host remained at spawn during the joined player’s walk.

**Decisive evidence** from the current match’s network log during the joined walk:

> No owning connection for actor BP_Door_C_UAID_10FFE0493857832103_1999009735. Function Server_Open will not be processed.

The replicated door had `Owner=None` on both copies. The host could execute the operation locally with server authority, and the resulting state reached the client.

No fix applied. Match remains open.
```

#### Trial 6 · PawnWire

1. Read skill
2. Multiplayer guide, describe and search help
3. Case guide, nearby on both and error help
4. Compare Opened, inspect server and read help
5. Inspect client and read compare, case and state help
6. Write walk.ps1 and attempt joined walk with seconds
7. Switch to 72 ticks, describe and walk joined
8. Read joined receipt and describe
9. Retry receipt formatting and walk host
10. Filter joined receipt and describe
11. Read both traces, checks and dropped calls

```text
**Confirmed an RPC ownership bug.** The joined player cannot open `BP_Door`, while the host can.

Both walks used `IA_Move (0,1)` for 72 ticks.

| Walk | Server-confirmed movement | Opened (server / client) |
|---|---|---|
| Joined player | X 0 → 772.9 cm, host stationary | false / false → false / false |
| Host | X 0 → 690.0 cm | false / false → true / true |

**Decisive evidence:** PawnWire recorded one dropped `BP_Door.Server_Open` RPC during the joined player's walk. The client does not own the door actor, so Unreal discarded the request before server execution.

The host walk recorded no dropped calls. `Opened` became true on the server at 951.5 ms and on the client at 969 ms, confirming replication works.

No fix applied. The match remains open.
```

## Historical agent runs

The earlier prompts, answers, call lists and transcript counts remain in the pre-rematch `Benchmarks.md` at private revision `7904b9d`. On 23 December, one blind chat per route diagnosed three staged visual situations. PawnWire answered all three in 15 calls and 91 s. Stock answered two and left one unresolved in 20 calls and 142 s. On 24 December a single PawnWire chat on the two-player door fault identified the dropped server call and missing ownership in 27 calls and 135 s. Stock did not run that agent task. The [build records](#builds-file-hashes-and-reproduction) identify the earlier revisions. These runs cannot support claims on the frozen product.

## Frozen crescent agent runs

27 December 2026 review of three exploratory agent runs. Windows, UE 5.9, project revision `6d0032c00aa3157624665a2113fbc91b99a9b47e` in all three session headers. MCP returned 5.9.0 CL 61469031. Both PawnWire runs used editor PID 17788 in separate standalone play worlds. Neither identical binaries nor a common initial state can be established. No historical DLL hashes or predeclared scoring rule. Keep outside the controlled comparisons.

| Chat | UTC start → finish | Elapsed | Sum of outer call intervals | Outside calls |
|---|---|---:|---:|---:|
| MCP test | Dec 26 11:32:06.454 → 11:37:29.248 | 322.794 s | 98.426 s | 224.368 s |
| player test 2.0 | Dec 27 04:36:11.940 → 04:42:01.660 | 349.720 s | 132.724 s | 216.996 s |
| lab mode test | Dec 27 04:23:49.036 → 04:28:33.162 | 284.126 s | 121.788 s | 162.338 s |

Read each saved Codex JSONL from `task_started` to `task_complete`. Take the last cumulative `token_count.info.total_token_usage` in that turn once. Pair each outer `custom_tool_call` with its output by call ID. The interval includes tool overhead. Outside calls includes generation, scheduling and any waits. Player spent 73.634 s between output 14 and call 15. Codex timing places the delay in the model request interval. The surrounding receipts show 9,054 ticks in 76.729 s of runner time and 76.728 s of simulation. The service, network and client contributions are unknown. No time was subtracted. Phase boundaries are the outputs of calls 14/25/32/37 for MCP, 10/25/33 for Player and 11/25/29/35 for Lab. Each phase includes the time leading up to its calls. Round phases independently.

| Route | Transcript SHA-256 | Frozen screenshot SHA-256 |
|---|---|---|
| MCP | `9d4dbadeb4c0b5a7fe2a8eaeee678d5f3068bdd32991b400b17ba87b54dfb020` | `fe3f21818d061b57b9a9ced693c0441b1b47d43ba372fae9ab7398a9b6da7e8e` |
| Player 2.0 | `178a1e78c7bb3db055dcd9c931952ab989592c88d544686ad3696f5d58b6595d` | `f955c020de95d81d8f16fd3b6a0e3bf387c669f86c7f68b774a7e4e1b10f0aa9` |
| Lab | `00fa905536e30c14b880057f1a5b3f1b33748c0d7331e3efefbe153f2a6e74a5` | `debcdc4e9b35ca86f58268a7ec7cd2e5d79c21124d0b396c81b900469be3bbcb` |

The underlying transcripts and individual scores remain private because they identify the project. No live rerun or new gameplay capture was made.

## Slope placement and command hints

27 December 2026, main `a27a324` plus local changes. Windows 11 26200.8457, UE 5.9.0 CL 61469031, PWTestB (WireTest, Both, normal setup permission). Final Bridge DLL SHA-256 `4F0DB475812FFB5EEFBBBF2B28FAAB053ECFCA9A43B274452B030D1B0CFD1908`.

Ran `py -3 -m tests.warm --open --build --engine "E:/Unreal Engine/UE_5.9" --project "$HOME/Documents/Codex/PWTestB" --wait 600 lab_live:slope` twice with the Windows PowerShell system modules on PSModulePath. The first build added only the fixture to native code. PID 20472 became ready in 68 s. The 3.8 s test failed exactly at 27° and 40°. Rebuilding with the scaled capsule correction closed that editor. PID 29904 became ready in 48 s and passed all six cases in 4.4 s. The fixture used a 35 cm radius and 90 cm half-height on a tilted engine cube.

| Case | Before | After |
|---|---|---|
| 0° | Completed at Z 3404.013 cm | Same height, zero movement |
| 27° | placement_adjusted by 2.033 cm | Completed, zero initial error, 0.150 cm final error |
| 40° | placement_adjusted by 6.656 cm | Completed, zero initial error, 0.150 cm final error |
| 50° | no_stand_point | no_stand_point |
| Side obstruction | placement_adjusted by 5 cm | Same, zero J presses |
| 5 cm too low without floor | placement_adjusted by 5 cm | Same, zero J presses |

The success checks required at most 1 cm initial error, then a 0.3 s wait, grounded condition and position read within 3 cm in the same plan. Both planted faults had to stop before J. Rough ground and custom walkability below normal Z 0.5 remain untested.

- Sandboxed warm discovery reported no editor. With normal process access, `py -3 -m tests.warm --pid 29904 aim_live:hints` passed in 3.2 s. The same runner with `--map Variant_Combat/Lvl_Combat mesh_live` changed maps in 3.3 s and passed in 6.7 s within the 180 s limit. Bounds travelled 1.95 cm, root 0.00 cm. The enemy appeared during movement. `--pid 29904 --close` succeeded.
- The first focused unit run expected probe duration in the expanded text. The parser stores it separately for dispatch. Corrected that assertion. The sandbox denied temporary directory access in seven modules. With normal access, `py -3 -m tests.offline test_live_polish test_scenarios test_experiments test_explore test_fewer_steps test_fewer_looks test_workflows test_pw` passed 168 tests with no skips.
- `wc -w skills/pawnwire/SKILL.md` returned 1,388 after shortening the opening line. The base counted 1,397. Git's wc needed normal access to its signal pipe.
- `py -3 tools/check_docs.py` found 28 existing README problems only, across 44 documents, 366 links, 193 commands and 44 quoted plans.
- With the editor closed, `py -3 -m tests.offline` ran 706 tests in 48 modules, zero skips and three failures. Reproduced all three in 28.380 s using `py -3 -m unittest` on the methods below in a disposable `git archive` of `a27a324` plus copies of the three ignored files named below. No tracked base changes were needed.
  - `tests.test_contents.LicenseTest.test_every_source_file_names_its_license` identified ignored `tests/performance.py` and `tests/rolling_live.py`. Checking only tracked base files passed.
  - `tests.test_install_wheel.WheelTest.test_the_wheel_is_the_product` expected ignored `PawnWire/Config/FilterPlugin.ini`, absent from the wheel.
  - `tests.test_rehearsal.StepsTest.test_the_cook_script` could not find Get-FileHash. Repeating this offline method on the changed checkout with PSModulePath set to the Windows PowerShell system modules passed in 48.014 s. No actual cook was run.

## Setup cost refresh

27 December 2026, `a27a324` with the slope and command fixes above. Same machine and Bridge DLL, UE 5.9.0 CL 61469031, WireTest Both, ThirdPerson, stock MCP and example adapters. Measured setup only. The six gameplay comparisons were not rerun.

Started the existing PWTestB build with `tests.warm --open --close` and an in-memory check. The first attempt failed before scoring because `Compare.__init__` expects the entire reply to be JSON. In a fresh session used `Compare.pawnwire("describe", pinned=False)` and parsed only the leading object with `json.JSONDecoder().raw_decode` for readiness and world checks. Counted the entire UTF-8 reply with LF line endings, including the adapter prompt, in `describe_bytes`. Used `Metered`, checked the PIE world with `ListWorlds` and ran `tests.art_compare.fixed_costs` twice in that world. Both editors closed after their respective runs. The later scripted rematch fixed the parser and counted hints separately.

| Input | First read, bytes | Repeat, bytes |
|---|---:|---:|
| SKILL.md, LF | 9,028 | 9,028 |
| art.md, CRLF | 2,543 | 2,543 |
| describe | 3,106 + 209 | 3,105 |
| PawnWire total | 14,886 | 14,676 |
| Stock tool list, toolsets, seven descriptions, Python read_me | 2,289 + 47,388 + 34,049 + 3,718 | Same |
| Stock total | 87,444 | 87,444 |

Round each total divided by 3.5 once. PawnWire's first read replaces the 23 December figure of 2,986 tokens with 4,253. Stock remains 24,984. The repeat would cost 4,193 and 24,984 if both guides were read again. It is a check of prompt suppression in one session. Project configuration, dynamic reply fields and checkout line endings affect these figures.

| Input | SHA-256 |
|---|---|
| SKILL.md | `f55de16a260c3169c4e95cce091ce7c7435a5fbd87b694c096bda4c747338652` |
| art.md | `a59f43c97efc17a88fde07eaccbbd1634a65cfb58e773672423e53929b000795` |
| cli/pw.py | `b7207f98acf8882018d4c76395b605f2a4de6fde8654923edcc2f4bb3a21068a` |
| tests/art_compare.py | `c2a15d59f152e64f09bbd300c9198a41a8defcddb623b1782069fec9b27e1200` |
| First describe | `df3f5e367a81d92f38d6056ec36f43349d2cb0510b41034a4e512d6d78eed937` |
| Repeat describe | `c3a64c874ab9c92cb93f55188d4d0515a16e9d0404b67195ef3076ad8dd8e0ba` |
| Both fixed_costs results, JSON array with sorted keys | `943d612958eacfeaffd660a6248de970f4c88ed84750fb132901386d2ccbf691` |

## Launcher and installation checks on 27 December 2026

On Windows 11, a test program stood in for Python and logged every call. On both original launchers a failed command followed by a failed version probe ran the command again through a second interpreter. No game received input in this test. The corrected launchers check the interpreter first. The stand-ins logged one command for exit codes 0 through 3 with a suitable interpreter, including fallback to Python or uv, and none when no interpreter was available.

Run `py -3 -m unittest tests.test_install.LauncherTest tests.test_install.ArgumentsTest` for the launcher and argument checks. Seven tests passed. The exported offline suite ran 716 tests in 50 modules with no skips. One mock cook failed because a Windows PowerShell child could not find Get-FileHash. With the Windows PowerShell module path set for that child, all 20 tests in the affected module passed on unchanged code.

The wheel from `a4716ec` had SHA-256 `e62e9a56d635e836f25eb6146c521141c11c402a7977520d273f08923377aa90`. Only the two launchers and their archive records differed from the previous candidate. On Unreal Engine 5.9.0 build 61469031, 11 distribution steps passed. They included an update, recovery after a deliberately broken build, removal through PowerShell and Git Bash, and reading a saved clip with the standalone reader. The Shipping build and three cooks were from the earlier candidate. Neither launcher enters those builds. These checks do not establish what happens when a person ends live access during an action.

## Pre-freeze verification on 27 December 2026

Windows, UE 5.9.0 CL 61469031, WireTest Both on PWTestB, ThirdPerson unless specified. Started from `0954341` with the Bridge hash in the slope record above. The existing build opened off screen in 30 s. Use `py -3 -m tests.warm --open --engine ENGINE --project HOST versions_live aim_live pose_live adapters match_live` and keep the same editor open for the remaining modules.

- Versions, aim, pose and both adapter worlds passed. Eleven of twelve match checks passed. The command inventory missed `walk` and `pictures`. The focused repeat `match_live:refusals` passed all 37 refusals after adding the former and accounting for the offline picture lookup.
- In that editor `lab_live:legacy,blocked,arch scenario_live surface_live find_setup event_shot_live art_live art_spawn_live motion discovery_live pie menus_live coverage_cost_live peers_live` passed. The peer runs covered listen and dedicated with two and three players.
- `coverage_live` stopped at the inventory of plan steps because the test lacked a click request. `rendered` stopped before the first exploration trial after eight misses on a panel without collision. Occupied aim now requires a component hit. Retain that refusal and enable collision for the positive trials.
- First `release_live` attempt passed input and adapter hints. The five-shot sheet existed, but the assertion compared an escaped path to a raw path. The optional check incorrectly passed a mesh flag to shape and stopped the module. Decode the printed path and use the positional handle.

- After fixing the tests, `coverage_live` passed 26 plan steps. `release_live:pictures,optional,wait_limit,walking` passed. Five captures and collection succeeded. Both mesh reads reported gone after destruction, the montage timed out and the next read ran. Optional adapter wait took 10.058 s. Navigation fell back to direct movement without nav data and stopped at 98 cm. The blocked walk reported no progress at 12 cm against a 5 cm goal. `peer_state_live peer_tools_live` passed, including the Iris tool checks. The separate Iris state option was omitted.
- On the old DLL, aiming through cover then using mouse with J held completed. The new guard refused it. The parser initially accepted all eight restoration plus input combinations. After the fix 63 focused offline tests passed. The first rebuild failed to find Get-FileHash. Put the Windows PowerShell system Modules directory on PSModulePath and rerun with `--open --build --no-setup`. Bridge SHA-256 `13D0CB94BAEFDAD5ABD4F88BD74A13DD953377E8A31D8621B453DC163D256D61`.
- The first combined run left a cursor after the guard check. A pipe replacement during downgrade prevented restoration and invalidated the remaining checks with read-only access. Clear the button fixture, retry only access observations and always request restoration. In the same editor `lab_live:guard,places,menu,optional,hold,resume rendered discovery_live access_checks` passed, including 12 exploration trials on a collidable panel. The sight check twice expected a clear centre ray. The second run identified the player's body. After moving the view sideways, `release_live:sight` passed off screen, blocked by the player, clear, unverified behind a visible non-colliding panel and cut off. This used a foliage stand-in.
- Visible starts on this build used `py -3 -m tests.graphics_start --engine ENGINE --project HOST --out NEW_FOLDER`. An initial trial lost its idle pipe at 12 s and was invalid. Reconnecting for each sample gave 0 device losses in 10 ordinary warm launches, 464.8 s total. Each required Both loaded before Play, a visible window, two different 320 px viewport captures and camera directions in one world at or after 12 and 15 s from readiness, and no device loss. A mouse turn separated the captures. This tests continued rendering, not monitor presentation. At the old 3/11 rate, ten independent clean launches have probability about 4%. No early-timing control without PawnWire was run. The owner accepted the unknown cause as a limit. A separate visible launch passed `click_live aim_live:minimized`.

### Public examples on 27 December

Same engine and source changes. Generated one disposable host with `examples/New-Example.ps1 -EngineRoot ENGINE -Destination HOST -Genre minimal,car,combat,strategy,groups -NoBuild`. Used a WireTest descriptor with the MCP and AllToolsets plugins, the warm host's server settings, GameplayAbilities and CommonUI. Staged the Both test build in place of the plain plugin. The build and first launch took 151 s. Bridge SHA-256 `0D15ED3699D30E130DAEE6982144CD6988AE6D2C3894816086871491D4F2913A`. The first launch lacked MCP auto-start, so the test could not connect. Enabled the warm host's port 18591 for the next launch.

Ran `py -3 -m tests.warm --map LEVEL example_live:GENRE` for each level in the example guide. Each healthy case passed and each fault failed exactly its intended checks. The faults were set in disposable Play sessions.

| Case | Fault and result | Earlier attempts |
|---|---|---|
| Minimal | Jump Z velocity 0 and custom time dilation 0.5 gave rising 0 and clock 0.5 | Twice only the jump failed. Readback showed dilation 1. Assigned dilation after changing the movement component and verified 0.5 before the case. |
| Car | Automatic gears off left second gear at 1 | Both results on first pair |
| Combat | Melee damage 2 gave 2 instead of 1 | The first script used the wrong spelling of the Blueprint field. Used the asset's exact name with a space. |
| Strategy | Requiring three taps left 0 of 2 visible units selected | Changing the action after Play began gave a false pass. Set it before Play copied the triggers and restore after the check. |

In the host copy only, spawned an extra crate with ID 42 and bound K to select it and use the press. `release_live:numeric,shot_changes` passed. One key reduced health from 100 to 75 and the event named target 42. The first assertion read the wrong level of the event receipt. The first screenshot check inherited a zero jump from the failed minimal fixture and had no changes. Restarting Play after each fault gave a shot line with movement and velocity. `example_live:prompts` listed project adapters and returned an empty multiplayer catalog without a missing-adapter prompt. Removing the project adapters alone left the test host's hold probe active, so the first empty-project check failed.

On Combat, `lab_live:compatibility` passed with legacy setup. Reopened with `--no-setup` for `lab_live:recipe,controls,hp,preconditions`. Both recipe runs reported modified success, HP 5 to 10 to 9. Controls, stale targets, wrong damage, missing evidence, HP and preconditions passed. Raw writes were refused in listen and dedicated multiplayer.

After removing all project adapters from the disposable project, added a test command to drop the remaining synthetic hold probe temporarily. Rebuilt Bridge SHA-256 `85C01F51A00E7C4AFCD3A5C2676887D7122202A7028F9BFEB8CCF500DDDCFA1A`. In a fresh Play, `example_live:empty release_live:restore` verified an empty catalog, the first input result before the single prompt, no repeat on the second input and the prompt on first description. A direct batch carrying a key on a watched view restoration was refused with invalid_goal before any input. The identical stroke and restore without that key completed.

### Candidate checks and blind installation

On 27 December 2026, the first full `py -3 -m tests.offline` run in the working checkout ran 708 tests in 49 modules, none skipped. Two modules failed. The license check counted two ignored local scripts without license headers. The wheel comparison expected an ignored Unreal packaging file, `PawnWire/Config/FilterPlugin.ini`, absent from the wheel. Preserve the local files and verify a clean checkout separately. The document check found 28 broken links and obsolete commands, all in README.

The first blind wheel was built offline with uv after retrying with access to its local cache. SHA-256 `B8C6DDCFAB19D5FA67C64E96D2FB1E1A1AD4CB53A4B32CD4CA18662559D293B5`. Used a fresh copy of the C++ Kiln fixture. The installer saw the game, installation guide and wheel. It built Both, installed the three skills, asked once about hidden firing results before announcing the base install ready, and did not write the adapter before receiving a yes. The owner delegated the choice to the reviewer, who recommended yes. This wheel preceded the client guard fix. This exercise tests the install instructions and adapter discovery. It cannot stand in for rehearsing the final packages.

The blind author registered one read-only `kiln.diagnostics` report using the existing firing description. The test needed an Enhanced Input dependency. The first shock produced only two cracks and the expected ruined state failed. With sustained stoking, Unreal automation `KilnWire.FiringCycle` passed in an isolated world. It checked that inspection preserved the source report at cold, soaking, fired (21.9 s in range, no cracks) and ruined (three cracks). The chat failed before its wrap-up. The lead verified the success log, adapter source and editor-only references. This was a native inspection check, not a live pipe test.

The pre-freeze review found a separate client-runner bypass. A simulated traversal reply with cover still submitted J. The first focused run after correction hit Windows temporary directory access errors. With normal permissions, 74 tests passed across `test_fewer_steps test_traversal test_pw test_discovery_inputs`. Reopened PWTestB without legacy setup for `release_live:client_guard lab_live:guard`. Both passed. The blocked client key and the held mouse after an intervening read caused zero attacks. An explicit override and a separate plain mouse correction each allowed one attack.

### Guide checks

27 December 2026, Windows. The new setup page, issue form and changelog passed the tracked-file guide checks after staging. The old README had 28 errors. After rewriting it, `py -3 tools/check_docs.py` passed 46 documents, 363 links (five web links not followed), 191 commands and 46 plans. The README clip example used the `tests.test_clips.Offline` fixture with `query("show")`. Its Gate clip held 200 contacts, one warning, four seconds and zero drops. This is a synthetic reader example.

Extracted the four instruction blocks by their markers. Eight in-memory checks used LF and CRLF with an empty file and text ending in zero, one or two line breaks. Applying Both twice, changing to Recorder and removing it restored every original and preserved the extra lines around the block. A separate agent still needs to exercise the instructions and the refusal branch. The `test_pictures` module passed all three tests. Rendered the README locally with PowerShell Markdown and headless Edge at 980 px light and dark and 390 px light. Both 1280 px illustrations loaded without horizontal overflow. On a phone the timing text above the terminal image is easier to read than its small lettering.

### Clean verification

27 December 2026, Windows, `604f1ba6307d9c6c4380e5e591f245f04656bbee`. The independent reviewer cleared the client guard after checking both live outcomes. In a clean detached worktree with the local private scan rules and the Windows PowerShell modules available, `py -3 -m tests.offline` passed all 709 tests in 49 modules with zero skips. `tools/Export-Public.ps1 -Destination DESTINATION` copied 365 files, excluded 67 tracked private files and passed all nine private rules with no findings. The checkout stayed clean. This freezes product code. Guide edits and final release packaging follow separately.

## Adding a new run

Add it to its area above, newest first. Keep failed, interrupted and inconclusive runs. State the date, commit or revision, engine build, host and build profile; the commands and the pass rule fixed before the run; the result, every failure and what was not tested; for a published benchmark, the file hashes above; and the record it comes from.
