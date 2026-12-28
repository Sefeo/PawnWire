# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""A click counts while Unreal is not the foreground window, in an editor opened with --visible:
py -3 -m tests.warm --open --visible --engine E --project PATH click_live

An editor that draws off screen has no window that can be in the foreground or lose it, so the fault cannot show there.
"""
import ctypes
from ctypes import wintypes
import time

from tests.aim_live import windows
from tests.live import command, session
from tests.pie import fixture, wait_for_world


def in_front(pid):
    """Whether the foreground window belongs to this editor."""
    user = ctypes.windll.user32
    owner = wintypes.DWORD()
    user.GetWindowThreadProcessId(user.GetForegroundWindow(), ctypes.byref(owner))
    return owner.value == pid


def buttons(call):
    for _ in range(50):
        found = command(call, "ui", expected="ok").get("buttons", [])
        if len(found) >= 2:
            return found
        time.sleep(.1)
    raise AssertionError("the two buttons were never painted")


def verify(pid):
    wait_for_world(pid, None)
    shown = windows(pid)
    assert shown, "no visible window: open this editor with tests.warm --open --visible"
    user = ctypes.windll.user32
    with session(pid) as call:
        fixture(call, "buttons")
        try:
            # Minimized and restored, Unreal is told that it is no longer active.
            for handle in shown:
                user.ShowWindow(handle, 6)    # SW_MINIMIZE
            time.sleep(1)
            for handle in shown:
                user.ShowWindow(handle, 4)    # SW_SHOWNOACTIVATE: back, without taking the keyboard.
            time.sleep(1)
            assert not in_front(pid), "inconclusive: Unreal is in the foreground. Click another window and run again"
            answers = []
            for _ in range(10):
                first = buttons(call)[-2]["button"]    # It adds 1 to the fixture's counter.
                answers.append(command(call, "click", first, expected="delivered")["status"])
                time.sleep(.1)
            counted = int(call("fixture", command="clicked")["status"])
            assert not in_front(pid), "inconclusive: Unreal came to the foreground during the clicks"
            assert len(answers) == counted == 10, f"{len(answers)} delivered, {counted} counted"
            print("10 clicks delivered and counted with Unreal in the background")
        finally:
            fixture(call, "done")    # Play starts again, without the buttons and the cursor.
