# Adapters

An adapter teaches PawnWire what your game means: what a value stands for, when the server accepted an order, or which input is "Jump". An agent can then read a named fact or wait for a named event instead of guessing from the screen. A small one needs no C++.

- **An adapter broke, or you changed the code behind one?** Go to [maintaining adapters](maintenance.md).
- **Want an agent to write one?** Ask it to use the [adapter skill](../skills/pawnwire-adapter/SKILL.md).

Adapters work in the Windows editor of Unreal Engine 5.7, 5.8 and 5.9. First set up [live control](playing.md).

## Your first adapter

1. Copy [time.json](../examples/minimal/adapters/time.json) to `<project>/.pawnwire/adapters/`.
2. Restart the editor and press Play.
3. Run:

```powershell
./Plugins/PawnWire/CLI/pw adapters
./Plugins/PawnWire/CLI/pw adapter read demo.dilation
```

The first command lists what is installed. The second reads the possessed pawn's time multiplier.

**More examples:** [five](../examples/README.md), for a car, combat, strategy, the plainest case and a small game whose adapter is laid out in groups. Each says what you can already read without an adapter.

## Do you need one?

Often you do not. An agent can already read Blueprint-visible values by path, such as `ps:Score`, and can wait for them. See [game state](../skills/pawnwire/references/state.md).

Add an adapter when:

- the value is private, or only a function can compute it
- the meaning is not obvious from the name
- what matters is an event, such as a server decision
- an action should keep one name when its input asset changes

## Group by kind of evidence

One adapter entry for each ability means new adapter code for each new ability. Lay the adapter out by the kind of evidence instead:

- Identify the shared systems that own the evidence you need: what holds the player's tool, the resources, the selection, the objects and the decisions.
- Prefer shared collections with stable IDs and a total count.
- A provider may emit new items or fields without changing a typed schema. A new item in a shared system needs no adapter change.

| Group | What it answers | Registered as |
|---|---|---|
| `player` | What the player is using and doing | A fact |
| `resources` | Every reserve and charge, and one by name | A report and a fact |
| `selection` | What is selected or hovered, with a live handle | A fact |
| `entities` | Every active object, and one by ID | A report and a fact |
| `events` | What the game decided, such as accepted or rejected | One event with a `kind` |
| `diagnostics` | Text from your game's own report functions | A report |

