# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Analyze the test host's frame-aligned paired rendered workload."""
import csv
import json
import math
from pathlib import Path
import sys

from cli.clips import load


def distribution(values):
    ordered = sorted(values)
    return {f"p{q}": round(ordered[math.ceil(q*len(values)/100)-1], 5) for q in (50, 95, 99, 100)}


def measure(root, hz, minutes, treatment, profile):
    report = dict(profile=profile, mode=treatment, hz=hz, minutes=minutes)
    arms = []
    for arm in ("control", "treatment"):
        directory = root / arm
        with (directory / "frames.csv").open() as stream:
            rows = [{k:float(v) for k,v in row.items()} for row in csv.DictReader(stream)]
        if (len(rows) != hz*minutes*60 or any(row["frame"] != i or row["game_ms"] <= 0
                or not all(map(math.isfinite,row.values())) for i,row in enumerate(rows))):
            raise ValueError("invalid or missing rendered frames")
        arms.append(rows)
        wall = [r["wall_ms"] for r in rows]
        saved = []
        for folder in (directory / "PawnWire/Clips").glob("*"):
            info = load(folder / "manifest.json")
            for block in info["blocks"]:
                load(folder / block["file"], block["crc"])
            saved.append({k:info[k] for k in ("mode","duration","drops","save")})
        if any(clip["mode"] != ("Manual" if treatment.startswith("Manual") else
                                "Full" if treatment == "Dense" else treatment) for clip in saved):
            raise ValueError("wrong capture mode")
        if len(saved) != (0 if arm == "control" or treatment == "Off" else minutes):
            raise ValueError("unexpected clip count")
        report[arm] = dict(game_ms=distribution([r["game_ms"] for r in rows]),
                           wait_ms=distribution([r["wait_ms"] for r in rows]),
                           wall_ms=distribution(wall), actual_hz=round(1000*len(rows)/sum(wall), 2),
                           hitches=sum(t>2000/hz for t in wall),
                           sampled_queue_peak_bytes=max(r["queue_bytes"] for r in rows), clips=saved)
    pairs = list(zip(*arms))
    report["delta_ms"] = distribution([b["game_ms"]-a["game_ms"] for a,b in pairs])
    report["max_position_difference_cm"] = max(math.dist([a[k] for k in "xyz"],[b[k] for k in "xyz"])
                                               for a,b in pairs)
    if treatment in ("Lite", "Full", "Dense"):
        report["save_frame_delta_ms"] = [round(pairs[i][1]["game_ms"]-pairs[i][0]["game_ms"], 5)
                                         for i in range(45*hz, len(pairs), 60*hz)]
    report["status"] = "exploratory"
    if report["max_position_difference_cm"] > 10 or any(abs(report[a]["actual_hz"]-hz) > hz*.05
                                                         for a in ("control","treatment")):
        report["status"] = "inconclusive"
    return report


if __name__ == "__main__":
    root, hz, minutes, treatment, profile = sys.argv[1:]
    report = measure(Path(root), int(hz), int(minutes), treatment, profile)
    (Path(root) / "results.json").write_text(json.dumps(report, indent=2))
    print(root, json.dumps(report))
