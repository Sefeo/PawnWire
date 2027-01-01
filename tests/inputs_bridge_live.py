# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""One Play on Third Person. Revoke drive inside the first scalar callback with recording off."""
import json
import os
from pathlib import Path
import tempfile
import time
import subprocess

from cli import pw
from tests.access_checks import manifest, reopened, send, until
from tests.live import check, command, session, token


def bridge_only(pid):
    modules = subprocess.check_output(
        ["powershell.exe", "-NoProfile", "-Command", f"(Get-Process -Id {pid}).Modules.ModuleName"],
        timeout=10, stdin=subprocess.DEVNULL).lower()
    assert b"unrealeditor-pawnwirebridge.dll" in modules and b"unrealeditor-pawnwirerecorder.dll" not in modules
    send(pid, "access_read")
    time.sleep(1.5)
    reopened(pid)
    try:
        with session(pid) as call:
            state = check(call("describe"), "ok")
            assert state["drive"] is False and not state["capabilities"].get("inputs")
            check(call("submit", id=token(), target=state["target"], test="inputs", ticks=8,
                       controls=[dict(key="W", start=0, ticks=8)]), "read_only")
    finally:
        send(pid, "access_restore")
        time.sleep(1.5)
        reopened(pid)
    print("Bridge only, read-only refusal verified")


def possession_loss(call):
    from tests.coverage_live import finished

    for change in ("coverage_pawn", "destroy"):
        state = check(call("describe"), "ok")
        ident = token()
        check(call("submit", id=ident, target=state["target"], test="inputs", ticks=300, timeout=10,
                   controls=[dict(key="W", start=0, ticks=300),
                             dict(key="Gamepad_RightX", value=.5, start=0, ticks=300)]), "running")
        def wait_for(held, axis):
            deadline = time.monotonic() + 2
            while True:
                sample = check(call("fixture", command="access_input_state"), "ok")
                if sample["held"] is held and sample["axis"] == axis:
                    return
                assert time.monotonic() < deadline, (change, sample)
                time.sleep(.02)

        wait_for(True, .5)
        check(call("fixture", command=change), "ok")
        stopped = check(finished(call, ident), "target_changed")
        print(change, stopped)
        assert stopped["cleanup"] is False and len(stopped["controls"]) == 2, stopped
        assert all(c["sent"] and c["release_attempts"] == c["releases_observed"] == 1
                   for c in stopped["controls"]), stopped
        wait_for(False, 0)
        if change == "coverage_pawn":
            command(call, "inputs", "--ticks", "3", "--button", "W", "--axis", "Gamepad_RightX=-.5",
                    expected="delivered")
        else:
            command(call, "key", "W", "--seconds", ".1", expected="delivered")


def shutdown_during_revoke(pid):
    with session(pid) as call:
        state = check(call("describe"), "ok")
        ident = token()
        check(call("fixture", command="access_axis_shutdown"), "ok")
        check(call("submit", id=ident, target=state["target"], test="inputs", ticks=50,
                   controls=[dict(key="W", start=0, ticks=50),
                             dict(key="Gamepad_RightX", start=0, ticks=50, value=.75)]), "running")
        until("shutdown during revocation", lambda: not manifest(pid).exists())
    reopened(pid)
    with session(pid) as call:
        receipt = check(call("collect", id=ident), "access_off")
        info = check(call("fixture", command="access_seen"), "ok")
        print("Pending shutdown", info, receipt)
        assert info["shutdown_tested"] and receipt["cleanup"] is False
        before, = info["steps"]
        assert not before["held_before"] and before["axis_before"] == 0
        assert [(c["sent"], c["release_attempts"], c["releases_observed"])
                for c in receipt["controls"]] == [(1, 1, 1), (1, 1, 1)]
        command(call, "inputs", "--ticks", "3", "--button", "W", "--axis", "Gamepad_RightX=.75",
                expected="delivered")


def repeat_shutdown(pid, runs=10):
    """The shutdown case alone, many times. It once ended as `disconnected`, and a race shows only in a count."""
    with session(pid) as call:
        state = check(call("describe"), "ok")
        if state["recorder"]:
            check(call("recorder_test", command="off"), "ok")
        command(call, "until", "grounded=true", "--timeout", "5s")
    for number in range(1, runs + 1):
        shutdown_during_revoke(pid)
        print("shutdown run", number, "of", runs, "PASS")
    with session(pid) as call:
        check(call("finish_benchmark", expected_world=check(call("describe"), "ok")["world"]), "ok")


def verify(pid, only=()):
    if only == ["shutdown"]:
        return repeat_shutdown(pid)
    with session(pid) as call:
        recorder = check(call("describe"), "ok")["recorder"]
    if not recorder:
        bridge_only(pid)
    with session(pid) as call:
        state = check(call("describe"), "ok")
        if state["recorder"]:
            check(call("recorder_test", command="off"), "ok")
        else:
            assert not (Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Clips").exists()
        command(call, "until", "grounded=true", "--timeout", "5s")
        with tempfile.TemporaryDirectory() as folder:
            case = Path(folder) / "controls.pw.json"
            case.write_text(json.dumps(dict(version=1, steps=[
                "inputs --ticks 8 --button LeftShift --button W --axis Gamepad_RightX=-.5",
                "expect pawn#exists=true within=1"])))
            result = pw.execute(call, pw.parse(["case", str(case), "--output", str(case.with_name("result.json"))]))
            assert result["verdict"] == "PASS" and result["cleanup"], result
            assert result["first_input"]["cmd"] == "inputs", result
            print("case", result["verdict"], result["first_input"])
        ident = token()
        check(call("fixture", command="access_axis_revoke"), "ok")
        check(call("submit", id=ident, target=state["target"], test="inputs", ticks=50,
                   controls=[dict(key="W", start=0, ticks=50), dict(key="Gamepad_RightX", start=0, ticks=50, value=.75),
                             dict(key="Gamepad_LeftY", start=0, ticks=50, value=.75)]), "running")
        until("drive revocation", lambda: not manifest(pid).exists())
    reopened(pid)
    with session(pid) as call:
        receipt = check(call("collect", id=ident), "access_off")
        [before] = check(call("fixture", command="access_seen"), "ok")["steps"]
        assert not before["held_before"] and before["axis_before"] == 0, before
        assert [(c["sent"], c["releases_observed"]) for c in receipt["controls"]] == [(1, 1), (1, 1), (0, 0)], receipt
        assert receipt["cleanup"] is True, receipt
        print("revocation", before, receipt)
        command(call, "inputs", "--ticks", "3", "--button", "W", "--axis", "Gamepad_RightX=.75",
                expected="delivered")
    shutdown_during_revoke(pid)
    with session(pid) as call:
        try:
            possession_loss(call)
        finally:
            # With access and recording off, the listener detaches and a fresh
            # observation generation starts on reconnect.
            if not recorder:
                assert not (Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Clips").exists()
            current = check(call("describe"), "ok")
            check(call("finish_benchmark", expected_world=current["world"]), "ok")
