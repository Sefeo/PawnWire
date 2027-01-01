# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""A multiplayer match that starts, loses pawns and gains players, in one open test editor.

py -3 -m tests.warm match_live
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import traceback

from cli import peers, pw
from .live import session, check, token
from .record import rec, wait
from .recorder_pawns import rows

ROOT = Path(__file__).resolve().parents[1]


def command(pid, *args):
    """What a person types. Returns the JSON reply."""
    reply = subprocess.run([sys.executable, str(ROOT / "cli/pw.py"), "--pid", str(pid), *args],
                           capture_output=True, text=True, encoding="utf8", timeout=200)
    assert reply.stdout.strip(), reply.stderr
    return json.loads(reply.stdout.strip().splitlines()[-1])


def start(pid, players, server):
    result = command(pid, "play", "restart", "--any", "--players", str(players), "--server", server)
    check(result, "ok")
    assert result["ready"] and len(result["seats"]) == players, result
    time.sleep(.5)    # Spawned pawns settle.
    return result


def seats(call):
    return {n["seat"]: n for n in call("describe")["peers"] if n["seat"]}


def until(call, test, seconds=10):
    end = time.monotonic() + seconds
    while True:
        state = call("describe")
        if test(state):
            return state
        assert time.monotonic() < end, state
        time.sleep(.05)


def probe(call, command, peer="@c1", **kw):
    return check(call("match_probe", command=command, peer=peer, **kw), "ok")


def lanes(call, text, timeout=8):
    """The plan a parallel command sends, with each seat's action handles."""
    nodes = seats(call)
    spec = peers.parallel("parallel skew_ms=1000 { " + text + " }", timeout)
    out = []
    for item in spec["phases"][0]["parallel"]:
        for index, step in enumerate(item["steps"]):
            row = dict(peers.lane(nodes[item["peer"]], step), index=index)
            if item.get("follow_new_pawn"):
                row["follow"] = True
            out.append(row)
    return out


def submit(call, steps, timeout=8, **options):
    params = dict(test="parallel", id=token(), target=call("describe")["target"], lanes=steps,
                  timeout_ms=int(timeout * 1000), observe_ms=options.pop("observe_ms", 200),
                  max_skew_ms=1000, max_late_ms=1000, **options)
    return params["id"], call("submit", **params)


def finish(call, run_id):
    while True:
        result = call("collect", id=run_id)
        if result["status"] != "running":
            return result
        time.sleep(.05)


def hooked(call, hook):
    """Do something to the match while a case is running."""
    def wrapped(op, **kw):
        result = call(op, **kw)
        if op == "submit" and result["status"] == "running":
            hook(call)
        return result
    return wrapped


def motion_case(server, players, moves, within=1000, checks=None, **extra):
    """Each named seat walks, and the server's copy of its pawn is watched."""
    case = dict(version=2, mode="verify", timeout_ms=20000,
                topology=dict(server=server, players=players),
                phases=[dict(id="move", ready_ms=3000, max_skew_ms=1000, max_late_ms=1000, parallel=[
                    dict(peer=peer, steps=[step]) for peer, step in moves.items()])],
                observe=[dict(id=peer[1:], peer="@s", motion=f"pawn({peer})", point="root", NetRole="Authority")
                         for peer in moves],
                checks=checks or [dict(id=peer[1:], track=peer[1:], within_ms=within, displacement_cm_min=5)
                                  for peer in moves], **extra)
    return case


# Gap 1: an ordinary match must not end the run.
def undriven_death(pid):
    start(pid, 2, "dedicated")
    with session(pid) as call:
        run_id, reply = submit(call, lanes(call, "@c1 [do IA_Move --value=0,1 --ticks 90]"))
        check(reply, "running")
        time.sleep(.3)
        probe(call, "kill", "@c2")
        result = check(finish(call, run_id), "completed")
        assert result["input_released"] and result["cleanup"], result
        # The seat stays while its player has no pawn, and only that seat is not ready.
        rows = seats(call)
        assert set(rows) == {"@c1", "@c2"} and rows["@c2"]["reason"] == "no_pawn", rows
        run_id, reply = submit(call, lanes(call, "@c1 [do IA_Move --value=0,-1 --ticks 10]"))
        check(reply, "running")
        check(finish(call, run_id), "completed")


# Gap 3: one player on a listen server is a session.
def one_player_listen(pid):
    start(pid, 1, "listen")
    with session(pid) as call:
        state = call("describe")
        assert state["ready"] and state["server"] == "listen", state
        result = peers.run(call, motion_case("listen", 1, {"@c1": "do IA_Move --value=0,1 --ticks 30"}))
        check(result, "completed")
        assert result["verdict"] == "PASS", result


