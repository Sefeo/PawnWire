# Multiplayer PIE case JSON · version 2

Save one object as `NAME.pw.json` (up to 64 KiB). Read `./pw.cmd describe --peers` for the actual roster, roles and action names when PIE is available. Authoring is offline. Running a case drives players and writes a receipt. Start the players with `./pw.cmd play start --players 2 --server dedicated` (1–4 players, `listen` or `dedicated`). Use `./pw.cmd case NAME.pw.json --output NEW.json` with a fresh path. No variants or frame capture in v2.

## Discover and arm a multiplayer fixture

Use `./pw.cmd describe --peers` for both input actions and multiplayer adapters. `./pw.cmd adapters` also returns the event and fact signatures. Check `status`, `meaning`, `fields`, `args`, `watch` and `query`. Registration does not guarantee the selected world will emit an event.

If authorized, select a name in `fixtures.available` and use the advertised controls. For example, `./pw.cmd fixture duel --allow-setup` arms one round on a supported two-player test host. Start stationary. Check `fixtures.active`, `attempt_id` and `decided` before driving. Each activation resets the decision and creates a new attempt. Run the event case on the same PID and target. Network emulation still needs its own authorization. A missing fixture catalog can indicate an older host.

Parallel receipts include `identities` at submission. Match `WorldId`, `peer`, owner `seat`, `NetRole` and `NetGUID` for every `verified` row. A dedicated server with two clients has six rows. Pending rows do not prove replica identity.

## Minimal verification case

This example expects two dedicated-server clients with a two-axis IA_Move. It verifies that client 1 moved on the server. Add checks for other recipients as needed.

```json
{
  "version": 2,
  "mode": "verify",
  "timeout_ms": 5000,
  "topology": {"server": "dedicated", "players": 2},
  "phases": [{
    "id": "move",
    "ready_ms": 1500,
    "max_skew_ms": 20,
    "max_late_ms": 60,
    "parallel": [
      {"peer": "@c1", "steps": ["do IA_Move --value=0,1 --ticks 18"]},
      {"peer": "@c2", "steps": ["do IA_Move --value=0,-1 --ticks 18"]}
    ]
  }],
  "observe": [
    {"id": "server", "peer": "@s", "motion": "pawn(@c1)", "point": "root", "NetRole": "Authority"}
  ],
  "checks": [
    {"id": "moved", "track": "server", "within_ms": 1000, "displacement_cm_min": 5}
  ]
}
```

## Fields and limits

- Use `verify` with checks or waits, or `explore` for observation alone. Set `timeout_ms` to 100–30000. Optional `topology` matches the exact server type (`listen` or `dedicated`) and playable seat count. On listen, `@c1` shares the authority world with `@s`. Drive seats only.
- Only the seats a case drives or watches must be ready. Others may be dead, spectating or joining. A refusal is `peers_not_ready`, with each seat's reason in `seats`. `ready_ms` also waits for the copies which motion observers watch. One still missing then is `replica_unavailable`, with `copies`.
- `allow_errors` excuses expected errors, with the [version 1 rules](state.md): up to 8 entries of `category` and `contains` (8 to 256 characters).
- Optional `require` is an array of ownership checks like `{"peer":"@c2","subject":"p1","owned":true,"NetRole":"AutonomousProxy"}`.
- Use exactly one phase. Supply both timing limits in ms (0–1000 each). Optional `ready_ms` is 0–5000 and `join` is always `"all"`. Use 1–4 distinct seats, each with optional `offset_ms` and 1–8 step strings. Steps run in sequence within a seat.
- A lane stops when its pawn dies or is replaced (`pawn_gone`), its player leaves (`player_left`), a mapping it uses changes (`mapping_changed`) or its console opens. Others continue, and receipts list `stopped` seats. Add `"follow_new_pawn": true` to a lane to continue with the respawned pawn. In a plan write `@c2 follow [...]`.
- Examples include `do IA_Jump --tap`, `key F`, `key Q --seconds .9`, `wait .25`, `mouse -2 1 --ticks 8` and `stroke 2,1,5/1,-2,4 --hold LeftMouseButton`. Avoid combining a raw key and its mapped action on one seat.
- Use unique observation IDs and unique check IDs. Choose motion or events for a case. A motion observer names the viewing peer and the pawn owner separately. Typical roles are Authority on the server, AutonomousProxy on the owning client and SimulatedProxy on another client.
- A motion check reads the first pawn of its track. Add `"pawn": "respawned"` to require the movement from the pawn that replaced it. Its `within_ms` is up to 30000 from the start of the run. The run also watches for the longest `within_ms` after the lanes finish, so `timeout_ms` must cover the lanes' time plus that. Input that did not all arrive limits the verdict: see [Lanes which lost input](#lanes-which-lost-input).
- To check convergence, add a second motion observer named `remote` for the same pawn on `@c2`. Add `{"id":"sync","converge":["server","remote"],"after_join":"move","within_ms":1500,"hold_ms":200,"max_gap_ms":60,"tolerance_cm":10}` to checks. A gap over `max_gap_ms` starts the `hold_ms` again, and a FAIL needs the whole window without one. `sample_gap 64 ms at 2310 ms` in `check_notes` names the widest one, also on a PASS. When neither pawn ever moved more than `tolerance_cm`, the answer is INCONCLUSIVE `nothing_moved`.
- For events, replace motion observers with entries like `{"id":"hit","peer":"@s","event":"demo.resolved","actor":"@c1","target":"@c2"}`. Actor and target are optional. Use installed world-safe adapter events. Anchor a check to the first input with `{"id":"decision","event":"hit","after_input":"@c1","within_ms":700,"count":1,"where":{"result":"blocked"}}`.
- For a second observer named `seen`, use `{"id":"receipt","event":"seen","after":"hit","match":["attempt_id","result"],"within_ms":250,"count":1}`. Reference earlier observation IDs, one count check per observer. Counts are 0 or 1. Ordering uses `{"id":"order","before":"hit","then":"seen"}`. Keep the longest chained window within 3000 ms.

