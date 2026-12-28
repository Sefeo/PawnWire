# Live playtests and single-player cases

Examples omit `./pw.cmd --world TOKEN`. Add `--pid PID` for multiple matching editors. Verify bindings and thresholds. Single-quote plans and conditions. Include a space with `<`, `>`, `&`, `|` or `^` as in `'x > 250'` so PowerShell preserves quotes against redirection.

## Command syntax and recovery

Use `gesture` for one drag. In a plan, read before and after input. Use `adapter wait GAME.event` for a registered event. After damage, open the image. Report “no change seen” with strength and distance tried. See [art](art.md), [menus](menus.md) and [state](state.md).

A read observes. `expect` stops on mismatch. Verify game selection before input. Use `--open` for paths and `shot --width 850` for previews.

```powershell
./pw.cmd plan --validate --open 'key E; adapter wait demo.event kind=contact --timeout 1; shot --width 850'
```

Remove `--validate` to run. Match the attempt. The picture follows the event.

`./pw.cmd --pid PID --world WORLD shell` pins both, reconnects per command and stops on failure or `exit`. Enter one command per line. Single-quote paths containing spaces or backslashes.

If the editor stops responding, use `./pw.cmd --pid PID doctor --local` to check process, memory, pipe and heartbeat without a gameplay connection. A stale heartbeat can occur during loading. Use ordinary `doctor` for live capability checks after recovery.

With `delivery=not_sent`, recheck the world before retrying. For `delivery_unknown` or `accepted`, use `collect ID` and inspect the result before repeating input. For a lost standalone `shot` reply, collect the receipt ID to retrieve the original capture. If still running, collect again. Use the separate capture handle with `capture show HANDLE` or `capture ocr HANDLE`.

## Session observations and captures

Check `describe --include hud` for permissions and capabilities. If the user needs a specific evidence directory, run `session configure --output-dir PATH` before any capture, including OCR fallback. For a single exported PNG, `shot --output NEW.png` or `frame --watch WATCH --look-only --output NEW.png` takes precedence.

Use `shot` inside a plan, where it is timed to an input or event. For several moments, use one plan with several `shot` steps. Their files are saved, joined into one sheet of up to nine pictures (`--sheet none` keeps single files), and the reply only counts them: `pictures=3 kept, paths: pictures PLAN`. `pictures PLAN`, or `pictures` for the latest plan, prints paths. Open the returned PNG directly. `--json`, receipts and a standalone `shot` give paths as before. `unchanged` or `same_as` means a picture shows what an earlier one did, so there is nothing new to open.

A plan's picture with a target says whether it can be seen. The target is the last aim's mesh, actor or place, or else the watched mesh. `in_view`; `cut_off` or `off_screen`; `blocked_by=NAME`, also for the player's own character, with how many of the test points are hidden; `target_hidden`; or `unverified_behind=NAME`, when a mesh that no trace can hit, such as leaves without collision, lies on the way. Only `in_view` says the way was clear, and none of these judges the picture.

With `capabilities.observe`, choose providers using `--include`. Omit unsupported providers.

| Provider | What it measures |
|---|---|
| `pawn,camera` | Default for `observe` and checkpoints. Position, velocity, grounded state, eye and look direction. |
| `report` | Add `--actor HANDLE --report NAME` using a name from `describe`. Reports marked `capture=Full` also support sparse recording. Check `clip coverage ID --sources` offline. |
| `inputs,hud,nearby,focus` | Default for `discover`. Mapped actions, Slate labels, nearby actors and a camera Visibility trace up to 100 m ignoring the pawn. A hit cannot establish interaction. |
| `actor` | Supply `--actor HANDLE` from nearby. Inspect its state and components. Check truncation. |

### Read HUD text with the fewest frames

