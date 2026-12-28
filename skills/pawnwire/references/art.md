# Art questions

Prefix `./pw.cmd --pid PID --world TOKEN`. Verify keys; `E` is an example.

| Question | Start with |
|---|---|
| Looks or colour? | One `shot` only |
| Which effect, and whose? | `find --fx NAME` |
| Late, cut short, or doubled? | `plan --art --delta off "key E; wait 1"` |
| Wrong place or size? | Same. Read `offset_cm`, `scale` on `activated`; for movement add `--pose hand_r --attachment NAME` |
| Did the material change? | `plan --surface player --params "NAME" --delta off "key E; wait .2"` |
| Hard to read? | `plan --sheet 2x2 --crop auto --context --delta off "key E; await fx NAME; wait .05; shot"` |
| Do takes differ? | The timeline, then `sheet-compare` |

**Open the image before judging appearance.** Time casts without a shot.

## Timeline

Another actor: `--art-owner HANDLE --art-fx NAME`, handle from `find`.

- Times the montage, two effects present at start, and new ones as `first_seen`, up to `within_ms` late. `unattributed`: cast unknown.
- `activated` shows only changes since then. Activation is not visible light.
- `#n` counts. `before_arm` was already playing; `ambiguous` is unattributed.
- `completed` may trail `deactivated`; no end does not mean still running.
- `removed`: destroyed early. Meshes are not effects.
- Check `coverage`. On `more_fx` or `more_spawned`, add `--art-fx`. With a gap, absence proves nothing.

`await fx NAME` or `await montage [NAME]` takes one event since the latest input (`--timeout` 3, max 10); not in `if` or `probe`. On `event_timeout` read `note`. `late_ms`, `since_event_ms` are simulation time.

`--crop auto` boxes the player and bound effects; read `crop_note`. On `fx_bounds_ignored` it follows the player only; keep `--context`.

## Pose

`--pose`: 1–4 bones or sockets, player space unless `--pose-space world`. Check `status` (`no_fresh_pose` is no data), `binding_lost`, `skipped`, `max_gap_ms`. `attachment` distances include inactive time. Read `pose-compare A.json B.json` `warnings`.

## Surfaces

`--surface HANDLE|player --slot N`, up to eight `--params`; none lists names. Check `binding_lost`, `material_lost`, `unavailable`. `after` means a new material; `during` is a change now over. Pixels can change under the same texture name.

## Images and receipts

`sheet-compare --a A.json --b B.json --crop L,T,R,B --output NEW.png`. Read `warnings`.

Receipts: `Saved/PawnWire/Plans/ID.json`, `ID` from line one; `PAWNWIRE_OUTPUT_DIR` moves them. `--no-save` keeps none. `--json` has everything.
