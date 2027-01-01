# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Games PawnWire was not written for. Run in the shared test editor on the Third Person level.

Stage B: state read, waited for and checked by path. Stage A: a custom APawn, an ACharacter without
CharacterMovement, a physics pawn and no pawn. All rows share one Play session and run in this order.
"""
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
import time

from tests.live import check, command, session, token
from tests.record import rec, wait
from cli import clips, pw

BRIDGE = Path(__file__).resolve().parents[1] / "PawnWire/Source/PawnWireBridge/Private"
MOTION = ("x", "y", "z", "vx", "vy", "vz", "speed", "pos", "velocity")


def fixture(call, name):
    return check(call("fixture", command=name), "ok")


def known():
    """Every command the Bridge knows, read from its source so that a new one cannot be forgotten."""
    def names(path, pattern):
        return set(re.findall(pattern, (BRIDGE / path).read_text(encoding="utf8")))

    queries = names("PawnWireModule.cpp", r'Query==TEXT\("(\w+)"\)')
    steps = names("WireBatch.h", r'Cmd[=!]=TEXT\("(\w+)"\)')
    tests = names("PawnWireModule.cpp", r'Test\s*[=!]=\s*TEXT\("(\w+)"\)') - {"batch"}
    player = names("WireNeeds.h", r'\{TEXT\("(\w+)"\),ENeed::(?:Player|Pawn)\}')
    assert len(queries) >= 13 and len(steps) >= 21 and len(tests) >= 6, (queries, steps, tests)
    # describe is a request of its own.
    unknown = player - queries - steps - tests - {"describe"}
    assert not unknown, unknown
    return queries, steps, tests, player


def plans():
    """A well formed plan for each step, so that only what the game lacks can refuse it."""
    track = dict(cmd="track", query="track")
    mark = dict(cmd="observe", include="camera", mark="a")
    compare = dict(cmd="observe", include="camera", compare="a")
    changed = [mark, compare, dict(cmd="if", changed=True), dict(cmd="else"), dict(cmd="end")]
    press = dict(test="key", key="P", hold_s=.05)
    return {
        "adapter": [dict(cmd="adapter", mode="read", name="none.here")],
        "expect": [dict(cmd="expect", state=dict(path="pc#exists", cmp="=", value="true"), within=0)],
        "bind": [dict(cmd="bind", paths=["pc#exists"], bind="a")],
        "sample": [dict(cmd="sample", paths=["pc#exists"], sample=True), dict(cmd="finish_series")],
        "state": [dict(cmd="state", query="state", paths=["pc#exists"])],
        "setup": [dict(cmd="setup", operation="inspect", args={})],
        # Exercise the pawn requirement without driving a real guarded scenario.
        "guard": [dict(cmd="guard", args=dict(project="Other", package="/Game/Other")),
                  dict(cmd="key", test="key", key="P", ticks=1),
                  dict(cmd="adapter", mode="read", name="none.here", args={}, bind="result")],
        "finish_series": [dict(cmd="finish_series")],
        "motion": [dict(cmd="motion", op="scan")],
        "observe": [mark], "if": changed, "else": changed, "end": changed,
        "track": [track], "shape": [track, dict(cmd="shape", query="shape", checks=[])],
        "shot": [dict(cmd="shot")],
        "await_event": [dict(cmd="await_event", kind="fx", name="x", timeout=.1)],
        "read": [dict(cmd="read", fields="camera")],
        "wait": [dict(cmd="wait", seconds=.05)],
        "stable": [track, dict(cmd="stable", seconds=.1, timeout=.5)],
        "mouse": [dict(cmd="mouse", **press)], "stroke": [dict(cmd="stroke", **press)],
        "key": [dict(cmd="key", **press)],
        "inputs": [dict(cmd="inputs", test="inputs", ticks=2, controls=[dict(key="E", start=0, ticks=2)])],
        "click": [dict(cmd="click", test="click", button="ReleaseProbe")],
        "do": [dict(cmd="do", test="action", action="none", ticks=1, value=[1])],
        "until": [dict(cmd="until", test="until", field="speed", cmp="<", threshold=1)],
        "traverse": [dict(cmd="traverse", test="traverse")],
    }


def finished(call, ident):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        result = call("collect", id=ident)
        if result["status"] != "running":
            return result
        time.sleep(.03)
    raise AssertionError(f"run {ident} did not finish")


def plan(call, target, steps, **options):
    ident = token()
    result = call("submit", id=ident, target=target, test="batch", timeout=3, delta="off", steps=steps, **options)
    return finished(call, ident) if result["status"] == "running" else result


def describe(call, kind, previous=None):
    state = check(call("describe"), "ok")
    assert state["subject"]["kind"] == kind, state["subject"]
    if previous:
        assert state["target"] != previous["target"], state
    character = kind == "character"
    assert ("grounded" in state) == character and ("pawn" in state) == (kind != "none"), state
    caps = state["capabilities"]
    assert (caps["movement"], caps["traverse"], caps["frame_capture"]) == (character, character, True), caps
    return state


def position(call):
    return check(call("read", fields="pos"), "ok")["pos"]


def drive(call, state):
    """Hold W for half a second. Return the distance moved and the highest speed read meanwhile."""
    start, fastest, ident = position(call), 0, token()
    check(call("submit", id=ident, target=state["target"], test="key", key="W", hold_s=.5, timeout=3), "running")
    while True:
        fastest = max(fastest, check(call("read", fields="speed"), "ok")["speed"])
        result = call("collect", id=ident)
        if result["status"] != "running":
            break
        time.sleep(.02)
    check(result, "delivered")
    assert result["viewport_down"] and result["viewport_up"], result
    moved = math.dist(start, position(call))
    print(f"W .5 s: moved {moved:.0f} cm, fastest read {fastest:.0f} cm/s")
    assert moved > 10 and fastest > 0, (moved, fastest)
    command(call, "until", "speed<1", "--timeout", "4s")


def without_floor_state(call, state):
    """A pawn has a position and a speed. It has no floor state, and nothing is pressed when one is asked for."""
    for field in ("grounded", "falling"):
        command(call, "read", "p1", field, expected="unsupported_field")
        command(call, "until", field + "=true", expected="unsupported_field")
    at = position(call)
    command(call, "plan", "key W --seconds .5; until grounded=true", expected="unsupported_field")
    command(call, "plan", "key W --seconds .5; read p1 falling", expected="unsupported_field")
    time.sleep(.2)
    assert math.dist(at, position(call)) < 1, (at, position(call))
    command(call, "jump", expected="requires_character")
    values = command(call, "observe", "--include", "pawn", expected="ok")["values"]["pawn"]
    assert set(values) == {"pos", "velocity"}, values


DOOR = "actor(StateDoor)"
ABILITY = "actor(StateAbility)"
# Sixteen paths of every kind, for coverage_cost_live, the cost of a tick that reads them all.
SIXTEEN = [f"{DOOR}:{name}" for name in (
    "bOpen", "Health", "Uses", "Phase", "Label", "Kind", "Item.Count", "Items[1].Count", "Items.num", "Link.Label",
    "Spin", "Turns")] + [f"{DOOR}/Hinge:RelativeLocation.X", "pawn#exists", f"{ABILITY}#attr:Health",
                         f"{ABILITY}#tag:PawnWireTest.Stunned"]


def state(call, *paths, expected="ok"):
    result = command(call, "state", *paths, expected=expected)
    assert len(result["values"]) == len(paths), result
    return result["values"]


def counts(call):
    """Key presses the door saw, and calls to its getters."""
    return tuple(map(int, call("fixture", command="coverage_state_counts")["status"].split()))


def program(call, steps, expected="completed", **options):
    extra = [word for key, value in options.items() for word in ("--" + key, str(value))]
    return command(call, "plan", steps, "--delta", "off", "--no-save", *extra, expected=expected)


def readable(call):
    values = state(call, *SIXTEEN[:12], f"{DOOR}/Hinge:RelativeLocation.X", "pawn#exists", "gi#exists", "gm#exists")
    got = [row["value"] for row in values]
    assert got[:12] == [False, 100, 0, "Closed", "Front door", "Wood", 3, 4, 2, "Front door", 7, 9], got
    assert isinstance(got[12], (int, float)) and got[13:] == [True, True, True], got
    assert all(row["value"] is True for row in state(call, "pc#exists", "ps#exists", "gs#exists")), values
    ability = state(call, f"{ABILITY}#attr:Health", f"{ABILITY}#attr:Mana", f"{ABILITY}#tag:PawnWireTest.Stunned",
                    f"{ABILITY}#tag:PawnWireTest.Rooted")
    assert ability[0]["value"] == 100 and isinstance(ability[1]["value"], (int, float)), ability
    assert [row["value"] for row in ability[2:]] == [True, False], ability
    handle = next(row["handle"] for row in command(call, "nearby", "--class", "PawnWireStateProbe", "--limit", "8",
                                                   expected="ok")["actors"] if row["name"] == "StateDoor")
    assert state(call, f"{handle}:Label")[0]["value"] == "Front door"
    print("state reads PASS: bool, float, int, enum, string, name, struct, array, reference, component, "
          "engine property, subjects, handle, attributes and tags")


def refused(call):
    """Each unreadable path names why. The reads that can answer still do."""
    cases = {
        f"{DOOR}:bOpne": "no_property", f"{DOOR}:AuthToken": "filtered_name",
        f"{DOOR}:AuthToken.Len": "filtered_name", f"{DOOR}:Item.AuthToken": "filtered_name",
        f"{DOOR}:Internal": "not_exposed", "actor(PawnWireStateProbe):bOpen": "ambiguous_actor",
        "actor(Nobody):bOpen": "ambiguous_actor", f"{DOOR}/Lock:bOpen": "no_component",
        f"{DOOR}:Items[7].Count": "out_of_bounds", f"{DOOR}:Items": "not_a_value",
        f"{DOOR}#attr:Health": "no_ability_component", f"{DOOR}#tag:PawnWireTest.Stunned": "no_tags",
        f"{ABILITY}#attr:Nope": "no_attribute", f"{ABILITY}#tag:PawnWireTest.Nope": "unknown_tag",
        "nobody:bOpen": "unknown_subject",
    }
    paths = list(cases)
    for start in range(0, len(paths), 15):
        group = [f"{DOOR}:Label", *paths[start:start+15]]
        result = command(call, "state", *group, expected=cases[group[1]])
        rows = result["values"]
        assert rows[0]["value"] == "Front door", rows
        for path, row in zip(group[1:], rows[1:]):
            assert row.get("unavailable") == cases[path] and "value" not in row, (path, row)
        by = dict(zip(group, rows))
        if f"{DOOR}:bOpne" in by:
            assert "bOpen" in by[f"{DOOR}:bOpne"]["similar"], by[f"{DOOR}:bOpne"]
            assert by["actor(PawnWireStateProbe):bOpen"]["count"] == 4, by
            assert by["actor(Nobody):bOpen"]["count"] == 0, by
            assert "Hinge" in by[f"{DOOR}/Lock:bOpen"]["components"], by
            assert "Health" in by.get(f"{ABILITY}#attr:Nope", {}).get("attributes", ["Health"]), by
    # A reference that is null now is not a wrong path.
    null = command(call, "state", f"{DOOR}:Link.Link.Label", expected="ok")["values"][0]
    assert null["unavailable"] == "null_reference", null
    print(f"{len(cases)} unreadable paths named, one null reference PASS")


def nothing_pressed(call):
    """A plan with a bad path fails before its first input."""
    before = counts(call)[0]
    for steps, reason in (
            (f"key K --seconds .1; expect {DOOR}:bOpne=true within=1", "no_property"),
            (f"key K --seconds .1; expect {DOOR}:AuthToken=x", "filtered_name"),
            (f"key K --seconds .1; bind a {DOOR}:Internal", "not_exposed"),
            (f"key K --seconds .1; sample {DOOR}:Health {DOOR}:Nope; wait .1; finish_series", "no_property"),
            (f"key K --seconds .1; do IA_Jump --until {DOOR}:Nope=1", "no_property"),
            (f"key K --seconds .1; expect {DOOR}:bOpen>1", "invalid_operator")):
        result = program(call, steps, expected=reason)
        assert not result.get("rows") and result["step"] == 2, result
    time.sleep(.8)
    assert counts(call)[0] == before and state(call, f"{DOOR}:bOpen")[0]["value"] is False, (before, counts(call))
    print("six bad paths refused before any key PASS")


def waits(call):
    opened = program(call, f"key K --seconds .1; expect {DOOR}:bOpen=true within=2")["rows"][1]
    assert (opened["value"], opened["before"]) == (True, False) and "already_true" not in opened, opened
    assert .4 <= opened["since_input_s"] <= .7 and opened["met_sim_s"] > 0, opened
    assert opened["path"] == f"{DOOR}:bOpen" and opened["class"] == "PawnWireStateProbe", opened
    print("door opens PASS since_input_s", opened["since_input_s"])
    again = program(call, f"key P --seconds .1; expect {DOOR}:bOpen=true within=1")["rows"][1]
    assert again["already_true"] is True and again["before"] is True, again
    print("already open is marked PASS")
    locked = program(call, "key K --seconds .1; expect actor(StateLocked):bOpen=true within=1",
                     expected="condition_failed")["rows"][1]
    assert (locked["value"], locked["before"], locked["check"]) == (False, False, "actor(StateLocked):bOpen=true"), locked
    print("never opening fails PASS")
    gone = program(call, "key J --seconds .1; expect actor(StateDoomed):bOpen=true within=3",
                   expected="state_unavailable")["rows"][1]
    assert gone["unavailable"] == "subject_gone" and gone["value"] is None, gone
    assert state(call, "actor(StateDoomed):bOpen", expected="ambiguous_actor")[0]["count"] == 0
    print("destroyed while waiting is unavailable PASS")
    removed = program(call, "key L --seconds .1; expect actor(StateVanish)#exists=false within=3")["rows"][1]
    assert (removed["value"], removed["before"]) == (False, True), removed
    print("removal passes #exists=false PASS")
    matched = command(call, "until", f"{DOOR}:Uses>=1", expected="matched")
    assert matched["value"] >= 1 and matched["already_true"] is True, matched
    command(call, "until", "actor(StateLocked):bOpen=true", "--timeout", ".3s", expected="timeout")
    held = command(call, "do", "IA_Jump", "--seconds", ".2", "--until", f"{DOOR}:Health<50")
    assert held["value"] < 50 and held["already_true"] is True, held
    command(call, "until", "grounded=true", "--timeout", "4s")
    rows = program(call, f"bind a {DOOR}:Health; state {DOOR}:Phase gs#exists; sample {DOOR}:Health {DOOR}:Uses; "
                         "wait .3; finish_series")["rows"]
    # Two presses of K so far, one to open and one at the locked door, at 60 health each.
    assert rows[0]["value"] == -20 and [v["value"] for v in rows[1]["values"]] == ["Open", True], rows
    series = rows[-1]
    assert series["count"] > 5, series
    print("until, do --until, bind, state and sample steps PASS")


def cased(call):
    """A case keeps a path's value for its checks, and expect decides PASS or FAIL."""
    # The door has been opened twice. A third opening is what this case waits for.
    steps = [f"bind start {DOOR}:Uses", "key K --seconds .1", f"expect {DOOR}:Uses>2 within=2",
             f"bind end {DOOR}:Uses"]
    with tempfile.TemporaryDirectory() as folder:
        for name, door, expected, verdict in (("opens", DOOR, "completed", "PASS"),
                                              ("locked", "actor(StateLocked)", "condition_failed", "FAIL")):
            case = Path(folder) / f"{name}.pw.json"
            program_steps = steps if door == DOOR else ["key K --seconds .1", f"expect {door}:bOpen=true within=1"]
            doc = dict(version=1, steps=program_steps,
                       checks=[["end", ">", "$start"]] if door == DOOR else [])
            case.write_text(json.dumps(doc), encoding="utf8")
            result = command(call, "case", str(case), "--output", str(Path(folder) / f"{name}.json"),
                             expected=expected)
            assert result["verdict"] == verdict, result
    print("case with path bind and expect: PASS and FAIL verdicts PASS")


