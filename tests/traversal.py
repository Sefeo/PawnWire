# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Two fresh PIE worlds. All host-specific bindings belong here."""
import math
import sys
import time

from tests.live import check, command, idle, session, token
from tests.pie import fixture, wait_for_world
from tests.record import rec


def batch_checks(call, state):
    held = dict(cmd="key", test="key", key="J", ticks=200)
    params = dict(test="batch", target=state["target"], steps=[held, dict(cmd="wait", seconds=.1)], timeout=6)
    def start(**options):
        request = dict(params, id=token())
        request.update(options)
        check(call("submit", **request), "running")
        time.sleep(.12)
        return request

    check(call("submit", **dict(params, id=token(), target="old")), "stale_target")
    check(call("submit", **dict(params, id=token(), steps=[held, dict(cmd="unsupported")])), "invalid_batch")
    check(call("submit", **dict(params, id=token(), steps=[held, dict(cmd="key", test="key", key="AnyKey")])), "unsupported_key")
    first = start()
    check(call("submit", **first), "running")
    check(call("submit", **dict(first, timeout=5)), "id_conflict")
    result = check(call("control", id=first["id"], command="cancel"), "cancelled")
    assert result["rows"][0]["viewport_up"], result
    assert call("submit", **first) == result
    second = start(timeout=.25)
    result = check(call("collect", id=second["id"], block=True), "plan_timeout")
    assert result["rows"][0]["viewport_up"], result
    third = start()
    fixture(call, "pause")
    try:
        result = check(call("collect", id=third["id"], block=True), "paused")
        assert result["rows"][0]["viewport_up"], result
    finally:
        fixture(call, "resume")
    result = command(call, "plan", "await mesh CharacterMesh0; await stable; shape; read p1 pos",
                     "--profile", expected="completed")
    assert result["client"]["requests"] == 3 and not result["client"]["polls"], result
    watch = result["rows"][0]["watch"]
    # CharacterMesh0 has only engine bounds. An indexed width failure is covered by lab_live:topology.
    command(call, "plan", "shape --check width<0; key J", "--watch", watch, expected="unavailable_measure")
    command(call, "plan", "await mesh NonexistentMeshXYZ --timeout .15", expected="mesh_unavailable")
    fourth = start(watch=watch)
    fixture(call, "hide_player")
    try:
        result = check(call("collect", id=fourth["id"], block=True), "mesh_hidden")
        assert result["rows"][0]["viewport_up"], result
    finally:
        fixture(call, "show_player")
    print("batch checks PASS")


