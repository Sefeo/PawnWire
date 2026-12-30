# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""A car that nobody prepared for PawnWire. Run on the Vehicle template level:

py -3 -m tests.warm --map VehicleTemplate/Maps/Lvl_VehicleBasic coverage_car_live
"""
import math
from contextlib import nullcontext
from pathlib import Path
import sys
import time

from tests.live import check, command, session
from tests.pawn_clip import recorded_drive


def verify(pid, only=None):
    stalled = only == ["fault"]
    with session(pid) as call:
        state = check(call("describe"), "ok")
        assert state["benchmark_remaining_s"] > 20
        try:
            assert "Vehicle" in state["map"], state["map"]
            assert not stalled or state["recorder"], "fault requires the monitored Both host"
            assert state["subject"]["kind"] == "pawn" and "grounded" not in state, state["subject"]
            assert not state["capabilities"]["movement"] and state["capabilities"]["frame_capture"]
            command(call, "read", "p1", "grounded", expected="unsupported_field")
            # A bouncing spawn can cross the threshold for one frame.
            deadline = time.monotonic() + 6
            quiet = None
            while True:
                start = check(call("read", fields="pos,speed"), "ok")
                if start["speed"] >= 20:
                    quiet = None
                elif quiet is None:
                    quiet = start["sim_s"]
                elif start["sim_s"] - quiet >= .15:
                    break
                assert time.monotonic() < deadline, start
                time.sleep(.02)
            capture = recorded_drive(call, "IA_Throttle", 100, stalled=stalled) if state["recorder"] else nullcontext()
            with capture:
                if state["recorder"]:
                    check(call("fixture", command="pawn_trial_no_torque" if stalled else "pawn_trial_drive"), "ok")
                try:
                    run = command(call, "plan", "key W --seconds 2; read p1 speed,pos; shot car --width 640", expected="completed")
                finally:
                    if state["recorder"]:
                        check(call("fixture", command="pawn_trial_read_drive"), "ok")
            pressed, moving, shot = run["rows"]
            assert pressed["viewport_down"] and pressed["viewport_up"], pressed
            if not stalled:
                assert any(d.startswith("move_cm ") for d in pressed["delta"]), pressed
            moved = math.dist(start["pos"], moving["pos"])
            path = Path(shot["path"])
            passed = moving["speed"] > 100 and moved > 100
            assert passed != stalled, (moving, moved, stalled)
            assert path.read_bytes().startswith(b"\x89PNG")
            nearby = command(call, "nearby", "--cm", "3000", expected="ok")
            assert state["pawn"] not in [a["name"] for a in nearby["actors"]] and "origin" not in nearby, nearby
            print(f"car {state['subject']['class']}: {start['speed']:.0f} to {moving['speed']:.0f} cm/s, "
                  f"moved {moved:.0f} cm in one plan with a shot at {path}")
        finally:
            check(call("finish_benchmark", expected_world=check(call("describe"), "ok")["world"]), "ok")


if __name__ == "__main__":
    verify(int(sys.argv[1]))
