# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Recheck the stage B claims against something independent of them.

Run once on a fresh rendered WireTest benchmark built with -WithMCP. Ends the benchmark.
py -3 -m tests.art_recheck_live PID
"""
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import traceback
import urllib.request

from cli import pw
from tests.art_live import of
from tests.live import check, command, session

MCP_URL = "http://127.0.0.1:18591/mcp"
# The fixture writes what it did, and when, to a file of its own.
TRUTH = Path(tempfile.gettempdir()) / "pw-bench-truth.jsonl"
TRUTH_KINDS = {"montage_start": "montage_start", "montage_stop": "montage_interrupted",
               "fx_activate": "activated", "fx_activate_1": "activated", "fx_activate_2": "activated",
               "fx_deactivate": "deactivated"}
VARIANTS = ("normal", "delayed", "interrupted", "wrong_socket", "overlap_reuse",
            "no_change_control", "visual_obscure", "hidden_fx")
CROP = "0.35,0.18,0.65,0.78"


class Stock:
    """The engine's own MCP server, a route to the game that does not go through PawnWire."""

    def __init__(self, url=MCP_URL):
        self.url, self.head = url, {"Content-Type": "application/json",
                                    "Accept": "application/json, text/event-stream"}
        self.rpc("initialize", protocolVersion="2025-06-18", capabilities={},
                 clientInfo=dict(name="recheck", version="1"))

    def rpc(self, method, **params):
        body = json.dumps(dict(jsonrpc="2.0", id=1, method=method, params=params)).encode()
        with urllib.request.urlopen(urllib.request.Request(self.url, body, self.head), timeout=60) as reply:
            session_id = reply.headers.get("Mcp-Session-Id")
            text = reply.read().decode("utf8")
        if session_id:
            self.head["Mcp-Session-Id"] = session_id
        if "data: " in text:
            text = text.split("data: ")[-1]
        data = json.loads(text)
        if "error" in data:
            raise RuntimeError(data["error"])
        return data["result"]

    def tool(self, toolset, name, **arguments):
        reply = self.rpc("tools/call", name="call_tool",
                         arguments=dict(toolset_name=toolset, tool_name=name, arguments=arguments))
        text = "".join(part.get("text", "") for part in reply.get("content", []))
        if reply.get("isError"):
            raise RuntimeError(text[:2000])
        data = json.loads(text) if text else {}
        return data.get("returnValue") if isinstance(data, dict) else data

    def python(self, script):
        """Run a script in the editor and return the value of its last expression."""
        value = self.tool("editor_toolset.toolsets.python_scripting.PythonScriptingTools", "execute_python",
                          script={"content": PAWN + script})
        return json.loads(value) if isinstance(value, str) and value.startswith(("[", "{")) else value

    def end_play(self):
        self.tool("EditorToolset.EditorAppToolset", "StopPIE")

    def begin_play(self):
        # 5.8 requires all three fields. Supply the engine defaults explicitly.
        self.tool("EditorToolset.EditorAppToolset", "StartPIE",
                  options={"bSimulate": False, "playMode": "PlayMode_InViewPort", "warmupSeconds": 2.0})


PAWN = """
import unreal
world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()
mesh = unreal.GameplayStatics.get_player_character(world, 0).mesh
"""


def fixture(call, name):
    check(call("fixture", command=name), "ok")


def plan(call, steps, *options, expected="completed"):
    return command(call, "plan", "--delta", "off", *options, steps, expected=expected)


def reset(call):
    plan(call, "key G; wait 2")


def anchors(call):
    rows = command(call, "nearby", "--class", "PawnWireTestAnchor", "--limit", "15", expected="ok")["actors"]
    return {row["handle"] for row in rows}


def spawn_owner(call):
    before = anchors(call)
    fixture(call, "art_bench_owner")
    new, = anchors(call) - before
    return new


# Timeline