# Gap 5: a motion check longer than three seconds, with four clients.
def long_motion(pid):
    start(pid, 4, "dedicated")
    with session(pid) as call:
        moves = {f"@c{i}": f"do IA_Move --value={x},{y} --ticks 30"
                 for i, (x, y) in enumerate(((1, 0), (-1, 0), (0, 1), (0, -1)), 1)}
        result = peers.run(call, motion_case("dedicated", 4, moves, within=10000))
        check(result, "completed")
        assert result["verdict"] == "PASS" and not result.get("truncated"), result
        assert result["trace"][-1]["ms"] >= 10000 and len(result["trace"]) > 100, len(result["trace"])
        print("long motion rows", len(result["trace"]), "until ms", round(result["trace"][-1]["ms"]))


# Gap 7: an error the case expects does not block a pass.
def expected_error(pid):
    start(pid, 2, "dedicated")
    with session(pid) as call:
        case = motion_case("dedicated", 2, {"@c1": "do IA_Move --value=0,1 --ticks 30"},
                           allow_errors=[dict(category="LogPawnWireMatch",
                                              contains="PawnWire expected: match error")])
        result = peers.run(hooked(call, lambda c: probe(c, "error")), case)
        check(result, "completed")
        assert result["verdict"] == "PASS" and result["diagnostics"]["allowed"][0]["matches"] == 1, result
        del case["allow_errors"]
        time.sleep(.3)
        result = peers.run(hooked(call, lambda c: probe(c, "error")), case)
        assert result["verdict_reason"] == "unscoped_error", result


def say(pid, *args):
    """Everything a command prints, for replies that are not JSON."""
    reply = subprocess.run([sys.executable, str(ROOT / "cli/pw.py"), "--pid", str(pid), *args],
                           capture_output=True, text=True, encoding="utf8", errors="replace", timeout=200)
    return reply.stdout + reply.stderr


def stock():
    from .art_recheck_live import Stock
    return Stock()


def editor_python(engine, script):
    """Editor Python that also works between Play sessions."""
    return engine.tool("editor_toolset.toolsets.python_scripting.PythonScriptingTools", "execute_python",
                       script={"content": script})


SETTINGS = ("play_net_mode", "play_number_of_clients", "run_under_one_process")


def play_settings():
    return editor_python(stock(),
        "import unreal, json\ns = unreal.get_default_object(unreal.LevelEditorPlaySettings)\n"
        f"json.dumps({{n: str(s.get_editor_property(n)) for n in {SETTINGS}}})")


# Step 1: all five setups start from the command line and leave the settings alone.
def setups(pid):
    before = play_settings()
    for players, server in ((1, "listen"), (2, "listen"), (1, "dedicated"), (2, "dedicated"), (4, "dedicated")):
        begin = time.monotonic()
        result = start(pid, players, server)
        assert result["server"] == server and result["multiplayer_pie"], result
        assert [s["seat"] for s in result["seats"]] == [f"@c{i}" for i in range(1, players + 1)], result
        with session(pid) as call:
            state = call("describe")
            assert state["ready"] and all(n["ready"] for n in seats(call).values()), state
        print("setup", server, players, "ready in", round(time.monotonic() - begin, 1), "s")
    assert play_settings() == before, (before, play_settings())


def reason(call, seat, expected):
    state = until(call, lambda s: any(n["seat"] == seat and n.get("reason", "") == expected for n in s["peers"]))
    row = next(n for n in state["peers"] if n["seat"] == seat)
    assert row["ready"] == (not expected), row
    print("cause", expected or "ready", seat)
    return state


def refused(call, seat, status, why):
    _, reply = submit(call, lanes(call, f"{seat} [do IA_Move --value=0,1 --ticks 10]"))
    assert reply["status"] == status and reply["reason"] == why, reply


