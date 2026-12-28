# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Test-only shared PIE pause trial. Run through tests.warm, probe first."""
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time

from cli import clips, pw
from tests.live import check, command, session
from tests.record import rec, wait


def fixture(call, op, expected="ok"):
    return check(call("fixture", command="lab_trial_" + op), expected)


def state(call):
    result = call("fixture", command="lab_trial_state")
    assert result["status"].startswith("{"), result
    return json.loads(result["status"])


def until(call, condition):
    end = time.monotonic() + 5
    while time.monotonic() < end:
        row = state(call)
        if condition(row):
            return row
        time.sleep(.03)
    raise AssertionError(row)


@contextmanager
def play(pid):
    # Warm replaces the Play session, including interrupted holds. No unpause on cleanup.
    with session(pid) as call:
        world = check(call("describe"), "ok")["world"]
    try:
        yield world
    finally:
        with session(pid) as call:
            check(call("finish_benchmark", expected_world=world), "ok")


def held(row):
    print("hold", row, "slipped ticks", row["tick"] - row["completed"], flush=True)
    assert row["debug"] and row["paused"] and not row["lost"] and not row["game"], row
    assert row["pauses"] == 1 and not row["resumes"] and not row["steps"], row
    assert row["tick"] == row["completed"] and row["sim"] == row["now"], row
    assert row["actor"] != "None" and not row["key_down"] and not row["sent"], row
    assert row["silent_debugger_request_may_be_released"]


def probe(pid):
    with play(pid), session(pid) as call:
        fixture(call, "arm")
        fixture(call, "hold")
        before = state(call)
        held(before)
        fixture(call, "resume")
        after = until(call, lambda r: r["tick"] > before["tick"])
        print("release", after)
        assert after["resumes"] == 1 and not after["paused"] and not after["lost"], after
        assert after["now"] > before["now"] and not after["sent"], after


def second_process(pid, world, actor):
    # A fresh interpreter selects the same editor using its own pipe and ticket.
    with session(pid) as call:
        current = check(call("describe"), "ok")
        assert current["world"] == world and current["paused"], current
        before = state(call)
        held(before)
        assert before["actor"] == actor and before["hold_s"] >= 10, before
        value = command(call, "read", current["target"], "grounded,velocity", expected="ok")
        assert isinstance(value["grounded"], bool) and len(value["velocity"]) == 3, value
        mesh, = command(call, "find", "--name", "LabTrialCube", expected="ok")["meshes"]
        shape = command(call, "shape", mesh["handle"], expected="ok")
        assert shape["width"] > 0 and shape["height"] > 0, shape
        # Use the actual capture without a second exported copy or last-shot cache.
        shot = check(pw.dispatch(call, pw.parse(["shot", "--width", "320"])), "ok")
        path = Path(shot["path"])
        print("capture", path.name, shot["width"], shot["height"], flush=True)
        data = path.read_bytes()
        assert data.startswith(b"\x89PNG\r\n\x1a\n") and shot["method"] == "slate_viewport", shot
        print("second pid", os.getpid(), "actor", actor, "grounded", value["grounded"],
              "shape", shape["width"], shape["height"], "png sha256", hashlib.sha256(data).hexdigest())
        after = state(call)
        held(after)
        assert after["actor"] == actor and after["tick"] == before["tick"], after


def camera(row):
    eye, look, fov = row["eye"], row["look"], row["fov"]
    assert len(eye) == len(look) == 3 and all(map(math.isfinite, eye)), row
    assert math.isclose(math.hypot(*look), 1, abs_tol=1e-5) and 0 < fov < 180, row
    return eye, look, fov


def check_long_pause(markers, motion):
    # Frame() writes tick_end before the core ticker notices a changed pause flag.
    # The resume marker can therefore follow the first resumed sample on that tick.
    (_, start, paused_tick, paused_sim), (_, end, resumed_tick, resumed_sim) = markers
    assert end - start >= 180 and resumed_tick in (paused_tick, paused_tick + 1), markers
    before, = [r for r in motion if r["tick"] == paused_tick]
    after, = [r for r in motion if r["tick"] == paused_tick + 1]
    assert before["sim"] == paused_sim and before["t"] <= start, before
    assert after["sim"] > paused_sim and after["t"] - before["t"] >= 180, after
    boundary = after if resumed_tick > paused_tick else before
    assert resumed_sim == boundary["sim"], markers
    for r in motion:
        if start < r["t"] < end:
            assert r is after and r["tick"] == resumed_tick and r["t"] - start >= 180, r
    print("pause tick", paused_tick, "next sample", after["tick"], "gap s", after["t"] - before["t"],
          "resume tick", resumed_tick, "marker minus sample s", end - after["t"])


