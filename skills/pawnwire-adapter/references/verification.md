# Verify semantics, then hand off

## Exercise interaction transitions

Choose applicable rows for the mechanic and record expected and observed facts against an independent witness. Sample transient actions during input using a supported observer or recording. A read after release cannot prove what happened during a hold.

| Transition | Evidence to compare |
|---|---|
| Baseline → selection | Available controls, target and controlled identity before and after selection |
| Selected → idle | Selection persists while active input ends, or the documented automatic release occurs |
| Begin → complete | Action starts, then ends with the expected effect and resource change |
| Change mode or modifier | Same subject, changed operation or scope, expected behavior on release |
| Attempt a denied action | Explicit rejection when available, with unaffected state checked separately |
| Cancel, undo or deselect | Which state clears, which effect persists and whether a repeat is safe |

## Review usability

Check that the generated index identifies the right runtime facts. Consult the relevant game source for expected behavior and compare live readings with independent evidence. Record gaps in subject identity, rejection, outcome or persistence.

## Verify integration

A small adapter does not need every row. Run the rows that apply and name the rest as not done.

For passive capture, run a representative interaction twice, once with history Off and manual Record, then with Full history and Save Last 30s. Keep the interaction inside the rolling window. Avoid explicit adapter reads and armed cases during both runs so probe rows cannot mask missing passive evidence.

For each authorized clip, check `./pw.cmd clip show ID`, `./pw.cmd clip coverage ID` and `./pw.cmd clip read ID --tracks adapters`. Verify the capability name, subject, expected state changes or events, timing and drops. For sampled tags check the baseline and a sustained change. For multiplayer exercise each seat separately and check peer and world attribution. Report missing, excluded or untested evidence separately.

- Build from a clean disposable host and incrementally. Confirm intended session, play mode, map, role, permissions, plugin versions and discovery. Verify missing module, disabled input and unavailable probe diagnostics.
- For an adapter laid out by groups, in a disposable copy add one item to each of the game's lists, rebuild and read it through every group with the adapter files unchanged.
- For each changed integration point, run a real action and a negative or boundary case. Compare values with an independent game-owned witness when possible. Use known valid and invalid inputs. Distinguish acceptance, delivery and derived animation cues. A timeout leaves the decision unresolved.
- Arm before input. Prefer one engine plan per variant. Bind only within the current world. Use game activation IDs through overlaps, cancel, restart and pooled reuse. Include a deliberate unrelated event, denied setup, disconnect, stale subject and cleanup checks. Separate setup phases from measured movement. Record actual state after placement.
- Exercise shared scenarios in fresh comparable worlds. When feasible remove one influence at a time. Rerun supported scenarios without a second live observer. Check primary results against saved clip rows, coverage, drop counts and exclusions offline. Withdraw temporary sharing. State any remaining external dependencies.
- Compare baseline, installed idle, active, recording and burst loads on the same host. Report p50/p95/p99, worst frame, memory, drops, sample counts and measured scope. Distinguish per-call time from added frame time. Check zero idle queries. Report missing measurements.
- Test a second world, editor restart, removal of optional hooks, companion and bindings, and the original player's controls. Check Shipping receipt and cooked content separately. A prebuilt target receipt alone cannot prove cooked exclusion.
- Prefer a reviewed structured baseline for ongoing maintenance. From the verified host root, use the matching CLI with `--pid PID adapters --reference` to create a missing generated schema when requested. Compare with `--pid PID adapters --check` or `--pid PID adapters --check --baseline FILE`. Test stale mapping, changed signature, missing property and changed report format. Live discovery is authoritative.
- Mark every row with the strongest demonstrated result. A registered read with no successful gameplay exercise stays unverified. Report incomplete overall coverage whenever a major system is absent or blocked. Use [handoff templates](templates.md).
