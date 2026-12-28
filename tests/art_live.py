# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Run once on a fresh rendered WireTest benchmark PID. Ends the benchmark."""
import sys

from cli import pw
from tests.live import check, command, session


def of(art, kind, source=None):
    return [e for e in art["events"] if e["event"] == kind and source in (None, e["source"])]


def art_plan(call, steps, *options):
    result = command(call, "plan", "--art", "--delta", "off", *options, steps, expected="completed")
    print(steps, "\n " + "\n ".join(pw.art_lines(result["art"], result["rows"])))
    assert not result["art"].get("binding_lost") and not result["art"].get("truncated"), result["art"]
    return result


def trial(call, steps):
    command(call, "plan", "key G; wait 2", expected="completed")
    return art_plan(call, steps)


def activation(call, steps):
    return of(trial(call, steps)["art"], "activated", "CastBurst")[0]


def check_state(call):
    """State at activation, montage attribution, natural completion and one clock."""
    trial(call, "key L; wait 1")    # Warm-up, discarded.
    trial(call, "key L; wait .3")
    same = activation(call, "key L; wait .3")
    assert "state" not in same and same["n"] == 1, same
    scaled = activation(call, "key H; wait .3")["state"]
    assert all(abs(v - 2) <= .01 for v in scaled["scale"]), scaled
    for key, cm, slack in (("Y", 27, 1), ("T", 2, .5)):
        moved = activation(call, f"key {key}; wait .3")["state"]
        assert abs(moved["offset_cm"] - cm) <= slack, moved

    art = trial(call, "key J; wait .3; key J; wait .6")["art"]
    assert [e["n"] for e in of(art, "montage_start")] == [1, 2], art
    stops = of(art, "montage_interrupted")
    assert stops and stops[0].get("n") == 1 and all(e.get("n") != 2 for e in stops), art

    trial(call, "key J; wait .3")
    art = art_plan(call, "key J; wait .6")["art"]    # No reset, so the first cast is still playing.
    assert art.get("montage_at_arm"), art
    stop = of(art, "montage_interrupted")[0]
    assert stop.get("before_arm") and "n" not in stop, art

    # This effect finishes about 4.6 s after Deactivate.
    art = trial(call, "key L; wait .4; key G; wait 4; wait 2")["art"]
    kinds = [e["event"] for e in art["events"] if e["source"] == "CastBurst"]
    assert kinds[:2] == ["activated", "deactivated"] and "completed" in kinds, art

    # A game may repeat Deactivate. One row per stop counts the rest, and the completion survives.
    art = trial(call, "key L; wait .4; key G; wait .2; key G; wait .2; key G; wait 4; wait 2")["art"]
    kinds = [e["event"] for e in art["events"] if e["source"] == "CastBurst"]
    assert kinds[:2] == ["activated", "deactivated"] and kinds.count("deactivated") == 1, art
    assert "completed" in kinds and of(art, "deactivated", "CastBurst")[0]["repeats"] == 2, art

    # A new activation starts a new stop.
    art = trial(call, "key L; wait .2; key G; wait .2; key G; wait .2; key L; wait .2; key G; wait .2")["art"]
    stops = of(art, "deactivated", "CastBurst")
    assert [e.get("repeats") for e in stops] == [1, None] and len(of(art, "activated", "CastBurst")) == 2, art

    result = trial(call, "wait .5; key L; wait .3")
    art = result["art"]
    pressed = next(r for r in result["rows"] if r["cmd"] == "key")["press_sim_s"]
    delay = of(art, "activated", "CastBurst")[0]["arm_ms"] - (pressed - art["sim_s"]) * 1000
    print("input_to_activation_ms", round(delay, 1))
    assert -1 <= delay <= 60, delay


def check_bench(call):
    check(call("fixture", command="art_bench:overlap_reuse"), "ok")
    art = art_plan(call, "key F; wait .6")["art"]
    assert [e["n"] for e in of(art, "activated", "CastBurst")] == [1, 2], art
    check(call("fixture", command="art_bench:hidden_fx"), "ok")
    art = art_plan(call, "key F; wait .6")["art"]
    assert of(art, "activated", "CastBurst")[0]["state"]["visible"] is False, art
    check(call("fixture", command="art_bench_blind"), "ok")
    for key, cut, scale in (("One", True, None), ("Two", False, None), ("Three", False, [2, 2, 2])):
        command(call, "plan", "key G; wait 2", expected="completed")
        art = art_plan(call, f"key {key}; wait .2; key F; wait .8")["art"]
        burst, = of(art, "activated", "CastBurst")    # One press, one cast.
        assert bool(of(art, "montage_interrupted")) is cut and len(of(art, "montage_start")) == 1, art
        assert burst.get("state", {}).get("scale") == scale, art


