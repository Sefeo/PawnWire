# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""The Recorder's frame cost from blocks of one two-client session, on and off in random order.

It starts its own editor on a Recorder Only test host, which tests/native/Recorder/BlockTrial.inl drives, and
judges what that writes. The method and the pass rule are in docs/validation.md. Run it alone, on
an idle machine. It takes 8 to 25 minutes, and more while shaders compile.

The history is Lite or Full, and the saved clips say which one ran. A paused block stops the Recorder's
tick work only. Log lines, ensures, script errors, actor hits, montages and effect events still reach it,
so their cost is not in the difference.

In the two-client session players are sampled as in Lite, whatever the history is called. Full is judged only
where the clips hold the rows which it alone records, so it needs --single: one standalone player who walks
past moving lights.

py -3 -m tests.recorder_blocks --engine E:/UE_5.9 --project PATH --evidence DIR
py -3 -m tests.recorder_blocks --engine E:/UE_5.9 --project PATH --evidence DIR --history Full --single
py -3 -m tests.recorder_blocks --judge DIR
"""
import argparse
import csv
import json
import math
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess

LIMITS_MS = {"Lite": 0.2, "Full": 0.5}    # The most the recording may add to a frame.
MEMORY = 64 << 20
SETTLE = 30    # Frames dropped at the start of each block, one second of them.
MEMORY_PHASE, CONTROL, MEASURE = 1, 2, 3
CODE = ("world_ms", "sampling_ms", "reports_ms", "save_ms")    # The Recorder's own work on the game thread.
FULL_TRACKS = ("motion", "actors", "visuals")    # Rows every Full clip of the single-player trial holds.


def interval(values):
    """The mean and its 95% range. Student's t, close enough from 30 values on."""
    mean, spread = statistics.fmean(values), statistics.stdev(values)
    half = (1.96 + 2.5 / (len(values) - 1)) * spread / math.sqrt(len(values))
    return dict(blocks=len(values), mean_ms=round(mean, 4), low_ms=round(mean - half, 4),
                high_ms=round(mean + half, 4), spread_ms=round(spread, 4))


def pairs(rows, phase):
    """For each pair of blocks: the recording one minus the other, or the second minus the first."""
    blocks = {}
    for row in rows:
        if row["phase"] == phase and row["step"] >= SETTLE:
            blocks.setdefault((row["pair"], row["half"]), []).append(row)
    out = []
    for pair in sorted({p for p, _ in blocks}):
        first, second = blocks.get((pair, 0)), blocks.get((pair, 1))
        if not first or not second or len(first) != len(second):
            raise ValueError(f"incomplete pair {pair} of phase {phase}")
        a, b = (statistics.fmean(r["game_ms"] for r in block) for block in (first, second))
        on = first[0]["on"], second[0]["on"]
        if phase == CONTROL and any(on) or phase == MEASURE and sum(on) != 1:
            raise ValueError(f"wrong switch in pair {pair} of phase {phase}")
        out.append(a - b if on[0] else b - a)
    return out


def manifests(folder):
    clips = (folder / "store/PawnWire/Clips").glob("*/manifest.json")
    return [json.loads(clip.read_text(encoding="utf-8-sig")) for clip in clips]


def history_of(folder):
    """The history mode in the clips which the trial saved: what the Recorder really ran with."""
    modes = {clip.get("mode") for clip in manifests(folder)}
    if len(modes) != 1 or not modes <= set(LIMITS_MS):
        raise ValueError(f"the saved clips do not name one history mode: {sorted(map(str, modes))}")
    return modes.pop()


def full_work(folder):
    """Refuses a run which is called Full and recorded what Lite records. Only Full has visual changes."""
    for clip in manifests(folder):
        missing = [track for track in FULL_TRACKS if not clip.get("counts", {}).get(track)]
        if missing:
            raise ValueError(f"a Full clip has no {', '.join(missing)} rows, so the run did not measure Full")


