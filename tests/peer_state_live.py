# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""The eight seeded bugs of multiplayer state, each explained and beside a healthy twin, in one open test
editor: waits, case checks and refusals as well. A listen and a dedicated server, Push Model off and on. The
other explanations are judged in one match, each beside a client or a moment where the value does arrive. The
fixes of the review before the last stage share a match of their own.

py -3 -m tests.warm peer_state_live
py -3 -m tests.warm peer_state_live:skip_owner,initial_only
py -3 -m tests.warm peer_state_live:actor_gone
py -3 -m tests.warm peer_state_live:iris        the bugs, reasons and fixes again, on Iris
"""
import sys
import time
import traceback

from cli import peers
from .live import session, check
from .lyra_live import JOIN
from .match_live import (command, editor_python, finish, hooked, lanes, probe, seats, start, stock, submit,
                         until)

OTHERS = {"listen": ["@c2"], "dedicated": ["@c1", "@c2"]}


def push_model(pid, on):
    command(pid, "play", "stop", "--any")
    said = editor_python(stock(), "import unreal\n"
                         f"unreal.SystemLibrary.execute_console_command(None, 'Net.IsPushModelEnabled {on}')\n"
                         "str(unreal.SystemLibrary.get_console_variable_int_value('Net.IsPushModelEnabled'))")
    assert str(on) in str(said), said


def fixtures(call, owner="@c2"):
    """The fixture's classes, actors and pawns, ready on every machine. The owned door belongs to "owner"."""
    probe(call, "state_setup", owner)
    for seat in seats(call):
        end = time.monotonic() + 30
        while call("match_probe", command="state_ready", peer=seat)["status"] != "ok":
            assert time.monotonic() < end, f"{seat} has no fixture"
            time.sleep(.1)
    time.sleep(.5)


def setup(pid, server):
    """A match with the fixture ready."""
    start(pid, 2, server)
    with session(pid) as call:
        fixtures(call)


def change(call, prop, value, peer="@c1", **where):
    probe(call, "state_set", peer, property=prop, value=value, **where)


def compared(call, paths, seconds=1.5, then=None):
    """A comparison, with what a game does while it watches."""
    def act(c):
        time.sleep(.2)
        then(c)
    report = peers.compare(hooked(call, act) if then else call, paths, seconds)
    assert report["status"] == "ok", report
    return {row["path"]: row for row in report["paths"]}, report


def final(row, machine):
    value = row["values"][machine]
    return value["unavailable"] if isinstance(value, dict) else value


def reasons(row):
    return {d["peer"]: d["reason"] for d in row.get("differences", [])}


def expect(row, server_value, others, reason, machines):
    """The server shows one value, the named machines another, each for the same reason."""
    assert final(row, "@s") == server_value and not row["agree"], row
    for machine in machines:
        assert final(row, machine) == others and reasons(row).get(machine) == reason, (machine, row)


def healthy(row, value):
    assert row["agree"] and all(final(row, m) == value for m in row["values"]), row
    assert "differences" not in row, row


# 1: the server changes a property that is not replicated. Twin: a replicated one with its display.
def not_replicated(call, server, push):
    def act(c):
        change(c, "Shield", 50)
        change(c, "Health", 80)
    rows, report = compared(call, ["pawn(@c1):Shield", "pawn(@c1):Health", "pawn(@c1):ShownHealth"], then=act)
    expect(rows["pawn(@c1):Shield"], 50, 100, "not_replicated", OTHERS[server])
    assert rows["pawn(@c1):Shield"]["first_changed_ms"].keys() == {"@s"}, rows
    healthy(rows["pawn(@c1):Health"], 80)
    healthy(rows["pawn(@c1):ShownHealth"], 80)


