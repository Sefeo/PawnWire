# Multiplayer PIE

Start with `describe --peers --brief`. Listen host shares `@s`. Drive seats only. Investigate without a case.

- `nearby --peer '@c2' --class BP_Lever` returns local names. Verify a unique server class or exact server name with `compare 'actor(BP_Lever_C):Activated'`. For position use `read '@s/pawn(@c2)' pos`.
- `observe --peer '@c2' --trial 'do IA_Interact --tap' --state 'actor(BP_Lever_C):Activated' --compare-peers` sends input. Add `--preflight` to check first. Omit comparison for authority only.
- Action holds use `--ticks` or `--seconds` (0.01–5 simulation seconds). Raw keys and settle use host time. Run warnings are fresh but cannot identify a seat alone. Compare includes history. Iris cannot report drops.

## Verification and fixtures

Use `--validate` for syntax offline. Settle is zero or 0.01–4 s. For multiple drivers use `plan 'parallel { @c1 [key F] | @c2 [key J] }' --state 'gs:Score' --brief`. Mapped actions accept the value before or after the hold. Use `--brief --json` for summaries or `--json` for detail. Printed traces may be shortened. Keep the saved receipt.

**Known limits.** Class and exact name selectors must resolve to one actor on authority. A dedicated server has no local player window. A client name can refer to a different object on the server. Verify the intended property and copies before input. Never assume the nearest result is correct.

Recent Play history and run diagnostics each retain a bounded set of dropped calls. Silence does not prove delivery. A missing owning connection explains a logged rejection. Match the function and actor before attributing it. On a dedicated server with Push Model enabled, one check reported the client actor without `server_actor`. Later checks passed. The cause remains unresolved. Treat absent server attribution as unknown.

- **Multiplayer PIE** uses [version 2 JSON syntax and a copyable case](multiplayer-cases.md). Read it before drafting. Use `describe --peers` for live names and `case FILE.pw.json --output NEW.json` to run. Network setup requires all four outbound fields and explicit authorization.
- **One player's window** takes `--peer @cN` on `nearby`, `inspect`, `ui`, `read hud` and `shot`. Clicks, typing, aiming and `traverse` stay single-player.
- **Multiplayer discovery** uses `./pw.cmd describe --peers` or `./pw.cmd adapters`. Check adapter status, kinds, schemas and meanings. On authorized test hosts, read `fixtures.available` and the control descriptions. With stationary players, run `./pw.cmd fixture NAME --allow-setup` once immediately before the event case. Verify `fixtures.active` and `attempt_id`. Registration alone does not arm a round. Network setup separately requires `case ... --allow-setup`. Check receipt `identities` for each world and owner seat. Only use verified NetGUIDs. Match server and replica events before claiming an outcome.

## Before reporting

Compare the recorded world and owner seat for every observation. Distinguish local input, server acceptance and replica presentation. Report missing peers and incomplete event coverage.
