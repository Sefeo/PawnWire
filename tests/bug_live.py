# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Warm Workshop recording trial. Use the isolated staged game with Keys initially off."""
import os
import json
import tempfile
import time
from pathlib import Path

from cli import clips, pw
from tests import live
from tests.lab_live import batch, key, state
from tests.lab_setup_live import prepare
from tests.record import rec, wait


def read(call, name):
    return live.check(call("adapter", mode="read", name="workshop." + name, args={}), "ok")["fields"]


def verify(pid, only=()):
    healthy = only == ["healthy"]
    delayed = only == ["delayed"]
    with live.session(pid) as call:
        live.command(call, "until", "grounded=true")
        s = state(call)
        print("world", s["world"], s["map"])
        assert not s["capabilities"]["prepare"] and not s["capabilities"]["legacy_setup"]
        if not healthy:
            batch(call, prepare(dict(s, lab_types={"revision": 0})), key("F"), expected_world=s["world"], expected="setup_disabled")
            batch(call, dict(cmd="guard"), key("F"), expected="invalid_batch")
        mode = rec(call, "status")["summary"].split()[0].lower()
        assert mode in ("off", "lite", "full")
        try:
            rec(call, "full")
            rec(call, "keys_off" if healthy else "keys")
            ident = rec(call, "record")["id"]
            try:
                assert read(call, "player")["uses"] == 0 and not read(call, "selection")["selected"]
                result = batch(call, *map(key, "TEF"), expected_world=s["world"])
                spans = [(r["key"], r["press_tick"], r["release_tick"]) for r in result["rows"]]
                print("dispatch", spans)
                assert result["cleanup"] and all(b-a == 3 for _, a, b in spans)
                assert read(call, "selection")["kind"] == "crate"
                if delayed:
                    deadline = time.monotonic() + 10
                    while read(call, "player")["uses"] == 0 and time.monotonic() < deadline:
                        time.sleep(.1)
                assert read(call, "player")["uses"] == (1 if healthy else 2)
            finally:
                assert rec(call, "record")["id"] == ident
                wait(call)
            rec(call, "share")
            try:
                clip = clips.Clip(Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Clips", ident)
                args = pw.parse(["clip", "read", ident, "--tracks", "keys,adapters"])
                rows = [r for _, r in clip.rows(args)]
                edges = [(r["key"], r["event"].lower(), r["tick"]) for r in rows
                         if r["track"] == "keys" and "key" in r]
                facts = [r for r in rows if r["event"] == "fact" and
                         r["data"]["name"] in ("workshop.player", "workshop.selection")]
                print("clip", ident, clip.info["drops"], edges, facts)
                assert clip.info["drops"] == 0
                assert edges == ([] if healthy else [(k,e,t) for k,a,b in spans
                                                    for e,t in (("down",a),("up",b))])
                assert len({(r["data"]["world"], r["data"]["pawn"]) for r in facts}) == 1
                assert all(r["data"]["world"] == s["world"] and r["data"]["peer"] == "standalone" for r in facts)
                initial = {r["data"]["name"]: r["data"]["fields"] for r in facts if r["tick"] < spans[0][1]}
                assert initial["workshop.player"]["tool"] == "press"
                assert initial["workshop.selection"]["selected"] == initial["workshop.selection"]["hovered"] == ""
                assert any(r["data"]["fields"].get("kind") == "crate" for r in facts
                           if spans[1][1] <= r["tick"] < spans[2][1])
                assert {r["data"]["name"] for r in facts if r["data"]["baseline"]
                        and r["tick"] < spans[0][1]} == {"workshop.player", "workshop.selection"}
                uses = [r["data"]["fields"]["uses"] for r in facts if r["data"]["name"] == "workshop.player"]
                assert uses[0] == 0 and uses[-1] == (1 if healthy else 2)
                with tempfile.TemporaryDirectory() as folder:
                    path = Path(folder) / "use.pwdraft.json"
                    info = clips.execute(pw.parse(["clip", "draft", ident, "--output", str(path)]))
                    draft = json.loads(path.read_bytes())
                    print("draft", info)
                    if healthy:
                        assert not draft["presses"] and "keys_unavailable" in info["issues"]
                    else:
                        assert not info["issues"] and [p["key"] for p in draft["presses"]] == list("TEF")
                        assert any(c["field"] == "uses" and c["observed"] == 2 and c["expected"] is None
                                   for c in draft["check_candidates"])
                        press = draft["presses"][-1]
                        observed = next(c for c in draft["check_candidates"] if c["field"]=="uses")
                        times = {"e"+str(r["seq"]):r["t"] for r in facts}
                        delay = max(times[c["event"]] for c in draft["check_candidates"]) - press["up"]["seconds"]
                        assert press["wait_after"] == max(.25, round(delay * 1.5, 6)), press
                        if delayed:
                            ticks = observed["tick"] - spans[-1][1]
                            print("use delay ticks",ticks,"suggested wait",press["wait_after"])
                            assert ticks >= 119 and press["wait_after"] > .25
                        else:
                            assert press["wait_after"] == .25
                        draft.update(review=[], package="/Game/ThirdPerson/Lvl_ThirdPerson")
                        expected = {"uses": 1, "kind": "crate"}
                        draft["check_candidates"] = [dict(c, op="==", expected=expected[c["field"]])
                                                     for c in draft["check_candidates"] if c["field"] in expected]
                        for sample in draft["start_samples"].values():
                            sample["fields"] = {k:v for k,v in sample["fields"].items()
                                                if k in ("uses", "tool", "selected", "hovered")}
                        path.write_text(json.dumps(draft), encoding="utf8")
                        dest = Path(os.environ["PAWNWIRE_OUTPUT_DIR"]) / "use.pw.json"
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        args = pw.parse(["review", str(path), "--output", str(dest)])
                        info = pw.scenarios.guarded.review(args, pw.scenarios.compile_case, pw.parse, pw._compile_plan)
                        assert info["checks"] == 2
            finally:
                rec(call, "withdraw")
        finally:
            rec(call, "keys_off")
            rec(call, mode)
