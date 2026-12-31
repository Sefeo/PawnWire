# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Drive-only negative admissions and loss of a live key in one fresh Play."""
import json
import os
from pathlib import Path
import time

from tests import live
from tests.bug_live import read
from tests.coverage_live import finished
from tests.lab_live import state, batch, key


def verify(pid, only=()):
    doc = json.loads((Path(os.environ["PAWNWIRE_OUTPUT_DIR"])/"use.pw.json").read_bytes())
    start = dict(doc["start"], project=doc["project"])
    guard = dict(cmd="guard", args=start)
    result = dict(cmd="adapter", name="workshop.player", mode="read", args={}, bind="player")
    with live.session(pid) as call:
        live.command(call, "until", "grounded=true")
        live.check(call("suite_close"), "denied")
        s = state(call)
        assert not s["capabilities"]["prepare"]
        specs = start["contracts"]
        drift = dict(specs, **{"workshop.player":dict(specs["workshop.player"], version=100)})
        for change, reason in [(dict(package="/Game/Other/Lvl_ThirdPerson"), "case_host_mismatch"),
                               (dict(project="Wrong"), "case_host_mismatch"),
                               (dict(contracts=drift), "adapter_changed"),
                               (dict(facts=[["missing.fact", "uses", 0]]), "invalid_start")]:
            batch(call, dict(guard, args=dict(start, **change)), key("T"), result,
                  expected_world=s["world"], expected=reason)
        batch(call, guard, key("T"), result, result, expected_world=s["world"], expected="invalid_prepare")
        assert read(call, "selection")["hovered"] == ""
        folder = Path(os.environ["WORKSHOP_TEST_ROOT"])/"Saved/Logs"
        log = max(folder.glob("PawnWire-*.log"), key=lambda p: p.stat().st_mtime)
        offset = log.stat().st_size
        ident = live.token()
        live.check(call("submit", id=ident, test="batch", expected_world=s["world"], target=s["target"],
                        adapter_revision=s["adapter_revision"], timeout=8,
                        steps=[guard, dict(key("T"), ticks=300), key("E"), result]), "running")
        deadline = time.monotonic()+3
        while not read(call, "selection")["hovered"]:
            assert time.monotonic() < deadline
    with live.session(pid) as call:
        receipt = live.check(finished(call, ident), "disconnected")
        print(receipt)
        assert receipt["cleanup"] and receipt["rows"][1]["viewport_up"] is True
        assert not read(call, "selection")["selected"]
        assert not any("press_tick" in row for row in receipt["rows"][2:])
        deadline = time.monotonic()+3
        while True:
            with log.open("rb") as stream:
                stream.seek(offset)
                edges = stream.read()
            if b"PW14 T up" in edges:
                break
            assert time.monotonic() < deadline
            time.sleep(.05)
        assert edges.count(b"PW14 T up") == 1 and b"PW14 E down" not in edges
