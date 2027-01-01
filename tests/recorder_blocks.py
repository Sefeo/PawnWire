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

--safety measures the copy of recent history on disk instead: the recording always runs, and only the copy goes off and
on. Its store also holds 600 older clips. Before the blocks the copy runs for two minutes without a break, which shows
whether it keeps up. 15 to 50 minutes. Add --pilot for one minute which only proves that the switch works.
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
import time

from tests import report_block

LIMITS_MS = {"Lite": 0.2, "Full": 0.5}    # The most the recording may add to a frame.
MEMORY = 64 << 20
SETTLE = 30    # Frames dropped at the start of each block, one second of them.
MEMORY_PHASE, CONTROL, MEASURE = 1, 2, 3
CODE = ("world_ms", "sampling_ms", "reports_ms", "save_ms")    # The Recorder's own work on the game thread.
SAFETY_SETTLE = 60      # With --safety, two seconds of six. BlockTrial.inl has the same numbers.
SAFETY_SECONDS = 120    # The shortest unbroken part which can show a growing queue.
COMMIT_S, LAG_S, GROWTH_S, HISTORY = 2.0, 4.0, 0.25, 32 << 20
FIXTURE = "f1c70000"    # Older clips which --safety puts into the store start with this.
FULL_TRACKS = ("motion", "actors", "visuals")    # Rows every Full clip of the single-player trial holds.


def interval(values):
    """The mean and its 95% range. Student's t, close enough from 30 values on."""
    mean, spread = statistics.fmean(values), statistics.stdev(values)
    half = (1.96 + 2.5 / (len(values) - 1)) * spread / math.sqrt(len(values))
    return dict(blocks=len(values), mean_ms=round(mean, 4), low_ms=round(mean - half, 4),
                high_ms=round(mean + half, 4), spread_ms=round(spread, 4))


def pairs(rows, phase, settle=SETTLE):
    """For each pair of blocks: the recording one minus the other, or the second minus the first."""
    blocks = {}
    for row in rows:
        if row["phase"] == phase and row["step"] >= settle:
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
    return [json.loads(clip.read_text(encoding="utf-8-sig")) for clip in clips if not clip.parent.name.startswith(FIXTURE)]


def older_clips(store, clips=600, files=36, size=5600):
    """Clips like those of a store in long use: many small files each, which every scan of the store has to visit."""
    for number in range(clips):
        folder = store / "PawnWire/Clips" / f"{FIXTURE}{number:08x}"
        folder.mkdir(parents=True)
        (folder / "manifest.json").write_text('{"mode": "Fixture"}', encoding="utf-8")
        for part in range(1, files):
            (folder / f"{part:05d}.json").write_bytes(b" " * size)


def proof(rows):
    """Each pair's own evidence of what was switched. Without it there is no result."""
    blocks = {}
    for row in rows:
        if row["phase"] in (CONTROL, MEASURE) and row["step"] >= SAFETY_SETTLE:
            blocks.setdefault((row["phase"], row["pair"], row["half"]), []).append(row)
    for key, block in blocks.items():
        if block[0]["on"]:
            if block[-1]["written"] <= block[0]["written"] or block[-1]["through_us"] <= block[0]["through_us"]:
                raise ValueError(f"no result: nothing was committed in the recording block {key}")
        elif any(len({row[name] for row in block}) != 1 for name in ("jobs", "written", "retired", "through_us")):
            raise ValueError(f"no result: the copy changed in the block without it {key}")


def treatment(rows, controls, measured):
    """Check even the settling frames. The trial also logs one final Done frame."""
    saving = [row for row in rows if row["phase"] == MEMORY_PHASE]
    if len(saving) < (16 if controls == 1 else 125) * 30 or any(
            r["phase"] != MEMORY_PHASE or r["step"] != i or r["on"] != 1 for i, r in enumerate(rows[:len(saving)])):
        raise ValueError("incomplete continuous phase")
    if saving[-1]["retired"] <= saving[0]["retired"] or saving[-1]["stored"] <= 0:
        raise ValueError("no rotation during the continuous phase")
    last = saving[-1]
    if last["jobs"] != last["written"] and not last["skipped"]:
        raise ValueError("unsettled safety job at the end of the continuous phase")
    start = len(saving)
    for phase, count in ((CONTROL, controls), (MEASURE, measured)):
        for pair in range(count):
            for half in range(2):
                block = rows[start:start + 180]
                if len(block) != 180 or any(
                        (r["phase"], r["pair"], r["half"], r["step"]) != (phase, pair, half, step)
                        or r["on"] != block[0]["on"] or r["on"] not in (0, 1) for step, r in enumerate(block)):
                    raise ValueError(f"incomplete pair {pair} of phase {phase}")
                start += 180
    if any(r["phase"] != 4 for r in rows[start:]):
        raise ValueError("unexpected frames after measurement")
    # No new work is allowed in the first control. A late rejection invalidates the snapshot.
    settled = rows[len(saving) + SAFETY_SETTLE]
    if any(settled[key] != last[key] for key in ("jobs", "written", "skipped", "failed")):
        raise ValueError("safety counters changed after the continuous phase")
    proof(rows)
    return saving