def truth_after(offset):
    rows = [json.loads(line) for line in TRUTH.read_bytes()[offset:].decode("utf8").splitlines()]
    return [(TRUTH_KINDS[r["event"]], r["sim_s"] * 1000) for r in rows if r["event"] in TRUTH_KINDS]


def receipt_events(art):
    # Natural endings are left out, because the fixture does not log them.
    return [(e["event"], e["arm_ms"]) for e in art["events"]
            if e["event"] in ("montage_start", "montage_interrupted")
            or (e["source"] == "CastBurst" and e["event"] in ("activated", "deactivated"))]


def timeline_matches_truth(call):
    fixture(call, "art_bench:normal")
    reset(call)
    plan(call, "key F; wait 1")    # Warm-up, discarded.
    worst, report = 0, {}
    for variant in VARIANTS:
        fixture(call, "art_bench:" + variant)
        reset(call)
        offset = TRUTH.stat().st_size
        art = plan(call, "key F; wait .8", "--art")["art"]
        assert not art.get("binding_lost") and not art.get("truncated"), (variant, art)
        truth, seen = truth_after(offset), receipt_events(art)
        assert [k for k, _ in truth] == [k for k, _ in seen], (variant, truth, seen)
        gaps = []
        for (kind, at), (_, ms) in zip(truth[1:], seen[1:]):
            expected, got = at - truth[0][1], ms - seen[0][1]
            gaps.append((kind, round(expected), got))
            worst = max(worst, abs(expected - got))
            assert abs(expected - got) <= 34, (variant, kind, expected, got)
        report[variant] = {"log_ms_receipt_ms": gaps, "events": len(seen)}
        if variant in ("normal", "delayed"):
            assert "state" not in of(art, "activated", "CastBurst")[0], (variant, art)
        if variant == "wrong_socket":
            assert abs(of(art, "activated", "CastBurst")[0]["state"]["offset_cm"] - 27) <= 1, art
        if variant == "visual_obscure":
            assert of(art, "activated", "CastBurst")[0]["state"]["scale"] == [2, 2, 2], art
        if variant == "hidden_fx":
            assert of(art, "activated", "CastBurst")[0]["state"]["visible"] is False, art
        if variant == "no_change_control":
            assert not seen and not truth, (variant, seen, truth)
    report["worst_gap_error_ms"] = round(worst, 1)
    return report


def owner_destroyed(call):
    before = anchors(call)
    handle = spawn_owner(call)
    fixture(call, "art_bench_destroy_owner_delayed")
    result = plan(call, "wait .6", "--art-owner", handle, "--art-fx", "CastBurst")
    art = result["art"]
    assert art.get("binding_lost") and len(art["components"]) == 2, art
    assert anchors(call) == before, "the owner was not destroyed"
    after = plan(call, "wait .2", "--art")["art"]
    assert not after.get("binding_lost"), after
    return {"status": result["status"], "binding_lost": True, "next_plan": "completed"}


def endings(art):
    """Check that each credited ending belongs to a cast that a later start had replaced.

    Also return how long after its replacement started each interruption came. That is one fade-out,
    so it only stays level when every ending is credited to the right cast.
    """
    starts, credited, ambiguous, lags = {}, [], 0, []
    for event in art["events"]:
        if event["event"] == "montage_start":
            starts[event["n"]] = event["arm_ms"]
        elif event["event"] in ("montage_interrupted", "montage_end"):
            if event.get("ambiguous"):
                ambiguous += 1
                continue
            assert event["n"] not in credited, ("credited twice", event, art)
            if event["event"] == "montage_interrupted":
                assert event["n"] + 1 in starts, ("credited to a cast still playing", event, art)
                lags.append(event["arm_ms"] - starts[event["n"] + 1])
            credited.append(event["n"])
    assert not lags or max(lags) - min(lags) <= 34, ("uneven fade-outs", lags, art)
    return credited, ambiguous, lags


