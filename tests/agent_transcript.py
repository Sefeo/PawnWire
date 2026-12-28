# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Offline accounting for visible fields only. See docs/dev/benchmarking.md."""
import argparse
import json
from pathlib import Path


def completed_outputs(lines):
    """Index complete post-filter shell results from an independent JSONL event export."""
    outputs = {}
    for line in lines:
        event = json.loads(line)
        item = event.get("item", {})
        if event.get("type") != "item.completed" or item.get("type") != "command_execution":
            continue
        key = item["id"]
        if key in outputs:
            raise ValueError("duplicate command ID")
        if item.get("truncated") or item.get("output_truncated"):
            raise ValueError("incomplete event output")
        outputs[key] = item["aggregated_output"]
    return outputs


def measure(turn, count, outputs=None):
    """Count fields separately. Never bill discovery twice or treat a preview as complete."""
    fields = dict(prompt=count(turn["prompt"]), commands=0, output=0,
                  messages=sum(count(m) for m in turn["messages"]))
    by_kind = dict(discovery=0, mixed=0, work=0)
    missing = []
    if len(turn["prompt"]) == 20000:
        missing.append(["turn", "prompt"])
    for index, message in enumerate(turn["messages"]):
        if len(message) == 20000:
            missing.append([index, "message"])
    seen = set()
    first = None
    for call in turn["calls"]:
        key = call["id"]
        if not key or key in seen:
            raise ValueError("missing or duplicate command ID")
        seen.add(key)
        command, output = call["command"], call["output"]
        if call.get("command_truncated") or len(command) == 20000:
            missing.append([key, "command"])
        capped = call["truncated"] or len(output) == 20000
        if outputs is not None and key in outputs:
            full = outputs[key]
            if not full.startswith(output) or (len(full) != len(output) and not capped):
                raise ValueError("output does not match the visible command preview")
            if (capped and len(full) <= len(output)) or len(full) == 20000:
                missing.append([key, "output"])
            output = full
        elif capped:
            missing.append([key, "output"])
        if call.get("source_truncated"):
            missing.append([key, "source"])
        c, o = count(command), count(output)
        fields["commands"] += c
        fields["output"] += o
        by_kind[call["kind"]] += c + o
        if first is None and call.get("delivered_input"):
            first = call
    if outputs is not None and set(outputs) != seen:
        raise ValueError("event export and command inventory differ")
    if turn["incomplete"]:
        missing.append(["turn", "incomplete inventory"])
    observed = sum(fields.values())
    return dict(fields=fields, calls=len(seen), **by_kind, partial=missing,
                observed=observed, total=None if missing else observed,
                first_input_call=first["id"] if first else None,
                first_input_ms=first.get("dispatch_ms") if first and not first.get("batched") else None,
                raw_discovery_bytes=turn.get("raw_discovery_bytes"),
                provider={k: turn.get("provider", {}).get(k) for k in
                          ("input", "cached_input", "output", "reasoning", "billed_tokens")})


def guide_budget(count):
    from cli.installer import installed_skill
    root = Path(__file__).resolve().parents[1] / "skills/pawnwire"
    def size(transform):
        main = transform((root / "SKILL.md").read_bytes()).decode("utf8")
        multi = transform((root / "references/multiplayer.md").read_bytes()).decode("utf8")
        quick, marker, _ = multi.partition("## Verification and fixtures")
        if not marker or "observe --peer" not in quick:
            raise ValueError("missing multiplayer quick start")
        return count(main) + count(quick)
    return dict(checkout=size(lambda data: data), installed=size(installed_skill))


def main():
    import tiktoken
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("turn", nargs="?", type=Path)
    parser.add_argument("--events", type=Path)
    args = parser.parse_args()
    encode = tiktoken.get_encoding("o200k_base").encode_ordinary

    def count(text):
        return len(encode(text))

    if args.turn is None:
        if args.events:
            parser.error("--events needs a turn file")
        size = guide_budget(count)
        print(f"Investigation guides: {size} / 800 tokens")
        return int(max(size.values()) > 800)
    outputs = None
    if args.events:
        with args.events.open(encoding="utf8") as lines:
            outputs = completed_outputs(lines)
    report = measure(json.loads(args.turn.read_text(encoding="utf8")), count, outputs)
    print(json.dumps(report))
    return int(bool(report["partial"]))


if __name__ == "__main__":
    raise SystemExit(main())
