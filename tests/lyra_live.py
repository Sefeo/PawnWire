# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Lyra, a real game which was not built for PawnWire and keeps health on the player state.

It starts its own editor, because the project is outside this repository. PawnWire must already be built in
it. Nothing in Lyra is changed. The editor stays open for the next attempt, and only that one is closed.

Joining, movement, damage, death and respawn are each judged on their own, and the state of every machine is
compared for all of them. Before the walk in move, both players' games must have accepted movement for a while:
Lyra ignores it for a time after a pawn appears. --iris starts the editor with Iris replication in place of the older system.
--watch samples the walking pawns while their input is held, to show what stops one. --state samples on every tick,
from before Play, whether the game has bound each client's input, and says how long after that each pawn started.

py -3 -m tests.lyra_live --project "C:/Unreal Projects/LyraStarterGame" --engine "E:/Unreal Engine/UE_5.9"
py -3 -m tests.lyra_live --only join,move
py -3 -m tests.lyra_live --iris --watch --only join,rejoin
py -3 -m tests.lyra_live --iris --state --only join,move
py -3 -m tests.lyra_live --close
"""
import argparse
import json
import math
import os
import subprocess
import tempfile
import time
import traceback
from pathlib import Path

from cli import peers, pw
from . import report_block
from .live import session, check
from .match_live import command, finish, hooked, lanes, seats, submit
from .warm import detached, editors

OPEN = Path(tempfile.gettempdir()) / "pwlyra-editor.json"    # The editor left open for the next attempt.

LEVEL = "/ShooterMaps/Maps/L_Expanse"
PORT = 17777    # The port PIE's own server listens on.
# What each walking player's pawn must cover on the server in the first second of held input, or in the whole of a
# shorter hold. The shortest free walk chat F1 measured was 291 cm in that second, and half of it is under this floor.
# A pawn which was stopped after 130 cm is under it.
WALKED_CM = 200
# How long each player's own controller must have accepted move input, without a break and with the same pawn, before
# move walks, and how long that is waited for. A new pawn of Lyra is free for up to about 0.7 s, then ignores input
# for 1.3 to 1.8 s, so the first free reading says nothing.
FREE_SECONDS, FREE_LIMIT = 1.5, 15
# Runs in the editor: loads the level, then does what command.py says, such as a server's console command.
STARTUP = """import os, unreal
folder = os.path.dirname(os.path.abspath(__file__))
def tick(delta):
    path = os.path.join(folder, "command.py")
    if os.path.exists(path):
        with open(path, encoding="utf8") as file:
            code = file.read()
        os.remove(path)
        exec(code, dict(unreal=unreal))
unreal.register_slate_post_tick_callback(tick)
unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).load_level("%s")
open(os.path.join(folder, "loaded"), "w").close()
""" % LEVEL
# Runs a console command on the server, for the player with this PlayerId and not for the bots.
SERVER = """for world in unreal.EditorLevelLibrary.get_pie_worlds(True):
    if unreal.SystemLibrary.is_dedicated_server(world):
        for player in unreal.GameplayStatics.get_all_actors_of_class(world, unreal.PlayerController):
            state = player.get_editor_property("player_state")
            if state and state.get_editor_property("player_id") in %r:
                unreal.log(f"pwlyra %s {player.get_name()}")
                unreal.SystemLibrary.execute_console_command(world, %r, player)
"""
# Disconnects one client as its player would, and connects the one which is no longer in a match again.
LEAVE = """for world in unreal.EditorLevelLibrary.get_pie_worlds(False):
    player = unreal.GameplayStatics.get_player_controller(world, 0)
    state = player and player.get_editor_property("player_state")
    if state and state.get_editor_property("player_id") == %d:
        unreal.log("pwlyra leave")
        unreal.SystemLibrary.execute_console_command(world, "disconnect", player)
"""
JOIN = """for world in unreal.EditorLevelLibrary.get_pie_worlds(False):
    if unreal.SystemLibrary.is_standalone(world):
        unreal.log("pwlyra join")
        player = unreal.GameplayStatics.get_player_controller(world, 0)
        unreal.SystemLibrary.execute_console_command(world, "open 127.0.0.1:%d", player)
""" % PORT
# Gives the first player's window the focus, then samples the walking pawns every 100 ms for 15 s, on the server
# and on the player's own machine, and writes the samples to a file.
WATCH = """import json, math, os, time, unreal
first, players, path = %r, %r, %r
tag = unreal.GameplayTag()
tag.import_text('(TagName="Gameplay.MovementStopped")')
samples, last, heading = [], {}, {}

def vec(v):
    return [round(v.x, 2), round(v.y, 2), round(v.z, 2)]

def player_of(world):
    player = unreal.GameplayStatics.get_player_controller(world, 0)
    state = player and player.get_editor_property("player_state")
    return (player, state.get_editor_property("player_id")) if state else (None, None)