def event_limit(call):
    reset(call)
    art = plan(call, "; ".join(["key J"] * 48), "--art", "--timeout", "60")["art"]
    credited, ambiguous, lags = endings(art)
    assert len(art["events"]) <= 64 and art.get("truncated"), (len(art["events"]), art.get("truncated"))
    return {"events": len(art["events"]), "credited": len(credited), "ambiguous": ambiguous,
            "fade_ms": sorted(set(lags))}


def attribution_recovers(call):
    """Every cast here ends in a frame of its own, so every ending can be told apart."""
    reset(call)
    art = plan(call, "key J; key J; key J; wait 1.5; key J; wait .3; key J; wait 2", "--art")["art"]
    credited, ambiguous, lags = endings(art)
    assert sorted(credited) == [1, 2, 3, 4, 5] and not ambiguous, (credited, ambiguous, art["events"])
    return {"credited": credited, "ambiguous": ambiguous, "fade_ms": lags}


# Pose

def pose_against_stock(call, stock):
    reset(call)
    pose = plan(call, "wait .5", "--pose", "hand_r", "--pose-space", "world")["pose"]
    ours = pose["points"][0]["last_cm"]
    theirs = stock.python("p = mesh.get_socket_location('hand_r')\n[p.x, p.y, p.z]")
    distance = math.dist(ours, theirs)
    assert distance <= 2, (ours, theirs, distance)
    return {"pawnwire_cm": ours, "stock_python_cm": [round(v, 2) for v in theirs],
            "apart_cm": round(distance, 2)}


def leader_pose(call):
    reset(call)
    fixture(call, "leader_pose_on")
    try:
        before = call("read", fields="pos")["pos"]
        result = plan(call, "key W --seconds .5", "--pose", "hand_r", expected="unsupported_pose")
        time.sleep(.7)
        moved = math.dist(before, call("read", fields="pos")["pos"])
        assert not result.get("rows") and moved < 1, (result, moved)
    finally:
        fixture(call, "leader_pose_off")
    pose = plan(call, "wait .3", "--pose", "hand_r")["pose"]
    assert pose["status"] == "observed", pose
    return {"rejected": "unsupported_pose", "moved_cm": round(moved, 2), "after_off": pose["status"]}


def attachment_owner_destroyed(call):
    reset(call)
    handle = spawn_owner(call)
    fixture(call, "art_bench_destroy_owner_delayed")
    pose = plan(call, "wait .6", "--art-owner", handle, "--pose", "hand_r",
                "--attachment", "CastBurst")["pose"]
    attached = pose.get("attachment", {})
    assert pose.get("binding_lost") and pose["status"] != "observed", pose
    # The component sat on the socket. A distance read from a dead component would be far off.
    assert attached.get("max_cm", 0) < 5 and pose.get("last_ms", 0) < 400, pose
    return {"status": pose["status"], "samples": pose["samples"], "last_ms": pose.get("last_ms"),
            "max_cm": attached.get("max_cm")}


def attachment_range(call):
    reset(call)
    attached = plan(call, "wait .3; key Y; wait .5", "--pose", "hand_r",
                    "--attachment", "CastBurst")["pose"]["attachment"]
    assert attached["min_cm"] < 1 and abs(attached["max_cm"] - 27) <= 1, attached
    return {"min_cm": attached["min_cm"], "max_cm": attached["max_cm"], "end_cm": attached["end_cm"]}


# Search, sheets and shutdown

def search_slot(call, stock):
    name = "BasicShapeMaterial"
    find = ("find", "--material", name)
    assert command(call, *find, expected="ok")["matches"] == 0, "the material is already in use"
    original = stock.python("original = mesh.get_material(1).get_path_name()\n"
                            f"mesh.set_material(1, unreal.load_asset('/Engine/BasicShapes/{name}'))\n"
                            "original")
    try:
        found = command(call, *find, expected="ok")
        row, = found["meshes"]
        assert row["slot"] == 1, row
        surface = plan(call, "wait .1", "--surface", row["handle"], "--slot", str(row["slot"]))["surface"]
        assert name in surface["before"]["material"], surface
        other = plan(call, "wait .1", "--surface", row["handle"], "--slot", "0")["surface"]
        assert name not in other["before"]["material"], other
    finally:
        stock.python(f"mesh.set_material(1, unreal.load_asset('{original}'))")
    return {"matches": 1, "slot": row["slot"], "material_in_slot": surface["before"]["material"]}


