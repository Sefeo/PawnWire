# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Single Play on Third Person. Exercise both request paths and inspect the saved action edges."""
import math
import os
import time
from pathlib import Path

from cli import clips, pw
from tests.live import check, command, session, token
from tests.record import rec, wait
from tests.recorder_pawns import rows


def pad_pair(call):
    """Keep sending movement and jump even when the product would abort on the missing axis."""
    for mode in ("pad", "block"):
        command(call, "until", "grounded=true", "--timeout", "5s")
        command(call, "until", "speed<1", "--timeout", "5s")
        key = rec(call, "record")["id"]
        try:
            check(call("fixture", command="pawn_trial_" + mode), "ok")
            deadline = time.monotonic() + 6
            while True:
                result = call("fixture", command="pawn_trial_status")
                if result["status"] != "running":
                    check(result, "ok")
                    break
                assert time.monotonic() < deadline, mode
                time.sleep(.02)
        finally:
            assert rec(call, "record")["id"] == key
            wait(call)
        track = rows(Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Clips" / key)
        motion = [row for row in track["motion"] if row["event"] == "sample"]
        active = {row["action"] for row in track["actions"] if any(row.get("value", []))}
        assert {"IA_Move", "IA_Jump"} <= active, active
        assert math.dist(motion[0]["pos"][:2], motion[-1]["pos"][:2]) > 10
        assert max(row["pos"][2] for row in motion) > motion[0]["pos"][2] + 10
        assert any(row.get("key") == "Gamepad_RightX" and row.get("value", 0) < -.7 for row in track["keys"])
        first, last = (math.degrees(math.atan2(row["look"][1], row["look"][0]))
                       for row in (motion[0], motion[-1]))
        yaw = (last - first + 180) % 360 - 180
        assert ("IA_Look" in active) == (mode == "pad"), active
        assert (yaw < -5 if mode == "pad" else abs(yaw) < .1), yaw
        print(mode, key, "movement and jump passed, yaw", yaw)


def verify(pid):
    with session(pid) as call:
        state = check(call("describe"), "ok")
        try:
            assert state["capabilities"].get("inputs")
            command(call, "until", "grounded=true", "--timeout", "5s")
            bad = dict(test="inputs", cmd="inputs", ticks=5, controls=[dict(key="W", start=3, ticks=3)])
            for step in (dict(bad, cmd="read"), dict(bad, test="key"), dict(bad, cmd="until")):
                check(call("submit", test="batch", timeout=10, target=state["target"], id=token(),
                           steps=[dict(test="key", cmd="key", key="W", ticks=5), step]), "invalid_batch")
            for control, why in ((dict(key="Gamepad_LeftTrigger", start=0, ticks=1), "unsupported_control"),
                                 (dict(key="Gamepad_RightX", start=0, ticks=1, value=2), "invalid_axis"),
                                 (dict(key="W", start=0, ticks=.5), "invalid_interval"),
                                 (dict(key="W", start=0, ticks=1, hidden=True), "invalid_interval")):
                check(call("submit", test="inputs", ticks=5, controls=[control], target=state["target"],
                           id=token()), why)
            check(call("submit", test="inputs", ticks=5, controls=[dict(key="W", start=0, ticks=1)] * 2,
                       target=state["target"], id=token()), "overlapping_inputs")
            check(call("submit", test="batch", timeout=10, target=state["target"], id=token(),
                       steps=[dict(test="key", cmd="key", key="W", ticks=5), bad]), "invalid_interval")
            rec(call, "full")
            rec(call, "keys")
            key = rec(call, "record")["id"]
            try:
                result = command(call, "inputs", "--ticks", "32", "--button", "Gamepad_FaceButton_Bottom@2+5",
                                 "--axis", "Gamepad_LeftY=0.85", "--axis", "Gamepad_RightX=-0.8@2+28",
                                 expected="delivered")
                print(result)
                assert result["cleanup"] is True
                assert [(c["sent"], c["observed"], c["releases_observed"]) for c in result["controls"]] == [
                    (1, 1, 1), (32, 32, 1), (28, 28, 1)]
            finally:
                assert rec(call, "record")["id"] == key
                wait(call)
            track = rows(Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Clips" / key)
            actions = {}
            for row in track["actions"]:
                if row["event"] == "value":
                    actions.setdefault(row["action"], []).append((row["tick"], row["value"]))
            print(key, actions)
            active = [actions[name] for name in ("IA_Move", "IA_Look", "IA_Jump")]
            assert all(any(edges[0][1]) and not any(edges[-1][1]) for edges in active)
            assert max(edges[0][0] for edges in active) < min(edges[-1][0] for edges in active)
            motion = [r for r in track["motion"] if r["event"] == "sample"]
            assert math.dist(motion[0]["pos"], motion[-1]["pos"]) > 10
            assert any(not r["grounded"] for r in motion)
            assert max(r["pos"][2] for r in motion) > motion[0]["pos"][2] + 10
            initial, final = (math.degrees(math.atan2(r["look"][1], r["look"][0]))
                              for r in (motion[0], motion[-1]))
            yaw = (final - initial + 180) % 360 - 180
            assert yaw < -5, yaw
            edges = [(r["tick"] - result["scheduled_tick"], r["key"], r["event"], round(r.get("value", 0), 3))
                     for r in track["keys"] if r.get("key", "").startswith("Gamepad_")]
            assert edges == [(0, "Gamepad_LeftY", "axis", .85), (2, "Gamepad_FaceButton_Bottom", "down", 0),
                             (2, "Gamepad_RightX", "axis", -.8), (7, "Gamepad_FaceButton_Bottom", "up", 0),
                             (30, "Gamepad_RightX", "axis", 0), (32, "Gamepad_LeftY", "axis", 0)], edges
            print("raw ticks verified, yaw", yaw)
            command(call, "until", "grounded=true", "--timeout", "5s")
            plan = command(call, "plan", "inputs --ticks 8 --button W --axis Gamepad_RightX=.5@2+3; read p1 speed",
                           expected="completed")
            assert plan["rows"][0]["cleanup"] is True, plan
            # A consumed axis still has a viewport callback. It must not earn delivery.
            check(call("fixture", command="pawn_trial_consume"), "ok")
            try:
                blocked = command(call, "inputs", "--ticks", "32", "--button", "Gamepad_FaceButton_Bottom@2+5",
                                  "--axis", "Gamepad_LeftY=0.85", "--axis", "Gamepad_RightX=-0.8@2+28",
                                  expected="input_not_applied")
                assert blocked["controls"][-1]["observed"] == 1, blocked
                assert all(c["releases_observed"] == 1 for c in blocked["controls"]), blocked
                print("consumed", blocked)
            finally:
                check(call("fixture", command="pawn_trial_restore"), "ok")
            command(call, "until", "grounded=true", "--timeout", "5s")
            rec(call, "keys_off")
            rec(call, "record")
            try:
                command(call, "inputs", "--ticks", "10", "--button", "Gamepad_FaceButton_Bottom",
                        "--axis", "Gamepad_RightX=.5", expected="delivered")
            finally:
                hidden = rec(call, "record")["id"]
                wait(call)
            root = Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Clips" / hidden
            assert not any(b"Gamepad_" in file.read_bytes() for file in root.glob("*.json")), hidden
            visible = rows(root)
            assert not visible.get("keys"), hidden
            assert {"IA_Jump", "IA_Look"} <= {r.get("action") for r in visible["actions"] if any(r.get("value", []))}
            rec(call, "share")
            try:
                clip = clips.Clip(root.parent, hidden)
                assert not clip.info["drops"]
                for page in (clip.show(), clip.show(True), clip.read(pw.parse(["clip", "read", hidden]))):
                    assert "Gamepad_" not in str(page), page
            finally:
                rec(call, "withdraw")
            print("Keys off", hidden)
            for reason in ("cancelled", "timeout"):
                ident = token()
                hold = dict(id=ident, target=state["target"], test="inputs", ticks=300,
                            timeout=.3 if reason == "timeout" else 10,
                            controls=[dict(key="W", start=0, ticks=300),
                                      dict(key="Gamepad_RightX", value=.5, start=0, ticks=300)])
                check(call("submit", **hold), "running")
                check(call("submit", **hold), "running")
                check(call("submit", **dict(hold, ticks=299)), "id_conflict")
                time.sleep(.15 if reason == "cancelled" else .45)
                if reason == "cancelled":
                    check(call("control", id=ident, command="cancel"), reason)
                receipt = check(call("collect", id=ident), reason)
                assert all(c["sent"] and c["release_attempts"] == c["releases_observed"] == 1
                           for c in receipt["controls"]), receipt
                assert receipt["cleanup"] is False, receipt
                assert check(call("submit", **hold), reason)["controls"] == receipt["controls"]
                print(reason, receipt)
                # Fresh hold fails preflight if the previous release left either control down.
                time.sleep(.08)
                command(call, "inputs", "--ticks", "3", "--button", "W", "--axis", "Gamepad_RightX=-.5",
                        expected="delivered")
            for axis in ("Gamepad_LeftTriggerAxis", "Gamepad_RightTriggerAxis"):
                command(call, "inputs", "--ticks", "8", "--axis", axis + "=.75@0+4", "--axis", axis + "=.25@4+4",
                        expected="delivered")
            rec(call, "keys")
            pad_pair(call)
        finally:
            check(call("finish_benchmark", expected_world=state["world"]), "ok")
