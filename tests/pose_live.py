# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Run once on a fresh rendered WireTest benchmark PID. Ends the benchmark."""
import json
import math
import sys
import tempfile
from pathlib import Path

from cli import posecompare
from tests.live import check, command, session, token


def norm(v):
    return math.sqrt(sum(x * x for x in v))


def reject(call, base, fields, expected):
    payload = dict(base)
    payload.update(id=token(), art=True, pose=["hand_r"])
    payload.update(fields)
    result = check_raw_submit(call, payload)
    assert result["status"] == expected, (fields, result)
    assert result["status"] != "running", result


def check_raw_submit(call, payload):
    result = call("submit", **payload)
    # A rejected batch must fail synchronously before stepping any input.
    assert result["status"] != "running", result
    return result


def verify(pid):
    with session(pid) as call:
        state = check(call("describe"), "ok")
        assert state["benchmark_remaining_s"] > 10
        assert state["capabilities"]["pose_samples"] and state["capabilities"]["pawn_art"]
        try:
            if "--already-bound" not in sys.argv:
                check(call("fixture", command="art_cast"), "ok")

            # Capture a benign compiled batch template for native validation tests.
            captured = {}

            def spy(op, **kw):
                if op == "submit":
                    captured.update(kw)
                return call(op, **kw)

            from cli import pw
            check(pw.execute(spy, pw.parse(["plan", "--delta", "off", "wait .1"])), "completed")
            base = dict(captured, timeout=10)

            reject(call, base, {"pose": []}, "invalid_pose")
            reject(call, base, {"pose": ["a", "b", "c", "d", "e"]}, "invalid_pose")
            reject(call, base, {"pose": ["hand_r", "hand_r"]}, "invalid_pose")
            reject(call, base, {"pose": "hand_r"}, "invalid_pose")
            reject(call, base, {"pose": ["NoSuchBoneOrSocket_Pose"]}, "missing_pose_point")
            reject(call, base, {"pose_space": "screen"}, "invalid_pose_space")
            reject(call, base, {"attachment": "NoSuchComponent_Pose"}, "missing_attachment")
            reject(call, base, {"attachment": " "}, "invalid_attachment")
            # Pose fields without art=true are rejected before input.
            payload = dict(base, id=token(), pose=["hand_r"])
            payload.pop("art", None)
            assert check_raw_submit(call, payload)["status"] == "invalid_art"

            # Opt-in: plain and art-only plans omit pose.
            plain = command(call, "plan", "--delta", "off", "wait .1", expected="completed")
            assert "pose" not in plain
            art_only = command(call, "plan", "--art", "--delta", "off", "key G; wait .2", expected="completed")
            assert "pose" not in art_only

            # Native hand_r and bone/socket mix. Avoid assuming whether hand_r is a socket on all rigs.
            multi = command(call, "plan", "--pose", "hand_r,pelvis,head", "--delta", "off",
                            "wait .35", expected="completed")["pose"]
            print("MULTI_POSE", json.dumps(multi))
            assert multi["space"] == "player" and multi["clock"] == "sim_ms", multi
            assert multi["status"] == "observed" and not multi.get("binding_lost"), multi
            assert multi["samples"] >= 3 and len(multi["points"]) == 3, multi
            assert all(p["kind"] in ("bone", "socket") and "step_cm" in p for p in multi["points"]), multi

            four = command(call, "plan", "--pose", "hand_r,hand_l,pelvis,head", "--pose-space", "world",
                           "--delta", "off", "wait .3", expected="completed")["pose"]
            print("FOUR_POSE", json.dumps(four))
            assert four["space"] == "world" and len(four["points"]) == 4, four
            assert all(p["name"] in ("hand_r", "hand_l", "pelvis", "head") for p in four["points"]), four

            # Warm up Niagara shader compilation before measured attachment trials.
            command(call, "plan", "--art", "--delta", "off", "key J; wait .22; key L; wait .8", expected="completed")
            offsets = {}
            for key in ("T", "Y"):
                command(call, "plan", "key G; wait 2", expected="completed")
                result = command(call, "plan", "--pose", "hand_r", "--attachment", "CastBurst",
                                 "--delta", "off", f"key {key}; wait .6", expected="completed")
                pose = result["pose"]
                assert pose["status"] == "observed" and not pose.get("binding_lost")
                att = pose["attachment"]
                assert att["relative_to"] == "hand_r" and att["component"] == "CastBurst"
                assert norm(att["peak_offset_cm"]) <= att["max_cm"] + 0.2
                offsets[key] = att
            print("ATTACHMENT_T_Y", json.dumps(offsets))
            t_att, y_att = offsets["T"], offsets["Y"]
            assert y_att["min_cm"] - t_att["max_cm"] >= 15, offsets
            assert t_att["max_cm"] <= 10, offsets
            assert 18 <= y_att["min_cm"] <= 40, offsets

            # L resets FX relative location after Y: endpoint separation returns to hand origin.
            command(call, "plan", "key G; wait .5", expected="completed")
            after_y_l = command(call, "plan", "--pose", "hand_r", "--attachment", "CastBurst",
                                "--delta", "off", "key L; wait .5", expected="completed")["pose"]
            assert after_y_l["attachment"]["max_cm"] <= 10, after_y_l["attachment"]

            # Montage repeat take (like-for-like) and large-motion jump vs idle.
            command(call, "plan", "key G; wait .5", expected="completed")
            idle_pose = command(call, "plan", "--pose", "hand_r,hand_l,pelvis", "--delta", "off",
                                "wait .6", expected="completed")
            montage_a = command(call, "plan", "--art", "--pose", "hand_r,hand_l,pelvis", "--delta", "off",
                                "key J; wait .8", expected="completed")
            montage_b = command(call, "plan", "--art", "--pose", "hand_r,hand_l,pelvis", "--delta", "off",
                                "key J; wait .8", expected="completed")
            assert any(e["event"] == "montage_start" for e in montage_a["art"]["events"]), montage_a["art"]["events"]
            assert any(e["event"] == "montage_start" for e in montage_b["art"]["events"]), montage_b["art"]["events"]
            repeat_diff = posecompare.compare(montage_a, montage_b)
            # One slow editor frame is expected now and then. No other warning is acceptable.
            assert repeat_diff["comparable"] and all(w.startswith("sampling gaps") for w in repeat_diff["warnings"]), repeat_diff
            idle_ex = idle_pose["pose"]["points"][0]["excursion_cm"]
            ma_ex = montage_a["pose"]["points"][0]["excursion_cm"]
            mb_ex = montage_b["pose"]["points"][0]["excursion_cm"]
            print("MONTAGE_EXCURSION_CM", json.dumps({"idle": idle_ex, "a": ma_ex, "b": mb_ex}))
            # Verify large motion on real Jump animation (MM_Pistol_Fire_Montage moves hand_r <2 cm on unarmed ABP).
            jump_pose = command(call, "plan", "--pose", "hand_r,hand_l,pelvis", "--delta", "off",
                                "key SpaceBar; wait .7", expected="completed")
            command(call, "plan", "wait .8", expected="completed")
            jump_world = command(call, "plan", "--pose", "pelvis", "--pose-space", "world", "--delta", "off",
                                 "key SpaceBar; wait .7", expected="completed")
            jump_hand_ex = jump_pose["pose"]["points"][0]["excursion_cm"]
            jump_pelvis_world_ex = jump_world["pose"]["points"][0]["excursion_cm"]
            print("JUMP_EXCURSION_CM", json.dumps({"idle_hand_r": idle_ex, "jump_hand_r": jump_hand_ex,
                                                   "jump_pelvis_world": jump_pelvis_world_ex}))
            assert jump_hand_ex > idle_ex + 5, (idle_ex, jump_hand_ex)
            assert jump_pelvis_world_ex > 20, jump_pelvis_world_ex
            command(call, "plan", "key G; wait .3", expected="completed")

            # Combined art + pose timeline shares simulation clock and does not duplicate events across plans.
            combo = command(call, "plan", "--art", "--pose", "hand_r", "--attachment", "CastBurst",
                            "--delta", "off", "key J; wait .22; key L; wait .8", expected="completed")
            assert "pose" in combo and "art" in combo
            starts = [e for e in combo["art"]["events"] if e["event"] == "montage_start"]
            bursts = [e for e in combo["art"]["events"] if e["event"] == "activated" and e["source"] == "CastBurst"]
            assert len(starts) == 1 and len(bursts) == 1, combo["art"]["events"]
            assert combo["pose"]["attachment"]["max_cm"] < 10  # L origin at hand socket

            # End-to-end offline pose-compare CLI over saved JSON receipts.
            with tempfile.TemporaryDirectory() as tmp:
                f1, f2 = Path(tmp) / "a.json", Path(tmp) / "b.json"
                f1.write_text(json.dumps(montage_a), encoding="utf8")
                f2.write_text(json.dumps(montage_b), encoding="utf8")
                from cli import pw as cli_pw
                import io
                import contextlib
                out = io.StringIO()
                argv = sys.argv
                try:
                    sys.argv = ["pw", "pose-compare", str(f1), str(f2)]
                    with contextlib.redirect_stdout(out):
                        rc = cli_pw.main()
                finally:
                    sys.argv = argv
                assert rc == 0
                parsed_diff = json.loads(out.getvalue())
                assert parsed_diff["comparable"]
        finally:
            check(call("finish_benchmark", expected_world=state["world"]), "ok")


if __name__ == "__main__":
    verify(int(sys.argv[1]))