# 2: a value only its owner receives. Twin: one everybody receives.
def owner_only(call, server, push):
    def act(c):
        change(c, "Ammo", 20)
        change(c, "Stamina", 60)
    rows, _ = compared(call, ["pawn(@c1):Ammo", "pawn(@c1):Stamina"], then=act)
    row = rows["pawn(@c1):Ammo"]
    expect(row, 20, 30, "owner_only", ["@c2"])
    assert [d for d in row["differences"] if d["peer"] == "@c2"][0]["expected"], row
    if server == "dedicated":
        assert final(row, "@c1") == 20 and "@c1" not in reasons(row), row
    healthy(rows["pawn(@c1):Stamina"], 60)


# 3: a client changes its own copy.
def client_change(call, server, push):
    rows, _ = compared(call, ["pawn(@c2):Stamina"],
                       then=lambda c: probe(c, "state_local", "@c2", property="Stamina", value=10))
    row = rows["pawn(@c2):Stamina"]
    assert final(row, "@s") == 100 and final(row, "@c2") == 10, row
    assert reasons(row) == {"@c2": "changed_here"}, row
    assert "@s" not in row["first_changed_ms"] and "@c2" in row["first_changed_ms"], row


# 4: a server call from an actor the client does not own. Twin: the same call on an owned one.
def dropped_call(call, server, push):
    rows, report = compared(call, ["actor(PWOwnedDoor):Opened"],
                            then=lambda c: probe(c, "state_open", "@c2", actor="PWOwnedDoor"))
    healthy(rows["actor(PWOwnedDoor):Opened"], True)
    assert "dropped_calls" not in report, report
    iris = peers.read(call, "@s/pawn(@c1)")["NetGUID"].startswith("iris:")
    assert report.get("dropped_calls_unavailable") == ("iris" if iris else None), report
    rows, report = compared(call, ["actor(PWLooseDoor):Opened"],
                            then=lambda c: probe(c, "state_open", "@c2", actor="PWLooseDoor"))
    healthy(rows["actor(PWLooseDoor):Opened"], False)
    if iris:
        # The engine drops the call without a warning there, and a report and a case both say so.
        assert "dropped_calls" not in report and report["dropped_calls_unavailable"] == "iris", report
        result = ran(call, case([dict(id="opened", path="actor(PWLooseDoor):Opened", cmp="=", value=True,
                                      within_ms=1500)]),
                     lambda c: probe(c, "state_open", "@c2", actor="PWLooseDoor"))
        assert result["verdict"] == "FAIL" and result["dropped_calls_unavailable"] == "iris", result
        return
    calls = report["dropped_calls"]
    assert [(c["function"], c["server_actor"]) for c in calls] == [("Server_Open", "PWLooseDoor")], report
    assert "dropped" in report["advice"], report


# 5: an actor that does not replicate. Twin: one that does.
def actor_not_replicated(call, server, push):
    def act(c):
        change(c, "Charge", 50, actor="PWGhost")
        change(c, "Charge", 50, actor="PWSolid")
    rows, _ = compared(call, ["actor(PWGhost):Charge", "actor(PWSolid):Charge"], then=act)
    expect(rows["actor(PWGhost):Charge"], 50, "not_present", "actor_not_replicated", OTHERS[server])
    healthy(rows["actor(PWSolid):Charge"], 50)


# 6: the actor replicates and the component holding the value does not. Twin: a component that does.
def component_not_replicated(call, server, push):
    def act(c):
        change(c, "Current", 50, actor="PWBoard", component="LooseHealth")
        change(c, "Current", 50, actor="PWBoard", component="SyncedHealth")
    rows, _ = compared(call, ["actor(PWBoard)/LooseHealth:Current", "actor(PWBoard)/SyncedHealth:Current"],
                       then=act)
    expect(rows["actor(PWBoard)/LooseHealth:Current"], 50, 100, "component_not_replicated", OTHERS[server])
    healthy(rows["actor(PWBoard)/SyncedHealth:Current"], 50)