def machines(seat, player_id):
    for world in unreal.EditorLevelLibrary.get_pie_worlds(True):
        if unreal.SystemLibrary.is_dedicated_server(world):
            yield "@s/" + seat, world
    for world in unreal.EditorLevelLibrary.get_pie_worlds(False):
        if player_of(world)[1] == player_id:
            yield seat + "/" + seat, world

def pawns(world, kind=unreal.Pawn):
    return unreal.GameplayStatics.get_all_actors_of_class(world, kind)

def pawn_of(world, player_id):
    for pawn in pawns(world, unreal.Character):
        state = pawn.get_editor_property("player_state")
        if state and state.get_editor_property("player_id") == player_id:
            return pawn

def who(actor):
    state = actor.get_editor_property("player_state") if isinstance(actor, unreal.Pawn) else None
    if state:
        return dict(player=state.get_player_name(), id=state.get_editor_property("player_id"),
                    bot=state.get_editor_property("is_a_bot"))

def look(world, pawn, key):
    movement = pawn.get_editor_property("character_movement")
    acceleration = movement.get_current_acceleration()
    if acceleration.x or acceleration.y:
        size = math.hypot(acceleration.x, acceleration.y)
        heading[key] = (acceleration.x / size, acceleration.y / size)
    row = dict(pos=vec(pawn.get_actor_location()), vel=vec(pawn.get_velocity()), acc=vec(acceleration),
               mode=str(movement.get_editor_property("movement_mode")), max_speed=movement.get_max_speed(),
               stopped_tag=pawn.has_matching_gameplay_tag(tag))
    if key in heading:    # What the pawn's own capsule would hit 30 cm on, the way it last tried to go.
        capsule = pawn.get_editor_property("capsule_component")
        start = capsule.get_world_location()
        end = unreal.Vector(start.x + heading[key][0] * 30, start.y + heading[key][1] * 30, start.z)
        hit = unreal.SystemLibrary.capsule_trace_single_by_profile(
            world, start, end, capsule.get_scaled_capsule_radius(), capsule.get_scaled_capsule_half_height(),
            capsule.get_collision_profile_name(), False, [pawn, *pawn.get_attached_actors()],
            unreal.DrawDebugTrace.NONE, True)
        row["sweep"] = None
        if hit is not None:
            found = hit.to_tuple()
            actor, part = found[9], found[10]
            row["sweep"] = dict(cm=round(found[3], 2), place=vec(found[5]), normal=vec(found[7]), overlap=found[1],
                                actor=actor.get_path_name() if actor else None,
                                kind=actor.get_class().get_name() if actor else None,
                                part=part.get_name() if part else None, who=who(actor))
    if key in last and math.dist(last[key], row["pos"]) < 1:
        row["standing"] = True
        row["near"] = []
        for other in pawns(world):
            there = vec(other.get_actor_location())
            if other != pawn and math.dist(there, row["pos"]) <= 300:
                row["near"].append(dict(name=other.get_name(), kind=other.get_class().get_name(), pos=there,
                                        cm=round(math.dist(there, row["pos"]), 1), who=who(other)))
    last[key] = row["pos"]
    return row

def tick(delta):
    global due
    now = time.perf_counter()
    if now < due:
        return
    due = max(due + .1, now)
    sample = dict(t=now, rows={})
    try:
        for seat, player_id in players.items():
            for key, world in machines(seat, player_id):
                pawn = pawn_of(world, player_id)
                if pawn:
                    sample["rows"][key] = look(world, pawn, key)
    except Exception as problem:
        sample["error"] = repr(problem)
    samples.append(sample)
    if now - began >= 15:
        unreal.unregister_slate_post_tick_callback(handle)
        with open(path + ".tmp", "w", encoding="utf8") as file:
            json.dump(samples, file)
        os.replace(path + ".tmp", path)

for world in unreal.EditorLevelLibrary.get_pie_worlds(False):
    player, player_id = player_of(world)
    if player_id == first:
        unreal.log("pwlyra focus")
        unreal.WidgetLibrary.set_input_mode_game_only(player, False)
began = due = time.perf_counter()
handle = unreal.register_slate_post_tick_callback(tick)
"""
# Samples on every tick, in each client's world, its own pawn: where it is, whether Lyra's hero component has reached
# the state in which it binds the player's input, and whether the walking action's mapping is applied. Writes the
# samples when a file tells it to stop.
STATE = """import json, os, time, unreal
path, stop = %r, %r
tag = unreal.GameplayTag()
tag.import_text('(TagName="InitState.DataInitialized")')
hero = unreal.load_class(None, "/Script/LyraGame.LyraHeroComponent")
mapping = unreal.load_asset("/Game/Input/Mappings/IMC_Default")
stopped = unreal.GameplayTag()
stopped.import_text('(TagName="Gameplay.MovementStopped")')
samples, inputs = [], {}

def reached(part):
    try:
        return part.has_reached_init_state(tag)
    except AttributeError:
        return part.call_method("HasReachedInitState", args=(tag,))