# Step 1: each reason a seat cannot take part is produced and named.
def causes(pid):
    start(pid, 2, "dedicated")
    with session(pid) as call:
        probe(call, "unidentify", "@c2")
        reason(call, "@c2", "identity_pending")
        reason(call, "@c1", "")
        refused(call, "@c2", "seat_not_ready", "identity_pending")
        probe(call, "identify", "@c2")
        reason(call, "@c2", "")
        probe(call, "pause")
        state = reason(call, "@c1", "paused")
        assert not state["ready"] and state["reason"] == "paused", state
        refused(call, "@c1", "not_ready", "paused")
        probe(call, "unpause")
        reason(call, "@c1", "")
        probe(call, "console", "@c1")
        state = reason(call, "@c1", "console_open")
        assert not state["ready"] and state["reason"] == "seat_not_ready", state
        refused(call, "@c1", "seat_not_ready", "console_open")
        reason(call, "@c2", "")
        probe(call, "console_close", "@c1")
        reason(call, "@c1", "")
        probe(call, "kill", "@c2")
        reason(call, "@c2", "no_pawn")
        refused(call, "@c2", "seat_not_ready", "no_pawn")
        probe(call, "respawn", "@c2")
        reason(call, "@c2", "")


def editors_under(pid):
    query = (f"(Get-CimInstance Win32_Process -Filter 'ParentProcessId={pid}' | "
             "Where-Object Name -like 'UnrealEditor*').ProcessId")
    return subprocess.run(["powershell", "-NoProfile", "-Command", query],
                          capture_output=True, text=True, timeout=60).stdout.split()


def separate_process(pid):
    engine = stock()
    command(pid, "play", "restart", "--any", "--single")
    command(pid, "play", "stop", "--any")
    assert not editors_under(pid)
    saved = "s = unreal.get_default_object(unreal.LevelEditorPlaySettings)\n"
    editor_python(engine, "import unreal\n" + saved +
                  "old = (s.get_editor_property('play_net_mode'), s.get_editor_property('play_number_of_clients'), "
                  "s.get_editor_property('run_under_one_process'))\n"
                  "unreal.pw_old_play = old\n"
                  "s.set_editor_property('play_net_mode', unreal.PlayNetMode.PIE_CLIENT)\n"
                  "s.set_editor_property('play_number_of_clients', 2)\n"
                  "s.set_editor_property('run_under_one_process', False)\n")
    try:
        engine.begin_play()
        with session(pid) as call:
            state = until(call, lambda s: s.get("reason") == "separate_process", 90)
            assert not state["ready"], state
            print("cause separate_process")
        said = say(pid, "do", "IA_Move")    # The pipe takes one client at a time.
        assert "multiplayer" in said, said
    finally:
        engine.end_play()
        editor_python(engine, "import unreal\n" + saved +
                      "for name, value in zip(('play_net_mode', 'play_number_of_clients', "
                      "'run_under_one_process'), unreal.pw_old_play):\n"
                      "    s.set_editor_property(name, value)\n")
        end = time.monotonic() + 60
        while editors_under(pid) and time.monotonic() < end:
            time.sleep(1)
        assert not editors_under(pid), editors_under(pid)


# Step 1: every command that does not run in multiplayer says so and gives the alternative.
def refusals(pid):
    start(pid, 2, "dedicated")
    saved = ROOT / "Saved/PawnWire/Warm"
    spot, single = saved / "spot.json", saved / "single.pw.json"
    spot.write_text(json.dumps(dict(x=0, y=0, z=200, yaw=0)), encoding="utf8")
    single.write_text(json.dumps(dict(version=1, steps=["do IA_Jump"])), encoding="utf8")
    lines = [line.split(" ") for line in (
        "state ps:Score", "until speed<5", "do IA_Move", "jump", "key K", "inputs --ticks 3 --button W", "click LeftMouseButton",
        "mouse 1 1",
        "stroke 1,1,1", "probe W", "traverse h1", "walk 100,200,90", "gesture --watch w --hold LeftMouseButton --drag 1,1,5",
        "experiment --watch w --hold LeftMouseButton --undo Z",
        "explore --watch w --hold LeftMouseButton --undo Z", "frame --watch w", "aim --watch w", "inspect x",
        "observe", "discover", "checkpoint mark a", "object x", "find --name x", "nearby", "track", "visuals",
        "shape w", "surfaces", "scene mark a", "view mark a", "shot", "ui", "ui click x", "read p1")]
    lines += [["plan", "do IA_Move"], ["tp", str(spot)], ["bookmark", str(spot)], ["case", str(single)]]
    silent = []
    for line in lines:
        said = say(pid, *line)
        if "multiplayer" not in said or not re.search(r"Instead|alternative", said):
            silent.append((" ".join(line), said[:300]))
    for row in silent:
        print("SILENT", row)
    assert not silent, [line for line, _ in silent]
    print("refused by name", len(lines), "commands")
    # Each command is refused above, works in multiplayer, or reads no live game at all.
    works = {"describe", "motion", "case", "collect", "errors", "adapters", "adapter", "fixture", "play",
             "doctor", "session", "compare"}
    offline = {"shell", "if", "else", "end", "await", "capture", "clip", "plot", "pose-compare",
               "sheet-compare", "pictures", "receipt", "metrics", "wait", "install", "update", "uninstall",
               "review", "suite"}    # A draft file, and an editor of its own.
    every = next(a for a in pw._parser()._actions if isinstance(a, argparse._SubParsersAction)).choices
    known = {line[0] for line in lines} | works | offline
    assert set(every) == known, set(every) ^ known