# 7: Push Model and a change that was never marked dirty. Twin: the same change, marked.
def never_dirty(call, server, push):
    def act(c):
        change(c, "Unmarked", 50, actor="PWPush", unmarked=True)
        change(c, "Marked", 50, actor="PWPush")
    rows, _ = compared(call, ["actor(PWPush):Unmarked", "actor(PWPush):Marked"], then=act)
    healthy(rows["actor(PWPush):Marked"], 50)
    row = rows["actor(PWPush):Unmarked"]
    if not push:
        # Without Push Model an unmarked change is sent like any other, and nothing is suggested.
        healthy(row, 50)
        return
    expect(row, 50, 100, "cause_unknown", OTHERS[server])
    assert all(d.get("possible") == "never_marked_dirty" for d in row["differences"]), row


# 8: the value arrives and the game's own display is not updated. Twin: Health and ShownHealth, in check 1.
def stale_display(call, server, push):
    def act(c):
        change(c, "Armor", 40)
        change(c, "ShownArmor", 40)
    rows, _ = compared(call, ["pawn(@c1):Armor", "pawn(@c1):ShownArmor"], then=act)
    healthy(rows["pawn(@c1):Armor"], 40)
    row = rows["pawn(@c1):ShownArmor"]
    expect(row, 40, 100, "not_replicated", OTHERS[server])
    assert all("each machine sets its own" in d["detail"] for d in row["differences"]), row


# The other answers, each beside a client or a moment where the value does arrive.
def conditioned(call, name, reason, without, expected=True):
    """A variable of @c1's pawn that one client receives and the other is never going to."""
    rows, _ = compared(call, [f"pawn(@c1):{name}"], then=lambda c: change(c, name, 50))
    row = rows[f"pawn(@c1):{name}"]
    assert final(row, "@s") == 50, row
    for machine in ("@c1", "@c2"):
        if machine in without:
            assert final(row, machine) == 100 and reasons(row).get(machine) == reason, (machine, row)
        else:
            assert final(row, machine) == 50 and machine not in reasons(row), (machine, row)
    assert all(bool(d.get("expected")) == expected for d in row["differences"]), row


def skip_owner(call):
    conditioned(call, "Others", "skip_owner", ["@c1"])


def only_simulated(call):
    conditioned(call, "SimOnly", "only_simulated", ["@c1"])


def only_autonomous(call):
    conditioned(call, "AutoOnly", "only_autonomous", ["@c2"])


def never_sent(call):
    conditioned(call, "Replayed", "never_sent", ["@c1", "@c2"])
    rows, _ = compared(call, ["pawn(@c1):Stamina"], then=lambda c: change(c, "Stamina", 70))
    healthy(rows["pawn(@c1):Stamina"], 70)    # The same pawn, at the same moment.


def only_relevant_to_owner(call):
    rows, _ = compared(call, ["actor(PWPrivate):Charge"], then=lambda c: change(c, "Charge", 50, actor="PWPrivate"))
    row = rows["actor(PWPrivate):Charge"]
    assert final(row, "@c2") == 50 and final(row, "@c1") == "not_present", row
    assert reasons(row) == {"@c1": "only_relevant_to_owner"}, row


def initial_only(call):
    rows, _ = compared(call, ["actor(PWBoard):Born"])
    healthy(rows["actor(PWBoard):Born"], 70)    # Its first value arrived with the actor.
    rows, _ = compared(call, ["actor(PWBoard):Born"], then=lambda c: change(c, "Born", 50, actor="PWBoard"))
    row = rows["actor(PWBoard):Born"]
    expect(row, 50, 70, "initial_only", ["@c1", "@c2"])


def game_condition(call):
    rows, _ = compared(call, ["actor(PWPush):Gated"], then=lambda c: change(c, "Gated", 50, actor="PWPush"))
    row = rows["actor(PWPush):Gated"]
    expect(row, 50, 100, "game_condition", ["@c1", "@c2"])
    change(call, "bOpen", True, actor="PWPush")
    rows, _ = compared(call, ["actor(PWPush):Gated"], then=lambda c: change(c, "Gated", 60, actor="PWPush"))
    healthy(rows["actor(PWPush):Gated"], 60)


