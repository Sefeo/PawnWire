# Reusable authoring templates

## Mechanic inventory

| System and mode | Input and prerequisites | Owner and source symbol | State, decision, failure | Entities and interactions | Existing evidence | Missing capability | Test and result | Disposition and reason |
|---|---|---|---|---|---|---|---|---|

Use generic verified, adapter verified, implemented unverified, partial, requires hook, blocked or deferred. Record a reason and the smallest remaining test for partial or missing rows.

For each interaction, use these questions to fill gaps in the inventory. Skip inapplicable questions. Reuse generic observations where they answer the question reliably.

| Stage | Questions for the player or tester |
|---|---|
| Availability | Which prerequisites, resources, reservations and limits determine whether the action is possible? |
| Selection and targeting | Who controls which object? What is under the cursor or crosshair? Can those subjects differ? |
| Mode | Which tool, mode, scope or modifier changes the meaning of the same input? |
| Action | What is in progress? Which observations are visible only while input is held? |
| Outcome | What changed, for whom, and what evidence distinguishes rejection from a missed or delayed input? |
| Persistence and recovery | What survives completion, deselection or cancellation? Can the player safely undo or repeat it? |

## Capability contract

In **Kind and route**, distinguish sampled tags, subscribed changes or events, armed observers and explicit reads. In **Example and limit**, list verified recording modes, role, expected clip rows and gaps. Mark untested modes unverified.

| Name and version | Kind and route | Inputs and result fields | Units and space | Subject, attempt, activation | Source and validity | Cost and cleanup | Example and limit |
|---|---|---|---|---|---|---|---|

## Scenario

Record the case name, project and map, seed and prerequisites, disposable setup, observations armed before input, event correlation, success and failure assertions, comparison variant, cleanup, expected coverage and actual evidence. Prefer a reviewed .pw.json file on supported hosts. [Single-player cases](../../pawnwire/references/cases.md) gives the format, and the [live playtest guide](../../pawnwire/references/playtest.md#setup-cases-and-adapters) says how to check and run one. The PawnWire repository has sample cases.

## Capability index

Generate `.pawnwire/adapter.md` from the live catalog. Keep each capability to one line. Use field names and the provider meaning to convey units, scope, sentinel values and timing. Reserve brief warnings for a few consequential ambiguities. Keep controls, formulas and ability walkthroughs out of the index. Consult the relevant game source when needed.

## Handoff

Include installed location and versions, host modes, build and launch commands, discovery, case commands, verification table, measured cost, line counts, unavailable evidence, fixture effects, maintenance checks and reversible removal steps. Link local evidence without transient identifiers in the reusable instructions.