# Searching all objects on every tick doubled the frame time. Only the subsystem's name is kept: a kept object would
# keep its Play world alive, and the engine's leak check after Play then holds the editor for more than 20 s.
def input_of(world):
    key = world.get_path_name()
    subsystem = unreal.find_object(None, inputs[key]) if key in inputs else None
    if not subsystem or subsystem.get_world() != world:
        subsystem = next((s for s in unreal.ObjectIterator(unreal.EnhancedInputLocalPlayerSubsystem)
                          if s.get_world() == world), None)
        if subsystem:
            inputs[key] = subsystem.get_path_name()
    return subsystem

def look(world):
    player = unreal.GameplayStatics.get_player_controller(world, 0)
    state = player and player.get_editor_property("player_state")
    pawn = unreal.GameplayStatics.get_player_pawn(world, 0)
    if not state or not isinstance(pawn, unreal.Character):
        return None
    part = pawn.get_component_by_class(hero)
    place = pawn.get_actor_location()
    pushed = pawn.get_editor_property("character_movement").get_current_acceleration()
    subsystem = input_of(world)
    found = subsystem.has_mapping_context(mapping) if subsystem else None
    mapped = found is not None and found is not False
    return dict(ignored=player.is_move_input_ignored(), stopped=pawn.has_matching_gameplay_tag(stopped),
                id=state.get_editor_property("player_id"), pawn=pawn.get_name(),
                reached=bool(part and reached(part)), mapped=mapped, pos=[round(place.x, 2), round(place.y, 2)],
                acc=[round(pushed.x), round(pushed.y)])

def tick(delta):
    sample = dict(t=time.perf_counter(), rows=[])
    try:
        for world in unreal.EditorLevelLibrary.get_pie_worlds(False):
            row = look(world)
            if row:
                sample["rows"].append(row)
    except Exception as problem:
        sample["error"] = repr(problem)
    samples.append(sample)
    if os.path.exists(stop):
        unreal.unregister_slate_post_tick_callback(handle)
        with open(path + ".tmp", "w", encoding="utf8") as file:
            json.dump(samples, file)
        os.replace(path + ".tmp", path)

handle = unreal.register_slate_post_tick_callback(tick)
"""
# Runs in the editor: reads each client's own controller on every tick, until all have accepted move input for long
# enough or the limit has passed. It then says so, and unregisters. It keeps names and times only: a kept object of a
# Play world would hold that world after Play.
FREE = """import json, os, time, unreal
path, players, seconds, limit = %r, %r, %r, %r
begin = time.perf_counter()
free, refused = {}, {}    # Seat: (pawn's name, free since), and seat: (first, last) time the input was ignored.

def look(now, seen):
    for world in unreal.EditorLevelLibrary.get_pie_worlds(False):
        player = unreal.GameplayStatics.get_player_controller(world, 0)
        state = player and player.get_editor_property("player_state")
        pawn = unreal.GameplayStatics.get_player_pawn(world, 0)
        if not state or not isinstance(pawn, unreal.Character):
            continue
        number = state.get_editor_property("player_id")
        for seat, wanted in players.items():
            if number != wanted:
                continue
            seen.add(seat)
            if player.is_move_input_ignored():
                free.pop(seat, None)
                refused[seat] = (refused.get(seat, (now - begin,))[0], now - begin)
            elif free.get(seat, ("",))[0] != pawn.get_name():
                free[seat] = (pawn.get_name(), now)

def tick(delta):
    now, seen, error = time.perf_counter(), set(), None
    try:
        look(now, seen)
    except Exception as problem:
        error = repr(problem)
    for seat in set(free) - seen:    # A player who was not read on this tick starts again.
        del free[seat]
    ready = all(seat in free and now - free[seat][1] >= seconds for seat in players)
    if not ready and now - begin < limit:
        return
    unreal.unregister_slate_post_tick_callback(handle)
    found = {seat: dict(waited=free[seat][1] + seconds - begin if seat in free and now - free[seat][1] >= seconds
                        else None, refused=refused.get(seat)) for seat in players}
    with open(path + ".tmp", "w", encoding="utf8") as file:
        json.dump(dict(ready=ready, waited=now - begin, error=error, players=found), file)
    os.replace(path + ".tmp", path)

