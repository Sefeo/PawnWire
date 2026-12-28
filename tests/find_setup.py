# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Separate debug-only PIE checks. No setup-assisted traversal assertions."""
import math
import sys
import time

from tests.live import check, command, session
from tests.pie import fixture, wait_for_world


def exercise(call, state, old_handle):
    assert state["capabilities"]["setup"] and not state.get("modified")
    assert state["project"] == "WireTest"
    if old_handle:
        command(call, "tp", "--stand", old_handle, expected="stale_mesh")
    selector = ["--name", "Cube"]
    hits = command(call, "find", *selector, expected="ok")
    assert not hits["incomplete"] and hits["matches"] > 5 and len(hits["meshes"]) == 5
    first = hits["meshes"][0]
    assert first["cm"] < hits["meshes"][1]["cm"]
    assert command(call, "find", "--physmat", "Default", "--limit", "1", expected="ok")["meshes"]
    command(call, "tp", "--stand", "@(find --name MissingPawnWireMesh)", expected="mesh_unavailable")
    command(call, "tp", "--stand", "@(find --class StaticMesh --limit 1)", expected="ambiguous_mesh")
    command(call, "tp", "--stand", "@(find --name CharacterMesh0)", expected="no_stand_point")
    # The sky dome extends far beyond any floor.
    command(call, "tp", "--stand", "@(find --name SM_SkySphere)", expected="no_stand_point")
    # The character mesh and surrounding sky/terrain bounds contain the
    # player origin even in worlds without instanced foliage.
    boxes = command(call, "find", "--class", "Mesh", "--limit", "2", expected="ok")["meshes"]
    assert [x["cm"] for x in boxes] == [0, 0], boxes
    command(call, "tp", "--stand", "@(find --class Mesh --nearest --limit 1)", expected="ambiguous_mesh")
    assert not call("describe").get("modified")
    calls = []

    def counted(op, **kw):
        calls.append(op)
        return call(op, **kw)

    nested = "@(find " + " ".join(selector) + " --nearest)"
    result = command(counted, "tp", "--stand", nested, "--offset", "100", expected="ok")
    assert calls == ["describe", "teleport"]
    assert result["selected"]["handle"] == first["handle"]
    assert math.dist(result["requested"], result["actual"]) < .1
    assert result["modified"] and result["setup"] == "teleport"
    check(call("read", target=state["target"]), "stale_target")
    assert result["identity_verified"]
    command(call, "track", "--mesh", first["handle"], expected="ok")
    time.sleep(.6)
    read = check(call("read", fields="pos,grounded,camera"), "ok")
    assert read["grounded"] and read["setup"] == "teleport", read
    clearance = max(abs(read["pos"][i] - first["center"][i]) - first["extent"][i] for i in (0, 1))
    assert clearance >= 100, clearance
    assert math.dist(read["look"], result["requested_look"]) < .05, read
    assert sum((result["aim"][i] - read["eye"][i]) * read["look"][i] for i in range(3)) > 0
    for mode in ([], ["--client"]):
        plan = command(call, "plan", "read p1 grounded", *mode, expected="completed")
        assert plan["setup"] == "teleport" and plan["modified"]
    print(state["project"], hits["matches"], "matches", first["cm"], "cm, clearance", round(clearance), "cm")
    handle = command(call, "find", *selector, expected="ok")["meshes"][0]["handle"]
    moved = command(call, "tp", "--stand", handle, "--offset", "150", "--no-face", expected="ok")
    assert moved["selected"]["handle"] == handle and "requested_look" not in moved
    assert math.dist(moved["actual"], result["actual"]) >= 49
    return command(call, "find", *selector, expected="ok")["meshes"][0]["handle"]


def verify(pid):
    previous = old_handle = error = None
    for _ in range(2):
        state = wait_for_world(pid, previous)
        with session(pid) as call:
            try:
                if not error:
                    old_handle = exercise(call, state, old_handle)
            except Exception as exc:
                error = exc
            finally:
                fixture(call, "done")
        previous = state
    if error:
        raise error
    print("Find setup PASS")


if __name__ == "__main__":
    verify(int(sys.argv[1]))
