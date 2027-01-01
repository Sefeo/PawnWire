# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Faults for the art observers. Each must end cleanly and leave the next plan working.

Starts its own disposable editor, runs PIE through the test host's benchmark and closes it.
The host is a WireTest Bridge build. The default mode also needs -WithMCP.
py -3 -m tests.art_faults_live --engine E --host HOST --mode MODE --out NEW_FOLDER [--port 18591]
Modes: default, no_capture, nullrhi, no_niagara. A destroyed owner during a plan, ending PIE
during a plan and leader pose are covered by tests.art_recheck_live.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import time
import traceback
import uuid

from cli import pw
from tests import report_block
from tests.art_recheck_live import Stock, anchors, spawn_owner
from tests.live import check, command, session

# Listeners are temporary objects, so ask the engine whether anything is still bound.
BOUND = """
burst = [c for c in unreal.GameplayStatics.get_player_character(world, 0).get_components_by_class(unreal.NiagaraComponent)
         if c.get_name() == 'CastBurst'][0]
[burst.on_component_activated.is_bound(), mesh.get_anim_instance().on_montage_started.is_bound()]
"""
REFUSED_STALE = ("stale_actor", "invalid_actor_handle", "stale_mesh", "stale_handle")


def launch(engine, host, mode, out):
    project = (Path(host) / "WireTest.uproject").resolve(strict=True)
    log, truth = out / "editor.log", out / "truth.jsonl"
    render = "-nullrhi" if mode == "nullrhi" else "-RenderOffscreen -ResX=1280 -ResY=720"
    extra = "" if mode == "no_capture" else " -PawnWireScreenshots"
    if mode == "no_niagara":
        # Not enough alone: the host's uproject must keep Niagara unloaded. The log check enforces it.
        extra += " -DisablePlugins=Niagara"
    line = (f'"{Path(engine) / "Engine/Binaries/Win64/UnrealEditor.exe"}" "{project}" {render} '
            "-ini:EditorPerProjectUserSettings:[/Script/UnrealEd.LevelEditorPlaySettings]:"
            "PlayNetMode=PIE_Standalone,PlayNumberOfClients=1,bLaunchSeparateServer=False "
            "-unattended -nosound -nosplash -NoLiveCoding -NoSourceControl -NoP4 "
            f"-PawnWire -PawnWireTestHost -PawnWireDrive -PawnWireSetup -PawnWireBenchmark -PawnWireLifetime=900{extra} "
            f'-abslog="{log}" -PawnWireTruthFile="{truth}" '
            '-ExecCmds="t.MaxFPS 60,Automation RunTests PawnWire.TestHost.Benchmark" '
            '-TestExit="Automation Test Queue Empty" ' + " ".join(report_block.FLAGS))
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 0
    editor = subprocess.Popen(line, startupinfo=startup)
    report_block.wait_blocked(editor.pid)
    return editor, log, truth


def ready(editor, timeout=240):
    deadline, last = time.monotonic() + timeout, None
    while time.monotonic() < deadline:
        assert editor.poll() is None, f"editor exited {editor.returncode}"
        time.sleep(3)
        try:
            with session(editor.pid) as call:
                last = call("describe")
            if last["status"] == "ok" and last.get("target") and last.get("actions") \
                    and last.get("grounded") and last.get("benchmark_remaining_s", 0) > 0:
                return last
        except Exception as error:  # No session file yet, or the pipe is not listening.
            last = str(error)
    raise AssertionError(f"not ready: {last}")


class Submitted(Exception):
    pass


def outcome(call, *args):
    """A result, or the CLI's own refusal. Never raises for either."""
    try:
        return pw.execute(call, pw.parse(args))
    except pw.WireError as error:
        return {"status": "refused", "error": str(error)}


def start(call, *args):
    """Submit a CLI plan and return its id while it runs."""
    def hold(op, **kw):
        if op == "collect":
            raise Submitted(kw["id"])
        return call(op, **kw)
    try:
        result = pw.execute(hold, pw.parse(args))
    except Submitted as running:
        return running.args[0]
    raise AssertionError(("the plan did not stay running", result))


