# Examples: what an adapter is for

PawnWire reads a lot without an adapter: the player, nearby actors, the HUD, and every property a Blueprint can see (`pw.cmd state PATH`). An adapter is a small plugin or JSON file that adds the facts this cannot reach. The first four add one kind each, and [groups](#groups) shows how a whole game's adapter is laid out. All run on levels that come with your engine. The 5.9 paths below are examples. Generate a fresh project from the [matching engine](../docs/install.md#choosing-an-engine) and use that installation to open it. **Each section also names what needs no adapter.**

| Example | Epic's level | The question | Shows | Case |
|---|---|---|---|---|
| [minimal](minimal/) | Third Person | Does the jump work at normal speed? | An action alias and a value, in JSON, without C++ | [jump.pw.json](minimal/jump.pw.json) |
| [car](car/) | Vehicle, `Lvl_VehicleBasic` | Does the gearbox shift, with all wheels on the ground? | A fact read on demand, and a report recorded in clips | [drive.pw.json](car/drive.pw.json) |
| [combat](combat/) | Third Person, `Lvl_Combat` | Who hit whom, and how hard? | An event to wait for, and a fact that points to the live enemy | [hit.pw.json](combat/hit.pw.json) |
| [strategy](strategy/) | Top Down, `LVL_Strategy` | Does a double click select every unit in view, and which others? | A bounded list, and a fact that points to the selected unit | [select.pw.json](strategy/select.pw.json) |
| [groups](groups/) | Third Person, `Lvl_ThirdPerson` | Did the tool spend its resource and hit the selected object? | Six groups by kind of evidence, so a new tool needs no adapter change | [craft.pw.json](groups/craft.pw.json) |

## Build and run one

Nothing of Epic's is in this folder. The script makes a project from your own engine's templates and leaves its files unchanged. A first build takes about four minutes. If your engine lacks one of the template folders, the script names it and creates nothing.

```powershell
./examples/New-Example.ps1 -EngineRoot 'C:\Program Files\Epic Games\UE_5.9' -Destination C:\Temp\PWCar -Genre car
```

`-Genre car,combat,strategy` puts several in one project. Then open the project with access on, start Play on the example's level and run its case:

```powershell
& 'C:\Program Files\Epic Games\UE_5.9\Engine\Binaries\Win64\UnrealEditor.exe' C:\Temp\PWCar\PawnWireExample.uproject -PawnWire -PawnWireDrive
```
```powershell
./pw.cmd --pid N play start
```
```powershell
./pw.cmd --pid N case examples/car/drive.pw.json --output result.json
```

The verdict is `PASS`, or `FAIL` with the check that failed. `INCONCLUSIVE` means a condition before the checks was not met, so nothing was proven. Run `play restart` before each repeat.

**To use an adapter in your own project,** copy its plugin folder into `Plugins/` and rebuild, or its JSON files into `.pawnwire/adapters/` and restart the editor. To remove it, delete them.

## minimal

`demo.jump` names the project's own `IA_Jump`, and `demo.dilation` names the pawn's `CustomTimeDilation`. Cases then keep working when the input asset or property gets another name: only the JSON file changes.

- **Without the adapter:** both work today as `do IA_Jump` and `state pawn:CustomTimeDilation`. The alias gives a stable name, not new knowledge. The case reads the rising speed by path, `pawn:CharacterMovement.Velocity.Z`.
- **Expected:** `clock.value` 1 and `rising` about 365 cm/s.
- **Fails when** the character's Jump Z Velocity is 0 and its Custom Time Dilation 0.5: `rising` 0, `clock.value` 0.5.

## car

`car.drivetrain` answers gear, engine speed and how many wheels touch the ground. Unreal keeps them behind C++ functions, so no property path reaches them.

- **Without the adapter:** speed and position (`read p1 speed,pos`). This level's HUD also shows the gear and km/h (`read hud`), but not the engine speed or the wheels.
- **Expected:** reverse gear after 1.5 s backwards, then first gear, then second gear with four wheels on the ground.
- **Why it reverses first:** 26 m ahead the road lifts the car, in rare runs so hard that it never shifts. The run-up puts the shift before that spot. Between two gears the gear is 0 for a moment, so the case reads it well before and after the shift.
- **Fails when** Use Automatic Gears is off in the car's transmission: `second.gear` stays 1.

`car.telemetry` is the same reading as a report that the Recorder keeps, twice a second, while you record or with Full history. Read it later with Unreal closed. Each row names the pawn:

```powershell
./pw.cmd clip read ID --tracks adapters
```

> **Limit:** of a pawn that is not a walking character, a single-player clip holds only what adapters report, plus keys and log warnings. It has no movement track. Report the position in your adapter if you need it.

## combat

`combat.hit` is an event: attacker, victim, damage and whether the player gave or took the hit. A case waits for it with `adapter wait combat.hit by_player=true`. `combat.last_hit` is a fact about the enemy hit last. Its live subject is that enemy, so the handle leads on to its own values:

```powershell
./pw.cmd --pid N adapter read combat.last_hit
```
```powershell
./pw.cmd --pid N state "HANDLE:Current HP"
```

The level passes hits between Blueprints, where C++ cannot listen. But its characters then report the damage to the engine, and `OnTakeAnyDamage` tells every listener. The adapter listens on every pawn, also on those that spawn later.

- **Without the adapter:** any enemy's health before and after, with `nearby --class CombatEnemy` and `state "HANDLE:Current HP"`. That shows a loss, but not who caused it or when.
- **Expected:** one `combat.hit` with 1 HP of damage by the player, and `combat.last_hit` naming the same enemy and the same hit.
- **Fails when** the character's Melee Damage is 2: `combat.hit.damage` is 2, not 1.
- **The case needs setup** (Lab mode or the legacy setup grant, plus `--allow-setup`). The enemies appear only when the player enters an area, so it moves the player there and then beside one. It also allows two log errors that the level itself writes when an enemy appears.

### Reproduce one hit with Lab mode

The [Python example](combat/reproduce.py) is for the unmodified Combat template with WireCombat and PawnWire installed. Review the script before running it. Enable **Play and control** and **Lab mode**, then start a fresh single-player Play in `Lvl_Combat`. From the project folder, use the PID and world returned by `describe`. Replace the path to the script with your local copy.

```powershell
./Plugins/PawnWire/CLI/pw describe
py -3 path/to/examples/combat/reproduce.py PID WORLD
```

On the 5.7 Combat template, append `--relative` to the Python command. The enemy can move away from the fixed coordinates before the player arrives. This option waits through the same activation step, checks for one stationary enemy in the arena and places the player 105 cm along the negative X axis from it. It checks the enemy’s identity again before attacking. The fixed coordinates in the bundled case can miss on this template. Even a stationary enemy can move during the attack. If the case times out after the tap, inspect the receipt and start a fresh Play before trying another attack. A timeout leaves the hit unconfirmed.

The script moves the player twice, identifies one nearby enemy, checks that its HP starts at 5, writes 10 directly and taps `IA_ComboAttack` once. It checks for 1 HP of player damage to that enemy and a final value of 9. The prior hit count must be zero. This is a modified run even when every check passes.

Review the receipts in the printed folder under `Saved/PawnWire/Cases`. A timeout can follow an input that already reached the game. Start a fresh Play before another run.

> **Limits:** the training dummies and boxes of this level never report damage to the engine, so hitting them gives no event. The adapter follows one play world, so it is for one player.

A fresh agent wrote the first version from the question, the [adapter skill](../skills/pawnwire-adapter/SKILL.md) and the source of the plugin and the engine.

## strategy

`strategy.selection` says how many units are selected, how many are in the player's view and how many are both. Its live subject is the first selected unit, so its handle works in every command that takes one. `strategy.units` lists all units with both answers in one reply, at most eight:

```powershell
./pw.cmd --pid N adapter read strategy.selection
```
```powershell
./pw.cmd --pid N inspect HANDLE --report strategy.units
```

- **Without the adapter:** the number of selected units, from the HUD or `state "pc:Controlled Units.num"`. A path cannot name them or say whether they are in view.
- **Expected:** two units in view, none selected before the double click, both after it. The list shows that the level's "select all on screen" took four more units outside the view, six in total. The case does not judge that.
- **Fails when** the double-click action needs three taps: `after.in_view_selected` is 0, not 2.

> **Limit:** PawnWire presses keys and buttons but does not place the mouse pointer. In a hidden editor the click that selects one unit, or sends it somewhere, therefore hits nothing. The double click works without a pointer.

## groups

Two plugins. `Workshop` is a very small game: tools that spend resources, objects to select and use them on, all in plain C++ that no property path reaches. It knows nothing about PawnWire. `WireWorkshop` is its adapter, laid out by the **kind of evidence**: player, resources, selection, entities, events and diagnostics. It loops over the game's own lists, so it names no tool, resource or object.

In Play, **T** hovers the next object, **E** selects it, **F** uses the tool on it, **1** and **2** pick the tool and **B** builds one more object of the hovered kind.

```powershell
./pw.cmd --pid N adapter read workshop.resource name=steam
```
```powershell
./pw.cmd --pid N nearby --class Workshop
```
```powershell
./pw.cmd --pid N inspect HANDLE --report workshop.entities
```

`inspect HANDLE` of the workshop actor shows none of its lists, so this needs an adapter. `workshop.resources` and `workshop.entities` list everything, at most eight rows with `total` and `partial`. They cannot decide PASS or FAIL, so `workshop.resource` and `workshop.entity` read one by name or ID. The case uses the facts and the event `workshop.event`.

- **Expected:** the press spends 10 steam and takes 25 health from `crate-1`, with one `crushed` event.
- **Fails when** the press costs 20 steam: `after.value` is 80, not 90.

**Try a new item.** Add one row to each of three lists in `AWorkshop::AWorkshop` in `Workshop.cpp`, rebuild and read the groups again. The adapter is not touched:

```cpp
{TEXT("magnet"),TEXT("charge"),TEXT("pulled"),20,0},    // Tools
{TEXT("charge"),60,60},                                 // Resources
{TEXT("coil"),80,0},                                    // Kinds
```

Key **3** then picks the magnet, the coil is the third object, `charge` is in the resources, and a use reports a `pulled` event.

The [adapter skill](../skills/pawnwire-adapter/SKILL.md#group-by-kind-of-evidence) has the rules and a companion to start from.

## Temporary Workshop crate

Use [lab/crate.pw.json](lab/crate.pw.json) with [lab/crate.setup.json](lab/crate.setup.json) and the Workshop and LabWorkshop plugins in the disposable Third Person project. The control selects a new crate. The main variant damages it. Both verify removal. See [managed setup](../docs/cases.md#guard-a-starting-state-and-remove-temporary-actors) for the commands and limits.

## Other files in this folder

**These two do not run on the example projects.** They use no adapter.

They are working cases for PawnWire's own test project, `WireTest`. They need objects that only its test code spawns, and setup access. [Running playtests](../docs/dev/playtests.md) says how to make and open that project. `py -3 -m tests.warm scenario_live` then runs both.

- [cases/panel.pw.json](cases/panel.pw.json) saves and restores the player's position, drags a panel with the mouse while other input overlaps, and checks that a point of the panel moved by more than 30 cm. Then it undoes the drag and checks that no measurement of the shape differs from before by 4 or more.
- [cases/projectile.pw.json](cases/projectile.pw.json) follows a moving component from launch to its end, and checks that it covered over 2990 cm without a lost sample.