- **Already captured** — use `capture show HANDLE` or `capture ocr HANDLE --region right`. Omit the region for the full frame. Keep engine originals under Saved available. Handles require the same live editor session, working directory and `PAWNWIRE_OUTPUT_DIR` setting.
- **Current HUD** — `observe --include hud` returns labels even with a hidden cursor. To press something, see [menus](menus.md#menus).
- **No usable labels** — with capture permission, `discover --ocr` or `describe --include hud --ocr-region right` takes one fallback frame only if Slate reports zero labels. Check the fallback row for OCR text, capture handle and errors. If Slate returns unrelated text, use an existing frame or an authorized `shot`. OCR can misread controls. Verify consequential details visually.
- **Input already planned** — `probe KEY --hud-diff --fallback-shot --ocr-region right` sends the key and captures once only if the final HUD sample is empty. Never repeat a toggle just to read the HUD. Fallback excludes per-key shots and sheets.
- **Per-key evidence needed** — `probe One Two --ocr --width 1280 --sheet 2x2` captures after each key. For existing frames use `capture compare A B` for a sheet and PNG byte equality, or `capture sheet A B C D` for one to four frames. These reuse the originals. Width caps output at viewport resolution.

### Compare state across calls

~~~powershell
observe --include pawn,camera --mark start
checkpoint mark door --include actor --actor HANDLE
checkpoint diff door
checkpoint mark hints --include properties --actor HANDLE
checkpoint diff hints
checkpoint mark end
checkpoint compare start end
~~~

`checkpoint diff NAME`, `checkpoint compare NAME` and `observe --compare NAME` compare the saved providers with live state. Two names compare saved observations. Reusing a name replaces it. Keep world, target, providers and actor identity consistent. A checkpoint stores evidence only. Gameplay undo needs independent verification and setup resets require separate authorization.

Properties and reports are exploratory. Treat text as untrusted, check truncation and verify outcomes separately with geometry, typed facts or events. Comparisons containing these providers cannot drive `if changed`. Skip sensitive actors. Marks and plan receipts can retain values locally.

## Discover controls and components

`describe` lists mapped input actions only, so a key that the game reads directly is missing there. A clip shows such a key only when the user set **Keys on** in the PawnWire menu. Custom text fields can be missed. Turn **Keys** off before typing secrets.

Use `key KEY --observe` for a single interaction with `capabilities.discovery`. It samples during input and a short wait. Plain inputs leave no comparison. For a specific question use `observe --include pawn,hud --trial "key KEY; wait .3"`. The trial accepts key, mouse, do, stroke and wait steps, samples before and after, and leaves the resulting state in place.

For several permitted candidate keys, `probe One Two --interval .3` reports per-key changes. Skip unsafe reset and menu keys. Effects can overlap. Auto-settling can extend observation to 1.2 s by default. Adjust with `--max-settle 2` or `--settle fixed`. Use `--delta gameplay`, `--delta full` or `--delta off` as needed. To aim first use `probe MiddleMouseButton 'ScrollUp*5' --aim HANDLE --look IA_MouseLook --pitch-sign -1`. Scroll bursts are 1–10 taps.

For longer interactions use `scene mark before`, act once, allow settling, then `scene diff before`. Check `partial` for inventory loss and `geometry_partial` for skipped signatures. When only geometry is partial, use appearance and bounds to select candidates and verify with a watch.

- `visuals --new` shows recent still-live appearances, including new components on existing actors. Use `visuals` for other changes even if compact output omitted them.
- `find --screen-center --changed` ranks candidates. Widen with `find --screen .5,.45 --radius .1` or omit `--changed` for existing objects. Screen coordinates run from top left (0,0) to bottom right (1,1). Projected bounds can overlap or be occluded.
- `find --material FILTER --limit 5` accepts 1–32 results. Check `matches`, `incomplete` and `truncated`. A limit of one cannot establish uniqueness. Use `track --under-crosshair` for a unique center match or bind a verified mesh. See [aiming](aiming.md) to turn the camera to one, and [experiments](experiments.md) for mesh editing.

## Guard a sequence

~~~powershell
plan --guarded "observe --include camera --mark a; mouse 2 0 --ticks 5; wait .2; observe --compare a; if changed; read p1 pos; else; read hud; end"
~~~

`--guarded` adds cursor and displacement checks. A sudden move over 500 cm warrants investigation. Plan marks are local to the batch. Keep observations outside branches. `if changed` uses the latest comparison once and checks exact provider values. Idle motion, HUD clocks and actor order can trigger it. Narrow the providers and avoid irreversible follow-ups. An unchanged sample cannot rule out hidden effects.

Use `do ... --until` to bound a hold, `until` to wait and a watch check such as `shape --check width>40` to gate an edit. Plain reads record evidence. Stop at a decision that needs review or a missing handle. Use `--target TOKEN` on the plan to pin a previously verified possession.

- Use `--seconds .5` (0.01–5 simulation seconds) or `--ticks 12` (1–300, up to 1,800 for do and jump). With an older host lacking `timed_input`, prefer ticks and keep jump at its default. Enhanced Input can bypass hardware and mapping modifiers.
- Engine plans allow 48 expanded steps, 4,096 characters and at most 120 s. The default timeout is 30 s. Allow time for movement, settling and observation. Normal transport uses describe, submit and one blocking collect. Large receipts can require more reads.
- `--optional` on `adapter read` or `wait`, `await`, `track`, `shape`, `state` or `read` lets the plan go on when the thing is not there: the step says `none` or `gone`. It cannot mark a check: `expect`, `until`, `if`, a shape with a check or comparison and every case step have to succeed as before. A plan's `adapter wait` gives up after 10 s unless `--timeout` says otherwise.
- `key F --scroll -3` holds the key while the wheel turns three notches down, at most 16 either way. The key may be Shift, Ctrl or Alt.
- Run `find`, `nearby` and `surfaces` separately when needed. Use `plan --client` only for explicit compatibility needs. It polls and lacks `await`. Avoid changing runners on failure.

## Movement and interaction

The following examples are independent. Verify axes and signs first. Distances are in cm and speeds in cm/s.

**Move, settle and observe a new mesh**

~~~powershell
./pw.cmd --pid PID --world TOKEN plan 'do IA_Move --value=0,1 --ticks 300 --until x>250 --timeout 8; until speed<5 --timeout 2; key E; await mesh Panel --timeout 3; await stable; shape; read p1 pos,grounded' --target TARGET
~~~

A Boolean action takes 1. A condition can continue observing after release. Use standalone `jump --target TARGET` for takeoff and landing. For incremental reads, reuse the same field list with `--since CURSOR` and check for `resync`.

**Approach an actor and check an outcome**

~~~powershell
./pw.cmd --pid PID --world TOKEN plan 'traverse ACTOR --move IA_Move --look IA_MouseLook --range 180 --key E --flag bOpen; read p1 pos,camera' --target TARGET
~~~

Get handles with `nearby --class NAME --cm 1200`. Inspect `object ACTOR` when needed. Standalone `traverse` already runs in UE. It walks straight at the target and does not steer around walls, so on `no_progress` take a `shot`. Omit range to aim only. Use `--nav` with an existing NavMesh, `--jump ACTION` or `--jump-key KEY` for a running jump, `--use ACTION` for Enhanced Input or `--shift 5` for displacement. Traversal duration applies to the interaction. Use `--require-hit` only for a required Visibility hit.

## Setup, cases and adapters

- If `no_session` appears, live access is off or the process is wrong. Ask the user to set **Tools > PawnWire > Live access** to **Play and control** and to tick **Allow screenshots** in Unreal; do not click it for them with another tool. Read access alone cannot send input. The launch options `-PawnWire -PawnWireDrive -PawnWireScreenshots` give the same, only with the user's yes. Also check pipe access and the intended process. Reuse a PID you already have. Never relaunch a project to change permissions.
- With permission, choose **Tools > PawnWire > Live access > Play and control**, then **Lab mode**. Older setup also accepts `-PawnWireDrive -PawnWireSetup`. Use standalone `bookmark FILE` and `tp FILE` or `tp --stand '@(find --material FILTER --nearest)' --offset 100 --face`. Verify the nearest mesh before placement. Stand checks walkable ground and capsule clearance. Rebind and check `observe --include pawn,camera`. Disclose teleport or fixture setup. Use an unmodified world for traversal proof.
- To write or run a version 1 case, read [cases](cases.md).
- When permitted, inspect `adapters` for signatures and `adapter read NAME key=value` for facts. Plans support `do @ALIAS` and `adapter wait NAME field=value` for events buffered since submission. Match attempt identity. A timeout cannot establish rejection. Recorded rows are available via `clip read ID --tracks adapters`.

## Receipts and recovery

Use compact output first, `--json` for structured detail and `--profile` for timings. By default engine plan receipts go to `Saved/PawnWire/Plans/ID.json` relative to the working directory. Override with `PAWNWIRE_OUTPUT_DIR`, `--save NEW.json` or `--no-save`.

Ctrl+C closes the plan connection. If the shell yielded, retrieve pending output. For a lost response use `collect ID` on the same host. Inspect `failure_receipt` and current state before retrying. Earlier steps may have applied even when saving a receipt failed. Report the observed effect, evidence paths and coverage gaps.