handle = unreal.register_slate_post_tick_callback(tick)
"""
ENGINE_CLOCK = 16777216.0    # Added by the engine to the Windows counter which time.perf_counter reads.


def tell(folder, code):
    (folder / "command.tmp").write_text(code, encoding="utf8")
    os.replace(folder / "command.tmp", folder / "command.py")


def server(folder, players, console):
    tell(folder, SERVER % (tuple(players), console.split()[0], console))


def waited_for(what, test, seconds):
    end = time.monotonic() + seconds
    while True:
        try:
            found = test()
        except (OSError, pw.WireError) as error:
            found, last = None, error
        else:
            last = found
        if found:
            return found
        assert time.monotonic() < end, f"no {what}: {last}"
        time.sleep(.5)


def health(row):
    """What each machine showed, or why it showed nothing."""
    return {m: v["unavailable"] if isinstance(v, dict) else v for m, v in row["values"].items()}


def show(report):
    for row in report["paths"]:
        print(" ", row["path"], health(row), "agree", row["agree"], "first seen", row.get("first_changed_ms", "-"),
              row.get("differences", ""))


def agreed(call, paths, seconds=10):
    """Every machine shows the same value at every path."""
    def same():
        report = peers.compare(call, paths)
        rows = report.get("paths", [])
        return len(rows) == len(paths) and all(row["agree"] for row in rows) and report
    return waited_for("agreement on " + ", ".join(paths), same, seconds)


def player_ids(call):
    """Each seat's PlayerId, as the server knows it."""
    reply = call("read", query="peer_state", paths=["@s/ps(@c1):PlayerId", "@s/ps(@c2):PlayerId"])
    check(reply, "ok")
    return [row["value"] for row in reply["values"]]


def unprotected(call):
    """Lyra discards damage while a player who has just spawned carries this tag."""
    def clear():
        reply = call("read", query="peer_state",
                     paths=[f"ps(@c{i})#tag:Gameplay.DamageImmunity" for i in (1, 2)])
        check(reply, "ok")
        return [row.get("value") for row in reply["values"]] == [False, False]
    start = time.monotonic()
    waited_for("end of the spawn protection", clear, 30)
    print(f"  can be hurt after {time.monotonic() - start:.1f} s")


# What a case watches: the server's pawn of a player, and a client's copy of it.
def watched(name, machine, player):
    role = "Authority" if machine == "@s" else "AutonomousProxy" if machine == player else "SimulatedProxy"
    return dict(id=name, peer=machine, motion=f"pawn({player})", point="root", NetRole=role)


def converges(name, one, other):
    return dict(id=name, converge=[one, other], after_join="p", within_ms=4000, hold_ms=200, max_gap_ms=60,
                tolerance_cm=10)


def case(moves, observe, checks, follow=(), timeout=12000):
    parallel = [dict(peer=peer, steps=steps, **({"follow_new_pawn": True} if peer in follow else {}))
                for peer, steps in moves.items()]
    return dict(version=2, mode="verify", timeout_ms=timeout, topology=dict(server="dedicated", players=2),
                phases=[dict(id="p", ready_ms=5000, max_skew_ms=1000, max_late_ms=1000, parallel=parallel)],
                observe=observe, checks=checks)


IRIS = False    # Which replication system the editor was started with.
WATCHING = False    # Whether the walking pawns are sampled.
STATES = False    # Whether each client's input state is sampled from before Play.
MOVED = None    # The result of the move step.
RESULTS = []    # Every judged run, saved beside the editor's log.


def watch(folder, first, players):
    """Start sampling {seat: PlayerId} while the first player's window has the focus."""
    (folder / "stand.json").unlink(missing_ok=True)
    tell(folder, WATCH % (first, players, str(folder / "stand.json")))
    waited_for("sampling script", lambda: not (folder / "command.py").exists(), 10)


def accepted(folder, call):
    """Wait until both players' own controllers have accepted move input for FREE_SECONDS on end."""
    path = folder / "free.json"
    path.unlink(missing_ok=True)
    tell(folder, FREE % (str(path), dict(zip(("@c1", "@c2"), player_ids(call))), FREE_SECONDS, FREE_LIMIT))
    waited_for("answer of the wait for movement", path.exists, FREE_LIMIT + 15)
    found = json.loads(path.read_text(encoding="utf8"))
    for seat, player in sorted(found["players"].items()):
        print(f"  {seat} waited " + (f"{player['waited']:.1f} s" if player["waited"] is not None else "in vain")
              + " for movement to be accepted, "
              + ("ignored from {:.1f} to {:.1f} s".format(*player["refused"]) if player["refused"]
                 else "never seen ignored"))
    assert found["ready"], (f"the game did not accept movement from both players for {FREE_SECONDS} s on end within "
                            f"{FREE_LIMIT} s: {found}")


def sample_states(folder):
    for name in ("states.json", "states.stop"):
        (folder / name).unlink(missing_ok=True)
    tell(folder, STATE % (str(folder / "states.json"), str(folder / "states.stop")))
    waited_for("state sampler", lambda: not (folder / "command.py").exists(), 10)


