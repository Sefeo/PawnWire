# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Offline scorer and summary table for Stage B3 Step 0 parity/blind benchmarks."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # Also runnable as a plain script.
from cli import sheet

TEXT_BYTES_PER_TOKEN = 3.5


def load_truth(path):
    rows = []
    for line in Path(path).read_text(encoding="utf8").splitlines():
        line = line.strip()
        if not line:
            continue
        rows.append(json.loads(line))
    return rows


def score_run(entry, truth_rows=None):
    """Score one route attempt against declared ground truth and evidence accounting.

    entry keys:
      task, route (A_mcp | B_pre_b3 | C_b3), variant, expected_cause, requires_visual,
      outcome (correct | wrong_confident | unresolved), visual_claimed (bool),
      captures_new, images_opened, image_dims (list of [w,h]), sheet_tiles, reused_tiles,
      png_bytes, request_bytes (optional), text_bytes, cli_calls, mcp_calls, offline_calls, elapsed_ms,
      provider_tokens (optional dict: text_in, image_in, out)
    """
    expected = entry.get("expected_cause")
    requires_visual = bool(entry.get("requires_visual", False))
    if truth_rows:
        matched = [r for r in truth_rows if r.get("variant") == entry.get("variant")]
        if matched:
            expected = matched[-1].get("expected_cause", expected)
            requires_visual = bool(matched[-1].get("requires_visual", requires_visual))

    outcome = entry.get("outcome", "unresolved")
    images_opened = int(entry.get("images_opened", 0))
    visual_claimed = bool(entry.get("visual_claimed", False))
    visual_control_passed = None
    if requires_visual:
        # Plan rule: a text-only diagnosis that visually distinct casts match fails automatically.
        visual_control_passed = bool(images_opened > 0 and visual_claimed and outcome == "correct")
        if not visual_control_passed and outcome == "correct":
            outcome = "wrong_confident" if visual_claimed else "unresolved"

    dims = entry.get("image_dims") or []
    viewed_pixels = sum(int(w) * int(h) for w, h in dims)
    tokens = entry.get("provider_tokens")
    has_tokens = isinstance(tokens, dict) and all(isinstance(tokens.get(k), int) for k in ("text_in", "image_in", "out"))

    return dict(
        task=entry["task"],
        route=entry["route"],
        variant=entry.get("variant"),
        expected_cause=expected,
        requires_visual=requires_visual,
        outcome=outcome,
        visual_control_passed=visual_control_passed,
        captures_new=int(entry.get("captures_new", 0)),
        images_opened=images_opened,
        image_dims=dims,
        viewed_pixels=viewed_pixels,
        image_tokens=sum(sheet.image_tokens(int(w), int(h)) for w, h in dims),
        sheet_tiles=int(entry.get("sheet_tiles", 0)),
        reused_tiles=int(entry.get("reused_tiles", 0)),
        png_bytes=int(entry.get("png_bytes", 0)),
        request_bytes=int(entry.get("request_bytes", 0)),
        text_bytes=int(entry.get("text_bytes", 0)),
        cli_calls=int(entry.get("cli_calls", 0)),
        mcp_calls=int(entry.get("mcp_calls", 0)),
        offline_calls=int(entry.get("offline_calls", 0)),
        elapsed_ms=round(float(entry.get("elapsed_ms", 0.0)), 1),
        cost_basis="provider_tokens" if has_tokens else "proxy_only",
        provider_tokens=tokens if has_tokens else None,
        notes=entry.get("notes", ""),
    )


def summarize(records):
    by_route = {}
    for row in records:
        bucket = by_route.setdefault(row["route"], dict(
            runs=0, correct=0, wrong_confident=0, unresolved=0,
            captures_new=0, images_opened=0, viewed_pixels=0,
            png_bytes=0, text_bytes=0, cli_calls=0, mcp_calls=0, offline_calls=0,
            proxy_only_runs=0,
        ))
        bucket["runs"] += 1
        bucket[row["outcome"]] = bucket.get(row["outcome"], 0) + 1
        for k in ("captures_new", "images_opened", "viewed_pixels", "png_bytes",
                  "text_bytes", "cli_calls", "mcp_calls", "offline_calls"):
            bucket[k] += row[k]
        if row["cost_basis"] != "provider_tokens":
            bucket["proxy_only_runs"] += 1
    return by_route


def _tokens(row, basis):
    if basis == "single_pair":
        return sum(row["provider_tokens"][k] for k in ("text_in", "image_in", "out"))
    return round((row["request_bytes"] + row["text_bytes"]) / TEXT_BYTES_PER_TOKEN) + row["image_tokens"]


def compare(records):
    """Pair stock MCP with PawnWire for each task. A saving needs a correct answer from both.

    One pair is one observation, never proof. With several attempts, stock gets its cheapest
    correct one, PawnWire its costliest, and any incorrect PawnWire attempt voids the pair.
    """
    tasks = {}
    for row in records:
        tasks.setdefault(row["task"], {}).setdefault(row["route"], []).append(row)
    out = []
    for task, routes in tasks.items():
        stock = [r for r in routes.get("A_mcp", []) if r["outcome"] == "correct"]
        ours = routes.get("C_b3", [])
        if not stock or not ours or any(r["outcome"] != "correct" for r in ours):
            out.append(dict(task=task, saving=None, basis="not_comparable"))
            continue
        basis = "single_pair" if all(r["provider_tokens"] for r in stock + ours) else "estimate"
        a = min(_tokens(r, basis) for r in stock)
        b = max(_tokens(r, basis) for r in ours)
        out.append(dict(task=task, saving=round(1 - b / a, 3) if a else None, basis=basis,
                        tokens=dict(A_mcp=a, C_b3=b)))
    return out


def markdown_table(records):
    lines = [
        "| Task | Route | Variant | Outcome | Caps | Imgs | Viewed px | PNG B | Text B | Basis |",
        "|---|---|---|---|---:|---:|---:|---:|---:|---|",
    ]
    for r in records:
        lines.append(
            f"| {r['task']} | {r['route']} | {r['variant']} | {r['outcome']} "
            f"| {r['captures_new']} | {r['images_opened']} | {r['viewed_pixels']:,} "
            f"| {r['png_bytes']:,} | {r['text_bytes']:,} | {r['cost_basis']} |"
        )
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Score Step 0 art benchmark runs")
    parser.add_argument("runs_json", type=Path)
    parser.add_argument("--truth", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--markdown", action="store_true")
    args = parser.parse_args(argv)
    truth = load_truth(args.truth) if args.truth else None
    raw = json.loads(args.runs_json.read_text(encoding="utf8"))
    entries = raw["runs"] if isinstance(raw, dict) and "runs" in raw else raw
    scored = [score_run(e, truth) for e in entries]
    report = dict(records=scored, by_route=summarize(scored), comparisons=compare(scored))
    if args.output:
        args.output.write_text(json.dumps(report, indent=2), encoding="utf8")
    print(markdown_table(scored) if args.markdown else json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
