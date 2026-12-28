# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
import time
import unittest
from pathlib import Path
from cli import peers, scenarios, pw


class Multiplayer(unittest.TestCase):
    def test_discover_case_reference(self):
        import json
        import re
        override={}
        profiles=[]
        def call(op,**kw):
            if op=="describe":
                return dict(multiplayer_pie=True,ready=True,server="dedicated",target="t",
                            peers=[dict(seat=p,actions=[dict(name="IA_Move",handle="move")])
                                   for p in ("@c1","@c2")])
            if op=="read":
                return dict(status="ok",NetRole="Authority",**kw)
            self.assertEqual(op,"submit")
            profiles.append(kw.get("setup"))
            self.assertEqual(len(kw["lanes"]),2)
            return dict(status="completed",cleanup=True,input_released=True,baseline={},restored={},
                        diagnostics=dict(unscoped_error=False,ensure=False,script_error=""),trace=[
                {"ms":0,"@s/@c1":[0,0,0]},{"ms":500,"@s/@c1":[10,0,0]}]) | override
        state=pw.execute(call,pw.parse(["describe","--peers"]))
        path=Path(state["case_v2_reference"])
        case,state_checks,setup=map(json.loads,re.findall(r"```json\s*(.*?)```",path.read_text(encoding="utf8"),re.S))
        self.assertEqual(len(peers.state_paths(state_checks["checks"])[0]),6)    # agree reads three machines.
        self.assertTrue(peers.run(call,case)["clean_pass"])
        override=dict(modified=True)
        inherited=peers.run(call,case)
        self.assertEqual((inherited["verdict"],inherited["clean_pass"]),("PASS",False))
        for override in (dict(diagnostics=None), dict(input_released=False),dict(cleanup=False),
                         dict(truncated=True),dict(diagnostics=dict(script_error="",ensure=True,unscoped_error=True))):
            self.assertEqual(peers.run(call,case)["verdict"],"INCONCLUSIVE")
        override=dict(diagnostics=dict(script_error="InfiniteLoop"))
        self.assertEqual(peers.run(call,case)["verdict"],"FAIL")
        override={}
        case.update(setup)
        result=peers.run(call,case,True)
        self.assertEqual((result["verdict"],result["clean_pass"]),("PASS",False))
        # One profile keeps its old form, several go as a list.
        first=case["setup"][0]
        self.assertEqual(profiles[-1],first)
        both=dict(case,setup=[first,dict(first,peer="@s")])
        self.assertEqual(peers.run(call,both,True)["setup"],both["setup"])
        self.assertEqual(profiles[-1],both["setup"])
        override=dict(restored={"changed": True})
        self.assertEqual(peers.run(call,case,True)["verdict_reason"],"restore_unconfirmed")
        first=case["setup"][0]
        peers.validate_setup(dict(setup=[first,dict(first,peer="@s")]),True)
        with self.assertRaisesRegex(ValueError,"one outbound profile for each sender"):
            peers.validate_setup(dict(setup=[first,first]),True)
        del case["setup"][0]["outbound"]["NetPktDup"]
        with self.assertRaisesRegex(ValueError,"NetPktDup"):
            peers.run(lambda *a,**k:self.fail(),case,True)

    def test_fixture_authorization(self):
        import contextlib, io
        with contextlib.redirect_stderr(io.StringIO()):
            for argv in (["fixture","duel"], ["fixture","done","--allow-setup"]):
                with self.assertRaises(SystemExit):
                    pw.parse(argv)
        args=pw.parse(["fixture","duel","--allow-setup"])
        state=dict(multiplayer_pie=True,ready=True,drive=True,setup=True,target="live",
                   fixtures=dict(available=["duel"],active=None))
        def call(op,**kw):
            if op=="describe":
                return state
            self.assertEqual(op,"fixture")
            self.assertEqual(kw,dict(command="duel",target="live"))
            return dict(status="ok",fixtures=dict(active="duel"))
        self.assertEqual(pw.execute(call,args)["fixtures"]["active"],"duel")
        for key in tuple(state):
            value=state.pop(key)
            with self.assertRaisesRegex(pw.WireError,"fixture unavailable"):
                pw.execute(call,args)
            state[key]=value
        state["fixtures"]["available"]=[]
        with self.assertRaises(pw.WireError):
            pw.execute(call,args)

    def test_tracks_never_compare_across_a_respawn(self):
        # The pawn stands still, dies at 100 ms and a new one appears 500 cm away at 200 ms.
        rows=[{"ms":0,"@s/@c2":[0,0,0]},{"ms":90,"@s/@c2":[0,0,0]},{"ms":200,"@s/@c2":[500,0,0]},
              {"ms":300,"@s/@c2":[520,0,0]},{"ms":400,"@s/@c2":[540,0,0]}]
        spans={"@s/@c2":[dict(from_ms=0,pawn="a",gone_ms=100,last_pos=[0,0,0]),dict(from_ms=200,pawn="b")]}
        name="@s/@c2"
        check=dict(id="c",track="c",within_ms=400,displacement_cm_min=5)
        self.assertEqual(peers.displacement(rows,spans[name],name,check),("INCONCLUSIVE","pawn_gone"))
        self.assertEqual(peers.displacement(rows,spans[name],name,dict(check,pawn="respawned")),("PASS",None))
        self.assertEqual(peers.displacement(rows,spans[name][:1],name,dict(check,pawn="respawned")),
                         ("INCONCLUSIVE","no_new_pawn"))
        # Two machines showing different pawns are not a disagreement.
        both=[{"ms":0,"@s/@c2":[0,0,0],"@c1/@c2":[0,0,0]},{"ms":200,"@s/@c2":[500,0,0],"@c1/@c2":[0,0,0]}]
        views={"@s/@c2":spans[name],"@c1/@c2":[dict(from_ms=0,pawn="a")]}
        found=peers.motion_metrics(both,views)["@c1/@c2"]
        self.assertEqual((found["peak_cm"],found["missing"]),(0,1))

    def test_a_cut_lane_cannot_fail_the_game(self):
        rows=[{"ms":0,"@s/@c2":[0,0,0]},{"ms":500,"@s/@c2":[0,0,0]}]
        check=[dict(id="c",track="c",within_ms=500,displacement_cm_min=5)]
        result=dict(status="completed",cleanup=True,trace=rows,lanes=[dict(peer="@c2")])
        self.assertEqual(peers.judge(dict(result),{"c":"@s/@c2"},check),"FAIL")
        cut=dict(result,lanes=[dict(peer="@c2",stopped="pawn_gone")])
        self.assertEqual(peers.judge(cut,{"c":"@s/@c2"},check),"INCONCLUSIVE")
        self.assertEqual(cut["check_notes"],{"c":"pawn_gone"})

    def test_only_needed_seats_must_be_ready(self):
        state=dict(ready=False,peers=[dict(seat="@c1",ready=True),dict(seat="@c2",ready=False,reason="no_pawn")])
        self.assertEqual(peers.unready(state,{"@c1","@s"}),{})
        self.assertEqual(peers.unready(state,{"@c2","@c3"}),{"@c2":"no_pawn","@c3":"absent"})

    def test_a_long_trace_is_fetched_whole_and_printed_thin(self):
        rows=[dict(ms=i) for i in range(200)]
        def call(op,**kw):
            self.assertEqual((op,kw["id"]),("trace","run"))
            start=kw["from"]
            page=dict(status="ok",rows=rows[start:start+90])
            if start+90<len(rows):
                page["next"]=start+90
            return page
        whole=peers.complete(call,dict(id="run",trace_paged=True,trace_rows=200))
        self.assertEqual((whole["trace"],"trace_paged" in whole),(rows,False))
        short=peers.complete(call,dict(id="run",trace_paged=True,trace_rows=201))
        self.assertTrue(short["trace_paged"])
        thin=peers.brief(whole)
        self.assertLessEqual(len(thin["trace"]),peers.PRINTED_ROWS+1)
        self.assertEqual((thin["trace"][0],thin["trace"][-1],len(whole["trace"])),(rows[0],rows[-1],200))

    def test_follow_new_pawn(self):
        first,second=peers.parallel("parallel { @c1 follow [do Move --tap] | @c2 [do Move --tap] }",5)["phases"][0]["parallel"]
        self.assertTrue(first["follow_new_pawn"])
        self.assertNotIn("follow_new_pawn",second)

    def test_single_player_commands_name_the_alternative(self):
        def call(op,**kw):
            if op=="describe":
                return dict(status="ok",multiplayer_pie=True)
            return dict(status="single_player_only")
        with self.assertRaisesRegex(pw.WireError,"do does not run in multiplayer PIE. Instead: drive seats"):
            pw.execute(call,pw.parse(["do","IA_Move"]))
        args=pw.parse(["state","ps:Score"])
        reply=pw.render_result(1,pw.execute(call,args),args)
        for part in ('"command": "state"',"multiplayer","read '@s/pawn(@c1)'"):
            self.assertIn(part,reply)

    def test_parallel(self):
        doc=peers.parallel("parallel skew_ms=20 { @c1 [do IA_Throw --tap] | @c2 [do IA_Block --ticks 24] }",5)
        self.assertEqual([l["peer"] for l in doc["phases"][0]["parallel"]],["@c1","@c2"])
        with self.assertRaises(ValueError):
            peers.parallel("parallel { @s [do IA_Jump --tap] }",1)
        with self.assertRaises(ValueError):
            peers.lane({"seat":"@c2","actions":[]},"key SpaceBar --ticks 0")
        self.assertTrue(pw.parse(["describe","--peers"]).peers)

    def test_serial_steps_in_parallel(self):
        doc=peers.parallel("parallel { @c1 [do Move --ticks 2; do Block --tap] | @c2 [do Block --ticks 3] }",4)
        sent=[]
        def call(op,**kw):
            if op=="describe":
                actions=[dict(name=name,handle=name) for name in ("Move","Block")]
                return dict(ready=True,multiplayer_pie=True,target="t",
                            peers=[dict(seat=seat,actions=actions) for seat in ("@c1","@c2")])
            sent.extend(kw["lanes"])
            return dict(status="completed")
        peers.run(call,doc)
        self.assertEqual([(l["peer"],l["index"]) for l in sent],[("@c1",0),("@c1",1),("@c2",0)])
        doc["phases"][0]["parallel"][1]["peer"]="@c1"
        with self.assertRaises(ValueError):
            peers.run(call,doc)

    def test_raw_lanes(self):
        def raw(s):
            return peers.lane({"seat":"@c2"},s)
        self.assertEqual(raw("key Q --seconds .9")["duration_ms"],900)
        self.assertEqual(raw("mouse -1 2 --ticks 3 --hold RightMouseButton")["key"],"RightMouseButton")
        self.assertEqual(raw("stroke 0,0,3/-1,2,4 --hold LeftMouseButton")["segments"][1]["x"],-1)
        self.assertEqual(raw("wait .25")["duration_ms"],250)
        for s in ("key MouseScrollUp --ticks 2","key Q --seconds 0","stroke 3,1,601","key F --hold Q","mouse 501 0"):
            with self.assertRaises(ValueError):
                raw(s)

    def test_addresses(self):
        call=lambda op,**kw: kw
        self.assertEqual(peers.read(call,"@s/pawn(@c1)"),dict(peer="@s",owner="@c1"))
        with self.assertRaises(ValueError):
            peers.read(call,"@s/p1")

    def test_setup_refusal(self):
        with self.assertRaises(ValueError):
            peers.run(lambda op: self.fail(),{"setup":[{}]})

    def test_coverage(self):
        doc=scenarios.load_case(Path("docs/examples/pvp.pw.json"))
        specs={i["id"]:i for i in doc["observe"]}
        rows=[dict(peer=i["peer"],event=i["event"],ms=t,
                   fields=dict(actor=i["actor"],target=i.get("target"),attempt_id=7,result="blocked"))
              for i,t in zip(doc["observe"],[1,20,90,110])]
        report=dict(status="completed",events=rows,cleanup=True,
                    lanes=[dict(peer=p,injected_ms=0) for p in ("@c1","@c2")])
        def verdict():
            return peers.judge_events(report,specs,doc["checks"])
        self.assertEqual(verdict(),"PASS")
        self.assertEqual(report["intervals_ms"]["receipt"],20)
        rows[-1]["fields"]["attempt_id"]=8
        self.assertEqual(verdict(),"FAIL")
        rows[-1]["fields"]["attempt_id"]=7
        rows.append(rows[-1])
        self.assertEqual(verdict(),"FAIL")
        del rows[3:]
        self.assertEqual(verdict(),"FAIL")
        report["event_gap"]=True
        self.assertEqual(verdict(),"INCONCLUSIVE")

    def test_negative_event_needs_coverage(self):
        report=dict(status="completed",cleanup=True,lanes=[dict(peer="@c1",injected_ms=0)],events=[])
        spec={"receipt":dict(peer="@c2",event="game.received")}
        check=dict(id="private",event="receipt",after_input="@c1",within_ms=250,count=0)
        self.assertEqual(peers.judge_events(report,spec,[check]),"PASS")
        report["event_gap"]=True
        self.assertEqual(peers.judge_events(report,spec,[check]),"INCONCLUSIVE")
        report["event_gap"]=False
        report["events"].append(dict(peer="@c2",event="game.received",fields={},ms=12))
        self.assertEqual(peers.judge_events(report,spec,[check]),"FAIL")

    def test_reconciliation(self):
        stages=[("predict","@c1",8),("reject","@s",62),("correct","@c1",93),("settled","@c1",145)]
        specs={k:dict(peer=p,event=k) for k,p,_ in stages}
        checks=[]
        events=[]
        for i,(k,p,t) in enumerate(stages):
            dependency=dict(after=stages[i-1][0],match=["move"]) if i else dict(after_input=p)
            checks.append(dict(id=k,event=k,count=1,within_ms=60,**dependency))
            events.append(dict(peer=p,event=k,ms=t,fields={"move":27}))
        report=dict(status="completed",cleanup=True,events=events,
                    lanes=[dict(peer="@c1",injected_ms=0),dict(peer="@c1",index=1,injected_ms=12)])
        self.assertEqual(peers.judge_events(report,specs,checks),"PASS")
        self.assertEqual(report["intervals_ms"]["correct"],31)
        events[2]["fields"]["move"]=28
        self.assertEqual(peers.judge_events(report,specs,checks),"FAIL")
        checks[2]["count"]=0
        events[2]["fields"].clear()
        self.assertEqual(peers.judge_events(report,specs,checks[:3]),"INCONCLUSIVE")

    def test_no_false_convergence(self):
        checks=[dict(id="sync",converge=["a","b"],hold_ms=100,tolerance_cm=2,max_gap_ms=50,within_ms=150)]
        rows=[dict(ms=t,a=[t and 10],b=[t and 10]) for t in (0,50,100,150)]
        report=dict(status="completed",trace=rows,join_ms=0,cleanup=True)
        def verdict():
            return peers.judge(report,dict(a="a",b="b"),checks)
        self.assertEqual(verdict(),"PASS")
        rows.pop(2)
        self.assertEqual(verdict(),"INCONCLUSIVE")
        report["truncated"]=True
        self.assertEqual(verdict(),"INCONCLUSIVE")


