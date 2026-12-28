# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""The helper script that the stock route keeps and reuses in tests/stock_probe_live.py.

It runs inside the editor, through the engine's execute_python tool, and uses only Unreal's Python API
and the toolsets that ship with the engine. Coroutines take the script's call_tool.
"""
import asyncio
import base64
import json
import os
import re

import unreal

PRESS = "InputToolset.InputToolset.ApplyInput"
OBJECTS = "EditorToolset.ObjectToolset."
CAPTURE = "SceneCaptureToolset.SceneCaptureToolset.CaptureGameViewport"
LOG = "Engine.LogSubsystem.GetLogEntries"
FIND = "WidgetFinder.WidgetFinderSubsystem."
ACT = "WidgetExecutor.WidgetExecutorSubsystem."


def world():
    return unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()


def now():
    return unreal.GameplayStatics.get_time_seconds(world())


def player():
    return unreal.GameplayStatics.get_player_pawn(world(), 0)


def player_state():
    return unreal.GameplayStatics.get_player_state(world(), 0)


def actor(name):
    for each in unreal.GameplayStatics.get_all_actors_of_class(world(), unreal.Actor):
        if each.get_name() == name:
            return each
    raise LookupError("no actor " + name)


async def search(call_tool, pattern, cm=1000, cls=""):
    """Every property whose name matches, on the player and each actor within cm, components included."""
    origin, found = player().get_actor_location(), []
    for each in unreal.GameplayStatics.get_all_actors_of_class(world(), unreal.Actor):
        if (each.get_actor_location() - origin).length() > cm or cls not in each.get_class().get_name():
            continue
        parts = [each] + list(each.get_components_by_class(unreal.ActorComponent))
        for part in parts:
            ref = {"refPath": part.get_path_name()}
            names = await call_tool(OBJECTS + "ListProperties", instance=ref, nameFilter=pattern)
            names = [n for n in names if not n.endswith("{...}")]
            if names:
                values = await call_tool(OBJECTS + "GetProperties", instance=ref, properties=names)
                label = each.get_name() + ("" if part == each else "/" + part.get_name())
                found.append([label, json.loads(values)])
    return found


def press(call_tool, key):
    return asyncio.ensure_future(call_tool(
        PRESS, request={"entries": [{"key": {"keyName": key}, "value": {"x": 1, "y": 0, "z": 0}}]}))


async def watch(call_tool, key, name, prop, seconds=2.0):
    """Press a key and look at one property on every tick until it is true or the time is up."""
    target = actor(name)
    before = target.get_editor_property(prop)
    start = now()
    pressed = press(call_tool, key)
    while now() - start < seconds:
        await asyncio.sleep(0)
        if target.get_editor_property(prop) and not before:
            await pressed
            return {"before": before, "became_true_s": round(now() - start, 3)}
    await pressed
    return {"before": before, "became_true_s": None, "watched_s": seconds, "after": target.get_editor_property(prop)}


_marks = [0]


async def during(call_tool, key, seconds=.3):
    """Press a key and return the errors logged from then on, each with whether it was logged before."""
    _marks[0] += 1
    mark = "PWSTOCKMARK%d.%d" % (os.getpid(), _marks[0])
    unreal.log(mark)
    pressed = press(call_tool, key)
    start = now()
    while now() - start < seconds:
        await asyncio.sleep(0)
    await pressed
    pattern = r": Error: |Ensure condition failed|Script Msg|Bringing World .* up for play|" + mark
    rows = await call_tool(LOG, pattern=pattern, maxEntries=0)
    at = max(i for i, row in enumerate(rows) if row.endswith("LogPython: " + mark))
    began = max((i for i, row in enumerate(rows[:at]) if "Bringing World" in row), default=0)
    text = lambda row: re.sub(r"^\[[^\]]*\]\[\s*\d+\]", "", row)
    earlier = {text(row) for row in rows[began + 1:at]}    # Since this Play session began.
    out = {}
    for row in rows[at + 1:]:
        if "PWSTOCKMARK" not in row:
            line = text(row)
            entry = out.setdefault(line, {"error": line[:300], "count": 0, "logged_before": line in earlier})
            entry["count"] += 1
    return list(out.values())


async def capture(call_tool, path, size):
    result = await call_tool(CAPTURE, world={"refPath": world().get_path_name()}, maxResolution=size)
    image = result["image"]
    data = image.get("data") or image.get("uri", "").split("base64,")[-1]
    with open(path, "wb") as out:
        out.write(base64.b64decode(data))
    return path


def shots_folder():
    folder = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_saved_dir()) + "StockShots"
    os.makedirs(folder, exist_ok=True)
    return folder


async def shot_on_effect(call_tool, key, component, size=640, after=.05):
    """Press a key and capture just after the named effect component becomes active."""
    fx = next(c for c in player().get_components_by_class(unreal.FXSystemComponent) if c.get_name() == component)
    start = now()
    pressed = press(call_tool, key)
    while not fx.is_active():
        if now() - start > 2:
            return {"error": "never active"}
        await asyncio.sleep(0)
    active = now()
    while now() - active < after:
        await asyncio.sleep(0)
    path = await capture(call_tool, shots_folder() + "/effect.png", size)
    await pressed
    return {"path": path, "active_after_s": round(active - start, 3)}


async def shots(call_tool, key, times=4, every=.2, size=320):
    """Press a key and capture at even intervals."""
    pressed = press(call_tool, key)
    start, out = now(), []
    for index in range(times):
        while now() - start < index * every:
            await asyncio.sleep(0)
        out.append([round(now() - start, 2), await capture(call_tool, "%s/take%d.png" % (shots_folder(), index), size)])
    await pressed
    return out


async def _refs(call_tool):
    """Slate refs of the game's painted buttons, by UMG name."""
    request = {"query": "and(isa(SButton), under(type(SViewport)))", "limit": -1}
    found = await call_tool(FIND + "Query", request=request)
    if not found["bSuccess"] and "stopped" in found["errorMessage"]:    # The finder stops with each Play session.
        await call_tool(FIND + "StartService")
        await asyncio.sleep(.5)
        found = await call_tool(FIND + "Query", request=request)
    if not found["bSuccess"]:
        raise RuntimeError(found["errorMessage"])
    return {row["name"]: row["ref"] for row in found["results"]}