def inspect_clip(call, key, hold, elapsed, long_hold=False):
    done = wait(call)
    assert done["id"] == key and done["show_command"] == f"./pw.cmd clip show {key}", done
    root = Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Clips"
    folder = root / key
    manifest = clips.load(folder / "manifest.json")
    print("clip", key, "hold", hold, "manifest sha256",
          hashlib.sha256((folder / "manifest.json").read_bytes()).hexdigest(),
          "drops", manifest["drops"], "gaps", manifest.get("gaps"), "every_tick",
          manifest["every_tick_requested"], manifest["every_tick_samples"], flush=True)
    assert manifest["id"] == key and manifest["mode"] == "Manual" and manifest["capture_detail"] == "Full"
    assert not manifest["viewport_keys"] and not (folder / "shared.json").exists()
    assert not manifest["drops"] and not any(manifest.get("gaps", {}).values())
    try:
        assert rec(call, "share")["id"] == key
        clip = clips.Clip(root, key)
        args = pw.parse(["clip", "read", key, "--tracks", "markers,motion"])
        rows = [r for _, r in clip.rows(args)]
        markers = [(r["event"].lower(), r["t"], r["tick"], r["sim"]) for r in rows
                   if r["track"] == "markers" and r["event"].lower() in ("pause", "resume")]
        motion = [r for r in rows if r["track"] == "motion" and r["event"].lower() == "sample"]
        print("markers", markers, "independent hold s", elapsed, "motion samples", len(motion))
        assert motion and len(motion) == manifest["counts"]["motion"]
        assert [m[0] for m in markers] == (["pause", "resume"] if hold else []), markers
        if hold:
            start, end = (m[1] for m in markers)
            assert motion[0]["t"] < start < end < motion[-1]["t"], markers
            print("marker interval s", end-start)
            if long_hold:
                assert end-start >= 180 and elapsed >= 180, markers
                check_long_pause(markers, motion)
                for row in motion:
                    camera(row)
                print("camera samples before/after", camera(motion[0]), camera(motion[-1]))
        ticks = [r["tick"] for r in motion]
        assert ticks == list(range(ticks[0], ticks[-1]+1)), ticks
        summary = clip.summary(pw.parse(["clip", "summarize", key]))
        faults = [r for _, r in summary if r["event"] in ("stuck_candidate", "teleport_candidate")]
        assert not faults, faults
        args = pw.parse(["clip", "coverage", key, "--sources"])
        dense = []
        while True:
            page = clip.source_coverage(args)
            dense.extend(r for r in page["rows"] if "observed_ticks" in r)
            if not page.get("next"):
                break
            args.cursor = page["next"]
        print("every-tick reports", dense, "motion tick range", ticks[0], ticks[-1], "false candidates", faults)
        assert bool(dense) == manifest["every_tick_samples"]
        for source in dense:
            assert source["ranges"] == 1 and not source["unavailable"] and not source["truncated"], source
            assert source["observed_ticks"] == source["last_tick"]-source["first_tick"]+1, source
            assert source["first_tick"] <= ticks[0] and source["last_tick"] >= ticks[-1], source
    finally:
        assert rec(call, "withdraw")["id"] == key
        assert not (folder / "shared.json").exists()


def cli_plan(pid, program):
    # Use the shipping CLI entry point in its own process, with no test transport.
    result = subprocess.run([sys.executable, "cli/pw.py", "--pid", str(pid), "plan", program,
                             "--json", "--no-save"], cwd=Path(__file__).resolve().parents[1],
                            capture_output=True, text=True, encoding="utf8", timeout=30)
    assert result.returncode == 0, (result.stdout, result.stderr)
    receipt = check(json.loads(result.stdout), "completed")
    print(program, {k: receipt[k] for k in ("id", "world", "first_input", "last_intervention",
          "after_input", "held", "paused", "modified", "inherited_modified", "cleanup") if k in receipt},
          [(r["cmd"], r["status"], r.get("tick"), r.get("sim_s")) for r in receipt["rows"]], flush=True)
    return receipt


