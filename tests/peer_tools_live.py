# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""The other tools on one player of a multiplayer match, in one open test editor.

py -3 -m tests.warm peer_tools_live

A dedicated server and two clients. @c1 keeps the focus, a text box with its own words, a handle from nearby
and a plan that is still running. Every tool runs on @c2. After each call, one check covers them all: @c1 has
what it had, and the default target is the same.
"""
import sys
import time
import traceback
from pathlib import Path

from cli import pw
from .live import session, check
from .match_live import command, editor_python, finish, lanes, probe, start, stock, submit

# The test project does not enable the Iris plugin, so its module is loaded before Iris is switched on.
IRIS = ("import unreal\nunreal.load_module('IrisCore')\n"
        "unreal.SystemLibrary.execute_console_command(None, 'net.Iris.UseIrisReplication {}')")
# An actor saved in the level, as most doors and pickups are. It is taken out again, and nothing is saved.
# A pawn replicates by default, which a placed mesh cannot be told to do on the instance.
PLACED = ("import unreal\n"
          "a = unreal.EditorLevelLibrary.spawn_actor_from_class(unreal.DefaultPawn, unreal.Vector(400, 0, 600))\n"
          "a.tags = ['PWIrisPlaced']")
REMOVE = ("import unreal\n"
          "for a in unreal.EditorLevelLibrary.get_all_level_actors():\n"
          "    if a.actor_has_tag('PWIrisPlaced'): unreal.EditorLevelLibrary.destroy_actor(a)")


def iris_match(pid, test):
    """One Play session on Iris, with an actor placed in the level, and everything put back after it."""
    engine = stock()
    # The level is edited between Play sessions.
    check(command(pid, "play", "stop", "--any"), "ok")
    try:
        editor_python(engine, PLACED)
        editor_python(engine, IRIS.format(1))
        command(pid, "play", "restart", "--any", "--players", "2", "--server", "dedicated")
        with session(pid) as call:
            test(call)
    finally:
        editor_python(engine, IRIS.format(0))
        check(command(pid, "play", "stop", "--any"), "ok")
        editor_python(engine, REMOVE)
        command(pid, "play", "start", "--single")


def iris_identity(call):
    """The same actor has one Iris id on the server and both clients, and no two actors share one."""
    peers_ = ("@s", "@c1", "@c2")

    def ids():
        found = {p: {row["key"]: row for row in probe(call, "tools_iris", p)["actors"]} for p in peers_}
        for p, rows in found.items():
            print(p, {k: (r["id"], r["complete"]) for k, r in rows.items()}, flush=True)
        return found

    probe(call, "tools_iris", "@s", spawn="PWIrisSpawned")
    probe(call, "tools_iris", "@c1", spawn="PWIrisLocal")
    time.sleep(1)
    first = ids()
    shared = set(first["@s"]) - {"PWIrisLocal"}
    assert {"game state", "world settings", "PWIrisPlaced", "PWIrisSpawned"} <= shared, sorted(shared)
    assert sum(k.startswith("pawn ") for k in shared) == 2 and sum(k.startswith("state ") for k in shared) == 2
    for key in shared:
        rows = [first[p][key] for p in peers_]
        assert all(r["valid"] and r["complete"] for r in rows) and len({r["id"] for r in rows}) == 1, (key, rows)
    # Two actors never match, and an actor which only one client has, has no identity.
    for p in peers_:
        known = [r["id"] for r in first[p].values() if r["valid"]]
        assert len(known) == len(set(known)), (p, first[p])
    local = first["@c1"]["PWIrisLocal"]
    assert not local["valid"] and not local["complete"], local
    # A respawned pawn has a new identity, again the same everywhere and nobody else's.
    player = next(k for k in shared if k.startswith("pawn "))
    probe(call, "tools_iris", "@s", spawn="respawn", player=int(player.split()[1]))
    time.sleep(1)
    second = ids()
    rows = [second[p][player] for p in peers_]
    assert all(r["complete"] for r in rows) and len({r["id"] for r in rows}) == 1, rows
    assert rows[0]["id"] not in {r["id"] for r in first["@s"].values()}, (rows, first["@s"])


class Match:
    def __init__(self, call):
        self.call = call
        self.target = self.handle = self.run = None

    def tool(self, peer, *args):
        """What a person types, on this connection."""
        return pw.execute(self.call, pw.parse([*args, "--peer", peer]))

    def menu(self, command, peer, **kw):
        return probe(self.call, "tools_" + command, peer, **kw)

    def state(self, peer):
        return self.menu("state", peer)

    def open(self):
        for peer in ("@c1", "@c2"):
            self.menu("menu", peer)
        time.sleep(.5)    # The menus are laid out on the next frame.
        self.menu("focus", "@c1", text="alpha")
        self.target = self.call("describe")["target"]
        self.handle = check(self.tool("@c1", "nearby", "--cm", "100000", "--limit", "15"), "ok")["actors"][0]["handle"]

    def unchanged(self):
        state = self.state("@c1")
        assert state["focused"] and state["text"] == "alpha", state
        assert self.call("describe")["target"] == self.target

    def kept(self):
        """@c1's handle still names its actor. Its own text box has to be left first."""
        self.menu("blur", "@c1")
        check(self.tool("@c1", "inspect", self.handle), "ok")
        self.menu("focus", "@c1")


