# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""A long two-player recording at the busiest rate seen in real clips, saved twice, and what the clips hold.

It starts its own editor on a Recorder Only test host, which tests/native/Recorder/PeerTrial.inl drives: Full
history, on every tick for each player four report rows and one mapped button which flips, a save after the asked
seconds of history and another five seconds later. Run it alone, on an idle machine. A 600 s run takes about
12 minutes. A 20 s pilot shows whether the load is heavy enough. Any lost row fails the run.

py -3 -m tests.long_run --engine E:/UE_5.9 --project PATH --evidence DIR --seconds 20
py -3 -m tests.long_run --engine E:/UE_5.9 --project PATH --evidence DIR
py -3 -m tests.long_run --judge DIR

Unreal's memory tracking makes a save several times slower. --untracked starts the editor without it, to time the
saves, and judges such a folder. The memory peak is then not measured, only the Recorder's own admission count.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from tests import report_block

ROOT = Path(__file__).resolve().parents[1]
BUSIEST = 293          # Rows a second, the busiest rate seen in real clips.
MEMORY = 64 << 20
SECONDS = 600


def client(store, *words):
    """One clip command on the trial's own clips: its reply and the seconds it took."""
    before = time.monotonic()
    done = subprocess.run([sys.executable, "-B", "-m", "cli.pw", "clip", *words, "--json"], cwd=ROOT,
                          env=dict(os.environ, LOCALAPPDATA=str(store.resolve())), capture_output=True,
                          text=True, encoding="utf-8", timeout=600)
    spent = time.monotonic() - before
    if done.returncode:
        raise ValueError(f"clip {words[0]} failed: {(done.stdout + done.stderr)[-600:]}")
    return json.loads(done.stdout), round(spent, 3)


def bookmarks(store, clip):
    times, cursor = [], []
    while True:
        reply, spent = client(store, "read", clip, "--tracks", "markers", "--limit", "15", *cursor)
        times += [row["t"] for row in reply["rows"] if row.get("event") == "bookmark"]
        if "next" not in reply:
            return times, spent
        cursor = ["--cursor", reply["next"]]


def losses(manifest):
    return {track: window["reason"] for track, window in manifest.get("loss_windows", {}).items()}


def read_clip(store, clip, saved_at, marks, seconds):
    folder = store / "PawnWire/Clips" / clip
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8-sig"))
    duration = manifest["duration"]
    rows = sum(manifest["counts"].values())
    shown, show_s = client(store, "show", clip)
    found, read_s = bookmarks(store, clip)
    # Each mark which the window should hold, as seconds from the clip's start.
    expected = [duration - (saved_at - at) for at in marks if at <= saved_at and duration - (saved_at - at) >= 0]
    missing = [round(t, 3) for t in expected if not any(abs(t - seen) <= 1.0 for seen in found)]
    return dict(id=clip, mode=manifest["mode"], duration_s=round(duration, 3),
                requested_s=manifest.get("requested_history_s"), history_reason=manifest.get("history_reason", ""),
                rows=rows, rows_per_second=round(rows / duration, 1), drops=manifest["drops"],
                gaps=manifest.get("gaps", {}), loss_reasons=losses(manifest),
                ended_early=manifest.get("ended_early"),
                size_bytes=sum(p.stat().st_size for p in folder.rglob("*") if p.is_file()),
                marks_expected=len(expected), marks_missing=missing, opens=bool(shown.get("id") == clip),
                show_s=show_s, read_s=read_s)


def failures(report):
    seconds, found = report["seconds"], []
    peaks = [report["peak_admission_mib"]]
    if not report.get("untracked"):
        peaks.append(report["peak_tagged_mib"])
    if any(peak * (1 << 20) >= MEMORY for peak in peaks):
        found.append("memory reached 64 MiB")
    if not all(0 < peak for peak in peaks):
        found.append("the memory peak was not measured")
    for number, clip in enumerate(report["clips"], 1):
        name = f"clip {number}"
        if clip["mode"] != "Full":
            found.append(f"{name} is {clip['mode']} history")
        if clip["duration_s"] < seconds - 1 or clip["history_reason"] == "Memory cap":
            found.append(f"{name} kept {clip['duration_s']} s of {seconds}, {clip['history_reason']!r}")
        # Any lost row fails: at the memory limit the reason reads recording_limit, and names no memory.
        if clip["drops"] or clip["loss_reasons"] or clip["ended_early"]:
            found.append(f"{name} lost rows: {clip['drops']} dropped, {clip['loss_reasons']}, "
                         f"ended early: {clip['ended_early']}")
        if not clip["opens"]:
            found.append(f"{name} did not open")
        if clip["rows_per_second"] < BUSIEST:
            found.append(f"{name} has only {clip['rows_per_second']} rows a second")
        if clip["marks_missing"] or clip["marks_expected"] < 3:
            found.append(f"{name} holds {clip['marks_expected'] - len(clip['marks_missing'])} known marks, "
                         f"missing at {clip['marks_missing']}")
    if "multiplayer" not in report.get("draft_issues", []):
        found.append("the draft does not carry the multiplayer issue")
    return found


