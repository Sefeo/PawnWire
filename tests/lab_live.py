# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Warm Lab checks. Launch with --no-setup except for legacy, callback and compatibility."""
import json
import math
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
import traceback

from cli import clips, peers, pw
from tests import lab_trial as trial, live
from tests.access_checks import manifest, play, reopened, send, until
from tests.live import check, command, token
from tests.pie import fixture
from tests.record import rec, wait


def state(call):
    return check(call("describe"), "ok")


def toggle(call, enabled):
    assert fixture(call, "access_lab")["lab"] is enabled


def access_label(call, held):
    label = fixture(call, "access_seen")["label"]
    expected = "Live access (Lab hold - use Resume or Stop)" if held else "Live access"
    assert label == expected, label
    print("submenu", label, flush=True)


def setup(operation, name="", **args):
    return dict(cmd="setup", operation=operation, name=name, args=args)


def key(name):
    return dict(cmd="key", test="key", key=name, ticks=3)


def batch(call, *steps, expected="completed", **kw):
    ident = token()
    s = state(call)
    result = call("submit", test="batch", id=ident, target=s["target"], steps=list(steps),
                  timeout=6, adapter_revision=s["adapter_revision"], **kw)
    if result["status"] == "running":
        result = call("collect", id=ident, block=True)
    else:
        check(call("collect", id=ident), "unknown_run")
    return check(result, expected)


def mark(call, modified):
    s = state(call)
    assert bool(s.get("modified")) == modified and not s.get("history_unknown"), s
    return s


def pos(call):
    return check(call("read", fields="pos"), "ok")["pos"]


def fresh(pid):
    play(pid, "restart", "--any", "--single")
    with live.session(pid) as call:
        command(call, "until", "grounded=true", "--timeout", "4s")
        mark(call, False)


def case(call, folder, modified):
    path = folder / "check.pw.json"
    path.write_text(json.dumps(dict(version=1, steps=["expect pawn#exists=true within=1"])), encoding="utf8")
    result = command(call, "case", str(path), "--output", str(folder / f"{modified}.json"), expected="completed")
    assert result["verdict"] == "PASS" and result["clean_pass"] != modified and result["modified"] == modified, result
    print("case PASS modified", modified, "clean_pass", result["clean_pass"])


def access_transition(pid, count):
    # Switching access replaces the pipe. Retry only the observation, never the menu action.
    try:
        seen = send(pid, "access_seen")
    except pw.WireError as error:
        if str(error) in ("pipe_missing", "disconnected") or str(error).startswith("no_session:"):
            return None
        raise
    return seen if len(seen["steps"]) == count else None


def menu(pid, folder):
    with live.session(pid) as call:
        command(call, "until", "grounded=true")
        initial = mark(call, False)
        caps = initial["capabilities"]
        assert not fixture(call, "access_seen")["launch_setup"]
        assert initial["drive"] and not any(caps[k] for k in ("lab", "legacy_setup", "setup"))
        for op in ("lab", "set_access", "enable_lab"):
            check(call(op, enabled=True), "unknown_op")
        check(call("play", action="lab"), "unsupported_action")
        here = pos(call)
        place = setup("place", x=here[0]+50, y=here[1], z=here[2])
        denied = batch(call, place, expected="setup_disabled", lab=True)
        assert "Lab mode" in denied["fix"] and math.dist(here, pos(call)) < .1, denied
        check(call("teleport"), "setup_disabled")
        print("launch_setup=false, direct grants refused, setup_disabled displacement <0.1 cm", denied["fix"])
        toggle(call, True)
        assert mark(call, False)["pixels"] == initial["pixels"]
        fixture(call, "access_read")
    try:
        seen = until("downgrade", lambda: access_transition(pid, 1))
        assert not seen["lab"]
        with live.session(pid) as call:
            assert not state(call)["drive"]
            toggle(call, False)
            batch(call, place, expected="read_only")
    finally:
        send(pid, "access_restore")
    until("drive", lambda: access_transition(pid, 2))
    with live.session(pid) as call:
        assert not mark(call, False)["capabilities"]["lab"]
        toggle(call, True)
        result = batch(call, place)
        moved = math.dist(here, pos(call))
        assert moved > 40 and result["modified"] and not result["inherited_modified"], result
        assert result["last_intervention"]["operation"] == "place" and "first_input" not in result
        print("downgrade clears tick, read_only, drive tick on, place moved cm", moved, result["last_intervention"])
        ident = token()
        check(call("submit", test="batch", id=ident, target=state(call)["target"], timeout=8,
                   steps=[dict(key("W"), ticks=300), key("J")]), "running")
        until("W moves", lambda: call("read", fields="speed").get("speed", 0) > 0)
        toggle(call, False)
        stopped = check(call("collect", id=ident), "lab_disabled")
        row, = stopped["rows"]
        assert stopped["cleanup"] and row["viewport_down"] and row["release_tick"] >= row["press_tick"], stopped
        command(call, "until", "speed<1", "--timeout", "4s")
        batch(call, place, expected="setup_disabled")
        assert not mark(call, True)["capabilities"]["setup"]
        print("untick while held released W", row["press_tick"], row["release_tick"], "second key skipped")


def optional(pid, folder):
    fresh(pid)
    with live.session(pid) as call:
        if not state(call)["capabilities"]["lab"]:
            toggle(call, True)
        fixture(call, "access_optional")
        try:
            read = dict(cmd="adapter", name="test.optional", mode="read", args=dict(available=False))
            shape = dict(cmd="shape", query="shape", checks=[], mesh="f00000000-1")
            here = pos(call)
            for label, step in [
                ("missing check", dict(read, expect=dict(n=1), within=0)),
                ("comparison", dict(shape, compare="base")),
                ("shape check", dict(shape, checks=[dict(field="bow", cmp=">", threshold=1)])),
                ("mutation", setup("face", yaw=40)), ("key", key("J")),
                ("hidden input", dict(cmd="read", test="key", key="J")),
                ("bind", dict(read, bind="bad")), ("sampling", dict(read, sample=True)),
            ]:
                batch(call, key("W"), dict(step, optional=True), expected="invalid_batch")
                print(label, "invalid_batch before W")
            batch(call, key("W"), dict(read, optional="true"), expected="invalid_batch")
            assert math.dist(pos(call), here) < .1
            batch(call, read, expected="probe_unavailable")
            result = batch(call, dict(read, optional=True), dict(read, args=dict(available=True), optional=True), key("W"))
            absent, present, sent = result["rows"]
            assert (absent["status"], absent["reason"]) == ("none", "probe_unavailable")
            assert present["fields"]["n"] == 1 and sent["viewport_down"] and result["first_input"]["step"] == 3
            print("required probe_unavailable, optional none, healthy n=1, W dispatched step 3")
            skipped = batch(call, dict(read, args=dict(available=True), fact_condition=True, expect=dict(n=2), within=0,
                                       cmd="if"), setup("face", yaw=80), key("J"), dict(cmd="end"))
            assert skipped["rows"][1]["skipped"] and skipped["rows"][2]["skipped"]
            assert "first_input" not in skipped and "last_intervention" not in skipped
            mark(call, False)
            print("skipped setup and key leave Play clean")
        finally:
            fixture(call, "access_optional_off")


def evidence(result):
    fields = ("status", "modified", "setup", "inherited_modified", "first_input", "last_intervention", "after_input")
    print(json.dumps({k: result[k] for k in fields if k in result}))


def sequence(pid, folder):
    fresh(pid)
    with live.session(pid) as call:
        if not state(call)["capabilities"]["lab"]:
            toggle(call, True)
        bookmark = folder / "start.json"
        command(call, "bookmark", str(bookmark), expected="ok")
        clean = batch(call, setup("save", "origin"), setup("inspect"))
        assert not clean.get("modified") and "first_input" not in clean and "last_intervention" not in clean
        batch(call, setup("restore", "missing"), expected="unknown_pose")
        mark(call, False)
        case(call, folder, False)
        result = batch(call, setup("face", yaw=30), key("J"))
        evidence(result)
        assert result["first_input"]["step"] == 2 and result["first_input"]["tick"] == result["rows"][1]["press_tick"]
        assert result["last_intervention"]["step"] == 1 and not result["after_input"]
        assert result["modified"] and not result["inherited_modified"]
        mixed = batch(call, key("J"), setup("face", yaw=45))
        evidence(mixed)
        assert mixed["after_input"] and mixed["inherited_modified"] and mixed["first_input"]["step"] == 1
        assert mixed["last_intervention"]["tick"] == mixed["rows"][1]["tick"] >= mixed["first_input"]["tick"]
        assert mixed["last_intervention"]["step"] == 2
        inherited = batch(call, dict(cmd="read", fields="pos"))
        evidence(inherited)
        assert inherited["inherited_modified"] and inherited["modified"] and "last_intervention" not in inherited
        assert "first_input" not in inherited
        case(call, folder, True)
        assert call("collect", id=clean["id"]) == clean
        assert call("collect", id=mixed["id"]) == mixed
        print("bookmark/save/inspect/missing pose clean, old clean and mixed receipts unchanged")
        fixture(call, "access_cancel")
        fixture(call, "access_late")
        mark(call, True)
        print("cancel and late start callbacks preserve mark")
        for text, cmd in [("mouse 3 1 --ticks 3", "mouse"), ("do IA_Move --value=0,1 --ticks 3", "do")]:
            result = command(call, "plan", text, "--no-save", expected="completed")
            assert result["first_input"]["cmd"] == cmd and result["first_input"]["step"] == 1
            evidence(result)
        command(call, "until", "speed<1", "--timeout", "4s")
        x, y, z = pos(call)
        steering = command(call, "plan", f"aim --at={x-300:.2f},{y+300:.2f},{z+70:.2f}",
                           "--no-save", expected="completed")
        assert steering["first_input"]["cmd"] == "traverse"
        evidence(steering)
        tp = command(call, "tp", str(bookmark), expected="ok")
        assert tp["modified"] and tp["setup"] == "fixture" and tp["operation"] == "teleport"
        assert mark(call, True)["setup"] == "fixture"
        print("fixture mark survives teleport at tick", tp["tick"])
    fresh(pid)
    with live.session(pid) as call:
        if not state(call)["capabilities"]["lab"]:
            toggle(call, True)
        command(call, "bookmark", str(folder / "fresh.json"), expected="ok")
        tp = command(call, "tp", str(folder / "fresh.json"), expected="ok")
        assert tp["modified"] and tp["setup"] == "teleport" and tp["operation"] == "teleport"
        assert mark(call, True)["setup"] == "teleport"
        print("fresh teleport marked tick", tp["tick"])


def clicks(pid, folder):
    from tests.click_live import buttons
    fresh(pid)
    with live.session(pid) as call:
        fixture(call, "buttons")
        try:
            buttons(call)
            missing = batch(call, dict(cmd="click", test="click", button="AbsentButton"), expected="no_widget")
            assert "first_input" not in missing and call("fixture", command="clicked")["status"] == "0"
            # The short list can include painted buttons before Slate can hit them.
            # Use the latest scan's IDs and never retry an actual dispatch.
            for _ in range(50):
                scan = command(call, "ui", expected="ok")
                ids = [row["button"] for row in scan["buttons"][-2:]]
                rows = [row for row in scan["widgets"] if row.get("id") in ids]
                if len(rows) == 2 and not any(row.get("covered") for row in rows):
                    break
                time.sleep(.1)
            else:
                raise AssertionError("the two painted buttons never became unobstructed")
            result = batch(call, dict(cmd="click", test="click", button=ids[0]))
            assert result["rows"][0]["pointer"]["down_handled"] and result["first_input"]["cmd"] == "click"
            assert call("fixture", command="clicked")["status"] == "1"
            print("absent button no dispatch, delivered click counted once")
            evidence(result)
        finally:
            fixture(call, "done")  # Leave UI-only input mode before a key calibration.


