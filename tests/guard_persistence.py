# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Keep a disposable game marker across Play restarts, then check a clean twin."""
import os
from pathlib import Path

from tests import live
from tests.bug_live import read


def verify(pid, only=()):
    host = Path(os.environ["WORKSHOP_TEST_ROOT"])
    output = Path(os.environ["PAWNWIRE_OUTPUT_DIR"])
    marker = host/"Saved/DirtyStart.marker"
    assert (host/"WireTest.uproject").is_file() and not marker.exists()
    worlds = set()
    with marker.open("xb") as stream:
        stream.write(b"test")
    try:
        for i in range(3):
            with live.session(pid) as call:
                live.command(call, "until", "grounded=true")
                s = call("describe")
                assert s["world"] not in worlds
                worlds.add(s["world"])
                before = read(call, "player")["uses"]
                assert before == int(i < 2)
                report = live.command(call, "case", str(output/"use.pw.json"),
                                      "--output", str(output/(live.token()+".json")),
                                      expected="wrong_start" if i < 2 else "completed")
                print(s["world"], before, report["status"])
                if i < 2:
                    assert report["guard_index"] == 2 and "first_input" not in report
                    assert not read(call, "selection")["hovered"]
                else:
                    assert report["clean_pass"] is True
                if i == 1:
                    marker.unlink()
                live.check(call("finish_benchmark", expected_world=s["world"]), "ok")
    finally:
        if marker.is_file() and marker.read_bytes() == b"test":
            marker.unlink()