def judge(folder, expected=None):
    history = history_of(folder)
    if expected and history != expected:
        raise ValueError(f"the trial recorded {history} history, not {expected}")
    if history == "Full":
        full_work(folder)
    limit = LIMITS_MS[history]
    with (folder / "Blocks.csv").open(encoding="utf8") as stream:
        rows = [{k: float(v) for k, v in row.items()} for row in csv.DictReader(stream)]
    log = (folder / "run.log").read_text(encoding="utf8", errors="replace")
    done = re.search(r"PW_BLOCKS done pairs=(\d+) peak=(\d+) budget=(\d+)", log)
    seed = re.search(r"PW_BLOCKS seed=(-?\d+)", log)
    if not done or not seed or "Result={Success} Name={RecorderPeers}" not in log or "LLM enabled" not in log:
        raise ValueError("the trial did not finish")
    wanted, peak, budget = map(int, done.groups())
    control, measured = interval(pairs(rows, CONTROL)), interval(pairs(rows, MEASURE))
    if measured["blocks"] != wanted:
        raise ValueError("pairs are missing")
    kept = [r for r in rows if r["phase"] == MEASURE and r["step"] >= SETTLE]
    on = [r for r in kept if r["on"]]
    collections = {name: sum(int(r["gc"]) for r in kept if bool(r["on"]) == value)
                   for name, value in (("recording", True), ("paused", False))}
    saving = [r for r in rows if r["phase"] == MEMORY_PHASE]
    near_zero = control["low_ms"] <= 0 <= control["high_ms"]
    memory = 0 < peak < MEMORY and 0 < budget < MEMORY
    verdict = ("fail" if not memory else "no_claim" if not near_zero or measured["high_ms"] >= limit else "pass")
    players = re.search(r"PW_BLOCKS players=(\d+)", log)
    report = dict(verdict=verdict, history=history, players=int(players[1]) if players else None,
                  limit_ms=limit, on_minus_off=measured, off_minus_off=control,
                  rows=[clip.get("counts", {}) for clip in manifests(folder)],
                  recorder_code_ms=round(statistics.fmean(sum(r[k] for k in CODE) for r in on), 4),
                  recorder_code_p95_ms=round(sorted(sum(r[k] for k in CODE) for r in on)[int(.95 * len(on))], 4),
                  slowest_save_game_thread_ms=round(max(r["save_ms"] for r in saving), 4),
                  slowest_save_worker_ms=round(max(r["worker_ms"] + r["serialization_ms"] for r in saving), 4),
                  peak_tagged_mib=round(peak / (1 << 20), 3), peak_admission_mib=round(budget / (1 << 20), 3),
                  collections_in_measured_frames=collections, seed=int(seed[1]),
                  game_ms_mean=round(statistics.fmean(r["game_ms"] for r in kept), 3))
    (folder / "report.json").write_text(json.dumps(report, indent=1), encoding="utf8")
    return report


def run(engine, project, folder, history, single):
    folder.mkdir(parents=True, exist_ok=False)
    project = Path(project).resolve()
    store = folder / "store"    # The clips this trial saves stay out of the user's library.
    store.mkdir()
    command = [str(Path(engine) / "Engine/Binaries/Win64/UnrealEditor.exe"), str(project / "WireTest.uproject"),
               "-DisablePlugins=AIAssistant,ModelContextProtocol,AllToolsets", "-RenderOffscreen", "-unattended",
               "-nosound", "-nosplash", "-NoLiveCoding", "-NoSourceControl", "-NoP4", "-LLM", "-FixedSeed",
               "-PawnWireTestHost", "-PawnWirePeerTrial", "-PawnWireBlocks", "-PawnWireMode=Recorder",
               "-PawnWireHistory=" + history, *(["-PawnWireSingle"] if single else []),
               "-ExecCmds=t.MaxFPS 30,r.VSync 0,r.ScreenPercentage 40,sg.ShadowQuality 0,"
               "sg.GlobalIlluminationQuality 0,sg.ReflectionQuality 0,Automation RunTests PawnWire.TestHost.RecorderPeers",
               "-TestExit=Automation Test Queue Empty", "-abslog=" + str(folder.resolve() / "run.log")]
    done = subprocess.run(command, env=dict(os.environ, LOCALAPPDATA=str(store.resolve()), UE_SKIP_UBT_SDK_SETUP="1"),
                          timeout=2400)    # The longest trial takes about 25 minutes.
    if done.returncode:
        raise SystemExit(f"the editor ended with {done.returncode}, see {folder / 'run.log'}")
    shutil.copy(project / "Saved/Blocks.csv", folder / "Blocks.csv")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--engine")
    parser.add_argument("--project")
    parser.add_argument("--history", choices=tuple(LIMITS_MS), default="Lite")
    parser.add_argument("--single", action="store_true", help="one standalone player, which Full history needs")
    parser.add_argument("--evidence", type=Path, help="a new folder for the log, the frames and the report")
    parser.add_argument("--judge", type=Path, help="judge a folder again and start nothing")
    args = parser.parse_args()
    if not args.judge:
        if not (args.engine and args.project and args.evidence):
            parser.error("--engine, --project and --evidence, or --judge")
        if args.history == "Full" and not args.single:
            parser.error("--history Full needs --single: two clients sample players as in Lite")
        run(args.engine, args.project, args.evidence, args.history, args.single)
    report = judge(args.judge) if args.judge else judge(args.evidence, args.history)
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
