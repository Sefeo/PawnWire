# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Run once on a fresh WireTest benchmark PID. Ends the disposable session."""
import math
import sys

from tests.live import check, command, session


def verify(pid):
    with session(pid) as call:
        state = check(call("describe"), "ok")
        assert state["benchmark_remaining_s"] > 10 and state["capabilities"]["surface_parameters"]
        try:
            check(call("fixture", command="surface_test"), "ok")
            base = ("plan", "--delta", "off", "--surface", "player")
            listing = command(call, *base, "wait .1", expected="completed")["surface"]["before"]
            assert "Base Texture" in listing["texture"] and "Paint Tint" in listing["vector"]
            assert "MetalPaintRoughness" in listing["scalar"]
            command(call, *base, "--slot", "999", "key J", expected="invalid_slot")
            command(call, "plan", "--surface", "expired", "key J", expected="stale_mesh")
            args = (*base, "--params", "MetalPaintRoughness,Paint Tint,Base Texture,Missing")
            control = command(call, *args, "key I; wait .2", expected="completed")["surface"]
            assert not control["material_changed"] and not control["changed"]
            before = control["before"]["parameters"]
            assert before["Missing"] == {"unavailable": True}
            assert "T_Quinn_01_D" in before["Base Texture"]["texture"]
            # A flash that is over by the end: nothing `changed`, but `during` has its value and time.
            flash = command(call, *args, "key L; wait .5", expected="completed")["surface"]
            print("flash", flash)
            assert not flash["changed"] and not flash["material_changed"]
            tint = flash["during"]["Paint Tint"]
            assert list(flash["during"]) == ["Paint Tint"] and math.isclose(tint["vector"][0], 5, abs_tol=1e-5)
            assert 60 <= tint["last_ms"] - tint["first_ms"] <= 160, tint
            swap = command(call, *args, "key M; wait .5", expected="completed")["surface"]
            print("swap", swap)
            assert not swap["material_changed"] and "MI_Quinn_02" in swap["during"]["slot_material"]["material"]
            assert "during" not in control
            edit = command(call, *args, "key J; wait .2", expected="completed")["surface"]
            assert not edit["material_changed"] and edit["before"] == control["before"]
            changes = edit["changed"]
            assert math.isclose(changes["MetalPaintRoughness"]["scalar"], .123, abs_tol=1e-6)
            assert math.isclose(changes["Paint Tint"]["vector"][0], .95, abs_tol=1e-6)
            assert "T_Manny_01_D" in changes["Base Texture"]["texture"]
            assert changes["Base Texture"]["width"] == before["Base Texture"]["width"]
            swap = command(call, *args, "key K; wait .2", expected="completed")["surface"]
            assert swap["material_changed"] and "MI_Quinn_02" in swap["after"]["material"]
        finally:
            check(call("finish_benchmark", expected_world=state["world"]), "ok")


if __name__ == "__main__":
    verify(int(sys.argv[1]))
