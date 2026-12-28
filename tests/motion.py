# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Motion integration in the disposable unattended two-world PIE fixture."""
import sys
import math
from tests.record import rec

from tests.live import session, command, check
from tests.pie import fixture, wait_for_world


def exercise(call, drive):
    fixture(call, "motion_fixture")
    result = command(call, "motion", "scan", "--tag", "MotionFixture",
                     "--seconds", ".1", expected="completed")
    assert len(result["rows"][0]["tracks"]) == 1, result
    arm = "motion arm x --tag MotionFixture --component FlightPoint"
    if not drive:
        command(call, "plan", arm + "; follow @x", expected="read_only")
        return

    def run(program):
        return command(call, "plan", program, expected="completed")

    result = run("motion arm f --include spawned --class PawnWireTestAnchor; key K; await motion @f --event destroy")
    rows = check(call("motion_show", id=result["id"]), "ok")["samples"]
    assert [p["event"] for p in rows] == ["spawn", "destroy"], rows
    assert rows[0]["tick"] == rows[1]["tick"], rows
    result = run(arm + "; motion predict @x --mode projectile --speed 6000; follow @x --seconds .2")
    assert result["rows"][1]["flight_s"] > 0 and result["rows"][2]["frames"] > 0, result
    result = run(arm + "; engage @x --key L --degrees 15 --timeout 2")
    assert result["rows"][-1]["viewport_up"], result
    fixture(call, "face_away")
    result = command(call, "plan", arm + "; engage @x --mode melee --reach 1000 --degrees 15 --key L --timeout .25",
                     expected="timeout")
    row=result["rows"][-1]
    assert row["facing_deg"]>90 and row["error_deg"]<15 and "press_tick" not in row, row
    fixture(call, "face_toward")
    result=run(arm + "; engage @x --mode melee --reach 1000 --degrees 15 --key L --timeout .5")
    assert result["rows"][-1]["viewport_up"], result
    result = run(arm + "; key J --ticks 14; await motion @x --event launch; motion report @x")
    track = result["rows"][-1]["motion"]
    assert track["ended"] and abs(track["path_cm"] - 3000) < 1, track
    assert abs(track["launch_speed"] - 20000) < 400, track
    rows = check(call("motion_show", id=result["id"]), "ok")["samples"]
    assert rows[0]["root"] == rows[-1]["root"], rows
    assert rows[-1]["sim_s"] - track["launch_s"] < .2, rows
    fixture(call, "motion_fixture")
    result = run(arm + "; key B; await motion @x --check speed>50; motion predict @x --mode projectile --speed 2500; follow @x --seconds 1.5")
    follow = result["rows"][-1]
    assert follow["motion"]["path_cm"] > 150 and follow["aligned_fraction"] > .4, follow
    rows = check(call("motion_show", id=result["id"]), "ok")
    assert rows["next"] == 24 and check(call("motion_show", id=result["id"], cursor=24), "ok")["samples"][0]["seq"] == 24
    fixture(call, "clear_motion")
    print("Motion PASS", track, follow)
    fixture(call, "motion_fixture")
    fixture(call, "face_toward")
    result = run(arm + " --radius 180; engage @x --mode melee --start-key N --key L --reach 180 --degrees 15 --min-speed 300; await motion @x --event crossing")
    press, crossing = result["rows"][1:]
    dt = crossing["motion"]["estimated_crossing_s"] - press["press_sim_s"]
    assert .075 <= dt <= .18, (dt, result)
    fixture(call, "clear_motion")
    print("Incoming reaction lead", dt)
    # Independent geometric score. Integrate the virtual shot along the actual press
    # view, compare against subsequent measured target positions, never the solver aim.
    hits = {"hitscan": 0, "projectile": 0}
    for i in range(10):
        for mode in (list(hits) if i % 2 else list(reversed(hits))):
            fixture(call, "motion_fixture")
            result = run(arm + f"; engage @x --mode {mode} --start-key V --key L --speed 2000 --min-speed 150 --degrees 2; motion report @x --tail .5")
            press=result["rows"][1]
            rows=[]
            cursor=0
            while True:
                page=check(call("motion_show",id=result["id"],cursor=cursor),"ok")
                rows.extend(page["samples"])
                if "next" not in page:
                    break
                cursor=page["next"]
            start=next(p for p in reversed(rows) if p["tick"] < press["press_tick"])
            def miss(p):
                travel=2000*(p["sim_s"]-press["press_sim_s"])
                return math.dist([a+travel*b for a,b in zip(start["camera"],start["forward"])],p["pos"])
            hits[mode]+=min(map(miss,rows))<45
            fixture(call,"clear_motion")
    print("Geometric passes within 45 cm per 10 shots",hits)
    assert hits["projectile"] > hits["hitscan"],hits


def verify(pid):
    previous = error = None
    for _ in range(2):
        state = wait_for_world(pid, previous)
        with session(pid) as call:
            try:
                if not error:
                    if previous and state["drive"]:
                        rec(call,"full")
                    exercise(call, state["drive"])
                    if previous and state["drive"]:
                        rec(call,"off")
            except Exception as exc:
                print("Motion failure", repr(exc))
                error = exc
            finally:
                fixture(call, "done")
        previous = state
    if error:
        raise error


if __name__ == "__main__":
    verify(int(sys.argv[1]))
