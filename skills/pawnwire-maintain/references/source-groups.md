# Source groups and baselines

## Find affected cases without Unreal

Run from the game project. Paths after `--changed` are relative to it. `--root` names another project.

```powershell
./pw.cmd adapter impact --changed Source/Game/Tide/Gauge.cpp
./pw.cmd adapter impact --since HEAD
./pw.cmd adapter impact --capability harbor.resource
./pw.cmd adapter impact --audit
```

Without a selector, Git's staged, unstaged and new files count as changed. In a project without Git, and for ignored files, pass the paths. Include both names of a renamed file.

Cases live in `.pawnwire/cases`. Optional source groups in `.pawnwire/maintenance.json` lead from game files to the names that cases read. `**` matches folders and `*` part of a name:

```json
{
  "version": 1,
  "case_dirs": [".pawnwire/cases"],
  "sources": [
    {"paths": ["Source/Game/Tide/**"], "capabilities": ["harbor.resources", "harbor.resource"]},
    {"paths": ["**/Harbor/Private/Buoy*"], "capabilities": ["harbor.entities", "harbor.entity"]},
    {"paths": ["Source/Game/Score.cpp"], "capabilities": ["ps:Score"]}
  ]
}
```

A capability here is an adapter name, a report name or a state path. Adapter and report names are exact. In state paths, machine, player and letter case are ignored, so `ps:Score` covers `expect PS:score=1` and `@c1/ps(@c2):Score`. A listed path covers what is inside it (`ps:Items` covers `ps:Items[0].Count`), not the reverse. A listed object such as `ps` or `actor(BP_Door_C)` covers its own paths and its components'.

Name the owner's folder with `**`, so that the file of a new item is covered. List a shared file with everything it affects. List the parent path when cases read the whole value. A source group is a hint, never proof that other cases are safe.

Read `reasons` for matched changes, `cases` for affected variants, `uncovered` for names without a known case and `unknown` for what could not be analysed. `--audit` also finds patterns that match no file. No test runs by itself.

## Compare with a reviewed baseline

Pin the process first. Make the baseline once on a host known to be good, review it and keep it under version control.

```powershell
./pw.cmd --pid PID adapters --snapshot public.json
./pw.cmd --pid PID adapters --check --baseline public.json
./pw.cmd --pid PID adapter verify harbor.player harbor.selection
```

A baseline also lists actor reports, so a check names one that was added, removed, renamed or given another class or clip capture. `reports: not_covered` means reports were not compared: a new reviewed single-player snapshot covers them. A multiplayer or older host answers `unverified` to a baseline with reports: repeat on a single-player host. Any other status from a failed `describe` compared nothing.

`nearby` leaves out the player's own pawn. To read a report on it, use the handle in the `subject` of a fact that resolves that pawn, or read a captured report's rows from a clip with `clip read ID --tracks adapters`.

A snapshot never replaces a file. A mismatch exits 1 and lists what was added, removed or changed. An input error exits 2. A baseline cannot show a changed value inside a report, or a renamed game property that a case reads by path. Run the case or `state PATH` for those.

`verify` reads only the named facts and presses nothing. Events need a case. At most eight queries fit in one frame, so split a large group when a limit is reported. A changed result is never enough reason to update an expected value or a baseline.

## Optional project instruction

Offer this paragraph for the project's `AGENTS.md` or `CLAUDE.md`. Add it only when the user agrees.

> Use pawnwire for gameplay and recording investigations. Use pawnwire-adapter for new instrumentation or full coverage audits. For changes to existing PawnWire providers, bindings, mapped source groups or suspected instrumentation failures, use pawnwire-maintain to inspect only affected contracts. Skip unrelated edits. Load one primary skill at a time. Keep gameplay failures visible.