def cycle(pid, recording):
    send(pid, "access_cycle")
    until("access off", lambda: not manifest(pid).exists())
    reopened(pid)
    with live.session(pid) as call:
        s = mark(call, True)
        assert s["history"] is recording and not s["capabilities"]["lab"]
        assert batch(call, dict(cmd="read", fields="pos"))["inherited_modified"]
        toggle(call, True)
        print("access cycle history", recording, "tick cleared, mark inherited")


def interrupted(pid, folder):
    fresh(pid)
    with live.session(pid) as call:
        if not state(call)["capabilities"]["lab"]:
            toggle(call, True)
        found = rec(call, "status")["summary"].split()[0].lower()
        assert found in ("off", "lite", "full")
        rec(call, "off")
        assert not state(call)["history"]
        here = pos(call)
        s = state(call)
        tp = check(call("teleport", project=s["project"], map=s["map"], target=s["target"], pos=here), "ok")
        assert tp["modified"] and tp["setup"] == "teleport"
    cycle(pid, False)
    with live.session(pid) as call:
        rec(call, "full")
        rec(call, "record")
        # The unattended helper stays registered across Play worlds in a warm editor.
        if "test.interrupt" not in state(call)["fixtures"]:
            fixture(call, "access_interrupt")
        assert state(call)["fixtures"]["test.interrupt"] == "secret:string"
        step = setup("call", "test.interrupt", secret="private_marker_argument")
        step["revision"] = state(call)["fixtures"]["revision"]
        result = batch(call, step, key("J"), expected="target_changed")
        evidence(result)
        row, = result["rows"]
        assert row["operation"] == "call" and row["status"] == "target_changed" and row["modified"]
        assert result["last_intervention"]["tick"] == row["tick"] and "first_input" not in result
        until("pawn lost", lambda: state(call)["subject"]["kind"] == "none")
        fixture(call, "access_respawn")
        until("respawn", lambda: state(call)["subject"]["kind"] == "character")
        assert mark(call, True)["setup"] == "fixture"
        print("fixture destroyed pawn, respawn still modified")
    cycle(pid, True)
    with live.session(pid) as call:
        try:
            ident = rec(call, "record")["id"]
            wait(call)
            print("recording", ident)
            rec(call, "share")
            try:
                clip = clips.Clip(Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Clips", ident)
                rows = [r for _, r in clip.rows(pw.parse(["clip", "read", ident, "--tracks", "markers"]))]
                data = json.dumps(rows)
                assert "target_changed" in data and "private_marker_argument" not in data, rows
                assert '"target":' not in data and '"ticket":' not in data, rows
                print("fixture marker contains outcome without ticket or private argument")
            finally:
                rec(call, "withdraw")
        finally:
            rec(call, found)
        old = state(call)["world"]
        fixture(call, "access_travel")
        until("new world", lambda: (s := call("describe")).get("world") not in (None, old) and s["status"] == "ok")
        mark(call, True)
        print("level travel changed world, preserved mark")
    fresh(pid)
    print("confirmed fresh Play clean")


def network(pid, folder):
    from tests.lab_setup_live import prepare
    with live.session(pid) as call:
        if not state(call)["capabilities"]["lab"]:
            toggle(call, True)
        origin = state(call)
        steps = [prepare(origin), key("W")]

    def deny_managed(call, target):
        options = dict(test="batch", target=target, steps=steps, timeout=3,
                       adapter_revision=origin["adapter_revision"])
        check(call("submit", id=token(), **options), "single_player_only")
        check(call("submit", id=token(), expected_world=origin["world"], **options), "session_changed")

    play(pid, "restart", "--any", "--players", "2", "--server", "dedicated")
    with live.session(pid) as call:
        s = state(call)
        if s["lab"]:
            toggle(call, False)
        s = state(call)
        assert s["multiplayer_pie"] and not s["setup"] and not s["legacy_setup"]
        lanes = []
        for node in s["peers"]:
            if node["seat"]:
                action = next(a for a in node["actions"] if a["name"] == "IA_Move")
                lanes.append(dict(peer=node["seat"], action=action["handle"], ticks=18, value=[0, 1], offset_ms=0))
        assert len(lanes) == 2
        profile = dict(peer="@c2", outbound=dict(NetPktLag=80, NetPktLoss=0, NetPktDup=0, NetPktOrder=False))
        try:
            peers.validate_setup(dict(setup=[profile]), False)
        except ValueError as error:
            assert "--allow-setup" in str(error)
        else:
            raise AssertionError("profile consent bypass")
        peers.validate_setup(dict(setup=[profile]), True)
        params = dict(test="parallel", lanes=lanes, target=s["target"], max_skew_ms=60,
                      max_late_ms=100, timeout_ms=5000, observe_ms=900, setup=profile)
        check(call("submit", id=token(), **params), "setup_disabled")
        toggle(call, True)
        assert state(call)["setup"] and state(call)["lab"]
        check(call("submit", test="batch", target=s["target"], steps=[setup("face", yaw=30)],
                   timeout=3, id=token()), "single_player_only")
        check(call("teleport"), "single_player_only")
        deny_managed(call, s["target"])
        ident = token()
        check(call("submit", id=ident, **params), "running")
        stopped = check(call("control", id=ident, command="cancel"), "cancelled")
        assert stopped["network"]["@c2"]["NetPktLag"] == 80 and stopped["cleanup"]
        assert stopped["baseline"] == stopped["restored"] == state(call)["network"]
        toggle(call, False)
        print("single_player_only for batch/teleport, profile requires consent and grant, 80 ms restored to baseline")
    play(pid, "restart", "--any", "--players", "2", "--server", "listen")
    with live.session(pid) as call:
        if not state(call)["lab"]:
            toggle(call, True)
        s = state(call)
        assert s["multiplayer_pie"] and s["lab"]
        deny_managed(call, s["target"])
        toggle(call, False)
        print("dedicated and listen refused managed setup and stale world")
    fresh(pid)


def motion(pid, folder):
    """The fixture puts a stationary FlightPoint 700 cm down the camera axis."""
    with live.session(pid) as call:
        command(call, "until", "grounded=true", "--timeout", "4s")
        fixture(call, "motion_fixture")
        try:
            arm = "motion arm x --tag MotionFixture --component FlightPoint"
            for height in (0, 120):
                plan = arm + f"; follow @x --height {height} --degrees 2 --seconds .4"
                result = command(call, "plan", plan, "--no-save", expected="completed")
                row = result["rows"][1]
                assert row["frames"] > 0 and not row.get("blocked_frames"), row
                assert "press_tick" not in row and "input_unknown" not in result, result
                if height:
                    first = result["first_input"]
                    assert first["step"] == 2 and first["cmd"] == "motion" and first["tick"] > 0, first
                    assert row["aligned_fraction"] < 1, row
                else:
                    assert row["aligned_fraction"] == 1 and "first_input" not in result, result
                print("follow height cm", height, "frames", row["frames"], "first_input", result.get("first_input"))
        finally:
            fixture(call, "clear_motion")


def legacy(pid, folder):
    with live.session(pid) as call:
        command(call, "until", "grounded=true")
        initial = mark(call, False)
        caps = initial["capabilities"]
        seen = fixture(call, "access_seen")
        assert seen["launch_setup"] and initial["drive"] and caps["legacy_setup"] and caps["setup"]
        assert not seen["lab"] and not caps["lab"]
        batch(call, control("hold"), expected="setup_disabled")
        here = pos(call)
        goal = [here[0]+50, *here[1:]]
        result = batch(call, setup("place", x=goal[0], y=goal[1], z=goal[2]))
        after = pos(call)
        assert math.dist(goal, after) < 1 and result["modified"], (here, after, result)
        assert not mark(call, True)["capabilities"]["lab"]
        print("fresh legacy_setup=true setup=true lab=false clean->modified place cm", math.dist(here, after))
        result = command(call, "plan", "setup call test.motion_fixture", expected="completed")
        assert result["rows"][0]["fields"]["ready"]
        fixture(call, "clear_motion")
        print("legacy hold refused, registered fixture PASS")


def mesh_reply(call, op):
    result = call("fixture", command="lab_mesh_"+op)
    assert result["status"].startswith("{"), result
    return json.loads(result["status"])


def slope(pid, folder):
    failures = []
    with live.session(pid) as call:
        if not state(call)["capabilities"]["lab"]:
            toggle(call, True)
        command(call, "until", "grounded=true")
        for label in ("0", "27", "40", "50", "0_side", "0_low"):
            try:
                stage = mesh_reply(call, "slope_"+label)
                x, y, z = stage["center"]
                target = z + 10 + stage["half"]
                height = f"z={target-5}" if label == "0_low" else f"z={z+300} floor=true"
                fault = label in ("0_side", "0_low")
                tail = "key J" if fault else "wait .3; until grounded=true; read p1 pos"
                plan = f"setup place x={x} y={y} {height}; {tail}"
                result = pw.execute(call, pw.parse(["plan", plan, "--no-save"]))
                presses = int(call("fixture", command="lab_mesh_attacks")["status"])
                (folder / f"slope-{label}.json").write_text(json.dumps(
                    dict(stage=stage, plan=plan, result=result, presses=presses), indent=2))
                rows = result.get("rows", [])
                first = rows[0] if rows else {}
                print(label, result["status"], "requested", first.get("requested"),
                      "actual", first.get("actual"), "end", rows[-1].get("pos") if rows else None,
                      "J", presses, flush=True)
                assert presses == 0
                expected = "placement_adjusted" if fault else "no_stand_point" if label == "50" else "completed"
                assert result["status"] == expected, (label, result["status"], expected)
                if expected == "completed":
                    requested = first["requested"]
                    assert math.dist(first["actual"], requested) <= 1
                    assert rows[-1]["cmd"] == "read" and math.dist(rows[-1]["pos"], requested) <= 3
                    if label == "0":
                        assert abs(requested[2] - target - 2) < .1
            except Exception:
                traceback.print_exc()
                failures.append(label)
            finally:
                fixture(call, "lab_mesh_clear")
    assert not failures, failures


def track_mesh(call, name):
    return check(call("read", query="track", filter="Lab"+name), "ok")


def arch(row, axes, whole, samples, provider="dynamic"):
    assert row["provider"] == provider and row["topology"] == "indexed", row
    assert row["contour_quality"] == "projected_mask" and (row["regions"], row["holes"]) == (1, 0)
    assert row["samples"] == row["referenced_vertices"] == samples and row["triangles"] == (40 if whole else 20)
    expected = (200, 48, 39.8, .198, 1) if whole else (100, 48, 10, .1, 6/11)
    values = [row[k] for k in ("width", "height", "bow", "concavity", "symmetry")]
    assert math.dist(values, expected) < .001, (values, expected)
    assert math.dist(row["measured_size_cm"], [0, expected[0], 48]) < .001
    anchors = [(11, 11.6), (189, 11.6), (100, 44), (100, 36), (100, 36)] if whole else [
        (11, 11.6), (100, 36), (51, 34), (40, 21.6), (51, 26)]
    for name, (y, z) in zip(("left", "right", "top", "bottom", "occupied"), anchors):
        goal = [p+y*r+z*u for p, r, u in zip(axes["origin"], axes["right"], axes["up"])]
        assert math.dist(row[name], goal) < .01, (name, row[name], goal)
    print(row["name"], "samples", samples, "width height bow concavity symmetry", values, "5 anchors OK")


def geometry(pid, folder):
    with live.session(pid) as call:
        data = {}
        try:
            axes = data["axes"] = mesh_reply(call, "spawn")
            before = data["before"] = track_mesh(call, "Cut")
            whole = data["whole"] = track_mesh(call, "Whole")
            compact = data["compact"] = track_mesh(call, "Compact")
            cut = data["cut"] = mesh_reply(call, "cut")
            after = data["after"] = track_mesh(call, "Cut")
            control = data["control"] = track_mesh(call, "Whole")
            arch(before, axes, True, 42)
            arch(whole, axes, True, 42)
            arch(compact, axes, False, 22)
            arch(after, axes, False, 22)
            arch(control, axes, True, 42)
            assert cut["sparse"] and (cut["stored"], cut["remaining"]) == (42, 20)
            assert cut["hash_before"] != cut["hash_after"] and before["size_cm"] == after["size_cm"]
            assert cut["aim"]["samples"] == 22 and cut["aim"]["aim_point"] == after["right"]
            form = cut["form"]
            for field in ("width", "height", "bow", "concavity", "symmetry"):
                assert math.isclose(form[field], after[field], abs_tol=.001)
                assert math.isclose(form[field+"_before"], before[field], abs_tol=.001)
            assert form["measured_size_cm"] == after["measured_size_cm"]
            print("unchanged bounds", after["size_cm"], "signature", cut["hash_before"], "->", cut["hash_after"],
                  "AimOnly right", cut["aim"]["aim_point"], "form", form)
        finally:
            (folder / "geometry.json").write_text(json.dumps(data, indent=2))
            fixture(call, "lab_mesh_clear")


def topology(pid, folder):
    with live.session(pid) as call:
        data = {}
        try:
            axes = data["axes"] = mesh_reply(call, "spawn")
            parts = data["sections"] = track_mesh(call, "Sections")
            broken = data["malformed"] = mesh_reply(call, "malformed")
            cube = data["cube"] = track_mesh(call, "Cube")
            budget = data["budget"] = track_mesh(call, "Budget")
            data["cut"] = mesh_reply(call, "cut")
            removed = data["empty"] = mesh_reply(call, "empty")
            empty = data["track_empty"] = track_mesh(call, "Cut")
            arch(parts, axes, False, 24, "procedural")
            # UE 5.9 BasicShapes/Cube has a 3x3 vertex grid on each of its six faces.
            assert cube["provider"] == "static" and cube["topology"] == "indexed"
            assert (cube["samples"], cube["triangles"], cube["regions"], cube["holes"]) == (54, 48, 1, 0)
            assert cube["width"] == 200 and cube["height"] == 100 and cube["contour_quality"] == "projected_mask"
            print("static cube", cube["width"], cube["height"], cube["triangles"], cube["contour_quality"])
            for row, reason, width in ((broken, "malformed", 100), (budget, "budget", 200)):
                assert row["topology"] == reason and row["estimate"]["width"] == width, row
                bow = row["estimate"]["bow"]
                # The 5.7 budget receipt contained the adjacent double 39.800000000000004.
                if reason == "budget":
                    assert abs(bow - 39.8) <= math.ulp(39.8), row
                else:
                    assert bow == 10, row
                assert not {"width", "bow", "holes", "regions", "symmetry", "fill"}.intersection(row)
                line = pw.checkpoint(row)
                assert row["contour_quality"] == "vertex_estimate_includes_unreferenced" and row["contour_quality"] in line
                assert f"approx(width={width} height=48 bow=" in line, line
                print(reason, "estimate width", width, line)
            assert (removed["stored"], removed["remaining"]) == (42, 0)
            for row in (empty, removed["aim"], removed["form"]):
                assert row["topology"] == "empty" and row["contour_quality"] == "empty"
                assert not {"width", "left", "occupied", "aim_point", "bow", "estimate", "measured_size_cm"}.intersection(row)
            assert empty["samples"] == 0 and empty["basis"] == "empty"
            print("empty 42 stored 0 samples no anchors or form measures")
            for name in ("Budget", "Cut", "Compact"):
                row = track_mesh(call, name)
                expected = "ok" if name == "Compact" else "unavailable_measure"
                command(call, "shape", row["watch"], "--check", "width>1", expected=expected)
                command(call, "plan", "shape --check width>1", "--watch", row["watch"], "--no-save",
                        expected="completed" if expected == "ok" else expected)
                print(name, "width>1 direct and plan", expected)
            for name, expected in (("CharacterMesh0", "unavailable_measure"), ("LabCompact", "condition_failed")):
                row = check(call("read", query="track", filter=name), "ok")
                line = pw.checkpoint(row)
                if name == "CharacterMesh0":
                    assert "approx(width=" in line and "bounds_estimate" in line and "width" not in row, line
                else:
                    assert "approx" not in line and "100x48" in line, line
                print(line)
                result = data[name] = pw.execute(call, pw.parse([
                    "plan", "shape --check width<0; key J", "--watch", row["watch"], "--no-save"]))
                print(name, row["basis"], row.get("width"), "width<0", result["status"],
                      "rows", len(result["rows"]), "first_input", result.get("first_input"))
                check(result, expected)
                assert len(result["rows"]) == 1 and result["rows"][0]["cmd"] == "shape"
                assert "first_input" not in result and "input_unknown" not in result
        finally:
            (folder / "topology.json").write_text(json.dumps(data, indent=2))
            fixture(call, "lab_mesh_clear")


def guarded(call, folder, scenario, aim, success):
    result = pw.execute(call, pw.parse(["plan", f"aim {aim} --require-hit; key J", "--no-save"]))
    attacks = int(call("fixture", command="lab_mesh_attacks")["status"])
    (folder / (scenario+".json")).write_text(json.dumps(dict(result=result, attacks=attacks), indent=2))
    row = next(r for r in result["rows"] if r["cmd"] == "traverse")
    print(scenario, result["status"], "hit", row.get("visibility_hit"), "traces", row.get("candidate_traces"),
          "steer", row.get("steer_tick"), "final", row.get("aim_tick"), "J presses", attacks)
    check(result, "completed" if success else "visibility_miss")
    assert attacks == int(success) and row["visibility_target"] is success
    assert any(r["cmd"] == "key" for r in result["rows"]) is success
    if "occupied" in aim:
        assert 1 <= row["candidate_traces"] <= 8
    return row, result["rows"]


def views(pid, folder):
    with live.session(pid) as call:
        for side in ("front", "left", "right"):
            fixture(call, "lab_mesh_aim_"+side)
            try:
                row, rows = guarded(call, folder, side, "LabArch --point occupied", True)
                assert row["visibility_hit"].endswith(".LabArch") and row["steer_tick"] < row["aim_tick"]
                before, after = rows[0], next(r for r in rows if r["cmd"] == "shape")
                for field in ("reference", "width", "height", "bow", "left", "right", "occupied"):
                    assert before.get(field) == after.get(field), (field, before, after)
                assert before["occupied"] != row["aim_point"]
                if side == "front":
                    for point in ("left", "right", "top", "bottom", "0.25,0.5"):
                        command(call, "aim", "--watch", before["watch"], "--point", point, expected="completed")
                    xyz = ",".join(map(str, before["center"]))
                    at = command(call, "aim", "--at", xyz, expected="completed")
                    assert "point_cm" in at["rows"][0]
                    print("fixed measurements, directional, u,v and world coordinates passed")
            finally:
                fixture(call, "lab_mesh_clear")


def player_plan(call, text, expected="completed"):
    args = pw.parse(["plan", text, "--no-save"])
    result = pw.execute(call, args)
    print(text, pw.render_result(0, result, args), flush=True)
    check(result, expected)
    assert not result.get("inherited_modified") and not result.get("modified")
    return result


def player_guard(pid, folder):
    from tests.click_live import buttons
    with live.session(pid) as call:
        for cause, text, expected in [
            ("wall", "aim LabArch; wait .1; read p1 pos; shot --width 320; key J", "aim_blocked"),
            ("wall", "aim LabArch; stroke 1,0,3 --hold J", "aim_blocked"),
            ("wall", "aim LabArch; mouse 1 0 --hold J", "aim_blocked"),
            ("wall", "aim LabArch; mouse 1 0; key J", "completed"),
            ("wall", "aim LabArch --allow-miss; mouse 1 0 --hold J", "completed"),
            ("wall", "aim LabArch; do IA_Move --value=0,1 --ticks 3", "aim_blocked"),
            ("wall", "gesture LabArch --hold J --drag=1,0,3", "aim_blocked"),
            ("wall", "track LabArch; traverse @watch --key J", "aim_blocked"),
            ("instances", "aim LabCopies --instance 0; key J", "aim_blocked"),
            ("instances", "aim LabCopies --instance 1; key J", "completed"),
            ("wall", "aim LabArch --allow-miss; key J", "completed"),
            ("wall", "aim LabArch; aim LabBlock; key J", "completed"),
            ("missing", "aim LabArch; key J", "completed"),
        ]:
            fixture(call, "lab_mesh_aim_"+cause)
            try:
                result = player_plan(call, text, expected)
                assert int(call("fixture", command="lab_mesh_attacks")["status"]) == int(expected == "completed")
                if expected == "aim_blocked":
                    assert any(row.get("visibility_reason") == "in_way" for row in result["rows"])
            finally:
                fixture(call, "lab_mesh_clear")
        fixture(call, "lab_mesh_aim_wall")
        try:
            fixture(call, "buttons")
            button = buttons(call)[-2]["button"]
            # The aim macro additionally guards against an open cursor. Use its traversal directly here.
            result = player_plan(call, "track LabArch; traverse @watch; click "+button)
            assert result["rows"][1]["visibility_reason"] == "in_way"
            assert call("fixture", command="clicked")["status"] == "1"
        finally:
            fixture(call, "lab_mesh_clear")
            fixture(call, "done")  # Clear the cursor and buttons before the next aiming test.


def places(pid, folder):
    with live.session(pid) as call:
        fixture(call, "lab_mesh_aim_instances")
        try:
            mesh = command(call, "find", "--name", "LabCopies", expected="ok")["meshes"][0]["handle"]
            instances = command(call, "nearby", "--instances", mesh, expected="ok")["instances"]
            def aim(position, expected="completed"):
                where = ",".join(map(str, position))
                result = player_plan(call, f"aim --mesh {mesh} --instance-at={where} --require-hit; key J", expected)
                return next(row for row in result["rows"] if row["cmd"] == "traverse")
            near, far = [item["pos"] for item in instances]
            assert aim(near)["instance"] == 1
            fixture(call, "lab_mesh_copies_remove")
            assert aim(near)["instance"] == 0
            aim(far, "instance_not_there")
            aim([0, 0, -99999], "instance_not_there")
            fixture(call, "lab_mesh_copies_duplicate")
            aim(near, "instance_ambiguous")
            fixture(call, "lab_mesh_copies_remove")
            fixture(call, "lab_mesh_copies_move")
            aim(near, "instance_not_there")
            assert call("fixture", command="lab_mesh_attacks")["status"] == "2"
        finally:
            fixture(call, "lab_mesh_clear")


def nearest(pid, folder):
    # The disposable host adds a lamp to Workshop's Kinds, with WireWorkshop unchanged.
    with live.session(pid) as call:
        def read(kind):
            return command(call, "adapter", "read", "workshop.nearest", "kind="+kind, expected="ok")["fields"]
        for kind in ("crate", "drone", "lamp"):
            item = read(kind)
            assert item["kind"] == kind and item["distance"] > 0
        command(call, "adapter", "read", "workshop.nearest", "kind=unknown", expected="probe_unavailable")
        old = read("crate")["id"]
        player_plan(call, "key One; key T; key E; key F; key F; key F")
        query = "adapter read workshop.entity id="+old
        lost = player_plan(call, query+"; key F; wait .15; "+query, "probe_unavailable")
        assert lost["rows"][0]["fields"]["health"] == 25
        assert lost["rows"][-1]["args"]["id"] == old
        mesh = lost["rows"][0]["subject"]["mesh"]
        summary = pw.render_result(0, lost, pw.parse(["plan", query]))
        print(summary, flush=True)
        assert "Last read of this query s1" in summary and "component_gone "+mesh in summary
        player_plan(call, "key B")
        assert read("crate")["id"] != old


def blocked(pid, folder):
    with live.session(pid) as call:
        for cause in ("wall", "missing", "part", "loss", "instances"):
            fixture(call, "lab_mesh_aim_"+cause)
            try:
                if cause == "instances":
                    row, _ = guarded(call, folder, cause, "LabCopies --instance 0", False)
                    assert row["visibility_hit"].endswith(".LabCopies#1")
                    row, _ = guarded(call, folder, "near", "LabCopies --instance 1", True)
                    assert row["visibility_hit"].endswith(".LabCopies#1")
                    continue
                row, _ = guarded(call, folder, cause, "LabArch --point occupied", False)
                if cause == "loss":
                    assert row["steer_tick"] < row["aim_tick"] and row["candidate_traces"] == 1
                else:
                    assert "steer_tick" not in row
                if cause in ("wall", "part"):
                    assert row["visibility_hit"].endswith(".LabBlock")
                if cause == "part":
                    row, _ = guarded(call, folder, "hidden", "LabArch", False)
                    assert row["visibility_hit"].endswith(".LabBlock")
                if cause == "missing":
                    assert row["visibility_reason"] == "target_no_collision"
            finally:
                fixture(call, "lab_mesh_clear")


def form(pid, folder):
    with live.session(pid) as call:
        for label, program, name in (
                ("focused", "track LabCut; key J; shape", "LabCut"),
                ("fallback", "key J", "LabDebris"),
                ("ambiguous", "track LabCut; track LabDebris; key J", None),
                ("lost", "track LabCut; key K; wait .1", None)):
            mesh_reply(call, "spawn")
            try:
                path = folder / (label+".json")
                args = pw.parse(["plan", program, "--save", str(path)])
                result = pw.execute(call, args)
                text = pw.live_output(pid, result, args)
                pw.persist(args, result, path)
                saved = json.loads(path.read_text())
                collect = pw.parse(["collect", result["id"]])
                again = pw.execute(call, collect)
                output = pw.live_output(pid, again, collect)
                (folder / (label+".txt")).write_text(text+"\ncollect\n"+output, encoding="utf8")
                print(label, text)
                check(result, "mesh_hidden" if label == "lost" else "completed")
                current = result.get("form")
                assert saved.get("form") == current == again.get("form")
                if not name:
                    assert not current and "form f" not in text and "form f" not in output
                    continue
                assert current["name"] == name and pw.form_line(current) in text and pw.form_line(current) in output
                if label == "focused":
                    assert current["size_cm"] == current["size_before_cm"]
                    assert (current["width_before"], current["width"]) == (200, 100)
                    assert (current["bow_before"], current["bow"]) == (39.8, 10)
                    assert "geometry_changed" in text and "LabDebris" in json.dumps(saved["rows"])
                    assert "width=200->100" in output
            finally:
                fixture(call, "lab_mesh_clear")


def control(name):
    return dict(cmd="setup", operation=name, args={})


def arm_product(call):
    if not state(call)["capabilities"]["lab"]:
        toggle(call, True)
    trial.fixture(call, "product")


def clock_checks(pid, twins, *, long_hold=False):
    with live.session(pid) as call:
        if not state(call)["capabilities"]["lab"]:
            toggle(call, True)
    for held in twins:
        trial.clock_twin(pid, held, product=True, long_hold=long_hold)
        print("product clock", held, "PASS", flush=True)


def hold(pid, folder):
    clock_checks(pid, (False, True))


def long_hold(pid, folder):
    clock_checks(pid, (True,), long_hold=True)


def resume(pid, folder):
    with trial.play(pid):
        resume_checks(pid)


def resume_checks(pid):
    with live.session(pid) as call:
        if state(call)["capabilities"]["lab"]:
            toggle(call, False)
        assert not state(call)["capabilities"]["legacy_setup"]
        batch(call, control("hold"), expected="setup_disabled")
        arm_product(call)
        h, r = control("hold"), control("resume")
        batch(call, r, key("Q"), expected="not_held")
        command(call, "plan", "resume", expected="not_held")
        for steps in ([h, h], [r, r], [key("Q"), r], [h, key("Q")], [dict(h, optional=True)],
                      [dict(r, optional=False)], [dict(h, query="read")], [dict(h, name="")],
                      [dict(h, args=dict(foo=True))], [dict(h, test="key")], [dict(cmd="else"), h]):
            batch(call, *steps, expected="invalid_batch")
        assert not state(call)["paused"] and not trial.state(call)["downs"]
        print("no grant, missing hold and invalid raw controls refused")
        failed = command(call, "plan", "adapter wait test.fleeting --timeout .15; hold", expected="wait_timeout")
        assert not failed["paused"] and not failed["held"] and not failed.get("modified"), failed
        tick = trial.state(call)["tick"]
        trial.until(call, lambda row: row["tick"] > tick)
        print("failed predecessor left time running", tick)
        ident = token()
        s = state(call)
        request = dict(id=ident, test="batch", steps=[h], target=s["target"], timeout=4)
        check(call("submit", **request), "running")
        # Simulate loss of the final response. Reconnect and recover by ID only.
    with live.session(pid) as call:
        original = check(call("collect", id=ident), "completed")
        assert state(call)["world"] == original["world"] == s["world"]
        assert original["held"] and original["setup"] == "fixture" and original["modified"]
        access_label(call, True)
        assert call("submit", **request) == original
        check(call("submit", **dict(request, steps=[r])), "id_conflict")
        batch(call, h, expected="paused")
        command(call, "plan", "hold", expected="paused")
        batch(call, r, key("Q"), key("AnyKey"), expected="unsupported_key")
        command(call, "plan", "resume; key Q; key AnyKey", expected="unsupported_key")
        batch(call, r, key("Q"), dict(cmd="read", fields="bogus"), expected="unknown_field")
        batch(call, r, key("Q"), setup("restore", "absent"), expected="unknown_pose")
        batch(call, r, key("Q"), setup("place", x=0, y=0, z=0, relative="missing"), expected="missing_anchor")
        check(call("submit", **dict(request, id=token(), steps=[r], target="old")), "stale_target")
        check(call("submit", **dict(request, id=token(), steps=[r], expected_world="old")), "session_changed")
        assert state(call)["held"] and not trial.state(call)["downs"]
        print("lost final reply, duplicate, conflict, double hold, invalid tails and stale identity PASS")
        again = command(call, "plan", "resume; key Q; hold", expected="completed")
        evidence(again)
        assert again["held"] and again["after_input"] and again["cleanup"]
        assert again["first_input"]["step"] == 2 and again["last_intervention"]["step"] == 3
        assert trial.state(call)["downs"] == trial.state(call)["ups"] == 1
        replay = check(call("collect", id=again["id"]), "completed")
        assert replay["held"] and state(call)["held"]
        # A stale release receipt must never touch a newer hold.
        release = dict(request, id=token(), steps=[r])
        check(call("submit", **release), "running")
        released = check(call("collect", id=release["id"]), "completed")
        assert not released["paused"]
        access_label(call, False)
        command(call, "plan", "hold", expected="completed")
        assert call("submit", **release) == released and state(call)["held"]
        runtime = command(call, "plan", "resume; adapter wait test.fleeting --timeout .15", expected="wait_timeout")
        assert not runtime["paused"] and not runtime["held"] and "first_input" not in runtime
        assert trial.state(call)["downs"] == trial.state(call)["ups"] == 1
        print("resume-input-hold, stale release replay and post-release runtime failure PASS")
        batch(call, h)
        poses = command(call, "plan", "resume; setup save origin; setup restore origin; hold", expected="completed")
        assert poses["held"] and "first_input" not in poses
        command(call, "plan", "resume", expected="completed")
        print("save before restore and deliberate ticket rotation PASS")


def shape_resume(pid, folder):
    with trial.play(pid), live.session(pid) as call:
        arm_product(call)
        mesh_reply(call, "spawn")
        mesh, = command(call, "find", "--name", "LabWhole", expected="ok")["meshes"]
        handle = mesh["handle"]
        shape = dict(cmd="shape", query="shape", mesh=handle, checks=[])
        marked = dict(shape, mark="base")
        compare = dict(shape, compare="base")
        batch(call, control("hold"))
        assert command(call, "shape", handle, expected="ok")["width"] > 0
        start = trial.state(call)
        data = {}
        for label, tail in (
                ("absent", [dict(shape, compare="absent")]),
                ("self", [dict(compare, mark="base")]),
                ("later", [compare, marked]),
                ("face", [marked, setup("face", yaw=20), compare]),
                ("set", [marked, scalar("pawn/CharMoveComp:MaxWalkSpeed", 300), compare]),
                ("track", [marked, dict(cmd="track", query="track", filter="LabWhole"), compare])):
            refused = batch(call, control("resume"), key("Q"), *tail, expected="incompatible_baseline")
            current = trial.state(call)
            assert state(call)["held"] and current["debug"] and current["paused"]
            assert current["tick"] == start["tick"] and current["now"] == start["now"]
            assert not any(current[k] for k in ("resumes", "downs", "ups", "key_down"))
            data[label] = dict(reply=refused, observation=current)
            print("shape", label, refused["status"], "held tick", current["tick"], "zero keys", flush=True)
        data["raw"] = batch(call, control("resume"), marked, key("Q"), compare)
        data["cli"] = command(call, "plan", "hold", expected="completed")
        data["cli_compare"] = command(call, "plan", "resume; track LabWhole; shape --mark base; "
                                     "key Q; shape --compare base", expected="completed")
        data["direct"] = command(call, "plan", "track LabWhole; shape --mark base; shape --compare base",
                                 expected="completed")
        for label in ("raw", "cli_compare", "direct"):
            row = data[label]["rows"][-1]
            assert row["status"] == "ok" and row["width"] > 0 and row["world_change"] == 0, row
            print("shape", label, "width", row["width"], "world change", row["world_change"])
        end = data["end"] = trial.state(call)
        assert end["downs"] == end["ups"] == end["resumes"] == 2 and not end["paused"], end
        print("two successful resumes, two Q down and up pairs")
        (folder / "shape-resume.json").write_text(json.dumps(data, indent=2), encoding="utf8")


def paused_reads(pid, folder):
    with trial.play(pid), live.session(pid) as call:
        arm_product(call)
        done = command(call, "plan", "hold", expected="completed")
        s = state(call)
        assert s["held"] and s["paused"] and s["recovery"]
        assert call("collect", id=done["id"])["held"]
        pos(call)
        command(call, "ui", expected="ok")
        command(call, "key", "Q", expected="paused")
        command(call, "ui", "key", "Q", expected="paused")
        for action in ("click", "scroll", "type"):
            check(call("ui", action=action, widget="missing"), "paused")
        check(call("teleport", target=s["target"]), "paused")
        check(call("submit", id=token(), target=s["target"], test="until"), "paused")
        for step in (key("Q"), setup("face", yaw=45), dict(cmd="wait", seconds=.1), dict(cmd="shot")):
            batch(call, step, expected="paused")
        check(call("shot", id=done["id"]), "id_conflict")
        check(call("shot", width=1), "invalid_capture")
        fixture(call, "access_capture_off")
        try:
            check(call("shot", width=320), "capture_disabled")
            batch(call, control("resume"), key("Q"), dict(cmd="shot"), expected="capture_disabled")
            assert state(call)["held"]
        finally:
            fixture(call, "access_capture_restore")
        print("held reads, menu, input, waits, writes and screenshot permissions PASS")
        trial.fixture(call, "private_console")
        try:
            check(call("shot", width=320), "private_input")
            batch(call, control("resume"), key("Q"), expected="manual_recovery")
        finally:
            fixture(call, "private_off")
        assert trial.state(call)["paused"] and not trial.state(call)["downs"]
        access_label(call, False)
        print("private input latched and screenshot denied")


def product_interruption(pid, op):
    with trial.play(pid):
        with live.session(pid) as call:
            arm_product(call)
            h, r = control("hold"), control("resume")
            if op.startswith("pre_"):
                trial.fixture(call, op[4:])
                batch(call, h, expected="game" if op == "pre_pending" else "paused")
                write = scalar("pawn/CharMoveComp:MaxWalkSpeed", 300)
                for step in (write, action("pawn", "Missing")):
                    refusal(batch(call, step, key("Q"), expected="paused"), "paused")
                assert not state(call).get("held")
            elif op == "cancel":
                ident = token()
                check(call("submit", test="batch", id=ident, target=state(call)["target"],
                           steps=[dict(cmd="wait", seconds=3), h], timeout=6), "running")
                check(call("control", id=ident, command="cancel"), "cancelled")
                assert not state(call)["paused"]
            elif op == "nested":
                trial.fixture(call, "nest_next")
                batch(call, h, expected="manual_recovery")
            else:
                batch(call, h)
                access_label(call, True)
                if op == "stop":
                    return
                if op == "silent":
                    trial.fixture(call, op)
                    assert not trial.state(call)["silent_changed"]
                    batch(call, r)
                    assert not trial.state(call)["paused"]
                    access_label(call, False)
                    return
                if op == "repause":
                    trial.fixture(call, "repause_next")
                    batch(call, r, key("Q"), expected="manual_recovery")
                elif op in ("break", "session"):
                    fixture(call, "access_break_signal" if op == "break" else "access_lost_world")
                elif op == "lab_off":
                    toggle(call, False)
                    batch(call, r, key("Q"), expected="setup_disabled")
                    toggle(call, True)
                elif op == "downgrade":
                    fixture(call, "access_read")
                else:
                    trial.fixture(call, op)
        if op == "downgrade":
            def access_ready(expected):
                # Changing access replaces the pipe. Only a new describe reply
                # can establish the permission, never a disconnect.
                try:
                    with live.session(pid) as call:
                        return state(call)["drive"] is expected
                except pw.WireError as error:
                    if str(error) != "disconnected":
                        raise
                    return False
            try:
                until("read only", lambda: access_ready(False))
                with live.session(pid) as call:
                    batch(call, r, key("Q"), expected="read_only")
            finally:
                send(pid, "access_restore")
                until("drive", lambda: access_ready(True))
            with live.session(pid) as call:
                toggle(call, True)
        with live.session(pid) as call:
            if op == "step":
                trial.until(call, lambda row: row["debug"] and row["steps"])
            before = trial.state(call)
            for _ in range(2):
                result = batch(call, r, key("Q"), expected="not_held" if op.startswith("pre_") or op == "cancel"
                               else "manual_recovery")
            after = trial.state(call)
            access_label(call, False)
            if op == "break":
                assert result["interruption"] == "breakpoint", result
            print("intervention", op, "reason", result.get("interruption"), "debug", after["debug"],
                  "game", after["game"], "paused", after["paused"], "pause/resume/step",
                  after["pauses"], after["resumes"], after["steps"], "keys", after["downs"], after["ups"], flush=True)
            assert not any(after[k] for k in ("downs", "ups", "sent", "key_down"))
            assert after["paused"] == (op not in ("pre_pending", "clear", "editor", "cancel")), after
            assert after["game"] == (op in ("pre_pending", "pre_game", "game"))
            assert all(before[k] == after[k] for k in ("debug", "game", "pauses", "resumes", "steps"))
            if op in ("pause", "nested", "repause"):
                assert after["pauses"] == 2
            if op in ("editor", "restore", "repause"):
                assert after["resumes"] == 1


def disconnected(pid, folder):
    with trial.play(pid):
        with live.session(pid) as call:
            arm_product(call)
            ident = token()
            check(call("submit", test="batch", id=ident, target=state(call)["target"],
                       steps=[dict(cmd="wait", seconds=3), control("hold")], timeout=6), "running")
        with live.session(pid) as call:
            check(call("collect", id=ident), "disconnected")
            assert not state(call)["paused"]
            batch(call, control("hold"))
            access_label(call, True)
        with live.session(pid) as call:
            access_label(call, True)
            queued = token()
            check(call("submit", test="batch", id=queued, target=state(call)["target"],
                       steps=[control("resume"), dict(cmd="wait", seconds=3), key("Q")], timeout=6), "running")
            trial.fixture(call, "pause")
            stopped = check(call("collect", id=queued), "manual_recovery")
            assert "first_input" not in stopped and not trial.state(call)["downs"], stopped
            access_label(call, False)
            print("disconnect before hold, queued input cancelled by external pause", stopped["interruption"])


def interrupt(pid, folder):
    failures = []
    for op in ("pre_pause", "pre_game", "pre_pending", "cancel", "game", "pause", "nested", "repause",
               "clear", "editor", "restore", "step", "break", "session", "silent", "lab_off", "downgrade", "stop"):
        try:
            product_interruption(pid, op)
            with live.session(pid) as call:
                access_label(call, False)
            print("product", op, "PASS", flush=True)
        except Exception:
            traceback.print_exc()
            failures.append(op)
    with live.session(pid) as call:
        assert not state(call).get("held")
        batch(call, control("resume"), expected="not_held")
    assert not failures, failures


LOCAL_ONLY = "Local storage only. PawnWire sends no network update and calls no OnRep."


def scalar(path, value):
    return dict(cmd="setup", operation="set", args=dict(path=path, value=value))


def refusal(result, reason, *, nested=False):
    # Bind failures return directly. Execution conflicts instead leave a failed setup row.
    row = result
    if nested:
        row, = result["rows"]
        assert row["status"] == result["status"] and row["cmd"] == "setup", result
    if row["status"] in ("set_refused", "invoke_refused"):
        assert row["reason"] == reason, result
    else:
        assert row["status"] == reason, result
    assert not result.get("first_input") and not result.get("last_intervention"), result
    hint = pw.diagnostic(result)
    phrase = {"protected": "public", "not_found": "exact", "read_only": "writable", "type": "scalar",
              "range": "range", "policy": "restrictions", "paused": "pause owner",
              "requires_standalone": "single-player"}[reason]
    assert phrase in hint, (result, hint)
    print("row" if nested else "direct", row["status"], reason, hint)


def value_probe(call):
    if not state(call)["capabilities"]["lab"]:
        toggle(call, True)
    fixture(call, "value_spawn")
    actors = command(call, "nearby", "--class", "BP_ValueTwin", expected="ok")["actors"]
    handle, = [a["handle"] for a in actors]
    print("Blueprint flags verified, closed eye, plain vs Net only, RepNotify function", handle)
    return handle


def counts(call, plain=4, shared=4, charge=4):
    seen = call("fixture", command="value_seen")["status"]
    assert seen == f"0 0 {plain} {shared} {charge} 9", seen
    print("presses callbacks plain net gauge bridge", seen, "protected unchanged, packages clean")


def retained(row, value, net=False):
    assert row["direct"] and row["requested"] == row["immediate"] == row["next"] == value, row
    assert row["next_tick"] > row["tick"] and row["modified"] and "before" in row, row
    if net:
        assert row["replicated"] and row["write_scope"] == "standalone_local" and row["warning"] == LOCAL_ONLY
    else:
        assert not {"replicated", "write_scope", "warning"}.intersection(row), row
    print(row["path"], row["before"], "->", value, "ticks", row["tick"], row["next_tick"], row.get("warning", ""))


def value_plan(pid, call, folder, program, expected="completed"):
    args = pw.parse(["plan", program, "--delta", "off", "--save", str(folder / (token()+".json"))])
    result = check(pw.execute(call, args), expected)
    pw.persist(args, result, args.save)
    saved = json.loads(args.save.read_text(encoding="utf8"))
    collect = pw.parse(["collect", result["id"]])
    again = check(pw.execute(call, collect), expected)
    assert saved["rows"] == result["rows"] == again["rows"]
    for receipt, options in ((result, args), (again, collect)):
        if any(r.get("replicated") for r in receipt["rows"]):
            text = pw.live_output(pid, receipt, options)
            assert LOCAL_ONLY in text and "standalone_local" in text, text
    return result


def values(pid, folder):
    with live.session(pid) as call:
        if state(call)["capabilities"]["lab"]:
            toggle(call, False)
        speed = "pawn/CharMoveComp:MaxWalkSpeed"
        batch(call, scalar(speed, 300), key("K"), expected="setup_disabled")
        h = value_probe(call)
        counts(call)
        before = state(call)["target"]
        program = (f'setup set "{h}:PlainCount" 8; setup set "{h}:SharedCount" 8; '
                   f'setup set "{h}:EnabledTwin" true; setup set "{h}/Gauge:Charge" 12; '
                   f'setup set "{speed}" 300; state {h}:SharedCount')
        result = value_plan(pid, call, folder, program)
        for i, value in enumerate((8, 8, True, 12, 300)):
            retained(result["rows"][i], value, i == 1)
        assert result["rows"][-1]["values"][0]["value"] == 8
        assert mark(call, True)["target"] != before
        assert command(call, "state", h+":SharedCount", expected="ok")["values"][0]["value"] == 8
        counts(call, 8, 8, 12)
        request = dict(test="batch", target=state(call)["target"], id=token(), timeout=4,
                       steps=[scalar(h+":SharedCount", 9)])
        check(call("submit", **request), "running")
        original = check(call("collect", id=request["id"], block=True), "completed")
        assert call("submit", **request) == original
        check(call("submit", **dict(request, steps=[key("K")])), "id_conflict")
        print("duplicate same receipt, id_conflict, ignore final reply then reconnect")
    with live.session(pid) as call:
        retained(check(call("collect", id=request["id"]), "completed")["rows"][0], 9, True)
        counts(call, 8, 9, 12)


def native_fields(pid, folder):
    with live.session(pid) as call:
        value_probe(call)
        game_fields(call)


def game_fields(call):
    fixture(call, "value_game_spawn")
    actor, = command(call, "nearby", "--class", "LabGameProbe", expected="ok")["actors"]
    h = actor["handle"]
    good, blocked = scalar(h+":PublicHP", 7), scalar(h+":ProtectedHP", 7)
    assert call("fixture", command="value_game_seen")["status"] == "10 10"
    refusal(batch(call, blocked, key("K"), expected="set_refused"), "protected")
    batch(call, control("hold"))
    access_label(call, True)
    refusal(batch(call, good, key("K"), expected="paused"), "paused")
    refusal(batch(call, control("resume"), good, blocked, key("K"), expected="set_refused"), "protected")
    assert state(call)["held"] and call("fixture", command="value_game_seen")["status"] == "10 10"
    result = batch(call, control("resume"), good)
    assert not state(call)["paused"] and result["rows"][1]["before"] == 10
    retained(result["rows"][1], 7)
    access_label(call, False)
    assert call("fixture", command="value_game_seen")["status"] == "7 10"
    counts(call)
    print("LabGame PublicHP 10 -> 7, ProtectedHP stayed 10, zero K presses")


def value_case(pid, folder):
    with live.session(pid) as call:
        h = value_probe(call)
        step = f'setup set "{h}:SharedCount" 7'
        case_path = folder / "twin.pw.json"
        case_path.write_text(json.dumps(dict(version=1, steps=[step, f'expect "{h}:SharedCount=7" within=1'])))
        summary = command(call, "case", str(case_path), "--allow-setup", "--output", str(folder/"twin.json"),
                          expected="completed")
        assert summary["verdict"] == "PASS" and summary["modified"] and not summary["clean_pass"], summary
        retained(summary["writes"][0], 7, True)
        counts(call, shared=7)
        result = batch(call, scalar(h+":SharedCount", 8), key("K"))
        assert result["first_input"]["tick"] > result["rows"][0]["next_tick"]
        print("checked case PASS modified, retained before first input", result["first_input"])


def denials(pid, folder):
    with live.session(pid) as call:
        h = value_probe(call)
        fixture(call, "value_cross")
        print("forged actor binding accepted in original world only")
        reasons = {"ReadOnlyCount": "read_only", "EditLocked": "read_only", "PrivateCount": "protected",
                   "ClampCount": "range", "SecretCount": "policy", "MissingCount": "not_found"}
        for name in ("ReadOnlyCount", "PrivateCount", "SecretCount", "SetterCount", "NotifyField", "ClampCount", "BadBound",
                     "NotifyCount", "NoNetNotify", "EditLocked", "Configured", "EditorValue", "OldValue", "MissingCount",
                     "HiddenValue", "BridgeField", "RootComponent", "Tags[0]", "Owner.HP", "PlainCount.X"):
            denied = batch(call, scalar(h+":"+name, 6), key("K"), expected="set_refused")
            if name in reasons:
                refusal(denied, reasons[name])
            print(name, "set_refused")
        for path, value in ((h+":PlainCount", 2.3), (h+":PlainCount", 2**31), (h+":PlainCount", True),
                            (h+":PlainCount", "9"), (h+":EnabledTwin", 1), (h+"#attr:Health", 8),
                            ("pawn/CharMoveComp:MaxWalkSpeed", -1), ("pawn/CharMoveComp:MaxWalkSpeed", 1e40),
                            ("pawn/CharMoveComp:GravityScale", 2), ("gm:HP", 8), ("tdeadbeef-1:HP", 8),
                            ("/Game/BP_ValueTwin:PlainCount", 9), ("Default__BP_ValueTwin:PlainCount", 9)):
            denied = batch(call, scalar(path, value), key("K"), expected="set_refused")
            if path == h+":PlainCount":
                refusal(denied, "type" if isinstance(value, (bool, str)) else "range")
            elif path.endswith(":MaxWalkSpeed"):
                refusal(denied, "range")
            print(path, repr(value), "set_refused")
        good = scalar(h+":SharedCount", 8)
        batch(call, dict(good, optional=True), key("K"), expected="invalid_batch")
        batch(call, dict(cmd="else"), good, dict(cmd="end"), expected="invalid_batch")
        batch(call, dict(cmd="if", fact_condition=True, expect={}), good, dict(cmd="end"), expected="invalid_batch")
        batch(call, dict(good, name="smuggled"), key("K"), expected="invalid_set")
        batch(call, key("K"), good, scalar(h+":NotifyCount", 8), expected="set_refused")
        print("optional, conditional, malformed branch, raw extras and late refusal blocked")
        for fault in ("admit_client", "admit_listen", "admit_dedicated", "admit_multi", "write_client"):
            fixture(call, "value_"+fault)
            denied = batch(call, good, key("K"), expected="requires_standalone")
            refusal(denied, "requires_standalone", nested=fault == "write_client")
            print(fault, "requires_standalone, no intervention")
        counts(call)
        for fault, status in (("reset", "set_not_kept"), ("verify_client", "set_unverified")):
            fixture(call, "value_"+fault)
            result = value_plan(pid, call, folder, f"setup set {h}:SharedCount 8; key K", status)
            row, = result["rows"]
            assert row["immediate"] == 8 and row["warning"] == LOCAL_ONLY and result["modified"]
            assert not result.get("first_input") and result["last_intervention"]["operation"] == "set"
            if fault == "reset":
                assert row["next"] == 4 and row["next_tick"] > row["tick"]
            else:
                assert "next" not in row
            print(fault, status, row["warning"], "input blocked")
            counts(call, shared=4 if fault == "reset" else 8)
        fixture(call, "value_none")


def identity(pid, folder):
    with live.session(pid) as call:
        h = value_probe(call)
        fixture(call, "value_swap")
        result = batch(call, scalar(h+"/Gauge:Charge", 9), key("K"), expected="target_changed")
        assert not result.get("first_input") and not result.get("last_intervention")
        counts(call)
        fixture(call, "value_destroy")
        result = batch(call, scalar(h+":SharedCount", 8), key("K"), expected="target_changed")
        assert not result.get("first_input") and not result.get("last_intervention")
        print("same-name component and destroyed actor refused before mutation")
        other = value_probe(call)
        fixture(call, "value_vanish")
        result = batch(call, scalar(other+":SharedCount", 8), key("K"), expected="set_unverified")
        assert not result.get("first_input") and result["modified"] and result["rows"][0]["warning"] == LOCAL_ONLY
        assert result["step"] == result["rows"][0]["step"] == 1
        (folder / "vanished.json").write_text(json.dumps(result, indent=2), encoding="utf8")
        print("vanished after write, uncertain, warning retained, no input, failed step", result["step"])
    fresh(pid)
    with live.session(pid) as call:
        batch(call, scalar(other+":SharedCount", 8), key("K"), expected="set_refused")
        mark(call, False)
        print("previous Play handle refused, clean")


def hp(pid, folder):
    # A preceding combat control can leave the enemy occupying the spawn point.
    fresh(pid)
    with live.session(pid) as call:
        s = state(call)
        providers = {a["name"]: a["status"] for a in s["adapters"]}
        assert providers["combat.hit"] == providers["combat.last_hit"] == "ok", providers
        print("loaded combat.hit combat.last_hit ok")
        if not s["capabilities"]["lab"]:
            toggle(call, True)
        command(call, "plan", "setup place x=150 y=1750 z=443 yaw=0 pitch=0; wait 1; "
                "setup place x=2650 y=1800 z=310 yaw=0 pitch=0", "--delta", "off", expected="completed")
        enemies = command(call, "nearby", "--class", "BP_CombatEnemy", "--cm", "100000", expected="ok")["actors"]
        print("Current HP declaration", call("fixture", command="value_hp_flags")["status"], flush=True)
        h = enemies[0]["handle"]
        path = h + ":Current HP"
        before = command(call, "state", path, expected="ok")["values"][0]["value"]
        assert before > 0
        value = 10 if before != 10 else 11
        step = f'setup set "{path}" {value}'
        result = value_plan(pid, call, folder, step + f'; state "{path}"')
        retained(result["rows"][0], value, result["rows"][0].get("replicated", False))
        assert result["rows"][0]["before"] == before and result["rows"][1]["values"][0]["value"] == value
        case_path = folder / "enemy.pw.json"
        case_path.write_text(json.dumps(dict(version=1, steps=[step, f'expect "{path}={value}" within=1'],
                                            allow_errors=json.loads(Path("examples/combat/hit.pw.json").read_text())["allow_errors"])))
        summary = command(call, "case", str(case_path), "--allow-setup", "--output", str(folder/"enemy.json"),
                          expected="completed")
        assert summary["verdict"] == "PASS" and summary["modified"] and not summary["clean_pass"], summary
        print("quoted Current HP plan and case, same handle, PASS modified not clean")


def preconditions(pid, folder):
    with live.session(pid) as call:
        if not state(call)["capabilities"]["lab"]:
            toggle(call, True)
        step = scalar("pawn/CharMoveComp:MaxWalkSpeed", 300)
        for invalid in (scalar("pawn:Tags[0]", 3), scalar("pawn:Owner.HP", 3)):
            batch(call, step, invalid, key("K"), expected="set_refused")
        batch(call, setup("inspect"), setup("save", "start"), setup("restore", "start"))
        print("preflight refused bad tail, pose inspect/save/restore preserved")
    for mode in ("listen", "dedicated"):
        play(pid, "restart", "--any", "--players", "2", "--server", mode)
        with live.session(pid) as call:
            s = state(call)
            assert s["multiplayer_pie"]
            check(call("submit", test="batch", id=token(), target=s["target"], timeout=4,
                       steps=[step, key("K")]), "single_player_only")
            print(mode, "multiplayer raw set single_player_only", len(s["peers"]), "peers")
    fresh(pid)


def action_probe(call):
    fixture(call, "value_action_spawn")
    actors = command(call, "nearby", "--class", "BP_ActionTwin", expected="ok")["actors"]
    handle, = [a["handle"] for a in actors]
    return handle


def action(h, name, **inputs):
    return dict(cmd="setup", operation="invoke", args=dict(subject=h, action="PawnWireLab_"+name, inputs=inputs))


def action_counts(call, h, expected):
    fields = ("NativeCalls", "EventCalls", "DelayedCalls", "Charge", "RpcRan")
    values = command(call, "state", *(h+":"+k for k in fields), expected="ok")["values"]
    observed = [v["value"] for v in values]
    assert observed == expected, observed
    print("native event delayed charge rpc", observed, flush=True)


def invoke(pid, folder):
    with trial.play(pid):
        invoke_checks(pid, folder)


def invoke_checks(pid, folder):
    with live.session(pid) as call:
        if state(call)["capabilities"]["lab"]:
            toggle(call, False)
        fixture(call, "value_spawn")  # Arms the mode-change fault for both admission and dispatch.
        h = action_probe(call)
        good = action(h, "Add", Amount=3, Enabled=True, Scale=1.5)
        batch(call, good, key("Q"), expected="setup_disabled")
        arm_product(call)
        print("ordinary and private nodes compiled with access-free Blueprint stubs and CountEvent links")
        try:
            for fault in ("admit_client", "invoke_client"):
                fixture(call, "value_"+fault)
                denied = batch(call, good, key("Q"), expected="requires_standalone")
                refusal(denied, "requires_standalone", nested=fault == "invoke_client")
        finally:
            fixture(call, "value_none")
        for name, inputs in (("Closed", {}), ("Restricted", {}), ("Missing", {}),
                             ("Server", {}), ("Console", {}), ("Static", {}),
                             ("Editor", {}), ("Latent", {}), ("Delegate", {}), ("Hidden", {}),
                             ("Return", {}), ("Ref", dict(Amount=1)), ("Out", dict(Amount=1)),
                             ("Context", dict(Context=1)), ("Text", dict(Message="no")),
                             ("Nine", dict.fromkeys("ABCDEFGHI", 1)), ("add", good["args"]["inputs"]),
                             ("Add", {}), ("Add", dict(Amount=3, Enabled=1, Scale=1.5)),
                             ("Add", dict(Amount=3.5, Enabled=True, Scale=1.5)),
                             ("Add", dict(Amount=2**31, Enabled=True, Scale=1.5)),
                             ("Add", dict(Amount=3, Enabled=True, scale=1.5)),
                             ("Add", dict(Amount=3, Enabled=True, Scale=1.5, Extra=1))):
            denied = batch(call, key("Q"), action(h, name, **inputs), key("Q"), expected="invoke_refused")
            if name in ("Closed", "Restricted"):
                refusal(denied, "protected")
            elif name == "Missing":
                refusal(denied, "not_found")
            elif name == "Add":
                refusal(denied, "range" if inputs.get("Amount") in (3.5, 2**31) else "type")
            elif name == "Console":
                refusal(denied, "policy")
            print(name, inputs, "invoke_refused")
        for changes in (dict(action="CountEvent"), dict(action="K2_DestroyActor"), dict(subject="Default__Actor"),
                        dict(subject=h+"/Root"), dict(subject="tmissing"), dict(inputs=[]), dict(extra=1)):
            batch(call, dict(good, args=good["args"] | changes), key("Q"), expected="invoke_refused")
        batch(call, dict(good, optional=True), key("Q"), expected="invalid_batch")
        batch(call, dict(good, name="test.motion_fixture"), key("Q"), expected="invalid_invoke")
        batch(call, dict(cmd="if", fact_condition=True, expect={}), good, dict(cmd="end"), expected="invalid_batch")
        batch(call, dict(cmd="else"), good, dict(cmd="end"), expected="invalid_batch")
        rev = state(call)["fixtures"]["revision"]
        batch(call, dict(setup("call", "PawnWireLab_Add"), revision=rev), key("Q"), expected="unknown_fixture")
        action_counts(call, h, [0, 0, 0, 4, False])
        assert not trial.state(call)["downs"]
        print("wrong scope, shape, branch and fixture alias refused, zero presses")
        s = state(call)
        for candidate in (good, action(h, "Event")):
            print("preflight", candidate["args"]["action"], flush=True)
            batch(call, candidate, scalar("pawn:MissingField", 1), expected="set_refused")
        request = dict(test="batch", id=token(), target=s["target"], steps=[good, action(h, "Event")], timeout=4)
        check(call("submit", **request), "running")
        original = check(call("collect", id=request["id"], block=True), "completed")
        assert call("submit", **request) == original
        check(call("submit", **dict(request, steps=[key("Q")])), "id_conflict")
    with live.session(pid) as call:
        assert check(call("collect", id=request["id"]), "completed") == original
        assert all(row["returned"] and row["modified"] for row in original["rows"])
        assert mark(call, True)["target"] != s["target"]
        action_counts(call, h, [1, 1, 0, 7, False])
        print("native and Blueprint once each, duplicate, conflict, reconnect collect PASS")
        step = f"setup invoke {h} PawnWireLab_"
        result = value_plan(pid, call, folder, step+f"Noop; expect {h}:DelayedCalls=1 within=0.25; key Q",
                            "condition_failed")
        assert result["rows"][0]["returned"] and not result.get("first_input") and not trial.state(call)["downs"]
        print("no-op returned, independent check failed, zero presses")
        result = value_plan(pid, call, folder, step+f"Later; expect {h}:DelayedCalls=1 within=2; key Q")
        assert result["first_input"]["step"] == 3 and result["last_intervention"]["step"] == 1
        assert trial.state(call)["downs"] == trial.state(call)["ups"] == 1
        action_counts(call, h, [1, 1, 1, 7, False])
        print("delayed effect confirmed before press and release")
        batch(call, action(h, "Eight", **dict(zip("ABCDEFGH", range(1, 9)))))
        action_counts(call, h, [2, 1, 1, 7, False])
        print("eight named inputs PASS")
        batch(call, control("hold"))
        refusal(batch(call, control("resume"), action(h, "Ordinary"), action(h, "Restricted"),
                      key("Q"), expected="invoke_refused"), "protected")
        assert state(call)["held"] and trial.state(call)["downs"] == 1
        action_counts(call, h, [2, 1, 1, 7, False])
        ordinary = batch(call, control("resume"), action(h, "Ordinary"))
        assert ordinary["rows"][1]["returned"] and not state(call)["paused"]
        action_counts(call, h, [2, 2, 1, 7, False])
        fixture(call, "value_action_block")
        refusal(batch(call, action(h, "Event"), key("Q"), expected="invoke_refused"), "protected")
        action_counts(call, h, [2, 2, 1, 7, False])
        assert trial.state(call)["downs"] == trial.state(call)["ups"] == 1
        fixture(call, "value_action_missing")
        refusal(batch(call, action(h, "Event"), key("Q"), expected="invoke_refused"), "policy")
        action_counts(call, h, [2, 2, 1, 7, False])
        batch(call, action(h, "Function"))
        action_counts(call, h, [2, 3, 1, 7, False])
        assert trial.state(call)["downs"] == trial.state(call)["ups"] == 1
        print("ordinary event and function +1 each, private, blocked and missing override +0, no extra Q")


def callback(pid, folder):
    with trial.play(pid), live.session(pid) as call:
        arm_product(call)
        for name, status in (("Error", "script_error"), ("Destroy", "target_changed"),
                             ("Revoke", "lab_disabled"), ("Replace", "target_changed")):
            if not state(call)["capabilities"]["lab"]:
                toggle(call, True)
            h = action_probe(call)
            if name == "Revoke":
                fixture(call, "action_revoke")
            step = "Destroy" if name == "Revoke" else name
            result = value_plan(pid, call, folder, f"setup invoke {h} PawnWireLab_{step}; key Q", status)
            row, = result["rows"]
            assert row["modified"] and row["operation"] == "invoke" and row["subject"] == h
            assert result["modified"] and result["last_intervention"]["operation"] == "invoke"
            assert not result.get("first_input") and not trial.state(call)["downs"]
            if name == "Error":
                assert result["diagnostics"]["script_error"]
            if name == "Revoke":
                assert not state(call)["capabilities"]["lab"] and row["status"] == "invoke_interrupted"
            assert result["step"] == row["step"] == 1, result
            print(name, status, row["status"], "saved + collected mark, zero presses, failed step",
                  result["step"], flush=True)


def car(pid, folder):
    with live.session(pid) as call:
        s = state(call)
        assert "Vehicle" in s["map"] and s["subject"]["kind"] == "pawn", s["subject"]
        if not s["capabilities"]["lab"]:
            toggle(call, True)
        h = action_probe(call)
        batch(call, setup("inspect"), key("Q"), expected="requires_character")
        result = value_plan(pid, call, folder, f"setup set {h}:Charge 6; setup invoke {h} PawnWireLab_Event; hold")
        retained(result["rows"][0], 6)
        assert result["held"] and result["rows"][1]["returned"] and state(call)["paused"]
        refusal(batch(call, control("resume"), key("Q"), action(h, "Closed"), expected="invoke_refused"), "protected")
        batch(call, control("resume"), action(h, "Noop"), key("AnyKey"), expected="unsupported_key")
        assert state(call)["held"]
        result = value_plan(pid, call, folder, "resume")
        assert not state(call)["paused"]
        action_counts(call, h, [0, 1, 0, 6, False])
        print("subject.kind=pawn set invoke hold resume, broken tails stayed held, inspect requires_character")


def installed(folder):
    project = (folder / "Combat project").resolve()
    entry = project / "Plugins/PawnWire/CLI"
    if not entry.exists():
        (entry / "cli").mkdir(parents=True)
        shutil.copy("PawnWire/PawnWire.uplugin", entry.parent)
        shutil.copy("pw.cmd", entry)
        for path in Path("cli").iterdir():
            if path.suffix in (".py", ".ps1"):
                shutil.copy(path, entry / "cli")
    return project


def combat_play(pid, lab):
    fresh(pid)
    with live.session(pid) as call:
        if state(call)["capabilities"]["lab"] != lab:
            toggle(call, lab)
        return mark(call, False)


def combat_client(project, pid, world):
    return [sys.executable, str(project / "Plugins/PawnWire/CLI/cli/pw.py"), "--pid", str(pid), "--world", world]


def combat_reply(shell, args, timeout=25):
    try:
        return shell.communicate(" ".join(args) + "\n", timeout=timeout)
    except subprocess.TimeoutExpired:
        shell.kill()
        shell.communicate()
        raise


def compatibility(pid, folder):
    project = installed(folder)
    s = combat_play(pid, False)
    result = subprocess.run([*combat_client(project, pid, s["world"]),
                             "--json", "case", str(Path("examples/combat/hit.pw.json").resolve()), "--allow-setup",
                             "--output", "original.json"], cwd=project, capture_output=True, text=True, timeout=25)
    print(result.returncode, result.stdout, result.stderr)
    original = json.loads((project / "original.json").read_text())
    assert result.returncode == 0 and original["verdict"] == "PASS" and original["modified"] and not original["clean_pass"]


def run_combat_script(project, pid, world, relative=False):
    start = time.monotonic()
    done = subprocess.run([sys.executable, str(Path("examples/combat/reproduce.py").resolve()), str(pid), world,
                           *(["--relative"] if relative else [])], cwd=project, capture_output=True, text=True, timeout=60)
    print(world, round(time.monotonic()-start, 3), "s exit", done.returncode, done.stdout, done.stderr, flush=True)
    return done, project / done.stdout.splitlines()[0].removeprefix("Evidence ")


def recipe(pid, folder, relative=False):
    project = installed(folder)
    identities = []
    for _ in range(2):
        s = combat_play(pid, True)
        done, path = run_combat_script(project, pid, s["world"], relative)
        assert done.returncode == 0 and "PASS modified=true clean_pass=false" in done.stdout
        actor = json.loads((path / "nearby.json").read_text())["actors"][0]
        prep = json.loads((path / "prepare.json").read_text())
        result = json.loads((path / "attack.json").read_text())
        assert result["world"] == prep["world"] == s["world"] and result["verdict"] == prep["verdict"] == "PASS"
        assert result["modified"] and result["clean_pass"] is False and result["inherited_modified"]
        assert result["bindings"]["combat.hit.victim"] == result["bindings"]["last.enemy"] == actor["name"]
        assert [r["action"] for r in result["rows"] if r["cmd"] == "do"] == ["IA_ComboAttack"]
        identities.append((s["world"], prep["rows"][-1]["target"], actor["handle"]))
    assert all(a != b for a, b in zip(*identities)), identities


def combat_case(pid, project, s, name, doc, expected, *, target=None, shell=None):
    source = project / (name + ".pw.json")
    output = project / (name + ".json")
    source.write_text(json.dumps(doc), encoding="utf8")
    args = ["case", source.name, "--json", "--target", target or s["target"], "--output", output.name]
    if shell:
        args.append("--allow-setup")
        stdout, stderr = combat_reply(shell, args)
        code = shell.returncode
    else:
        done = subprocess.run([*combat_client(project, pid, s["world"]), *args],
                              cwd=project, capture_output=True, text=True, timeout=25)
        code, stdout, stderr = done.returncode, done.stdout, done.stderr
    (project / (name + ".stdout")).write_text(stdout + stderr, encoding="utf8")
    brief = json.loads(stdout)
    print(name, code, brief["status"], brief["verdict"], brief.get("verdict_reason"), brief.get("first_failure"),
          "clean_pass", brief["clean_pass"], "input", brief.get("first_input"), flush=True)
    assert (code, brief["verdict"], brief["status"]) == expected, brief
    assert brief["clean_pass"] is (name == "player") and brief["modified"] is bool(shell)
    if name == "old_player":
        assert not output.exists() and "first_input" not in brief
        assert set(brief["client"]["ops"]) == {"describe"}
        return
    result = json.loads(output.read_text())
    for k in ("status", "verdict", "clean_pass", "modified", "verdict_reason", "first_input", "first_failure"):
        assert result.get(k) == brief.get(k), k
    if name == "old_enemy":
        # CompileCondition rejects step 3 before a run or cleanup exists.
        assert result["step"] == 3 and not {"rows", "id", "first_input", "cleanup"}.intersection(result)
        assert set(brief["client"]["ops"]) == {"describe", "submit"}
        assert brief["client"]["ops"]["submit"]["count"] == 1
    else:
        assert result["world"] == s["world"] and result["cleanup"] is True
    return result


def combat_fault(pid, project, name, expected, previous, relative=False):
    from examples.combat import reproduce

    s = combat_play(pid, True)
    # Start the installed client before activation. No game command until communicate().
    with subprocess.Popen([*combat_client(project, pid, s["world"]),
                           "shell"], cwd=project, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True) as shell:
        prep = project / (name + "-prep.pw.json")
        prep.write_text(json.dumps(reproduce.prepare_case()))
        with live.session(pid) as call:
            if relative:
                proof = project / (name + "-relative")
                proof.mkdir()

                def run(*args):
                    return command(call, "--world", s["world"], *args, expected="ok")

                def case(label, doc, target):
                    source, output = proof / (label + ".pw.json"), proof / (label + ".json")
                    source.write_text(json.dumps(doc))
                    command(call, "--world", s["world"], "case", str(source), "--target", target,
                            "--allow-setup", "--output", str(output), expected="completed")
                    saved = json.loads(output.read_text())
                    assert saved["verdict"] == "PASS" and saved["modified"] and not saved["clean_pass"]
                    assert saved["world"] == s["world"] and saved["cleanup"]
                    return saved

                pose, nearby = reproduce.relative_setup(run, case, proof, s["world"], s["target"])
                target = pose["target"]
                actor = reproduce.enemy(nearby)
            else:
                ready = command(call, "--world", s["world"], "case", str(prep), "--target", s["target"], "--allow-setup",
                                "--output", str(prep.with_suffix(".receipt")), expected="completed")
                assert ready["verdict"] == "PASS" and ready["modified"] and not ready["clean_pass"]
                target = state(call)["target"]
                assert target != s["target"]
                actor = reproduce.enemy(command(call, "nearby", "--class", "BP_CombatEnemy", "--cm", "100000", expected="ok"))
        doc = reproduce.attack_case(actor)
        if name == "wrong_start":
            doc["steps"][4] = doc["steps"][4].replace("=10", "=11")
        elif name == "old_player":
            target = s["target"]
        elif name == "old_enemy":
            assert previous and previous != actor["handle"]
            doc = reproduce.attack_case(dict(actor, handle=previous))
        elif name == "no_attack":
            doc["steps"][7] = "wait .02"
        elif name == "wrong_damage":
            next(check for check in doc["checks"] if check[0] == "combat.hit.damage")[2] = 2
        elif name == "missing":
            assert doc["steps"].pop().startswith("bind after ")
        result = combat_case(pid, project, s, name, doc, expected, target=target, shell=shell)
    if name in ("wrong_damage", "missing"):
        reproduce.verify_hit(result, actor)
        checks = [(c["field"], c["verdict"]) for c in result["checks"] if c["verdict"] != "PASS"]
        if name == "wrong_damage":
            reproduce.verify_health(result)
            assert checks == [("combat.hit.damage", "FAIL")] and result["first_failure"] == "combat.hit.damage"
            assert result["bindings"]["combat.hit.damage"] == 1
        else:
            assert checks == [("after", "UNAVAILABLE")] and result["verdict_reason"] == "missing_evidence"
    else:
        if name == "old_enemy":
            assert result["path"] == previous + ":Current HP"
        elif result:
            assert "first_input" not in result and not result.get("input_unknown")
            assert all(row["cmd"] != "do" for row in result["rows"])
            if name == "wrong_start":
                assert result["rows"][-1]["check"] == actor["handle"] + ":Current HP=11"
            if name == "no_attack":
                wait = result["rows"][-1]
                assert wait["name"] == "combat.hit" and wait["status"] == "wait_timeout"
                observed = wait["ms"] - result["rows"][6]["ms"]
                assert observed >= 2000 and "adapter" not in wait
                print("no_attack last baseline to timeout ms", observed)
        with live.session(pid) as call:
            last = command(call, "adapter", "read", "combat.last_hit", expected="ok")
            assert last["fields"] == dict(hit=0, exists=False, enemy=""), last
            hp = command(call, "state", actor["handle"] + ":Current HP", expected="ok")["values"][0]["value"]
            assert hp == (10 if name in ("wrong_start", "no_attack") else 5), hp
            print(name, actor["handle"], "no enemy hit, HP", hp)
    return actor["handle"]


def controls(pid, folder, relative=False):
    project = installed(folder)
    s = combat_play(pid, False)
    denied, path = run_combat_script(project, pid, s["world"], relative)
    assert denied.returncode == 1 and "need fresh Combat Play with Lab" in denied.stderr and not any(path.iterdir())
    with live.session(pid) as call:
        assert not mark(call, False)["capabilities"]["lab"]
    for name, hit, expected in (("player", 0, (0, "PASS", "completed")),
                                ("player_fault", 1, (1, "FAIL", "assertion_failed"))):
        doc = dict(version=1, map="Lvl_Combat", steps=["bind start combat.last_hit"], checks=[["start.hit", "==", hit]])
        result = combat_case(pid, project, s, name, doc, expected)
        assert result["bindings"]["start.hit"] == 0 and "first_input" not in result and not result.get("setup")
        if hit:
            assert result["first_failure"] == "start.hit"
    previous = None
    failures = []
    for name, verdict, status in (("wrong_start", "FAIL", "condition_failed"),
                                  ("old_player", "INCONCLUSIVE", "stale_target"),
                                  ("old_enemy", "INCONCLUSIVE", "stale_actor"),
                                  ("no_attack", "INCONCLUSIVE", "wait_timeout"),
                                  ("wrong_damage", "FAIL", "assertion_failed"),
                                  ("missing", "INCONCLUSIVE", "inconclusive")):
        start = time.monotonic()
        try:
            previous = combat_fault(pid, project, name, (1, verdict, status), previous, relative)
            print(name, "PASS", round(time.monotonic()-start, 3), "s", flush=True)
        except Exception:
            traceback.print_exc()
            failures.append(name)
    assert not failures, failures


def verify(pid, only=None):
    if only == ["shutdown"]:
        # Leave a verified hold only for warm's own close, never for the next module.
        assert "--close" in sys.argv and sys.argv[-1] == "lab_live:shutdown"
        with trial.play(pid), live.session(pid) as call:
            assert not state(call).get("held")
        with live.session(pid) as call:
            arm_product(call)
            command(call, "plan", "hold", expected="completed")
            assert state(call)["held"] and trial.state(call)["debug"]
            print("held before warm --close", pid, state(call)["world"], flush=True)
        return
    checks = dict(recipe=recipe, controls=controls, compatibility=compatibility, invoke=invoke, callback=callback, car=car,
                  relative_recipe=lambda p, f: recipe(p, f, True), relative_controls=lambda p, f: controls(p, f, True),
                  value_case=value_case, values=values, native_fields=native_fields, denials=denials, identity=identity, hp=hp, preconditions=preconditions,
                  hold=hold, long_hold=long_hold, resume=resume, shape_resume=shape_resume, interrupt=interrupt,
                  paused_reads=paused_reads, slope=slope,
                  pre_pause=lambda p, _: product_interruption(p, "pre_pause"), disconnected=disconnected,
                  menu=menu, optional=optional, sequence=sequence, clicks=clicks, interrupted=interrupted,
                  network=network, motion=motion, legacy=legacy, geometry=geometry, topology=topology,
                  arch=views, blocked=blocked, form=form, guard=player_guard, places=places, nearest=nearest)
    folder = Path("Saved/PawnWire/Warm") / ("lab-" + token())
    folder.mkdir()
    print("evidence", folder)
    failed = []
    with live.session(pid) as call:
        launch_setup = fixture(call, "access_seen")["launch_setup"]
        print("launch_setup", launch_setup, flush=True)
    for name in only or ["menu", "optional", "history", "network"]:
        for item in (["sequence", "clicks", "interrupted"] if name == "history" else [name]):
            try:
                if item not in ("geometry", "topology", "motion", "arch", "blocked", "form", "slope", "guard"):
                    assert launch_setup is (item in ("legacy", "callback", "compatibility")), (item, launch_setup)
                checks[item](pid, folder)
                print(item, "PASS")
            except Exception:
                failed.append(item)
                traceback.print_exc()
                print(item, "FAIL")
        if name == "history":
            print(name, "FAIL" if set(failed) & {"sequence", "clicks", "interrupted"} else "PASS")
    # access_checks expects an externally started Play.
    with live.session(pid) as call:
        if fixture(call, "access_seen")["lab"]:
            toggle(call, False)
        check(call("finish_benchmark"), "ok")
    assert not failed, failed