def exercise(call, state, prior):
    assert state["project"] == "WireTest"
    check(call("teleport", target=state["target"], pos=[0, 0, 0]), "setup_disabled")
    assert state["capabilities"]["find"]
    found = command(call, "find", "--class", "StaticMesh", "--limit", "3", expected="ok")
    distances = [row["cm"] for row in found["meshes"]]
    assert distances == sorted(distances) and len(distances) == 3 and found["truncated"]
    check(call("read", query="find", find={"name": "M", "limit": 33}), "invalid_search")
    check(call("read", query="find", find={"find": {"name": "M"}}), "invalid_search")
    command(call, "tp", "--stand", "@(find --class StaticMesh --nearest)", expected="setup_disabled")
    command(call, "track", "--mesh", "@(find --class StaticMesh --limit 1)", expected="ambiguous_mesh")
    command(call, "track", "--mesh", "@(find --tag NonexistentPawnWireTestTag)", expected="mesh_unavailable")
    command(call, "track", "--mesh", found["meshes"][0]["handle"], expected="ok")
    if not state["drive"]:
        for args in (["plan", "key J"], ["key", "J"], ["traverse", "deadbeef"], ["click", "u_invalid"]):
            command(call, *args, expected="read_only")
        return None
    nested = command(call, "plan", 'track --mesh "@(find --name CharacterMesh0)"; shape',
                     "--profile", expected="completed")
    assert nested["client"]["requests"] == 3 and nested["rows"][0]["watch"] == nested["rows"][1]["watch"]
    batch_checks(call, state)
    watch = command(call, "track", "CharacterMesh0", expected="ok")["watch"]
    command(call, "shape", watch, expected="ok")
    check(call("submit", id=token(), test="key", target=state["target"], key="J",
               watch="stale"), "stale_watch")
    guarded = token()
    check(call("submit", id=guarded, test="key", target=state["target"], key="J",
               ticks=200, watch=watch), "running")
    time.sleep(.1)
    fixture(call, "hide_player")
    try:
        result = check(call("collect", id=guarded), "mesh_hidden")
        assert result["viewport_down"] and result["viewport_up"], result
    finally:
        fixture(call, "show_player")
    command(call, "shape", watch, expected="mesh_hidden")
    print("watch loss and held-key release PASS")
    rec(call, "full")
    rec(call, "keys")
    base = command(call, "read", "p1", "grounded", expected="ok")
    delta = command(call, "read", "p1", "grounded", "--since", base["cursor"], expected="ok")
    assert "grounded" not in delta and not delta.get("resync"), delta
    if prior:
        command(call, "object", prior, expected="stale_actor")
    # Nothing is painted without rendering, so there is no menu to read or press. menus_live covers both.
    command(call, "ui", expected="ui_unavailable")
    command(call, "click", "u_invalid", expected="ui_unavailable")
    command(call, "traverse", "deadbeef00001111", expected="stale_actor")
    command(call, "key", "AnyKey", expected="unsupported_key")
    for key in ("J", "SpaceBar"):
        r = command(call, "key", key, "--ticks", "2", expected="delivered")
        assert r["viewport_down"] and r["viewport_up"], r
        if key == "SpaceBar":
            command(call, "until", "grounded=false", "--timeout", "1")
            command(call, "until", "grounded=true")
    idle(call)
    kind = "PlayerStart"
    rows = command(call, "nearby", "--class", kind, expected="ok")["actors"]
    rows = [r for r in rows if r["class"] == kind]
    assert len(rows) == 1, rows
    handle = rows[0]["handle"]
    obj = command(call, "object", handle, expected="ok")
    assert obj["object"] == rows[0]["name"]
    if prior:
        command(call, "do", "IA_Move", "--value=0,1", "--ticks", "10", expected="completed")
    idle(call)
    # Keep the launch in the open lane of the template when starting beside the ramp.
    turn = 4 if prior else 14
    command(call, "do", "IA_MouseLook", "--value=1,0", "--ticks", str(turn), expected="completed")
    print("start", call("read", fields="pos,camera"))
    args = "--jump IA_Jump --range 140 --key SpaceBar --ticks 2"
    if prior:
        args += " --nav"
    r = command(call, "traverse", handle, *args.split(), expected="delivered")
    print("sequence", r)
    if prior:
        print("path", r.get("path"), r.get("corners"))
        assert r["path"] in ("navmesh", "direct_no_navdata")
    print("metrics", {k: r[k] for k in ("step_mean_us", "step_max_us", "rise_cm", "error_deg", "distance_cm")},
          "launch_s", round(r["air_sim_s"] - r["jump_sim_s"], 3),
          "flight_s", round(r["land_sim_s"] - r["air_sim_s"], 3),
          "effect_cm", r.get("shift_cm"))
    assert r["jump_tick"] <= r["air_tick"] < r["land_tick"] < r["aim_tick"] <= r["press_tick"]
    assert r["error_deg"] <= 2 and r["viewport_down"] and r["viewport_up"] and r["rise_cm"] > 0
    command(call, "until", "grounded=false", "--timeout", "1")
    command(call, "until", "grounded=true")
    blocked = command(call, "traverse", handle, "--offset", "0",
                      "--key", "J", "--require-hit", expected="visibility_miss")
    assert not blocked["visibility_target"] and "press_tick" not in blocked, blocked
    run = token()
    check(call("submit", id=run, test="key", target=state["target"], key="J", ticks=180), "running")
    time.sleep(.1)
    assert check(call("control", id=run, command="cancel"), "cancelled")["viewport_up"]
    return handle


def verify(pid):
    previous = prior = error = None
    for _ in range(2):
        state = wait_for_world(pid, previous)
        if state["drive"] and not error:
            dropped = token()
            with session(pid) as call:
                check(call("submit", id=dropped, test="batch", target=state["target"], timeout=5,
                           steps=[dict(cmd="key", test="key", key="J", ticks=200)]), "running")
                time.sleep(.12)
        with session(pid) as call:
            ended = False
            try:
                if not error:
                    if state["drive"]:
                        result = check(call("collect", id=dropped), "disconnected")
                        assert result["rows"][0]["viewport_up"], result
                        if previous:
                            check(call("submit", id=token(), test="batch", target=previous["target"],
                                       steps=[dict(cmd="wait", seconds=.1)], timeout=2), "stale_target")
                    spawn = call("read", fields="pos,camera")
                    print("spawn", spawn["pos"], spawn["look"])
                    if state["drive"]:
                        if not previous:
                            first_spawn = spawn
                            fixture(call, "alternate_start")
                        else:
                            assert math.dist(spawn["pos"][:2], first_spawn["pos"][:2]) > 80, spawn
                    prior = exercise(call, state, prior)
                    if state["drive"]:
                        travel = token()
                        check(call("submit", id=travel, test="batch", target=state["target"], timeout=8,
                                   steps=[dict(cmd="key", test="key", key="J", ticks=300)]), "running")
                        time.sleep(.12)
                        fixture(call, "done")
                        ended = True
                        result = call("collect", id=travel, block=True)
                        assert result["status"] in ("world_ended", "target_changed"), result
                        assert result["rows"][0]["viewport_up"], result
                        print("batch teardown PASS")
            except Exception as exc:
                error = exc
                print("FAILED", repr(exc))
            finally:
                if not ended:
                    fixture(call, "done")
        previous = state
    if error:
        raise error
    print("Traversal PASS")


if __name__ == "__main__":
    verify(int(sys.argv[1]))
