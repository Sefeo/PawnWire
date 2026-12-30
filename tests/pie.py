# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Test two successive worlds in the unattended PawnWire.TestHost.PlayTwice fixture."""
import sys
import time

from cli import pw
from tests.record import capture, end_capture
from tests.live import begin, check, command, held, idle, released, run, session, token


def fixture(call, name):
    return check(call("fixture", command=name), "ok")


def passive(call, state):
    start = call("read", fields="events")["seq"]
    fixture(call, "down")
    try:
        command(call, "until", "grounded=false", "--timeout", "2s")
    finally:
        fixture(call, "up")
    command(call, "until", "grounded=true")
    events = [e for e in call("read", fields="events")["events"] if e["seq"] > start]
    assert all(e["world"] == state["world"] and e["source"] != "driver" for e in events), events
    assert [e["seq"] for e in events] == sorted(set(e["seq"] for e in events)), events
    assert [e["ms"] for e in events] == sorted(e["ms"] for e in events)
    assert any(e["source"] == "viewport" and e["event"] == "down" and
               e["action"] == "IA_Jump" and e["quality"] == "callback" for e in events), events
    assert [e["event"] for e in events if e["source"] == "tick_end"] == ["off_ground", "grounded"], events
    print("viewport observation PASS")


def lifecycle(call, state, previous):
    if previous:
        assert state["target"] != previous["target"]
        if state["drive"]:
            check(begin(call, state, target=previous["target"])[1], "stale_target")
            check(begin(call, state, action=previous["actions"][0]["handle"])[1], "stale_or_missing_action")
        check(call("read", target=previous["target"]), "stale_target")
        print("restart PASS")
    params = held(call, state) if state["drive"] else None
    fixture(call, "pause")
    try:
        if params:
            released(call, params, "paused")
        check(begin(call, state)[1], "paused")
        assert call("read", fields="pos")["quality"] == "stale"
    finally:
        fixture(call, "resume")
    idle(call)
    print("pause PASS")
    if not previous and state["drive"]:
        params = held(call, state)
        fixture(call, "destroy")
        released(call, params, "target_changed")
        assert call("collect", id=params["id"])["subject"] == {"kind": "none"}
        check(call("read"), "requires_pawn")
        now = check(call("describe"), "ok")
        assert now["subject"] == {"kind": "none"} and "pawn" not in now and "grounded" not in now, now
        check(call("submit", target=now["target"], test="jump", id=token()), "requires_character")
        print("destroy PASS")


def stop_held(call, state):
    params = held(call, state)
    fixture(call, "done")
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        result = call("collect", id=params["id"])
        if result["status"] != "running":
            assert result["status"] in ("world_ended", "target_changed"), result
            assert result["release_tick"] >= result["press_tick"], result
            print("stop during held input PASS", result["status"])
            return
        time.sleep(.05)
    raise AssertionError("PIE teardown did not release the active input")


def wait_for_world(pid, previous):
    deadline = time.monotonic() + 165
    while time.monotonic() < deadline:
        time.sleep(.2)
        try:
            with session(pid) as call:
                state = call("describe")
                if state["status"] != "ok" or not state["grounded"] or not state["actions"]:
                    continue
                if previous and previous["world"] == state["world"]:
                    continue
                return state
        except (OSError, pw.WireError):
            continue
    raise TimeoutError("Did not observe a playable PIE world")


def verify(pid):
    previous = None
    error = None
    for _ in range(2):
        state = wait_for_world(pid, previous)
        try:
            if not error:
                with session(pid) as call:
                    fixture(call, "compare_mappings")
                    if not state["pixels"]:
                        check(call("shot"), "capture_disabled")
                        assert not state["capabilities"]["frame_capture"]
                        assert not state["capabilities"]["batch_shot"]
                        # A later forbidden shot must prevent even the first key from starting.
                        request = token()
                        check(call("submit", id=request, test="batch", target=state["target"],
                                   timeout=6, steps=[dict(cmd="key", test="key", key="J", ticks=20),
                                                     dict(cmd="shot")]),
                              "capture_disabled" if state["drive"] else "read_only")
                        check(call("collect", id=request), "unknown_run")
                    if state["recorder"]:
                        capture(call, previous is None)
                    else:
                        check(call("recorder_test", command="keys"), "unavailable")
                        assert not state["history"]
                    passive(call, state)
                run(pid)
                with session(pid) as call:
                    if state["recorder"]:
                        end_capture(call)
                    lifecycle(call, state, previous)
        except Exception as exc:
            error = exc
            print("FAILED", repr(exc))
        finally:
            with session(pid) as call:
                if previous and state["drive"] and not error:
                    stop_held(call, state)
                else:
                    fixture(call, "done")
        previous = state
    if error:
        raise error


if __name__ == "__main__":
    verify(int(sys.argv[1]))