def respawn_case(follow, steps, within=6000):
    case = motion_case("dedicated", 2, {"@c1": "key K"}, checks=[
        dict(id="c2", track="c2", within_ms=within, displacement_cm_min=5, pawn="respawned")])
    case["phases"][0]["parallel"].append(dict(peer="@c2", follow_new_pawn=follow, steps=steps))
    case["observe"] = [dict(id="c2", peer="@s", motion="pawn(@c2)", point="root", NetRole="Authority")]
    return case


# Step 2: one case drives a kill, a respawn and movement on the new pawn to a verdict.
def kill_respawn_move(pid):
    start(pid, 2, "dedicated")
    with session(pid) as call:
        probe(call, "arm_kill", "@c2", by="@c1", respawn_s=1)
        result = peers.run(call, respawn_case(True, ["wait 2.5", "do IA_Move --value=0,1 --ticks 60"]))
        check(result, "completed")
        spans = result["tracks"]["@s/@c2"]
        assert result["verdict"] == "PASS" and len(spans) == 2 and "gone_ms" in spans[0], (result, spans)
        assert not result.get("stopped") and result["input_released"], result
        probe(call, "compare_mappings", "@c2")
        print("respawn spans", spans)


# Step 2: a lane that did not opt in stops with its pawn, and the others and the watching go on.
def lost_pawn(pid):
    start(pid, 2, "dedicated")
    with session(pid) as call:
        for steps in (["do IA_Move --value=0,1 --ticks 200"], ["wait 3"]):
            probe(call, "arm_kill", "@c2", by="@c1", respawn_s=1)
            case = respawn_case(False, steps)
            case["phases"][0]["parallel"][0]["steps"] = ["key K", "do IA_Move --value=0,1 --ticks 150"]
            result = peers.run(call, case)
            check(result, "completed")
            assert result["stopped"] == {"@c2": "pawn_gone"}, result
            assert result["verdict"] == "INCONCLUSIVE" and result["input_released"] and result["cleanup"], result
            assert result["trace"][-1]["ms"] > 2500, result["trace"][-1]
            until(call, lambda s: s["ready"])


# Step 2: players may join or leave while a plan runs.
def join_and_leave(pid):
    start(pid, 2, "dedicated")
    with session(pid) as call:
        # The third client halves the frame rate of a busy machine, so these ticks may take over 8 s.
        run_id, reply = submit(call, lanes(call, "@c1 [do IA_Move --value=0,1 --ticks 180]", 20), timeout=20)
        check(reply, "running")
        probe(call, "join")
        result = check(finish(call, run_id), "completed")
        assert not result.get("stopped") and not peers.stopped_seats(result), result
        until(call, lambda s: s["ready"] and len([n for n in s["peers"] if n["seat"]]) == 3, 20)
        # The third client is still settling in, so this run has the same time as the one above.
        run_id, reply = submit(call, lanes(call, "@c1 [do IA_Move --value=0,-1 --ticks 120]", 20), timeout=20)
        check(reply, "running")
        time.sleep(.3)
        probe(call, "leave", "@c3")
        result = check(finish(call, run_id), "completed")
        assert not peers.stopped_seats(result), result
        until(call, lambda s: len([n for n in s["peers"] if n["seat"]]) == 2)
        run_id, reply = submit(call, lanes(call, "@c1 [do IA_Move --value=0,1 --ticks 120] | "
                                                 "@c2 [do IA_Move --value=0,1 --ticks 120]"))
        check(reply, "running")
        time.sleep(.3)
        probe(call, "leave", "@c2")
        result = check(finish(call, run_id), "completed")
        assert peers.stopped_seats(result) == {"@c2": "player_left"}, result
        assert result["input_released"] and result["cleanup"], result