def check_saves(folder):
    files = [p for p in (folder / "store/PawnWire/Clips").glob("*/manifest.json")
             if not p.parent.name.startswith(FIXTURE)]
    if len(files) != 2:
        raise ValueError("expected two completed saves")
    for path in files:
        clip = json.loads(path.read_text(encoding="utf-8-sig"))
        data = path.with_name("blocks.bin")
        if (clip.get("schema") != 4 or clip.get("mode") != "Lite" or clip.get("ended_early")
                or clip.get("drops") != 0 or not data.is_file() or not data.stat().st_size):
            raise ValueError(f"incomplete safety trial save in {path.parent.name}")


def unbroken(rows):
    """How well the copy keeps up while nothing switches it."""
    commits, lags, sealed, before = [], [], None, None
    for row in rows:
        if before:
            if row["jobs"] > before["jobs"]:
                sealed = row["now_us"]
            if row["through_us"] > before["through_us"] and sealed is not None:
                commits.append((row["now_us"] - sealed) / 1e6)
                sealed = None
        if row["through_us"]:
            lags.append((row["now_us"] - row["through_us"]) / 1e6)
        before = row
    if len(commits) < 3 or len(lags) < 3:
        raise ValueError("no result: the copy was hardly written in the unbroken part")
    third = len(lags) // 3
    last = rows[-1]
    return dict(seconds=(last["now_us"] - rows[0]["now_us"]) / 1e6, commits=len(commits),
                commit_p95_s=sorted(commits)[int(.95 * len(commits))], commit_max_s=round(max(commits), 3),
                lag_max_s=max(lags),
                lag_growth_s=statistics.median(lags[-third:]) - statistics.median(lags[:third]),
                stored_max_mib=max(row["stored"] for row in rows) / (1 << 20),
                drops=int(last["drops"]), skipped=int(last["skipped"]), failed=int(max(row["failed"] for row in rows)),
                written=int(last["written"]), retired=int(last["retired"]), sharing_conflicts=int(last["conflicts"]),
                write_ms_max=round(max(row["write_ms"] for row in rows), 3),
                retire_ms_max=round(max(row["retire_ms"] for row in rows), 3))


def misses(copy):
    """The limits which the unbroken part did not keep."""
    return [name for name, missed in (
        ("shorter than two minutes", copy["seconds"] < SAFETY_SECONDS), ("commit time", copy["commit_p95_s"] >= COMMIT_S),
        ("lag", copy["lag_max_s"] > LAG_S), ("growing lag", copy["lag_growth_s"] > GROWTH_S),
        ("history files", copy["stored_max_mib"] * (1 << 20) > HISTORY), ("dropped rows", copy["drops"]),
        ("skipped blocks", copy["skipped"]), ("failed copy", copy["failed"])) if missed]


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


def read_frames(folder):
    with (folder / "Blocks.csv").open(encoding="utf8") as stream:
        return [{k: float(v) for k, v in row.items()} for row in csv.DictReader(stream)]


def judge_pilot(folder):
    """One real rotation and both sides of the switch. It measures no cost."""
    log = (folder / "run.log").read_text(encoding="utf8", errors="replace")
    if ("PW_BLOCKS safety=1 pilot=1" not in log or "PW_BLOCKS done pairs=1" not in log or
            "Result={Success} Name={RecorderPeers}" not in log):
        raise ValueError("the pilot did not finish")
    rows = read_frames(folder)
    report_block.require_blocked(log, folder)
    copy = unbroken(treatment(rows, 1, 1))
    if copy["skipped"] or copy["failed"]:
        raise ValueError("pilot lost a safety write")
    for phase in (CONTROL, MEASURE):
        pairs(rows, phase, SAFETY_SETTLE)
    report = dict(pilot=True, copy=copy)
    (folder / "report.json").write_text(json.dumps(report, indent=1), encoding="utf8")
    return report


