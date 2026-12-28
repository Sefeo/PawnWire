# Discover the actual project

Start with scoped status, local instructions, project descriptor, enabled plugins, startup maps, current work notes and code map. Follow runtime includes through modules and private implementation files. Identify which maps enable each subsystem. Compare docs with executable paths, including legacy or debug-only modes. Keep the search scoped to project-owned sources.

## Find reusable observations

Use `nearby --class CLASS --cm 100000` and `inspect HANDLE` on relevant owners. Look for reviewed reports in `describe`. Try `checkpoint mark before --include properties --actor HANDLE` and `checkpoint diff before` around an authorized action. Compare the observed changes with independent evidence. If source is available, search for the observed hint or field and trace only the relevant code. Never turn exploratory text into an assertion. Keep this investigation scoped to the question unless a full audit was requested.

Find the lists the game owns (tools, resources, object kinds, live objects), the actor that holds them and the delegate that reports decisions. They feed the [groups](../SKILL.md#group-by-kind-of-evidence).

## Build three independent lists for a coverage audit

Use the [interaction questions](templates.md#mechanic-inventory) to match player actions to runtime state and existing evidence. Pay particular attention to objects that stay selected between actions.

1. **Player vocabulary.** Find controller and pawn input, Enhanced Input contexts, direct key and button reads, remaps, chords, hold thresholds, targeting mode and UI routing. Follow enum switches and branches for every stance, party member, vehicle, weapon or tool. Inspect alternate maps and possessions. A live input catalog often omits raw viewport keys.
2. **Runtime owners.** Follow the rules in game mode, subsystems, controllers, state machines, GAS, inventory, resources, custom simulation, physics and pooled actors. Identify private records whose actor or visual owner stays stationary. Check persistence, resets, destruction and save transitions. Inspect actual Blueprint graphs or accessible metadata in authorized editor tools when relevant. Mark inaccessible assets unknown. Avoid guessing behavior from filenames.
3. **Existing witnesses.** Read test fixtures, assertions, diagnostic accessors, HUD and debug reports. Look for parsing in automation scripts that reveals otherwise hidden state. Verify accessors in source. Review `clip coverage ID` and selected `clip read ID --tracks ...` rows, exclusions, loss, settings and available generic probes. A disabled track is a capture issue.

Reconcile all three lists with a row per system and a separate row for important shared outcomes. Every unmatched control, runtime family or test suite needs an explanation. Use a short inventory even when code is sparse. Check maintainers' test vocabulary before inventing names.

## Select deep cases

For each system ask what it creates, changes, consumes or leaves alive. Find a second system that changes the same entity. Trace at least one meaningful cross-system case if the game has interacting systems. Include a negative or controlled variant that distinguishes competing explanations.

For instance, in a racing game one item drops an oil slick, another raises a barrier, switching cameras leaves both in place, and a car drives into them. Inspect which car it was, which hazards affected it, its path, what stopped it and what it reached. A board game might instead reserve a tile, resolve overlapping orders and return resources on rejection. For an unrelated project derive the case from its own rules.
