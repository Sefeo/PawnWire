# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""A single-player clip across a pawn change, read after Unreal has closed. Works on a Both and a Recorder Only host.

tests/native/Recorder/PawnTrial.inl drives the game: the level's own pawn, the other kind (a Character or not),
a focused password box, back again, then the same without an adapter. Clips go to a folder in the project.

py -3 -m tests.recorder_pawns --engine E:/UE_5.9 --project PATH [--map /Game/...]
py -3 -m tests.recorder_pawns --judge FOLDER    a finished run again
"""
import argparse
import os
from pathlib import Path
import re
import subprocess
import time

from cli import clips
from tests import report_block
from tools.rehearsal import preserve_engine_caches

FACT_GAP = 0.2    # Seconds without a fact that count as a hole. The game runs at 60 frames a second.


def rows(folder):
    info = clips.load(folder / "manifest.json")
    assert not info["drops"], info["drops"]
    found = {}
    for block in info["blocks"]:
        found.setdefault(block["track"], []).extend(clips.read_block(folder, block)["rows"])
    return found


def phases(log):
    return [(name, float(at), pawn) for name, at, pawn in re.findall(r"PW_PAWN_PHASE (\S+) ([\d.]+) (\S+)", log)]


def judge(folder):
    """What the two clips must hold. Returns the faults, and a summary for the reader."""
    log = (folder / "game.log").read_text(encoding="utf-8", errors="replace")
    store = folder / "PawnWire/Clips"
    faults, seen = [], phases(log)
    names = [name for name, _, _ in seen]
    if names != ["first", "second", "private", "return", "stop", "bare", "bare_second", "bare_stop"]:
        return ["the trial did not run as planned: %s" % names], {}
    clip = rows(store / re.search(r"PW_PAWN_CLIP ([0-9a-f]{16})", log)[1])
    recorded = clip.get("adapters", [])
    adapters = [r for r in recorded if r["data"]["name"] in ("test.pawn", "test.body")]
    summary = {}
    history = store / re.search(r"PW_PAWN_HISTORY ([0-9a-f]{16})", log)[1]
    if not clips.load(history / "manifest.json").get("pawns") or not rows(history).get("motion"):
        faults.append("rolling save lost the mixed possession history")
    cuts = re.findall(r"PW_PAWN_CUT ([123]) ([0-9a-f]{16})", log)
    if [n for n, _ in cuts] != ["1", "2", "3"]:
        faults.append("missing rolling cuts")
    for n, name in cuts:
        path = store / name
        info = clips.load(path / "manifest.json")
        sample = rows(path)
        summary["cut_" + n] = info.get("pawns", False)
        if info["schema"] != 4 or info.get("pawns", False) != (n != "3") or len(sample.get("motion", [])) != 1:
            faults.append(f"cut {n}: wrong schema or missing Character")
        actions = [clips.read_block(path, b) for b in info["blocks"] if b["track"] == "actions"]
        if n == "1" and len(sample.get("actions", [])) != 1:
            faults.append("first cut lost the throttle edge")
        if n == "2" and (len(actions) != 1 or actions[0]["rows"] or
                         actions[0]["held"] != {"IA_Throttle": [1, 0, 0]} or actions[0]["body_kind"] != "pawn"):
            faults.append("second cut lost the held throttle")
        if n == "3" and actions:
            faults.append("expired car baseline")
    for (name, begin, pawn), (_, end, _) in zip(seen[:4], seen[1:5]):
        # One frame may still belong to the neighbouring phase.
        inside = [r for r in adapters if begin + .05 < r["sim"] < end - .05]
        reports = [r for r in inside if r["event"] == "snapshot"]
        facts = [r for r in inside if r["event"] == "fact"]
        summary[name] = dict(pawn=pawn, reports=len(reports), facts=len(facts))
        wrong = {r["data"]["fields"]["name"] for r in inside} | {r["data"]["pawn"] for r in facts}
        if wrong - {pawn}:
            faults.append(f"{name}: rows name {sorted(wrong)}, not {pawn}")
        if name == "private":
            if reports:
                faults.append(f"private: {len(reports)} reports while a password box had the focus")
        elif len(reports) < 2:
            faults.append(f"{name}: {len(reports)} reports about {pawn}")
        times = [begin, *(r["sim"] for r in facts), end]
        if max(b - a for a, b in zip(times, times[1:])) > FACT_GAP:
            faults.append(f"{name}: facts about {pawn} have a hole or are missing")
    for kind in ("snapshot", "fact"):
        ticks = [r["tick"] for r in adapters if r["event"] == kind]
        if len(ticks) != len(set(ticks)):
            faults.append(f"{kind}: {len(ticks) - len(set(ticks))} ticks were sampled twice")
    bare = rows(store / re.search(r"PW_PAWN_BARE ([0-9a-f]{16})", log)[1])
    # Only what the project's own adapters report may remain. In a project without any, that is nothing.
    others = {r["data"]["name"] for r in recorded} - {"test.pawn", "test.body"}
    left = [r["data"]["name"] for r in bare.get("adapters", []) if r["data"]["name"] not in others]
    if left:
        faults.append(f"adapter rows without an adapter: {left}")
    # What the project's own adapters recorded, for example car.telemetry on the car level.
    summary["other_reports"] = {}
    for r in recorded:
        if r not in adapters:
            key = f"{r['data']['name']} {r['data'].get('fields', {}).get('pawn', r['data']['status'])}"
            summary["other_reports"][key] = summary["other_reports"].get(key, 0) + 1
    summary["motion"] = {}
    for (name, begin, _), (_, end, _) in zip(seen[:-1], seen[1:]):
        track = (bare if name.startswith("bare") else clip).get("motion", [])
        if name == "stop":
            continue
        inside = [r for r in track if r["event"] == "sample" and begin + .05 < r["sim"] < end - .05]
        summary["motion"][name] = len(inside)
        if not inside:
            faults.append(f"{name}: missing motion samples")
        elif any("pos" not in r or "velocity" not in r for r in inside):
            faults.append(f"{name}: incomplete motion samples")
    summary["bare_tracks"] = {track: len(found) for track, found in sorted(bare.items())}
    return faults, summary


def run(engine, project, level, recorder_only=False):
    project = Path(project).resolve()
    folder = project.parent / "Saved" / f"PawnTrial-{time.strftime('%H%M%S')}"
    folder.mkdir(parents=True)
    log = folder / "game.log"
    command = [str(Path(engine) / "Engine/Binaries/Win64/UnrealEditor.exe"), str(project), level, "-game", "-nullrhi",
               "-unattended", "-nosound", "-nosplash", "-NoLiveCoding", "-NoSourceControl", "-NoP4",
               "-PawnWireHistory=Full", "-PawnWireTestHost", "-PawnWireSnapshotSmoke", "-PawnWirePawnTrial",
               "-ExecCmds=t.MaxFPS 60", f"-abslog={log}", *report_block.FLAGS]
    if project.stem == "WireTest":
        command.append("-DisablePlugins=AIAssistant,ModelContextProtocol,AllToolsets")
    env = dict(os.environ, LOCALAPPDATA=str(folder), UE_SKIP_UBT_SDK_SETUP="1")
    preserve_engine_caches(env)
    game = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL)
    report_block.wait_blocked(game.pid)
    try:
        if recorder_only:
            deadline = time.monotonic() + 150
            checked = False
            while game.poll() is None:
                if time.monotonic() >= deadline:
                    raise subprocess.TimeoutExpired(command, 150)
                if (folder / f"PawnWire/Sessions/{game.pid}.json").exists():
                    raise RuntimeError("unexpected Bridge ticket")
                if not checked and log.exists() and "PW_PAWN_PHASE" in log.read_text(errors="ignore"):
                    modules = subprocess.check_output(
                        ["powershell.exe", "-NoProfile", "-Command", f"(Get-Process -Id {game.pid}).Modules.ModuleName"],
                        timeout=10, stdin=subprocess.DEVNULL).lower()
                    if b"unrealeditor-pawnwirerecorder.dll" not in modules or b"unrealeditor-pawnwirebridge.dll" in modules:
                        raise RuntimeError("wrong recorder module set")
                    checked = True
                time.sleep(.2)
            if not checked:
                raise RuntimeError(f"unable to verify the Recorder Only module set, see {log}")
        code = game.wait(150)
    except subprocess.TimeoutExpired:
        report_block.end_reporter(game.pid)
        game.kill()
        game.wait(timeout=30)
        raise SystemExit(f"the game did not finish in 150 s, see {log}") from None
    finally:
        if recorder_only and game.poll() is None:
            report_block.end_reporter(game.pid)
            game.kill()
            game.wait(timeout=30)
    if code:
        raise SystemExit(f"the game exited with code {code}, see {log}")
    print(folder)
    return folder


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--recorder-only", action="store_true")
    parser.add_argument("--engine")
    parser.add_argument("--project")
    parser.add_argument("--judge", type=Path)
    parser.add_argument("--map", default="/Game/ThirdPerson/Lvl_ThirdPerson")
    args = parser.parse_args()
    if not args.judge and not (args.engine and args.project):
        parser.error("name --engine and --project, or --judge")
    faults, summary = judge(args.judge or run(args.engine, args.project, args.map, args.recorder_only))
    for key, value in summary.items():
        print(key, value)
    print("FAIL " + "; ".join(faults) if faults else "PASS")
    raise SystemExit(bool(faults))