def listed(call):
    found = command(call, "inspect", DOOR, "--match", "open", expected="ok")
    assert any(row["path"] == f"{DOOR}:bOpen" and row["value"] is True for row in found["rows"]), found
    wide = command(call, "inspect", DOOR, "--match", "e", expected="ok")
    paths = [row["path"] for row in wide["rows"]]
    assert paths and len(paths) <= 40 and not any("Auth" in p or "Internal" in p for p in paths), wide
    # Every listed path can be pasted back into state.
    for start in range(0, len(paths), 16):
        assert all("value" in row for row in state(call, *paths[start:start+16])), paths
    assert "AuthToken" not in json.dumps(command(call, "inspect", DOOR, expected="ok"))
    command(call, "inspect", DOOR, "--match", "auth", expected="filtered_name")
    part = command(call, "inspect", f"{DOOR}/Hinge", "--match", "Location", expected="ok")
    assert any(row["path"].startswith(f"{DOOR}/Hinge:RelativeLocation") for row in part["rows"]), part
    print(f"inspect --match: {len(paths)} pasteable paths, no filtered name PASS")


def values(found):
    """An inspect near reply as {(owner, path without the handle): value}."""
    return {("pawn" if actor["handle"] == "pawn" else actor["name"], row["path"][len(actor["handle"]):]): row["value"]
            for actor in found["actors"] for row in actor["rows"]}