def check_find(call):
    """Two effects share a name. The search tells their owners apart and gives a usable handle."""
    args = pw.parse(["find", "--fx", "CastBurst"])
    found = check(pw.execute(call, args), "ok")
    print(pw.live_output(0, found, args))
    assert found["matches"] == 2 and not found["incomplete"] and not found["truncated"], found
    assert len({row["owner_class"] for row in found["effects"]}) == 2, found
    anchor = next(row for row in found["effects"] if "TestAnchor" in row["owner_class"])
    command(call, "plan", "key G; wait 2", expected="completed")
    art = art_plan(call, "key U; wait .3", "--art-owner", anchor["handle"], "--art-fx", "CastBurst")["art"]
    assert len(of(art, "activated", "CastBurst")) == 1 and "TestAnchor" in art["fx_class"], art
    command(call, "find", "--fx", "NoSuchEffect", expected="ok")


def check_owner(call):
    actors = command(call, "nearby", "--class", "PawnWireTestAnchor", expected="ok")["actors"]
    anchor, = actors
    owner = anchor["handle"]
    command(call, "plan", "--art-owner", "p1", "key U", expected="invalid_actor_handle")
    command(call, "plan", "--art-owner", "t00000000-0", "key U", expected="stale_actor")
    excluded = command(call, "plan", "--art-owner", owner, "--art-fx", "MissingFX",
                       "wait .1", expected="completed")["art"]
    assert len(excluded["components"]) == 1 and not excluded["events"]
    for key in ("L", "U"):
        command(call, "plan", "key G; wait 2", expected="completed")
        result = command(call, "plan", "--art-owner", owner, "--art-fx", "JumpPad",
                         "--delta", "off", f"key J; wait .22; key {key}; wait .8", expected="completed")
        art = result["art"]
        assert art["scope"] == "selected_fx_owner" and "PawnWireTestAnchor" in art["fx_class"]
        assert not art.get("binding_lost") and not art.get("truncated")
        assert art["components"][1]["component"] == "CastBurst"
        assert not art["components"][1]["active"]
        assert any(event["event"] == "montage_start" for event in art["events"])
        activations = [event["source"] for event in art["events"] if event["event"] == "activated"]
        assert activations == (["CastBurst"] if key == "U" else []), art


def verify(pid):
    with session(pid) as call:
        state = check(call("describe"), "ok")
        assert state["benchmark_remaining_s"] > 10 and state["capabilities"]["pawn_art"]
        world = state["world"]
        try:
            if "--already-bound" not in sys.argv:
                check(call("fixture", command="art_cast"), "ok")
            for interrupt, steps in (
                (False, "key J; wait .22; key L; wait .75"),
                (True, "key J; wait .05; key K; wait .12; key L; wait .75"),
            ):
                reset = command(call, "plan", "key G; wait .25", expected="completed")
                assert "art" not in reset
                result = command(call, "plan", "--art", "--delta", "off", steps, expected="completed")
                art = result["art"]
                assert art["animation_bound"] and not art.get("binding_lost") and not art.get("truncated")
                fx = next(c for c in art["components"] if c["component"] == "CastBurst")
                assert fx["socket"] == "hand_r" and "NS_JumpPad" in fx["asset"]
                events = art["events"]
                print(events)
                starts = [e for e in events if e["event"] == "montage_start"]
                stops = [e for e in events if e["event"] == "montage_interrupted"]
                bursts = [e for e in events if e["event"] == "activated" and e["source"] == "CastBurst"]
                assert len(starts) == len(bursts) == 1 and len(stops) == int(interrupt)
                assert "MM_Pistol_Fire" in starts[0]["first_sequence"]
                assert bursts[0]["arm_ms"] - starts[0]["arm_ms"] >= 150
                if interrupt:
                    assert starts[0]["arm_ms"] <= stops[0]["arm_ms"] < bursts[0]["arm_ms"]
            check_state(call)
            check_owner(call)
            check_find(call)
            check_bench(call)
        finally:
            check(call("finish_benchmark", expected_world=world), "ok")


if __name__ == "__main__":
    verify(int(sys.argv[1]))