def starts(result, ids, samples):
    """For each walking player: when the input went in, when the game could take it, and when the player's own pawn
    started to walk, all in the run's time."""
    found = []
    for seat, lane in sorted(driven(result).items()):
        timed = [((s["t"] + ENGINE_CLOCK) * 1000 - result["start_host_us"] / 1000, row)
                 for s in samples for row in s["rows"] if row["id"] == ids[seat]]
        sent = lane["injected_ms"]
        before = [pair for pair in timed if pair[0] <= sent]
        then = before[-1][1] if before else timed[0][1]
        own = [(ms, row) for ms, row in timed if row["pawn"] == then["pawn"]]
        state = next((ms for ms, row in own if row["reached"]), None)
        mapped = next((ms for ms, row in own if row["mapped"]), None)
        began = next((ms for ms, row in own if ms > sent and math.dist(row["pos"], then["pos"]) > 1), None)
        pushed = next((ms for ms, row in own if ms > sent and any(row["acc"])), None)
        delay = None if state is None or began is None else began - max(sent, state)
        held = [row for ms, row in own if sent <= ms <= (began or sent + 2000)]
        found.append(dict(seat=seat, input_ms=sent, state_ms=state, mapped_ms=mapped, accelerates_ms=pushed,
                          starts_ms=began, after_both_ms=delay, ignored=sum(row["ignored"] for row in held),
                          stopped=sum(row["stopped"] for row in held)))
    return found


