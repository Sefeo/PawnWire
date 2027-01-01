# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Replay the reviewed Workshop case and refuse the resulting dirty start."""
import json
import os
from pathlib import Path

from tests import live
from tests.bug_live import read


def one_error(pid, listed):
    """A guarded case may name the one error its game logs. G logs it, from tests/stage_double_use.py."""
    doc = json.loads((Path(__file__).parent/"fixtures/SuiteFour/1-allowed.pw.json").read_bytes())
    if not listed:
        del doc["allow_errors"]
    case = Path(os.environ["PAWNWIRE_OUTPUT_DIR"]) / (live.token()+".pw.json")
    case.write_text(json.dumps(doc))
    with live.session(pid) as call:
        live.command(call, "until", "grounded=true")
        live.command(call, "case", str(case), "--output", str(case.with_suffix(".run.json")),
                     expected="completed" if listed else "inconclusive")
    receipt = json.loads(case.with_suffix(".run.json").read_bytes())
    print("listed" if listed else "unlisted", receipt["verdict"], receipt.get("verdict_reason"))
    assert receipt["execution_status"] == "completed", receipt
    assert (receipt["verdict"], receipt.get("verdict_reason")) == (
        ("PASS", None) if listed else ("INCONCLUSIVE", "unscoped_error")), receipt
    if listed:    # A pass alone would also come from a game which logged nothing.
        found = receipt["diagnostics"]["allowed"]
        assert [entry["matches"] for entry in found] == [1], found


def verify(pid, only=()):
    if only in (["allowed"], ["unlisted"]):
        return one_error(pid, only == ["allowed"])
    healthy = only == ["healthy"]
    root = Path(os.environ["PAWNWIRE_OUTPUT_DIR"])
    with live.session(pid) as call:
        live.command(call, "until", "grounded=true")
        for repeat in (False, True):
            path = root / (live.token()+".json")
            status = "wrong_start" if repeat else ("completed" if healthy else "assertion_failed")
            report = live.command(call, "case", str(root/"use.pw.json"), "--output", str(path), expected=status)
            receipt = json.loads(path.read_bytes())
            print(path, report["status"], report["verdict"])
            assert read(call, "player")["uses"] == (1 if healthy else 2)
            if repeat:
                assert report["verdict"] == "INCONCLUSIVE" and report["guard_index"] > 0
                assert not receipt.get("first_input") and not any("press_tick" in r for r in receipt["rows"])
            else:
                assert report["verdict"] == ("PASS" if healthy else "FAIL")
                player, = [r for r in receipt["rows"] if r.get("name") == "workshop.player"]
                assert player["fields"]["uses"] == (1 if healthy else 2), player
                assert report["cleanup"] and report["guard_input_tick"] == receipt["first_input"]["tick"]
                assert [r["key"] for r in receipt["rows"] if r["cmd"] == "key"] == list("TEF")
