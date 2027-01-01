# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""One warm Third Person Play. Check real player state across interruptions."""
import json
import os
from pathlib import Path
import tempfile
import time

from cli import pw
from tests.coverage_live import finished, fixture
from tests.live import check, command, session, token
from tests.record import rec, wait
from tests.recorder_pawns import rows


def sample(call, held, axis):
    deadline = time.monotonic() + 2
    while True:
        row = check(call("fixture", command="access_input_state"), "ok")
        if row["held"] is held and row["axis"] == axis:
            return
        assert time.monotonic() < deadline, row
        time.sleep(.02)


def start(call, button="W", expected="running"):
    ident = token()
    state = check(call("describe"), "ok")
    check(call("submit", id=ident, target=state["target"], test="inputs", ticks=300, timeout=10,
               controls=[dict(key=button, start=0, ticks=300),
                         dict(key="Gamepad_RightX", value=.5, start=0, ticks=300)]), expected)
    if expected == "running" and button != "Q":
        sample(call, button == "W", .5)
    return ident


def stopped(call, ident, reason):
    receipt = check(finished(call, ident), reason)
    print(reason, receipt)
    assert len(receipt["controls"]) == 2
    assert all(c["sent"] and c["release_attempts"] == c["releases_observed"] == 1
               for c in receipt["controls"]), receipt
    return receipt


def recover(call):
    sample(call, False, 0)
    command(call, "inputs", "--ticks", "3", "--button", "W", "--axis", "Gamepad_RightX=-.5",
            expected="delivered")


def failed_release(call, consume=False):
    fixture(call, "pawn_trial_drop_up" if consume else "pawn_trial_miss_release")
    try:
        with tempfile.TemporaryDirectory() as folder:
            case = Path(folder) / "lost.pw.json"
            case.write_text(json.dumps(dict(version=1, steps=[
                "inputs --ticks 8 --button W --axis Gamepad_RightX=.5",
                "key Q --ticks 3", "expect pawn#exists=true within=1"])))
            result = pw.execute(call, pw.parse(["case", str(case), "--output", str(case.with_name("run.json"))]))
            print("consumed up" if consume else "missing callback", result)
            assert result["verdict"] == "INCONCLUSIVE" and result["cleanup"] is False
            assert result["status"] == ("release_unconfirmed" if consume else "release_unavailable")
            assert result["step"] == 1
            # The batch closes at the failed step, so the follow-up key must have no row.
            first, = json.loads(Path(result["receipt"]).read_text(encoding="utf8"))["rows"]
            assert first["status"] == ("release_unconfirmed" if consume else "release_unobserved")
            assert [(c["release_attempts"], c["releases_observed"]) for c in first["controls"]] == [
                (1, int(consume)), (1, 1)]
            sample(call, consume, 0)
    finally:
        fixture(call, "pawn_trial_restore_up" if consume else "pawn_trial_restore_release")
    recover(call)


def privacy(call):
    state = check(call("describe"), "ok")
    button = "Gamepad_DPad_Left"
    assert all(button not in action["keys"] for action in state["actions"])
    rec(call, "full")
    rec(call, "keys")
    key = rec(call, "record")["id"]
    try:
        for focus in ("private_password", "private_console"):
            fixture(call, focus)
            try:
                start(call, expected="private_input")
                fixture(call, "down")
                fixture(call, "up")
            finally:
                fixture(call, "private_off")
        command(call, "inputs", "--button", button, "--ticks", "4", expected="delivered")
    finally:
        assert rec(call, "record")["id"] == key
        wait(call)
        rec(call, "off")
    folder = Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Clips" / key
    tracks = rows(folder)
    assert not any(b"SpaceBar" in path.read_bytes() for path in folder.glob("*.json")), key
    assert [(r["key"], r["event"]) for r in tracks["keys"] if "key" in r] == [(button, "down"), (button, "up")]
    print("Private keys suppressed, unmapped public edges present", key)


def triggers(call):
    fixture(call, "pawn_trial_trigger_context")
    deadline = time.monotonic() + 3
    while True:
        state = check(call("describe"), "ok")
        bindings = {a["name"]: a["keys"] for a in state["actions"]}
        if "PW_Scaled" in bindings and "PW_DigitalOnly" in bindings:
            break
        assert time.monotonic() < deadline, bindings
        time.sleep(.02)
    assert bindings["PW_DigitalOnly"] == ["Gamepad_RightTrigger"], bindings
    assert bindings["PW_Scaled"] == ["Gamepad_LeftTriggerAxis"], bindings
    check(call("submit", id=token(), target=state["target"], test="inputs", ticks=3,
               controls=[dict(key="Gamepad_RightTrigger", start=0, ticks=3)]), "unsupported_control")
    ident = token()
    check(call("submit", id=ident, target=state["target"], test="inputs", ticks=32, timeout=5,
               controls=[dict(key="Gamepad_" + side + "TriggerAxis", value=.75, start=0, ticks=32)
                         for side in ("Left", "Right")]), "running")
    hits = 0
    while True:
        result = call("fixture", command="pawn_trial_trigger_sample")
        if result["status"] == "ok":
            hits += 1
        else:
            check(result, "not_scaled")
        if call("collect", id=ident)["status"] != "running":
            break
        assert time.monotonic() < deadline + 5
        time.sleep(.02)
    stopped(call, ident, "delivered")
    print("Scaled trigger samples", hits)
    assert hits >= 3


def verify(pid):
    with session(pid) as call:
        rec(call, "off")
        assert not check(call("describe"), "ok")["history"]
        ident = start(call)
        fixture(call, "access_wrong_device")
    # Drop the client connection while both controls are down.
    time.sleep(.15)
    with session(pid) as call:
        stopped(call, ident, "disconnected")
        recover(call)
        for fault, reason in (("pause", "paused"), ("private_password", "private_input"),
                              ("private_console", "private_input")):
            ident = start(call)
            fixture(call, fault)
            try:
                stopped(call, ident, reason)
                start(call, expected=reason)
            finally:
                fixture(call, "resume" if fault == "pause" else "private_off")
            recover(call)
        fixture(call, "down")
        try:
            start(call, "SpaceBar", "input_already_held")
        finally:
            fixture(call, "up")
        command(call, "until", "grounded=true", "--timeout", "5s")
        ident = start(call, "SpaceBar")
        fixture(call, "up")
        conflict = check(finished(call, ident), "input_conflict")
        print("external release", conflict)
        assert not conflict["cleanup"]
        assert [(c["release_attempts"], c["releases_observed"]) for c in conflict["controls"]] == [(0, 0), (1, 1)]
        recover(call)
        failed_release(call)
        failed_release(call, consume=True)
        triggers(call)
        privacy(call)
        old = check(call("describe"), "ok")["target"]
        fixture(call, "remap")
        # New mappings keep the target and the run, and Q stays one press.
        assert stopped(call, start(call, "Q"), "delivered")["mapping_changed"]
        assert check(call("describe"), "ok")["target"] == old
        recover(call)
        probe = call("adapter", name="test.hold", mode="read", args={})["fields"]
        assert probe["changed"] and probe["presses"] == probe["releases"] == 1 and not probe["down"], probe
        print("Q remap", probe)
        ident = start(call)
        fixture(call, "done")
        receipt = finished(call, ident)
        print("teardown", receipt)
        assert receipt["status"] in ("world_ended", "target_changed") and receipt["cleanup"] is False, receipt
        assert all(c["sent"] and c["release_attempts"] == c["releases_observed"] == 1
                   for c in receipt["controls"]), receipt