def _on_screen(widget):
    """Whether a menu in the viewport holds this widget. Closed menus linger until they are collected."""
    while widget:
        widget = widget.get_outer()
        if isinstance(widget, unreal.UserWidget) and widget.is_in_viewport():
            return True
    return False


def _buttons():
    """Each live UMG button as (name, label, widget), from the game world only."""
    for button in unreal.ObjectIterator(unreal.Button):
        if button.get_world() != world() or not _on_screen(button):
            continue
        child = button.get_child_at(0) if button.get_children_count() else None
        label = str(child.get_text()) if isinstance(child, unreal.TextBlock) else ""
        # CommonUI paints its own Slate button type, so the finder knows it by that name.
        name = "SCommonButton" if "CommonButton" in button.get_class().get_name() else button.get_name()
        yield name, label, button


async def menu(call_tool):
    """Every button, with whether a click would reach it and why not."""
    refs = await _refs(call_tool)
    rows = []
    for name, label, button in _buttons():
        ref = refs.pop(name, None)
        if ref is None:
            parent = button.get_parent()
            where = "scrolled out of " + parent.get_name() if isinstance(parent, unreal.ScrollBox) else "not painted"
            rows.append([label or name, where if button.get_is_enabled() else "disabled"])
            continue
        hit = await call_tool(ACT + "HitTest", request={"ref": ref})
        rows.append([label or name, "ok" if hit["bReached"] else hit["missReason"].split(" -- ")[0]])
    for name, ref in refs.items():    # Painted buttons without a plain UMG button of the same name.
        hit = await call_tool(ACT + "HitTest", request={"ref": ref})
        rows.append([name, "ok" if hit["bReached"] else hit["missReason"].split(" -- ")[0]])
    return rows


async def click(call_tool, wanted):
    """Click the button with this label or name, scrolling its list to it if need be."""
    matches = [row for row in _buttons() if wanted in row[:2]]
    if len(matches) != 1:
        return {"matches": [row[0] for row in matches]}
    name, _, button = matches[0]
    refs = await _refs(call_tool)
    if isinstance(button.get_parent(), unreal.ScrollBox):
        button.get_parent().scroll_widget_into_view(button, False)
        # The finder mirrors the screen a little behind it. Wait until the pointer can reach the button.
        for _ in range(30):
            await asyncio.sleep(.1)
            refs = await _refs(call_tool)
            if name in refs and (await call_tool(ACT + "HitTest", request={"ref": refs[name]}))["bReached"]:
                break
    if name not in refs:
        return {"refused": "not painted"}
    return await call_tool(ACT + "Click", request={"ref": refs[name]})
