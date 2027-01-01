# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""A recorded jump and run becomes a guarded case. It passes, and fails when jumping is broken. At half the
recorded frame rate the same ticks cover about twice the distance, and the result says so."""
import json
import math
import os
from pathlib import Path
import tempfile
import time

from cli import clips, pw
from tests import live
from tests.record import rec, wait


def settle(call):
    live.command(call, "until", "grounded=true", "--timeout", "5s")
    live.command(call, "until", "speed<1", "--timeout", "5s")


def fixture(call, command):
    return live.check(call("fixture", command=command), "ok")


def position(call):
    settle(call)
    return live.check(call("read", fields="pos"), "ok")["pos"][:2]


def verify(pid):
    with live.session(pid) as call, tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        mode = rec(call, "status")["summary"].split()[0].lower()
        settle(call)
        try:
            fixture(call, "maxfps_60")
            fixture(call, "jumps_count")
            rec(call, "full")
            rec(call, "keys")
            key = rec(call, "record")["id"]
            try:
                # The jump is on the spot, so the distance below is the walk alone. It stays short of the scenery.
                # X is bound to nothing. It fills the pause, which a draft would otherwise ask a person to review.
                live.command(call, "inputs", "--ticks", "95", "--button", "SpaceBar@0+8", "--button", "X@0+60",
                             "--button", "W@60+35",
                             expected="delivered")
                time.sleep(1.5)
            finally:
                assert rec(call, "record")["id"] == key
                wait(call)
            rec(call, "share")
            try:
                draft_path, case = folder/"run.pwdraft.json", folder/"run.pw.json"
                info = clips.execute(pw.parse(["clip", "draft", key, "--output", str(draft_path)]))
                draft = json.loads(draft_path.read_bytes())
                print("draft", info["issues"], [(p["key"], p["ticks"]) for p in draft["presses"]],
                      sorted(draft["start_samples"]), [(c["fact"], c["field"], c["observed"])
                                                       for c in draft["check_candidates"]])
                assert not info["issues"] and sorted(p["key"] for p in draft["presses"]) == ["SpaceBar", "W", "X"]
                # The reviewer keeps the jump counter and says that one jump is the right result.
                draft.update(review=[], package="/Game/ThirdPerson/Lvl_ThirdPerson",
                             start_samples={"test.jumps": draft["start_samples"]["test.jumps"]},
                             check_candidates=[dict(c, op="==", expected=1) for c in draft["check_candidates"]
                                               if c["fact"] == "test.jumps"])
                assert [c["observed"] for c in draft["check_candidates"]] == [1], draft["check_candidates"]
                draft_path.write_text(json.dumps(draft), encoding="utf8")
                pw.scenarios.guarded.review(pw.parse(["review", str(draft_path), "--output", str(case)]),
                                            pw.scenarios.compile_case, pw.parse, pw._compile_plan)
            finally:
                rec(call, "withdraw")
            doc = json.loads(case.read_bytes())
            steps, recorded = doc["steps"], doc["recorded_fps"]
            print("case", steps, "recorded at", recorded, "fps")
            assert 40 <= recorded <= 65, recorded    # A cap of 30 then differs by more than the allowed quarter.
            assert steps[0] == "guard start" and steps[1].startswith("inputs --ticks ")
            assert "--button SpaceBar@0+" in steps[1] and "--button W@60+" in steps[1], steps
            walk = steps[1].split("W@60+")[1].split()[0]
            walked = {}
            for broken, rate in ((False, 60), (False, 30), (True, 60)):
                fixture(call, f"maxfps_{rate}")
                before = position(call)
                if broken:
                    fixture(call, "jumps_break")
                fixture(call, "jumps_count")    # The guard needs a count of zero again.
                out = folder/(live.token()+".json")
                report = live.command(call, "case", str(case), "--output", str(out),
                                      expected="assertion_failed" if broken else "completed")
                assert report["cleanup"] and report["verdict"] == ("FAIL" if broken else "PASS"), report
                distance = round(math.dist(before, position(call)))
                print("jump broken" if broken else "healthy", "at", rate, "fps", report["status"], report["verdict"],
                      f"walked {distance} cm", report.get("notice"), report.get("first_failure"))
                if not broken:
                    walked[rate] = distance
                    notice = report.get("notice")
                    if rate == 60:
                        assert notice is None, notice
                    else:
                        assert notice.startswith(f"Recorded at {recorded} fps, replayed at "), notice
                # Walk back, so that each run starts where the last one did.
                live.command(call, "inputs", "--ticks", walk, "--button", "S", expected="delivered")
            assert walked[30] > 1.4 * walked[60], walked
        finally:
            call("fixture", command="maxfps_off")
            call("fixture", command="jumps_mend")
            fixture(call, "jumps_off")
            rec(call, "keys_off")
            rec(call, mode)
