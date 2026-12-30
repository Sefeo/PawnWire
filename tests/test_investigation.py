# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from cli import pw, peers, receipts


class Investigation(unittest.TestCase):
    def test_profiled_json_has_one_final_locator(self):
        import io, sys
        from contextlib import nullcontext, redirect_stdout
        from unittest.mock import patch
        def request(pipe,ticket,op,**kw):
            if op == "describe":
                return dict(multiplayer_pie=True,ready=True,target="t",peers=[dict(seat="@c2")])
            self.assertEqual(op, "submit")
            return dict(status="completed",id=kw["id"],lanes=[],trace=[{"ms":0,"@s/@c2":[0,0,0]}])
        with TemporaryDirectory() as folder:
            dest=Path(folder)/"run.json"
            with patch.object(sys,"argv",["pw","plan","parallel { @c2 [key F] }","--save",str(dest),
                                          "--profile","--brief","--json"]), \
                    patch.object(pw,"select",return_value=(42,"fake","ticket")), \
                    patch.object(pw,"connect",return_value=nullcontext(None)), patch.object(pw,"request",request), \
                    redirect_stdout(io.StringIO()) as out:
                self.assertEqual(pw.main(),0)
            reply=json.loads(out.getvalue())
            self.assertEqual(Path(reply["receipt"]),dest)
            self.assertNotIn("trace",reply)
            self.assertTrue(json.loads(dest.read_text())["trace"])

    def test_skipped_and_unsent(self):
        r = dict(status="completed", settle_ms=1, join_ms=2, ran_ms=4,
                 lanes=[dict(peer="@c2", sent=False, stopped="lost", action_tick=9)],
                 rows=[dict(cmd="setup",status="ok",skipped=True,taken=False)])
        s = receipts.summary(r)
        self.assertEqual(s["coverage"], "incomplete")
        self.assertEqual(s["lanes"], r["lanes"])
        self.assertEqual(s["steps"], r["rows"])

    def test_interruption_before_and_after_acceptance(self):
        import io, sys
        from contextlib import nullcontext, redirect_stderr
        from unittest.mock import patch
        for when in ("describe", "submit", "collect"):
            sent = []
            def request(pipe,ticket,op,**kw):
                if op == "submit":
                    sent.append(kw["id"])
                if op == when:
                    raise KeyboardInterrupt
                if op == "describe":
                    return dict(multiplayer_pie=True,ready=True,target="t",peers=[dict(seat="@c2")])
                return dict(status="running")
            with patch.object(sys,"argv",["pw","plan","parallel { @c2 [key F] }","--no-save","--brief","--json"]), \
                    patch.object(pw,"select",return_value=(42,"fake","ticket")), \
                    patch.object(pw,"connect",return_value=nullcontext(None)), patch.object(pw,"request",request), \
                    redirect_stderr(io.StringIO()) as err:
                self.assertEqual(pw.main(),130)
            r = json.loads(err.getvalue())
            self.assertFalse(r["retry_safe"])
            self.assertEqual(r["delivery"],dict(describe="not_sent",submit="delivery_unknown",collect="accepted")[when])
            if when=="describe":
                self.assertNotIn("id", r)
                self.assertFalse(sent)
            else:
                self.assertEqual([r["id"]], sent)
                self.assertEqual(r["recovery"], "collect "+sent[0])

    def test_reordered_holds_are_the_same_action(self):
        node = dict(seat="@c2", actions=[dict(name="Move", handle="A", type="axis2d")])
        for hold in ("--tap", "--seconds .25", "--ticks 2"):
            a = f"do Move {hold} --value=-1,0"
            b = f"do Move --value=-1,0 {hold}"
            self.assertEqual(peers.lane(node, a, timed=True), peers.lane(node, b, timed=True))
            self.assertEqual(peers.lane(node, a, offline=True), peers.lane(node, b, offline=True))
            for suffix in (" --value=1,0", " --tap", " --ticks 1", " --seconds .1", " extra"):
                with self.assertRaises(ValueError):
                    peers.lane(node, a+suffix, timed=True)
        with self.assertRaisesRegex(ValueError, "peer_timed_actions"):
            peers.lane(node, "do Move --seconds .25 --value=0,1")

    def test_compact_scripts(self):
        args = ["observe", "--peer", "@c2", "--trial", "do Move --seconds .25 --value=0,1",
                "--state", "gs:Score", "--compare-peers"]
        for flags in (["--json", "--brief"], ["--brief", "--json"]):
            a = pw.parse(args + flags)
            self.assertTrue(a.json and a.brief)
            r = self.execute(self.plan())
            drop = dict(actor="C", server_actor="S", count=1, function="Trigger")
            r.update(diagnostics=dict(dropped_calls=[drop]), verdict="FAIL", modified=True,
                     failure_receipt=dict(retry_safe=False), input_unknown=True, cleanup=False)
            out = json.loads(pw.live_output(1,r,a))
            self.assertEqual(out["diagnostics"]["dropped_calls"], [drop])
            self.assertEqual(out["dropped_calls_scope"], "run")
            self.assertEqual(out["dropped_calls_reason"], "no_owning_connection")
            self.assertEqual(out["motion"][0]["excursion_cm"], 100)
            self.assertNotIn("trace", out)
            for key in ("id","failure_receipt","modified","input_unknown","cleanup","verdict"):
                self.assertEqual(r[key],out[key])
            self.assertEqual(len(r["trace"]),200)
            refused = dict(status="baseline_unavailable", missing=[dict(unavailable="not_present")])
            self.assertEqual(json.loads(pw.live_output(1,refused,pw.parse(args+flags+["--preflight"]))), refused)
            other = dict(status="ok",path="shot.png",width=321)
            self.assertEqual(json.loads(pw.live_output(1,other,pw.parse(["collect","abc",*flags]))),other)

    def test_snapshot_and_saved_mark(self):
        with TemporaryDirectory() as d:
            providers = dict(pawn=dict(grounded=True), camera=dict(yaw=95))
            for flags in (["--mark","before"], ["--compare","before","--json"]):
                a = pw.parse(["observe","--include","pawn,camera","--brief",*flags])
                a.store = Path(d)
                def call(op, **kw):
                    self.assertEqual(op, "read")
                    return dict(status="ok",world="w",target="t",tick=5,values=providers,truncated=True)
                reply = pw.live_output(1,pw.execute(call,a),a)
                self.assertIn("camera",reply)
                self.assertIn("grounded",reply)
                self.assertIn("truncated",reply)
                if a.json:
                    data = json.loads(reply)
                    self.assertFalse(data["changed"])
                    self.assertEqual(data["values"],providers)
                    self.assertEqual(data["world"],"w")

    def test_late_save_failure_no_second_submission(self):
        from contextlib import redirect_stderr
        from io import StringIO
        from unittest.mock import patch
        a = self.plan()
        r = self.execute(a)
        with TemporaryDirectory() as d, redirect_stderr(StringIO()), patch.object(Path,"open",side_effect=OSError("disk full")):
            pw.persist(a,r,Path(d))
        self.assertFalse(r["receipt_saved"])
        self.assertEqual([r["id"]],self.sent)
        self.assertEqual(receipts.summary(r)["id"],r["id"])

    def plan(self):
        return pw.parse(["plan", "parallel { @c2 [key F] }"])

    def execute(self, args, lose=False):
        rows = [{"ms": i, "@s/@c2": [100 if i == 1 else 0, 0, 0]} for i in range(200)]
        self.sent = []
        def call(op, **kw):
            if op == "describe":
                return dict(multiplayer_pie=True, ready=True, target="t", peers=[dict(seat="@c2")])
            if op == "submit":
                self.sent.append(kw["id"])
                if lose:
                    raise pw.WireError("lost")
                return dict(id=kw["id"], status="completed", lanes=[], trace_rows=200, trace_paged=True)
            self.assertEqual(op, "trace")
            start = kw["from"]
            return dict(status="ok", rows=rows[start:start+100], next=100 if not start else None)
        return pw.execute(call, args)

    def test_persist_before_formatting(self):
        args = self.plan()
        result = self.execute(args)
        with TemporaryDirectory() as folder:
            pw.persist(args, result, Path(folder))
            saved = json.loads(Path(result["receipt"]).read_text())
            self.assertEqual(len(saved["trace"]), 200)
            self.assertEqual(saved["trace"][1]["@s/@c2"][0], 100)
            self.assertNotIn("trace", json.loads(pw.render_result(1, result, args)))
            args.json = True
            self.assertLessEqual(len(json.loads(pw.render_result(1, result, args))["trace"]), 85)
            self.assertEqual(len(result["trace"]), 200)

    def test_lost_submit(self):
        args = self.plan()
        with self.assertRaises(pw.WireError):
            self.execute(args, True)
        self.assertEqual(self.sent, [args.batch_id])

    def test_missing_velocity_is_visible_in_brief_and_json(self):
        result = dict(status="completed", rows=[
            dict(cmd="observe", values=dict(pawn=dict(pos=[1, 2, 3], velocity_unavailable="invalid_source"))),
            dict(cmd="key", delta=[], delta_incomplete=True, velocity_unavailable=True)])
        for as_json in (False, True):
            text = receipts.render(result, as_json=as_json)
            self.assertIn("invalid_source", text)
            self.assertIn("delta_incomplete", text)
            self.assertIn("velocity_unavailable", text)

    def test_receipt_views(self):
        result = self.execute(self.plan())
        self.assertEqual(receipts.summary(result)["motion"][0]["excursion_cm"],100)
        self.assertEqual(receipts.summary(result)["motion"][0]["displacement_cm"],0)
        result.update(settle_ms=100,join_ms=100,ran_ms=201,
                      state=[dict(path="a",last_sample_ms=199,points=[dict(ms=0,value=False)])])
        self.assertEqual(receipts.summary(result)["coverage"],"incomplete")
        result["state"][0]["last_sample_ms"]=201
        self.assertNotIn("coverage",receipts.summary(result))
        result["state"][0]["points"].insert(0,dict(ms=0,unavailable="not_present"))
        self.assertIn("not_present",receipts.render(result))
        result["trace_paged"]=True
        result["trace"]=[]
        self.assertTrue(receipts.summary(result)["trace_incomplete"])
        with TemporaryDirectory() as folder:
            path=Path(folder)/"receipt.json"
            path.write_text(json.dumps(result))
            for view in ("motion","changes","errors","show"):
                self.assertIn("status",json.loads(receipts.render(receipts.load(path),view,as_json=True)))
            path.write_text("{}")
            with self.assertRaises(ValueError):
                receipts.load(path)

    def test_duration_union(self):
        node=dict(seat="@c2",actions=[dict(name="Drive",handle="A",type="axis2d")])
        base="do Drive --value=0,1 "
        for seconds in (".01","5"):
            action=peers.lane(node,base+"--seconds "+seconds,timed=True)
            self.assertNotIn("ticks",action)
            self.assertEqual(action["hold_s"],float(seconds))
        for invalid in ("--seconds 0","--seconds .009","--seconds 5.01","--ticks 601","--ticks 0",
                        "--tap --seconds 1","--ticks 1 --seconds 1"):
            with self.assertRaises(ValueError):
                peers.lane(node,base+invalid,timed=True)
        with self.assertRaisesRegex(ValueError,"components"):
            peers.lane(node,"do Drive --tap")
        self.assertEqual(peers.lane(node,"key F --seconds .9")["duration_ms"],900)

    def test_no_input(self):
        ops=[]
        state=dict(status="ok",ready=True,multiplayer_pie=True,server="listen",drive=True,target="t",
                   peers=[dict(seat="@c1",transport="local",actions=[]),
                          dict(seat="@c2",transport="UNetConnection",
                               actions=[dict(name="Fire",handle="A",type="bool")])])
        def call(op,**kw):
            ops.append(op)
            self.assertIn(op,("describe","read"))
            if op=="describe":
                return state
            self.assertEqual(kw["paths"],["@s/gs:Score","@c2/gs:Score"])
            return dict(status="ok",values=[dict(value=1),dict(unavailable="gone")])
        args=["observe","--peer","@c2","--trial","do Fire --seconds .2","--state","gs:Score","--compare-peers"]
        with self.assertRaisesRegex(ValueError,"peer_timed_actions"):
            pw.execute(call,pw.parse(args))
        state.update(peer_timed_actions=True,peer_trials=True)
        self.assertEqual(pw.execute(call,pw.parse([*args,"--preflight"]))["status"],"baseline_unavailable")
        with self.assertRaisesRegex(ValueError,"step 2"):
            pw.execute(call,pw.parse(["plan","parallel { @c2 [key F; do Fire --ticks 0] }"]))
        with self.assertRaisesRegex(ValueError,"invalid peer path"):
            pw.execute(call,pw.parse([*args,"--state","gs:Bad..X","--preflight"]))
        state["drive"]=False
        with self.assertRaisesRegex(ValueError,"drive permission"):
            pw.execute(call,pw.parse([*args,"--preflight"]))

    def test_offline(self):
        args=pw.parse(["observe","--peer","@c2","--trial","do Fire --seconds .2",
                       "--compare-peers","--validate"]+sum([["--state","gs:Value"+str(i)] for i in range(4)],[]))
        result=peers.run(None,peers.parallel(args.steps,5),trial=args)
        self.assertEqual(result["bindings"],"unresolved")
        for file in ("replica-motion","pvp"):
            doc=json.loads(Path("docs/examples/"+file+".pw.json").read_text())
            self.assertEqual(peers.run(None,doc,True)["status"],"ok")