def editor_memory(pid, phase):
    # Read counters for this editor only, without reconnecting the PawnWire client.
    script = (f"$p = Get-Process -Id {int(pid)} -ErrorAction Stop; "
              "$p.WorkingSet64; $p.PrivateMemorySize64")
    output = subprocess.check_output(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                                     text=True, timeout=5)
    working, private = map(int, output.split())
    assert working > 0 and private > 0, output
    print("editor", pid, phase, "working set bytes", working, "private bytes", private, flush=True)


def clock_twin(pid, hold, product=False, *, long_hold=False):
    assert not long_hold or (product and hold)
    with play(pid) as world:
        key = None
        elapsed = 0
        try:
            with session(pid) as call:
                fixture(call, "product" if product else "arm")
                # Prove the gameplay listener against a real engine plan before
                # re-zeroing it at the isolated fixture completion boundary.
                command(call, "plan", "key Q", expected="completed")
                calibration = state(call)
                print("calibration", calibration)
                assert calibration["downs"] == calibration["ups"] == 1 and not calibration["key_down"]
                assert not rec(call, "status")["summary"].startswith("REC ")
                rec(call, "full")
                start = rec(call, "record")
                key = start["id"]
                print("started manual", key, "world", world, flush=True)
                assert key and start["summary"].startswith("REC Full"), start
                until(call, lambda r: r["tick"] >= calibration["tick"]+8)
                if not product:
                    fixture(call, "hold" if hold else "twin")
            if product:
                if long_hold:
                    editor_memory(pid, "before hold")
                completed = cli_plan(pid, "key E; adapter wait test.fleeting --timeout 2" + ("; hold" if hold else ""))
                event = completed["rows"][1]
                assert completed["world"] == world and completed["cleanup"]
                if hold:
                    end = completed["rows"][-1]
                    assert event["tick"] == end["tick"] and event["sim_s"] == end["sim_s"]
                    assert end["held"] and "debugger" in end["warning"] and end["recovery"]
                    assert completed["after_input"] and completed["first_input"]["step"] == 1
                    assert completed["last_intervention"]["operation"] == "hold" and completed["modified"]
            with session(pid) as call:
                initial = state(call)
                if product:
                    assert event["adapter"]["fields"]["completed"] == initial["completed"], event
                if hold:
                    held(initial)
                else:
                    print("unpaused twin", initial)
                    assert initial["actor"] != "None" and not initial["paused"]
            if hold:
                disconnected = time.monotonic()
                duration = 180 if long_hold else 10
                if long_hold:
                    for at in (0, 60, 120, 175):
                        time.sleep(max(0, disconnected + at - time.monotonic()))
                        editor_memory(pid, f"held +{time.monotonic()-disconnected:.2f}s")
                time.sleep(max(0, disconnected + duration - time.monotonic()))
                child = subprocess.run([sys.executable, "-m", "tests.lab_trial", str(pid), world, initial["actor"]],
                                       cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=30)
                print(child.stdout.decode(errors="replace"), child.stderr.decode(errors="replace"), flush=True)
                assert child.returncode == 0, child.returncode
                elapsed = time.monotonic() - disconnected
                assert elapsed >= duration, elapsed
            with session(pid) as call:
                assert check(call("describe"), "ok")["world"] == world
                if hold:
                    current = state(call)
                    held(current)
                    assert current["actor"] == initial["actor"] and current["tick"] == initial["tick"]
                    if long_hold:
                        assert current["hold_s"] >= duration and current["now"] == initial["now"]
                        assert camera(current) == camera(initial), (initial, current)
                        print("camera unchanged across disconnect", camera(current), flush=True)
                    if not product:
                        fixture(call, "key")
            if product and hold:
                resumed = cli_plan(pid, "resume; key Q")
                assert resumed["cleanup"] and resumed["inherited_modified"] and not resumed["after_input"]
                assert resumed["first_input"]["step"] == 2 and resumed["first_input"]["tick"] == end["tick"]+1
                assert resumed["last_intervention"]["operation"] == "resume" and not resumed["paused"]
            with session(pid) as call:
                final = until(call, lambda r: r["expired_s"] >= 0)
                print("expiry", final, flush=True)
                assert final["expired_s"] >= 1.5 and not final["paused"] and not final["lost"], final
                assert not final["key_down"] and final["downs"] == final["ups"] == int(hold), final
                if hold:
                    assert final["sent"] == (0 if product else 2) and final["resumes"] == 1, final
                    assert final["down_tick"] == initial["completed"]+1 and final["up_tick"] == final["down_tick"]+1
                    if long_hold:
                        editor_memory(pid, "after resume")
        finally:
            if key:
                with session(pid) as call:
                    assert rec(call, "record")["id"] == key
                    inspect_clip(call, key, hold, elapsed, long_hold)


