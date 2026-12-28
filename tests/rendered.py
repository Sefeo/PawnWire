# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Rendered, unattended game layer test with an independent button counter."""
import os
from concurrent.futures import ThreadPoolExecutor
import sys
from cli import experiments, pw
import time
import struct
import tempfile
from pathlib import Path
from tests.pie import wait_for_world, fixture
from tests.live import session, command


def verify(pid):
    previous = error = last = None
    for i in range(2):
        state = wait_for_world(pid, previous)
        assert state["hud_suppression"] == {"slate": True, "canvas": False}, state
        # A client can die part way through a frame. Neither buffered bytes nor
        # responses may leak into the next connection, including after PIE restart.
        _, name, ticket = pw.select(Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Sessions", pid)
        with pw.connect(name) as abandoned:
            abandoned.write(pw.frame(dict(ticket=ticket, op="describe"))[:9])
            time.sleep(.05)
            health = pw.local_health(pid)
            assert health["pipe"] == "busy" and health["process_alive"], health
        with session(pid) as call:
            try:
                if previous:
                    assert call("describe", expected_world=previous["world"])["status"] == "session_changed"
                    command(call, "scene", "diff", "old", expected="unknown_mark")
                    command(call, "view", "restore", "old", expected="view_unavailable")
                if error is None:
                    command(call, "scene", "mark", "old", expected="ok")
                    command(call, "view", "mark", "old", expected="ok")
                    assert state["capabilities"]["frame_capture"]
                    discovered = command(call, "discover", "--profile", expected="ok")
                    assert discovered["client"]["requests"] == 1
                    assert set(discovered["values"]) == {"inputs", "hud", "nearby", "focus"}
                    branch = command(call, "plan", "--guarded", "observe --include inputs --mark a; "
                                     "observe --compare a; if changed; key J; else; read p1 pos; end",
                                     expected="completed")
                    assert branch["rows"][3]["skipped"] and "pos" in branch["rows"][5]
                    command(call, "inspect", "t00000000-42", expected="stale_actor")
                    command(call, "inspect", "p1", expected="invalid_actor_handle")
                    failed = command(call, "plan", "wait .1; observe --actor missing; key J", expected="invalid_actor_handle")
                    assert len(failed["rows"]) == 2
                    assert failed["failure_receipt"]["completed_steps"] == 1
                    fixture(call, "geometry_fixture")
                    for name in ("Instances", "Spline", "Dynamic"):
                        sample = command(call, "track", "Wire"+name, expected="ok")
                        assert sample["provider"] == name.lower() and sample["samples"] >= 3, sample
                    fixture(call, "gesture_fixture")
                    bound = command(call, "plan", "track WireGesturePanel; traverse @watch; "
                                    "shape; do IA_Move --value=0,0 --seconds .1", expected="completed")
                    panel = bound["rows"][0]
                    assert panel["provider"] == "dynamic" and panel["samples"] >= 8, panel
                    assert panel["basis"] == "vertices"
                    watch = bound["rows"][0]["watch"]
                    assert bound["rows"][2]["watch"] == watch
                    assert bound["rows"][3]["release_tick"] > bound["rows"][3]["press_tick"]
                    trials = command(call, "experiment", "--watch", watch, "--hold", "LeftMouseButton",
                                     "--undo", "Z", "--gestures", "right,up", "--profile", expected="completed")
                    assert trials["client"]["requests"] == 3, trials
                    changed = [r for r in trials["rows"] if r.get("mark", "").startswith("m1_")]
                    assert len(changed) == 2 and all(r["world_change"] > 40 for r in changed)
                    assert trials["rows"][-1]["change"] <= 3
                    missed = command(call, "experiment", "--watch", watch, "--hold", "RightMouseButton",
                                     "--undo", "Z", "--gestures", "right", expected="condition_failed")
                    assert not any(r["cmd"] == "key" for r in missed["rows"])
                    partial = command(call, "experiment", "--watch", watch, "--undo", "Z",
                                      "--trial", "stroke 3,0,10 --hold LeftMouseButton",
                                      "--trial", "stroke 3,0,10 --hold RightMouseButton", expected="condition_failed")
                    assert [r["status"] for r in partial["trials"]] == ["changed", "no_effect"], partial
                    assert sum(r["cmd"]=="key" for r in partial["rows"]) == 1
                    branch = command(call, "plan", "shape; if width<0; key J; else; shape; end",
                                     "--watch", watch, expected="completed")
                    assert branch["rows"][2]["skipped"] and "width" in branch["rows"][4]
                    with tempfile.TemporaryDirectory() as folder:
                        path = Path(folder) / "framed panel.png"
                        framing = command(call, "frame", "--watch", watch, "--fill", ".12", "--avoid-pawn",
                                          "--avoid-hud", "--margin", ".05", "--output", str(path), expected="completed")
                        assert framing["rows"][-2]["in_frame"]
                        assert Path(framing["rows"][-1]["path"]) == path and path.read_bytes().startswith(b"\x89PNG")
                    custom = command(call, "experiment", "--watch", watch, "--hold", "LeftMouseButton",
                                     "--undo", "Z", "--ambient", ".1", "--trial", "wait .05; stroke 4,0,15",
                                     "--trial", "stroke 0,4,15", "--weight", "width=-2", "--weight", "height=1",
                                     "--target-range", "world_change=40..500",
                                     expected="completed")
                    assert len(custom["eligible"]) == 2 and custom["replay"] in custom["eligible"]
                    assert custom["rows"][-1]["mark"] == "kept"
                    command(call, "plan", "key Z; wait .25", expected="completed")
                    replay = command(call, "experiment", "--watch", watch, "--hold", "LeftMouseButton",
                                     "--undo", "Z", "--gestures", "up", "--keep-best", "width", expected="completed")
                    assert replay["replay"] == "m1_up" and replay["rows"][-1]["world_change"] > 40
                    command(call, "plan", "key Z; wait .25", expected="completed")
                    assert panel["holes"] == 0 and panel["regions"] == 1
                    command(call, "key", "H", expected="delivered")
                    ring = command(call, "shape", watch, expected="ok")
                    assert ring["holes"] == 1 and "end0_angle" not in ring, ring
                    command(call, "key", "P", expected="delivered")
                    pointed = command(call, "shape", watch, expected="ok")
                    assert pointed["end0_cap"] < panel["end0_cap"] * .25, pointed
                    assert pointed["end1_angle"] > 10, pointed
                    command(call, "key", "B", expected="delivered")
                    def explore(*options, hold="LeftMouseButton", expected="completed"):
                        return command(call, "explore", "--watch", watch, "--hold", hold,
                                       "--undo", "Z", *options, expected=expected)
                    # Occupied anchors require a visibility hit. Keep the collision-free twin above.
                    missed = explore(expected="visibility_miss")
                    assert missed["rows"][0]["visibility_reason"] == "target_no_collision"
                    assert missed["after_input"] is False and [r["cmd"] for r in missed["rows"]] == ["traverse"]
                    assert not missed["trials"] and not missed.get("first_input"), missed
                    command(call, "key", "V", expected="delivered")
                    run = explore()
                    assert len(run["trials"]) == run["verified_recoveries"] == 12, run
                    assert not any(r["cmd"]=="shot" for r in run["rows"])
                    effects = {(r["anchor"],r["direction"]):r["delta"] for r in run["trials"]}
                    assert effects["occupied","right"]["width"] > 40 and effects["occupied","left"]["width"] < -40, effects
                    for side, tip in (("left", "tip0"), ("right", "tip1")):
                        delta = effects[side,"up"]
                        # The outer envelope bin can include the adjacent sample (5% of the slope).
                        other = "tip1" if tip == "tip0" else "tip0"
                        assert abs(delta[tip]) > 40 and abs(delta[other]) <= .06*abs(delta[tip]), effects
                        assert abs(delta["end1_cap" if tip=="tip0" else "end0_cap"]) < 2, effects
                    after = command(call, "shape", watch, expected="ok")
                    assert after["width"] == panel["width"] and after["height"] == panel["height"]
                    neutral = explore("--max-trials", "2", "--continue-noop", hold="RightMouseButton")
                    assert [r["status"] for r in neutral["trials"]] == ["no_effect"]*2, neutral
                    assert not any(r["cmd"]=="key" for r in neutral["rows"])
                    command(call, "key", "N", expected="delivered")
                    jitter = explore("--max-trials", "1", "--ambient", ".4", "--ambient-tolerance", ".02",
                                     expected="condition_failed")
                    assert jitter["stop_reason"] == "unstable" and not any(r["cmd"]=="stroke" for r in jitter["rows"])
                    command(call, "key", "N", expected="delivered")
                    command(call, "key", "J", expected="delivered")
                    reverse = explore("--anchors", "0.5,0.5", "--max-trials", "1")
                    assert abs(reverse["trials"][0]["delta"]["height"]) > 40
                    command(call, "gesture", "--watch", watch, "--hold", "LeftMouseButton",
                            "--drag=10,0,20", expected="completed")
                    bad = command(call, "frame", "--watch", watch, "--look-only", "--margin", ".4",
                                  "--avoid-hud", "--avoid-pawn", expected="no_clear_frame")
                    assert bad["frame_recovery"] == "restored", bad
                    print("Reference, contour, directional exploration, no-op and camera recovery PASS")
                    print("Verified gameplay undo, framing, replay and missed gesture protection PASS")
                    fixture(call, "probe_fixture")
                    result = command(call, "probe", "H", "G", "--interval", ".1", "--profile", expected="completed")
                    assert result["client"]["requests"] == 3, result
                    changes = [d for row in result["rows"] for d in row["delta"]]
                    assert any(d.startswith("hidden ") for d in changes), changes
                    assert any(d.startswith("shown ") for d in changes), changes
                    mesh = command(call, "visuals", "--new", expected="ok")["visuals"][0]
                    assert mesh["appeared"]
                    command(call, "track", "--last", expected="ok")
                    if i == 0:
                        stopped = command(call, "probe", "J", "W", "--ticks", "10", expected="sudden_displacement")
                        assert stopped["jump_cm"] > 500
                    else:
                        stopped = command(call, "probe", "K", "W", "--hold", ".3", expected="cursor_opened")
                    assert len(stopped["rows"]) == 1 and "release_tick" in stopped["rows"][0], stopped
                    fixture(call, "buttons")
                    for _ in range(50):
                        time.sleep(.1)
                        ui = call("read", query="ui")
                        if len(ui.get("buttons", [])) >= 2:
                            break
                    labels = command(call, "read", "hud", expected="ok")["labels"]
                    assert {"First", "Second"} <= {label["text"] for label in labels}, labels
                    with tempfile.TemporaryDirectory() as folder:
                        path = Path(folder) / "clean.png"
                        with ThreadPoolExecutor(max_workers=1) as pool:
                            pending = pool.submit(command, call, "shot", "--no-hud", "--width", "320", "--output", str(path), expected="ok")
                            health = pw.local_health(pid)
                            assert health.get("heartbeat") == "recent", health
                            clean = pending.result(timeout=20)
                        assert clean["id"] and call("collect", id=clean["id"])["status"] == "ok"
                        assert clean["method"] == "slate_game_layer_muted"
                        assert Path(clean["path"]) == path and len(path.read_bytes()) > 1500
                    shots = command(call, "plan", "shot one --width 320; wait .1; shot two --width 320",
                                    "--sheet", "2x2", expected="completed")
                    if os.getenv("PAWNWIRE_TEST_OCR") == "1":
                        frame = shots["rows"][0]
                        experiments.recognize([frame], "right")
                        assert frame.get("ocr_region") == "right", frame.get("ocr_error")
                        print("Regional OCR reused sheet frame PASS")
                    for path, width in [(shots["rows"][0]["path"], 320), (shots["sheet"], 640)]:
                        data = Path(path).read_bytes()
                        assert data.startswith(b"\x89PNG") and struct.unpack(">I", data[16:20])[0] == width
                        assert len(data) > 1500
                    assert {"First", "Second"} <= {label["text"] for label in command(call, "read", "hud", expected="ok")["labels"]}
                    print("buttons", ui, "sheet", shots["sheet"], "clean", clean["path"])
                    a, b = ui["buttons"][-2:]
                    if last:
                        command(call, "click", last, expected="stale_widget")
                    last = (a, b)[i]["button"]
                    print(command(call, "click", last, expected="delivered"))
                    counter = call("fixture", command="clicked")["status"]
                    assert counter == str(10**i), counter
                    command(call, "click", last, expected="stale_widget")
            except Exception as exc:
                print("FAILED", repr(exc))
                error = exc
            finally:
                fixture(call, "done")
        previous = state
    if error:
        raise error
    print("Rendered click PASS")


if __name__ == "__main__":
    verify(int(sys.argv[1]))
