# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Waits on effect and montage events, the shot that follows them and --crop auto.

Run once on a fresh rendered WireTest benchmark built with -WithMCP. Ends the benchmark.
py -3 -m tests.event_shot_live PID
"""
import sys
import uuid

from cli import pw
from tests.art_live import of
from tests.art_recheck_live import Stock
from tests.live import check, command, session

# Listeners are temporary objects, so ask the engine whether anything is still bound.
BOUND = """
burst = [c for c in unreal.GameplayStatics.get_player_character(world, 0).get_components_by_class(unreal.NiagaraComponent)
         if c.get_name() == 'CastBurst'][0]
[burst.on_component_activated.is_bound(), mesh.get_anim_instance().on_montage_started.is_bound()]
"""


def arm(call, variant):
    command(call, "plan", "key G; wait 2", expected="completed")
    check(call("fixture", command="art_bench:" + variant), "ok")


def plan(call, steps, *options, expected="completed"):
    result = command(call, "plan", "--delta", "off", *options, steps, expected=expected)
    print(steps, "\n " + pw.render_result(0, result, pw.parse(["plan", steps])).replace("\n", "\n "))
    return result


def rows(result, cmd):
    return [row for row in result["rows"] if row["cmd"] == cmd]


def check_hits(call):
    arm(call, "normal")    # Warm-up, discarded.
    plan(call, "key F; wait 1", "--art")
    arm(call, "normal")
    result = plan(call, "key F; await fx CastBurst --timeout 2; wait .05; shot")
    hit, = rows(result, "await_event")
    shot, = rows(result, "shot")
    assert hit["source"] == "CastBurst" and hit["n"] == 1 and shot["since_event_ms"] >= hit["late_ms"], result

    # A held key: the effect fires while it is still down, and the wait that follows still sees it.
    arm(call, "normal")
    result = plan(call, "key F --seconds .3; await fx CastBurst --timeout 2")
    hit, = rows(result, "await_event")
    burst, = of(result["art"], "activated", "CastBurst")
    key, = rows(result, "key")
    assert burst["arm_ms"] < (key["sim_s"] - result["art"]["sim_s"]) * 1000, (burst, key)
    assert hit["n"] == 1 and hit["late_ms"] > 150, hit

    arm(call, "interrupted")
    result = plan(call, "key F; await fx CastBurst --timeout 2")
    hit, = rows(result, "await_event")
    assert hit["n"] == 1 and 0 <= hit["late_ms"] < 50, hit

    arm(call, "overlap_reuse")
    result = plan(call, "key F; await fx CastBurst; await fx CastBurst")
    assert [r["n"] for r in rows(result, "await_event")] == [1, 2], result

    arm(call, "normal")
    result = plan(call, "key F; await montage; await fx JumpPad")    # An asset name matches too.
    assert [r["n"] for r in rows(result, "await_event")] == [1, 1], result


def check_marks(call):
    """An event before the latest input is never returned, even when no wait has used it."""
    arm(call, "normal")
    result = plan(call, "key F; await fx CastBurst; wait 1; key F; await fx CastBurst")
    assert [r["n"] for r in rows(result, "await_event")] == [1, 2], result
    arm(call, "normal")
    result = plan(call, "key F; wait .5; key F; await fx CastBurst; wait .05; shot")
    hit, = rows(result, "await_event")
    assert hit["n"] == 2 and rows(result, "shot")[0]["since_event_ms"] < 400, result
    arm(call, "normal")
    result = plan(call, "key F; await fx CastBurst; key G; wait .05; shot")
    assert "since_event_ms" not in rows(result, "shot")[0], result    # A new input ends the hit.


def check_timeouts(call):
    arm(call, "no_change_control")
    result = plan(call, "key F; await fx CastBurst --timeout 1; wait 1", expected="event_timeout")
    art = result["art"]
    assert art["components"][1]["component"] == "CastBurst" and art["events"] == [], art
    assert result["step"] == 2 and len(result["rows"]) == 2, result
    assert "bound effect" in result["rows"][-1]["note"], result

    arm(call, "normal")    # A timeout after a cast keeps what did happen.
    result = plan(call, "key F; await montage NoSuchMontage --timeout 1", expected="event_timeout")
    assert of(result["art"], "montage_start") and of(result["art"], "activated", "CastBurst"), result

    arm(call, "normal")
    result = plan(call, "key F; await fx Nowhere --timeout 1", expected="event_timeout")
    assert "no bound effect matches" in result["rows"][-1]["note"], result
    arm(call, "normal")
    result = plan(call, "key F; await fx CastBurst --timeout 1", "--art-fx", "MissingFX", expected="event_timeout")
    assert "no effect was bound" in result["rows"][-1]["note"], result
    assert "none bound" in "\n".join(pw.art_lines(result["art"])), result


def check_cancel(call, stock):
    arm(call, "normal")
    plan(call, "key G; wait 1")
    idle = stock.python(BOUND)
    state = check(call("describe"), "ok")
    run = uuid.uuid4().hex
    check(call("submit", test="batch", target=state["target"], id=run, timeout=20, delta="off", art=True,
               steps=[dict(cmd="await_event", kind="fx", name="CastBurst", timeout=10)]), "running")
    armed = stock.python(BOUND)
    cancelled = call("control", command="cancel", id=run)
    after = stock.python(BOUND)
    print("bound idle, armed, after cancel", idle, armed, after)
    assert cancelled["status"] == "cancelled" and armed == [True, True] and after == idle and not idle[0], cancelled
    result = plan(call, "key F; await fx CastBurst")
    assert rows(result, "await_event")[0]["n"] == 1 and stock.python(BOUND) == idle, result


def check_crop(call):
    """--crop auto frames the player and the burst from their projected bounds."""
    for variant in ("visual_obscure", "normal"):
        arm(call, variant)
        result = plan(call, "key F; await fx CastBurst --timeout 2; wait .05; shot", "--art",
                      "--sheet", "2x2", "--crop", "auto")
        shot, = rows(result, "shot")
        meta = result["sheet_meta"]
        left, top, right, bottom = meta["crop"]
        print(variant, "shot", shot["path"], shot["width"], shot["height"])
        print(variant, "sheet", result["sheet"], meta["width"], meta["height"], "tokens", meta["image_tokens"])
        print(variant, "crop", meta["crop"], meta["crop_note"], "player", shot["subject_bounds"], "fx", shot["fx_bounds"])
        x0, y0, x1, y1 = shot["subject_bounds"]
        assert left <= x0 and top <= y0 and right >= x1 and bottom >= y1, meta
        assert meta["image_tokens"] <= 300, meta

    # Two shots share one area, and the context tile outlines it.
    arm(call, "visual_obscure")
    result = plan(call, "shot; key F; await fx CastBurst; wait .05; shot", "--sheet", "2x2", "--crop", "auto", "--context")
    meta = result["sheet_meta"]
    assert len({tuple(t["source_box"]) for t in meta["tiles"] if t["role"] == "crop"}) == 1, meta
    print("two_shots sheet", result["sheet"], meta["width"], meta["height"], "tokens", meta["image_tokens"],
          "crop", meta["crop"], meta["crop_note"])


# A stimulus, not an asset: fixed bounds small enough that the effect box is under four times the player's.
SHRINK = """
burst = [c for c in unreal.GameplayStatics.get_player_character(world, 0).get_components_by_class(unreal.NiagaraComponent)
         if c.get_name() == 'CastBurst'][0]