def near(call):
    """inspect near: the actors with a match, how far it looked and nothing it may not read."""
    fixture(call, "compare_ammo")      # Once: the names are taken after that.
    earlier = next(row["handle"] for row in command(call, "nearby", "--class", "PawnWireStateProbe", "--limit", "8",
                                                    expected="ok")["actors"] if row["name"] == "StateDoor")
    ammo = {("pawn", "/Weapon:AmmoInClip"): 12, ("pawn", "/Weapon:AmmoReserve"): 48,
            ("SupplyCrate", ":AmmoCount"): 24, ("WeaponRack", ":AmmoCount"): 5,
            ("WeaponRack", "/Magazine:AmmoInClip"): 7, ("WeaponRack", "/Magazine:AmmoReserve"): 90}
    found = command(call, "inspect", "near", "--match", "ammo", expected="ok")
    assert values(found) == ammo and not found["truncated"] and found["searched"] == found["in_range"], found
    crates = command(call, "inspect", "near", "--match", "ammo", "--class", "PawnWireCrateProbe", expected="ok")
    assert values(crates) == {k: v for k, v in ammo.items() if k[0] != "pawn"}, crates
    close = command(call, "inspect", "near", "--match", "ammo", "--cm", "370", expected="ok")
    assert values(close) == {k: v for k, v in ammo.items() if k[0] != "WeaponRack"}, close
    # Every listed path reads the same value from state.
    paths = {row["path"]: row["value"] for actor in found["actors"] for row in actor["rows"]}
    assert [row["value"] for row in state(call, *paths)] == list(paths.values()), paths
    command(call, "inspect", "near", "--match", "auth", expected="filtered_name")
    nothing = command(call, "inspect", "near", "--match", "Zyzzyva", expected="ok")
    assert nothing["actors"] == [] and not nothing["truncated"], nothing
    assert nothing["searched"] == nothing["in_range"] > 0, nothing
    assert state(call, f"{earlier}:Label")[0]["value"] == "Front door"
    # A name with a getter is read without running it. game_state checks the counter.
    spin = command(call, "inspect", "near", "--match", "Spin", "--class", "PawnWireStateProbe", expected="ok")
    assert ("StateDoor", ":Spin") in values(spin), spin
    for words, both in (((), False), (("--all",), True)):
        door = command(call, "inspect", DOOR, "--match", "h", *words, expected="ok")
        listed_paths = [row["path"] for row in door["rows"]]
        assert f"{DOOR}:Health" in listed_paths and (f"{DOOR}:Phase" in listed_paths) == both, door
        assert bool(door.get("other_matches")) != both, door
    wide = command(call, "inspect", "near", "--match", "e", "--cm", "100000", expected="ok")
    assert wide["truncated"] and sum(len(a["rows"]) + len(a.get("references", [])) for a in wide["actors"]) == 40, wide
    assert max(len(a["rows"]) + len(a.get("references", [])) for a in wide["actors"]) <= 12, wide
    assert len(wide["actors"]) >= 4, wide
    for label, reply in (("10 m", found), ("1 km, many matches", wide)):
        print(f"inspect near {label}: {reply['searched']} of {reply['in_range']} actors, {reply['search_ms']} ms")
        assert reply["search_ms"] < 50, reply
    # An actor with 120 mesh components is searched to its last one, alone and among the others.
    fixture(call, "compare_large")
    large = command(call, "inspect", "near", "--match", "ammo", expected="ok")
    assert values(large)[("Warehouse", "/LastShelf:AmmoInClip")] == 77, large
    assert not large["truncated"] and "partly_searched" not in large, large
    alone = command(call, "inspect", "actor(Warehouse)", "--match", "ammo", expected="ok")
    assert any(row["path"].endswith("/LastShelf:AmmoInClip") for row in alone["rows"]) and not alone["truncated"], alone
    assert large["search_ms"] < 50, large
    print(f"inspect near with a 122-component actor: complete, {large['search_ms']} ms PASS")
    print("inspect near: six ammo values, class and range, pasteable paths, filtered name, word matches PASS")


