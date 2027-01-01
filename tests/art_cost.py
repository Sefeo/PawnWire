# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Frame cost of --art and of one shot against the same cast without them, on one rendered scene.

Starts its own disposable editor on a WireTest Bridge host built with -WithMCP and closes it.
Frame times and memory come from Unreal's CSV profiler, started and stopped through stock MCP.
Run nothing else that renders while this measures.
py -3 -m tests.art_cost --engine E --host HOST --out NEW_FOLDER [--rounds 10] [--port 18591]
"""
import argparse
import csv
import json
from pathlib import Path
import statistics
import subprocess
import sys
import time

from cli import pw
from tests import report_block
from tests.art_faults_live import launch, ready
from tests.art_recheck_live import Stock
from tests.live import check, command, session

HITCH_MS = 33.3    # Two frames at the 60 fps cap.
TRIM = 6           # Frames at each end, where the profiler's own start and stop calls run.
ARMS = {
    "idle": None,
    "cast": ("plan", "--delta", "off", "key F; wait 3"),
    "art": ("plan", "--delta", "off", "--art", "key F; wait 3"),
    "shot": ("plan", "--delta", "off", "key F; wait .2; shot; wait 2.8"),
}


def others(own):
    """Other editors would share the GPU and the processor."""
    listed = subprocess.run(["tasklist", "/FI", "IMAGENAME eq UnrealEditor.exe", "/FO", "CSV", "/NH"],
                            capture_output=True, text=True).stdout
    return [int(row[1]) for row in csv.reader(listed.splitlines())
            if len(row) > 1 and row[1].isdigit() and int(row[1]) != own]


def console(stock, text):
    stock.python(f"unreal.SystemLibrary.execute_console_command(None, '{text}')")


def profile(stock, folder, work):
    before = set(folder.glob("*.csv"))
    console(stock, "csvprofile start")
    try:
        work()
    finally:
        console(stock, "csvprofile stop")
    deadline, size = time.monotonic() + 30, -1
    while time.monotonic() < deadline:
        time.sleep(.5)
        new = sorted(set(folder.glob("*.csv")) - before)
        if new and new[-1].stat().st_size == size:
            return new[-1]
        size = new[-1].stat().st_size if new else -1
    raise AssertionError("no CSV capture was written")


def frames(path):
    with path.open(encoding="utf8", errors="replace", newline="") as source:
        rows = list(csv.reader(source))
    head = rows[0]
    wanted = [head.index(name) for name in ("FrameTime", "GameThreadTime", "PhysicalUsedMB")]
    out = []
    for row in rows[1:]:
        try:
            out.append(tuple(float(row[i]) for i in wanted))
        except (ValueError, IndexError):    # The repeated header and metadata at the end.
            continue
    return out[TRIM:-TRIM]


def p95(values):
    ordered = sorted(values)
    return ordered[max(0, -(-95 * len(ordered) // 100) - 1)]


def summarise(path):
    rows = frames(path)
    game = [r[1] for r in rows]
    return dict(file=path.name, frames=len(rows), game_p50_ms=round(statistics.median(game), 3),
                game_p95_ms=round(p95(game), 3), game_max_ms=round(max(game), 3),
                frame_p95_ms=round(p95([r[0] for r in rows]), 3),
                hitches=sum(r[0] > HITCH_MS for r in rows), peak_physical_mib=round(max(r[2] for r in rows), 1))


def reset(call):
    command(call, "plan", "--delta", "off", "key G; wait 2", expected="completed")
    time.sleep(3)    # The effect takes about 4.6 s to finish.


def measure(args, out, editor):
    stock = Stock(f"http://127.0.0.1:{args.port}/mcp")
    folder = Path(args.host) / "Saved/Profiling/CSV"
    folder.mkdir(parents=True, exist_ok=True)
    windows = {name: [] for name in ARMS}
    walls = {"describe_ms": [], "shot_ms": []}
    names = list(ARMS)
    with session(editor.pid) as call:
        state = check(call("describe"), "ok")
        assert state["capabilities"]["frame_capture"]
        check(call("fixture", command="art_bench:normal"), "ok")
        # One unmeasured pass of every arm, so shader and asset loading stay out of the numbers.
        for name in names:
            reset(call)
            if ARMS[name]:
                command(call, *ARMS[name], expected="completed")
        for turn in range(args.rounds):
            for name in names[turn % 4:] + names[:turn % 4]:
                reset(call)
                arm = ARMS[name]

                def work():
                    if not arm:
                        time.sleep(3.3)
                        return
                    result = command(call, *arm, expected="completed")
                    if name == "art":
                        kinds = {e["event"] for e in result["art"]["events"]}
                        assert {"montage_start", "activated"} <= kinds, result["art"]
                    if name == "shot":
                        assert [r for r in result["rows"] if r["cmd"] == "shot"][0]["path"], result

                row = summarise(profile(stock, folder, work))
                windows[name].append(row)
                print(turn + 1, name, json.dumps(row), flush=True)
        reset(call)
        for _ in range(10):
            for key, argv in (("describe_ms", ("describe",)), ("shot_ms", ("shot",))):
                started = time.perf_counter()
                result = pw.execute(call, pw.parse(argv))
                walls[key].append((time.perf_counter() - started) * 1000)
                assert result["status"] == "ok", result
        shot_size = [result["width"], result["height"]]
    return windows, walls, shot_size


def verify(args):
    out = args.out.resolve()
    out.mkdir(parents=True)
    assert not others(None), "close other Unreal editors before measuring"
    editor, log, _ = launch(args.engine, args.host, "default", out)
    try:
        state = ready(editor)
        time.sleep(20)    # Let shader compilation and streaming settle.
        start = others(editor.pid)
        windows, walls, shot_size = measure(args, out, editor)
        end = others(editor.pid)
    finally:
        try:
            with session(editor.pid) as call:
                call("finish_benchmark", expected_world=call("describe")["world"])
            editor.wait(120)
        except Exception as error:
            print("closing by process id:", error)
            report_block.end_reporter(editor.pid)
            editor.kill()
            editor.wait(60)
    arms = {}
    for name, rows in windows.items():
        arms[name] = dict(
            windows=len(rows), frames=sum(r["frames"] for r in rows),
            game_p95_ms_median=round(statistics.median(r["game_p95_ms"] for r in rows), 3),
            game_p95_ms_range=[min(r["game_p95_ms"] for r in rows), max(r["game_p95_ms"] for r in rows)],
            game_max_ms_median=round(statistics.median(r["game_max_ms"] for r in rows), 3),
            hitches=sum(r["hitches"] for r in rows),
            peak_physical_mib=max(r["peak_physical_mib"] for r in rows))
    summary = dict(rounds=args.rounds, hitch_ms=HITCH_MS, trim_frames=TRIM, map=state.get("map"),
                   other_editors=[start, end], arms=arms,
                   round_trip_ms={k: dict(median=round(statistics.median(v), 1), max=round(max(v), 1))
                                  for k, v in walls.items()},
                   shot_size=shot_size, windows=windows, walls=walls)
    (out / "result.json").write_text(json.dumps(summary, indent=1), "utf8")
    print(json.dumps({k: summary[k] for k in ("arms", "round_trip_ms", "shot_size", "other_editors")}, indent=1))
    return 0 if not start and not end else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", required=True)
    parser.add_argument("--host", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=10)
    parser.add_argument("--port", type=int, default=18591)
    sys.exit(verify(parser.parse_args()))