def said(result):
    return {k: result[k] for k in ("status", "error", "reason", "step") if k in result}


class Run:
    def __init__(self, pid, truth, mode, port):
        self.pid, self.truth, self.mode = pid, truth, mode
        self.stock = Stock(f"http://127.0.0.1:{port}/mcp") if mode == "default" else None
        self.report, self.failed = {}, []

    def casts(self):
        if not self.truth.exists():
            return 0
        return sum(json.loads(row)["event"] == "montage_start"
                   for row in self.truth.read_text("utf8").splitlines())

    def step(self, name, work, connect=True):
        try:
            if connect:
                with session(self.pid) as call:
                    self.report[name] = work(call)
            else:    # The check opens and drops its own connections.
                self.report[name] = work()
            print("PASS", name, json.dumps(self.report[name]), flush=True)
        except Exception:
            self.failed.append(name)
            print("FAIL", name, traceback.format_exc(), flush=True)

    # The healthy cast every fault must leave behind.
    def healthy(self, call):
        check(call("fixture", command="art_bench:normal"), "ok")
        command(call, "plan", "--delta", "off", "key G; wait 2", expected="completed")
        before = self.casts()
        result = command(call, "plan", "--delta", "off", "--pose", "hand_r",
                         "key F; await fx CastBurst --timeout 2", expected="completed")
        hit = [r for r in result["rows"] if r["cmd"] == "await_event"][0]
        assert hit["n"] == 1 and self.casts() == before + 1, (hit, before, self.casts())
        assert result["pose"]["status"] == "observed" and not result["art"].get("binding_lost"), result
        return "next_plan_completed"

    def refused_without_input(self, call, *args, expected):
        before = self.casts()
        result = outcome(call, *args)
        assert result["status"] in expected, said(result)
        assert self.casts() == before and not result.get("rows"), (said(result), before, self.casts())
        return said(result)

    # Stale handles

    def stale_made_up(self, call):
        self.healthy(call)
        return [self.refused_without_input(call, "plan", "--delta", "off", option, "t00000000-42",
                                           "key F; wait .5", expected=REFUSED_STALE + ("refused",))
                for option in ("--art-owner", "--surface")]

    def stale_destroyed_owner(self, call):
        first = spawn_owner(call)
        second = spawn_owner(call)    # The fixture destroys its previous owner first.
        assert first != second
        refused = [self.refused_without_input(call, "plan", "--delta", "off", "--art-owner", first, *extra,
                                              "key F; wait .5", expected=REFUSED_STALE)
                   for extra in ((), ("--pose", "hand_r", "--attachment", "CastBurst"))]
        found = command(call, "find", "--fx", "CastBurst", expected="ok")
        assert first not in json.dumps(found), found
        return {"refused": refused, "next": self.healthy(call)}

    def stale_after_restart(self, call):
        owner = spawn_owner(call)
        mesh = command(call, "find", "--class", "StaticMeshComponent", "--limit", "1", expected="ok")["meshes"][0]
        world = check(call("describe"), "ok")["world"]
        self.stock.end_play()
        time.sleep(2)
        self.stock.begin_play()
        deadline = time.monotonic() + 60
        while True:
            state = call("describe")
            if state.get("status") == "ok" and state.get("world") not in (None, world) and state.get("grounded"):
                break
            assert time.monotonic() < deadline, state
            time.sleep(1)
        check(call("fixture", command="art_bench:normal"), "ok")
        return {
            "old_owner": self.refused_without_input(
                call, "plan", "--delta", "off", "--art-owner", owner, "key F; wait .5", expected=REFUSED_STALE),
            "old_mesh": self.refused_without_input(
                call, "plan", "--delta", "off", "--surface", mesh["handle"], "key F; wait .5",
                expected=REFUSED_STALE + ("refused",)),
            "old_world": self.refused_without_input(
                call, "--world", world, "plan", "--delta", "off", "--art", "key F; wait .5",
                expected=("session_changed", "refused")),
            "next": self.healthy(call),
        }

    # Cancellation

    def cancel(self, call, options, steps):
        self.healthy(call)
        command(call, "plan", "--delta", "off", "key G; wait 2", expected="completed")
        idle = self.stock.python(BOUND)
        run = start(call, "plan", "--delta", "off", *options, steps)
        time.sleep(.4)
        armed = self.stock.python(BOUND)
        result = call("control", command="cancel", id=run)
        assert result["status"] == "cancelled", said(result)
        assert call("collect", id=run)["status"] == "cancelled"
        after = self.stock.python(BOUND)
        assert after == idle and not any(idle), (idle, armed, after)
        return {"status": "cancelled", "bound_before_armed_after": [idle, armed, after],
                "next": self.healthy(call)}

    def cancel_held_key(self, call):
        self.healthy(call)
        command(call, "plan", "--delta", "off", "key G; wait 2", expected="completed")
        run = start(call, "plan", "--delta", "off", "--art", "--pose", "hand_r", "key W --seconds 4; wait 1")
        time.sleep(.6)
        result = call("control", command="cancel", id=run)
        assert result["status"] == "cancelled", said(result)
        time.sleep(1)
        first = call("read", fields="pos")["pos"]
        time.sleep(.5)
        second = call("read", fields="pos")["pos"]
        drift = sum((a - b) ** 2 for a, b in zip(first, second)) ** .5
        assert drift < 1, (first, second)
        return {"status": "cancelled", "moved_after_cancel_cm": round(drift, 2), "next": self.healthy(call)}

    def disconnect(self):
        with session(self.pid) as call:
            self.healthy(call)
            command(call, "plan", "--delta", "off", "key G; wait 2", expected="completed")
            idle = self.stock.python(BOUND)
            run = start(call, "plan", "--delta", "off", "--art", "wait 4; key F")
            armed = self.stock.python(BOUND)
            before = self.casts()
        time.sleep(.5)    # The pipe is closed here.
        with session(self.pid) as call:
            receipt = call("collect", id=run)
            after = self.stock.python(BOUND)
            time.sleep(4)
            assert receipt["status"] != "running" and after == idle and self.casts() == before, (receipt, armed, after)
            return {"status": receipt["status"], "bound_armed_after": [armed, after], "next": self.healthy(call)}

    # Private input

    def private(self, call, stimulus):
        self.healthy(call)
        command(call, "plan", "--delta", "off", "key G; wait 2", expected="completed")
        check(call("fixture", command=stimulus), "ok")
        try:
            refused = {}
            expected = ("private_input", "surface_denied", "refused")
            for name, args in (
                    ("art", ("--art",)), ("pose", ("--pose", "hand_r")), ("surface", ("--surface", "player")),
                    ("sheet_crop", ("--sheet", "2x2", "--crop", "auto"))):
                steps = "key F; wait .2; shot" if name == "sheet_crop" else "key F; wait .5"
                refused[name] = self.refused_without_input(
                    call, "plan", "--delta", "off", *args, steps, expected=expected)
            shot = outcome(call, "shot")
            assert shot["status"] in expected and "path" not in shot, said(shot)
            refused["shot"] = said(shot)
            refused["find_fx"] = said(outcome(call, "find", "--fx", "CastBurst"))    # Recorded, not judged.
        finally:
            check(call("fixture", command="private_off"), "ok")
        return {"refused": refused, "next": self.healthy(call)}

    def private_during_plan(self, call):
        self.healthy(call)
        command(call, "plan", "--delta", "off", "key G; wait 2", expected="completed")
        idle, before = self.stock.python(BOUND), self.casts()
        check(call("fixture", command="private_text_delayed"), "ok")
        try:
            result = outcome(call, "plan", "--delta", "off", "--art", "--pose", "hand_r", "wait 1; key F")
            time.sleep(1.5)
            after = self.stock.python(BOUND)
            assert result["status"] == "interrupted" and self.casts() == before and after == idle, (
                said(result), before, self.casts(), after)
        finally:
            check(call("fixture", command="private_off"), "ok")
        return {"result": said(result), "next": self.healthy(call)}

    # Capture denied

    def no_capture(self, call):
        check(call("fixture", command="art_bench:normal"), "ok")
        state = check(call("describe"), "ok")
        assert not state["capabilities"]["frame_capture"], state["capabilities"]
        command(call, "plan", "--delta", "off", "key G; wait 2", expected="completed")
        before = self.casts()
        refused = {}
        for name, args in (("shot", ("shot",)),
                           ("plan_shot", ("plan", "--delta", "off", "--art", "key F; wait .2; shot")),
                           ("sheet_crop", ("plan", "--delta", "off", "--sheet", "2x2", "--crop", "auto",
                                           "--context", "key F; wait .2; shot"))):
            result = outcome(call, *args)
            assert result["status"] in ("capture_disabled", "refused") and "path" not in result \
                and not result.get("sheet"), said(result)
            refused[name] = said(result)
        # Past the CLI's own capability check, the host must refuse too.
        raw = call("submit", test="batch", target=state["target"], id=uuid.uuid4().hex, timeout=5,
                   delta="off", steps=[dict(cmd="shot")])
        assert raw["status"] == "capture_disabled", raw
        refused["raw_submit"] = said(raw)
        assert self.casts() == before, "input was sent"
        surface = command(call, "plan", "--delta", "off", "--surface", "player", "wait .1", expected="completed")
        found = command(call, "find", "--fx", "CastBurst", expected="ok")
        assert found["matches"] >= 1 and "before" in surface["surface"], (found, surface)
        return {"refused": refused, "surface": "completed", "find_fx": found["matches"],
                "next": self.healthy(call)}

    # No renderer

    def nullrhi(self, call):
        check(call("fixture", command="art_bench:normal"), "ok")
        state = check(call("describe"), "ok")
        report = {"frame_capture": state["capabilities"]["frame_capture"]}
        command(call, "plan", "--delta", "off", "key G; wait 2", expected="completed")
        before = self.casts()
        for name, args in (("shot", ("shot",)),
                           ("sheet_crop", ("plan", "--delta", "off", "--sheet", "2x2", "--crop", "auto",
                                           "key F; wait .2; shot"))):
            result = outcome(call, *args)
            assert result["status"] in ("unsupported", "rendered_viewport_required", "refused") \
                and "path" not in result and not result.get("sheet"), said(result)
            report[name] = said(result)
        assert self.casts() == before, "input was sent for a refused capture"
        art = command(call, "plan", "--delta", "off", "--art", "key F; wait 1", expected="completed")["art"]
        assert self.casts() == before + 1
        report["art_events"] = sorted({f'{e["event"]} {e["source"]}' for e in art["events"]})
        report["art_bound"] = [c["component"] for c in art.get("components", [])]
        command(call, "plan", "--delta", "off", "key G; wait 2", expected="completed")
        waited = outcome(call, "plan", "--delta", "off", "key F; await fx CastBurst --timeout 2")
        row = waited.get("rows", [{}])[-1]
        report["await_fx"] = dict(said(waited), **{k: row[k] for k in ("note", "late_ms", "n") if k in row})
        assert waited["status"] in ("completed", "event_timeout"), waited
        pose = command(call, "plan", "--delta", "off", "--pose", "hand_r", "wait .5", expected="completed")["pose"]
        report["pose"] = {k: pose.get(k) for k in ("status", "samples", "skipped")}
        surface = outcome(call, "plan", "--delta", "off", "--surface", "player", "wait .1")
        report["surface"] = said(surface)
        report["find_fx"] = command(call, "find", "--fx", "CastBurst", expected="ok")["matches"]
        report["next"] = command(call, "plan", "--delta", "off", "--art", "wait .3", expected="completed")["status"]
        return report

    # A project without Niagara

    def no_niagara(self, call):
        state = check(call("describe"), "ok")
        report = {"art_bench_fixture": call("fixture", command="art_bench:normal")["status"]}
        found = command(call, "find", "--fx", expected="ok")
        report["find_fx"] = {k: found.get(k) for k in ("matches", "truncated", "incomplete")}
        run = start(call, "plan", "--delta", "off", "--art", "wait 1.5")
        time.sleep(.2)
        check(call("fixture", command="montage"), "ok")
        result = call("collect", id=run, block=True)
        assert result["status"] == "completed", result
        art = result["art"]
        report["art_events"] = sorted({e["event"] for e in art["events"]})
        report["art_text"] = pw.art_lines(art)
        assert "montage_start" in report["art_events"] and "none bound" in "\n".join(report["art_text"]), report
        waited = outcome(call, "plan", "--delta", "off", "key F; await fx CastBurst --timeout 1")
        assert waited["status"] == "event_timeout" and "no effect was bound" in waited["rows"][-1]["note"], waited
        report["await_fx"] = waited["rows"][-1]["note"]
        pose = command(call, "plan", "--delta", "off", "--pose", "hand_r", "wait .3", expected="completed")["pose"]
        surface = command(call, "plan", "--delta", "off", "--surface", "player", "wait .1", expected="completed")
        report.update(pose=pose["status"], surface="before" in surface["surface"])
        shot = command(call, "shot", expected="ok")
        report["shot"] = [shot["width"], shot["height"]]
        report["next"] = command(call, "plan", "--delta", "off", "--art", "wait .3", expected="completed")["status"]
        assert state["capabilities"]["pawn_art"]
        return report