burst.set_system_fixed_bounds(unreal.Box(unreal.Vector(-400, -400, -100), unreal.Vector(400, 400, 100)))
"""
# Setting an empty box instead would leave a zero-sized override, and the effect would not draw.
RESTORE = SHRINK.replace("set_system_fixed_bounds(unreal.Box(unreal.Vector(-400, -400, -100), unreal.Vector(400, 400, 100)))",
                         "clear_system_fixed_bounds()")


def area(box):
    return (box[2] - box[0]) * (box[3] - box[1])


def check_effect_bounds(call, stock):
    """A small effect box is used by --crop auto, and widens the crop beyond the player."""
    arm(call, "normal")
    stock.python(SHRINK)
    try:
        result = plan(call, "key F; await fx CastBurst --timeout 2; wait .05; shot", "--sheet", "2x2",
                      "--crop", "auto")
    finally:
        stock.python(RESTORE)
    shot, = rows(result, "shot")
    meta = result["sheet_meta"]
    player, (effect,) = shot["subject_bounds"], shot["fx_bounds"]
    left, top, right, bottom = meta["crop"]
    print("small_fx shot", shot["path"])
    print("small_fx sheet", result["sheet"], meta["width"], meta["height"], "tokens", meta["image_tokens"])
    print("small_fx crop", meta["crop"], meta["crop_note"], "player", player, "fx", effect,
          "area_ratio", round(area(effect) / area(player), 2))
    assert meta["crop_note"] is None and area(effect) <= 4 * area(player), meta
    for x0, y0, x1, y1 in (player, effect):
        assert left <= max(0, x0) and top <= max(0, y0) and right >= min(1, x1) and bottom >= min(1, y1), meta
    assert left < player[0] - .08 * (player[2] - player[0]) - .001 or right > player[2] + .08 * (player[2] - player[0]) + .001, meta
    assert meta["image_tokens"] <= 300, meta


def check_uncropped_label(call):
    """The image is read by eye. Its label shows the time from the press."""
    arm(call, "normal")
    result = plan(call, "key F; await fx CastBurst; wait .05; shot", "--art", "--sheet", "2x2")
    shot, = rows(result, "shot")
    key, = rows(result, "key")
    effect, = shot["fx_bounds"]    # The override from the check before this one is gone.
    assert area(effect) > 4 * area(shot["subject_bounds"]), shot
    print("uncropped sheet", result["sheet"], "from_press_ms", round((shot["sim_s"] - key["press_sim_s"]) * 1000))


def verify(pid):
    stock = Stock()
    with session(pid) as call:
        state = check(call("describe"), "ok")
        assert state["capabilities"]["art_events"] and state["benchmark_remaining_s"] > 30
        world = state["world"]
        try:
            # Another editor may own the MCP port. Never run stock scripts in someone else's game.
            owner = int(stock.python("import os\nos.getpid()"))
            assert owner == pid, owner
            check_hits(call)
            check_marks(call)
            check_timeouts(call)
            check_cancel(call, stock)
            check_crop(call)
            check_effect_bounds(call, stock)
            check_uncropped_label(call)
            print("event_shot_live passed")
        finally:
            check(call("finish_benchmark", expected_world=world), "ok")


if __name__ == "__main__":
    verify(int(sys.argv[1]))
