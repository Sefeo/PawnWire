# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Observe normal input and a separate, controlled state transition in the warm host."""
import time

from cli import pw
from .live import session, command
from .match_live import finish, lanes, probe, submit, command as play, editor_python, stock
from .peer_state_live import change, setup


def capture(pid):
    with session(pid) as call:
        paths = ["@s/actor(PWSolid):Charge", "@c2/actor(PWSolid):Charge",
                 "@c2/actor(PWGhost):Charge"]
        initial = call("read", query="peer_state", paths=[paths[0]])["values"][0]["value"]
        assert initial != 50
        for fault in (True, False):
            key, reply = submit(call, lanes(call, "@c2 [wait .8]"), paths=paths,
                                tracks=["@s/@c2"], observe_ms=200)
            assert reply["status"] == "running", reply
            if fault:
                probe(call, "state_open", "@c2", actor="PWLooseDoor")
                for value in (50, initial):
                    change(call, "Charge", value, actor="PWSolid")
                    deadline = time.monotonic() + 0.35
                    while time.monotonic() < deadline:
                        row = call("read", query="peer_state", paths=[paths[1]])
                        if any(p.get("value") == value for p in row.get("values", [])):
                            break
                    else:
                        raise AssertionError(row)
            result = finish(call, key)
            print({k: result.get(k) for k in ("status", "state", "ran_ms", "join_ms", "diagnostics", "trace_rows")})
            assert result["status"] == "completed"
            assert bool(result.get("diagnostics", {}).get("dropped_calls")) == fault
            assert result["ran_ms"] >= result["join_ms"] + 200
            for series in result["state"]:
                if series["path"] in paths[:2]:
                    assert [p.get("value") for p in series["points"]] == ([initial, 50, initial] if fault else [initial])
            assert any(p.get("reason") or p.get("unavailable") for s in result["state"] for p in s["points"])


def timing(call):
    engine = stock()
    old = float(editor_python(engine, "import unreal\nunreal.SystemLibrary.get_console_variable_float_value('t.MaxFPS')"))
    def configure(cap, scale):
        return float(editor_python(engine, f"""import unreal
worlds = unreal.EditorLevelLibrary.get_pie_worlds(True)
unreal.SystemLibrary.execute_console_command(None, 't.MaxFPS {cap}')
for w in worlds:
    unreal.GameplayStatics.set_global_time_dilation(w, {scale})
unreal.GameplayStatics.get_global_time_dilation(worlds[-1])"""))
    try:
        for cap in (30,60):
            for scale in (1,.5):
                assert configure(cap,scale)==scale
                result = command(call,"observe","--peer","@c2","--trial",
                                 "do IA_Move --value=0,1 --seconds .25",expected="completed")
                lane = result["lanes"][0]
                print(cap,scale,lane["ticks"],lane["simulation_s"],result["join_ms"])
                assert .25 <= lane["simulation_s"] <= .25 + lane["max_step_s"] + 1e-6
                assert result["input_released"] and result["cleanup"]
    finally:
        configure(old,1)


def verify(pid):
    with session(pid) as call:
        values=["pawn:JumpCurrentCount","pawn:bWasJumping","pawn:bPressedJump","ps:Score"]
        print("properties",call("read",query="state",paths=values),flush=True)
        result=command(call,"observe","--trial","key SpaceBar","--state","ps:MissingValue",
                       "--preflight",expected="baseline_unavailable")
        assert not result.get("lanes")
        args = ["observe","--trial","key SpaceBar","--state","ps:Score","--settle",".1"]
        print(command(call,*args,"--preflight",expected="ok"))
        result = command(call,*args,expected="completed")
        print("single",pw.render_result(pid,result,pw.parse(args)))
        print([list(row) for row in result["rows"]])
    try:
        for server in ("listen","dedicated"):
            setup(pid, server)
            if server == "listen":
                capture(pid)
            with session(pid) as call:
                args = ["observe","--peer","@c2","--trial","do IA_Move --value=0,1 --seconds .25"]
                refused = command(call,*args,"--state","@c2/actor(PWGhost):Charge",expected="baseline_unavailable")
                assert all("injected_ms" not in l for l in refused["lanes"])
                args += ["--state","actor(PWSolid):Charge","--compare-peers","--settle",".2"]
                command(call,*args,"--preflight",expected="ok")
                result = command(call,*args,expected="completed")
                print(server,pw.render_result(pid,result,pw.parse(args)))
                assert result["lanes"][0]["simulation_s"]>=.25
                assert len(result["state"])==(2 if server=="listen" else 3)
                assert all(s["last_sample_ms"]>=result["join_ms"]+200 for s in result["state"])
                assert result["trace"][-1]["@s/@c2"]!=result["trace"][0]["@s/@c2"]
                if server=="listen":
                    timing(call)
                    tap=command(call,"observe","--peer","@c1","--trial",
                                "do IA_Move --value=0,1 --tap",expected="completed")
                    assert tap["trace_rows"]>=2
                    assert tap["trace"][-1]["@s/@c1"]!=tap["trace"][0]["@s/@c1"]
                    print("tap",tap["trace_rows"],tap["ran_ms"])
                    conflict=lanes(call,"@c2 [key F]")
                    conflict[0]["hold_s"]=.25
                    assert submit(call,conflict)[1]["status"]=="invalid_hold"
    finally:
        play(pid,"play","restart","--any","--single")