def series(path, *points, met=None, pawns=None, **extra):
    """(ms, value) pairs as the host reports what one machine showed. A string value is why it had none.
    `met` is a check's condition, and `pawns` has one letter a point for the pawn it was read from."""
    rows = [dict(ms=ms, **(dict(unavailable=v) if isinstance(v, str) else dict(value=v))) for ms, v in points]
    for i, row in enumerate(rows):
        if met:
            row["met"] = "value" in row and met(row["value"])
        if pawns and pawns[i] != "-":
            row["pawn"] = pawns[i]
    return dict(path=path, points=rows, **extra)


def judged(check, *rows, ran=5000, **extra):
    """The verdict and note of one state check."""
    result = dict(status="completed", cleanup=True, ran_ms=ran, state=list(rows), **extra)
    outcomes, notes = peers.judge_state(result, [check])
    return outcomes[check["id"]], notes.get(check["id"])


def answered(checks, reply, server="dedicated", steps=("do IA_Fire --tap",), observe=()):
    """A whole case through peers.run, answered by a stand-in for the Bridge."""
    clean = dict(unscoped_error=False, ensure=False, script_error="")
    actions = [dict(name="IA_Fire", handle="fire")]
    seats = [dict(seat=seat, ready=True, actions=actions, transport="local" if server == "listen" and seat == "@c1"
                  else "UNetConnection") for seat in ("@c1", "@c2")]

    def call(op, **kw):
        if op == "describe":
            return dict(multiplayer_pie=True, ready=True, server=server, target="t", peers=seats)
        if op == "read":
            return dict(status="ok", peer=kw["peer"], owner=kw["owner"], NetRole="Authority")
        assert op == "submit", op
        return dict(status="completed", cleanup=True, input_released=True, ran_ms=5000, baseline={},
                    diagnostics=clean, **reply)
    return peers.run(call, dict(version=2, mode="verify", timeout_ms=5000, checks=checks, observe=list(observe),
                                phases=[dict(id="p", max_late_ms=100, max_skew_ms=100,
                                             parallel=[dict(peer="@c1", steps=list(steps))])]))