def judge(folder, untracked=False):
    log = (folder / "run.log").read_text(encoding="utf8", errors="replace")
    done = re.search(r"PW_LONG done saves=2 peak=(\d+) budget=(\d+)", log)
    start = re.search(r"PW_LONG start seconds=(\d+) reports=(\d+)", log)
    if not done or not start or "Result={Success} Name={RecorderPeers}" not in log:
        raise ValueError("the trial did not finish")
    if untracked and "LLM enabled" in log:
        raise ValueError("memory tracking was on, so this is not an untracked run")
    if not untracked and "LLM enabled" not in log:
        raise ValueError("memory tracking was off. Judge such a run with --untracked")
    seconds, reports = map(int, start.groups())
    marks = [float(at) for at in re.findall(r"PW_LONG mark n=\d+ kept=[\d.]+ at=([\d.]+)", log)]
    saves = re.findall(r"PW_LONG save n=\d+ id=(\w+) kept=([\d.]+) at=([\d.]+)", log)
    took = [float(ms) for ms in re.findall(r"PW_LONG saved n=\d+ ms=([\d.]+)", log)]
    shared = re.findall(r"PW_LONG shared id=\w+ ok=(\d)", log)
    if len(saves) != 2 or shared != ["1", "1"]:
        raise ValueError("two saved and shared clips are needed")
    store = folder / "store"
    clips = [read_clip(store, clip, float(at), marks, seconds) for clip, _, at in saves]
    last = clips[1]
    draft = folder / "long.pwdraft.json"
    draft.unlink(missing_ok=True)
    end = last["duration_s"] - 0.01
    reply, draft_s = client(store, "draft", last["id"], "--from", str(round(max(0, end - 30), 3)),
                            "--to", str(round(end, 3)), "--output", str(draft.resolve()))
    report = dict(seconds=seconds, reports=reports, pilot=seconds < SECONDS,
                  kept_at_save_s=[float(kept) for _, kept, _ in saves], save_ms=took, untracked=untracked,
                  peak_tagged_mib=None if untracked else round(int(done[1]) / (1 << 20), 3),
                  peak_admission_mib=round(int(done[2]) / (1 << 20), 3),
                  clips=clips, draft_issues=reply.get("issues", []), draft_s=draft_s)
    report["failures"] = failures(report)
    report["verdict"] = "fail" if report["failures"] else "pass"
    (folder / "report.json").write_text(json.dumps(report, indent=1), encoding="utf8")
    return report


def run(engine, project, folder, seconds, reports, untracked):
    folder.mkdir(parents=True, exist_ok=False)
    project = Path(project).resolve()
    store = folder / "store"    # The clips this trial saves stay out of the user's library.
    store.mkdir()
    command = [str(Path(engine) / "Engine/Binaries/Win64/UnrealEditor.exe"), str(project / "WireTest.uproject"),
               "-DisablePlugins=AIAssistant,ModelContextProtocol,AllToolsets", "-RenderOffscreen", "-unattended",
               "-nosound", "-nosplash", "-NoLiveCoding", "-NoSourceControl", "-NoP4",
               *([] if untracked else ["-LLM"]), "-FixedSeed",
               "-PawnWireTestHost", "-PawnWirePeerTrial", f"-PawnWireLongRun={seconds}",
               f"-PawnWireLongReports={reports}", "-PawnWireMode=Recorder", "-PawnWireHistory=Full",
               "-ExecCmds=t.MaxFPS 30,r.VSync 0,r.ScreenPercentage 40,sg.ShadowQuality 0,"
               "sg.GlobalIlluminationQuality 0,sg.ReflectionQuality 0,Automation RunTests PawnWire.TestHost.RecorderPeers",
               "-TestExit=Automation Test Queue Empty", "-abslog=" + str(folder.resolve() / "run.log"), *report_block.FLAGS]
    code = report_block.run(command, dict(os.environ, LOCALAPPDATA=str(store.resolve()), UE_SKIP_UBT_SDK_SETUP="1"),
                            seconds + 1800)
    if code:
        raise SystemExit(f"the editor ended with {code}, see {folder / 'run.log'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--engine")
    parser.add_argument("--project")
    parser.add_argument("--seconds", type=int, default=SECONDS, help="history to fill before the first save")
    parser.add_argument("--reports", type=int, default=4, help="changing reports for each player")
    parser.add_argument("--evidence", type=Path, help="a new folder for the log, the clips and the report")
    parser.add_argument("--judge", type=Path, help="judge a folder again and start nothing")
    parser.add_argument("--untracked", action="store_true", help="without Unreal's memory tracking, to time saves")
    args = parser.parse_args()
    if not args.judge:
        if not (args.engine and args.project and args.evidence):
            parser.error("--engine, --project and --evidence, or --judge")
        if not 10 <= args.seconds <= SECONDS:
            parser.error("--seconds takes 10 to 600")
        run(args.engine, args.project, args.evidence, args.seconds, args.reports, args.untracked)
    report = judge(args.judge or args.evidence, args.untracked)
    print(json.dumps(report, indent=1))
    raise SystemExit(report["verdict"] != "pass")


if __name__ == "__main__":
    main()