def recompiled(call):
    """A Blueprint compiled in the middle of a plan keeps its class object and destroys its properties."""
    fixture(call, "coverage_swap")
    path = f"{DOOR}:Other.Charge"
    result = command(call, "plan", f"sample {path}; wait 3; finish_series", "--delta", "off", "--no-save",
                     expected="completed")
    assert call("fixture", command="coverage_swap_done")["status"] == "ok"
    series, values = result["rows"][-1], []
    while len(values) < series["count"]:
        page = check(call("series_page", id=result["id"], cursor=len(values)), "ok")
        values += [row["fields"][path] for row in page["samples"]]
    # The compile lands about a third of the way in. Every sample before and after it reads the value.
    assert len(values) > 30 and set(values) == {7}, (len(values), sorted(set(values)))
    assert state(call, path)[0]["value"] == 7
    print(f"Blueprint compiled during a plan PASS ({len(values)} samples, all 7)")


def game_state(call):
    fixture(call, "coverage_state")
    command(call, "until", "speed<1", "--timeout", "4s")
    readable(call)
    refused(call)
    nothing_pressed(call)
    waits(call)
    listed(call)
    near(call)
    cased(call)
    recompiled(call)
    presses, getters = counts(call)
    assert getters == 0, getters
    print(f"no getter ran in any read PASS ({presses} door presses)")


