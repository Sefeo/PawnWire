# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""One warm Third Person Play on Both. Change the input mappings under a held key, an action and a plan, as a
picked-up item does, then read what the recording kept."""
import os
from pathlib import Path
import time

from cli import clips, motion, pw
from tests.coverage_live import finished, fixture
from tests.live import check, command, session, token
from tests.record import rec, wait
from tests.recorder_pawns import rows


def settle(call):
    command(call, "until", "grounded=true", "--timeout", "5s")
    command(call, "until", "speed<1", "--timeout", "5s")


def handle(state, name="IA_Move"):
    found, = [a["handle"] for a in state["actions"] if a["name"] == name]
    return found


def start(call, **request):
    ident = token()
    state = check(call("describe"), "ok")
    check(call("submit", id=ident, target=state["target"], timeout=10, **request), "running")
    time.sleep(.5)
    return ident


def recorded(call, work):
    """Record around work(). Returns its result, the clip's rows, the Reader's stuck hints and the actions
    which the clip says were already held at its start."""
    key = rec(call, "record")["id"]
    try:
        result = work()
    finally:
        assert rec(call, "record")["id"] == key
        wait(call)
    root = Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Clips"
    rec(call, "share")
    try:
        clip = clips.Clip(root, key)
        hints = [r for _, r in clip.summary(pw.parse(["clip", "summarize", key, "--tracks", "motion,actions"]))
                 if r["event"] == "stuck_candidate"]
        held = {name for _, row in clip.rows(pw.parse(["clip", "read", key, "--tracks", "actions"]))
                if row["event"] == "baseline" for name, value in row["held"].items() if any(value)}
    finally:
        rec(call, "withdraw")
    return result, rows(root / key), hints, held


def presses(track, action="IA_Move"):
    """How often the action went from idle to active, and its resets."""
    active, count, resets = False, 0, []
    for row in track["actions"]:
        if row["event"] == "reset" and row.get("action") in (None, action):
            resets.append(row.get("action"))
            active = False
        elif row["event"] == "value" and row["action"] == action:
            now = any(row["value"])
            count += now and not active
            active = now
    return count, resets, active


def held_key(call):
    """A harmless change keeps one press, on the raw key and on the action."""
    settle(call)

    def work():
        ident = start(call, test="inputs", ticks=180, controls=[dict(key="W", start=0, ticks=180)])
        fixture(call, "mapping_extra")
        return check(finished(call, ident), "delivered")

    try:
        receipt, track, _, _ = recorded(call, work)
    finally:
        fixture(call, "mapping_restore")
    assert receipt["mapping_changed"] and receipt["cleanup"], receipt
    edges = [r["event"] for r in track["keys"] if r.get("key") == "W"]
    assert edges == ["down", "up"], edges
    count, resets, active = presses(track)
    assert (count, resets, active) == (1, [], False), (count, resets, active)
    assert any(r["event"] == "mapping_changed" for r in track["actions"])
    print("held key through new mappings PASS", receipt["controls"])


def action_and_plan(call):
    settle(call)
    state = check(call("describe"), "ok")
    move = handle(state)
    ident = start(call, test="action", action=move, value=[0, 1], ticks=120)
    fixture(call, "mapping_extra")
    try:
        receipt = check(finished(call, ident), "completed")
        assert receipt["mapping_changed"], receipt
        changed = check(call("describe"), "ok")
        assert changed["target"] == state["target"] and handle(changed) == move, changed
        assert len(changed["actions"]) == len(state["actions"]) + 1, changed["actions"]
    finally:
        fixture(call, "mapping_restore")
    settle(call)
    # The second step was described before the change.
    step = dict(cmd="do", test="action", action=move, value=[0, 1])
    ident = start(call, test="batch", steps=[dict(step, ticks=120), dict(step, ticks=10)])
    fixture(call, "mapping_extra")
    try:
        batch = check(finished(call, ident), "completed")
        assert batch["mapping_changed"] and [r["status"] for r in batch["rows"]] == ["completed"] * 2, batch
    finally:
        fixture(call, "mapping_restore")
    print("action and plan through new mappings PASS")


def shared_name(call):
    """A second IA_Move makes the name ambiguous. The recording ends the held action by name."""
    settle(call)

    def work():
        ident = start(call, test="inputs", ticks=180, controls=[dict(key="W", start=0, ticks=180)])
        fixture(call, "mapping_shadow")
        check(finished(call, ident), "delivered")

    try:
        _, track, hints, _ = recorded(call, work)
    finally:
        fixture(call, "mapping_restore")
    count, resets, active = presses(track)
    assert resets == ["IA_Move"] and not active, (count, resets, active)
    assert not hints, hints
    print("shared name ends the action by name PASS")


def removed(call):
    """The action goes away: the run ends by name, so does a later step, and nothing stays held."""
    settle(call)
    state = check(call("describe"), "ok")
    move = handle(state)

    def work():
        ident = start(call, test="action", action=move, value=[0, 1], ticks=300)
        fixture(call, "mapping_drop")
        return check(finished(call, ident), "stale_or_missing_action")

    try:
        receipt, track, hints, _ = recorded(call, work)
        assert receipt["mapping_changed"] and receipt["action"] == "IA_Move", receipt
        refused = check(call("submit", id=token(), target=state["target"], test="action", action=move,
                             value=[0, 1], ticks=10), "stale_or_missing_action")
        assert refused["action"] == "IA_Move", refused
        overlay = check(call("submit", id=token(), target=state["target"], test="key", key="J", ticks=3,
                             overlay=[dict(action=move, start=0, ticks=2, x=0, y=1)]), "stale_or_missing_action")
        assert overlay["action"] == "IA_Move", overlay
        # A clip which starts after the change holds no baseline for the removed action.
        _, after, later, held = recorded(call, lambda: time.sleep(1))
    finally:
        fixture(call, "mapping_restore")
    count, resets, active = presses(track)
    assert (count, resets, active) == (1, ["IA_Move"], False), (count, resets, active)
    assert not hints and not later, (hints, later)
    assert "IA_Move" not in held and not [r for r in after.get("actions", []) if r.get("action") == "IA_Move"]
    print("removed action ends by name PASS")


def returned(call):
    """A menu removes the mappings and adds them again. The same actions keep their handles, so a plan which
    was made before goes on. Another action with the same name does not take the handle over."""
    settle(call)
    state = check(call("describe"), "ok")
    move, jump = handle(state), handle(state, "IA_Jump")
    try:
        ident = start(call, test="batch", steps=[dict(cmd="wait", seconds=2),
                      dict(cmd="do", test="action", action=jump, value=[1], ticks=5)])
        fixture(call, "mapping_drop")
        time.sleep(.3)
        away = check(call("describe"), "ok")
        assert not [a for a in away["actions"] if a["name"] == "IA_Jump"], away["actions"]
        fixture(call, "mapping_restore")
        batch = check(finished(call, ident), "completed")
        assert batch["mapping_changed"] and [r["status"] for r in batch["rows"]] == ["completed"] * 2, batch
        again = check(call("describe"), "ok")
        assert (handle(again), handle(again, "IA_Jump")) == (move, jump), again["actions"]
        settle(call)
        fixture(call, "mapping_drop")
        fixture(call, "mapping_shadow")
        time.sleep(.3)
        shadow = check(call("describe"), "ok")
        assert handle(shadow) != move, shadow["actions"]
        refused = check(call("submit", id=token(), target=state["target"], test="action", action=move,
                             value=[0, 1], ticks=10), "stale_or_missing_action")
        assert refused["action"] == "IA_Move", refused
    finally:
        fixture(call, "mapping_restore")
    time.sleep(.3)
    assert handle(check(call("describe"), "ok")) == move
    print("removed and returned action keeps its handle PASS")


def follow(call):
    """Aim following injects its own look action. Removing that action ends the follow and stops the view."""
    settle(call)
    steps = [dict(cmd="motion", **motion.compile_step(words.split()).payload) for words in (
        "motion arm x --tag MotionFixture --component FlightPoint",
        # Scenery at the start point can hide the target, which is not what this checks.
        "follow x --height 120 --degrees 2 --seconds 1.5 --grace-ms 2000")]

    def aim(change):
        fixture(call, "motion_fixture")
        try:
            ident = start(call, test="batch", steps=steps)
            fixture(call, change)
            return check(finished(call, ident), "completed" if change == "mapping_extra" else "stale_or_missing_action")
        finally:
            fixture(call, "mapping_restore")
            fixture(call, "clear_motion")

    harmless = aim("mapping_extra")
    assert harmless["mapping_changed"] and harmless["rows"][-1]["status"] == "completed", harmless
    lost = aim("mapping_drop_look")
    assert lost["rows"][-1]["action"] == "IA_MouseLook" and lost["rows"][-1]["frames"] < harmless["rows"][-1]["frames"], lost
    print("follow ends by name when its look action goes PASS", harmless["rows"][-1]["frames"], "frames against",
          lost["rows"][-1]["frames"])


def removed_under_key(call):
    """The key stays down while its action is removed. A clip which starts then holds the key, not the action."""
    settle(call)
    ident = start(call, test="inputs", ticks=300, controls=[dict(key="W", start=0, ticks=300)])
    try:
        fixture(call, "mapping_drop")
        time.sleep(.3)
        _, track, hints, held = recorded(call, lambda: time.sleep(.5))
        check(call("collect", id=ident), "running")
        check(finished(call, ident), "delivered")
    finally:
        fixture(call, "mapping_restore")
    assert "IA_Move" not in held and not hints, (held, hints)
    assert not [r for r in track.get("actions", []) if r.get("action") == "IA_Move"], track["actions"]
    print("removed action under a held key PASS")


def verify(pid):
    with session(pid) as call:
        state = check(call("describe"), "ok")
        try:
            rec(call, "full")
            rec(call, "keys")
            held_key(call)
            action_and_plan(call)
            shared_name(call)
            removed(call)
            removed_under_key(call)
            returned(call)
            follow(call)
        finally:
            check(call("finish_benchmark", expected_world=state["world"]), "ok")
