# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Real editor exits while a recording and saves are still being written, in a disposable test host.

Each case is one editor, which records, saves, ends Play and asks the engine to exit (tests/native/Recorder/ExitTrial.inl).
The last editor replays what the others left private. Memory.UsePoison makes a use after free at exit crash every time.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid

from cli.clips import linked
from tests import report_block
from tests.recovery_trial import check_child, require

CASES = ("early", "retry", "stuck", "late", "copy", "travel")
CRASH = ("Fatal error", "Unhandled Exception", "EXCEPTION_", "Assertion failed", "Ensure condition failed")


def files(folder):
    return sorted(p.name for p in folder.iterdir())


def published(folder):
    return folder.is_dir() and files(folder) == ["blocks.bin", "manifest.json"]


def private(folder):
    return folder.is_dir() and "manifest.json" not in files(folder) and "journal.bin" in files(folder)


def editor(exe, project, profile, store, evidence, case):
    log = evidence / (case + ".log")
    env = dict(os.environ, LOCALAPPDATA=str(store), UE_SKIP_UBT_SDK_SETUP="1")
    for key, sub in (("UE-LocalDataCachePath", "DerivedDataCache"), ("UE-ZenDataPath", "Zen/Data")):
        cache = Path(os.environ["LOCALAPPDATA"]) / "UnrealEngine/Common" / sub
        if cache.is_dir():
            env.setdefault(key, str(cache))
    args = [str(exe), str(project), "-DisablePlugins=AIAssistant,ModelContextProtocol,AllToolsets",
            "-nullrhi", "-nocef", "-unattended", "-nosound", "-nosplash", "-NoLiveCoding",
            "-NoSourceControl", "-NoP4", "-NoCrashReports", "-PawnWireTestHost", "-PawnWireMode=" + profile,
            "-PawnWireHistory=Lite", "-PawnWireExitTrial", "-PawnWireExitCase=" + case,
            "-ExecCmds=Memory.UsePoison 1,t.MaxFPS 60", "-abslog=" + str(log), *report_block.FLAGS]
    child = subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        check_child(child, exe)
        code = child.wait(timeout=240)
    finally:
        if child.poll() is None:
            check_child(child, exe)
            report_block.end_reporter(child.pid)
            child.kill()
            child.wait(timeout=15)
    text = log.read_text("utf-8-sig", errors="replace")
    report_block.require_blocked(text, log)
    require(code == 0, f"{case}: editor exit code {code}, see {log}")
    crash = [line for line in text.splitlines() if any(mark in line for mark in CRASH)]
    require(not crash, f"{case}: {crash[:3]}")
    return [line[line.index("PW_EXIT ") + 8:] for line in text.splitlines() if "PW_EXIT " in line], text


def seconds(line):
    found = re.match(r"\[[\d.]+-(\d\d)\.(\d\d)\.(\d\d):(\d{3})\]", line)
    return int(found[1]) * 3600 + int(found[2]) * 60 + int(found[3]) + int(found[4]) / 1000


def check(case, profile, clips, lines, text, new):
    ids = dict(line.split(" ", 1) for line in lines if line.split(" ", 1)[0] in ("manual", "pending", "tail"))
    require(f"requesting case={case} play=0 recording=0" in lines, f"{case}: no exit after Play")
    manual, pending, tail = ids["manual"], ids["pending"], ids["tail"]
    require(set(new) == {manual, pending, tail}, f"{case}: folders {new} for {ids}")
    receipts = {}
    for line in lines:
        found = re.match(r"receipt (\w+) published=(\d) error=(\S*) private=(\d)$", line)
        if found:
            receipts.setdefault(found[1], []).append((found[2] == "1", found[3], found[4] == "1"))
    require(all(len(v) == 1 for v in receipts.values()), f"{case}: duplicate completion {receipts}")

    log = text.splitlines()
    def at(mark):
        found = [i for i, line in enumerate(log) if mark in line]
        require(found, f"{case}: no line with {mark}")
        return found[0]

    warnings = [line[line.index("PawnWire:"):] for line in log if "Warning: PawnWire:" in line]
    order = [line for line in lines if line.startswith(("Bridge ", "Recorder "))]
    late = case == "late"
    names = ("Bridge", "Recorder") if profile == "Both" else ("Recorder",)
    require([line for line in order if " stopped objects=" in line]
            == [f"{name} stopped objects={0 if late else 1}" for name in names], f"{case}: stops {order}")
    require(f"Recorder unload stopped={0 if late else 1} objects=0" in order, f"{case}: unload {order}")

    exit_line = at("Engine exit requested (reason: Win RequestExit)")
    if case != "early":
        for clip in (manual, pending):
            require(at(f"PW_EXIT receipt {clip}") > exit_line, f"{case}: {clip} was not waiting at exit")
            if late:
                require(at(f"PW_EXIT receipt {clip}") > at("PW_EXIT Recorder unload"), f"{case}: {clip} not late")
    drain = seconds(log[at("PW_EXIT Recorder stopped")]) - seconds(log[exit_line])
    result = dict(ids=ids, order=order, warnings=warnings, exit_to_stopped_s=round(drain, 3),
                  files={k: files(clips / v) for k, v in ids.items() if (clips / v).is_dir()})
    good = [(True, "", False)]
    for clip in (tail,) if case == "stuck" else (manual, pending, tail):
        require(published(clips / clip), f"{case}: {clip} not published: {result['files']}")
        require(receipts.get(clip) == good, f"{case}: receipt {clip} {receipts.get(clip)}")
    if case == "stuck":
        # The save was all written and checkpointed, so it keeps its files as the recording does.
        for clip in (manual, pending):
            require(private(clips / clip), f"{case}: {clip} {result['files']}")
            require(receipts.get(clip) == [(False, "publication_blocked", True)], f"{case}: {receipts}")
            found = [line for line in warnings if clip in line]
            require(len(found) == 1 and "publication_blocked" in found[0] and "private checkpoints were kept" in found[0],
                    f"{case}: {clip} reported as {found}")
    else:
        require(not warnings, f"{case}: {warnings}")
    require(drain < 8, f"{case}: exit took {drain:.1f} s")
    require(not list(clips.glob("*/shared.json")), f"{case}: unexpected grant")
    return result


