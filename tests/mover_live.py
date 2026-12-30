# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Check the actual MoverExamples character, including UE 5.7's velocity fallback.

Build with -WithMover. In a warm editor run
py -3 -m tests.warm --map /MoverExamples/Maps/L_CharacterMovementBasics mover_live
"""
import math
import time

from tests.pawn_clip import recorded_drive
from tests.live import check, command, session


def verify(pid):
    with session(pid) as call:
        state = check(call("describe"), "ok")
        try:
            assert state["map"].endswith("L_CharacterMovementBasics"), state["map"]
            assert state["subject"] == {"kind": "pawn", "class": "AnimatedMannyPawn_C"}, state["subject"]
            # Local Play can publish a possessed pawn before its mapping context is applied.
            world = state["world"]
            deadline = time.monotonic() + 5
            while not any(a["name"] == "IA_Move" and "W" in a["keys"] for a in state["actions"]):
                assert time.monotonic() < deadline, (state["map"], state["subject"], state["actions"])
                time.sleep(.05)
                state = check(call("describe"), "ok")
                assert state["world"] == world and state["subject"]["class"] == "AnimatedMannyPawn_C"
            print("Mover bindings", state["actions"])
            command(call, "read", "p1", "grounded", expected="unsupported_field")
            command(call, "until", "speed<1", "--timeout", "5s")
            start = check(call("read", fields="pos"), "ok")["pos"]
            # This bounded fixture drives the viewport and independently logs the native
            # component's velocity. The 5.7 pawn itself reports zero throughout this drive.
            with recorded_drive(call, "IA_Move", 10):
                check(call("fixture", command="pawn_trial_walk"), "ok")
                deadline = time.monotonic() + 6
                samples = []
                while True:
                    sample = check(call("read", fields="pos,speed,velocity,vx,vy,vz"), "ok")
                    assert sample["velocity"] == [sample[k] for k in ("vx", "vy", "vz")], sample
                    assert math.isclose(math.hypot(*sample["velocity"]), sample["speed"], abs_tol=.01), sample
                    samples.append(sample)
                    result = call("fixture", command="pawn_trial_status")
                    if result["status"] != "running":
                        check(result, "ok")
                        break
                    assert time.monotonic() < deadline, "Mover drive did not finish"
                    time.sleep(.02)
            moved = math.dist(start, samples[-1]["pos"])
            peak = max(s["speed"] for s in samples)
            print(f'{state["subject"]["class"]} moved {moved:.1f} cm, peak {peak:.1f} cm/s, {len(samples)} reads')
            assert moved > 10 and peak > 0, (moved, peak)
            command(call, "until", "speed<1", "--timeout", "5s")
            assert check(call("describe"), "ok")["target"] == state["target"]
            check(call("fixture", command="pawn_trial_missing_velocity"), "ok")
            try:
                check(call("read", fields="speed"), "velocity_unavailable")
                position = check(call("read", fields="pos"), "ok")["pos"]
                command(call, "plan", "key W --seconds .5; read p1 speed", expected="velocity_unavailable")
                assert math.dist(position, check(call("read", fields="pos"), "ok")["pos"]) < 1
            finally:
                check(call("fixture", command="pawn_trial_restore_velocity"), "ok")
            assert check(call("read", fields="speed"), "ok")["speed"] < 1
            print("Missing velocity refused before movement, position and recovery verified")
        finally:
            check(call("finish_benchmark", expected_world=state["world"]), "ok")
