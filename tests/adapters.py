# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Run against a disposable Third Person host with examples installed."""
import os
from pathlib import Path
import statistics
import tempfile
import sys
import time

from cli import clips, pw
from tests.live import check, command, session
from tests.pie import fixture, wait_for_world
from tests.record import rec, wait


def exercise(call, state):
    names = {a["name"]: a for a in state["adapters"]}
    assert names["demo.jump"]["handle"] in {a["handle"] for a in state["actions"]}, names
    assert "fields" not in names["board.preview"]
    catalog = command(call, "adapters", expected="ok")
    assert next(c for c in catalog["adapters"] if c["name"] == "board.panel")["subject"]
    assert command(call, "adapters", "--docs", expected="ok")["project"] == "WireTest"
    reports = {row["name"]: row for row in state["report_descriptors"]}
    assert {"board.walker", "board.prop"} <= reports.keys() & set(state["reports"]), reports
    assert reports["board.walker"]["actor_class"] == "Character", reports
    assert "actor_class" not in reports["board.prop"], reports
    # A report name is not an adapter: the refusal says how to read it.
    for name in ("board.walker", "board.prop"):
        error = command(call, "adapter", "read", name, expected="wrong_surface_kind")
        assert error["command"] == reports[name]["command"] == "inspect HANDLE --report " + name, error
        assert error.get("actor_class") == reports[name].get("actor_class"), error
    # nearby leaves out the player's pawn; a watch on its mesh selects it.
    pawn = command(call, "track", "--mesh", "@(find --class SkeletalMesh --nearest)", expected="ok")["watch"]
    prop = command(call, "nearby", "--class", "StaticMeshActor", "--cm", "100000", "--limit", "1",
                   expected="ok")["actors"][0]["handle"]
    for handle, name, fields, other in ((pawn, "board.walker", {"crouched", "jump_max", "max_walk_speed"}, prop),
                                        (prop, "board.prop", {"root", "materials", "visible"}, pawn)):
        read = command(call, "inspect", handle, "--report", name, expected="ok")["values"]["report"]
        assert read["report"] == name and set(read["fields"]) == fields, read
        assert read["quality"] == "exploratory", read
        refused = command(call, "inspect", other, "--report", name, expected="report_unavailable")
        assert "values" not in refused and "fields" not in refused, refused
    # An action's name is not a report.
    command(call, "inspect", pawn, "--report", "demo.jump", expected="invalid_observation")
    panel = ("adapter", "read", "board.panel")
    assert command(call, *panel, expected="ok")["subject"] == {"status": "none"}
    fixture(call, "gesture_fixture")
    selected = command(call, *panel, expected="ok")
    subject = selected["subject"]
    assert subject["status"] == "ok" and selected["fields"] == {"present": True}
    assert command(call, *panel, expected="ok")["subject"] == subject
    command(call, "object", subject["actor"], expected="ok")
    assert command(call, "track", "--mesh", subject["mesh"], expected="ok")["provider"] == "dynamic"
    with tempfile.TemporaryDirectory() as folder:
        baseline = str(Path(folder) / "contracts.json")
        command(call, "adapters", "--snapshot", baseline, expected="ok")
        command(call, "adapters", "--check", "--baseline", baseline, expected="ok")
    passive = command(call, "adapter", "verify", "board.order", "demo.jump", "demo.dilation", expected="unverified")
    assert passive["results"] == {"board.order":"needs_case","demo.jump":"mapped","demo.dilation":"ok"}
    command(call, "adapter", "read", "board.preview", "cell=false", expected="invalid_probe")
    fact = command(call, "adapter", "read", "demo.dilation", expected="ok")
    assert fact["fields"]["value"] == 1
    fixture(call, "motion_fixture")
    def sample(label):
        samples = []
        for i in range(50):
            response = call("adapter", name="board.preview", mode="read", args={"cell": i})
            assert response["fields"]["free"] == (i % 2 == 0)
            samples.append(response["probe_ms"])
            time.sleep(.02)
        print(label, "probe_ms median, p95, worst", statistics.median(samples), sorted(samples)[47], max(samples))
    sample("idle recorder")
    rec(call, "full")
    time.sleep(.1)
    command(call, "plan", "key K; adapter wait board.preview", expected="invalid_wait")
    program = ("adapter read board.preview cell=2; key K; adapter wait board.order result=occupied; "
               "adapter wait board.order attempt=2; do @demo.jump --ticks 2")
    result = command(call, "plan", program, "--timeout", "3", expected="completed")
    rows = result["rows"]
    assert rows[0]["fields"]["free"]
    a, b = [row["adapter"] for row in rows[2:4]]
    assert a["sim_s"] == b["sim_s"] and a["seq"] < b["seq"]
    assert a["world"] == state["world"] and a["fields"]["result"] == "occupied"
    assert b["fields"]["result"] == "accepted"
    command(call, "plan", "adapter wait board.order", "--timeout", ".2", expected="plan_timeout")
    key = rec(call, "save")["id"]
    wait(call)
    rec(call, "share")
    try:
        root = Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Clips"
        clip = clips.Clip(root, key)
        assert any(r.get("source") == "adapter" and r["status"] == "observed"
                   for r in clip.coverage()["rows"])
        args = pw.parse(["clip", "read", key, "--tracks", "adapters"])
        data = [r["data"] for _, r in clip.rows(args)]
        assert a in data and b in data, data
        print("adapter clip", key, len(data), "rows")
    finally:
        rec(call, "withdraw")
        rec(call, "off")
    rec(call, "lite")
    sample("Lite")
    rec(call, "off")
    fixture(call, "destroy")
    time.sleep(.05)
    state = check(call("describe"), "ok")
    assert state["subject"] == {"kind": "none"}, state
    command(call, "adapter", "read", "board.preview", "cell=2", expected="ok")
    print("world query without a character PASS")


def verify(pid):
    previous = error = None
    for _ in range(2):
        state = wait_for_world(pid, previous)
        with session(pid) as call:
            try:
                if not error:
                    exercise(call, state)
            except Exception as exc:
                error = exc
                print("adapter failure", repr(exc))
            finally:
                fixture(call, "done")
        previous = state
    if error:
        raise error


if __name__ == "__main__":
    verify(int(sys.argv[1]))
