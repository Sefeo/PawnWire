# Multiplayer

An agent can start a listen or dedicated server with several players in one editor, drive each of them, compare what each machine sees, and check a claim such as "the server accepted the hit and the other client showed it".

**Supported [within limits](limits.md#multiplayer):** one editor process on a [matching Win64 engine](install.md#choosing-an-engine), up to three players with one local player each, and the older replication system. A fourth player and Iris are a preview.

## Your first session

In the editor's Play settings, leave **Run Under One Process** on. Each player needs a replicated pawn and Enhanced Input. Set **Tools → PawnWire → Live access → Play and control**, then:

```powershell
./Plugins/PawnWire/CLI/pw play start --players 2 --server dedicated
./Plugins/PawnWire/CLI/pw describe --peers
```

`--players` (1 to 4) and `--server` (`listen` or `dedicated`) go together. A listen server's host counts as a player. Your own Play settings stay as they are.

## Seats

`@s` is the server and `@c1`, `@c2` are players. `p1` is the pawn of the player you ask. On a listen server `@s` and `@c1` are the same world, so there is nothing to compare between them. A player keeps a seat while it has no pawn.

`describe --peers` says which seats are ready. A seat that is not gives a `reason`:

| `reason` | Meaning |
|---|---|
| `joining` | No player controller or player state yet |
| `no_pawn` | Dead, spectating or waiting to respawn |
| `identity_pending` | The server's copy of the pawn is not matched yet |
| `pawn_not_replicated` | The pawn does not replicate |
| `paused`, `console_open`, `split_screen` | As named |

The reply's top-level `reason` says why the whole session is not ready, such as `separate_process` or `too_many_players`.

## Drive the players

A plan drives players side by side, each in its own lane:

```powershell
./Plugins/PawnWire/CLI/pw plan 'parallel skew_ms=20 { @c1 [do IA_Move --value=0,1 --ticks 12] | @c2 [do IA_Move --value=0,-1 --ticks 18] }'
```

Use `do` for a mapped input action, with the names from `describe`. Use `key`, `mouse` or `stroke` for gameplay that reads the player controller directly. These skip the operating system, UI widgets and custom `InputKey` overrides, so they cannot click anything. Keep your own input off the players being driven. Nothing drives while a text box has the focus, and a screenshot or HUD read of a player who is typing is refused as `private_input`. The [multiplayer skill guide](../skills/pawnwire/references/multiplayer.md) has the syntax.

`nearby`, `inspect`, `ui`, `read hud` and `shot` take `--peer @c2` to look at one player's window. A dedicated server has none.

## Compare what each machine sees

```powershell
./Plugins/PawnWire/CLI/pw compare 'pawn(@c2):Health' --seconds 3
```

`compare` shows each machine's value, whether they agree and, over a time window, when each was first seen to change. Values are read between ticks, so a brief change can be missed. A difference comes with a reason:

| `reason` | Meaning |
|---|---|
| `not_replicated`, `actor_not_replicated`, `component_not_replicated` | It does not replicate, so each machine sets its own |
| `owner_only`, `skip_owner`, `only_simulated`, `only_autonomous`, `initial_only`, `never_sent` | The replication condition does not send it there. Expected |
| `server_only`, `only_relevant_to_owner` | That machine is not meant to have the actor. Expected |
| `changed_here` | A client changed it and the server did not. Needs `--seconds` |
| `actor_dormant`, `not_present` | Dormant, or no copy there |
| `game_condition` | A condition the game sets while it runs |
| `cause_unknown` | Declared replicated and still different |

With Push Model on, a difference can also suggest `never_marked_dirty`. With Iris, `NetGUID` reads `iris:N`.

A lane can wait for a value before its next step, with `until`. Waiting on a value that the lane's own player cannot see is test coordination and is marked `coordination`.

`dropped_calls` lists server calls that Unreal logged as dropped because the client did not own the actor. They change no verdict. With Iris PawnWire cannot list them and says `"dropped_calls_unavailable": "iris"`; `Log LogNet Verbose` shows them in Unreal's log.

## Deaths, respawns and joining

A plan keeps running through an ordinary match. Only the lane concerned stops:

| `stopped` | When |
|---|---|
| `pawn_gone` | The pawn was destroyed or replaced. Its input is released and never sent to the new pawn |
| `player_left` | The player disconnected |
| `mapping_changed` | A mapping the lane uses changed |
| `console_open` | The console opened on that screen |

A lane can opt in to carry on with the new pawn. A lane that lost input limits what a check can say: a fault it saw stays FAIL, and a success counts only if the check saw something change. Otherwise the result is INCONCLUSIVE. See [the rules](../skills/pawnwire/references/multiplayer-cases.md#lanes-which-lost-input).

## Repeatable cases

A version 2 case holds the lanes and the checks, and gives a verdict. Start from [replicated motion](examples/replica-motion.pw.json) or [a duel with correlated events](examples/pvp.pw.json), and follow the [case syntax](../skills/pawnwire/references/multiplayer-cases.md).

```powershell
./Plugins/PawnWire/CLI/pw case docs/examples/replica-motion.pw.json --output Saved/motion-01.json
```

One run holds up to four lanes of eight steps, watches 12 event sources and keeps 24 events. Those two example paths are in a checkout of this repository. Both expect their own test games: copy one and use your project's actions. Each run needs a new output file.

`check_notes` says why a verdict is what it is:

| Note | Meaning |
|---|---|
| `already_true` | It held from the first reading, so the input may have had no part in it |
| `never_seen` | The server never had what an absence check named, perhaps a typing mistake |
| `lane_stopped` | A lane lost input, so the check could not tell |
| `sample_gap N ms at T ms` | A convergence check met a gap in its readings |
| `arrived_late` | No machine had the value in time |
| `nothing_moved` | Neither pawn moved, so convergence shows nothing |
| `same_machine` | Refused: `@s` and the host's own seat are one world |

## Server decisions and network fixtures

To check what the server decided, your game needs [adapters](adapters.md). Set `FCapability::bMultiplayer`, look only at the world you are given, and give every row the numeric PlayerState IDs of who acted on whom and an attempt ID that stays the same from prediction to decision. [PeerFixture.inl](../tests/native/Bridge/PeerFixture.inl) is an example.

A case can add lag, loss, duplication or reordering to what a player sends. Select **Play and control** and tick **Lab mode** under **Tools > PawnWire > Live access**, or launch with `-PawnWire -PawnWireDrive -PawnWireSetup`. The case also requires `--allow-setup`. PawnWire restores the prior network settings afterwards. A listen host has no network path of its own. The receipt reports the configured settings. It does not measure delivery. Single-player setup commands remain unavailable in multiplayer.

## Recording a multiplayer bug

Press **F9** or the **Save** button for your chosen window while you play, as in [record a bug](recording.md). Custom lets you select peer movement and peer actions separately. A longer requested window cannot extend a shorter peer buffer. One clip can hold several players, so review the whole clip before you share it. `clip summarize ID --peers @s,@c1,@c2` shows the players side by side. Turn **Keys** on to hold each player's key presses. Custom text fields can be missed. Turn **Keys** off before typing secrets. Exclude the `keys` track to keep them out of what you share.

A peer's `up` without a preceding `down` can mean the key was already held when the clip started. Peer keys have no held-at-start list. If history was off before Record, the release can also be missing.

Sampling runs between ticks and cannot rebuild every physical event. Game-specific events are captured while an instrumented plan runs, not continuously while a person plays.

## Limits

What was tested, what was not, and what is known to go wrong: [multiplayer limits](limits.md#multiplayer).

## Validation

The runs and measurements are in [what was tested](validation.md#multiplayer).