def actor_dormant(call):
    probe(call, "state_dormancy", actor="PWSleeper", asleep=True)
    time.sleep(1)    # The server closes its channel to a dormant actor a moment later.
    rows, _ = compared(call, ["actor(PWSleeper):Charge"],
                       then=lambda c: change(c, "Charge", 50, actor="PWSleeper", quiet=True))
    expect(rows["actor(PWSleeper):Charge"], 50, 100, "actor_dormant", ["@c1", "@c2"])
    probe(call, "state_dormancy", actor="PWSleeper", asleep=False)
    rows, _ = compared(call, ["actor(PWSleeper):Charge"], then=lambda c: change(c, "Charge", 60, actor="PWSleeper"))
    healthy(rows["actor(PWSleeper):Charge"], 60)


def not_present(call):
    rows, _ = compared(call, ["actor(PWFar):Charge"], then=lambda c: change(c, "Charge", 50, actor="PWFar"))
    expect(rows["actor(PWFar):Charge"], 50, "not_present", "not_present", ["@c1", "@c2"])
    probe(call, "state_near", "@c2", actor="PWFar")
    rows, _ = compared(call, ["actor(PWFar):Charge"], then=lambda c: change(c, "Charge", 60, actor="PWFar"))
    healthy(rows["actor(PWFar):Charge"], 60)


REASONS = [skip_owner, only_simulated, only_autonomous, never_sent, only_relevant_to_owner, initial_only,
           game_condition, actor_dormant, not_present]


BUGS = [not_replicated, owner_only, client_change, dropped_call, actor_not_replicated,
        component_not_replicated, never_dirty, stale_display]


def reads(pid):
    with session(pid) as call:
        row = call("read", query="peer_state", paths=["@c1/ps(@c2):Score", "gs:PlayerArray.num",
                                                      "@c2/pawn(@c1)#exists", "@c2/gm:bStartPlayersAsSpectators"])
        check(row, "ok")
        values = {v["path"]: v for v in row["values"]}
        assert "value" in values["@c1/ps(@c2):Score"], values
        assert values["@c2/pawn(@c1)#exists"]["value"] is True, values
        assert values["@c2/gm:bStartPlayersAsSpectators"]["unavailable"] == "server_only", values
    # What a person types, on the command line.
    assert command(pid, "compare", "pawn(@c1):Health")["paths"][0]["path"] == "pawn(@c1):Health"


def refusals(pid):
    with session(pid) as call:
        for path, why in (("@s/pawn(@c1):Helth", "no_property"), ("pawn(@c9):Health", "unknown_seat"),
                          ("@c9/pawn(@c1):Health", "unknown_peer"), ("pawn:Health", "name_the_player"),
                          ("@s/actor(PWBoard)/Nope:Current", "no_component")):
            row = call("read", query="peer_state", paths=[path])
            assert row["status"] == why, (path, row)
        for step, why in (("until '@s/pawn(@c1):Helth<1'", "no_property"),
                          ("until '@s/pawn(@c1):Health=full'", "invalid_value")):
            _, reply = submit(call, lanes(call, f"@c1 [{step}; do IA_Move --value=0,1 --ticks 10]"))
            assert reply["status"] == why, (step, reply)


def waited(call, text, then=None, timeout=12):
    run_id, reply = submit(call, lanes(call, text, timeout), timeout=timeout)
    check(reply, "running")
    if then:
        time.sleep(.3)
        then(call)
    result = check(finish(call, run_id), "completed")
    assert result["input_released"] and result["cleanup"], result
    return {(row["peer"], row["index"]): row for row in result["lanes"]}


