# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Change a game fact during an explicit pre-input wait on the disposable warm host."""
import json
import os
from pathlib import Path
from threading import Timer

from tests import live
from tests.bug_live import read


def verify(pid, only=()):
    root = Path(os.environ["PAWNWIRE_OUTPUT_DIR"])
    marker = Path(os.environ["WORKSHOP_TEST_ROOT"]) / "Saved/DirtyStart.marker"
    assert (marker.parent.parent/"WireTest.uproject").is_file() and not marker.exists()
    doc = json.loads((root/"use.pw.json").read_bytes())
    doc["steps"].insert(1, "wait 1.5")
    case = root / (live.token()+".pw.json")
    case.write_text(json.dumps(doc))
    path = root / (live.token()+".json")
    with live.session(pid) as call:
        live.command(call, "until", "grounded=true")
        assert read(call, "player")["uses"] == 0
        timer = Timer(.55, lambda: marker.touch(exist_ok=False))
        timer.start()
        try:
            report = live.command(call, "case", str(case), "--output", str(path), expected="wrong_start")
            print(path, report)
            assert report["guard_phase"] == "input_check" and report["guard_index"] == 2
            receipt = json.loads(path.read_bytes())
            assert receipt["rows"][0]["status"] == "ok" and receipt["rows"][1]["status"] == "completed"
            assert not receipt.get("first_input") and not any("press_tick" in r for r in receipt["rows"])
            assert read(call, "player")["uses"] == 1 and not read(call, "selection")["selected"]
        finally:
            timer.cancel()
            timer.join()
            marker.unlink(missing_ok=True)
