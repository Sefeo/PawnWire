Setting up PawnWire in a game? Start with [agent setup](docs/agent-setup.md).

# Working on PawnWire

To work on PawnWire itself, start with [CONTRIBUTING.md](CONTRIBUTING.md). It says which folders are the product and which are development tools. See [the roadmap](docs/roadmap.md) for planned features.

For multi-step work, follow the checkout's planning instructions when present. Keep internal plans, independent reviews and release records out of public exports.

Read [Versioning PawnWire](docs/dev/versioning.md) before changing a release number, supported engine versions, CLI compatibility, the live protocol, saved formats or adapter interfaces. Keep milestone targets separate from release metadata. Before a push, tag or upload, go through [Before anything leaves the PC](docs/dev/versioning.md#before-anything-leaves-the-pc). After a milestone lands on main, follow [the steps for its branches](docs/dev/versioning.md#after-a-milestone-lands-on-main).

For multiplayer PIE or `"version": 2` cases, read [the JSON syntax](skills/pawnwire/references/multiplayer-cases.md) before drafting. Start from [replicated motion](docs/examples/replica-motion.pw.json) or [correlated events](docs/examples/pvp.pw.json). Use the installed peer roster and action names.

For single-player version 1 cases, use [the case guide](docs/cases.md) and [examples](examples/cases/).

## Cross-version changes

- Start with `TESTED_ENGINES` in [the installer](cli/installer.py) and any target under development. List affected modules, profiles, callers and engine paths. Never infer the minimum version from the open editor.
- Check the oldest relevant headers and module rules before choosing an API. The Unreal skills describe 5.9. Resolve discrepancies against the target headers, build output and actual editor behavior.
- Prefer a shared public API. Isolate necessary differences in the owning module. Use header probes for moved includes and Unreal version helpers for verified API breaks. Document each exception's range, reason and test. Keep reflected types and public signatures stable.
- Preserve permissions, input release, ordering, units, failure details and privacy. Missing evidence must never look like an empty success. Keep deterministic logic separate from engine calls.
- Use [the test selection table](tests/README.md#testing-across-engine-versions). Report which checks ran, which relied on earlier evidence and which are still pending per engine. Compilation alone proves no runtime behavior.

## Unreal Engine skills

If the `unreal-engine-skills` MCP server is connected (`https://www.unrealengineskills.com/api/mcp`, read-only documentation), load the skill that matches the task before writing Unreal C++ or editor Python. Load only what the task needs:

- PIE control and inspection: `ue-pie-python`
- Input actions and mapping contexts: `ue-enhanced-input`
- Multiplayer and replication: `ue-networking-and-replication`
- Plugin and module changes: `ue-plugins-and-modules`
- Materials and surface parameters: `ue-materials-and-shaders`
- Pose and attachment work: `ue-meshes-static-and-skeletal`, `ue-animation-system`
- HUD and widgets: `ue-umg-and-slate`
- Native tests: `ue-automation-and-testing`

For anything else, use the server's `search` action.

## Public benchmarks

[Benchmarks.md](Benchmarks.md) holds the results the README may quote. Read this before adding or changing one. It has two kinds, with separate result tables: **comparisons** with stock MCP, and **general benchmarks** of PawnWire on its own, such as cost, repeatability or reach.

**Comparisons**

- Admit a question only when PawnWire's evidence states the deciding fact and either costs at least 30% fewer tokens than the best stock MCP attempt, or answers what stock MCP cannot.
- Run both routes in one session on one build. Give stock its cheapest working method, including one script and cheaper capture settings.
- Each entry has the staged fault and pass rule, both routes' commands, replies and token counts, a comparison table, and its limits, including every tie or loss in another condition tried.

**General benchmarks**

- Admit a question when its answer helps someone decide whether to use PawnWire, and a pass rule could be fixed before the run.
- Each entry has the question or staged fault, the workload, the pass rule, the command, the saved result, and its limits, including every failed, inconclusive or unmeasured part.
- State that stock MCP was not run. Never word a general result as an advantage over it.
- When the question is also asked of stock MCP, move the entry to the comparisons under their rules.

**Both kinds**

- List only final-code results. If a fix followed a run, rerun it (both routes in a comparison), say so in the entry, and keep the earlier run in the validation record.
- Copy numbers from saved run data. Record date, build and file hashes in the validation record. Remove personal paths.
- Never move a threshold to make a row pass. When a later change alters what an entry measured, rerun the entry or remove it.
- Agent runs go in their own section: same model and effort, prompts and final answers verbatim, the call list, transcript token counts and every score. With one chat per route, give counts, never a percentage. If only one route ran, say so and leave the other blank.
- README claims come only from this file and keep its conditions: comparison or general, scripted or agent, number of runs, and how tokens were counted.

## Running playtests

Read [Running playtests](docs/dev/playtests.md) before opening Unreal to test PawnWire. Open one editor in the background, keep it open, and run every compatible check in it with `py -3 -m tests.warm`. Put many checks in one Play session. Never start an editor for a single check.

## Choosing Python tests

Before running tests, identify which behaviors and callers the change could affect. For a focused feature or fix, run the relevant test methods, classes, or modules (for example, `py -3 -m unittest tests.test_motion`). Skip Python tests for prose-only edits.

`py -3 -m tests.offline [module ...]` runs modules side by side and is the quicker way, for one or all. Run the full suite (`py -3 -m tests.offline`, or `py -3 -m unittest discover -s tests`) when a change affects several features, the impact is unclear, targeted failures suggest wider regressions, or the user requests it. During iteration, rerun focused tests and save any full run for when the changes are ready to verify.

## Clean up after testing

Track temporary paths created for tests and benchmarks, including those outside the repository. Before cleanup, save a detailed summary outside the temporary directories. Update the relevant validation document for project milestones. Include the date, revision or build, environment, commands and settings, outcomes, key measurements and units, failures, limitations and reproduction steps. Include failed, interrupted and inconclusive runs.

Once the results are recorded and no running test needs the files, remove disposable test projects, build and packaging outputs, benchmark traces, logs, screenshots and test recordings created for the task. Verify each resolved path belongs to the run before deleting it. Protect active projects, source files, shared caches, backups, user recordings and requested deliverables.

- **Save evidence first.** Copy logs, results and the only copies of test recordings out of the folder, then compare hashes. Delete only after the copies match.
- **Keep what the next release needs:** the wheel of the last release with its SHA-256, for the update rehearsal, and one test host if the next milestone uses it.
- **Other chats share this PC.** Stop only processes you started. Leave a folder alone if another chat, build or editor may be using it.
- **Folders, branches and worktrees you did not create** need the owner's decision. List each with its size and what would be lost.

Verify cleanup before finishing. If raw evidence must be kept for an unresolved issue or cleanup is blocked, report the remaining paths, sizes, reasons and when they can be removed.