def walk(server, copy, times=range(0, 2501, 25)):
    """A trace of @c1's pawn on the server and on @c2. Each argument gives the pawn's X at a time."""
    return [{"ms": t, "@s/@c1": [server(t), 0, 0], "@c2/@c1": [copy(t), 0, 0]} for t in times]


def converging(rows, spans=None, join_ms=0, lanes=()):
    """The verdict and note of a converge check of @c2's copy against the server's pawn."""
    result = dict(status="completed", cleanup=True, trace=rows, tracks=spans or {}, join_ms=join_ms,
                  lanes=list(lanes))
    peers.judge(result, dict(server="@s/@c1", copy="@c2/@c1"), [
        dict(id="sync", converge=["server", "copy"], after_join="walk", within_ms=2000, hold_ms=200,
             max_gap_ms=60, tolerance_cm=10)])
    return result["checks"]["sync"], result.get("check_notes", {}).get("sync")


class State(unittest.TestCase):
    def test_waits_in_lanes(self):
        spec = peers.parallel("parallel { @c1 [until '@s/pawn(@c2):Health<100' within=3; key W --tap] | "
                              "@c2 follow [do IA_X --tap; until pawn(@c2):Items[0]=1] }", 10)
        first, second = spec["phases"][0]["parallel"]
        node = dict(seat="@c1", actions=[])
        self.assertEqual(peers.lane(node, first["steps"][0]), dict(
            peer="@c1", offset_ms=0, route="until", within_ms=3000,
            state=dict(path="@s/pawn(@c2):Health", cmp="<", value="100")))
        self.assertEqual(peers.lane(node, second["steps"][1])["state"]["path"], "pawn(@c2):Items[0]")
        with self.assertRaisesRegex(ValueError, "until"):
            peers.lane(node, "until Health")
        with self.assertRaisesRegex(ValueError, "duration"):
            peers.lane(node, "until pawn(@c1):Health<1 within=11")

    def test_compare_reports_values_changes_and_reasons(self):
        reply = dict(status="completed", state=[
            series("@s/pawn(@c1):Shield", (0, 100), (210, 50)), series("@c1/pawn(@c1):Shield", (0, 100)),
            series("@c2/pawn(@c1):Shield", (0, 100))], explain=[
            dict(path="@c1/pawn(@c1):Shield", reason="not_replicated", detail="d"),
            dict(path="@c2/pawn(@c1):Shield", reason="not_replicated", detail="d")])
        sent = {}
        def call(op, **kw):
            if op == "describe":
                return dict(multiplayer_pie=True, peers=[
                    dict(seat="", transport="server"), dict(seat="@c2", transport="UNetConnection"),
                    dict(seat="@c1", transport="UNetConnection")])
            sent.update(kw)
            return reply
        row = peers.compare(call, ["pawn(@c1):Shield"], 1)["paths"][0]
        self.assertEqual(sent["paths"], [m + "/pawn(@c1):Shield" for m in ("@s", "@c1", "@c2")])
        self.assertEqual(sent["duration_ms"], 1000)
        self.assertFalse(row["agree"])
        self.assertEqual(row["values"], {"@s": 50, "@c1": 100, "@c2": 100})
        self.assertEqual(row["first_changed_ms"], {"@s": 210})
        self.assertEqual([d["peer"] for d in row["differences"]], ["@c1", "@c2"])
        with self.assertRaisesRegex(ValueError, "16"):
            peers.compare(call, ["pawn(@c1):A%d" % i for i in range(6)])
        self.assertNotIn("dropped_calls_unavailable", peers.compare(call, ["pawn(@c1):Shield"], 1))
        reply["dropped_calls_unavailable"] = "iris"
        self.assertEqual(peers.compare(call, ["pawn(@c1):Shield"], 1)["dropped_calls_unavailable"], "iris")

    def test_state_checks(self):
        def judged(check, *rows, ran=3000, **extra):
            result = dict(status="completed", cleanup=True, ran_ms=ran, state=list(rows), **extra)
            outcomes, notes = peers.judge_state(result, [check])
            return outcomes["a"], notes.get("a")
        equals = dict(id="a", path="pawn(@c1):Health", cmp="=", value=70, within_ms=1000)
        def server(*points):
            row = series("@s/pawn(@c1):Health", *points)
            for point in row["points"]:
                point["met"] = point.get("value") == 70
            return row
        self.assertEqual(judged(equals, server((0, 100), (500, 70))), ("PASS", None))
        # A value that does not stay, one that comes too late and one that was never watched long enough.
        self.assertEqual(judged(equals, server((0, 100), (500, 70), (700, 60))), ("FAIL", None))
        self.assertEqual(judged(equals, server((0, 100), (1500, 70))), ("FAIL", None))
        self.assertEqual(judged(equals, server((0, 100), (900, 70)), ran=1200), ("INCONCLUSIVE", None))
        self.assertEqual(judged(equals, server((0, "requires_pawn"))), ("INCONCLUSIVE", "never_arrived"))
        self.assertEqual(judged(equals, server((0, 100), (500, "player_left"))), ("INCONCLUSIVE", "player_left"))
        # A value this machine is not meant to have is not a failure there.
        self.assertEqual(judged(equals, server((0, 100)), explain=[
            dict(path="@s/pawn(@c1):Health", reason="owner_only", expected=True)]), ("INCONCLUSIVE", "owner_only"))
        agree = dict(id="a", path="gs:Score", agree=["@s", "@c1"], within_ms=1000)
        self.assertEqual(judged(agree, series("@s/gs:Score", (0, 0), (100, 1)),
                                series("@c1/gs:Score", (0, 0), (160, 1)))[0], "PASS")
        self.assertEqual(judged(agree, series("@s/gs:Score", (0, 1)), series("@c1/gs:Score", (0, 0)))[0], "FAIL")
        changes = dict(id="a", path="gs:Score", changes=True, within_ms=1000)
        self.assertEqual(judged(changes, series("@s/gs:Score", (0, 0), (100, 1)))[0], "PASS")
        self.assertEqual(judged(changes, series("@s/gs:Score", (0, 0)))[0], "FAIL")
        absent = dict(id="a", path="@c2/actor(Ghost)#exists", cmp="=", value=False, within_ms=1000)
        def ghost(*points):
            row = series("@c2/actor(Ghost)#exists", *points)
            for point in row["points"]:
                point["met"] = point["value"] is False
            return row
        self.assertEqual(judged(absent, ghost((0, False)), series("@s/actor(Ghost)#exists", (0, True)))[0], "PASS")
        self.assertEqual(judged(absent, ghost((0, False), (900, True), (950, False)))[0], "FAIL")
        # Another check reading the same path does not answer for this one.
        mine, other = server((0, 70)), series("@s/pawn(@c1):Health", (0, 70))
        self.assertEqual(judged(equals, dict(mine, id="a"), dict(other, id="b")), ("PASS", "already_true"))
        respawned = dict(equals, pawn="respawned")
        row = server((0, 70), (500, 100), (900, 70))
        for point, pawn in zip(row["points"], "aab"):
            point["pawn"] = pawn
        self.assertEqual(judged(respawned, row), ("PASS", None))
        self.assertEqual(judged(respawned, server((0, 70))), ("INCONCLUSIVE", "no_new_pawn"))
        # A new pawn which is lost again did not keep its value.
        row = server((0, 70), (500, 70), (700, "requires_pawn"))
        for point, pawn in zip(row["points"], "ab"):
            point["pawn"] = pawn
        self.assertEqual(judged(respawned, row), ("INCONCLUSIVE", "requires_pawn"))

        # After a respawn every named machine is still compared, each on its new pawn.
        def pawns(machine, *points):
            row = series(machine + "/pawn(@c1):Health", *[(ms, value) for ms, value, _ in points])
            for point, (_, _, pawn) in zip(row["points"], points):
                point["pawn"] = pawn
            return row
        both = dict(id="a", path="pawn(@c1):Health", agree=["@s", "@c1"], within_ms=1000, pawn="respawned")
        host = pawns("@s", (0, 100, "a"), (500, 100, "b"))
        self.assertEqual(judged(both, host, pawns("@c1", (0, 100, "a"), (600, 100, "b"))), ("PASS", None))
        self.assertEqual(judged(both, host, pawns("@c1", (0, 100, "a"), (600, 50, "b"))), ("FAIL", None))
        self.assertEqual(judged(both, host, pawns("@c1", (0, 100, "a"))), ("INCONCLUSIVE", "never_arrived"))
        # A client whose first reading is already the new pawn is not waiting for another one.
        self.assertEqual(judged(both, host, pawns("@c1", (600, 100, "b"))), ("PASS", None))
        # The order of the named machines does not matter, nor does leaving the server out.
        turned = dict(both, agree=["@c1", "@c2"])
        clients = pawns("@c1", (0, 100, "a"), (600, 100, "b")), pawns("@c2", (0, 100, "a"), (600, 50, "b"))
        self.assertEqual(judged(turned, host, *clients), ("FAIL", None))
        # Equal values on two different pawns are not agreement.
        plain = dict(both, agree=["@s", "@c1"])
        del plain["pawn"]
        swapped = pawns("@s", (0, 100, "a"), (100, 100, "b"))
        self.assertEqual(judged(plain, swapped, pawns("@c1", (0, 100, "a"))), ("FAIL", None))
        self.assertEqual(judged(plain, swapped, pawns("@c1", (0, 100, "a"), (200, 100, "b"))), ("PASS", None))

    def test_waits_are_judged(self):
        result = dict(status="completed", lanes=[
            dict(peer="@c1", route="until", index=0, met_ms=4), dict(peer="@c2", route="until", index=0,
                                                                     stopped="wait_unmet"),
            dict(peer="@c3", route="until", index=0, stopped="wait_never_arrived"), dict(peer="@c1", index=1)])
        outcomes, notes = peers.judge_waits(result)
        self.assertEqual(outcomes, {"until @c1[0]": "PASS", "until @c2[0]": "FAIL",
                                    "until @c3[0]": "INCONCLUSIVE"})
        self.assertEqual(notes["until @c3[0]"], "wait_never_arrived")

    def test_invalid_state_checks(self):
        good = dict(id="a", path="gs:Score", cmp="=", value=1, within_ms=1000)
        self.assertEqual(peers.state_paths([good]),
                         ([dict(id="a", path="gs:Score", cmp="=", value=1)], 1500))
        for bad in (dict(good, within_ms=0), dict(good, changes=True), dict(good, path="Score"),
                    dict(good, pawn="respawned"), dict(good, extra=1),
                    dict(id="a", path="@s/gs:Score", agree=["@s", "@c1"], within_ms=10),
                    dict(id="a", path="gs:Score", agree=["@s"], within_ms=10)):
            with self.assertRaises(ValueError, msg=bad):
                peers.state_paths([bad])

    def test_state_paths_route_to_multiplayer_reads(self):
        asked = []
        def call(op, **kw):
            asked.append((op, kw))
            return dict(status="ok", values=[])
        for argv in (["read", "@c1/ps(@c2):Score"], ["state", "pawn(@c2):Health"]):
            args = pw.parse(argv)
            self.assertTrue(pw.works_in_multiplayer(pw.parse(["state", "pawn(@c2):Health"])))
            pw.execute(call, args)
        self.assertEqual([(op, kw["query"]) for op, kw in asked], [("read", "peer_state")] * 2)
        self.assertFalse(pw.works_in_multiplayer(pw.parse(["state", "ps:Score"])))
        self.assertTrue(pw.works_in_multiplayer(pw.parse(["compare", "pawn(@c2):Health"])))


