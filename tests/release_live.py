# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Release checks in ThirdPerson with WireExample. Run with tests.warm release_live."""
import json
from pathlib import Path
import time
import traceback

from cli import pw
from tests.aim_live import away, measured, said
from tests.live import check, command, session, token
from tests.pie import fixture, wait_for_world


def input_checks(pid, call):
    state = call("describe")
    _, text = said(pid, call, "describe", expected="ok")
    assert "board.preview" in text, text
    _, text = said(pid, call, "nearby", "--cm", "100001", expected="invalid_search")
    assert "1 to 100000" in text, text
    try:
        command(call, "stroke", "0,0,8")
    except pw.WireError as error:
        assert "does not move" in str(error), error
    else:
        raise AssertionError("accepted a stationary stroke")
    check(call("submit", id=token(), test="key", target=state["target"], key="J",
               ticks=1, modifiers=["NoSuchModifier"]), "invalid_modifiers")
    command(call, "plan", "key Shift+Three; stroke 12,0,6 --total", expected="completed")


def pictures(pid, call):
    fixture(call, "aim_fixture")
    away(call)
    at = call("fixture", command="aim_measure")["status"].split()[-3:]
    said(pid, call, "aim", "--at", ",".join(at))
    assert measured(call)[0] <= .35
    program = "; ".join(["shot --width 320", "mouse 20 0"] * 4 + ["shot --width 320"])
    result, text = said(pid, call, "plan", program, "--open", "--no-save")
    print(text)
    assert "pictures=5" in text and Path(result["sheet"]).is_file()
    assert json.loads(next(line[6:] for line in text.splitlines() if line.startswith("sheet="))) == result["sheet"]
    again, summary = said(pid, call, "collect", result["id"])
    assert again["id"] == result["id"] and "pictures=5" in summary, summary


def optional(pid, call):
    fixture(call, "aim_fixture")
    fixture(call, "aim_wall")
    found = command(call, "find", "--name", "WireAimWall", expected="ok")["meshes"]
    mesh, = found
    handle = mesh["handle"]
    command(call, "plan", f"track --mesh {handle}; shape", expected="completed")
    fixture(call, "aim_wall_off")
    program = (f"track --mesh {handle} --optional; shape {handle} --optional; "
               "await montage NoSuchMontage --optional; read p1 pos")
    result, text = said(pid, call, "plan", program, "--no-save")
    print(text)
    assert "gone" in text and result["rows"][-1]["cmd"] == "read", text


def walking(pid, call):
    x, y, z = call("read", fields="pos")["pos"]
    result, text = said(pid, call, "plan", f"walk {x+250},{y},{z} --nav")
    print(text)
    row = result["rows"][0]
    assert row["path"] in ("navmesh", "direct_no_navdata") and row["distance_cm"] <= 100, row
    fixture(call, "aim_fixture")
    fixture(call, "aim_wall")
    # A solid wall squarely across the player's path.
    wall = command(call, "find", "--name", "WireAimWall", expected="ok")["meshes"][0]
    at = ",".join(map(str, wall["center"]))
    _, text = said(pid, call, "plan", f"walk {at} --range 5; key J", expected="no_progress")
    print(text)


def sight(pid, call):
    fixture(call, "aim_fixture")
    away(call)
    def shot():
        result, text = said(pid, call, "plan", "track WireAimTarget; shot --width 320", "--no-save")
        view = result["rows"][-1]["target_view"]
        print(text, flush=True)
        assert view in text, text
        return view

    assert shot() == "off_screen"
    said(pid, call, "aim", "WireAimTarget")
    # The default over-the-shoulder camera puts the pawn across the centre ray.
    assert shot().startswith("blocked_by=BP_ThirdPersonCharacter")
    command(call, "mouse", "120", "0", expected="delivered")
    view = shot()
    assert view == "in_view", view
    fixture(call, "aim_foliage")
    view = shot()
    assert view.startswith("unverified_behind=") and "WireAimWall" in view, view
    fixture(call, "aim_wall_off")
    for _ in range(40):
        command(call, "plan", "mouse 12 0", expected="completed")
        view = shot()
        if view != "in_view":
            break
    assert view == "cut_off", view


def wait_limit(pid, call):
    start = time.monotonic()
    result, text = said(pid, call, "plan", "adapter wait board.order --optional; read p1 pos",
                        "--timeout", "15", "--no-save")
    elapsed = time.monotonic() - start
    print(elapsed, text)
    assert 9.9 <= elapsed < 15 and result["rows"][-1]["cmd"] == "read"


def shot_changes(pid, call):
    result, text = said(pid, call, "plan", "do IA_Jump --ticks 2; wait .1; shot --width 320", "--no-save")
    print(text)
    row = result["rows"][-1]
    assert row["cmd"] == "shot" and row.get("delta"), row
    assert f"s{row['step']} shot ok | " in text, text


def client_guard(pid, call):
    for tail, expected, count in (("; key J", "aim_blocked", 0),
                                  ("; read p1 pos; mouse 1 0 --hold J", "aim_blocked", 0),
                                  (" --allow-miss; key J", "completed", 1),
                                  ("; mouse 1 0; key J", "completed", 1)):
        fixture(call, "lab_mesh_aim_wall")
        try:
            mesh, = command(call, "find", "--name", "LabArch", expected="ok")["meshes"]
            program = "traverse " + mesh["handle"] + tail
            result, text = said(pid, call, "plan", "--client", program, "--no-save", expected=expected)
            attacks = int(call("fixture", command="lab_mesh_attacks")["status"])
            print(program, text, attacks, flush=True)
            assert result["rows"][0]["visibility_reason"] == "in_way" and attacks == count
        finally:
            fixture(call, "lab_mesh_clear")


def restore(pid, call):
    fixture(call, "lab_mesh_aim_front")
    try:
        program = "track LabArch; stroke 1,0,3; traverse @watch --restore-view"
        def injected(op, **kw):
            if op == "submit":
                assert kw["steps"][-1]["view"] == "restore"
                kw["steps"][-1]["key"] = "J"
            return call(op, **kw)

        refused = command(injected, "plan", program, "--no-save", expected="invalid_goal")
        assert not refused.get("first_input") and call("fixture", command="lab_mesh_attacks")["status"] == "0"
        command(call, "plan", program, "--no-save", expected="completed")
    finally:
        fixture(call, "lab_mesh_clear")


def numeric(pid, call):
    # In the disposable Workshop copy, K selects object 42 and uses the press once.
    def health():
        result = command(call, "adapter", "read", "workshop.entity", "id=42", expected="ok")
        assert result["fields"]["id"] == "42"
        return result["fields"]["health"]

    assert health() == 100
    program = "key K; bind x workshop.entity id=42; adapter wait workshop.event target=42"
    result, text = said(pid, call, "plan", program, "--no-save")
    print(text)
    assert health() == 75
    assert result["rows"][-1]["adapter"]["fields"]["target"] == "42"


def verify(pid, only=()):
    checks = (input_checks, pictures, optional, wait_limit, walking, sight, shot_changes, restore, client_guard)
    if "numeric" in only:
        checks += (numeric,)
    assert set(only) <= {test.__name__ for test in checks}
    failed = []
    for test in checks:
        if only and test.__name__ not in only:
            continue
        try:
            wait_for_world(pid, None)
            with session(pid) as call:
                test(pid, call)
            print("PASS", test.__name__)
        except (Exception, SystemExit):
            traceback.print_exc()
            failed.append(test.__name__)
    assert not failed, failed