def waits(pid):
    with session(pid) as call:
        def act(c):
            time.sleep(.5)
            change(c, "Health", 90, "@c2")
        rows = waited(call, "@c1 [until '@s/pawn(@c2):Health<100' within=5; do IA_Move --value=0,1 --ticks 10] "
                            "| @c2 [until pawn(@c2):Health<100 within=5]", act)
        first, own = rows["@c1", 0], rows["@c2", 0]
        assert first["value"] == 90 and first["met_ms"] >= 500 and "coordination" in first, rows
        assert "coordination" not in own and "met_ms" in own, rows
        assert rows["@c1", 1]["injected_ms"] >= first["met_ms"], rows
        rows = waited(call, "@c1 [until pawn(@c1):Health<0 within=1; do IA_Move --value=0,1 --ticks 10] "
                            "| @c2 [until @c2/actor(PWGhost):Charge=10 within=1]")
        assert rows["@c1", 0]["stopped"] == "wait_unmet" and rows["@c1", 1]["sent"] is False, rows
        assert rows["@c2", 0]["stopped"] == "wait_never_arrived", rows

        def recompile(c):
            probe(c, "state_recompile")
            time.sleep(.5)
            change(c, "Charge", 10, actor="PWGhost")
        rows = waited(call, "@c1 [until '@s/actor(PWBoard):Watched.Charge=10' within=8]", recompile)
        assert rows["@c1", 0]["value"] == 10, rows


def case(checks, **extra):
    return dict(version=2, mode="verify", timeout_ms=20000, checks=checks, **extra,
                phases=[dict(id="move", ready_ms=3000, max_skew_ms=1000, max_late_ms=1000, parallel=[
                    dict(peer="@c1", steps=["do IA_Move --value=0,1 --ticks 30"])])])


def ran(call, document, then=None):
    def act(c):
        time.sleep(.2)
        then(c)
    result = peers.run(hooked(call, act) if then else call, document)
    assert result["status"] == "completed", result
    return result


def cases(pid):
    with session(pid) as call:
        def act(c):
            change(c, "Health", 70)
            change(c, "Armor", 45)
        document = case([
            dict(id="server", path="@s/pawn(@c1):Health", cmp="=", value=70, within_ms=3000),
            dict(id="agree", path="pawn(@c1):Health", agree=["@s", "@c1", "@c2"], within_ms=3000),
            dict(id="changes", path="@c2/pawn(@c1):Health", changes=True, within_ms=3000),
            dict(id="absent", path="@c2/actor(PWGhost)#exists", cmp="=", value=False, within_ms=2000),
            dict(id="walks", track="c1", within_ms=2000, displacement_cm_min=5)],
            observe=[dict(id="c1", peer="@s", motion="pawn(@c1)", point="root", NetRole="Authority")])
        result = ran(call, document, act)
        assert result["verdict"] == "PASS", (result["checks"], result.get("check_notes"), result.get("explain"))

        def wrong(c):
            change(c, "Shield", 55)
            change(c, "Ammo", 11)
        result = ran(call, case([
            dict(id="shield", path="@c2/pawn(@c1):Shield", cmp="=", value=55, within_ms=1500),
            dict(id="ammo", path="@c2/pawn(@c1):Ammo", cmp="=", value=11, within_ms=1500),
            dict(id="ghost", path="@c2/actor(PWGhost):Charge", cmp="=", value=100, within_ms=1500)]), wrong)
        assert result["verdict"] == "FAIL", result
        assert result["checks"] == dict(shield="FAIL", ammo="INCONCLUSIVE", ghost="INCONCLUSIVE"), result["checks"]
        assert result["check_notes"] == dict(ammo="owner_only", ghost="never_arrived"), result["check_notes"]
        assert any(e["reason"] == "not_replicated" for e in result["explain"]), result["explain"]

        result = ran(call, case([dict(id="opened", path="actor(PWLooseDoor):Opened", cmp="=", value=True,
                                      within_ms=1500)]),
                     lambda c: probe(c, "state_open", "@c2", actor="PWLooseDoor"))
        assert result["verdict"] == "FAIL" and result["dropped_calls"][0]["function"] == "Server_Open", result
        # A wait that the game never satisfies fails the case.
        document = case([])
        document["phases"][0]["parallel"][0]["steps"] = ["until pawn(@c1):Health<0 within=1"]
        result = ran(call, document)
        assert result["verdict"] == "FAIL" and result["checks"] == {"until @c1[0]": "FAIL"}, result