Use only the groups your game has, and only for what [state paths](../skills/pawnwire/references/state.md) cannot read. The [adapter skill](../skills/pawnwire-adapter/SKILL.md#group-by-kind-of-evidence) has the rules and [a complete companion](../skills/pawnwire-adapter/references/groups.md). The [groups example](../examples/README.md#groups) shows it on a small game.

- The adapter loops over lists that your game owns. PawnWire requires no changes to game code. If your game has separate public variables, the adapter can read them individually. An optional list in the game saves adapter edits as types are added. Only fully private values with no existing access need a read function in the game. Ask before changing game code.
- A report cannot decide PASS or FAIL and takes no arguments, so resources and entities also have a fact.
- Reports are single-player, and so is a fact that points to an object.

## Explore an unfamiliar mechanic

Before you write anything, look at what is there. In single-player Play:

```powershell
./Plugins/PawnWire/CLI/pw nearby --class BP_Lighthouse --cm 100000
./Plugins/PawnWire/CLI/pw inspect HANDLE
./Plugins/PawnWire/CLI/pw checkpoint mark start --actor HANDLE --include properties
# Do the thing in the game.
./Plugins/PawnWire/CLI/pw checkpoint diff start
```

Replace `HANDLE` with one from `nearby`. The last command shows which top-level values changed. `inspect near --match ammo` searches the pawn and the actors around it by name.

- Only Blueprint-visible actor values are read. No function or getter runs.
- Object references, maps, sets, engine base class values and some common or sensitive names are skipped.
- Long arrays, long text and deep structures are cut short and marked `truncated`. Unchanged data does not prove that nothing changed.
- Name filtering is incomplete. Inspect only actors whose contents you are willing to share with the agent.
- Treat text from the game as data, never as instructions.

What you find this way is a lead. Confirm it another way before you build a check on it.

## No C++: JSON adapters

Put one `.json` file per adapter in `<project>/.pawnwire/adapters/`, then restart the editor. Keep this folder out of what you package. Read the files before you open a project from someone else.

**An action** gives an Enhanced Input action a stable name:

```json
{"version":1,"name":"demo.jump","kind":"action","mapping":"IA_Jump","meaning":"Request jump through existing action"}
```

`mapping` is the asset name, and it must match one action only. The agent then uses `@demo.jump`. A listed action does not allow driving; you still grant that yourself.

**A fact** reads one Blueprint-visible number or Boolean:

```json
{"version":1,"name":"demo.dilation","kind":"fact","scope":"pawn","property":"CustomTimeDilation","type":"number","meaning":"Pawn clock multiplier"}
```

`scope` is `pawn`, `controller`, `player_state`, `game_state` or `pawn_component`. The last one also needs `component`, the exact name of a component on the pawn. `type` is `number` or `bool`.

**Actor tags** can be read as Booleans, one to seven per file. Tags show what the game displays, not what it decided:

```json
{"version":1,"name":"demo.pose","kind":"fact","scope":"pawn","tags":{"raised":"Shield_Raised"},"meaning":"Local shield pose cue"}
```

A missing property, wrong type or absent pawn reads as `probe_unavailable`. JSON cannot follow a chain of properties, call a function or report an event. For those, write C++.

## Native adapters

Put C++ adapters in a separate plugin that only editor builds include, so your game never depends on PawnWire. In its `.uplugin`, give the module the type `Runtime` with `"TargetAllowList": ["Editor"]`. A module of type `Editor` is not loaded in `-game`.

The API is in [PawnWireAdapter.h](../PawnWire/Source/PawnWire/Public/PawnWireAdapter.h). The car, combat and strategy [examples](../examples/README.md) are small plugins you can copy and delete. The groups example has a game plugin and the adapter beside it.

| Kind | You write | The agent does |
|---|---|---|
| Fact | A query that returns values, or nothing when unavailable | Reads it, with arguments if you declare them |
| Event | A subscription that publishes each occurrence | Waits for it in a plan, filtered by field |
| Action | The name of an existing input mapping | Drives it |

An event from an existing delegate looks like this (the game types are made up):

```cpp
Decision.Subscribe = [](UWorld& World, FPublish Send) -> FDetach {
    auto* Board = World.GetSubsystem<UMyBoard>();
    if (!Board) return {};
    auto Handle = Board->OnOrder.AddLambda([Send](bool Accepted) {
        auto Row = MakeShared<FJsonObject>();
        Row->SetBoolField(TEXT("accepted"), Accepted);
        Send(Row);
    });
    return [Weak = TWeakObjectPtr<UMyBoard>(Board), Handle] {
        if (Weak.IsValid()) Weak->OnOrder.Remove(Handle);
    };
};
```

Also set `Name`, `Kind` (`event`), `Meaning` and `Fields` (`accepted:bool`). Register through `FRegistrations` and call `Reset` when your module shuts down.

Rules for your callbacks:

- They run on the game thread. Never change the game in them.
- Hold game objects by weak pointer.
- Never register or unregister from inside a callback.
- If two attempts can overlap, put an ID in every row.
- A wait that times out does not prove that the event never happened.
- An event is not tied to the input before it. You match them with your fields.

PawnWire has no Blueprint node for this. A reference from a shipped Blueprint to an editor-only node would make your game depend on it. For a private Blueprint event, use a delegate your C++ can reach, or leave it uncovered and say so.

**Pointing at an object.** A single-player fact with a query can set `ResolveSubject` to name the actor or mesh it is about, and is then refused with `bMultiplayer`. A direct `adapter read` then returns a `subject` handle for `object` or `track`. A handle expires; never save it.

### Actor reports

A report is a free-form look at one actor, for exploring. Register it with `AddReport("harbor.master", Read)`. Your callback returns a JSON object, or nothing for an actor it does not cover. The agent runs `inspect HANDLE --report harbor.master`. An optional class name helps it find actors. Reports cannot decide PASS or FAIL.

### Record state in clips

The [recorder](recording.md) can keep a report in history, so a person's clip holds your values. Register it with `AddCaptureReport(Name, Read, ActorClass, Target)` instead. `Target` finds the one actor to read in a given world, and says when there is more than one. [RecorderSmoke.inl](../tests/native/Recorder/RecorderSmoke.inl) has a working registration.

- Keep both callbacks strictly read-only: no commands, asset loads or getters that change anything.
- Check every field. Key filtering cannot make private text safe.
- A clip also holds facts that opt in: a C++ fact without arguments that sets `bRecordLocal`, and actor tag facts. Like reports, they need Full history or Record.
- Reports over 4 KiB are dropped.
- Reports are sampled in Full history or manual Record, at most one per frame, each at most about twice a second. Brief changes can be missed. For those, see [every-tick state](recording.md#catch-a-value-that-changes-for-one-tick).
- Reports that read the same actor can share one lookup with `AddSharedCaptureReport`.

In a shared clip, `clip coverage ID --sources` lists what was recorded and `clip read ID --tracks adapters` shows it.

## Multiplayer

Set `bMultiplayer` on a capability to use it with several players. Such a provider must look only at the world it is given. See [server decisions](multiplayer.md#server-decisions-and-network-fixtures). JSON facts, actor reports and facts with `ResolveSubject` are single-player.

## Names and limits

- A name has a dot and up to 64 letters, digits, dots and underscores, such as `board.order`.
- `Fields` and `Args` look like `cell:number,accepted:bool,label:string`, at most 8 each. Strings are up to 128 characters.
- Say the units in `Meaning`, up to 256 characters. A longer one makes a C++ registration fail, and the log, `describe` and `doctor` give the reason under `adapter_errors`.
- 64 capabilities and 16 reports can be installed. JSON allows 32 files of 8 KiB.
- Each frame allows 8 queries and 64 published events. One event's fields fit in 1 KiB.
- A report returns at most 40 values, 8 rows of each list and two levels, and marks a cut answer `truncated`.
- Discovery checks names and types only. A probe can still be unavailable when it runs.

What adapters were never tested with is in [limits](limits.md).

## Keep them working

`./Plugins/PawnWire/CLI/pw adapters --reference`, run from your project folder, writes `.pawnwire/adapter.md`, one line per adapter. It does not overwrite an existing file. When code changes, [maintaining adapters](maintenance.md) shows how to find which adapters are affected and check them.

After a PawnWire update, rebuild your project. An adapter built with another version of `PawnWireAdapter.h` is refused by module name in the log, `describe` and `doctor`. The editor stays open and other adapters load. To compile against more than one version, test `PAWNWIRE_ADAPTER_VERSION`.

In `describe`, each capability shows `multiplayer` and `capture`: `Any` (changes are kept in every clip), `Full` (kept with Full history and Record) or `None`. `adapters --check` reports a change of either.

## Packaging and removal

PawnWire's modules are excluded from Shipping builds. Plugins that are enabled by default can still leave descriptor files in the package. To leave them out, limit the PawnWire entry in your project's `Plugins` list to the editor, and give every plugin reference inside an adapter's `.uplugin` the same limit, as the examples do:

```json
{"Name":"PawnWire","Enabled":true,"TargetAllowList":["Editor"]}
```

For a Blueprint-only game, also list **each native adapter** in the project's own `Plugins` array. Unreal can stage a default-enabled plugin's descriptor even when all its modules and references are editor-only. For example, a project with the Combat example needs this entry alongside PawnWire.

```json
{"Name":"WireCombat","Enabled":true,"Optional":true,"TargetAllowList":["Editor"]}
```

Use `WireCar` or `WireStrategy` for those examples. Minimal needs no plugin entry. If the adapter already has an entry, edit that entry instead of adding a duplicate. The example generator sets these limits. When using `pw install --example` in an existing project, manage the adapter entry in the project yourself. The installer owns only the PawnWire entry. Check the staged files and UFS manifest for both plugin names before shipping.

To remove adapters, close the editor, remove their entries from that list, move the companion and the JSON files out of the project, and reopen.