def pawns(call):
    first = describe(call, "character")
    fixture(call, "coverage_pawn")
    custom = describe(call, "pawn", first)
    assert "CoveragePawn" in custom["subject"]["class"], custom["subject"]
    command(call, "until", "speed<1", "--timeout", "4s")
    drive(call, custom)
    changes = command(call, "plan", "key W --seconds .3", expected="completed")["rows"][0]["delta"]
    assert any(d.startswith("move_cm ") for d in changes) and "airborne" not in changes, changes
    command(call, "until", "speed<1", "--timeout", "4s")
    without_floor_state(call, custom)
    character_only(call, custom)
    nearby = command(call, "nearby", expected="ok")
    assert nearby["actors"] and "origin" not in nearby, nearby
    print("custom APawn PASS", custom["subject"])

    fixture(call, "coverage_pawn")
    twin = describe(call, "pawn", custom)
    assert twin["subject"] == custom["subject"] and twin["target"] != custom["target"]
    command(call, "until", "speed<1", "--timeout", "4s")
    fixture(call, "coverage_stiff")
    stiff = describe(call, "pawn", twin)
    assert stiff["subject"]["class"] == "Character", stiff["subject"]
    command(call, "key", "W", "--seconds", ".2", expected="delivered")
    without_floor_state(call, stiff)
    print("ACharacter without CharacterMovement PASS", stiff["subject"])

    fixture(call, "coverage_physics")
    physics = describe(call, "pawn", stiff)
    assert "PhysicsPawn" in physics["subject"]["class"], physics["subject"]
    command(call, "until", "speed<1", "--timeout", "4s")
    drive(call, physics)
    print("physics pawn PASS", physics["subject"])
    return physics


