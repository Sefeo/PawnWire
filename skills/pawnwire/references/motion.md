# Motion and interception

Run these commands with the verified PID. Substitute live handles and observed bindings.

- **Moving targets** require `capabilities.motion`. Use `motion scan --include spawned --seconds 2` or `plan 'motion arm r --mesh HANDLE --point bounds; key Q; motion report @r --tail .4'`. A moving child can have a stationary owner. Inspect `motion show RUN_ID --events` before the next arm replaces raw evidence.
- **Track or react** with `plan 'motion arm t --actor HANDLE; follow @t --seconds 2'` or `plan 'motion arm t --actor HANDLE; engage @t --mode projectile --speed 6000 --key L'`. Engage returns the summary. For melee use `--mode melee --preset slice` with measured numeric values from `.pawnwire/motion.json`. Check camera and facing separately. Input delivery alone cannot verify a hit.

## Select and wait

Select with `--actor HANDLE`, `--actor p1`, `--mesh HANDLE` or `--class TEXT`. Narrow a search with `--tag`, `--owner p1`, `--cm` (default 5000) and `--include existing|spawned|existing,spawned`. Measure the root, or add `--point updated` for the movement component's target, `--component NAME`, `--point bounds` or `--socket NAME`. Prefer a collision component. Mesh bounds move with animation. Waits and control need one match: use `--pick first` only when the order is intended.

- `await motion @r --event launch` also finds events from before the wait, back to the arm. Events: spawn, launch, approach, crossing, contact, overlap, bounce, projectile_stop, stop, destroy and lost. A missing callback does not prove a miss.
- `await motion @r --check closing>100` checks a live value: speed, closing, distance, closest, peak, path or age_ms, in cm, seconds and cm/s. Set `--timeout`.
- Launch is the first interval at `--launch` (100 cm/s). Crossing means entering a sphere around the player (`--radius 180`). Gaps above 150 ms and jumps above `--max-speed` (100000 cm/s) reset the estimates.
- Keep a capture short: 32 candidates, 12,000 rows and two runs, the current and the one before. Narrow the filters if rows were dropped. Page with `motion show RUN_ID --index 0 --cursor NEXT`.

## Aim and act

```powershell
./pw.cmd plan 'motion arm t --actor HANDLE; motion predict @t --mode projectile --speed 6000'
./pw.cmd plan 'motion arm t --actor HANDLE; engage @t --mode projectile --speed 6000 --delay-ms 60 --key LeftMouseButton'
./pw.cmd plan 'motion arm r --class Rock --include spawned; engage @r --start-key Q --mode melee --windup-ms 95 --active-ms 60 --reach 180 --key L'
```

`motion predict` computes without looking or pressing. `engage` taps its key once. Bound each step with `--seconds` or `--timeout` (default 3).

| Control | Behavior |
|---|---|
| Camera | `--look IA_MouseLook --pitch 1 --gain .45 --cap 5 --degrees 2`. Use pitch −1 when the view moves the wrong way. `--height` offsets in cm. Look and fire pause behind an obstacle, and a loss beyond `--grace-ms 200` ends tracking. |
| Timing | `--delay-ms` aims at the expected action time. `--min-speed` holds fire before launch. `--max-error` limits the last prediction's error in cm. `--horizon` caps flight time in seconds. |
| Ranged | Hitscan by default. Projectile mode assumes constant speed, with `--inherit` for a share of the shooter's velocity. The origin is the camera, or a player mesh socket with `--muzzle NAME`. |
| Melee | The target must be within reach during the active window. `--facing 45` limits the character's facing in degrees. `--weapon NAME` uses that socket's forward axis instead. |

Save tuned numbers in `.pawnwire/motion.json`, such as `{"slice":{"windup_ms":95,"active_ms":60,"reach":180,"facing":35}}`, and add `--preset slice`. Explicit flags win. A preset holds no keys, bindings or commands.

## Evidence

Measure the relevant component before choosing a reaction. Preserve the run ID and inspect its event window before another arm. Compare an attempted reaction with observed contact or a state change. Report missing coverage explicitly.
