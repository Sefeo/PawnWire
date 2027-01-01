# Choosing PawnWire tests

Run from the repository root. For a focused edit, pick the caller below and add `tests.test_pw` if a capability or input guard changes. For example, use `py -3 -m unittest tests.test_motion tests.test_pw` for motion. Run `py -3 -m tests.offline` for cross-cutting changes: up to ten processes at a time, with timings, totals and failure output. Four workers handle installer and rehearsal tests. The two longest modules split by class, with UpdateTest split by method. `py -3 -m unittest discover -s tests -v` also works. Verbose discovery lists the current class and method IDs for each module. Prefix a discovery ID with `tests.` to rerun it.

| Change | Start with these offline modules |
|---|---|
| Clip drafts and guarded v1 cases | `test_drafts`, `test_guarded`, `test_clips`, `test_scenarios`, `test_lab_setup`, `test_maintenance` |
| Owned editor and suite reports | `test_owned`, `test_suite`, `test_play`, `test_warm`, `test_resilience`, `test_install_wheel` |
| Core, shared by all profiles | `test_adapters`, `test_maintenance`, plus the affected consumers |
| Recorder Only | `test_clips`, `test_adapters` |
| Bridge Only | `test_pw`, `test_resilience`, then the relevant commands below |
| Both | Full discovery, especially clip handoff, scenario receipts and peer evidence |

