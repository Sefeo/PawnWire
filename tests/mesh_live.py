# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""A mesh that appears during a plan, and motion followed by the centre of a mesh's bounds.

py -3 -m tests.warm --map Variant_Combat/Lvl_Combat mesh_live

The level spawns an enemy when the player walks into its activation volume. That happens inside a plan step here,
because a plan reports only what changed between the start and the end of a step. The mover for the bounds is the
gesture fixture: one edge of its mesh moves while its actor and its component stand still.
"""
import math
import re
import sys

from tests.live import check, command, session

NEW = re.compile(r"component_new (\S+) CharacterMesh0 .*owner=BP_CombatEnemy_C_\d+\(first_seen\)")


def tracked(call, mesh, point):
    """The path, and each sample's distance from the component, over one second of the moving edge."""
    result = command(call, "plan", f"motion arm r --mesh {mesh} --point {point}; key N; wait 1; "
                                   "motion report @r; key N", expected="completed")
    page = check(call("motion_show", id=result["id"]), "ok")
    rows = page["samples"]
    while "next" in page:
        page = check(call("motion_show", id=result["id"], cursor=page["next"]), "ok")
        rows += page["samples"]
    report = next(row for row in result["rows"] if "tracks" in row)
    assert not report["drops"] and len(rows) > 20, report
    return report["tracks"][0]["path_cm"], [math.dist(row["pos"], row["root"]) for row in rows]


def bounds(call):
    command(call, "plan", "setup call test.gesture_fixture; wait .2", expected="completed")
    mesh = command(call, "find", "--name", "WireGesturePanel", expected="ok")["meshes"][0]["handle"]
    # The fixture raises one edge from 0 to 1.9 cm and starts again, so the centre of the bounds rises half as far.
    path, away = tracked(call, mesh, "bounds")
    print(f"bounds: path {path:.2f} cm, centre {min(away):.2f} to {max(away):.2f} cm from the component")
    assert min(away) < .06 and .85 < max(away) < 1.0 and path > 1.5, (path, min(away), max(away))
    still, zero = tracked(call, mesh, "root")
    print(f"root: path {still:.2f} cm")
    assert still < .001 and max(zero) < .001, (still, max(zero))


def appears(call):
    volume = command(call, "nearby", "--class", "ActivationVolume", "--cm", "100000", expected="ok")["actors"][0]
    rows = command(call, "inspect", volume["handle"], "--match", "RelativeLocation", expected="ok")["rows"]
    x, y, z = (next(r["value"] for r in rows if r["path"].endswith("RelativeLocation." + axis)) for axis in "XYZ")
    # Its box reaches 300 cm, and the capsule 42 cm. New meshes are listed within 25 m of the player, so walk in from
    # the side of the spawner.
    result = command(call, "plan", f"setup place x={x + 380} y={y} z={z + 100} floor=true; setup face yaw=180 pitch=0; "
                                   "wait .3; do IA_Move --value=0,1 --seconds .6; wait .3", "--delta", "full",
                     expected="completed")
    before, walked, after = (row["delta"] for row in result["rows"] if row["cmd"] in ("wait", "do"))
    found = [match[1] for match in map(NEW.search, walked) if match]
    assert len(found) == 1, walked
    assert not any("component_new" in line for line in before + after), (before, after)
    print("appeared while walking in:", next(line for line in walked if found[0] in line))
    owner = command(call, "inspect", found[0], "--match", "Current HP", expected="ok")
    assert "CombatEnemy" in owner["class"], owner


def verify(pid):
    with session(pid) as call:
        state = check(call("describe"), "ok")
        assert state["benchmark_remaining_s"] > 20 and "Lvl_Combat" in state["map"], state["map"]
        try:
            bounds(call)
            appears(call)
        finally:
            check(call("finish_benchmark", expected_world=check(call("describe"), "ok")["world"]), "ok")


if __name__ == "__main__":
    verify(int(sys.argv[1]))