def sheet(call):
    reset(call)
    result = plan(call, "key L; wait .2; shot; wait .3; shot", "--sheet", "2x2", "--crop", CROP, "--context")
    path = Path(result["sheet"])
    assert path.is_file(), result
    return {"sheet": str(path), "meta": result["sheet_meta"]}


def close_during_plan(call, stock):
    """End PIE while listeners are bound. The caller then starts a new world."""
    timer = threading.Timer(.8, stock.end_play)
    timer.start()
    result = pw.execute(call, pw.parse(["plan", "--delta", "off", "--art", "--pose", "hand_r",
                                        "--attachment", "CastBurst", "key J; wait 3"]))
    timer.join()
    assert result["status"] == "world_ended", result
    return result["status"]


def new_world(pid, stock, old_world):
    stock.begin_play()
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        time.sleep(1)
        try:
            with session(pid) as call:
                state = call("describe")
                if state["status"] == "ok" and state.get("grounded") and state["world"] != old_world:
                    return state["world"]
        except (OSError, pw.WireError):
            pass
    raise AssertionError("no new world within 60 s")


def use_new_world(call):
    fixture(call, "art_cast")
    plan(call, "wait .5")
    art = plan(call, "key J; wait .5", "--art")["art"]
    assert len(of(art, "montage_start")) == 1 and not art.get("binding_lost"), art
    return {"montage_starts": 1}


def run(results, name, function, *args):
    try:
        results[name] = {"pass": True, "detail": function(*args)}
    except Exception as error:    # Every check runs, so that one failure does not hide the rest.
        traceback.print_exc()
        results[name] = {"pass": False, "detail": repr(error)[:1500]}
    print(name, "PASS" if results[name]["pass"] else "FAIL", json.dumps(results[name]["detail"]), flush=True)
    return results[name]["pass"]


def verify(pid):
    results, stock = {}, Stock()
    with session(pid) as call:
        state = check(call("describe"), "ok")
        assert state["benchmark_remaining_s"] > 10 and state["capabilities"]["pawn_art"]
        world = state["world"]
        fixture(call, "art_cast")    # First, so that the bench variants reuse its effect.
        run(results, "timeline_matches_truth", timeline_matches_truth, call)
        run(results, "owner_destroyed", owner_destroyed, call)
        run(results, "event_limit", event_limit, call)
        run(results, "attribution_recovers", attribution_recovers, call)
        run(results, "pose_against_stock", pose_against_stock, call, stock)
        run(results, "leader_pose", leader_pose, call)
        run(results, "attachment_owner_destroyed", attachment_owner_destroyed, call)
        run(results, "attachment_range", attachment_range, call)
        run(results, "search_slot", search_slot, call, stock)
        run(results, "sheet", sheet, call)
        closed = run(results, "close_during_plan", close_during_plan, call, stock)
    if closed:
        world = new_world(pid, stock, world)
    with session(pid) as call:
        try:
            if closed:
                run(results, "new_world", use_new_world, call)
        finally:
            check(call("finish_benchmark", expected_world=check(call("describe"), "ok")["world"]), "ok")
    folder = Path(os.getenv("PAWNWIRE_OUTPUT_DIR") or "Saved/PawnWire")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "art-recheck.json").write_text(json.dumps(results, indent=1), encoding="utf8")
    failed = [name for name, row in results.items() if not row["pass"]]
    assert not failed, failed
    print("art recheck PASS")


if __name__ == "__main__":
    verify(int(sys.argv[1]))