# Last: it leaves @c2 without the fixture's pawn.
def lost_pawn(pid):
    with session(pid) as call:
        rows = waited(call, "@c1 [until '@s/pawn(@c2):Health<0' within=8]", lambda c: probe(c, "kill", "@c2"))
        assert rows["@c1", 0]["stopped"] == "pawn_gone", rows


# The fixes of the review, each with its planted fault and a healthy twin. They share one dedicated match with
# two clients, and each also runs alone in a new one.
def ends(result):
    """The last value each machine showed at the path of a case's one check."""
    return {row["path"].split("/")[0]: row["points"][-1].get("value") for row in result["state"] if row.get("id")}


def one_value(value, **other):
    return {"@s": value, "@c1": value, "@c2": value, **other}


def changed_unseen(call):
    """Finding 2: only a change that was watched is one this machine is said to have made."""
    path = "pawn(@c2):Stamina"
    # @c2 alone differs and @c1 agrees with the server, which was taken for proof that @c2 changed it.
    probe(call, "state_local", "@c2", property="Stamina", value=10)
    rows, _ = compared(call, [path], 0)
    expect(rows[path], 100, 10, "cause_unknown", ["@c2"])
    assert final(rows[path], "@c1") == 100, rows
    probe(call, "state_local", "@c2", property="Stamina", value=10, everywhere=True)
    rows, _ = compared(call, [path], 0)
    expect(rows[path], 100, 10, "cause_unknown", ["@c1", "@c2"])
    probe(call, "state_local", "@c2", property="Stamina", value=100, everywhere=True)
    client_change(call, "dedicated", 0)    # Changed while it was watched.


def missing_copy(call):
    """Finding 9: a machine without a copy is told so, and not which rule the property has."""
    path = "actor(PWFar):OwnerCharge"
    rows, _ = compared(call, [path], 0)
    expect(rows[path], 100, "not_present", "not_present", ["@c1", "@c2"])
    assert not any(d.get("expected") for d in rows[path]["differences"]), rows
    probe(call, "state_near", "@c2", actor="PWFar")
    time.sleep(1)    # The clients are sent the actor.
    rows, _ = compared(call, [path], then=lambda c: change(c, "OwnerCharge", 50, actor="PWFar"))
    expect(rows[path], 50, 100, "owner_only", ["@c1", "@c2"])
    component_not_replicated(call, "dedicated", 0)    # A rule about what holds the value still comes first.


def actor_gone(call):
    """Findings 7 and 16: an actor that goes away is gone, unless another has taken its name."""
    paths = dict(server="actor(PWPickup)#exists", client="@c2/actor(PWPickup)#exists")
    # A new actor is noticed up to 200 ms late, so the absence has to be held for much longer than that.
    document = case([dict(id=name, path=path, cmp="=", value=False, within_ms=2000, hold_ms=1000)
                     for name, path in paths.items()])

    def spawn():
        probe(call, "state_spawn", actor="PWPickup")
        time.sleep(.5)    # It reaches the clients.

    def destroy(c):
        time.sleep(.3)    # With the 0.2 s which ran waits, 500 ms into the run.
        probe(c, "state_destroy", actor="PWPickup")

    def replace(c):
        destroy(c)
        time.sleep(.3)
        probe(c, "state_spawn", actor="PWPickup")

    spawn()
    result = ran(call, document)
    assert result["checks"] == dict(server="FAIL", client="FAIL"), (result["checks"], result.get("check_notes"))
    result = ran(call, document, destroy)
    assert result["verdict"] == "PASS", (result["checks"], result.get("check_notes"), result["state"])
    spawn()
    result = ran(call, document, replace)
    seen = {row["id"]: [p.get("value") for p in row["points"]] for row in result["state"] if row.get("id")}
    assert "PASS" not in result["checks"].values(), (result["checks"], seen)
    assert seen == dict(server=[True, False, True], client=[True, False, True]), seen
    probe(call, "state_destroy", actor="PWPickup")