## State checks and waits

A check with `path` reads replicated or local state. Paths name a subject: `pawn(@cN)`, `ps(@cN)`, `gs`, `gm` or `actor(NAME)`, with a machine before the slash (`@s` when left out). Try a path with `./pw.cmd read` or `./pw.cmd compare PATH` first. State checks can sit beside motion or event checks.

```json
{"checks": [
  {"id": "hurt", "path": "@s/pawn(@c2):Health", "cmp": "<", "value": 100, "within_ms": 2000},
  {"id": "seen", "path": "pawn(@c2):Health", "agree": ["@s", "@c1", "@c2"], "within_ms": 2000},
  {"id": "scored", "path": "@c1/gs:Score", "changes": true, "within_ms": 2000},
  {"id": "no_copy", "path": "@c2/actor(BP_Ghost_C_1)#exists", "cmp": "=", "value": false, "within_ms": 1000}
]}
```

- Give exactly one of `cmp` with `value`, `changes: true` or `agree` (two or more machines, with a path that names none). The result must hold within `within_ms` and stay for `hold_ms` (500 by default). Together they allow 30000 ms, and a case reads up to 16 paths. `within_ms` counts from the start of the run, not from the input.
- `#exists` = false for a thing that was there at the first reading means that it goes away. For one that was never there it must stay away the whole time, and if the server never had the name (a typing mistake?) a client's check is INCONCLUSIVE `never_seen`, while a check on `@s` passes with that note. An actor is looked for by name every 200 ms, so one that lives for less can be missed.
- `"pawn": "respawned"` checks the pawn which replaced the first one, on every machine the check names. Without it, `cmp`, `changes` and `#exists` are answered by what was read before the first pawn was replaced or its player left, else INCONCLUSIVE `pawn_gone` or `player_left`.
- On a `pawn(@cN)` path, `agree` also needs every machine to show the same pawn. Equal values on an old and a new pawn do not count. `agree` is INCONCLUSIVE `player_left` if a player of its machines left during the run, `arrived_late` if no machine had a value until after `within_ms`, and `still_differs` if a difference began too late to be judged.
- A value that machine is not meant to receive, or a copy that never arrived, gives INCONCLUSIVE with the reason in `check_notes`. A value that arrived and never matched gives FAIL. `explain` says why machines differ. A value that machine is never sent can still fail a check if it is equal again at the end, and fail a wait.
- A `cmp` or `#exists` = true check which held from the first reading passes with the note `already_true`: the input may have had no part in it. A wait met at its first look has the same note.
- On a listen server `@s` and the host's own seat are one world. An `agree` or `converge` whose machines are only those two is refused before any input with `same_machine`.
- A condition with a value of the wrong type is only noticed once its object exists. Texts are compared by their first 160 characters.
- A step `until 'PATH<value' [within=seconds]` waits in its lane before the next step. It is judged as the check `until @c1[0]`, so a case may hold waits and no other check. A value which may already be there before the step starts belongs in a `cmp` check, which watches from the start of the run. A wait on `pawn(@cN)` ends `pawn_gone` when that pawn is replaced, also `until 'pawn(@c2)#exists=false'` read on another client, which can end so before that client's copy has gone.

## Lanes which lost input

A lane that `stopped`, or had a step `cut`, did not send all its input. Then a FAIL stays only if the check saw the fault itself:

- `agree`: two machines showed different values without a break, for longer than `within_ms` or for `hold_ms` up to the end of the run.
- `#exists` = false: the thing was absent at the first reading and appeared later.
- Events: more matching events than `count`, a wrong value in `where`, or both events in the wrong order.
- `converge`: at least one of the two pawns left its first place.
- Movement: the pawn's own player was sent input and lost none of it.

A PASS stays only if the check saw something change. An event with `count: 0` never does, nor does a value which was right from the start. Every other check is INCONCLUSIVE with `lane_stopped`, or with the pawn's own stop reason for `converge` and movement. A wait which ran out is INCONCLUSIVE `lane_stopped` when it never began or when another lane lost input.

## Dropped server calls

`dropped_calls` lists server calls which Unreal logged as dropped (the client does not own the actor) during the case, with `advice`. They change no verdict. Iris logs them at a level PawnWire does not take, so there the reply says `"dropped_calls_unavailable": "iris"`.

## Optional network setup

Omit setup for inherited conditions. For an authorized disposable fixture, add this top-level field. Give one profile per sender, with **all four fields**, even for lag alone. Add a second entry for `@s` to slow both directions.

```json
{"setup":[{"peer":"@c1","outbound":{"NetPktLag":80,"NetPktLoss":0,"NetPktDup":0,"NetPktOrder":false}}]}
```

Lag is 0–2000 ms. Loss and duplication are 0–100 percent. Order is boolean. Enable at most one of lag, duplication and order. Use a remote client or `@s` for all server connections. The listen host has no local uplink. Ask the user to enable **Lab mode** under **Tools > PawnWire > Live access** with **Play and control**, or use the authorized `-PawnWire -PawnWireDrive -PawnWireSetup` launch flags. Both routes need `--allow-setup`.