def log_problems(log):
    text = log.read_text("utf8", "replace")
    bad = [line for line in text.splitlines()
           if re.search(r"Ensure condition failed|Assertion failed|Fatal error:|LogPawnWire\w*: Error", line)]
    return {"ensure_assert_fatal": len(bad), "lines": bad[:5],
            "condition_failed": text.count("LogAutomationTest: Error: Condition failed"),
            "niagara_mounted": bool(re.search(r"Mounting \w+ plugin Niagara\b", text))}


def verify(args):
    out = args.out.resolve()
    out.mkdir(parents=True)
    editor, log, truth = launch(args.engine, args.host, args.mode, out)
    print("editor pid", editor.pid, "mode", args.mode, flush=True)
    run, world = None, None
    try:
        ready(editor)
        run = Run(editor.pid, truth, args.mode, args.port)
        if args.mode == "default":
            run.step("stale_made_up", run.stale_made_up)
            run.step("stale_destroyed_owner", run.stale_destroyed_owner)
            run.step("cancel_art_pose_wait", lambda c: run.cancel(
                c, ("--pose", "hand_r", "--attachment", "CastBurst"), "await fx CastBurst --timeout 8"))
            run.step("cancel_surface", lambda c: run.cancel(c, ("--art", "--surface", "player"), "wait 3; key F"))
            run.step("cancel_sheet", lambda c: run.cancel(
                c, ("--sheet", "2x2", "--crop", "auto", "--context"), "shot; wait 3; shot"))
            run.step("cancel_held_key", run.cancel_held_key)
            run.step("disconnect", run.disconnect, connect=False)
            run.step("private_text", lambda c: run.private(c, "private_text"))
            run.step("private_console", lambda c: run.private(c, "private_console"))
            run.step("private_during_plan", run.private_during_plan)
            run.step("stale_after_restart", run.stale_after_restart)
        else:
            run.step(args.mode, getattr(run, args.mode))
    finally:
        try:
            with session(editor.pid) as call:
                world = call("describe")["world"]
                call("finish_benchmark", expected_world=world)
            editor.wait(120)
        except Exception as error:
            print("closing by process id:", error)
            report_block.end_reporter(editor.pid)
            editor.kill()
            editor.wait(60)
    problems = log_problems(log)
    summary = dict(mode=args.mode, passed=list(run.report), failed=run.failed, log=problems,
                   exit_code=editor.returncode, report=run.report)
    (out / "result.json").write_text(json.dumps(summary, indent=1), "utf8")
    print("LOG", json.dumps(problems))
    ok = not run.failed and not problems["ensure_assert_fatal"]
    if args.mode == "no_niagara" and problems["niagara_mounted"]:
        print("Niagara was mounted anyway, so the fault was not staged. Use a host without AllToolsets.")
        ok = False
    print(args.mode, "passed" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", required=True)
    parser.add_argument("--host", required=True)
    parser.add_argument("--mode", required=True, choices=["default", "no_capture", "nullrhi", "no_niagara"])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--port", type=int, default=18591)
    sys.exit(verify(parser.parse_args()))