def reads(match):
    """nearby and inspect, each once with success and once with a failure."""
    found = check(match.tool("@c2", "nearby", "--cm", "2000", "--limit", "8"), "ok")
    assert found["peer"] == "@c2" and found["actors"], found
    match.unchanged()
    # The command line refuses a limit over 15 itself, so the plugin's refusal is asked for directly.
    refused = match.call("read", query="nearby", cm=1000, limit=99, peer="@c2", **{"class": ""})
    assert refused["status"] == "invalid_search" and "1 to 15" in refused["reason"], refused
    match.unchanged()

    pawn = check(match.tool("@c2", "inspect", "pawn"), "ok")
    assert pawn["peer"] == "@c2", pawn
    check(match.tool("@c2", "inspect", found["actors"][0]["handle"]), "ok")
    match.unchanged()
    # A handle belongs to the seat which was given it.
    refused = match.tool("@c2", "inspect", match.handle)
    assert refused["status"] != "ok", refused
    check(match.tool("@c2", "inspect", "actor(PWNothing)"), "ambiguous_actor")
    match.unchanged()
    near = check(match.tool("@c2", "inspect", "near", "--match", "Jump"), "ok")
    assert near["peer"] == "@c2" and near["actors"], near
    match.unchanged()
    check(match.tool("@s", "inspect", "pawn"), "no_player")    # A dedicated server has no window.
    check(match.tool("@c9", "nearby"), "unknown_peer")
    match.unchanged()
    # @c1 is typing: its own window is private, the other one is not.
    check(match.tool("@c1", "inspect", match.handle), "private_input")
    match.kept()
    match.unchanged()


def pictures(match):
    """The listing, the labels and a picture of one window."""
    listed = check(match.tool("@c2", "ui"), "ok")
    names = {row.get("name") for row in listed["widgets"]}
    assert {"Chat", "ReadyButton"} <= names and listed["peer"] == "@c2", listed
    match.unchanged()
    labels = check(match.tool("@c2", "read", "hud"), "ok")
    text = {row["text"] for row in labels["labels"]}
    assert "Lobby @c2" in text and "Lobby @c1" not in text, labels
    match.unchanged()
    check(match.tool("@c9", "ui"), "unknown_peer")
    match.unchanged()

    def picture(peer):
        shot = check(match.tool(peer, "shot", "--width", "640"), "ok")
        data = Path(shot["path"]).read_bytes()
        assert data.startswith(b"\x89PNG") and len(data) > 1000 and shot["width"] <= 640, shot    # A small window is not enlarged.
        print("shot", peer, shot["path"])

    picture("@c2")
    match.unchanged()
    # A player who is typing gives no picture and no labels. The other one still does.
    check(match.tool("@c1", "shot"), "private_input")
    check(match.tool("@c1", "read", "hud"), "private_input")
    match.unchanged()
    match.menu("focus", "@c2", text="beta")
    check(match.tool("@c2", "shot"), "private_input")
    check(match.tool("@c2", "inspect", "pawn"), "private_input")
    picture("@c1")
    match.menu("focus", "@c1")
    match.unchanged()


def while_running(match):
    """Reads and pictures answer while a plan runs, and leave it running."""
    match.menu("blur", "@c1")    # Nothing drives while a player is typing.
    run_id, reply = submit(match.call, lanes(match.call, "@c1 [wait 4; do IA_Move --value=0,1 --ticks 10]", 12),
                           timeout=12)
    check(reply, "running")
    check(match.tool("@c2", "nearby"), "ok")
    check(match.tool("@c2", "shot"), "ok")
    assert match.call("collect", id=run_id)["status"] == "running"
    result = check(finish(match.call, run_id), "completed")
    assert result["input_released"] and not result.get("stopped"), result
    check(match.tool("@c1", "inspect", match.handle), "ok")
    match.menu("focus", "@c1")
    match.unchanged()


