# Maintaining adapters

When your game's code changes, find which [adapters](adapters.md) and [cases](cases.md) the change touches, and check that the adapters still mean the same. A new feature needs an adapter change only when a task needs evidence PawnWire cannot already read. In an adapter [laid out by kind of evidence](adapters.md#group-by-kind-of-evidence), a new ability, resource or object shows up without one.

## After your game changes

With an adapter [laid out by kind of evidence](adapters.md#group-by-kind-of-evidence), most changes need no adapter work:

| What happened | What to do |
|---|---|
| The game got a new ability, resource or object | Read it once by name. No adapter edit and no new baseline. A source group that names the owner's folder with `**` covers its new files |
| The game renamed or removed one | `adapters --check` compares declarations only, so it still answers `ok`. Read the item with `adapter verify` and `--args`, and run its cases. After a rename you meant, change the name in the case, never in the adapter. An adapter that spells the item out has the old shape: see the last row |
| One of them changed | `adapter impact` lists every case that uses the group. Rerun those that name the item, and all of them when the code that owns the list changed |
| A list grew past 8 rows | The reply says `partial: true`. Read the item by name or ID, or let the game put what matters first |
| The adapter needs an edit for each new ability | It has the old shape, and no check notices that. Ask your agent to propose the move to groups. New names go in beside the old ones, the cases move with the same assertions, and the old names go when nothing uses them |

A `Meaning` text describes its group and never lists the items. It is part of the baseline, so a list would make each new item look like a change.

## Find what a change affects

This works without Unreal. Run it from your project's folder. Paths are relative to it, and `--root` names another one.

```powershell
./Plugins/PawnWire/CLI/pw adapter impact --since HEAD
```

| Option | Looks at |
|---|---|
| `--since HEAD` | What Git says changed since a commit or branch, including untracked files |
| `--changed Source/Game/Tide/Gauge.cpp` | The paths you name, for projects without Git and for ignored files. Give both names of a renamed file |
| `--capability harbor.resource` | Which cases use one adapter or value |
| `--audit` | Source patterns that no longer match anything |

The reply lists `cases` to rerun with the `reasons`, `uncovered` adapters that no case uses, and `unknown` changes it could not place. No test runs by itself, and a successful command means only that the report was made. Have CI read the contents.

## Say which code feeds what

PawnWire reads your cases in `.pawnwire/cases` to learn what they use. It cannot tell which source files feed an adapter. You can say so in `.pawnwire/maintenance.json`:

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

- `capabilities` can name adapters, actor reports or state paths.
- A listed value covers what is read inside it: `ps:Items` selects a case that reads `ps:Items.num`, not the other way round.
- Player and machine parts of a path are ignored, and so is letter case. Adapter and report names must be exact.
- The list is a hint. A file that is not listed is not proof that a change is safe. Raw keys, Blueprint assets and C++ calls show no link by themselves.

## Check the running game against a saved list

Make a baseline once, with a game you know is right, and review it. Then compare after changes. Take the `PID` from `describe`.

```powershell
./Plugins/PawnWire/CLI/pw --pid 1234 adapters --snapshot public.json
./Plugins/PawnWire/CLI/pw --pid 1234 adapters --check --baseline public.json
./Plugins/PawnWire/CLI/pw --pid 1234 adapter verify harbor.player harbor.selection
```

- A difference exits with 1 and lists what was added, removed or changed. Bad input exits with 2.
- The baseline also lists actor reports. Take it in single-player: multiplayer sends no report list, and the reply then says reports were not compared.
- Without `--baseline`, `--check` compares against `.pawnwire/adapter.md`.
- A snapshot never overwrites a file.

`adapter verify` reads the facts you name and looks up actions without pressing them. It answers `unverified` when it cannot tell, for example for events. It does not compare with the baseline or run your cases, so it can answer `ok` for an adapter that changed. Adapters that take arguments need `--args` with JSON. If your shell strips the quotes, run `py -3 Plugins/PawnWire/CLI/cli/pw.py` in PowerShell 7.

**A matching list does not prove unchanged behaviour.** A value can keep its name and type and mean something else. Rerun the affected cases in a fresh Play session. Do not change an expected result or a baseline only because a check now fails.

## Let an agent do it

| You want to | Skill |
|---|---|
| Reproduce a bug or explain a failed check | [pawnwire](../skills/pawnwire/SKILL.md) |
| Add an adapter or review what is covered | [pawnwire-adapter](../skills/pawnwire-adapter/SKILL.md) |
| Repair adapters after a change | [pawnwire-maintain](../skills/pawnwire-maintain/SKILL.md) |

PawnWire runs nothing in the background and does not edit your agent's settings. If your team uses the skills, you can add this to your project's `AGENTS.md`:

> Use pawnwire for gameplay and recording investigations. Use pawnwire-adapter for new instrumentation or full coverage audits. For changes to existing PawnWire providers, bindings, mapped source groups or suspected instrumentation failures, use pawnwire-maintain to inspect only affected contracts. Skip unrelated edits. Load one primary skill at a time. Keep gameplay failures visible. Preserve existing meaning when repairing compatibility within the requested scope.

To read a running editor's adapter list from another folder, use `adapters --docs --text` with `--pid`. It reads that project's `.pawnwire/adapter.md`.

What was tested is in [the record](validation.md#project-adapters).
