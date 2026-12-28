# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Effects that a game spawns during a plan. Run once on a fresh rendered WireTest benchmark PID. Ends the benchmark.

py -3 -m tests.art_spawn_live PID [--cost]    Run --cost alone on the machine. It times the observers only.
"""
import json
import os
from pathlib import Path
import sys
import tempfile

from cli import pw
from tests.art_live import art_plan, of
from tests.live import check, command, session

TRUTH = Path(os.environ.get("PAWNWIRE_TRUTH_FILE") or Path(tempfile.gettempdir()) / "pw-bench-truth.jsonl")


def truth(start):
    """The fixture's own log, written when it spawned or destroyed an effect."""
    rows = [json.loads(line) for line in TRUTH.read_text(encoding="utf8").splitlines()[start:]]
    return [row for row in rows if row["fixture"] == "art_spawn"]


def lines():
    return len(TRUTH.read_text(encoding="utf8").splitlines()) if TRUTH.exists() else 0


def cast(call, steps, *options):
    mark = lines()
    result = art_plan(call, steps, *options)
    seen, log = of(result["art"], "first_seen"), truth(mark)
    spawns = [row for row in log if row["event"] == "spawn"]
    assert len(seen) == len(spawns), (seen, log)
    for row, real in zip(seen, spawns):
        late = row["arm_ms"] - (real["sim_s"] - result["art"]["sim_s"]) * 1000
        print("  late_ms", round(late, 1), "within_ms", row["within_ms"], real["detail"])
        assert real["detail"].startswith(row["source"] + " ") and -1 <= late <= row["within_ms"] + 1, (row, real)
    return result, seen, log


LIMIT_MS = .02    # What --art added per frame before it watched for spawned effects.


def cost(call, label):
    """The observers' own time in every tick. Whole-frame p95 varies too much to show this."""
    names = command(call, "plan", "--delta", "off", "--surface", "player", "wait .1", expected="completed")
    listed = names["surface"]["before"]
    eight = (listed["vector"][:3] + listed["texture"][:2] + listed["scalar"])[:8]
    assert len(eight) == 8, listed
    result = command(call, "plan", "--profile", "--delta", "off", "--art", "--surface", "player",
                     "--params", ",".join(eight), "wait 4; key Z; wait 4", expected="completed")
    timing = result["timing"]
    print(label, json.dumps({k: timing[k] for k in ("art_arm_ms", "art_tick_ms", "surface_tick_ms")}))
    assert of(result["art"], "first_seen"), result["art"]
    return timing


def verify(pid):
    with session(pid) as call:
        state = check(call("describe"), "ok")
        assert state["benchmark_remaining_s"] > 10 and state["capabilities"]["art_spawned"]
        try:
            check(call("fixture", command="art_spawn"), "ok")
            command(call, "plan", "key Z; wait 1; key V; wait .2", expected="completed")    # Warm-up.
            if "--cost" in sys.argv:
                small = cost(call, "small scene")
                check(call("fixture", command="fx_crowd"), "ok")
                crowd = cost(call, "5,200 more effects")
                for timing in (small, crowd):
                    for key in ("art_tick_ms", "surface_tick_ms"):
                        assert timing[key]["ticks"] > 300 and timing[key]["p95"] <= LIMIT_MS, (key, timing[key])
                return

            quiet = art_plan(call, "wait .5")["art"]
            assert quiet["events"] == [] and "none became active" in "\n".join(pw.art_lines(quiet)), quiet

            # Gone before the plan ends. The old receipt never mentioned it.
            result, (row,), log = cast(call, "key Z; wait 1")
            assert row["on"].endswith("/hand_r") and not row.get("unattributed"), row
            assert abs(row["state"]["offset_cm"] - 27) <= 1 and "scale" not in row["state"], row
            end = [e for e in result["art"]["events"] if e["event"] in ("removed", "completed")]
            destroyed, = [r for r in log if r["event"] == "destroy"]
            assert len(end) == 1 and abs(end[0]["arm_ms"] - (destroyed["sim_s"] - result["art"]["sim_s"]) * 1000) <= 35, end
            assert "coverage=complete" in pw.art_lines(result["art"])[0], result["art"]

            _, rows, _ = cast(call, "key Z; wait .5; key Z; wait .6")    # A new component each time.
            assert [r["n"] for r in rows] == [1, 2] and rows[0]["source"] != rows[1]["source"], rows

            _, (row,), _ = cast(call, "key X; wait .4")
            assert row["unattributed"] and 150 <= row["cm"] <= 250 and "on" not in row and row["state"]["scale"] == [.2, .2, .2], row
            command(call, "plan", "key V; wait .3", expected="completed")

            # The pool hands out the same component again, which was already there at arm.
            _, (first,), log = cast(call, "key C; wait .4")
            assert "owner=WorldSettings" in log[0]["detail"] and first["unattributed"], (first, log)
            command(call, "plan", "key V; wait .3", expected="completed")
            _, (again,), _ = cast(call, "key C; wait .4")
            print("  pooled component reused:", again["source"] == first["source"])
            assert again["source"] == first["source"], (first, again)
            command(call, "plan", "key V; wait .3", expected="completed")

            for key in "ZXC":
                result = command(call, "plan", "--delta", "off", f"key {key}; await fx JumpPad --timeout 2; wait .1",
                                 expected="completed")
                hit, = [r for r in result["rows"] if r["cmd"] == "await_event"]
                assert hit["n"] == 1 and hit["late_ms"] < 50, hit
                command(call, "plan", "key V; wait .5", expected="completed")

            art = art_plan(call, "key Z; wait .5", "--art-fx", "NoSuchEffect")["art"]
            assert not of(art, "first_seen"), art

            many = art_plan(call, "; ".join(["key X"] * 6) + "; wait .4")["art"]
            assert many["more_spawned"] and len(of(many, "first_seen")) == 6, many
            command(call, "plan", "key V; wait .3", expected="completed")
        finally:
            check(call("finish_benchmark", expected_world=state["world"]), "ok")


if __name__ == "__main__":
    verify(int(sys.argv[1]))