def show_starts(folder, call):
    (folder / "states.stop").touch()
    path = folder / "states.json"
    waited_for("state samples", path.exists, 30)
    samples = json.loads(path.read_text(encoding="utf8"))
    gaps = sorted((b["t"] - a["t"]) * 1000 for a, b in zip(samples, samples[1:]))
    print("state samples", len(samples), "errors", sorted({s["error"] for s in samples if "error" in s}) or "none",
          "median tick %.0f ms" % gaps[len(gaps) // 2] if gaps else "")
    if not MOVED:
        return
    path.replace(folder / f"states-{MOVED['id']}.json")
    found = starts(MOVED, dict(zip(("@c1", "@c2"), player_ids(call))), samples)
    for row in found:
        print("  start", json.dumps({k: round(v) if isinstance(v, float) else v for k, v in row.items()}))
    (folder / "starts.json").write_text(json.dumps(found), encoding="utf8")


def place(rows, name, ms):
    """Where a pawn was at a time, between the two trace rows around it."""
    points = [(r["ms"], r[name]) for r in rows if name in r]
    before = points[0]
    for at, position in points:
        if at >= ms:
            share = (ms - before[0]) / (at - before[0]) if at != before[0] else 1
            return [a + (b - a) * share for a, b in zip(before[1], position)]
        before = at, position
    return before[1]


def driven(result):
    """The lane of each player whose held input the run saw from its start to its end."""
    return {r["peer"]: r for r in result.get("lanes", []) if "injected_ms" in r and "last_ms" in r}


def walked_far_enough(result, seat):
    lane, rows, name = driven(result).get(seat), result.get("trace") or [], f"@s/{seat}"
    assert lane and any(name in r for r in rows), f"the walk of {seat} was not recorded"
    start, held = lane["injected_ms"], min(1000, lane["last_ms"] - lane["injected_ms"])
    walked = math.dist(place(rows, name, start), place(rows, name, start + held))
    assert walked >= WALKED_CM, (f"{seat} walked {walked:.0f} cm in the first {held:.0f} ms of its held input, "
                                 f"and {WALKED_CM} cm are needed")


def report(folder, result, names):
    """Print where each pawn went and how each player's input arrived, and with --watch where each pawn stood."""
    rows = result.get("trace") or []
    lanes = driven(result)
    for name in names:
        points = [(r["ms"], r[name]) for r in rows if name in r]
        if not points:
            print("  ", name, "not recorded")
            continue
        steps = [at for (_, a), (at, b) in zip(points, points[1:]) if math.dist(a, b) >= 1]
        print("  ", name, "from", [round(v) for v in points[0][1]], "to", [round(v) for v in points[-1][1]],
              "last moved at", f"{steps[-1]:.0f} ms" if steps else "no time")
    for seat, lane in lanes.items():
        start, hold = lane["injected_ms"], lane["last_ms"] - lane["injected_ms"]
        print(f"   {seat} focused {lane.get('focused')} injected_ms {start:.0f} last_ms {lane['last_ms']:.0f}")
        for name in (f"@s/{seat}", f"{seat}/{seat}"):
            if any(name in r for r in rows):
                walked = {ms: math.dist(place(rows, name, start), place(rows, name, start + ms))
                          for ms in (1000, min(1000, hold))}
                print(f"   {name} walked {walked[1000]:.1f} cm in the first second"
                      + (f", {walked[min(1000, hold)]:.1f} cm in the {hold:.0f} ms of the hold" if hold < 1000 else ""))
    if not WATCHING:
        return
    path = folder / "stand.json"
    waited_for("samples", path.exists, 30)
    samples = json.loads(path.read_text(encoding="utf8"))
    path.replace(folder / f"stand-{result.get('id')}.json")
    print("   sample errors", sorted({s["error"] for s in samples if "error" in s}) or "none")
    for name in names:
        lane = lanes.get(name.split("/")[1])
        if not lane or "start_host_us" not in result:
            continue
        timed = [((s["t"] + ENGINE_CLOCK) * 1000 - result["start_host_us"] / 1000, s["rows"][name])
                 for s in samples if name in s["rows"]]
        # The first 250 ms are left out: a pawn starts late by the lag between the machines.
        held = [(ms, row) for ms, row in timed if lane["injected_ms"] + 250 <= ms <= lane["last_ms"]]
        standing = [(ms, row) for ms, row in held if row.get("standing")]
        print(f"   {name} stands in {len(standing)} of {len(held)} samples of the hold",
              f"(samples from {timed[0][0]:.0f} to {timed[-1][0]:.0f} ms)" if timed else "(never sampled)")
        if standing:
            print(f"   {name} first standing at {standing[0][0]:.0f} ms", json.dumps(standing[0][1]))


def judged(result, walkers=()):
    RESULTS.append(result)
    rows = result.get("trace") or []
    gaps = [(b["ms"] - a["ms"], a["ms"]) for a, b in zip(rows, rows[1:])]
    print(" ", result.get("verdict"), result.get("verdict_reason", ""), result.get("checks"),
          result.get("check_notes", ""), "stopped", result.get("stopped", "-"),
          "widest sample gap of the whole run %d ms at %d ms" % max(gaps) if gaps else "")
    for seat in walkers:
        walked_far_enough(result, seat)
    assert result.get("verdict") == "PASS" and result.get("input_released"), result
    return result


def join(call, folder):
    """Both players have joined the dedicated server and every machine counts the same players."""
    state = call("describe")
    print("  server", state.get("server"), "seats", [(n["seat"], n.get("ready"), n.get("reason"))
                                                      for n in state["peers"] if n["seat"]])
    for row in state["peers"]:
        if row.get("network") or row.get("net"):
            print("  network", row["seat"], row.get("network") or row.get("net"))
    pawn = peers.read(call, "@s/pawn(@c1)")
    print("  identity of the first pawn", pawn.get("NetGUID"))
    assert str(pawn.get("NetGUID")).startswith("iris:") == IRIS, f"asked for Iris {IRIS}, but the id is {pawn}"
    show(agreed(call, ["gs:PlayerArray.num", "ps(@c1):PlayerId", "ps(@c2):PlayerId"], 60))
    show(agreed(call, ["pawn(@c1)#attr:Health", "pawn(@c2)#attr:Health", "ps(@c1):Score"], 90))


def move(call, folder):
    """Both walk. Each pawn moves on the server, and both clients' copies end where the server's does."""
    observe = [watched("s1", "@s", "@c1"), watched("s2", "@s", "@c2"), watched("own1", "@c1", "@c1"),
               watched("own2", "@c2", "@c2"), watched("seen1", "@c2", "@c1"), watched("seen2", "@c1", "@c2")]
    checks = [dict(id=f"moved{i}", track=f"s{i}", within_ms=4000, displacement_cm_min=50) for i in (1, 2)]
    checks += [converges(f"{view}{i}", f"s{i}", f"{view}{i}") for i in (1, 2) for view in ("own", "seen")]
    accepted(folder, call)
    if WATCHING:
        first, second = player_ids(call)
        watch(folder, first, {"@c1": first, "@c2": second})
    result = peers.run(call, case({"@c1": ["do IA_Move --value=0,1 --ticks 60"],
                                   "@c2": ["do IA_Move --value=0,-1 --ticks 60"]}, observe, checks,
                                  timeout=20000))    # 60 inputs have taken 8.2 s, and 4 s are watched.
    report(folder, result, ["@s/@c1", "@c1/@c1", "@s/@c2", "@c2/@c2"])
    global MOVED
    MOVED = result
    judged(result, ["@c1", "@c2"])
    print("  disagreement", result.get("disagreement"))


def damage(call, folder):
    """Damage on the server reaches every machine, and ends another player's wait on it."""
    unprotected(call)
    ids = player_ids(call)
    paths = ["pawn(@c1)#attr:Health", "pawn(@c2)#attr:Health"]

    def hurt(c):
        time.sleep(.3)
        server(folder, ids, "DamageSelf 25")
    report = peers.compare(hooked(call, hurt), paths, 2)
    check(report, "ok")
    show(report)
    for row in report["paths"]:
        assert row["agree"] and set(row.get("first_changed_ms", ())) == {"@s", "@c1", "@c2"}, row

    now = health(report["paths"][0])["@s"]
    run_id, reply = submit(call, lanes(
        call, f"@c2 [until '@s/pawn(@c1)#attr:Health<{now}' within=8; do IA_Move --value=0,1 --ticks 10]", 12),
        timeout=12)
    check(reply, "running")
    time.sleep(.5)
    server(folder, ids, "DamageSelf 25")
    result = check(finish(call, run_id), "completed")
    wait = result["lanes"][0]
    print("  wait", {k: wait.get(k) for k in ("met_ms", "value", "coordination", "stopped")})
    assert "met_ms" in wait and result["input_released"], result

    # What only the server has, and a value inside one of the pawn's components.
    report = peers.compare(call, ["gm:bStartPlayersAsSpectators", "pawn(@c1)/CharMoveComp:MaxWalkSpeed"])
    check(report, "ok")
    show(report)
    mode = report["paths"][0]
    assert health(mode)["@c1"] == health(mode)["@c2"] == "server_only" and report["paths"][1]["agree"], report


def death(call, folder):
    """One player dies. Every machine sees it, and the other player's lane is not disturbed."""
    unprotected(call)
    first = player_ids(call)[0]

    def kill(c):
        time.sleep(.5)
        server(folder, [first], "DamageSelfDestruct")
    report = peers.compare(hooked(call, kill), ["pawn(@c1)#attr:Health", "ps(@c1)#tag:Status.Death.Dying"], 3)
    check(report, "ok")
    show(report)
    for row in report["paths"]:
        assert row["agree"] and set(row.get("first_changed_ms", ())) == {"@s", "@c1", "@c2"}, row
    assert health(report["paths"][0])["@s"] == 0, report


def respawn(call, folder):
    """The dead player comes back. A lane which follows walks the new pawn, and every machine agrees on it."""
    unprotected(call)    # After the death step this waits for the new pawn.
    first = player_ids(call)[0]
    observe = [watched("s1", "@s", "@c1"), watched("seen1", "@c2", "@c1")]
    checks = [dict(id="dead", path="pawn(@c1)#attr:Health", cmp="<", value=1, within_ms=5000, hold_ms=500),
              dict(id="alive", path="pawn(@c1)#attr:Health", agree=["@s", "@c1", "@c2"], pawn="respawned",
                   within_ms=17000),
              dict(id="walked", track="s1", pawn="respawned", within_ms=17000, displacement_cm_min=50),
              converges("seen", "s1", "seen1")]
    # With Iris, held input first moved a new pawn about 2.5 s after the server had spawned it.
    moves = {"@c1": ["until '@s/pawn(@c1)#attr:Health<1' within=6",
                     "until '@s/pawn(@c1)#attr:Health>99' within=10", "wait 3", "do IA_Move --value=0,1 --ticks 40"],
             "@c2": ["do IA_Move --value=0,1 --ticks 20"]}

    def kill(c):
        time.sleep(.5)
        server(folder, [first], "DamageSelfDestruct")
    result = judged(peers.run(hooked(call, kill), case(moves, observe, checks, follow=("@c1",), timeout=30000)))
    print("  pawns", {k: [(p["from_ms"], p.get("gone_ms")) for p in v] for k, v in result.get("tracks", {}).items()})
    print("  waits", [(r["peer"], r.get("met_ms"), r.get("value")) for r in result["lanes"] if r.get("route") == "until"])
    show(agreed(call, ["pawn(@c1)#attr:Health", "ps(@c1)#tag:Status.Death.Dying", "gs:PlayerArray.num"]))


def rejoin(call, folder):
    """One player leaves and joins again while the other keeps playing. The run goes on to its end."""
    second = player_ids(call)[1]
    plan = ("@c1 [do IA_Move --value=0,1 --ticks 30; wait 9; do IA_Move --value=0,-1 --ticks 30; wait 9; "
            "do IA_Move --value=0,1 --ticks 30]")
    run_id, reply = submit(call, lanes(call, plan, 28), timeout=28)
    check(reply, "running")
    time.sleep(.5)
    begin = time.monotonic()
    tell(folder, LEAVE % second)
    waited_for("departure", lambda: not seats(call).get("@c2", {}).get("ready"), 8)
    print(f"  left after {time.monotonic() - begin:.1f} s", seats(call).get("@c2", {}).get("reason", "no seat"))
    time.sleep(1)
    begin = time.monotonic()
    tell(folder, JOIN)
    waited_for("return", lambda: seats(call).get("@c2", {}).get("ready"), 18)
    running = call("collect", id=run_id)["status"]
    print(f"  back after {time.monotonic() - begin:.1f} s, run is {running}")
    result = check(finish(call, run_id), "completed")
    assert running == "running" and result["input_released"], result
    assert not [r for r in result["lanes"] if "stopped" in r], result["lanes"]
    show(agreed(call, ["gs:PlayerArray.num", "ps(@c2):PlayerId", "pawn(@c2)#attr:Health"], 30))
    if WATCHING:
        first, again = player_ids(call)    # A player who joins again can get a new PlayerId.
        watch(folder, first, {"@c2": again})
    observe = [watched("s2", "@s", "@c2"), watched("seen2", "@c1", "@c2"), watched("own2", "@c2", "@c2"),
               watched("s1", "@s", "@c1")]
    # Forward and 30 degrees to the right. Straight ahead, a pawn on the next spawn point stops the walk.
    result = peers.run(call, case({"@c2": ["do IA_Move --value=0.5,0.87 --ticks 40"]}, observe,
                                  [dict(id="moved", track="s2", within_ms=4000, displacement_cm_min=50),
                                   converges("seen", "s2", "seen2")]))
    report(folder, result, ["@s/@c2", "@c2/@c2", "@s/@c1"])
    judged(result, ["@c2"])


STEPS = (join, move, damage, death, respawn, rejoin)


def verify(pid, folder, only=None):
    def described():
        with session(pid) as call:
            return call("describe")
    waited_for("session", described, 180)
    if STATES:
        command(pid, "play", "stop", "--any")    # An earlier Play's pawns have the same names as the new ones.
        sample_states(folder)    # Before Play, so that nothing is waited for between Play and the walk.
    print("play", command(pid, "play", "restart", "--any", "--players", "2", "--server", "dedicated",
                          "--timeout", "240")["status"])
    failed = []
    with session(pid) as call:
        waited_for("both players", lambda: all(seats(call).get(s, {}).get("ready") for s in ("@c1", "@c2")), 90)
        for step in STEPS:
            if only and step is not join and step.__name__ not in only:    # join waits for the copies.
                continue
            print(step.__name__, flush=True)
            begin = time.monotonic()
            try:
                step(call, folder)
            except Exception as problem:    # The later steps still run, so one match shows every failure.
                traceback.print_exc()
                failed.append(step.__name__)
                print(f"FAIL {step.__name__}: {str(problem)[:400]}", flush=True)
            else:
                print(f"PASS {step.__name__} {time.monotonic() - begin:.1f} s", flush=True)
            (folder / "results.json").write_text(json.dumps(RESULTS), encoding="utf8")
        if STATES:
            show_starts(folder, call)
    assert not failed, f"failed: {', '.join(failed)}"


def opened():
    """The editor an earlier run left open, if it is still there."""
    try:
        kept = json.loads(OPEN.read_text(encoding="utf8"))
    except (OSError, ValueError):
        return None
    folder = Path(kept["folder"])
    return (kept["pid"], folder, kept.get("iris", False)) if kept["pid"] in editors(folder.name) else None


def launch(engine, project, iris):
    folder = Path(tempfile.mkdtemp(prefix="pwlyra"))
    (folder / "start.py").write_text(STARTUP, encoding="utf8")
    editor = detached([
        str(Path(engine) / "Engine/Binaries/Win64/UnrealEditor.exe"),
        str(Path(project) / "LyraStarterGame.uproject"), "-PawnWire", "-PawnWireDrive", "-RenderOffscreen",
        "-ResX=1280", "-ResY=720", "-unattended", "-nosplash", "-NoLiveCoding",
        # Sound stays on: without an audio device Lyra's respawn timer raises a script error on every death,
        # which fails the case. An editor without focus is silent.
        "-ini:EditorPerProjectUserSettings:[/Script/UnrealEd.LevelEditorMiscSettings]:bAllowBackgroundAudio=False",
        # Lyra has its Iris settings but leaves the plugin off, and the switch alone falls back in silence.
        *(["-EnablePlugins=Iris", "-UseIrisReplication=1"] if iris else []),
        "-ExecCmds=t.MaxFPS 60,py " + (folder / "start.py").as_posix(), "-abslog=" + str(folder / "editor.log"), *report_block.FLAGS],
        env=dict(os.environ, UE_SKIP_UBT_SDK_SETUP="1"),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    OPEN.write_text(json.dumps(dict(pid=editor.pid, folder=str(folder), iris=iris)), encoding="utf8")
    print("editor", editor.pid, "log", folder / "editor.log", flush=True)

    def loaded():
        assert editor.poll() is None, f"the editor ended, see {folder / 'editor.log'}"
        return (folder / "loaded").exists()
    waited_for("level", loaded, 600)
    try:
        report_block.wait_blocked(editor.pid)
    except RuntimeError:
        tell(folder, "unreal.SystemLibrary.quit_editor()")
        raise
    return editor.pid, folder, iris


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project", default="C:/Unreal Projects/LyraStarterGame")
    parser.add_argument("--engine", default="E:/Unreal Engine/UE_5.9")
    parser.add_argument("--iris", action="store_true", help="replicate with Iris")
    parser.add_argument("--only", help="run only these steps, separated by commas")
    parser.add_argument("--watch", action="store_true", help="sample the walking pawns in move and rejoin")
    parser.add_argument("--state", action="store_true",
                        help="sample from before Play whether each client's input is bound")
    parser.add_argument("--close", action="store_true", help="close the editor left open and do nothing else")
    args = parser.parse_args()
    kept = opened()
    if args.close:
        if kept:
            tell(kept[1], "unreal.SystemLibrary.quit_editor()")
            waited_for("closed editor", lambda: not opened(), 90)
            OPEN.unlink()
        print("closed" if kept else "no editor was open")
        return
    if kept and kept[2] != args.iris:
        raise SystemExit("an editor with the other replication system is open. Close it first with --close")
    global IRIS, WATCHING, STATES
    IRIS, WATCHING, STATES = args.iris, args.watch, args.state
    pid, folder, _ = kept or launch(args.engine, args.project, args.iris)
    verify(pid, folder, args.only and args.only.split(","))
    print("PASS lyra_live. The editor stays open; close it with --close")


if __name__ == "__main__":
    main()