class Reviewed(unittest.TestCase):
    """Verdicts the review before D3 found wrong, with the review's numbers."""

    def test_1_agreement_lasts_the_whole_run(self):
        # Both show 100 until the hit at 900 ms. From then on the client is wrong for good.
        path = "pawn(@c2):Health"
        check = dict(id="a", path=path, agree=["@s", "@c1"], within_ms=3000)
        def machines(server, client, **extra):
            return judged(check, series("@s/" + path, *server), series("@c1/" + path, *client), **extra)
        self.assertEqual(machines([(0, 100), (900, 50)], [(0, 100)]), ("FAIL", None))
        # A change that arrives in time is not a fault, and one near the end was not watched long enough.
        self.assertEqual(machines([(0, 100), (900, 50)], [(0, 100), (980, 50)]), ("PASS", None))
        self.assertEqual(machines([(0, 100), (4900, 50)], [(0, 100)]), ("INCONCLUSIVE", "still_differs"))
        # One that arrives, but later than the check allows.
        self.assertEqual(machines([(0, 100), (900, 50)], [(0, 100), (4000, 50)]), ("FAIL", None))
        # The pawn dies: the server loses it first, and then there is nothing to compare.
        dead = [(0, 100), (2000, "requires_pawn")], [(0, 100), (2040, "not_present")]
        self.assertEqual(machines(*dead), ("PASS", None))
        # It died while the client had been wrong for a second.
        self.assertEqual(machines([(0, 100), (1000, 50), (2000, "requires_pawn")], dead[1])[0], "INCONCLUSIVE")

    def test_1_values_that_arrive_late(self):
        # No machine had the value until after the window, and from then on they agree.
        path = "pawn(@c2):Health"
        check = dict(id="a", path=path, agree=["@s", "@c1"], within_ms=2000)
        late = [(0, "requires_pawn"), (3000, 100)]
        def machines(server, client):
            return judged(check, series("@s/" + path, *server), series("@c1/" + path, *client))
        self.assertEqual(machines(late, [(0, "not_present"), (3000, 100)]), ("INCONCLUSIVE", "arrived_late"))
        # The server had it in time, so the client differed for too long.
        self.assertEqual(machines([(0, 100)], [(0, "not_present"), (3000, 100)]), ("FAIL", None))

    def test_4_changed_because_the_pawn_was_replaced(self):
        # The first pawn's ammo never moved. The new pawn has another number of rounds.
        path = "@s/pawn(@c1):Ammo"
        self.assertEqual(judged(dict(id="a", path=path, changes=True, within_ms=3000),
                                series(path, (0, 5), (900, "requires_pawn"), (1500, 30), pawns="a-b")),
                         ("INCONCLUSIVE", "pawn_gone"))

    def test_4_a_new_pawn_answers_for_the_dead_one(self):
        # "It heals to 100." It died at 60 instead, and the pawn after it was born with 100.
        path = "@s/pawn(@c1):Health"
        self.assertEqual(judged(dict(id="a", path=path, cmp="=", value=100, within_ms=3000),
                                series(path, (0, 60), (900, "requires_pawn"), (1500, 100), pawns="a-b",
                                       met=lambda v: v == 100)), ("INCONCLUSIVE", "pawn_gone"))

    def test_4_what_was_seen_before_the_cut_still_counts(self):
        heals = dict(id="a", path="pawn(@c1):Health", cmp="=", value=100, within_ms=3000)
        def pawn(*points, pawns):
            return series("@s/pawn(@c1):Health", *points, pawns=pawns, met=lambda v: v == 100)
        died = pawn((0, 60), (300, 100), (2000, "requires_pawn"), (2500, 100), pawns="aa-b")
        self.assertEqual(judged(heals, died), ("PASS", None))
        # Wrong for the whole window, and replaced only after it.
        self.assertEqual(judged(heals, pawn((0, 60), (4000, 100), pawns="ab")), ("FAIL", None))
        # The pawn which replaced it answers a check that asks for that one.
        born = pawn((0, 60), (900, "requires_pawn"), (1500, 100), pawns="a-b")
        self.assertEqual(judged(dict(heals, pawn="respawned"), born), ("PASS", None))

    def test_4_a_player_who_left_answers_nothing_after(self):
        path = "@s/ps(@c1):Score"
        check = dict(id="a", path=path, cmp="=", value=5, within_ms=3000)
        def score(*points):
            return series(path, *points, met=lambda v: v == 5)
        self.assertEqual(judged(check, score((0, 1), (900, "player_left"), (1500, 5))),
                         ("INCONCLUSIVE", "player_left"))
        self.assertEqual(judged(check, score((0, 1), (300, 5), (2000, "player_left"))), ("PASS", None))
        # A machine which was gone for a while showed nothing to agree with in that time.
        both = dict(id="a", path="gs:Score", agree=["@s", "@c1"], within_ms=3000)
        self.assertEqual(judged(both, series("@s/gs:Score", (0, 1)),
                                series("@c1/gs:Score", (0, 1), (900, "player_left"), (1500, 1))),
                         ("INCONCLUSIVE", "player_left"))

    def test_5_absent_because_the_name_is_wrong(self):
        # Neither the server nor the client ever had this actor. A typing mistake looks the same.
        path = "actor(BP_Gohst_C_1)#exists"
        absent = series("@c2/" + path, (0, False), met=lambda v: v is False, id="a")
        server = series("@s/" + path, (0, False), reference=True)
        self.assertEqual(judged(dict(id="a", path="@c2/" + path, cmp="=", value=False, within_ms=1000),
                                server, absent), ("INCONCLUSIVE", "never_seen"))

    def test_5_an_absence_the_server_can_vouch_for(self):
        path = "actor(Boss)#exists"
        def absent(machine, *server):
            row = series(machine + "/" + path, (0, False), met=lambda v: v is False, id="a")
            return judged(dict(id="a", path=machine + "/" + path, cmp="=", value=False, within_ms=1000), row,
                          *server)
        # The server has it and the client does not, whatever id its row carries.
        self.assertEqual(absent("@c2", series("@s/" + path, (0, True), id="other")), ("PASS", None))
        self.assertEqual(absent("@c2"), ("INCONCLUSIVE", "never_seen"))
        # "The boss never appears" is a fair thing to ask of the server, and may still be a wrong name.
        self.assertEqual(absent("@s"), ("PASS", "never_seen"))

    def test_6_agree_of_a_listen_server_with_itself(self):
        # On a listen server @c1 is the server's own world, so these two can never differ.
        path = "pawn(@c2):Health"
        check = dict(id="a", path=path, agree=["@s", "@c1"], within_ms=1000)
        reply = dict(lanes=[], state=[series(m + "/" + path, (0, 100), (100, 50), id="a")
                                      for m in ("@s", "@c1", "@c2")])
        result = answered([check], reply, server="listen")
        self.assertEqual((result["verdict"], result["verdict_reason"], result["check"]),
                         ("INCONCLUSIVE", "same_machine", "a"))
        # With a third machine there are two real ones to compare.
        three = dict(check, agree=["@s", "@c1", "@c2"])
        self.assertEqual(answered([three], reply, server="listen")["verdict"], "PASS")
        # On a dedicated server the same file compares two machines.
        self.assertEqual(answered([check], reply)["verdict"], "PASS")

    def test_6_converge_on_a_listen_server_with_itself(self):
        # Both tracks are the host's own pawn in one world, so the "copy" is always exactly right.
        rows = [{"ms": t, "@s/@c1": [t / 10, 0, 0], "@c1/@c1": [t / 10, 0, 0]} for t in range(0, 3001, 25)]
        reply = dict(join_ms=0, lanes=[], trace=rows,
                     tracks={name: [dict(from_ms=0, pawn="a")] for name in ("@s/@c1", "@c1/@c1")})
        result = answered([dict(id="sync", converge=["@s", "@c1"], after_join="p", within_ms=2000, hold_ms=200,
                                max_gap_ms=60, tolerance_cm=5)], reply, server="listen", observe=[
            dict(id=n, peer=n, motion="pawn(@c1)", point="root", NetRole="Authority") for n in ("@s", "@c1")])
        self.assertEqual((result["verdict"], result["verdict_reason"], result["check"]),
                         ("INCONCLUSIVE", "same_machine", "sync"))

    def test_7_an_actor_that_goes_away(self):
        # A pickup is collected at 500 ms and stays gone. Single-player `expect ...#exists=false` passes this.
        path = "@s/actor(BP_Pickup_C_1)#exists"
        check = dict(id="a", path=path, cmp="=", value=False, within_ms=2000)
        self.assertEqual(judged(check, series(path, (0, True), (500, False), met=lambda v: v is False)),
                         ("PASS", None))

    def test_7_what_left_too_late_or_came_back_is_not_gone(self):
        path = "@s/actor(BP_Pickup_C_1)#exists"
        check = dict(id="a", path=path, cmp="=", value=False, within_ms=2000)
        def after(*points, **ran):
            return judged(check, series(path, *points, met=lambda v: v is False), **ran)
        self.assertEqual(after((0, True)), ("FAIL", None))
        self.assertEqual(after((0, True), (2500, False)), ("FAIL", None))
        self.assertEqual(after((0, True), (500, False), (800, True)), ("FAIL", None))
        # The run ended before the absence had lasted.
        self.assertEqual(after((0, True), (1900, False), ran=2100), ("INCONCLUSIVE", None))

    def test_7_a_series_cut_short_does_not_vouch_for_the_absence(self):
        # The pawn was gone for 300 ms before another came. Nothing says the first would have stayed away.
        path = "@s/pawn(@c2)#exists"
        row = series(path, (0, True), (500, False), (800, True), met=lambda v: v is False, pawns="a-b")
        self.assertEqual(judged(dict(id="a", path=path, cmp="=", value=False, within_ms=2000), row),
                         ("INCONCLUSIVE", "pawn_gone"))

    def test_11_large_whole_numbers(self):
        # The Bridge compares whole numbers exactly, and `same` allows a millionth.
        check = dict(id="a", path="ps(@c1):Credits", agree=["@s", "@c1"], within_ms=1000)
        self.assertEqual(judged(check, series("@s/ps(@c1):Credits", (0, 5000004)),
                                series("@c1/ps(@c1):Credits", (0, 5000000))), ("FAIL", None))
        # A number with a fraction keeps its tolerance, whole or not on the other machine.
        self.assertTrue(peers.same(5000000.5, 5000000))

    def test_15_true_before_the_input_and_nobody_says_so(self):
        # An earlier run left the target at 80, so "the shot hurt" holds whatever the shot does.
        # Single-player passes such a wait too, and marks it already_true.
        path = "@s/pawn(@c2):Health"
        check = dict(id="hurt", path=path, cmp="<", value=100, within_ms=2000)
        result = answered([check], dict(lanes=[dict(peer="@c1", index=0, injected_ms=20)],
                                        state=[series(path, (0, 80), met=lambda v: v < 100, id="hurt")]))
        self.assertEqual((result["verdict"], result["check_notes"]), ("PASS", {"hurt": "already_true"}))

    def test_15_what_came_to_be_true_has_no_note(self):
        path = "@s/pawn(@c2):Health"
        check = dict(id="a", path=path, cmp="<", value=100, within_ms=2000)
        def health(*points):
            return judged(check, series(path, *points, met=lambda v: v < 100))
        self.assertEqual(health((0, 100), (500, 80)), ("PASS", None))
        self.assertEqual(health((0, 80), (200, 100), (900, 70)), ("PASS", None))    # Lost, and met again.

    def test_15_a_wait_that_was_true_at_once_says_so(self):
        # The Bridge marks a wait met at its first look. It passes, as in single-player.
        outcomes, notes = peers.judge_waits(dict(status="completed", lanes=[
            dict(peer="@c1", index=0, route="until", met_ms=3, already_true=True),
            dict(peer="@c2", index=0, route="until", met_ms=900)]))
        self.assertEqual((outcomes, notes), ({"until @c1[0]": "PASS", "until @c2[0]": "PASS"},
                                             {"until @c1[0]": "already_true"}))

    def compared(self, path, *rows):
        def call(op, **kw):
            return dict(status="completed", state=list(rows)) if op == "submit" else dict(
                multiplayer_pie=True, peers=[dict(seat="@c1", transport="UNetConnection")])
        return peers.compare(call, [path])["paths"][0]

    def test_8_compare_ignores_which_pawn_it_read(self):
        # The server has a new pawn and the client still shows the old one. A check says no, compare says yes.
        path = "pawn(@c1):Health"
        entry = self.compared(path, series("@s/" + path, (0, 100), pawns="b"),
                              series("@c1/" + path, (0, 100), pawns="a"))
        self.assertEqual((entry["agree"], entry["pawns"]), (False, {"@s": "b", "@c1": "a"}))

    def test_8_compare_does_not_vouch_for_a_shortened_series(self):
        path = "pawn(@c1):Health"
        entry = self.compared(path, series("@s/" + path, (0, 100), pawns="a"),
                              series("@c1/" + path, (0, 100), pawns="a", truncated=True))
        self.assertEqual((entry["agree"], entry["truncated"]), (False, ["@c1"]))

    def test_10_the_old_pawn_counts_as_new_on_a_client(self):
        # The server's row says which pawn was first, and a path that names a client never looks at it.
        # The client only received the old pawn a little late.
        path = "pawn(@c2):Health"
        check = dict(id="a", path="@c1/" + path, cmp="=", value=100, within_ms=3000, pawn="respawned")
        client = series("@c1/" + path, (0, "not_present"), (200, 100), pawns="-a", met=lambda v: v == 100, id="a")
        self.assertEqual(judged(check, series("@s/" + path, (0, 100), pawns="a", reference=True), client),
                         ("INCONCLUSIVE", "no_new_pawn"))

    def test_10_the_old_pawn_counts_as_new_because_of_another_check(self):
        # Check b names the server's value, so that row carries b's id and check a no longer finds it.
        path = "pawn(@c2):Health"
        check = dict(id="a", path=path, agree=["@c1", "@c2"], within_ms=3000, pawn="respawned")
        late = [series(f"@c{n}/" + path, (0, "not_present"), (200, 100), pawns="-a", id="a") for n in (1, 2)]
        self.assertEqual(judged(check, series("@s/" + path, (0, 100), pawns="a", id="b"), *late),
                         ("INCONCLUSIVE", "no_new_pawn"))

    def test_3_nothing_happened_because_nothing_was_sent(self):
        # The seat's pawn was gone before its only step, so the shot which must not hurt was never fired.
        path = "@s/pawn(@c2):Health"
        result = answered([dict(id="unhurt", path=path, cmp="=", value=100, within_ms=1000)], dict(
            lanes=[dict(peer="@c1", index=0, route="action", stopped="pawn_gone", sent=False)],
            state=[series(path, (0, 100), met=lambda v: v == 100, id="unhurt")]))
        self.assertEqual((result["verdict"], result["check_notes"]), ("INCONCLUSIVE", {"unhurt": "lane_stopped"}))

    def test_3_no_event_because_the_lane_was_cut_short(self):
        # Held for 1 of 60 ticks, then the pawn died. No hit was seen, and none could be.
        result = dict(status="completed", cleanup=True, event_gap=False, events=[], lanes=[
            dict(peer="@c1", index=0, injected_ms=5, stopped="pawn_gone")])
        check = dict(id="none", event="hit", after_input="@c1", within_ms=700, count=0)
        self.assertEqual(peers.judge_events(result, {"hit": dict(peer="@s", event="demo.hit")}, [check]),
                         "INCONCLUSIVE")
        self.assertEqual(result["check_notes"], {"none": "lane_stopped"})

    def test_12_a_following_lane_whose_step_was_cut(self):
        # The step that fired was cut by the pawn's death, which a lane without `follow` reports as `stopped`.
        path = "@s/pawn(@c2):Health"
        result = answered([dict(id="hurt", path=path, cmp="<", value=100, within_ms=1000)], dict(
            lanes=[dict(peer="@c1", index=0, route="action", injected_ms=5, cut="pawn_gone")],
            state=[series(path, (0, 100), met=lambda v: v < 100, id="hurt")]))
        self.assertEqual((result["verdict"], result["check_notes"]), ("INCONCLUSIVE", {"hurt": "lane_stopped"}))

    def test_12_a_copy_that_never_moved_because_nothing_was_sent(self):
        # The lane ended before its only step. The displacement check beside it knows that, converge does not.
        result = converging(walk(lambda t: 0, lambda t: 0),
                            lanes=[dict(peer="@c1", index=0, stopped="mapping_changed", sent=False)])
        self.assertEqual(result, ("INCONCLUSIVE", "mapping_changed"))

    def test_12_a_wait_for_input_that_was_never_sent(self):
        # @c1 waits for the hit of @c2, whose lane ended before its shot.
        wait = dict(peer="@c1", index=0, route="until", stopped="wait_unmet")
        def judged_wait(*rows):
            outcomes, notes = peers.judge_waits(dict(status="completed", lanes=[wait, *rows]))
            return outcomes["until @c1[0]"], notes["until @c1[0]"]
        shot = dict(peer="@c2", index=0, route="action")
        self.assertEqual(judged_wait(dict(shot, stopped="mapping_changed", sent=False)),
                         ("INCONCLUSIVE", "lane_stopped"))
        self.assertEqual(judged_wait(dict(shot, cut="pawn_gone")), ("INCONCLUSIVE", "lane_stopped"))
        # Its own lane ends with it, and another wait that ran out is no missing input.
        self.assertEqual(judged_wait(shot, dict(peer="@c1", index=1, route="action", stopped="wait_unmet",
                                                sent=False),
                                     dict(peer="@c3", index=0, route="until", stopped="wait_never_arrived")),
                         ("FAIL", "wait_unmet"))
        # A wait that never began: an earlier step of the same seat ended the lane.
        outcomes, _ = peers.judge_waits(dict(status="completed", lanes=[
            wait, dict(peer="@c1", index=1, route="until", stopped="wait_unmet", sent=False)]))
        self.assertEqual(outcomes, {"until @c1[0]": "FAIL", "until @c1[1]": "INCONCLUSIVE"})

    def test_21_converge_gives_up_at_the_first_wide_gap(self):
        # One frame takes 64 ms right after the input, as in Lyra. For the 1900 ms after it both machines are
        # sampled every 30 ms and show the same place, far from where the pawn began.
        rows = walk(lambda t: min(t * 5, 300), lambda t: min(t * 5, 300), [0, 30, 60] + list(range(124, 2100, 30)))
        self.assertEqual(converging(rows, join_ms=60), ("PASS", "sample_gap 64 ms at 60 ms"))


