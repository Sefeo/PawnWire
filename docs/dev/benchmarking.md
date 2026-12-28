# Benchmarking PawnWire

For people who develop PawnWire: the launcher in `tools/` is in a clone of the repository, not in an install.

Follow the benchmark prompt for allowed tools, evidence, budgets, startup and exact first or last commands. For a cold run use only evidence from this run. Keep earlier captures and reports out of the session.

## Count from the first outer call

Use workspace metrics across launches. Keep the same working directory and `PAWNWIRE_OUTPUT_DIR` for the run. Session metrics cover one live PID only.

- Count outer calls independently, including waits, inspections and reporting as defined by the prompt. Set `$env:PAWNWIRE_OUTER_ROUND` to the current 1-based count in each shell. Reuse the number for all commands in that outer call. Advance it across waits even when they invoke no CLI command.
- Use `--round ID` or `PAWNWIRE_ROUND_ID` for opaque grouping if needed. Distinct IDs only measure tagged calls. The CLI cannot detect external waits.
- Start metrics before launching. Add `--budget-rounds N` and `--budget-frames N` only for specified limits. Use `--reset` only when authorized to replace the active counter. Budgets are advisory.

~~~powershell
$env:PAWNWIRE_OUTER_ROUND = '1'
.\pw.cmd metrics start --scope workspace
~~~

## Launch only when authorized

On restricted Windows hosts, check the execution policy before launching. If starting Unreal Editor requires approval outside the sandbox, request it for the launcher on the first attempt. Keep the same metrics workspace and round number. A successful retry alone cannot diagnose a prior failure.

For a fresh, dedicated single-player benchmark, run the launcher once from the repository root. It enables drive and setup, starts rendered standalone PIE and returns at readiness without running the Python suite. Setup actions still require their own authorization. Skip launch for an existing session.

~~~powershell
$env:PAWNWIRE_OUTER_ROUND = '2'
.\tools\Test-PIE.ps1 -Benchmark -EngineRoot '<UE root>' -HostRoot '<project directory>' -ProjectName '<project name>'
~~~

- Allow for the 150 s readiness loop (configurable with `-ReadinessTimeoutSeconds` where permitted). Give both the outer tool and shell the deadline plus 30 s where supported. For long plans allow the plan deadline plus about 15 s for overhead. If the shell yields, retrieve the pending output before inspecting files or issuing more input.
- Wait for **Ready**, then use its PID and WORLD on every gameplay call. Use `.\pw.cmd --pid PID --world TOKEN session show` to check remaining time. The default lifetime is 1,200 s. Stop on a world change.
- Choose a fresh capture directory with `session configure --output-dir PATH` before any captures, including fallback OCR. Reserve enough time and calls for final evidence and metrics.

## Diagnose a failed command

On startup failure, inspect `BenchmarkHealth.failure_stage`, `failure_kind`, `process` and `exit_code`. The stage reflects observed manifest and pipe availability. Editor exit code 3 and CLI import memory exhaustion are separate failures.

Only when log access is explicitly allowed, add `-StartupDiagnostics` to the benchmark launcher. On editor exit or timeout it checks the last 300 lines of this attempt's unique editor log and emits a category in `log_signal` without log text. Treat a match as a clue. `no_match` and `log_unavailable` leave the cause unresolved. Omit the switch when the benchmark forbids reading Saved files.

- Run `.\pw.cmd --pid PID doctor --local` even if the pipe is busy. It checks the process, memory, manifest, pipe availability and last game-thread heartbeat without opening a gameplay connection. A stale heartbeat (over three seconds) can occur during loading. Its absence on an older plugin is inconclusive. Ordinary `doctor` also checks live capabilities.
- A connection failure with `delivery=not_sent` has no input receipt. Recheck the pinned world and target after recovery. For `delivery_unknown` or `accepted`, use `collect ID` and verify live state before more input. Avoid retrying an entire partial plan.
- Standalone `shot` returns a receipt ID on updated hosts. If the reply is lost, `collect ID` retrieves the host result, which may still be running. A lost export may leave only the host PNG. Collection does not take another picture. Legacy plugins may return `unknown_run`.
- `plan --validate 'key Four; wait .3; observe --include pawn'` checks sequential plan syntax offline. Live bindings, permissions and capabilities are checked at execution.
- For repeated commands, `.\pw.cmd --pid PID --world TOKEN shell` reads one command per line with shell-style quoting. Enter `exit` to finish. It reuses Python imports and the parser, opens a separate connection per command, and stops on failure. Use separate invocations when tracking independent outer rounds.

