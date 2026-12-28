---
name: pawnwire-maintain
description: Check impact, repair, regroup or remove existing PawnWire bindings, providers, reports, hooks and case compatibility after a relevant Unreal change or instrumentation failure, or when an adapter needs an edit for each new ability, resource or object. Skip unrelated refactors, gameplay-only failures, new items that a grouped adapter already reads, new coverage and full audits.
---

# Maintain an existing PawnWire contract

From the verified project root, `adapters --check` compares with the generated capability index, or with a reviewed JSON baseline given by `--baseline FILE`. Keep rules and calculations in game source, and fix meanings and units in the provider before regenerating the index.

The index leaves out actor reports, so compare those against a [baseline](references/source-groups.md#compare-with-a-reviewed-baseline).

Use the matching `./pw.cmd`. For changed files, run `./pw.cmd adapter impact --changed PATH...` once with project-relative paths, or use `--since REF`. For a named failure, go directly to that capability and find its consumers with `adapter impact --capability NAME`. An `unknown` entry means the answer is incomplete: a changed file with no source group, or an unreadable case, variant or binding. Inspect only that file. An answer with only `unknown` entries found no consumers because nothing maps that file: add a [source group](references/source-groups.md) or ask with `--capability NAME`.

Impact reads single-player and multiplayer cases, and a state path counts as a name.

1. Compare affected declarations and consumers. For a matching live host use `./pw.cmd --pid N adapters --check --baseline FILE` if a reviewed baseline exists, then `./pw.cmd --pid N adapter verify NAME...`. `verify` reads live values and does not compare them with the baseline or the cases, so a broken adapter can answer `ok`. It takes adapter names only: check a state path with `state PATH` and a report with `inspect HANDLE --report NAME`. Check the project, installation, map, subject and permissions before diagnosing a failure.
2. Within authorized edit scope, fix clear compatibility breaks preserving semantics. Follow [repair guidance](references/repair.md) only for failures or uncertainty.
3. Reuse relevant test results. Run selected behavioral cases only when needed and authorized. Offline, report what remains unverified. Report affected names, changes, evidence and unresolved gaps briefly.

## A grouped adapter after the game changes

In [groups](../pawnwire-adapter/SKILL.md#group-by-kind-of-evidence), tools, resources and objects are data, not declarations. A `Meaning` describes its group and never lists the items, or each new item would count as drift.

- **New item:** no adapter edit and no new baseline. Read it once by name. A source group names the owner's folder with `**`, so that new files are covered.
- **Renamed or removed item:** `adapters --check` compares declarations only, so it stays `ok`. Read the item with `adapter read G.resource name=steam` and run its cases. If the game renamed it on purpose, change the name in the case, not in an adapter: never add an old name or a branch. An adapter that spells the item out has the old shape. Report what it now answers wrongly and include it in the move below, instead of editing it.
- **One item changed:** `impact` returns every case that uses the group. Rerun those that name the item (`name=steam`, `kind=hit`), and all of them when the shared owner changed.
- **A list past 8 rows:** `partial: true` is not a fault of the item. Read it by name or ID, or let the game order the list by what matters.

## Move to groups

An adapter that needs an edit for each new ability, resource or object has the old shape, and no check notices that. Say so and propose the move, with its cost: a build with Unreal closed, and the cases to move. Do not add one more entry of the old kind in silence. After the user's yes:

1. List the current names and their consumers with `adapter impact --capability NAME`.
2. Add the group names beside the old ones, laid out as in [the companion](../pawnwire-adapter/references/groups.md), and compare both in one session.
3. Move cases and source groups to the new names with the same assertions, and rerun them. Old clips keep the old names.
4. Once `impact` finds no case or source group for an old name, and no clip that matters uses it, remove it and propose a new snapshot.

## Remove an adapter that a state path replaces

A fact that only repeats a Blueprint-visible or editable property costs upkeep that a [state path](../pawnwire/references/state.md#game-state-by-path) does not. Propose removing it when all of these hold:

- A live read shows that the path gives the same value, units and meaning in every mode and seat its cases use.
- The adapter adds nothing else: no computed or private value, stable identity, arguments, event or watch, live subject, or clip rows that people rely on.
- Its cases can move to the path. `adapter impact --capability NAME` lists them.

Within authorized edit scope, rewrite their steps and checks to use the path without changing what they assert (a path binding has no `.field`), and drop the name from `requires`. Replace the name in source groups, remove the provider or its `.pawnwire/adapters` file, and propose a new snapshot. Never remove an adapter to make a check pass.

Keep gameplay investigations in pawnwire and new integrations or full audits in pawnwire-adapter. Switch only when the goal changes. Never load both by default.
