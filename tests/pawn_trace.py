# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Compare the three recorded drives with independent native tick-end samples after closing warm.

py -3 -m tests.pawn_trace WARM_LOG_FOLDER CLIPS_FOLDER
Keep the healthy vehicle log as car-control.log before running coverage_car_live:fault.
"""
import argparse
import math
from pathlib import Path
import re

from tests.recorder_pawns import rows


def compare(samples, trace, mover):
    # The independent native log prints sim to 5 places, positions to 2 and speed to 3.
    # Never pick the nearest row across a dropped frame.
    assert len(trace) >= 10, len(trace)
    previous = None
    errors = []
    for i, line in enumerate(trace, 1):
        match = re.search(r"PW_TRIAL (\d+) frame=(\d+) sim=([\d.]+) pawn=(\S+) pos=V\(([^)]*)\) speed=([\d.]+)", line)
        assert match and int(match[1]) == i, line
        frame, sim = int(match[2]), float(match[3])
        pos = dict(re.findall(r"([XYZ])=([-\d.]+)", match[5]))
        speed = float(match[6])
        if mover:
            assert "active=1 backend=" in line and "backend=None" not in line, line
            speed = float(re.search(r"mover=\S+:([\d.]+)", line)[1])
        found = [s for s in samples if abs(s["sim"] - sim) <= .0000051]
        assert len(found) == 1, ("motion sample missing or ambiguous", frame, sim)
        row = found[0]
        if previous:
            assert (frame, row["tick"], match[4]) == (previous[0]+1, previous[1]+1, previous[2]), line
        previous = frame, row["tick"], match[4]
        delta = max(abs(row["pos"][j] - float(pos.get(axis, 0))) for j, axis in enumerate("XYZ"))
        difference = abs(math.hypot(*row["velocity"]) - speed)
        assert delta <= .0051 and difference <= .00051, (frame, sim, row, line, delta, difference)
        errors.append((delta, difference))
    return [max(column) for column in zip(*errors)]


def judge(editor, warm, store):
    groups, pad = [], []
    for line in editor.read_text(encoding="utf8", errors="replace").splitlines():
        if "LogTemp: Display: PW_TRIAL 35 " in line and "pawn=BP_ThirdPerson" in line:
            counts = re.search(r"seen=(\d+) blocked=(\d+)", line)
            pad.append((int(counts[1]), int(counts[2])))
        if "LogTemp: Display: PW_TRIAL " not in line or not any(
                name in line for name in ("pawn=BP_Vehicle", "pawn=AnimatedMannyPawn")):
            continue
        if "PW_TRIAL 1 frame=" in line:
            groups.append([])
        groups[-1].append(line)
    if (warm / "inputs_live.log").exists():
        assert pad == [(29, 0), (29, 28)], pad
        print("look axis callbacks and consumed samples", pad)
    assert len(groups) == 3, [len(g) for g in groups]
    for log, group in zip(("car-control", "coverage_car_live", "mover_live"), groups):
        saved = (warm / (log + ".log")).read_text(encoding="utf8")
        key = re.search(r"([0-9a-f]{16}) \d+ samples", saved)[1]
        samples = [r for r in rows(store / key)["motion"] if r["event"] == "sample"]
        mover = log == "mover_live"
        assert ("pawn=AnimatedMannyPawn" in group[0]) == mover
        errors = compare(samples, group, mover)
        # Drop the entire evidence series in memory. The comparison must identify the missing sample.
        try:
            compare([], group, mover)
        except AssertionError as error:
            assert "motion sample missing" in str(error)
        else:
            raise AssertionError("accepted missing motion")
        print(log, key, len(group), "matched ticks, max errors cm and cm/s", errors)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("warm", type=Path)
    parser.add_argument("store", type=Path)
    args = parser.parse_args()
    launcher = (args.warm / "launcher.log").read_text(encoding="utf8")
    path = Path(re.search(r"Benchmark editor log=(.+)", launcher)[1].strip())
    judge(path, args.warm, args.store)