def watching(arrives_at, ready_ms, role="SimulatedProxy", lost=None):
    """A walk of @c1 which @c2 watches, whose copy the stand-in shows from read number `arrives_at`. Returns the
    result and every request. `lost` is a seat which is ready only at the first describe."""
    asked = []

    def call(op, **kw):
        asked.append((op, kw))
        number = sum(name == op for name, _ in asked)
        if op == "describe":
            return dict(multiplayer_pie=True, ready=True, server="dedicated", target=f"t{number}", peers=[
                dict(seat=seat, ready=number == 1 or seat != lost, reason="no_pawn",
                     actions=[dict(name="IA_Move", handle="move")], transport="UNetConnection")
                for seat in ("@c1", "@c2")])
        if op == "read":
            if number < arrives_at:
                return dict(status="pending", peer=kw["peer"], owner=kw["owner"], NetRole="None",
                            reason="identity_pending")
            return dict(status="ok", peer=kw["peer"], owner=kw["owner"], NetRole=role)
        return dict(status="completed", cleanup=True, input_released=True, baseline={}, join_ms=0, lanes=[],
                    trace=[{"ms": 0, "@c2/@c1": [0, 0, 0]}, {"ms": 500, "@c2/@c1": [90, 0, 0]}],
                    diagnostics=dict(unscoped_error=False, ensure=False, script_error=""))
    case = dict(version=2, mode="verify", timeout_ms=5000, phases=[dict(
        id="walk", ready_ms=ready_ms, max_late_ms=100, max_skew_ms=100,
        parallel=[dict(peer="@c1", steps=["do IA_Move --ticks 30"])])],
        observe=[dict(id="seen", peer="@c2", motion="pawn(@c1)", point="root", NetRole="SimulatedProxy")],
        checks=[dict(id="walked", track="seen", within_ms=500, displacement_cm_min=30)])
    return peers.run(call, case), asked