def check_copy(lines, text, new):
    """The copy of recent history goes after each normal end of Play, the second time while the editor closes."""
    wanted = ["copy default=0", "copy made=1", "copy ended left=0 protecting=1", "copy made=1", "copy closing present=1"]
    require([line for line in lines if line.startswith("copy ")] == wanted, f"copy: {lines}")
    require("Recorder stopped objects=1" in lines, f"copy: {lines}")
    require(not new, f"copy: left {new}")
    require("Warning: PawnWire:" not in text, "copy: unexpected warning")
    return {}


def check_travel(lines, text, new):
    """A map change closes one copy, which goes within its 30 s window while Play continues with another."""
    found = [line for line in lines if line.startswith("copy ")]
    age = re.fullmatch(r"copy expired left=0 new=1 seconds=(\d+)", found[2]) if len(found) == 4 else None
    require(age and 20 <= int(age[1]) <= 40 and found[:2] == ["copy made=1", "copy travelled old=1 protecting=1"]
            and found[3] == "copy ended left=0 protecting=1", f"travel: {lines}")
    require(not new and "Warning: PawnWire:" not in text, f"travel: left {new}")
    return dict(expired_s=int(age[1]))


def run(engine, host, cases=CASES):
    host = Path(host).absolute()
    require(host == host.resolve() and host.parent == Path.home() / "Documents/Codex/PW160", "wrong host")
    project = host / "WireTest.uproject"
    plugin = host / "Plugins/PawnWire"
    stamp = json.loads((plugin / "profile.json").read_text("utf-8-sig"))
    profile = stamp["profile"]
    marker = plugin / "Source/PawnWireRecorder/Private/TestHost.marker"
    require(stamp.get("testHost") is True and profile in ("Recorder", "Both")
            and marker.read_text("utf-8-sig").strip() == "Disposable test host", "not a recorder test host")
    exe = Path(engine).resolve() / "Engine/Binaries/Win64/UnrealEditor.exe"
    token = uuid.uuid4().hex
    store = host / ("Exit-" + token)
    clips = store / "PawnWire/Clips"
    clips.mkdir(parents=True)
    evidence = host.parent / ("exit-" + token)
    evidence.mkdir()
    for path in (project, marker, exe, store, clips, evidence):
        require(path.resolve(strict=True) == path and not linked(path), f"unsafe path {path}")
    print(evidence, flush=True)
    summary = dict(profile=profile, engine=str(engine), store=str(store), cases={})
    try:
        for case in cases:
            before = {p.name for p in clips.iterdir()}
            lines, text = editor(exe, project, profile, store, evidence, case)
            new = sorted({p.name for p in clips.iterdir()} - before)
            summary["cases"][case] = dict(lines=lines)
            copies = dict(copy=check_copy, travel=check_travel).get(case)
            summary["cases"][case].update(copies(lines, text, new) if copies
                                          else check(case, profile, clips, lines, text, new))
            print("PASS", case, flush=True)
        if "stuck" not in cases:
            return evidence
        lines, text = editor(exe, project, profile, store, evidence, "verify")
        replayed = {}
        for line in lines:
            found = re.match(r"replay (\w+) playable=(\d) seals=(\d+) records=(\d+) bytes=(\d+) size=(\d+) press=(\d)$",
                             line)
            if found:
                replayed[found[1]] = dict(playable=found[2] == "1", seals=int(found[3]), records=int(found[4]),
                                          bytes=int(found[5]), size=int(found[6]), press=int(found[7]))
        summary["replay"] = replayed
        ids = summary["cases"]["stuck"]["ids"]
        found = replayed.get(ids["manual"])
        require(found and found["playable"] and found["seals"] >= 2 and found["bytes"] <= found["size"]
                and not found["press"], f"stuck: private recording does not replay {found}")
        # The save was made in Play, so its journal proves the press (1 is Journal::EPress::Verified).
        found = replayed.get(ids["pending"])
        require(found and found["playable"] and found["bytes"] == found["size"] and found["press"] == 1,
                f"stuck: private save does not replay {found}")
        print("PASS verify", flush=True)
    finally:
        (evidence / "summary.json").write_text(json.dumps(summary, indent=2))
    return evidence


if __name__ == "__main__":
    require(len(sys.argv) >= 3 and set(sys.argv[3:]) <= set(CASES), "use tools/Test-Interruption.ps1 -ExitTrial")
    run(sys.argv[1], sys.argv[2], sys.argv[3:] or CASES)
