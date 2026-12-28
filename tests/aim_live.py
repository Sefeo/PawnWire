# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Aim in one step and the answers that name the way out, in an open test editor: py -3 -m tests.warm aim_live

The check minimized needs a window on the screen, so ask for it by name in an editor opened with --visible:
py -3 -m tests.warm --open --visible --engine E --project PATH aim_live:minimized
"""
import ctypes
from ctypes import wintypes
import math
from pathlib import Path
import subprocess
import sys
import time
import traceback

from cli import pw
from tests.live import check, command, session
from tests.pie import fixture, wait_for_world

ROOT = Path(__file__).resolve().parents[1]


def measured(call):
    """The angle from the camera to the middle of the target, worked out here from what the test host reads."""
    numbers = call("fixture", command="aim_measure")["status"].split()
    ex, ey, ez, pitch, yaw, tx, ty, tz = map(float, numbers)
    pitch_r, yaw_r = math.radians(pitch), math.radians(yaw)
    look = (math.cos(pitch_r) * math.cos(yaw_r), math.cos(pitch_r) * math.sin(yaw_r), math.sin(pitch_r))
    to = (tx - ex, ty - ey, tz - ez)
    cosine = sum(a * b for a, b in zip(look, to)) / math.hypot(*to)
    return math.degrees(math.acos(max(-1., min(1., cosine)))), (ex, ey, ez, pitch, yaw)


def away(call):
    """Turns the camera far from the target, so that the next aim has work to do."""
    fixture(call, "aim_away")
    time.sleep(.3)
    angle, camera = measured(call)
    assert angle >= 40, angle
    return camera


def said(pid, call, *words, expected="completed"):
    """One command as pw runs it, with the text that it prints, hint included."""
    args = pw.parse(list(words))
    result = check(pw.execute(call, args), expected)
    return result, pw.live_output(pid, result, args)


def turn(result):
    return next(row for row in result["rows"] if row["cmd"] == "traverse")


def unmoved(call, before):
    time.sleep(.3)
    _, after = measured(call)
    assert all(abs(a - b) < .05 for a, b in zip(before, after)), (before, after)


def one_step(pid):
    """A filter, a handle and a plan step each end on the target from at least 40 degrees away."""
    wait_for_world(pid, None)
    with session(pid) as call:
        fixture(call, "aim_fixture")
        time.sleep(.3)
        found = command(call, "find", "--name", "WireAimTarget", expected="ok")["meshes"]
        assert len(found) == 1, found
        for words in (["aim", "WireAimTarget"], ["aim", "--mesh", found[0]["handle"]], ["plan", "aim WireAimTarget"]):
            away(call)
            result, text = said(pid, call, *words)
            row = turn(result)
            assert row["visibility_target"] is True, row
            angle, _ = measured(call)
            assert angle <= .35, (words, angle, text)
            print(words[:2], f"ended {angle:.3f} degrees from the target")
            if words == ["aim", "WireAimTarget"]:
                print(f"answer of {len(text)} characters, longest row {max(map(len, text.splitlines()))}:")
                print(text)


def faults(pid):
    """A wall, two meshes with one name, a look action that does not exist and a game that ignores look input."""
    wait_for_world(pid, None)
    with session(pid) as call:
        fixture(call, "aim_fixture")
        time.sleep(.3)
        said(pid, call, "aim", "WireAimTarget")

        fixture(call, "aim_wall")
        away(call)
        result, text = said(pid, call, "aim", "WireAimTarget")
        assert turn(result)["visibility_target"] is False and "WireAimWall" in text, text
        print("wall:", text)
        fixture(call, "aim_wall_off")
        result, text = said(pid, call, "aim", "WireAimTarget")
        assert turn(result)["visibility_target"] is True and "WireAimWall" not in text, text

        fixture(call, "aim_part")    # The same wall as a second mesh of the target's own actor.
        away(call)
        result, text = said(pid, call, "aim", "WireAimTarget")
        assert turn(result)["visibility_target"] is False and ".WireAimPart" in text, text
        print("part:", text)
        fixture(call, "aim_part_off")
        result, text = said(pid, call, "aim", "WireAimTarget")
        assert turn(result)["visibility_target"] is True, text

        fixture(call, "aim_pitch_limit")    # The view turns, then stops short of the target.
        try:
            for words in (["aim", "WireAimTarget"], ["plan", "aim WireAimTarget"]):
                away(call)
                started = time.monotonic()
                result, text = said(pid, call, *words, expected="view_stopped")
                assert turn(result)["error_deg"] > 5 and "pitch limit" in text, text
                assert time.monotonic() - started < 4, text
                print(words[0], "view_stopped:", text)
        finally:
            fixture(call, "aim_pitch_free")
        away(call)
        said(pid, call, "aim", "WireAimTarget")

        for words in (["aim", "WireAimTwin"], ["plan", "aim WireAimTwin"]):
            before = away(call)
            _, text = said(pid, call, *words, expected="ambiguous_mesh")
            assert "--mesh HANDLE" in text, text
            unmoved(call, before)
        said(pid, call, "aim", "WireAimTwinA")    # One of the two, named in full.

        for words in (["aim", "WireAimTarget", "--look", "IA_NoSuch"], ["plan", "aim WireAimTarget --look IA_NoSuch"]):
            before = away(call)
            result, text = said(pid, call, *words, expected="stale_or_missing_action")
            assert not result.get("rows"), result    # Refused before the first step.
            assert "IA_MouseLook" in text and "mouse DX DY" in text, text
            unmoved(call, before)
        print("no look action:", text)

        away(call)
        fixture(call, "aim_ignore_look")
        try:
            for words in (["aim", "WireAimTarget"], ["plan", "aim WireAimTarget"]):
                begin = time.monotonic()
                _, text = said(pid, call, *words, expected="look_ignored")
                spent = time.monotonic() - begin
                assert spent < 3 and "mouse DX DY" in text, (spent, text)
                print(words[0], f"look_ignored after {spent:.1f} s")
        finally:
            fixture(call, "aim_look_again")
        said(pid, call, "aim", "WireAimTarget")
        angle, _ = measured(call)
        assert angle <= .35, angle


def hints(pid):
    """The other answers that name the way out, alone and inside a plan, from the real engine."""
    wait_for_world(pid, None)
    with session(pid) as call:
        for words in (["mouse", "300", "0"], ["plan", "mouse 300 0"]):
            _, text = said(pid, call, *words, expected="invalid_mouse")
            assert "-200 to 200" in text, text
        for words in (["stroke", "3,0,10", "--hold", "LeftShift"], ["plan", "stroke 3,0,10 --hold LeftShift"],
                      ["mouse", "0", "2", "--hold", "LeftShift"], ["plan", "mouse 0 2 --hold LeftShift"]):
            _, text = said(pid, call, *words, expected="unsupported_key")
            assert "--overlay 0:LeftShift:14" in text, text
        fixture(call, "probe_fixture")    # J now teleports the character upwards.
        _, text = said(pid, call, "plan", "--guarded", "wait .1; key J; wait .5", expected="sudden_displacement")
        assert "without --guarded" in text, text
        print("guard:", text)


def drag_and_frame(pid):
    """gesture and frame name their mesh in one step, as aim does."""
    wait_for_world(pid, None)
    with session(pid) as call:
        fixture(call, "gesture_fixture")
        time.sleep(.3)
        result = command(call, "gesture", "WireGesturePanel", "--hold", "LeftMouseButton", "--drag=4,0,15",
                         expected="completed")
        assert result["rows"][0]["cmd"] == "track" and result["rows"][-1]["world_change"] > 20, result["rows"][-1]
        framed = command(call, "frame", "WireGesturePanel", "--look-only", expected="completed")
        assert framed["rows"][0]["cmd"] == "track" and framed["rows"][-1]["in_frame"], framed["rows"][-1]


def windows(pid):
    """The visible top-level windows of this process, and of no other."""
    user = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(handle, _):
        owner = wintypes.DWORD()
        user.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        if owner.value == pid and user.IsWindowVisible(handle):
            found.append(handle)
        return True

    user.EnumWindows(each, 0)
    return found


def doctor(pid):
    reply = subprocess.run([sys.executable, str(ROOT / "cli/pw.py"), "--pid", str(pid), "doctor"],
                           capture_output=True, text=True, timeout=60)
    return reply.stdout + reply.stderr


def minimized(pid):
    """A minimized editor says so to shot and doctor, and both work again when it is restored."""
    wait_for_world(pid, None)
    shown = windows(pid)
    assert shown, "no visible window: open this editor with tests.warm --open --visible"
    with session(pid) as call:
        command(call, "shot", expected="ok")
    assert "minimized" not in doctor(pid)
    user = ctypes.windll.user32
    for handle in shown:
        user.ShowWindow(handle, 6)    # SW_MINIMIZE
    try:
        time.sleep(1)
        with session(pid) as call:
            _, text = said(pid, call, "shot", expected="window_minimized")
            assert "restore" in text, text
            _, text = said(pid, call, "plan", "key J; shot", expected="window_minimized")
            assert "restore" in text, text
        report = doctor(pid)
        assert "window_minimized" in report, report
        print("doctor:", report)
    finally:
        for handle in shown:
            user.ShowWindow(handle, 4)    # SW_SHOWNOACTIVATE: back, without taking the keyboard.
    time.sleep(1)
    with session(pid) as call:
        command(call, "shot", expected="ok")
    assert "minimized" not in doctor(pid)


CHECKS = [one_step, faults, hints, drag_and_frame]


def verify(pid, only=()):
    failed = []
    for test in [t for t in CHECKS + [minimized] if t.__name__ in only or not only and t in CHECKS]:
        begin = time.monotonic()
        try:
            test(pid)
            print("PASS", test.__name__, f"{time.monotonic() - begin:.1f} s", flush=True)
        except Exception as error:
            traceback.print_exc()
            print("FAIL", test.__name__, f"{type(error).__name__}: {str(error)[:300]}", flush=True)
            failed.append(test.__name__)
    assert not failed, failed
