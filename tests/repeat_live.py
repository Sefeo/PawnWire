# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""One combined case, repeated to see whether any of its checks ever changes its result.

A player walks, the server damages it, it dies, comes back and walks again, while another player walks too.
Motion, state and until checks judge it. Each setup keeps one match for all its repeats: the respawn resets
it, and lag changes through the case's setup. The matrix is 20 runs each on a listen server with two players
and a dedicated server with two clients, without lag and with 80 ms added to what every machine sends, then
one run on each of the other three setups.

py -3 -m tests.warm repeat_live
py -3 -m tests.warm repeat_live:once                    each group once, to try the case
py -3 -m tests.warm repeat_live:listen-2,listen-2-lag   only these groups
"""
import json
from pathlib import Path
import time
import traceback

from cli import peers
from .live import session
from .match_live import command, finish, hooked, lanes, probe, start, submit
from .peer_state_live import fixtures

# name, server, players, lag in ms, runs
GROUPS = [(f"{server}-2{'-lag' if lag else ''}", server, 2, lag, 20)
          for server in ("listen", "dedicated") for lag in (0, 80)]
GROUPS += [("listen-1", "listen", 1, 0, 1), ("dedicated-1", "dedicated", 1, 0, 1),
           ("dedicated-4", "dedicated", 4, 0, 1)]
SAVED = Path("Saved/PawnWire/Warm/repeat.json")


def role(server, machine, player):
    if machine == "@s" or server == "listen" and machine == "@c1":
        return "Authority"
    return "AutonomousProxy" if machine == player else "SimulatedProxy"


def combined(server, players, lag, toward):
    """The last player dies and comes back. The first, where there is another, only walks."""
    victim, mover = f"@c{players}", "@c1" if players > 1 else None
    observe, checks, converge = [], [], []

    def watch(name, machine, player):
        observe.append(dict(id=name, peer=machine, motion=f"pawn({player})", point="root",
                            NetRole=role(server, machine, player)))

    def agrees(name, one, two):
        converge.append(dict(id=name, converge=[one, two], after_join="p", within_ms=4000, hold_ms=200,
                             max_gap_ms=60, tolerance_cm=10))

    def walked(name, track, within, **extra):
        checks.append(dict(id=name, track=track, within_ms=within, displacement_cm_min=30, **extra))

    watch("victim", "@s", victim)
    walked("walked", "victim", 1500)
    walked("walked_again", "victim", 9000, pawn="respawned")
    # A machine that shares the server's world has no copy of its own to compare.
    if role(server, victim, victim) != "Authority":
        watch("own", victim, victim)
        agrees("own_copy", "victim", "own")
    if mover:
        watch("mover", "@s", mover)
        walked("mover_walked", "mover", 1500)
        if role(server, mover, victim) != "Authority":
            watch("seen", mover, victim)
            agrees("seen_copy", "victim", "seen")
        watch("seen_mover", victim, mover)
        if role(server, victim, mover) != "Authority":
            agrees("mover_copy", "mover", "seen_mover")
    pawn = f"pawn({victim})"
    checks += [dict(id="hurt", path=f"@s/{pawn}:Health", cmp="=", value=40, within_ms=4000, hold_ms=500),
               dict(id="hurt_seen", path=f"{victim}/{pawn}:Health", cmp="=", value=40, within_ms=5000, hold_ms=300)]
    # A listen server's only player shares its world, which has nothing to agree with.
    if role(server, victim, victim) != "Authority":
        checks.append(dict(id="alive", path=f"{pawn}:Health", pawn="respawned", within_ms=9000,
                           agree=list(dict.fromkeys(["@s", mover or victim, victim]))))
    lanes = [dict(peer=victim, follow_new_pawn=True, steps=[
        "do IA_Move --value=0,1 --ticks 20", f"until '@s/{pawn}:Health<50' within=5",
        f"until '@s/{pawn}:Health>99' within=8", "do IA_Move --value=0,1 --ticks 30"])]
    if mover:
        lanes.append(dict(peer=mover, steps=[f"do IA_Move --value=0,{toward} --ticks 20"]))
    case = dict(version=2, mode="verify", timeout_ms=20000, topology=dict(server=server, players=players),
                phases=[dict(id="p", ready_ms=5000, max_skew_ms=1000, max_late_ms=1000, parallel=lanes)],
                observe=observe, checks=checks + converge)
    if lag:
        senders = ["@s"] + [f"@c{i}" for i in range(2 if server == "listen" else 1, players + 1)]
        case["setup"] = [dict(peer=p, outbound=dict(NetPktLag=lag, NetPktLoss=0, NetPktDup=0, NetPktOrder=False))
                         for p in senders]
    return case, victim


def step_aside(call):
    """The other player comes back right behind the first one's place, on the line it walks. Without this the
    two walk into each other in some runs, and neither gets anywhere."""
    run_id, reply = submit(call, lanes(call, "@c1 [do IA_Move --value=1,0 --ticks 30]"))
    assert reply["status"] == "running", reply
    result = finish(call, run_id)
    assert result["status"] == "completed", result


def once(call, server, players, lag, toward):
    case, victim = combined(server, players, lag, toward)

    def game(c):
        time.sleep(1)
        probe(c, "state_set", victim, property="Health", value=40)
        time.sleep(1)
        probe(c, "kill", victim, respawn_s=1)
    result = peers.run(hooked(call, game), case, allow=True)
    rows = result.get("trace", [])
    gaps = [b["ms"] - a["ms"] for a, b in zip(rows, rows[1:])]
    return dict(status=result.get("status"), verdict=result.get("verdict"), checks=result.get("checks", {}),
                notes=result.get("check_notes", {}), stopped=result.get("stopped", {}),
                rows=len(rows), widest_gap_ms=round(max(gaps), 1) if gaps else None,
                disagreement=result.get("disagreement"), reason=result.get("verdict_reason"),
                waits=[row.get("met_ms") for row in result.get("lanes", []) if row.get("route") == "until"],
                errors=(result.get("diagnostics") or {}).get("errors"))


def summary(runs):
    """For each check, how often it gave each result."""
    table = {}
    for run in runs:
        for name, verdict in run["checks"].items():
            row = table.setdefault(name, {})
            row[verdict] = row.get(verdict, 0) + 1
        if not run["checks"]:
            row = table.setdefault("(no checks)", {})
            row[str(run["status"])] = row.get(str(run["status"]), 0) + 1
    return table


def verify(pid, only=()):
    picked = [g for g in GROUPS if not only or "once" in only or g[0] in only]
    saved, changed = {}, []
    try:
        for name, server, players, lag, count in picked:
            count = 1 if "once" in only else count
            begin = time.monotonic()
            runs = saved[name] = []
            start(pid, players, server)
            with session(pid) as call:
                fixtures(call, f"@c{players}")
                if players > 1:
                    step_aside(call)
                for i in range(count):
                    try:
                        run = once(call, server, players, lag, 1 if i % 2 == 0 else -1)
                    except Exception as error:    # One broken run is a result, and the rest still happen.
                        traceback.print_exc()
                        run = dict(status=f"raised {type(error).__name__}: {str(error)[:300]}", checks={})
                    runs.append(run)
                    bad = {k: v for k, v in run["checks"].items() if v != "PASS"}
                    print(f"{name} {i + 1}/{count} {run.get('verdict') or run['status']}",
                          f"gap {run.get('widest_gap_ms')} ms", bad or "", run.get("notes") or "",
                          run.get("stopped") or "", flush=True)
            table = summary(runs)
            expected = sum(table.get(n, {}).get("PASS", 0) for n in table)
            odd = {n: row for n, row in table.items() if row != {"PASS": count}}
            changed += [f"{name}.{n}" for n in odd]
            print(name, f"{len(table)} checks, {expected} passes of {len(table) * count},",
                  f"{time.monotonic() - begin:.0f} s", "not always PASS:" if odd else "", odd or "", flush=True)
    finally:
        SAVED.parent.mkdir(parents=True, exist_ok=True)
        SAVED.write_text(json.dumps(saved, indent=1), encoding="utf8")
        command(pid, "play", "restart", "--any", "--single")
    assert not changed, f"not PASS in every run: {changed}"
