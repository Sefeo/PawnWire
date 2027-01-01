# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Judge the same movement twice, once through the live read and once in a shared clip."""
from contextlib import contextmanager
import math
import os
from pathlib import Path

from cli import clips, pw
from tests.record import rec, wait


@contextmanager
def recorded_drive(call, action, minimum_cm, *, stalled=False):
    key = rec(call, "record")["id"]
    try:
        yield
    finally:
        assert rec(call, "record")["id"] == key
        wait(call)
    root = Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Clips"
    rec(call, "share")
    try:
        clip = clips.Clip(root, key)
        assert clip.info["schema"] == 4 and clip.pawns and not clip.info["drops"], clip.info
        args = pw.parse(["clip", "read", key, "--tracks", "motion,actions"])
        rows = [row for _, row in clip.rows(args)]
        motion = [row for row in rows if row["event"] == "sample" and row["track"] == "motion"]
        values = [row for row in rows if row["event"] == "value" and row.get("action") == action]
        assert len(motion) == clip.info["motion_samples"] >= 2, len(motion)
        assert len(values) >= 2 and any(values[0]["value"]) and not any(values[-1]["value"]), values
        assert len({r["possession"] for r in motion + values}) == 1
        assert all(r["body_kind"] == "pawn" and "grounded" not in r for r in motion)
        assert not any(r["event"] in ("grounded", "off_ground") for r in rows)
        distance = math.dist(motion[0]["pos"], motion[-1]["pos"])
        speed = max(math.hypot(*row["velocity"]) for row in motion)
        if stalled:
            assert distance <= minimum_cm and speed <= 100, (distance, speed)
        else:
            assert distance > minimum_cm and speed > 0, (distance, speed)
        print(f"{key} {len(motion)} samples, {distance:.1f} cm, peak {speed:.1f} cm/s, {action} active then neutral")
    finally:
        rec(call, "withdraw")
    try:
        clips.Clip(root, key)
    except ValueError as error:
        assert "unavailable or private" in str(error), error
    else:
        raise AssertionError("withdrawn clip is still readable")
