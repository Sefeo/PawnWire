# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""One editor, four consecutive Off/Lite/Lite/Off arms. Windows are diagnostics."""
import csv
import json
import math
from pathlib import Path
import re
import sys

from tests.peer_cost import check_trajectory, distribution, evidence, span_summary


def paired(off, arm, hz):
    check_trajectory(off, arm, "balanced")
    delta = [b[1] - a[1] for a, b in zip(off, arm)]
    result = {"frame_ms": distribution(delta)}
    for seconds in (1, 5):
        size = hz * seconds
        if len(delta) % size:
            raise ValueError("incomplete window")
        result[f"mean_{seconds}s_ms"] = distribution(
            [sum(delta[i:i+size])/size for i in range(0, len(delta), size)])
    result["scope_ms"] = span_summary(off, arm)["spans_ms"]["paired_game_delta"]
    return result


def decision(pairs, stable, minutes):
    if not stable or any(pairs[k]["frame_ms"]["p95"] >= .2 for k in ("control", "reverse_control")):
        return "inconclusive"
    if minutes < 10:
        return "screen only"
    return "pass" if all(pairs[k]["frame_ms"]["p95"] < .2 for k in ("first", "second")) else "fail"


def compare(root, hz, minutes):
    log = (root / "run.log").read_text(encoding="utf8", errors="replace")
    markers = re.findall(r"PW_PEER_TRIAL frames=(\d+) peak=(\d+) queue=(\d+) calls=(\d+) suspended=(\d+) budget=(\d+)", log)
    if len(markers) != 4 or "Result={Success} Name={RecorderPeers}" not in log or "LLM enabled" not in log:
        raise ValueError("missing balanced trial evidence")
    arms, stats = [], []
    for i, marker in enumerate(markers):
        count, peak, queue, calls, suspended, budget = map(int, marker)
        with (root / f"Balanced{i}.csv").open() as stream:
            rows = [list(map(float, r)) for r in list(csv.reader(stream))[1:]]
        if (count != len(rows) or count != minutes*60*hz or not peak or calls or
                bool(queue) != (i in (1, 2)) or not (20 << 20) <= budget <= (64 << 20) or
                any(len(r) != 31 or r[0] != j or min(r[1], r[3]) <= 0 or
                    not all(map(math.isfinite, r)) for j, r in enumerate(rows))):
            raise ValueError(f"invalid arm {i}")
        arms.append(rows)
        wall = [r[3] for r in rows]
        stats.append(dict(hz=1000*count/sum(wall), suspended=suspended, peak_bytes=peak,
                          game_ms=distribution([r[1] for r in rows]), wall_ms=distribution(wall),
                          hitches=sum(t > 2000/hz for t in wall)))
    pairs = {k: paired(arms[a], arms[b], hz) for k, a, b in
             (("first", 0, 1), ("second", 3, 2), ("control", 0, 3), ("reverse_control", 3, 0))}
    clips = evidence(root, "Lite", minutes*2)
    stable = all(abs(s["hz"]/hz-1) < .01 and not s["suspended"] for s in stats)
    return dict(arms=stats, pairs=pairs, clips=clips, timing=decision(pairs, stable, minutes))


if __name__ == "__main__":
    root = Path(sys.argv[1])
    report = compare(root, int(sys.argv[2]), int(sys.argv[3]))
    (root / "results.json").write_text(json.dumps(report, indent=2))
    print(report["timing"], {k:v["frame_ms"] for k,v in report["pairs"].items()})