class Discovery(unittest.TestCase):
    def test_examples_and_formats(self):
        import shlex
        parser = pw._parser()
        for page in (parser, parser.commands["observe"]):
            help_text = page.format_help()
            self.assertIn("describe --brief", help_text)
            self.assertIn("--json", help_text)
            self.assertIn("without a case", help_text)
            for line in pw.INVESTIGATE.splitlines()[1:-1]:
                self.assertIn(line, help_text)
                words = shlex.split(line.removeprefix("Single player: "))
                args = pw.parse(words)
                if words[0] == "observe":
                    self.assertTrue(args.brief)
                    self.assertTrue(pw.parse(words + ["--json"]).json)
                    offline = pw.parse(words + ["--validate"])
                    if "--peer" in words:
                        self.assertEqual(peers.run(None, peers.parallel(offline.steps, 5),
                                                   trial=offline)["status"], "ok")

    def test_guide_and_compact_seats(self):
        state = dict(status="ok", multiplayer_pie=True, ready=True, drive=True, setup=False,
                     peer_trials=True, peers=[dict(seat="@c1", actions=[]),
                     dict(seat="@c2", actions=[dict(name=f"Action{i}", type="bool") for i in range(13)])])
        args = pw.parse(["describe", "--peers", "--brief"])
        result = pw.execute(lambda op, **kw: state, args)
        for key in ("investigation_reference", "case_v2_reference"):
            self.assertTrue(Path(result[key]).is_file())
        info = json.loads(pw.render_result(1, result, args))
        self.assertFalse(info["setup"])
        self.assertEqual("observe --help", info["next"])
        self.assertIn("compare", info["binding"])
        self.assertEqual(info["players"][0]["actions"], [])
        self.assertEqual(info["players"][1]["more_actions"], 1)
        for key in ("drive", "ready", "peer_trials"):
            self.assertNotEqual("observe --help", json.loads(receipts.describe({**result, key: False}))["next"])

    def test_nearby_is_local_even_with_one_result(self):
        args = pw.parse(["nearby", "--peer", "@c2"])
        row = {"name": "Decoy_123", "class": "Switch_C", "handle": "t1"}
        for actors in ([row], [row, dict(row, name="Decoy_124")]):
            text = pw.render_result(1, dict(status="ok", actors=actors, truncated=True), args)
            self.assertIn("Peer-local", text)
            self.assertIn("truncated", text)
            for name in ("Decoy_123", "Switch_C", "t1"):
                self.assertNotIn("actor("+name+")", text)
        with self.assertRaisesRegex(ValueError, "PROPERTY"):
            peers.read(None, "@s/actor(Decoy_123)")

    def test_compare_repairs_and_history(self):
        path = "actor(Switch_C):Active"
        reply = dict(status="completed", dropped_calls=[dict(actor="Prior", function="Use", count=1)])
        def call(op, **kw):
            if op == "describe":
                return dict(multiplayer_pie=True, peers=[])
            self.assertEqual(kw["test"], "peer_compare")
            return reply
        for reason, word in (("not_found", "nearby"), ("not_present", "replica")):
            reply["state"] = [dict(path="@s/"+path, points=[dict(ms=0, unavailable=reason)])]
            answer = peers.compare(call, [path])
            self.assertIn(word, answer["paths"][0]["fix"])
            self.assertEqual(answer["dropped_calls_scope"], "recent_play_history")
        reply["state"][0]["points"] = [dict(ms=0, value=False)]
        self.assertNotIn("fix", peers.compare(call, [path])["paths"][0])
        reply.clear()
        reply.update(status="ambiguous_actor", count=2)
        self.assertIn("exact server", peers.compare(call, [path])["fix"])
        self.assertEqual(peers.compare(call, [path])["count"], 2)

    def test_dual_views_and_diagnostic_scope(self):
        subject = "actor(LongObjectName_12345678987654321):Active"
        result = dict(status="completed", lanes=[], state=[
            dict(path=m+"/"+subject, points=[dict(ms=0, value=False)], last_sample_ms=250)
            for m in ("@s", "@c2")], trace=[
                {"ms": t, "@s/@c2": [t,0,0], "@c2/@c2": [t,0,1], "@s/@c1": [0,0,0]}
                for t in (0,250)])
        result["dropped_calls"] = [dict(actor="Prior")]
        self.assertNotIn("Prior", receipts.render(result))
        result["dropped_calls_unavailable"] = "iris"
        self.assertIn("iris", receipts.render(result))
        del result["dropped_calls_unavailable"]
        drop = dict(actor="LocalName", function="Use", count=2, server_actor="LocalName")
        result["diagnostics"] = dict(dropped_calls=[drop], warning=True)
        before = json.dumps(result)
        text = receipts.render(result)
        self.assertEqual(json.dumps(result), before)
        self.assertEqual(text.count(subject), 1)
        self.assertEqual(text.count("LocalName"), 1)
        self.assertEqual(text.count("last_sample_ms=250"), 2)
        for fact in ("scope=run", "no_owning_connection", "Use", '"count":2', "server_match",
                     "@s/@c2", "@c2/@c2", "@s/@c1", "warning=true", "@s/path1", "@c2/path1"):
            self.assertIn(fact, text)
        self.assertEqual(json.loads(receipts.render(result, as_json=True))["diagnostics"]["dropped_calls"], [drop])
        drop["server_actor"] = "Different"
        self.assertIn("Different", receipts.render(result))
        del drop["server_actor"]
        self.assertNotIn("server_match", receipts.render(result))