class CopiesToWaitFor(unittest.TestCase):
    """`ready_ms` also covers the copies a case watches."""

    def test_the_lanes_use_what_is_there_after_the_wait(self):
        result, asked = watching(3, 2000)
        self.assertEqual(result["status"], "completed")
        self.assertEqual([kw["target"] for op, kw in asked if op == "submit"], ["t2"])
        # A seat which is no longer ready by then is not driven.
        result, asked = watching(3, 2000, lost="@c1")
        self.assertEqual((result["status"], result["seats"]), ("peers_not_ready", {"@c1": "no_pawn"}))
        self.assertNotIn("submit", [op for op, _ in asked])

    def test_a_copy_that_never_comes(self):
        started = time.monotonic()
        result, asked = watching(10 ** 6, 200)
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual((result["verdict"], result["verdict_reason"], result["copies"]),
                         ("INCONCLUSIVE", "replica_unavailable", {"seen": "identity_pending"}))
        ops = [op for op, _ in asked]
        self.assertGreater(ops.count("read"), 1)
        self.assertNotIn("submit", ops)
        # Without time to get ready it is read once.
        result, asked = watching(10 ** 6, 0)
        self.assertEqual([op for op, _ in asked], ["describe", "read"])
        # Another role than the case names is no such copy.
        self.assertEqual(watching(1, 0, role="Authority")[0]["copies"], {"seen": "Authority"})

    def test_20_a_watched_copy_that_arrives_a_moment_later(self):
        # Both players are ready on the server, and @c2 receives @c1's pawn 100 ms after the first look. The case
        # allows 2 s to get ready. In Lyra this ended `move` at once, right after the players had joined.
        self.assertEqual(watching(3, 2000)[0]["status"], "completed")


