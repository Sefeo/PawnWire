# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Exercise a disposable running game. py -3 -m tests.live PID [--close]"""
import argparse
from contextlib import contextmanager
import math
import os
from pathlib import Path
import struct
import time
import uuid

from cli import pw


def token():
    return uuid.uuid4().hex


@contextmanager
def session(pid):
    _, name, ticket = pw.select(Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Sessions", pid)
    with pw.connect(name) as pipe:
        def call(op, **kw):
            return pw.request(pipe, ticket, op, **kw)
        yield call


def check(result, expected):
    assert result["status"] == expected, (result, expected)
    return result


def command(call, *args, expected="matched"):
    return check(pw.execute(call, pw.parse(args)), expected)


def idle(call):
    return command(call, "until", "speed<1", "--timeout", "4s")


def begin(call, state, name="IA_Move", **kw):
    handle = next(a["handle"] for a in state["actions"] if a["name"] == name)
    params = dict(target=state["target"], test="action", id=token(), ticks=300,
                  action=handle, value=[0, .25] if name == "IA_Move" else [1])
    params.update(kw)
    return params, call("submit", **params)


def held(call, state):
    params, result = begin(call, state)
    check(result, "running")
    for _ in range(20):
        receipt = check(call("collect", id=params["id"]), "running")
        if "action_tick" in receipt:
            return params
    raise AssertionError("No nonzero action while held")


def released(call, params, reason):
    result = check(call("collect", id=params["id"]), reason)
    assert result["press_tick"] <= result["release_tick"], result
    assert not result.get("release_unavailable"), result
    return result


def lost_ack(pid, state):
    # Leave the first response unread until the jump should have landed, then
    # drop the connection entirely. Only reconciliation can tell us what ran.
    with session(pid) as call:
        seq = call("read", fields="events")["seq"]
    _, name, ticket = pw.select(Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Sessions", pid)
    params = dict(test="jump", target=state["target"], id=token())
    with pw.connect(name) as pipe:
        data = pw.frame(dict(op="submit", ticket=ticket, protocol=pw.PROTOCOL, **params))
        written = pipe.write(data)
        assert written == len(data)
        time.sleep(2)
    with session(pid) as call:
        original = check(call("collect", id=params["id"]), "landed")
        retry = call("submit", **params)
        assert retry == original
        events = [e["event"] for e in call("read", fields="events")["events"] if e["seq"] > seq]
        assert events.count("down") == events.count("off_ground") == events.count("grounded") == 1, events
        print("lost acknowledgement PASS")


def drive(pid, state):
    lost_ack(pid, state)
    with session(pid) as call:
        check(call("submit", test="jump", id=token(), target="stale"), "stale_target")
        check(begin(call, state, action="missing")[1], "stale_or_missing_action")
        check(begin(call, state, value=[1])[1], "wrong_dimension")
        check(begin(call, state, ticks=-1)[1], "invalid_ticks")
        check(begin(call, state, value=[2, 0])[1], "invalid_value")
        check(begin(call, state, field="bad")[1], "invalid_condition")
        check(begin(call, state, timeout=0)[1], "invalid_timeout")
        params = held(call, state)
        check(begin(call, state)[1], "busy")
        check(call("control", command="cancel", id=params["id"]), "cancelled")
        released(call, params, "cancelled")
        idle(call)
        params = held(call, state)
    # The previous pipe closed with an active held action. A reconnect must
    # retrieve its terminal receipt without replaying the movement.
    with session(pid) as call:
        receipt = released(call, params, "disconnected")
        assert call("submit", **params) == receipt
        idle(call)
        check(call("submit", **{**params, "ticks": 1}), "id_conflict")
        result = command(call, "do", "IA_Move", "--ticks", "300", "--value=0,.25",
                         "--timeout", "0.16", expected="timeout")
        assert "release_tick" in result, result
        idle(call)
        first = call("read", fields="pos")["pos"]
        result = command(call, "do", "IA_Move", "--ticks", "10", "--value=0,1", expected="completed")
        assert result["release_tick"] - result["press_tick"] == 10, result
        assert result["scheduled_tick"] == result["press_tick"] == result["action_tick"], result
        idle(call)
        distance = math.dist(first, call("read", fields="pos")["pos"])
        assert distance > 1, distance
        print("analog move cm", round(distance, 1))
        result = command(call, "do", "IA_Jump", "--tap", "--until", "p1.grounded=false")
        assert result["observed"] == 0 and "action_tick" in result, result
        command(call, "until", "grounded=true")
        command(call, "until", "z>99999999", "--timeout", "0.15s", expected="timeout")
        run_id = token()
        result = check(pw.jump(call, run_id), "landed")
        assert result["rise_cm"] > 0 and result["press_tick"] <= result["air_tick"] < result["end_tick"]
        assert result["action_tick"] == result["press_tick"] == result["scheduled_tick"]
        assert result["release_tick"] == result["press_tick"] + 1
        print("jump cm", result["rise_cm"], "ticks", result["press_tick"], result["end_tick"])
    with session(pid) as call:
        seq = call("read", fields="events")["events"][-1]["seq"]
        assert pw.jump(call, run_id) == result
        assert call("collect", id=run_id) == result
        assert call("read", fields="events")["events"][-1]["seq"] == seq
        assert call("read")["grounded"]


def run(pid, close=False):
    _, name, ticket = pw.select(Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Sessions", pid)
    with pw.connect(name) as pipe:
        check(pw.request(pipe, "wrong", "describe"), "denied")
        pipe.write(struct.pack("<I", pw.LIMIT + 1))
        time.sleep(.15)
    with session(pid) as call:
        state = check(call("describe"), "ok")
        assert state["grounded"] and state["capabilities"]["enhanced_input"]
        print(state["project"], state["map"], state["pawn"], "drive", state["drive"])
        selected = command(call, "read", state["target"], "pos,velocity,grounded,camera", expected="ok")
        assert "events" not in selected and len(selected["look"]) == 3 and len(selected["velocity"]) == 3
        check(call("read", fields="invalid"), "unknown_field")
        check(call("read", target="stale"), "stale_target")
        command(call, "until", "grounded=true")
        if not state["drive"]:
            check(begin(call, state)[1], "read_only")
            check(pw.jump(call, token()), "read_only")
    if state["drive"]:
        drive(pid, state)
    if close:
        with session(pid) as call:
            check(call("exit_test_host"), "closing")
    print("live PASS")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pid", type=int)
    parser.add_argument("--close", action="store_true")
    args = parser.parse_args()
    run(args.pid, args.close)