class Accounting(unittest.TestCase):
    def test_cap_is_not_a_complete_capture(self):
        from tests.agent_transcript import measure
        for size, flagged in ((100, True), (20000, True), (20000, False)):
            out = "x"*size
            call = dict(id="a", kind="discovery", command="list", output=out, truncated=flagged)
            turn = dict(prompt="P", messages=["done"], calls=[call], incomplete=False)
            self.assertIsNone(measure(turn, len, {"a": out})["total"])
            self.assertIsNotNone(measure(turn, len, {"a": out+"tail"})["total"])
        turn["messages"] = ["z"*20000]
        self.assertIsNone(measure(turn, len, {"a": out+"tail"})["total"])
        turn["messages"] = []
        turn["prompt"] = "z"*20000
        self.assertIsNone(measure(turn, len, {"a": out+"tail"})["total"])

    def test_long_discovery_and_missing_evidence(self):
        from tests.agent_transcript import measure, completed_outputs
        long = "x"*20000 + "TAIL"
        call = dict(id="a", kind="discovery", command="list", output=long[:20000], truncated=True)
        turn = dict(prompt="P", messages=["M"], calls=[call], incomplete=False)
        self.assertIsNone(measure(turn, len)["total"])
        event = dict(type="item.completed", item=dict(id="a", type="command_execution", aggregated_output=long))
        report = measure(turn, len, completed_outputs([json.dumps(event)]))
        self.assertEqual(report["discovery"], 20008)
        self.assertEqual(report["total"], 20010)
        self.assertIsNone(report["provider"]["billed_tokens"])
        with self.assertRaises(ValueError):
            measure(turn, len, {"a": "wrong"})
        with self.assertRaises(ValueError):
            completed_outputs([json.dumps(event)]*2)
        turn["incomplete"] = True
        self.assertIsNone(measure(turn, len, {"a": long})["total"])

    def test_mixed_input_and_usage(self):
        from tests.agent_transcript import measure
        first = dict(id="i", kind="mixed", command="mixed", output="ok", truncated=False,
                     dispatch_ms=1200, delivered_input=True, batched=True)
        turn = dict(prompt="P", calls=[first], messages=["A"], incomplete=False, raw_discovery_bytes=401,
                    provider=dict(input=501))
        report = measure(turn, len)
        self.assertEqual((report["mixed"], report["discovery"], report["total"]), (7,0,9))
        self.assertIsNone(report["first_input_ms"])
        self.assertEqual(report["provider"]["input"], 501)
        self.assertEqual(report["raw_discovery_bytes"], 401)
        first["batched"] = False
        self.assertEqual(measure(turn, len)["first_input_ms"], 1200)