These are ownership recommendations for the [build profiles](../docs/install.md#choices). Python mocks cannot verify binary exclusion, real input delivery or teardown.

## Rendered input and recording checks

Use a disposable Both host with Workshop, WireWorkshop and LabWorkshop staged before building. Launch with `tests.warm --open --no-setup` and keep the Workshop environment switches unset. Change markers before restarting Play, for example with `--map ThirdPerson/Lvl_ThirdPerson`.

- For the delayed fault, create both `Saved/SlowUse.marker` and `Saved/DoubleUse.marker`. Use a fresh `PAWNWIRE_OUTPUT_DIR`. Run `bug_live:delayed guard_live`. Remove only the double-use marker, restart Play and run `guard_live:healthy` against the same case. Remove the slow marker before other tests.
- Run `goal_capture_live:fx_off goal_capture_live:fx_on goal_capture_live:adapter_off goal_capture_live:adapter_on`. Use the rendered editor. Each selector gets a fresh Play. Check that the goal received the callback or adapter event even when the corresponding clip track was off.
- Run `lab_setup_live:remap lab_setup_live:inputs lab_setup_live`. The inputs selector needs its own Play because its deliberate key press changes the negative controls used by the main suite.
- On a plain Bridge host, `inputs_live:buttons` exercises every accepted button. In stock PIE Semicolon can toggle the debug camera. The test temporarily disables just that player binding and restores it after the sweep.
- `inputs_live:long` holds a key for 301 and 1,200 ticks and checks that one tick more is refused. `inputs_bridge_live:shutdown` repeats the shutdown-during-release case ten times.

## Testing across engine versions

Use only disposable Workshop hosts for the bug-to-test path. Stage the Workshop and WireWorkshop examples on an empty Third Person host and run `py -3 -B -m tests.stage_double_use HOST` before building. The test fixture changes that copy. Keep its source, binaries and starting data fixed across comparisons. Set `WORKSHOP_DOUBLE_USE` only on the test process, 1 for the defect and 0 for the healthy control. `WORKSHOP_SLOW_USE=1`, or a `Saved/SlowUse.marker`, delays the counted use by 120 ticks, so a test must wait for its result. Never use real game saves.

In a warm host with setup disabled, `bug_live` records and reviews the broken game. `bug_repeat_live` then runs that one case 30 times on the broken game and 30 on the fixed one, each in a fresh Play, and `bug_repeat_live:once` once each. It needs `WORKSHOP_TEST_ROOT`. `guard_live` and `guard_live:healthy` use the same reviewed file across a restart and include immediate wrong-start controls. `guard_live:allowed` and `guard_live:unlisted`, each after a restart, need the Workshop of `tests/stage_double_use.py`: a guarded case which names the logged error passes, and without the entry it is inconclusive. Use `guard_drift`, `guard_persistence` and `guard_interrupt` with `WORKSHOP_TEST_ROOT` pointing at that disposable host. Keep the isolated store and output paths fixed during a warm series. Use the marker switch in the fixture for warm restarts, leaving the environment switch unset. The installed suite observer uses a separate process, isolated store and new output directory for each run. Check the editor log and case receipts independently of JUnit.

Select by behavior and callers. Combine rows when a change crosses boundaries. During iteration use one prepared editor that exercises the changed path, starting with the oldest affected implementation or the one reproducing the bug. Pair a healthy case with a fault the change must detect.

| Change | During iteration | Before accepting the combined revision |
|---|---|---|
| Prose or offline analysis with unchanged requests | Documentation checks or focused offline tests | No editor needed |
| CLI requests or control flow | Replay replies and verify exact requests, then a real success and refusal | Repeat that interaction where engine behavior can differ |
| Shared native logic | Native checks and one affected consumer | Build affected profiles on each affected minor. Exercise changed observable behavior there |
| Input, PIE, replication, widgets, timing or rendering | Focused live pair on the changed path | Run the affected pairs on each affected minor, including middle versions |
| Installer, build or module loading | Fake engines, failed preflight and rollback | Verify matching builds and affected install, loading and packaging paths |
| Privacy, evidence, permissions, protocol or saved data | Check stale, denied, interrupted and incompatible cases | Check changed runtime guarantees per affected engine and relevant old/new clients or readers |

Group outstanding checks by engine, profile, map and launch settings at integration. Record expected and completed cases, commands, revision, engine build, settings and results before the next run overwrites logs. Reuse a result only after checking all changes since its last actual pass, including callers, fixtures, toolchain and staged files. Unknown impact widens the checks. Missing, timed-out and skipped cases remain open. Keep initial engine qualification and [release checks](../docs/dev/versioning.md#cut-and-verify-a-release) separate from feature iteration.

## Offline owners and live counterparts

Each row covers all methods in the indicated module. The last column identifies related integration exercises, where available. They cover parts of the behavior independently. Exact parser errors, mocked transport faults and report formatting belong to the offline suite.

| Module | Caller and regression protected | Related harness in this folder |
|---|---|---|
| test_contents | What an install holds, by [install/product.txt](../install/product.txt): no outside path, no test file, and the staging scripts | `Build-TestHost.ps1` |
| test_install | The installer's parts: the `.uproject` edit, engine and compiler choice, copied guides, `pw.cmd` and the Git Bash launcher | A build in a real project |
| test_install_runs | Whole installs with a made-up engine: written files, every refusal, undo after a failed or stopped build, whose code failed, a folder path the compiler cannot open, the line about a waiting build | A build in a real project |
| test_install_killed | An install killed during the copy: nothing half written, and the next run clears it away and works | A build in a real project |
| test_install_killed_build | The same during the build, and files that someone changed in between stay | A build in a real project |
| test_install_wheel | The wheel holds the product only, and installs without a checkout. Skipped without uv | A build in a real project |
| test_export | Allow list, scan rules, pinned pictures and refused exports of the public copy | Offline trees |
| test_check_docs | `tools/check_docs.py`: broken and private links, heading names, unknown commands and options | Offline trees |
| test_pictures | `docs/assets/terminal.svg` still shows entry 1 of `Benchmarks.md`: words, times in the title, drawn letters | `py -3 tools/pictures/build.py` redraws it |
| test_powershell | `tools/*.ps1` and `install/*.ps1` on Windows PowerShell 5.1: syntax, parameters and clip store statuses. Skipped without it | The launchers themselves |
| test_adapters | Plugin descriptors, adapter revision and arguments in plans, excluded adapter counts in clips | adapters, record |
| test_maintenance | Adapter docs and drift, project scope, Git impact, dependencies, valid contract with failed gameplay | adapters, scenario_live |
| test_clips | Offline reader, corruption, paging, marker and clock identity, coverage, privacy, motion and peer handoff | smoke, record, recorder_pawns, peers_live |
| test_pw | Framing, capability refusals, action lookup, target pinning, cancellation and polling | live, pie |
| test_lab | Lab access, hold and resume, setup receipts and the Combat example | [lab_live and lab_trial](../docs/dev/playtests.md#lab-mode) |
| test_resilience | CLI startup, uncertain writes, receipts, heartbeat and shell recovery | live for session lifecycle |
| test_traversal | Traverse and plan execution, runner choice, no retries, watch loss, receipt gaps and setup | traversal |
| test_inputs | Simultaneous gameplay input, interval validation, capability refusal and interrupted holds | inputs_live, inputs_bridge_live, inputs_stop_live, inputs_draft_live, mapping_live, match_live:mapping_track (Both with setup and fault fixtures) |
| test_motion | Motion presets, preflight and batch ordering | motion, mesh_live |
| test_find | Mesh filters, read-only search, nested setup validation | find_setup |
| test_discovery | Probe expansion, capture limits, delta defaults, counters and receipts | discovery_live, mesh_live |
| test_discovery_inputs | Observed standalone input, release, screen filters and stale targets | discovery_live |
| test_evidence | Observation trials, world-scoped checkpoints, report diffs, OCR, capture reuse and cost | discovery_live, rendered |
| test_experiments | Timing, gesture and matrix compilation, undo guards, replay and sheets | traversal, rendered |
| test_explore | Trial limits, recovery thresholds, partial results and camera identity | traversal |
| test_workflows | Trial selection, sequence ordering, workspace, output preflight and success hints | CLI workflow |
| test_live_polish | Failure and parser hints, Slate coverage, framing without movement | rendered |
| test_examples | Each example has its adapter and one case, the case reads only declared fields, the core's limits on meaning and fields | `examples/New-Example.ps1` and the case itself |
| test_scenarios | Case consent, clean pass, diagnostics, interrupted traces, measurements and plots | scenario_live |
| test_long_run | Pass rules of the long run, which history the frame cost trial recorded, and the limits for the disk copy | long_run, recorder_blocks (their own editor, on a Recorder Only host) |
| test_peers | Lanes, fixture authorization, replication coverage, reconciliation and negative events | peers_live |
| test_benchmark_workflow | Session pinning, phase costs, weighted objectives and fallback captures | benchmark_live |
| test_budget_and_measures | Budget reset, endpoint constraints and replay | Offline accounting |
| test_readiness | Host readiness, retry classification and reporting | benchmark_live |

Discovery needs Git for the disposable repository in `test_maintenance`. Windows enables the client-specific resilience and receipt tests. The launcher test also needs `pwsh`.

For live tests, start with [Running playtests](../docs/dev/playtests.md): one open editor runs most of them. Use [Test-PIE.ps1](../tools/Test-PIE.ps1) and [Test-Recorder.ps1](../tools/Test-Recorder.ps1) for disposable hosts. Keep the [planted fault checks](../docs/dev/playtests.md#planted-faults) for Bridge Only and Both. The live modules and helpers above are outside discovery, as is `soak`. Local ignored scripts `performance.py` and `rolling_live.py` are outside the release checks.

## Phase B2 development checks

The [B2 results and command guide](../docs/validation.md#recording-privacy-and-cost) covers the isolated writer faults, multiplayer Slate focus exercise and paired frame measurements. The test-only C++ fixtures are staged by Build-TestHost. Run the matching Python readers through the launchers. A simulated key cannot sign off the physical F9 rehearsal.

## Phase A.5 review record

The reader accepts schema 1. Missing capture detail, save time or multiplayer metadata still have defined behavior. Keep those tests alongside exclusion and revocation. Keep immediate legacy shot replies and pending capture collection, including uncertain-write recovery. No compatibility path was retired.

The following table omits the common `test_` prefix on modules and methods. Unlisted IDs stayed in place.

| Previous owner | Current owner and assertion |
|---|---|
| motion.old_host, experiments.legacy_refusal, experiments.old_host_rejects_seconds_before_input, explore.old_host_fails_closed | pw.missing_capability_stops_after_describe checks the specific refusal and exactly one describe for each missing feature |
| Host checks from discovery.malformed_probes and evidence.fail_before_input | Same matrix, including observed world identity. Invalid syntax remains with its caller. Added discovery, batch_shot and frame_capture refusals |
| traversal.no_hidden_fallback and traversal.truncated_catalog_requires_explicit_handle | traversal.unresolved_action_never_falls_back distinguishes missing from ambiguous and forbids submission |
| live_polish.hints and workflows.hints | failure_hints_and_json_suppression and tracking_and_camera_hints retain separate failure and success guidance |
| benchmark_workflow.hud_fallback and evidence.hud_fallback | probe_ocr_fallback_is_deferred checks parsing. discover_and_describe_ocr_fallback checks live request counts with a mock |

[host.py](host.py) checks one describe and one submission of the expected type for seven callers. Polling, recovery, multi-batch and partial responses keep their own transports. The comparative experiment now requires all four undo keys before checking the surrounding guards. Empty plugin module lists fail explicitly.

### Verification on Windows

| Full discovery | Methods | Skips | Seconds |
|---|---:|---:|---:|
| Phase A workspace | 203 | 0 | 4.222 |
| Revised source copy without ignored files or Git metadata | 199 | 0 | 4.053 |

All 18 tracked integration modules and helpers imported in the copy. No Unreal session ran for this review.

A separate one-time trace compared consecutive executed lines within each Python frame under `cli/` and `examples/`. Each original ID's transitions remained covered by its current owner or owners. The union grew from 4,894 to 4,895. This check excludes child processes and cannot detect lost assertions by itself.

Temporary mock faults confirmed that all nine refusal cases caught both an unrelated error and an extra submission. Both traversal cases caught false success. Each of seven callers caught a read substituted for a submission. The comparative test caught removal of undo keys.