class NothingMoved(unittest.TestCase):
    """`converge` blames the copy only where one of the two pawns went somewhere. No gap, no lane stopped."""

    def test_neither_pawn_left_its_first_place(self):
        self.assertEqual(converging(walk(lambda t: 0, lambda t: 0)), ("INCONCLUSIVE", "nothing_moved"))

    def test_one_of_them_moved(self):
        walked = lambda t: min(t, 300)
        out_and_back = lambda t: min(t, 600 - t) if t < 600 else 0
        still = lambda t: 0
        for server, copy in ((walked, still), (still, walked), (out_and_back, still)):
            self.assertEqual(converging(walk(server, copy)), ("FAIL", None))

    def test_a_new_pawn_has_its_own_first_place(self):
        # Both show a new pawn 2,000 cm away which never walks. The jump to it is no walk.
        place = lambda t: 2000 if t >= 1000 else 0
        spans = {name: [dict(from_ms=0, pawn="a"), dict(from_ms=1000, pawn="b")] for name in ("@s/@c1", "@c2/@c1")}
        self.assertEqual(converging(walk(place, place), spans), ("INCONCLUSIVE", "nothing_moved"))


class SampleGaps(unittest.TestCase):
    """A wide gap between two samples hides what happened in it, and nothing more."""

    def judged(self, copy, gaps=((100, 250),), until=2501, step=25):
        """The server's pawn walks right, and `copy` gives the copy's X from the server's."""
        times = [t for t in range(0, until, step) if not any(a < t < b for a, b in gaps)]
        return converging(walk(lambda t: t, lambda t: copy(t), times))

    def test_agreement_does_not_reach_across_a_gap(self):
        behind = lambda t: t - 100
        # 150 ms on each side of the gap is not 200 ms in a row.
        both = lambda t: t if 300 <= t <= 450 or 600 <= t <= 750 else behind(t)
        self.assertEqual(self.judged(both, gaps=((450, 600),))[0], "INCONCLUSIVE")
        # Agreement which starts after the window, or reaches its length only after it, is too late.
        self.assertEqual(self.judged(lambda t: t if t > 2000 else behind(t))[0], "INCONCLUSIVE")
        self.assertEqual(self.judged(lambda t: t if t >= 1900 else behind(t))[0], "INCONCLUSIVE")
        # Equal at every sample, and every gap too wide.
        self.assertEqual(self.judged(lambda t: t, gaps=(), step=100)[0], "INCONCLUSIVE")

    def test_a_gap_is_never_a_fail(self):
        for copy in (lambda t: t / 2, lambda t: 0):    # Behind to the end, and one that never left.
            self.assertEqual(self.judged(copy), ("INCONCLUSIVE", "sample_gap 150 ms at 100 ms"))

    def test_a_pass_names_the_widest_gap_before_it(self):
        copy = lambda t: t
        self.assertEqual(self.judged(copy, gaps=((100, 175), (200, 350), (900, 1500))),
                         ("PASS", "sample_gap 150 ms at 200 ms"))
        # The time before the first sample is a gap too.
        rows = walk(copy, copy, range(100, 2501, 25))
        self.assertEqual(converging(rows), ("PASS", "sample_gap 100 ms at 0 ms"))


# One seat's step was cut by its pawn's death, so not all the input of this run reached the game.
CUT = dict(peer="@c1", index=0, route="action", injected_ms=5, cut="pawn_gone")