def destroyed(call, state):
    ident = token()
    check(call("submit", id=ident, target=state["target"], test="batch", timeout=8, delta="off",
               steps=[dict(cmd="key", test="key", key="W", hold_s=5, timeout=7)]), "running")
    time.sleep(.3)
    assert check(call("read", fields="speed"), "ok")["speed"] > 0
    fixture(call, "destroy")
    result = check(finished(call, ident), "target_changed")
    assert result["subject"] == {"kind": "none"}, result
    row = result["rows"][0]
    assert row["subject"] == {"kind": "none"} and row["viewport_up"] and row["press_tick"] <= row["release_tick"], row
    print("destroyed during a held key PASS", result["subject"])


def menu(call, previous):
    """No pawn at all, as in a main menu."""
    state = describe(call, "none", previous)
    # W was released: a key that was still down would answer key_busy.
    command(call, "key", "W", "--seconds", ".1", expected="delivered")
    command(call, "key", "P", expected="delivered")
    command(call, "do", "IA_Jump", "--tap", expected="completed")
    nearby = command(call, "nearby", expected="ok")
    assert nearby["actors"] and nearby["origin"] == "camera", nearby
    ammo = command(call, "inspect", "near", "--match", "ammo", "--cm", "100000", expected="ok")
    assert ammo["origin"] == "camera" and ("SupplyCrate", ":AmmoCount") in values(ammo), ammo
    assert all(actor["handle"] != "pawn" for actor in ammo["actors"]), ammo
    found = command(call, "find", "--class", "StaticMeshComponent", expected="ok")
    assert found["meshes"] and found["origin"] == "camera", found
    command(call, "read", "hud", expected="ok")
    command(call, "read", expected="requires_pawn")
    command(call, "read", "p1", "camera,events", expected="ok")
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "menu.png"
        command(call, "shot", "--width", "320", "--output", str(path), expected="ok")
        assert path.read_bytes().startswith(b"\x89PNG")
        ran = command(call, "plan", "key P; wait .1; shot menu --width 320", expected="completed")
        assert ran["delta_unavailable"] == "requires_pawn", ran
        Path(ran["rows"][-1]["path"]).unlink(missing_ok=True)
    fixture(call, "buttons")
    for _ in range(50):
        time.sleep(.1)
        buttons = check(call("read", query="ui"), "ok").get("buttons", [])
        if len(buttons) >= 2:
            break
    command(call, "click", buttons[-2]["button"], expected="delivered")
    assert call("fixture", command="clicked")["status"] == "1"
    print("no pawn: describe, keys, do, nearby, find, hud, shot, plan, ui, click PASS")
    return check(call("describe"), "ok")