# Step 2: a new mapping ends a lane only when it changes an action the lane uses.
def new_mapping(pid):
    for change, extra, expected in (("extra", {}, {}),
                                    ("remap", dict(action="IA_Move"), {"@c1": "mapping_changed"})):
        start(pid, 2, "dedicated")    # Both changes bind the same new key.
        with session(pid) as call:
            probe(call, "compare_mappings")
            before = seats(call)["@c1"]["actions"]
            run_id, reply = submit(call, lanes(call, "@c1 [do IA_Move --value=0,1 --ticks 120]"))
            check(reply, "running")
            time.sleep(.3)
            probe(call, change, "@c1", **extra)
            result = check(finish(call, run_id), "completed")
            assert peers.stopped_seats(result) == expected and result["input_released"], result
            probe(call, "compare_mappings")
            after = seats(call)["@c1"]["actions"]
            assert len(after) == len(before) + (change == "extra") and after != before, (before, after)
            assert {a["handle"] for a in before} <= {a["handle"] for a in after}, (before, after)


def mapping_track(pid):
    """A peer's recording ends a held action by name when its name becomes shared or its mapping goes."""
    start(pid, 2, "dedicated")
    with session(pid) as call:
        rec(call, "full")
        key = rec(call, "record")["id"]
        try:
            for change, expected in (("shadow", {}), ("drop", {"@c1": "mapping_changed"})):
                run_id, reply = submit(call, lanes(call, "@c1 [do IA_Move --value=0,1 --ticks 120]"))
                check(reply, "running")
                time.sleep(.5)
                probe(call, change, "@c1")
                time.sleep(.3)
                result = check(finish(call, run_id), "completed")
                assert peers.stopped_seats(result) == expected and result["input_released"], result
                probe(call, "restore", "@c1")
                time.sleep(.3)
        finally:
            assert rec(call, "record")["id"] == key
            wait(call)
        track = [r for r in rows(Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Clips" / key)["peer_input"]
                 if r["source"] == "@c1" and r.get("action") == "IA_Move" and r["event"] != "name_conflict"]
        ends = [(r["event"], any(r.get("value", []))) for r in track]
        print(ends)
        # Each change ends the action which was held, so the next row starts from idle.
        assert [e for e, _ in ends].count("reset") == 2, ends
        assert all(ends[i-1] == ("value", True) for i, (event, _) in enumerate(ends) if event == "reset"), ends


def mapping_priority(pid):
    start(pid, 2, "dedicated")
    with session(pid) as call:
        def bindings(state):
            seat = next(n for n in state["peers"] if n["seat"] == "@c1")
            return {a["name"]: a for a in seat["actions"] if a["name"].startswith("IA_Wire")}

        probe(call, "priority_add")
        before = bindings(until(call, lambda s: "IA_WireHigh" in bindings(s)))
        assert before["IA_WireHigh"]["keys"] == ["J"] and before["IA_WireLow"]["keys"] == ["L"], before
        probe(call, "compare_mappings")
        assert bindings(call("describe")) == before
        run_id, reply = submit(call, lanes(call, "@c1 [do IA_WireHigh --ticks 120]"))
        check(reply, "running")
        time.sleep(.3)
        probe(call, "priority_remove")
        result = check(finish(call, run_id), "completed")
        assert peers.stopped_seats(result) == {"@c1": "mapping_changed"} and result["input_released"], result
        after = bindings(call("describe"))
        assert "IA_WireHigh" not in after and set(after["IA_WireLow"]["keys"]) == {"J", "L"}, after
        assert after["IA_WireLow"]["handle"] == before["IA_WireLow"]["handle"], after
        probe(call, "compare_mappings")


CHECKS = [setups, causes, refusals, undriven_death, one_player_listen, kill_respawn_move, lost_pawn,
          join_and_leave, new_mapping, mapping_track, mapping_priority, long_motion, expected_error,
          separate_process]


def selected(only):
    for name in only:
        if not any(t.__name__ == name for t in CHECKS):
            raise ValueError(f"Unknown match_live check {name!r}")
    return [t for t in CHECKS if not only or t.__name__ in only]


def verify(pid, only=()):
    failed = []
    for test in selected(only):
        begin = time.monotonic()
        try:
            test(pid)
            print("PASS", test.__name__, f"{time.monotonic() - begin:.1f} s", flush=True)
        except Exception as error:
            traceback.print_exc()
            print("FAIL", test.__name__, f"{type(error).__name__}: {str(error)[:300]}", flush=True)
            failed.append(test.__name__)
    # One player again, so that the single-player tests which follow can use this editor.
    command(pid, "play", "restart", "--any", "--single")
    assert not failed, failed


if __name__ == "__main__":
    verify(int(sys.argv[1]), sys.argv[2:])
