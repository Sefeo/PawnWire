# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Game-independent discovery checks on a disposable benchmark host."""
import sys
from tests.live import command, session, check
from tests.pie import fixture


def verify(pid):
    with session(pid) as call:
        state = check(call("describe"), "ok")
        assert state.get("benchmark_remaining_s")
        try:
            command(call, "find", "--changed", expected="no_observation")
            command(call, "scene", "diff", "absent", expected="unknown_mark")
            command(call, "view", "restore", "absent", expected="view_unavailable")
            command(call, "view", "mark", "initial", expected="ok")
            command(call, "mouse", "2", "1", "--observe", expected="completed")
            command(call, "do", "IA_Move", "--value=0,0", "--observe", expected="completed")
            command(call, "stroke", "3,1,12", expected="delivered")
            restored = command(call, "view", "restore", "initial", expected="aimed")
            assert restored["camera_restored"] and restored["residual_error_deg"] <= .35
            result = command(call, "stroke", "2,1,10", "--restore-view", expected="completed")
            assert result["rows"][1]["camera_restored"]
            print("Watch-free recovery PASS", flush=True)
            for i in ("before", "b", "c", "d"):
                command(call, "scene", "mark", str(i), expected="ok")
            command(call, "scene", "mark", "full", expected="mark_limit")
            fixture(call, "discovery_fixture")
            command(call, "scene", "mark", "before", expected="ok")
            batch = command(call, "plan", "key G; wait .2", "--delta", "compact", expected="completed")
            assert any(row.get("suppressed") for row in batch["rows"])
            found = command(call, "visuals", "--new", expected="ok")
            assert len([v for v in found["visuals"] if v["name"].startswith("WireReveal")]) >= 12
            diff = command(call, "scene", "diff", "before", expected="ok")
            assert any("WireReveal" in line for line in diff["delta"]), diff
            print("Bounded discovery and scene diff PASS", flush=True)
            match = command(call, "find", "--screen-center", "--name", "WireReveal", "--changed", expected="ok")
            assert match["matches"] == 1 and match["meshes"][0]["name"] == "WireReveal0", match
            command(call, "track", "--mesh", "@(find --screen-center --name WireReveal)", expected="ok")
            command(call, "track", "--mesh", "@(find --screen-center --name WireReveal --radius .4)",
                    expected="ambiguous_mesh")
            print("Projected selection PASS", flush=True)
            fixture(call, "probe_fixture")
            command(call, "key", "H", "--observe", expected="completed")
            shown = command(call, "key", "G", "--observe", expected="completed")
            assert any("shown " in s for row in shown["rows"] for s in row.get("delta", [])), shown
            command(call, "track", "--last", expected="ok")
            print("Standalone observation PASS", flush=True)
            fixture(call, "gesture_fixture")
            command(call, "scene", "mark", "before", expected="ok")
            command(call, "stroke", "1,0,6", "--hold", "LeftMouseButton", "--restore-view", expected="completed")
            edited = command(call, "scene", "diff", "before", expected="ok")
            assert any("geometry_changed" in s and "WireGesturePanel" in s for s in edited["delta"]), edited
            print("Standalone held stroke and geometry change PASS", flush=True)
            fixture(call, "dense_geometry")
            mark = command(call, "scene", "mark", "before", expected="ok")
            assert mark["geometry_eligible"] >= 100 and not mark["partial"], mark
            assert mark["geometry_sampled"] == mark["geometry_eligible"], mark
            assert mark["geometry_sample_limit"] * mark["geometry_sampled"] <= 64 * 4096
            command(call, "key", "G", expected="delivered")
            diff = command(call, "scene", "diff", "before", expected="ok")
            assert not diff["geometry_partial"] and not diff["partial"], diff
            assert any("geometry_changed" in s and "DensePanel99" in s for s in diff["delta"]), diff
            match = command(call, "find", "--changed", "--name", "DensePanel", expected="ok")
            assert not match["incomplete"] and match["matches"] == 1, match
            command(call, "track", "--mesh", "@(find --changed --name DensePanel)", expected="ok")
            print("Dense scene geometry-only change and unique binding PASS", flush=True)
        finally:
            check(call("finish_benchmark", expected_world=state["world"]), "ok")


if __name__ == "__main__":
    verify(int(sys.argv[1]))