def lag(match):
    """Two senders slowed at once, so both directions are, and each gets its own settings back."""
    call = match.call
    match.menu("blur", "@c1")
    baseline = call("describe")["network"]

    def rows(*senders):
        return [dict(peer=p, outbound=dict(NetPktLag=ms, NetPktLoss=0, NetPktDup=0, NetPktOrder=False))
                for p, ms in senders]

    def send(setup):
        return submit(call, lanes(call, "@c2 [do IA_Move --value=0,1 --ticks 10]", 12), timeout=12, setup=setup)

    run_id, reply = send(rows(("@c2", 80), ("@s", 40)))
    check(reply, "running")
    slowed = call("describe")["network"]
    assert slowed["@c2"]["NetPktLag"] == 80 and slowed["@s"]["NetPktLag"] == 40, slowed
    assert slowed["@c1"] == baseline["@c1"], slowed
    stopped = check(call("control", id=run_id, command="cancel"), "cancelled")
    assert stopped["network"] == slowed, stopped
    assert stopped["cleanup"] and stopped["restored"] == stopped["baseline"] == baseline, stopped
    assert call("describe")["network"] == baseline
    # A refused list changes no sender, also not the ones before the bad entry.
    for setup, why in ((rows(("@c2", 80), ("@c2", 40)), "duplicate_sender"),
                       (rows(("@c2", 80), ("@c9", 40)), "invalid_sender"),
                       (rows(("@c2", 80), ("@s", 9000)), "invalid_profile"),
                       ([], "invalid_profile")):
        run_id, reply = send(setup)
        check(reply, why)
        assert call("describe")["network"] == baseline, reply
    match.menu("focus", "@c1")
    match.unchanged()


def one_player(pid):
    """--peer has no meaning with one player, and is not quietly ignored."""
    command(pid, "play", "restart", "--any", "--single")
    with session(pid) as call:
        for args in (["nearby"], ["shot"], ["ui"]):
            check(pw.execute(call, pw.parse([*args, "--peer", "@c2"])), "requires_multiplayer")
        check(pw.execute(call, pw.parse(["nearby"])), "ok")


def compared(call):
    """One comparison of a pawn, a player state, the game state and an actor spawned during play."""
    probe(call, "tools_iris", "@s", spawn="PWIrisSpawned")
    time.sleep(1)
    answer = check(pw.execute(call, pw.parse(["compare", "pawn(@c1):bIsCrouched", "ps(@c2):Score",
                                              "gs:PlayerArray.num", "actor(TargetPoint):bHidden"])), "ok")
    for row in answer["paths"]:
        assert row["agree"] and set(row["values"]) == {"@s", "@c1", "@c2"}, row


CHECKS = [reads, pictures, while_running, lag]


def iris_tools(call):
    """The same tools on a match which replicates through Iris, then the comparison."""
    state = call("describe")
    assert state["ready"], state
    match = Match(call)
    match.open()
    for test in CHECKS:
        test(match)
        print("iris", test.__name__, "ok", flush=True)
    compared(call)


# Each opens its own match, on Iris.
IRIS_CHECKS = [iris_identity, iris_tools]


def verify(pid, only=()):
    failed = []

    def judged(name, test):
        if only and name not in only:
            return
        begin = time.monotonic()
        try:
            test()
            print("PASS", name, f"{time.monotonic() - begin:.1f} s", flush=True)
        except Exception as error:
            traceback.print_exc()
            print("FAIL", name, f"{type(error).__name__}: {str(error)[:600]}", flush=True)
            failed.append(name)

    try:
        if not only or any(test.__name__ in only for test in CHECKS):
            start(pid, 2, "dedicated")
            with session(pid) as call:
                match = Match(call)
                match.open()
                for test in CHECKS:
                    judged(test.__name__, lambda: test(match))
        judged("one_player", lambda: one_player(pid))
        for test in IRIS_CHECKS:
            judged(test.__name__, lambda: iris_match(pid, test))
    finally:
        command(pid, "play", "restart", "--any", "--single")
    assert not failed, failed


if __name__ == "__main__":
    verify(int(sys.argv[1]), sys.argv[2:])