def character_only(call, state):
    """No Character. Every command outside the table refuses, and none of the table's asks for a Character."""
    queries, steps, tests, player = known()
    target, shapes = state["target"], plans()
    assert steps <= set(shapes), f"give these plan steps a shape: {steps - set(shapes)}"
    wrong = []

    def expect(kind, name, result, listed):
        status = result["status"]
        if (status == "requires_character") == listed:
            wrong.append((kind, name, status))

    for name in sorted(queries):
        expect("query", name, call("read", query=name, target=target), name in player)
    for name in sorted(tests):
        expect("test", name, call("submit", id=token(), target=target, test=name), name in player)
    for name in sorted(steps):
        # These shapes need a step that is itself Character only.
        listed = name in player
        options = dict(art=True) if name == "await_event" else {}
        expect("step", name, plan(call, target, shapes[name], **options), listed)
    for name, value in dict(surface="player", art=True, art_owner="t0", art_fx="x", pose="hand_r",
                            attachment="x", pose_space="x", probe=True, watch="w1").items():
        expect("option", name, plan(call, target, shapes["wait"], **{name: value}), False)
    expect("request", "teleport", call("teleport", target=target, project=state["project"], map=state["map"],
                                       pos=[0, 0, 0]), False)
    assert not wrong, wrong
    check(call("describe"), "ok")
    print(f"{state['subject']['kind']}: {len(queries)} queries, {len(tests)} tests, {len(steps)} plan steps, "
          f"9 options and teleport answered as the table says ({len(player)} listed)")


