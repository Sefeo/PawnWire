# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""One-shot local comparison on an initialized, installed disposable Workshop."""
from datetime import datetime
import json
from pathlib import Path
import sched
import shutil
import subprocess
import sys
import time


def compare(engine, host, reviewed, control, root):
    cases = root/"cases"
    cases.mkdir()
    shutil.copyfile(reviewed, cases/"a-use.pw.json")
    shutil.copyfile(control, cases/"b-control.pw.json")
    worker = Path(__file__).with_name("installed_suite.py")
    for label, fault in (("before", "1"), ("after", "0")):
        subprocess.run([sys.executable, "-I", "-B", str(worker), str(engine), str(host), str(cases),
                        str(root/label), fault], cwd=root, stdin=subprocess.DEVNULL, timeout=390, check=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    snapshots = [json.loads((root/label/"before.json").read_bytes()) for label in ("before", "after")]
    assert snapshots[0] == snapshots[1]
    print("Matched", len(snapshots[0]), "inputs across launches", datetime.now().astimezone().isoformat())


def main(engine, host, reviewed, control, root):
    assert host.name == "InstalledBoth" and host.parent.name == "59" and (host/"Plugins/Workshop").is_dir()
    root.mkdir()
    # One detached scheduled job. The observer only checks the worker exit.
    due = time.time()+10
    with (root/"night.log").open("xb") as output:
        command = [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--worker", str(due),
                   *map(str, (engine, host, reviewed, control, root))]
        child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                                 cwd=root, creationflags=0x00000008 | subprocess.CREATE_NEW_PROCESS_GROUP)
        print("detached worker", child.pid, "due", datetime.fromtimestamp(due).astimezone().isoformat(), flush=True)
        status = child.wait(810)
    print((root/"night.log").read_text(errors="replace")[-900:])
    raise SystemExit(status)


if __name__ == "__main__":
    if sys.argv[1] == "--worker":
        job = sched.scheduler(time.time, time.sleep)
        job.enterabs(float(sys.argv[2]), 1, compare, argument=tuple(map(Path, sys.argv[3:])))
        job.run()
    else:
        main(*map(Path, sys.argv[1:]))