class UndeliveredInput(unittest.TestCase):
    """With a lane stopped or cut, a check says PASS only for a change it saw and FAIL only for a fault it saw."""

    def state(self, check, *rows, ran=5000):
        return judged(dict(dict(id="a", path="pawn(@c2):Health", within_ms=3000), **check), *rows,
                      ran=ran, lanes=[CUT])

    def server(self, *points, **extra):
        return series("@s/pawn(@c2):Health", *points, **extra)

    def client(self, *points, **extra):
        return series("@c1/pawn(@c2):Health", *points, **extra)

    def events(self, checks, *seen):
        specs = {name: dict(peer="@s", event="demo." + name) for name in ("hit", "seen")}
        result = dict(status="completed", cleanup=True, event_gap=False, lanes=[CUT],
                      events=[dict(peer="@s", event="demo." + name, ms=ms, fields=fields)
                              for name, ms, fields in seen])
        peers.judge_events(result, specs, checks)
        return result["checks"], result.get("check_notes", {})

    def test_a_pass_that_saw_a_change_stays(self):
        passed = ("PASS", None)
        equals = dict(cmp="=", value=70)
        met = lambda v: v == 70
        self.assertEqual(self.state(equals, self.server((0, 100), (500, 70), met=met)), passed)
        exists = dict(path="@s/actor(Door)#exists", cmp="=", value=True)
        self.assertEqual(self.state(exists, series("@s/actor(Door)#exists", (0, False), (500, True),
                                                   met=lambda v: v is True)), passed)
        self.assertEqual(self.state(dict(changes=True), self.server((0, 0), (100, 1))), passed)
        both = dict(agree=["@s", "@c1"])
        self.assertEqual(self.state(both, self.server((0, 100), (500, 50)), self.client((0, 100), (560, 50))), passed)
        # The new pawn is itself the change, though it was right from its first reading.
        respawned = dict(equals, pawn="respawned")
        self.assertEqual(self.state(respawned, self.server((0, 100), (900, 70), met=met, pawns="ab")), passed)
        # An absence of a thing that was there at first and went away.
        gone = dict(path="@s/actor(Door)#exists", cmp="=", value=False)
        self.assertEqual(self.state(gone, series(gone["path"], (0, True), (500, False), met=lambda v: v is False)),
                         passed)
        # Events, a walk, a copy that followed it and a wait that was met.
        hit = dict(id="hit", event="hit", after_input="@c1", within_ms=700, count=1)
        seen = dict(id="seen", event="seen", after_input="@c1", within_ms=700, count=1)
        checks, _ = self.events([hit, seen, dict(id="order", before="hit", then="seen")],
                                ("hit", 20, {}), ("seen", 40, {}))
        self.assertEqual(checks, {"hit": "PASS", "seen": "PASS", "order": "PASS"})
        self.assertEqual(converging(walk(lambda t: min(t, 300), lambda t: min(t, 300)), lanes=[CUT]), passed)
        walked = dict(status="completed", cleanup=True, trace=walk(lambda t: min(t, 300), lambda t: 0), lanes=[CUT])
        check = dict(id="a", track="c", within_ms=2000, displacement_cm_min=30)
        self.assertEqual(peers.judge(walked, {"c": "@s/@c1"}, [check]), "PASS")
        outcomes, _ = peers.judge_waits(dict(status="completed", lanes=[
            CUT, dict(peer="@c2", index=0, route="until", met_ms=30)]))
        self.assertEqual(outcomes, {"until @c2[0]": "PASS"})

    def test_a_pass_that_saw_nothing_change_is_not_one(self):
        nothing = ("INCONCLUSIVE", "lane_stopped")
        # What is already so at the first reading may be so only because nothing was done.
        self.assertEqual(self.state(dict(cmp="=", value=100), self.server((0, 100), met=lambda v: v == 100)), nothing)
        gone = dict(path="@s/actor(Door)#exists", cmp="=", value=False)
        self.assertEqual(self.state(gone, series(gone["path"], (0, False), met=lambda v: v is False)), nothing)
        self.assertEqual(self.state(dict(agree=["@s", "@c1"]), self.server((0, 100)), self.client((0, 100))), nothing)
        checks, notes = self.events([dict(id="quiet", event="hit", after_input="@c1", within_ms=700, count=0)])
        self.assertEqual((checks, notes), ({"quiet": "INCONCLUSIVE"}, {"quiet": "lane_stopped"}))

    def test_a_fault_that_was_seen_stays_a_fail(self):
        failed = ("FAIL", None)
        # A player killed on purpose cuts the lane, and then the machines show different health for good.
        both = dict(agree=["@s", "@c1"])
        self.assertEqual(self.state(both, self.server((0, 100), (900, 50)), self.client((0, 100))), failed)
        # Not for longer than allowed, but for a second and more up to the end of the run.
        late = dict(both, within_ms=17000)
        self.assertEqual(self.state(late, self.server((0, 100)), self.client((0, "not_present"), (8000, 50)),
                                    ran=21000), failed)
        gone = dict(path="@s/actor(Door)#exists", cmp="=", value=False)
        back = series(gone["path"], (0, False), (900, True), met=lambda v: v is False)
        self.assertEqual(self.state(gone, back), failed)
        hit = dict(id="hit", event="hit", after_input="@c1", within_ms=700, count=1, where=dict(result="hit"))
        right, wrong = ("hit", 20, dict(result="hit")), ("hit", 20, dict(result="miss"))
        self.assertEqual(self.events([hit], right, right)[0], {"hit": "FAIL"})
        self.assertEqual(self.events([hit], wrong)[0], {"hit": "FAIL"})
        self.assertEqual(self.events([dict(hit, count=0, where={})], right)[0], {"hit": "FAIL"})
        seen = dict(id="seen", event="seen", after_input="@c1", within_ms=700, count=1)
        checks, _ = self.events([hit, seen, dict(id="order", before="hit", then="seen")],
                                ("hit", 40, dict(result="hit")), ("seen", 20, {}))
        self.assertEqual(checks["order"], "FAIL")
        # The server's pawn walked, so it had input, and the copy stayed behind.
        self.assertEqual(converging(walk(lambda t: min(t, 300), lambda t: 0), lanes=[CUT]), failed)
        # Another player's cut lane does not excuse a pawn that had all its own input and did not walk.
        stood = dict(status="completed", cleanup=True, trace=walk(lambda t: 0, lambda t: 0),
                     lanes=[dict(peer="@c1", index=0, route="action"), dict(CUT, peer="@c2")])
        check = dict(id="a", track="c", within_ms=2000, displacement_cm_min=30)
        self.assertEqual(peers.judge(stood, {"c": "@s/@c1"}, [check]), "FAIL")

    def test_a_fail_without_a_seen_fault_is_not_one(self):
        nothing = ("INCONCLUSIVE", "lane_stopped")
        # The new pawn appears only at 5 s and the copy is 300 ms behind: no two machines ever showed two values.
        both = dict(agree=["@s", "@c1"], within_ms=2000)
        died = dict(both, pawn="respawned")
        self.assertEqual(self.state(died, self.server((0, 100), (500, "requires_pawn"), (5000, 100), pawns="a-b"),
                                    self.client((0, 100), (800, "not_present"), (5300, 100), pawns="a-b"),
                                    ran=7000)[0], "INCONCLUSIVE")
        # One machine has no value for longer than allowed. That is not two different ones.
        self.assertEqual(self.state(both, self.server((0, 100)), self.client((0, "not_present"), (5300, 100)),
                                    ran=7000), nothing)
        # A thing that was there from the start and never went.
        gone = dict(path="@s/actor(Door)#exists", cmp="=", value=False)
        self.assertEqual(self.state(gone, series(gone["path"], (0, True), met=lambda v: v is False)), nothing)
        checks, _ = self.events([dict(id="hit", event="hit", after_input="@c1", within_ms=700, count=1)])
        self.assertEqual(checks, {"hit": "INCONCLUSIVE"})
        # A player who only waited was sent no input, whoever else's lane was cut.
        stood = dict(status="completed", cleanup=True, trace=walk(lambda t: 0, lambda t: 0),
                     lanes=[dict(peer="@c1", index=0, route="until", met_ms=10), dict(CUT, peer="@c2")])
        check = dict(id="a", track="c", within_ms=2000, displacement_cm_min=30)
        self.assertEqual(peers.judge(stood, {"c": "@s/@c1"}, [check]), "INCONCLUSIVE")
        self.assertEqual(stood["check_notes"], {"a": "lane_stopped"})