def replaced_pawn(call):
    """Finding 4: the pawn that replaced another does not meet a wait which began on the first one."""
    wait = "until '@s/pawn(@c2):Health=100' within=5"

    def hurt_then(lane, then):
        change(call, "Health", 60, "@c2")
        return waited(call, lane, then)["@c1", 0]

    row = hurt_then(f"@c1 [{wait}]", lambda c: probe(c, "replace", "@c2"))
    assert row.get("stopped") == "pawn_gone" and "met_ms" not in row, row
    row = hurt_then(f"@c1 [{wait}]", lambda c: change(c, "Health", 100, "@c2"))
    assert "met_ms" in row and "already_true" not in row, row
    row = hurt_then(f"@c1 follow [{wait}]", lambda c: probe(c, "replace", "@c2"))
    assert "met_ms" in row, row
    row = waited(call, "@c1 [until '@s/pawn(@c2)#exists=false' within=5]",
                 lambda c: probe(c, "kill", "@c2"))["@c1", 0]
    assert "met_ms" in row and row["value"] is False, row
    probe(call, "respawn", "@c2")
    time.sleep(.5)


def already_true(call):
    """Finding 15: a wait that is true at once says so."""
    change(call, "Health", 100, "@c2")
    wait = "until '@s/pawn(@c2):Health=100' within=5"
    row = waited(call, f"@c1 [{wait}]")["@c1", 0]
    assert "met_ms" in row and row.get("already_true") is True, row
    document = case([])
    document["phases"][0]["parallel"][0]["steps"] = [wait]
    result = ran(call, document)
    assert result["verdict"] == "PASS", result
    assert result["check_notes"] == {"until @c1[0]": "already_true"}, result


def agreeing(call, player, prop, act, within, **options):
    """A case which asks whether all three machines agree on a value of one pawn."""
    document = case([dict(id="a", path=f"pawn({player}):{prop}", agree=["@s", "@c1", "@c2"],
                          within_ms=within, **options)])
    document["phases"][0]["parallel"][0]["steps"].append("wait 2")    # The run outlasts a late change.
    return ran(call, document, act)


def late_agree(call):
    """A difference that begins late fails agree. The same change of a replicated value passes."""
    for prop, verdict, clients in (("Shield", "FAIL", 100), ("Stamina", "PASS", 50)):
        def act(c, prop=prop):
            time.sleep(.7)    # With the 0.2 s which ran waits, 900 ms into the run.
            change(c, prop, 50)
        result = agreeing(call, "@c1", prop, act, 1000)
        assert result["checks"] == {"a": verdict}, (prop, result["checks"], result.get("check_notes"))
        assert ends(result) == one_value(clients, **{"@s": 50}), (prop, ends(result))


def respawned_value(call):
    """A respawned check compares the new pawn's value, here one that is not its default of 100."""
    for prop, verdict, clients in (("Shield", "FAIL", 100), ("Stamina", "PASS", 70)):
        def act(c, prop=prop):
            probe(c, "replace", "@c2")
            time.sleep(.3)
            change(c, prop, 70, "@c2")
        result = agreeing(call, "@c2", prop, act, 3000, pawn="respawned")
        assert result["checks"] == {"a": verdict}, (prop, result["checks"], result.get("check_notes"))
        assert ends(result) == one_value(clients, **{"@s": 70}), (prop, ends(result))


# Last: the player who comes back has not been checked for the fixture's state.
def left_and_back(call):
    """Finding 13: a player who leaves and comes back during a run is marked as gone in between."""
    paths = ["@c2/pawn(@c2):Health", "@c2/gs:PlayerArray.num"]

    def there(state):
        return any(n["seat"] == "@c2" and n.get("ready") for n in state["peers"])

    run_id, reply = submit(call, lanes(call, "@c1 [wait 0.1]"), timeout=25, paths=paths, observe_ms=15000)
    check(reply, "running")
    time.sleep(1)
    probe(call, "leave", "@c2")
    until(call, lambda s: not there(s), 8)
    time.sleep(1)
    editor_python(stock(), "import unreal\n" + JOIN + "'joined'")
    until(call, there, 10)
    result = check(finish(call, run_id), "completed")
    rows = {row["path"]: row["points"] for row in result["state"]}
    for path in paths:
        marks = ["gone" if p.get("unavailable") == "player_left" else "value" if "value" in p else "other"
                 for p in rows[path]]
        assert "gone" in marks, (path, rows[path])
        away = marks.index("gone")
        assert "value" in marks[:away] and "value" in marks[away:], (path, rows[path])


