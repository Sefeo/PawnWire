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
from tools.rehearsal import preserve_engine_caches

FACT_GAP = 0.2    # Seconds without a fact that count as a hole. The game runs at 60 frames a second.


def rows(folder):
    info = clips.load(folder / "manifest.json")
    assert not info["drops"], info["drops"]
    found = {}
    for block in info["blocks"]:
        found.setdefault(block["track"], []).extend(clips.load(folder / block["file"], block["crc"])["rows"])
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
        summary["motion"][name] = sum(begin + .05 < r["sim"] < end - .05 for r in track)
    summary["bare_tracks"] = {track: len(found) for track, found in sorted(bare.items())}
    return faults, summary


def run(engine, project, level):
    project = Path(project).resolve()
    folder = project.parent / "Saved" / f"PawnTrial-{time.strftime('%H%M%S')}"
    folder.mkdir(parents=True)
    log = folder / "game.log"
    command = [str(Path(engine) / "Engine/Binaries/Win64/UnrealEditor.exe"), str(project), level, "-game", "-nullrhi",
               "-unattended", "-nosound", "-nosplash", "-NoLiveCoding", "-NoSourceControl", "-NoP4",
               "-PawnWireHistory=Full", "-PawnWireTestHost", "-PawnWireSnapshotSmoke", "-PawnWirePawnTrial",
               "-ExecCmds=t.MaxFPS 60", f"-abslog={log}"]
    if project.stem == "WireTest":
        command.append("-DisablePlugins=AIAssistant,ModelContextProtocol,AllToolsets")
    env = dict(os.environ, LOCALAPPDATA=str(folder), UE_SKIP_UBT_SDK_SETUP="1")
    preserve_engine_caches(env)
    game = subprocess.Popen(command, env=env)
    try:
        code = game.wait(150)
    except subprocess.TimeoutExpired:
        game.kill()
        game.wait(timeout=30)
        raise SystemExit(f"the game did not finish in 150 s, see {log}") from None
    if code:
        raise SystemExit(f"the game exited with code {code}, see {log}")
    print(folder)
    return folder


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--engine")
    parser.add_argument("--project")
    parser.add_argument("--judge", type=Path)
    parser.add_argument("--map", default="/Game/ThirdPerson/Lvl_ThirdPerson")
    args = parser.parse_args()
    if not args.judge and not (args.engine and args.project):
        parser.error("name --engine and --project, or --judge")
    faults, summary = judge(args.judge or run(args.engine, args.project, args.map))
    for key, value in summary.items():
        print(key, value)
    print("FAIL " + "; ".join(faults) if faults else "PASS")
    raise SystemExit(bool(faults))
