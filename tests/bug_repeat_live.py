# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""One reviewed case many times: does a recorded bug stay a test which tells the broken game from the fixed one?

py -3 -m tests.warm bug_repeat_live        30 runs on the broken game and 30 on the fixed one, alternating
py -3 -m tests.warm bug_repeat_live:once   one of each

Run it in the warm editor of a disposable Workshop copy from tests/stage_double_use.py, after bug_live has
recorded the double use and written use.pw.json to PAWNWIRE_OUTPUT_DIR. WORKSHOP_TEST_ROOT names that project.
Every run gets a fresh Play. After its verdict the case runs again in the same Play, where the start is wrong.
"""
import hashlib
import json
import os
from pathlib import Path

from cli import pw
from tests import live
from tests.bug_live import read

RUNS = 30


def fresh_play(pid):
    """The warm session ends Play when asked and starts it again as the session closes."""
    with live.session(pid) as call:
        state = live.check(call("describe"), "ok")
        live.check(call("finish_benchmark", expected_world=state["world"]), "ok")


def one(pid, root, healthy):
    """The case twice in this Play: what it said, whether it sent input and how often the game used the object."""
    rows = []
    with live.session(pid) as call:
        live.command(call, "until", "grounded=true")
        start = read(call, "player")["uses"]
        for _ in range(2):
            path = root / (live.token() + ".json")
            report = pw.execute(call, pw.parse(["case", str(root / "use.pw.json"), "--output", str(path)]))
            receipt = json.loads(path.read_bytes())
            sent = bool(receipt.get("first_input")) or any("press_tick" in row for row in receipt.get("rows", []))
            rows.append(dict(status=report.get("status"), verdict=report.get("verdict"), sent_input=sent,
                             uses=read(call, "player")["uses"], receipt=path.name))
    used = 1 if healthy else 2
    first, again = rows
    wanted = ("completed", "PASS") if healthy else ("assertion_failed", "FAIL")
    return dict(game="fixed" if healthy else "broken",
                told=start == 0 and (first["status"], first["verdict"]) == wanted and first["uses"] == used,
                refused=(again["status"], again["verdict"]) == ("wrong_start", "INCONCLUSIVE")
                        and not again["sent_input"] and again["uses"] == used,
                uses_at_start=start, runs=rows)


def verify(pid, only=()):
    runs = 1 if only == ["once"] else RUNS
    root = Path(os.environ["PAWNWIRE_OUTPUT_DIR"])
    marker = Path(os.environ["WORKSHOP_TEST_ROOT"]) / "Saved/DoubleUse.marker"
    case = hashlib.sha256((root / "use.pw.json").read_bytes()).hexdigest()
    was = marker.exists()
    results = []
    try:
        for number in range(runs):
            for healthy in (False, True):
                if healthy:
                    marker.unlink(missing_ok=True)
                else:
                    marker.parent.mkdir(parents=True, exist_ok=True)
                    marker.write_text("")
                fresh_play(pid)    # The game reads the marker as Play starts.
                row = dict(one(pid, root, healthy), number=number + 1)
                results.append(row)
                print(row["number"], row["game"], "told" if row["told"] else "WRONG",
                      "refused" if row["refused"] else "NOT REFUSED", flush=True)
    finally:
        if was:
            marker.write_text("")
        else:
            marker.unlink(missing_ok=True)
        # Also a run which stopped early leaves what it measured.
        count = lambda game, field: sum(row[field] for row in results if row["game"] == game)
        summary = dict(case_sha256=case, asked=runs, broken_failed=count("broken", "told"),
                       fixed_passed=count("fixed", "told"),
                       wrong_starts_refused=count("broken", "refused") + count("fixed", "refused"), results=results)
        (root / "bug-repeat.json").write_text(json.dumps(summary, indent=1), encoding="utf8")
        print("broken failed", summary["broken_failed"], "fixed passed", summary["fixed_passed"],
              "wrong starts refused", summary["wrong_starts_refused"], "of", runs, runs, 2 * runs)
    assert (summary["broken_failed"], summary["fixed_passed"], summary["wrong_starts_refused"]) == (
        runs, runs, 2 * runs), "see bug-repeat.json"