Launcher `BenchmarkHealth` records include the launch attempt (`-LaunchAttempt N`), last observed resource sample and readiness progress. Metrics report `connect_ms`, `request_ms`, `import_ms`, `cli_parse_ms`, `export_ms` and `total_cli_ms` separately from `wall_ms`. The total covers measured client work through result handling, excluding process startup, counter writes and final printing. Help and pre-import failures may have no timing sample. Import allocation failures emit a minimal error before normal metrics initialize.

## Finish and report

The launcher reports readiness changes and periodic progress. Check `phases.startup.readiness` and `expected_retries` separately from errors. A timeout reports the last wait reason. Use `metrics show --scope workspace --text` for a brief summary when allowed. Keep default JSON for exact reporting.

When authorized, close only the dedicated session you started with `.\pw.cmd --pid PID --world TOKEN session finish` before the final metrics call. Use the original scope. `show` leaves counters active and `stop` closes them.

~~~powershell
.\pw.cmd metrics show --scope workspace --through-round N
~~~

Replace N with the actual total including this call. If the prompt requires an exact final command, set the outer ordinal in the shell and keep the command unchanged. With `round_basis=tagged_only`, remaining rounds can overstate the budget. Reconcile `reported_through_round`, `tagged_rounds` and `untagged_calls` with the trace.

| Report | Interpretation |
|---|---|
| Time | Launcher `launch_ms` measures readiness. Record full startup through Ready, gameplay and total elapsed separately. `last_at_ms` is relative to metrics start. Phase `wall_ms` measures CLI work. Disclose interruptions. |
| Work | Separate `startup_cli`, `gameplay_cli` and `cli_total`. Include requests, polls, batches, trials, verified recoveries, failures and non-CLI operations as requested. |
| Evidence | Count newly captured frames once, including new sheet tiles and OCR sources. Reuse adds no new frames. Report sheets, OCR, inspections and output paths separately. |
| Outcome | Judge the original requirements against the evidence. Preserve partial attempts and errors. Include exact metrics output when requested. |

## Visible agent transcripts

Before a future scored pair, qualify the same capture method for both routes with a synthetic filtered reply longer than 20,000 characters including a distinctive tail. Require the tail to survive, one full record per command and a matching visible prefix. The desktop preview alone caps each item. If it is the only source, defer the comparison or explicitly keep a partial result. Never substitute unfiltered MCP traffic, logs or a replay for missing visible output.

Use `uv run --offline --no-project --with tiktoken==0.14.0 python -m tests.agent_transcript` to check the combined entry and multiplayer quick-start budget with both checkout and installed launchers. Supply a visible turn JSON file to count a transcript instead. Example input shape follows.

~~~json
{
  "prompt": "Exact task",
  "messages": ["Progress", "Final answer"],
  "incomplete": false,
  "calls": [
    {"id": "a", "kind": "discovery", "command": "help", "output": "visible reply", "truncated": false},
    {"id": "b", "kind": "mixed", "command": "batch", "output": "visible reply", "truncated": false,
     "delivered_input": true, "batched": true}
  ]
}
~~~

Use exact strings and line endings. Include failures, visible progress and final messages once. Normalize the shell wrapper consistently. Mark incomplete inventories or missing message text with `incomplete`. Classify each command as `discovery` for discovery alone, `mixed` for discovery plus work or `work` otherwise. Mark `command_truncated` for incomplete commands and `source_truncated` for upstream loss. Use `truncated` for a shortened output preview. Include `dispatch_ms` relative to turn start only where recorded. Mark the first command actually delivering gameplay input. Do not substitute completion time or a hidden batch timestamp.

For a matched full event stream supply `--events FILE.jsonl` with one `item.completed` event per `command_execution`, using the same IDs and full visible `aggregated_output` after filtering. Use only a capture known to match what the agent saw. The reader checks the command inventory and preview prefixes, joins by ID and counts full text once without a character ceiling. A partial report has a null total and nonzero exit. Keep raw captures private. No internal reasoning or credentials in the turn file.

Optional `raw_discovery_bytes` measures original discovery payloads separately. Only copy actual provider counters into `provider` fields `input`, `cached_input`, `output`, `reasoning` and `billed_tokens`. Absent counters remain unknown. Never derive charges from visible text.
