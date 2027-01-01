# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Repeat the ordinary visible warm startup, stopping on device loss or an inconclusive run."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import time

from tests import report_block, warm


def verdict(log, passed):
    before, play, after = log.partition("PIE: Play in editor total start time")
    def lost(part):
        return "GPU Crashed or D3D Device Removed" in part or "DXGI_ERROR_DEVICE_" in part

    if not play or lost(before) or "PawnWire: installed=Both mode=Both" not in before:
        return "invalid"
    if lost(after):
        return "crash"
    return "clean" if passed else "invalid"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--usual", type=int, choices=range(1, 11), default=10)
    args = parser.parse_args()
    args.out.mkdir(parents=True)
    deadline = time.monotonic() + 1500
    for number in range(1, args.usual + 1):
        if warm.editors(""):
            raise SystemExit("An Unreal editor is already open.")
        start = time.monotonic()
        if deadline - start < 150:
            raise SystemExit("Insufficient time for another launch.")
        cmd = [sys.executable, "-m", "tests.warm", "--open", "--visible", "--engine", args.engine,
               "--project", args.project, "--close", "graphics_live"]
        previous = warm.FOLDER / "launcher.log"
        old_log = previous.stat().st_mtime_ns if previous.exists() else None
        try:
            result = subprocess.run(cmd, capture_output=True, timeout=150)
            output = result.stdout + result.stderr
            passed = result.returncode == 0 and b"PASS graphics_live" in output
        except subprocess.TimeoutExpired as error:
            output = (error.stdout or b"") + (error.stderr or b"")
            passed = False
        (args.out / f"{number}.txt").write_bytes(output)
        if not previous.exists() or previous.stat().st_mtime_ns == old_log:
            raise SystemExit("No new launcher record")
        launcher = previous.read_text(encoding="utf8", errors="replace")
        identity = re.search(r"Testing PIE in WireTest process (\d+)", launcher)
        match = re.search(r"Benchmark editor log=(.+)", launcher)
        path = Path(match[1].strip()) if match else None
        if not identity or not path or path.parent.resolve() != (Path(args.project)/"Saved/Logs").resolve():
            raise SystemExit("Cannot identify this launch")
        pid = int(identity[1])
        if pid in warm.editors(path.name):
            warm.check_owner([pid])
            passed = False
            report_block.end_reporter(pid)
            subprocess.run(["powershell", "-NoProfile", "-Command",
                            f"Stop-Process -Id {pid} -Force -ErrorAction Stop"], check=True, timeout=15)
            if pid in warm.editors(path.name):
                raise SystemExit("The test editor has not closed")
        log = path.read_text(encoding="utf8", errors="replace") if path.is_file() else ""
        evidence = warm.FOLDER / "graphics_live.log"
        row = dict(number=number, result=verdict(log, passed), seconds=round(time.monotonic()-start, 1),
                   log=path.name, pid=pid, samples=evidence.read_text(encoding="utf8")
                   if evidence.exists() and evidence.stat().st_mtime_ns >= previous.stat().st_mtime_ns else None)
        with (args.out / "rows.jsonl").open("a", encoding="utf8") as out:
            print(json.dumps(row), file=out)
        print(number, row["result"], row["seconds"], flush=True)
        if row["result"] != "clean":
            raise SystemExit("Stop and inspect the editor log before any further launch.")


if __name__ == "__main__":
    main()
