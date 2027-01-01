# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""The names and tick intervals which `inputs` accepts, on the command line and in case files.

The plugin applies the same rule in InputSchedule.h: a plain keyboard or mouse button as `key` takes it, a modifier
other than the command keys, or a listed gamepad control. The live inputs check compares the two name sets.
"""
import re

PAD_AXES = {"Gamepad_" + side + axis for side in ("Left", "Right") for axis in ("X", "Y", "TriggerAxis")}
PAD_BUTTONS = {"Gamepad_" + suffix for suffix in (
    "LeftShoulder", "RightShoulder", "LeftThumbstick", "RightThumbstick",
    "FaceButton_Bottom", "FaceButton_Top", "FaceButton_Left", "FaceButton_Right",
    "DPad_Up", "DPad_Down", "DPad_Left", "DPad_Right")}
KEYS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ") | set(
    "Zero One Two Three Four Five Six Seven Eight Nine "
    "NumPadZero NumPadOne NumPadTwo NumPadThree NumPadFour NumPadFive NumPadSix NumPadSeven NumPadEight NumPadNine "
    "Multiply Add Subtract Decimal Divide "
    "BackSpace Tab Enter Pause CapsLock SpaceBar PageUp PageDown End Home Left Up Right Down Insert Delete "
    "NumLock ScrollLock "
    "Semicolon Equals Comma Underscore Hyphen Period Slash LeftBracket Backslash RightBracket Apostrophe "
    "Ampersand Asterix Caret Colon Dollar Exclamation LeftParantheses RightParantheses Quote "
    "A_AccentGrave E_AccentGrave E_AccentAigu C_Cedille Section "
    "LeftShift RightShift LeftControl RightControl LeftAlt RightAlt "
    "LeftMouseButton RightMouseButton MiddleMouseButton ThumbMouseButton ThumbMouseButton2".split())
INPUT_BUTTONS = KEYS | PAD_BUTTONS
# Unreal reads key names without regard to case. Neither `key` nor `inputs` presses a name outside this set.
BUTTON_NAMES = {name.lower() for name in INPUT_BUTTONS}
# `key` refuses these, so a draft presses them with `inputs` even when nothing overlaps.
ONLY_INPUTS = {name.lower() for name in PAD_BUTTONS} | {
    "leftshift", "rightshift", "leftcontrol", "rightcontrol", "leftalt", "rightalt"}
# Unreal reads key names without regard to case.
_NAMES = {name.lower(): name for name in INPUT_BUTTONS | PAD_AXES}

# `key` and strokes stop at 300 ticks. A recorded hold can be longer. InputSchedule.h applies the same limit.
MAX_TICKS = 1200
INPUT_TIMING = (f"inputs uses --ticks 1..{MAX_TICKS}. In --ticks 36 --axis 'Gamepad_RightX=-0.6@6+20' "
                "the offset is 6, the duration is 20 ticks (6 through 25), and release is at 26. "
                "Simulation ticks have no fixed seconds conversion.")
TOUCHING = ("touching presses of {0}: the game would see it held all along. Leave at least one tick between them")


def schedule(ticks, buttons, axes):
    """The controls of one inputs request, checked. Names come back as Unreal writes them."""
    if not 1 <= ticks <= MAX_TICKS:
        raise ValueError(INPUT_TIMING)
    controls = []
    if not 1 <= len(buttons) + len(axes) <= 16:
        raise ValueError("inputs requires 1..16 --button or --axis intervals")
    for axis, specs in ((False, buttons), (True, axes)):
        for spec in specs:
            pair, timed, span = spec.partition("@")
            name, equals, raw = pair.partition("=")
            key = _NAMES.get(name.lower())
            if key not in (PAD_AXES if axis else INPUT_BUTTONS):
                raise ValueError(f"unsupported control {name[:64]!r}. Buttons are keyboard keys, mouse buttons and "
                                 "gamepad buttons. Escape, the console key, function keys, command keys and the wheel "
                                 "are refused. Sticks and triggers use --axis, for example "
                                 "Gamepad_LeftTriggerAxis in [0,1]")
            start, length = 0, ticks
            if timed:
                if not re.fullmatch(r"[0-9]{1,4}\+[0-9]{1,4}", span):
                    raise ValueError(INPUT_TIMING)
                start, length = map(int, span.split("+"))
            if not length or start + length > ticks:
                raise ValueError(INPUT_TIMING)
            for other in controls:
                if other["key"] != key:
                    continue
                if start < other["start"] + other["ticks"] and other["start"] < start + length:
                    raise ValueError(f"overlapping inputs for {key}")
                # One axis may change its value at a touching point. A button cannot be pressed again there.
                if not axis and (start == other["start"] + other["ticks"] or other["start"] == start + length):
                    raise ValueError(TOUCHING.format(key))
            item = dict(key=key, start=start, ticks=length)
            if axis:
                if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", raw):
                    raise ValueError(f"use --axis {key}=VALUE with a finite decimal")
                value = float(raw)
                if not (0 if key.endswith("TriggerAxis") else -1) <= value <= 1:
                    raise ValueError(f"{key} expects [-1,1] for sticks or [0,1] for triggers")
                item["value"] = value
            elif equals:
                raise ValueError(f"use --button {key} without a value")
            controls.append(item)
    return controls


def case_step(step):
    """The controls of an `inputs` step in a guarded case, which allows only the plain form."""
    words = step.split(" ")
    if (len(words) < 5 or len(words) % 2 == 0 or words[:2] != ["inputs", "--ticks"]
            or not re.fullmatch(r"[1-9][0-9]{0,3}", words[2])
            or any(flag not in ("--button", "--axis") for flag in words[3::2])):
        raise ValueError("expected inputs --ticks N followed by --button or --axis intervals")
    pairs = list(zip(words[3::2], words[4::2]))
    return schedule(int(words[2]), [v for f, v in pairs if f == "--button"], [v for f, v in pairs if f == "--axis"])