def without_pawn(call, state):
    """Every way of asking for a movement value names what is missing."""
    target = state["target"]
    check(plan(call, target, plans()["inputs"]), "requires_pawn")
    for field in ("grounded", "falling"):
        check(call("read", fields=field), "requires_character")
        check(plan(call, target, [dict(cmd="read", fields=field)]), "requires_character")
    for field in MOTION:
        check(call("read", fields=field), "requires_pawn")
        check(plan(call, target, [dict(cmd="read", fields=field)]), "requires_pawn")
    check(plan(call, target, [dict(cmd="read")]), "requires_pawn")
    check(plan(call, target, [dict(cmd="observe", include="camera,pawn")]), "requires_pawn")
    check(call("read", query="observe", include="pawn", target=target), "requires_pawn")
    print("no pawn: movement values refuse PASS")


def possession_clip(call, key):
    wait(call)
    root = Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Clips"
    rec(call, "share")
    try:
        clip = clips.Clip(root, key)
        assert clip.info["schema"] == 4 and clip.pawns and not clip.info["drops"], clip.info
        bodies = {}
        for _, row in clip.rows(pw.parse(["clip", "read", key, "--tracks", "motion"])):
            if row["event"] not in ("sample", "unpossessed"):
                continue
            generation = row["possession"]
            kind = row["body_kind"]
            assert bodies.setdefault(generation, kind) == kind
            if kind == "none":
                assert row["event"] == "unpossessed"
            else:
                assert ("grounded" in row) == (kind == "character")
        print("Recorded generations", bodies)
        assert list(bodies.values()) == ["character", "pawn", "pawn", "pawn", "pawn", "none"], bodies
        assert list(bodies) == sorted(bodies)
    finally:
        rec(call, "withdraw")


def verify(pid):
    with session(pid) as call:
        state = check(call("describe"), "ok")
        assert state["benchmark_remaining_s"] > 60
        try:
            game_state(call)
            key = rec(call, "record")["id"] if state["recorder"] else None
            try:
                physics = pawns(call)
                destroyed(call, physics)
                nothing = menu(call, physics)
            finally:
                if key:
                    assert rec(call, "record")["id"] == key
            if key:
                possession_clip(call, key)
            character_only(call, nothing)
            without_pawn(call, nothing)
        finally:
            check(call("finish_benchmark", expected_world=check(call("describe"), "ok")["world"]), "ok")


if __name__ == "__main__":
    verify(int(sys.argv[1]))
