# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Menus with no adapter, shaped like a player's visit: main menu without a pawn, play, pause, resume, another level.

The fixture builds real UMG widgets at run time. See tests/native/Bridge/MenuFixture.inl.
"""
import hashlib
import json
from pathlib import Path
import sys
import time
import uuid

from cli import pw
from tests.live import check, command, session
from tests.pie import fixture


def ui(call, *args, expected="delivered"):
    return command(call, "ui", *args, expected=expected)


def rows(call):
    """The listing by widget name. Widgets without one do not occur in the fixture."""
    listing = ui(call, expected="ok")
    return listing, {row["name"]: row for row in listing["widgets"]}


def events(call):
    return [e for e in call("fixture", command="menu_log")["status"].split(",") if e]


def ask(call, what):
    return call("fixture", command=what)["status"]


def until(what, probe):
    for _ in range(60):
        found = probe()
        if found:
            return found
        time.sleep(.1)
    raise AssertionError(f"never happened: {what}")


def extra(call):
    """A list view, a field of several lines and a field that cannot be typed into."""
    fixture(call, "menu_extra")
    found = until("the second menu is painted", lambda: (
        lambda pair: pair[1] if "x" in pair[1].get("Notes", {}) else None)(rows(call)))
    assert {name: found[name]["kind"] for name in ("Rows", "Notes", "Locked")} == dict(
        Rows="scroll", Notes="text", Locked="text"), found
    assert found["Notes"]["empty"] is True and found["Locked"]["empty"] is False, found

    # A list view makes rows only for what it shows, so a far entry appears as the list is scrolled.
    def shown():
        return [row for row in ui(call, expected="ok")["widgets"] if row.get("label") == "Row 25" and "x" in row]

    assert not shown()
    for _ in range(20):
        ui(call, "scroll", "Rows", "3")
        time.sleep(.1)
        if shown():
            break
    ui(call, "click", "Row 25")
    assert events(call) == ["row:25"], events(call)
    marker = "Note " + uuid.uuid4().hex[:12]
    typed = ui(call, "type", "Notes", marker)
    assert typed["length"] == len(marker) and marker not in json.dumps(typed), typed
    assert ask(call, "menu_notes:" + hashlib.md5(marker.encode()).hexdigest()) == "match"
    ui(call, "type", "Locked", "x", expected="read_only_field")
    assert ask(call, "menu_locked") == "kept"
    check(call("fixture", command="menu_extra_close"), "ok")
    print("list view, field of several lines and read-only field PASS")


def long_list(call):
    """More entries than a listing holds: cut and said so, within one reply, with the rest on one line."""
    check(call("fixture", command="menu_long"), "ok")

    def painted():
        listing = ui(call, expected="ok")
        return listing if any("x" in row and row.get("name") == "Long_1" for row in listing["widgets"]) else None

    listing = until("the long menu is painted", painted)
    assert len(listing["widgets"]) == 128 and listing["truncated"], (len(listing["widgets"]), listing["truncated"])
    assert len(json.dumps(listing, ensure_ascii=False, separators=(",", ":")).encode()) < 65536
    by_name = {row["name"]: row for row in listing["widgets"]}
    text = pw.render_result(0, listing, pw.parse(["ui"]))
    line = next(line for line in text.splitlines() if line.startswith("offscreen scroll=Long "))
    assert "\\u4e16" in line and "Same" not in line, line[:200]
    assert all(by_name[name]["offscreen"] and f"id={by_name[name]['id']} " in text for name in ("Long_60", "Long_61"))
    check(call("fixture", command="menu_extra_close"), "ok")
    print("140 entries: 128 listed, truncated, off-screen ones on one line, two of a label kept apart PASS")


def dropdown(call):
    """The entries of an open dropdown are not listed. The menu keys choose one."""
    assert rows(call)[1]["Difficulty"]["value"] == "Easy"
    ui(call, "click", "Difficulty")
    time.sleep(.2)
    ui(call, "key", "Down")
    time.sleep(.1)
    ui(call, "key", "Enter")
    time.sleep(.2)
    assert rows(call)[1]["Difficulty"]["value"] == "Hard", rows(call)[1]["Difficulty"]
    print("dropdown by ui click, Down, Enter PASS")


def main_menu(call):
    fixture(call, "menu_main")
    listing, found = until("the menu is painted", lambda: (
        lambda pair: pair if "x" in pair[1].get("StartButton", {}) else None)(rows(call)))
    state = check(call("describe"), "ok")
    assert state["subject"] == {"kind": "none"}, state["subject"]

    # The name field opened with the focus, so only buttons show their text and nothing else runs.
    assert listing["labels"] == "buttons_only" and not listing["truncated"], listing
    assert "other windows" in listing["coverage"]
    assert {f"Item_{n}" for n in range(1, 31)} <= set(found), sorted(found)
    # Off-screen entries share one line of the text, and each is there by the words that click it.
    text = pw.render_result(0, listing, pw.parse(["ui"]))
    offscreen = [line for line in text.splitlines() if line.startswith("offscreen scroll=Levels ")]
    assert len(offscreen) == 1 and '"Item 20"' in offscreen[0], text
    kinds = {name: found[name]["kind"] for name in
             ("PlayerName", "PasswordBox", "HardMode", "Volume", "Difficulty", "Levels", "Item_1", "StartButton")}
    assert kinds == dict(PlayerName="text", PasswordBox="text", HardMode="checkbox", Volume="slider",
                         Difficulty="combo", Levels="scroll", Item_1="button", StartButton="button"), kinds
    assert found["PlayerName"]["empty"] and "label" not in found["PlayerName"]
    assert found["PasswordBox"]["password"] and not found["PasswordBox"]["empty"]
    assert "hunter2secret" not in json.dumps(listing)
    assert found["HardMode"]["checked"] is False and found["Volume"]["value"] == 0
    assert found["StartButton"]["label"] == "Start Game"
    assert found["Item_20"]["offscreen"] and found["Item_20"]["scroll"] == "Levels" and "x" not in found["Item_20"]
    assert found["DisabledButton"]["enabled"] is False
    assert found["CoveredButton"]["covered"] and found["CoveredButton"]["enabled"]
    assert found["TwinA"]["label"] == found["TwinB"]["label"] == "Twin"
    assert "label" not in found["IconButton"]
    old_buttons = listing["buttons"]
    assert old_buttons and set(old_buttons[0]) == {"button", "x", "y"}, old_buttons

    command(call, "read", "hud", expected="private_input")
    command(call, "key", "W", expected="private_input")

    marker = "Zed " + uuid.uuid4().hex[:12]
    typed = ui(call, "type", "PlayerName", marker, "--commit")
    assert typed["length"] == len(marker) and typed["committed"] and marker not in json.dumps(typed), typed
    assert ask(call, "menu_name:" + hashlib.md5(marker.encode()).hexdigest()) == "match"
    assert events(call) == ["commit"], events(call)
    command(call, "read", "hud", expected="ok")
    listing, found = rows(call)
    assert "labels" not in listing and found["PlayerName"]["empty"] is False, listing
    assert marker not in json.dumps(listing)

    ui(call, "type", "PasswordBox", "other", expected="password_field")
    assert ask(call, "menu_password") == "kept"
    ui(call, "type", "Start Game", "x", expected="not_a_text_field")
    ui(call, "click", "PlayerName", expected="use_ui_type")
    print("list, type, password and private field PASS")

    ticked = ui(call, "click", "HardMode")
    assert ticked["changed"] and ticked["widget"]["checked"], ticked
    slid = ui(call, "click", "Volume", "--at", "0.75")
    assert .65 < slid["widget"]["value"] < .85, slid

    # A click on an entry outside its box scrolls the box first and then presses that entry once.
    assert rows(call)[1]["Item_20"]["offscreen"]
    far = ui(call, "click", "Item 20")
    assert far["scrolled"] and "x" in far["widget"], far
    assert events(call) == ["commit", "check:1", "item:20"], events(call)
    # The wheel still moves the list both ways.
    ui(call, "scroll", "Levels", "-50")
    assert rows(call)[1]["Item_20"]["offscreen"]
    for _ in range(20):
        ui(call, "scroll", "Levels", "3")
        if "x" in rows(call)[1]["Item_20"]:
            break
    assert "x" in rows(call)[1]["Item_20"]

    ui(call, "click", "DisabledButton", expected="disabled_widget")
    ui(call, "click", "Covered", expected="blocked_widget")
    ui(call, "click", "No such button", expected="no_widget")
    both = ui(call, "click", "Twin", expected="ambiguous_widget")
    assert [m["name"] for m in both["matches"]] == ["TwinA", "TwinB"], both
    handle = both["matches"][1]["id"]
    command(call, "click", handle, expected="delivered")
    command(call, "click", handle, expected="stale_widget")
    ui(call, "click", "IconButton")
    assert events(call) == ["commit", "check:1", "item:20", "twin_b", "icon"], events(call)
    print("tick, slide, scroll, click the 20th, refusals and two of a name PASS")

    dropdown(call)

    common = ask(call, "menu_common") == "1"
    if common:
        assert rows(call)[1]["CommonPlay"]["kind"] == "button"
        ui(call, "click", "CommonPlay")
        assert events(call)[-1] == "common" and events(call).count("common") == 1, events(call)
        print("CommonUI button PASS")
    else:
        print("CommonUI button NOT TESTED: the plugin is not enabled in this host")

    check(call("fixture", command="menu_editor_field"), "ok")
    try:
        ui(call, "click", "IconButton", expected="user_busy")
        ui(call, "click", "Item 1", expected="user_busy")
        assert rows(call)[1]["Item_1"]["offscreen"]    # Nothing scrolled for a refused click.
        ui(call, "key", "Down", expected="user_busy")
        ui(call, "scroll", "Levels", "1", expected="user_busy")
        assert rows(call)[0]["labels"] == "buttons_only"
    finally:
        check(call("fixture", command="menu_editor_close"), "ok")
    assert events(call).count("icon") == 1
    print("someone typing in the editor PASS")

    check(call("fixture", command="menu_console"), "ok")
    try:
        ui(call, "click", "IconButton", expected="private_input")
    finally:
        check(call("fixture", command="menu_console_off"), "ok")
    assert ask(call, "menu_other_captor") == "1"
    try:
        ui(call, "click", "IconButton", expected="pointer_busy")
        ui(call, "click", "Item 1", expected="pointer_busy")
        assert rows(call)[1]["Item_1"]["offscreen"]
    finally:
        check(call("fixture", command="menu_release_pointer"), "ok")
    assert events(call).count("icon") == 1, events(call)
    print("open console and a held mouse: private_input and pointer_busy, nothing pressed PASS")
    return marker


def gameplay(call):
    started = ui(call, "click", "Start Game")
    assert started["changed"] and not started["paused"], started
    until("a character", lambda: call("describe").get("subject", {}).get("kind") == "character")
    command(call, "until", "grounded=true", "--timeout", "5s")

    # The viewport holds the mouse while the game is played. It is borrowed for the click and handed back.
    held = ask(call, "menu_hold_pointer")
    ui(call, "click", "Map")
    assert events(call)[-1] == "hud", events(call)
    assert ask(call, "menu_pointer") == held, (held, "not handed back")
    print("click over the running game PASS, pointer held:", held)

    world = check(call("describe"), "ok")["world"]
    # The press itself pauses the game, and the receipt says so.
    sent = command(call, "key", "Escape", expected="paused")
    assert sent["viewport_down"], sent
    state =until("the pause menu", lambda: (lambda s: s if s.get("paused") else None)(call("describe")))
    assert state["world"] == world and events(call)[-1] == "pausekey", (state["world"], events(call))
    listing, found = until("it is painted", lambda: (
        lambda pair: pair if "x" in pair[1].get("ResumeButton", {}) else None)(rows(call)))
    assert found["ResumeButton"]["focused"], found
    print("Escape opens the pause menu without ending Play PASS")

    command(call, "key", "W", expected="paused")
    moved = ui(call, "key", "Down")
    assert moved["changed"] and moved["paused"] and rows(call)[1]["OptionsButton"]["focused"], moved
    ui(call, "key", "Up")
    assert rows(call)[1]["ResumeButton"]["focused"]
    resumed = ui(call, "key", "Enter")
    assert not resumed["paused"] and events(call)[-1] == "resume", (resumed, events(call))

    command(call, "key", "P", expected="paused")
    until("paused again", lambda: call("describe").get("paused"))
    ui(call, "key", "Gamepad_DPad_Down")
    assert rows(call)[1]["OptionsButton"]["focused"]
    ui(call, "click", "Options")
    assert events(call)[-1] == "options"
    resumed = command(call, "click", rows(call)[1]["ResumeButton"]["id"], expected="delivered")
    assert not resumed["paused"] and resumed["changed"] and events(call)[-1] == "resume", resumed
    command(call, "key", "W", "--seconds", ".1", expected="delivered")
    ui(call, "key", "Escape", expected="unsupported_key")
    print("menu keys, gamepad and Resume while paused PASS")


def another_level(call):
    old = check(call("describe"), "ok")["world"]
    actor = command(call, "nearby", expected="ok")["actors"][0]["handle"]
    command(call, "key", "P", expected="paused")
    until("painted", lambda: "x" in rows(call)[1].get("LevelButton", {}))
    moved = ui(call, "click", "Open Level")
    assert moved["previous_world"] == old and moved["world"] != old and moved["changed"], moved
    command(call, "inspect", actor, expected="stale_actor")
    try:
        command(call, "--world", old, "ui", expected="ok")
    except pw.WireError as error:
        assert "session_changed" in str(error), error
    else:
        raise AssertionError("the old world was accepted")
    print("another level PASS", moved["world"])


def written(call, marker):
    """The typed text is in no file that the editor or the client wrote."""
    saved = Path(check(call("adapter_docs"), "ok")["project_file"]).parent / "Saved"
    forms = (marker.encode(), marker.encode("utf-16-le"))
    searched = 0
    for path in saved.rglob("*"):
        if not path.is_file() or path.stat().st_mtime < time.time() - 600 or path.stat().st_size > 64 << 20:
            continue
        data = path.read_bytes()
        searched += 1
        assert not any(form in data for form in forms), path
    assert searched and (saved / "Logs").is_dir()
    print("typed text not found PASS, files searched:", searched)


def verify(pid):
    with session(pid) as call:
        state = check(call("describe"), "ok")
        assert state["benchmark_remaining_s"] > 60
        try:
            extra(call)
            long_list(call)
            marker = main_menu(call)
            gameplay(call)
            another_level(call)
            written(call, marker)
        finally:
            check(call("finish_benchmark", expected_world=check(call("describe"), "ok")["world"]), "ok")


if __name__ == "__main__":
    verify(int(sys.argv[1]))
