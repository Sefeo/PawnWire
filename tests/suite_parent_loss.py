# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""External observer for abrupt death of the disposable installed suite worker."""
import _winapi as win
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from tests import report_block


def run(engine, root, out):
    project = root/"WireTest.uproject"
    plugin = root/"Plugins/PawnWire"
    assert project.is_file() and (root/"Plugins/Workshop").is_dir()
    assert json.loads((plugin/"profile.json").read_bytes())["profile"] == "Bridge"
    out.mkdir()
    cases = out/"cases"
    cases.mkdir()
    doc = dict(version=1, steps=["key T --ticks 300", "bind item workshop.selection"],
               checks=[["item.hovered_kind", "==", "crate"]])
    (cases/"hold.pw.json").write_text(json.dumps(doc))
    worker = [sys.executable, "-E", "-B", str(plugin/"CLI/cli/pw.py"), "suite", str(cases),
              "--project", str(project), "--map", "/Game/ThirdPerson/Lvl_ThirdPerson",
              "--engine", str(engine), "--output", str(out/"report")]
    log = root/"Saved/Logs/WireTest.log"
    # UE can truncate the current log in place after copying it to a backup.
    previous = log.read_bytes().splitlines()[0] if log.exists() else None
    opts = dict(stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW, cwd=out)
    with report_block.watched(project) as prove, (out/"worker.log").open("xb") as stream, subprocess.Popen(
            [sys.executable, "-B", "-c", "import time;time.sleep(300)"], **opts) as sentinel:
        # After watched() has added the flags.
        env = dict(os.environ, LOCALAPPDATA=str(out/"store"), WORKSHOP_DOUBLE_USE="0")
        try:
            with subprocess.Popen(worker, env=env, stdout=stream, stderr=subprocess.STDOUT, **opts) as parent:
                handle = None
                try:
                    deadline = time.monotonic()+220
                    while time.monotonic() < deadline and parent.poll() is None:
                        if handle is None:
                            manifests = list((out/"store/PawnWire/Sessions").glob("*.json"))
                            if manifests:
                                assert len(manifests) == 1
                                pid = int(manifests[0].stem)
                                handle = win.OpenProcess(0x100000, False, pid)
                                # The editor dies with the worker below, which must not be reported.
                                prove()
                                report_block.end_reporter(pid)
                        if handle and log.exists():
                            with log.open("rb") as file:
                                header = file.readline().strip()
                                file.seek(max(0, log.stat().st_size-32768))
                                tail = file.read()
                            if header.decode("utf-8-sig").startswith("Log file open,") and header != previous and b"PW14 T down" in tail:
                                assert b"PW14 T up" not in tail
                                break
                        time.sleep(.025)
                    else:
                        raise RuntimeError("held input was not observed")
                    assert win.WaitForSingleObject(handle, 0) == win.WAIT_TIMEOUT
                    begin = time.monotonic()
                    parent.kill()
                    assert parent.wait(5) != 0
                    assert win.WaitForSingleObject(handle, 10000) == win.WAIT_OBJECT_0
                    assert sentinel.poll() is None and not (out/"report/complete").exists()
                    assert not (out/"report/suite.json").exists()
                    print("owned editor", pid, "gone after", round(time.monotonic()-begin, 3),
                          "s, sentinel alive, no final result")
                finally:
                    if parent.poll() is None:
                        parent.kill()
                    if handle is not None:
                        win.CloseHandle(handle)
        finally:
            sentinel.terminate()


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