def judge(folder, expected=None):
    history = history_of(folder)
    if expected and history != expected:
        raise ValueError(f"the trial recorded {history} history, not {expected}")
    if history == "Full":
        full_work(folder)
    limit = LIMITS_MS[history]
    rows = read_frames(folder)
    log = (folder / "run.log").read_text(encoding="utf8", errors="replace")
    done = re.search(r"PW_BLOCKS done pairs=(\d+) peak=(\d+) budget=(\d+)", log)
    seed = re.search(r"PW_BLOCKS seed=(-?\d+)", log)
    if not done or not seed or "Result={Success} Name={RecorderPeers}" not in log or "LLM enabled" not in log:
        raise ValueError("the trial did not finish")
    wanted, peak, budget = map(int, done.groups())
    safety = "PW_BLOCKS safety=1" in log
    settle = SAFETY_SETTLE if safety else SETTLE
    if safety:
        report_block.require_blocked(log, folder)
        if not 30 <= wanted <= 200:
            raise ValueError("wrong number of safety pairs")
        treatment(rows, 30, wanted)
        check_saves(folder)
    control, measured = interval(pairs(rows, CONTROL, settle)), interval(pairs(rows, MEASURE, settle))
    if measured["blocks"] != wanted:
        raise ValueError("pairs are missing")
    kept = [r for r in rows if r["phase"] == MEASURE and r["step"] >= settle]
    on = [r for r in kept if r["on"]]
    collections = {name: sum(int(r["gc"]) for r in kept if bool(r["on"]) == value)
                   for name, value in (("recording", True), ("paused", False))}
    saving = [r for r in rows if r["phase"] == MEMORY_PHASE]
    near_zero = control["low_ms"] <= 0 <= control["high_ms"]
    memory = 0 < peak < MEMORY and 0 < budget < MEMORY
    verdict = ("fail" if not memory else "no_claim" if not near_zero or measured["high_ms"] >= limit else "pass")
    copy = unbroken(saving) if safety else None
    missed = misses(copy) if safety else []
    if safety:    # Its limits were fixed as a gate, so a miss fails. Only a control away from zero is no result.
        verdict = ("fail" if missed or not memory else "no_claim" if not near_zero else
                   "fail" if measured["high_ms"] >= limit else "pass")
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
    if safety:
        report.update(measured="the copy of recent history on disk", copy=copy, missed=missed)
    (folder / "report.json").write_text(json.dumps(report, indent=1), encoding="utf8")
    return report


def pilot_wait(editor, path):
    """Separate readiness and work deadlines. The native trial also times the work before log buffering."""
    for marker, seconds in (("PW_BLOCKS safety=1 pilot=1", 90), ("PW_BLOCKS done pairs=1 ", 60)):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if path.exists() and marker in path.read_text(encoding="utf8", errors="replace"):
                break
            if editor.poll() is not None:
                raise ValueError(f"editor exited before {marker}")
            time.sleep(.1)
        else:
            raise subprocess.TimeoutExpired(marker, seconds)


def run(engine, project, folder, history, single, safety=False, pilot=False):
    folder.mkdir(parents=True, exist_ok=False)
    project = Path(project).resolve()
    store = folder / "store"    # The clips this trial saves stay out of the user's library.
    store.mkdir()
    if safety:
        older_clips(store)
    command = [str(Path(engine) / "Engine/Binaries/Win64/UnrealEditor.exe"), str(project / "WireTest.uproject"),
               "-DisablePlugins=AIAssistant,ModelContextProtocol,AllToolsets", "-RenderOffscreen", "-unattended",
               "-nosound", "-nosplash", "-NoLiveCoding", "-NoSourceControl", "-NoP4", "-LLM", "-FixedSeed",
               "-PawnWireTestHost", "-PawnWirePeerTrial", "-PawnWireBlocks", "-PawnWireMode=Recorder",
               "-PawnWireHistory=" + history, *(["-PawnWireSingle"] if single else []),
               *(["-PawnWireSafety"] if safety else []), *(["-PawnWirePilot"] if pilot else []),
               "-ExecCmds=t.MaxFPS 30,r.VSync 0,r.ScreenPercentage 40,sg.ShadowQuality 0,"
               "sg.GlobalIlluminationQuality 0,sg.ReflectionQuality 0,Automation RunTests PawnWire.TestHost.RecorderPeers",
               "-TestExit=Automation Test Queue Empty", "-abslog=" + str(folder.resolve() / "run.log"), *report_block.FLAGS]
    # The longest trial takes about 25 minutes, and with --safety about 50.
    code = report_block.run(command, dict(os.environ, LOCALAPPDATA=str(store.resolve()), UE_SKIP_UBT_SDK_SETUP="1"),
                            60 if pilot else 4500 if safety else 2400,
                            (lambda editor: pilot_wait(editor, folder / "run.log")) if pilot else None)
    if code:
        raise SystemExit(f"the editor ended with {code}, see {folder / 'run.log'}")
    shutil.copy(project / "Saved/Blocks.csv", folder / "Blocks.csv")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--engine")
    parser.add_argument("--project")
    parser.add_argument("--history", choices=tuple(LIMITS_MS), default="Lite")
    parser.add_argument("--single", action="store_true", help="one standalone player, which Full history needs")
    parser.add_argument("--safety", action="store_true", help="switch the disk copy of recent history, not the recording")
    parser.add_argument("--pilot", action="store_true", help="with --safety, one minute which only proves the switch")
    parser.add_argument("--evidence", type=Path, help="a new folder for the log, the frames and the report")
    parser.add_argument("--judge", type=Path, help="judge a folder again and start nothing")
    args = parser.parse_args()
    if not args.judge:
        if not (args.engine and args.project and args.evidence):
            parser.error("--engine, --project and --evidence, or --judge")
        if args.history == "Full" and not args.single:
            parser.error("--history Full needs --single: two clients sample players as in Lite")
        if args.pilot and not args.safety or args.safety and (args.single or args.history != "Lite"):
            parser.error("--pilot needs --safety, which runs with two clients and Lite history")
        run(args.engine, args.project, args.evidence, args.history, args.single, args.safety, args.pilot)
    if args.pilot:
        report = judge_pilot(args.judge or args.evidence)
    else:
        report = judge(args.judge) if args.judge else judge(args.evidence, args.history)
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