def clock(pid):
    clock_twin(pid, False)
    clock_twin(pid, True)


def interruption(pid, op, reason):
    with play(pid), session(pid) as call:
        fixture(call, "arm")
        if op.startswith("pre_"):
            fixture(call, op[4:])
            fixture(call, "hold", "refused")
        elif op == "nested":
            fixture(call, "nested", "manual_recovery")
        else:
            fixture(call, "hold")
            held(state(call))
            fixture(call, op, "manual_recovery" if op == "repause" else "ok")
        if op == "silent":
            row = state(call)
            held(row)
            assert not row["silent_changed"]
            fixture(call, "resume")
            row = until(call, lambda r: r["tick"] > r["completed"])
            print("accepted silent request limit", row)
            assert not row["paused"] and not row["lost"] and row["resumes"] == 1
            return
        if op == "step":
            until(call, lambda r: r["debug"] and r["tick"] > r["completed"])
        before = state(call)
        fixture(call, "key", "manual_recovery")
        fixture(call, "key", "manual_recovery")
        after = state(call)
        print("interruption", op, after, flush=True)
        assert after["lost"] == reason and after["manual_recovery"] == bool(reason), after
        assert not any(after[k] for k in ("downs", "ups", "sent", "key_down")), after
        assert after["debug"] == (op not in ("pre_game", "pre_pending", "editor", "clear")), after
        assert after["game"] == (op in ("pre_game", "pre_pending", "game")), after
        assert after["paused"] == (op not in ("pre_pending", "editor", "clear")), after
        for name in ("debug", "game", "pauses", "resumes", "steps"):
            assert before[name] == after[name], (before, after)
        if op.startswith("pre_"):
            assert not after["completed"] and after["actor"] == "None", after
        if op in ("pause", "nested", "repause"):
            assert after["pauses"] == 2, after
        if op in ("editor", "restore", "repause"):
            assert after["resumes"] == 1, after
        if op == "step":
            assert after["steps"] == 1 and after["tick"] == after["completed"]+1, after


def external(pid):
    # Each remaining pause needs its own disposable Play, never a forced release.
    # Editor notifications use real PlaySession* methods, not the toolbar.
    # Break and identity loss are simulated observer inputs, not a live debugger.
    matrix = {"pre_game": "", "pre_pending": "", "pre_pause": "", "game": "game",
              "pause": "pause", "nested": "pause", "repause": "pause", "clear": "clear",
              "editor": "resume", "restore": "resume", "step": "step",
              "break": "breakpoint", "session": "session", "silent": ""}
    errors = []
    for op, reason in matrix.items():
        try:
            interruption(pid, op, reason)
            print("external", op, "PASS", flush=True)
        except AssertionError as error:
            print("external", op, "FAIL", repr(error), flush=True)
            errors.append(op)
    assert not errors, errors


def verify(pid, only=None):
    checks = {"probe": probe, "clock": clock, "external": external}
    selected = list(checks) if only is None else only
    assert selected and all(name in checks for name in selected), selected
    for name in selected:
        print(name, "starting", flush=True)
        checks[name](pid)
        print(name, "PASS", flush=True)


if __name__ == "__main__":
    second_process(int(sys.argv[1]), sys.argv[2], sys.argv[3])