FIXES = [changed_unseen, missing_copy, actor_gone, replaced_pawn, already_true, late_agree, respawned_value,
         left_and_back]


def named(flow, pid):
    def run():
        flow(pid)
    run.__name__ = flow.__name__
    return run


def verify(pid, only=()):
    failed = []

    def judged(name, test):
        if only and test.__name__ not in only and not name.startswith("iris "):
            return
        begin = time.monotonic()
        try:
            test()
            print("PASS", name, f"{time.monotonic() - begin:.1f} s", flush=True)
        except Exception as error:
            traceback.print_exc()
            print("FAIL", name, f"{type(error).__name__}: {str(error)[:600]}", flush=True)
            failed.append(name)

    def on_iris(call):
        fixtures(call)
        identity = peers.read(call, "@s/pawn(@c1)")["NetGUID"]
        assert identity.startswith("iris:"), identity
        for check_ in BUGS + REASONS:
            def run(check_=check_):
                check_(call, "dedicated", 1) if check_ in BUGS else check_(call)
            run.__name__ = check_.__name__
            judged(f"iris {check_.__name__}", run)

    def fixed(call, prefix=""):
        for fix in FIXES:
            def run(fix=fix):
                fix(call)
            run.__name__ = fix.__name__
            judged(prefix + fix.__name__, run)

    def fixed_on_iris(call):
        fixtures(call)
        fixed(call, "iris ")

    try:
        # Run only when named: one dedicated match on Iris with Push Model on, which every check shares.
        if "iris" in only:
            from .peer_tools_live import iris_match
            editor_python(stock(), "import unreal\nunreal.SystemLibrary.execute_console_command("
                                   "None, 'Net.IsPushModelEnabled 1')")
            iris_match(pid, on_iris)
            iris_match(pid, fixed_on_iris)    # A match of its own, as the fixes move and replace things.
            only = tuple(n for n in only if n != "iris") or ("none",)
        flows = [reads, refusals, waits, cases]
        wanted = lambda tests: not only or any(t.__name__ in only for t in tests)
        for push in (0, 1):
            matches = [server for server in ("listen", "dedicated") if wanted(BUGS)
                       or server == "dedicated" and not push and wanted(flows + REASONS + [lost_pawn])]
            if matches:
                push_model(pid, push)
            for server in matches:
                setup(pid, server)
                with session(pid) as call:
                    for bug in BUGS:
                        def run(bug=bug):
                            bug(call, server, push)
                        run.__name__ = bug.__name__
                        judged(f"{server} push={push} {bug.__name__}", run)
                if server == "dedicated" and not push:
                    for flow in flows:
                        def run(flow=flow):
                            flow(pid)
                        run.__name__ = flow.__name__
                        judged(flow.__name__, run)
                    with session(pid) as call:
                        for reason in REASONS:
                            def run(reason=reason):
                                reason(call)
                            run.__name__ = reason.__name__
                            judged(reason.__name__, run)
                    judged("lost_pawn", named(lost_pawn, pid))
        if wanted(FIXES):
            push_model(pid, 0)
            setup(pid, "dedicated")
            with session(pid) as call:
                fixed(call)
    finally:
        push_model(pid, 0)
        # One player again, so that tests.warm finds this editor next time.
        command(pid, "play", "restart", "--any", "--single")
    assert not failed, failed


if __name__ == "__main__":
    verify(int(sys.argv[1]), sys.argv[2:])
