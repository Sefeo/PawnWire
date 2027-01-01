# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Offline cases. No Unreal process or project plugin required."""
import json
from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree

from cli import pw, scenarios as sc


def sample(t, x=0, n=1, token=4):
    return dict(sim_s=t, fields=dict(x=x, y=0, z=5, count=n, activation=token))


def trace(*rows, **extra):
    return sc.trajectory(dict(rows=[dict(cmd="finish_series", samples=rows, **extra)]),
                         dict(identity="activation", where={"count": 1}))


class Measurements(unittest.TestCase):
    def test_coverage(self):
        a, b = sample(0), sample(.1, 2)
        self.assertEqual(trace(a,b)["status"], "OBSERVED")
        for r in (trace(a), trace(a,b,dropped=1), trace(a,b,gap="expired"),
                  trace(a,b,sample(.3)), trace(a,b,sample(.11,token=6)),
                  trace(a,b,sample(.12,n=2)), trace(a,b,sample(.12,n=0),sample(.13))):
            self.assertEqual(r["status"], "INCONCLUSIVE")

    def test_geometry(self):
        t = trace(sample(0,-10),sample(.1,10))
        env = {"p.x":0,"p.y":5,"p.z":17,"p.radius_cm":2,"b.radius_cm":1}
        sc.spatial(t, dict(target="p",obstacle=dict(label="p",body="b")),env)
        self.assertEqual((t["clearance_cm"],t["closest_cm"],t["peak_cm_s"]), (2,13,200))
        t["status"]="INCONCLUSIVE"
        del t["clearance_cm"]
        sc.spatial(t, dict(obstacle=dict(label="p",body="b")),env)
        self.assertNotIn("clearance_cm",t)

    def test_typed_verdicts(self):
        checks = [["x","==",True],["x",">",0],["x","==","$y"],["missing","==",4]]
        for status, gap in [("completed","UNAVAILABLE"),("timeout","INCONCLUSIVE")]:
            rows = sc.evaluate(dict(status=status),checks,dict(x=1,y=1))
            self.assertEqual([r["verdict"] for r in rows], ["FAIL","PASS","PASS",gap])

    def test_interrupted_trace_is_not_a_failed_gameplay_assertion(self):
        rows = sc.evaluate(dict(status="completed"),
                           [["trace.status","==","OBSERVED"],["trace.clearance_cm",">",0]],
                           {"trace.status":"INCONCLUSIVE"})
        self.assertEqual([r["verdict"] for r in rows],["INCONCLUSIVE"]*2)

    def test_motion_discontinuity(self):
        for summary in (dict(index=0,events="launch,gap"),dict(index=0,segments=2)):
            result = dict(rows=[dict(motion=summary)])
            self.assertEqual(sc.motion_samples(None,result,0)["status"],"INCONCLUSIVE")

    def test_series_expired(self):
        step = dict(cmd="finish_series",count=2)
        pages = iter([dict(status="ok",samples=[sample(0)]),dict(status="series_unavailable")])
        sc.samples(lambda *a,**k:next(pages),dict(id="test",rows=[step]))
        self.assertIn("gap", step)

    def test_compare_no_extrapolation(self):
        a=trace(sample(1),sample(1.1,100))
        b=trace(sample(0),sample(.05,25))
        compared=sc.compare(a,b)
        self.assertAlmostEqual(compared["common_s"],.05)
        self.assertAlmostEqual(compared["max_separation_cm"],25)

    def test_plot(self):
        with tempfile.TemporaryDirectory() as folder:
            r = Path(folder)/"run.json"
            out = r.with_suffix(".svg")
            run = dict(project="Test",map="World",variant="<&",trajectory=trace(sample(0),sample(.1,10)))
            r.write_text(json.dumps(run))
            sc.plot([r],out)
            text = r.with_suffix(".txt")
            sc.plot([r], text)
            self.assertIn("Side / X / Z", text.read_text())
            self.assertEqual(len(ElementTree.parse(out).findall(".//{*}polyline")),2)
            with self.assertRaises(FileExistsError):
                sc.plot([r],out)
            run["trajectory"]["status"]="INCONCLUSIVE"
            r.write_text(json.dumps(run))
            with self.assertRaises(ValueError):
                sc.plot([r],out)


class Cases(unittest.TestCase):
    def test_panel_compatibility(self):
        root = Path(__file__).resolve().parents[1]
        case = sc.load_case(root / "examples/cases/panel.pw.json")
        program, _ = sc.expand(case, "main")
        receipts = json.loads((root / "docs/examples/panel-receipts.json").read_text())
        failed, passed = receipts["short_gesture"], receipts["corrected_gesture"]
        check = failed["first_failure"]
        self.assertTrue(program[passed["rows"][0]["step"]-1].endswith("--check " + check))
        for receipt in (failed, passed):
            self.assertTrue(receipt["modified"])
            self.assertFalse(receipt["clean_pass"])
            self.assertEqual(receipt["verdict"] == "PASS", receipt["rows"][0]["world_change"] > 30)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.case = Path(temp.name)/"sample.pw.json"
        self.receipt = Path(temp.name)/"out.json"
        self.calls = []
        self.diag = dict(script_error="",ensure=False,unscoped_error=False,warning=False)
        self.extra = {}
        self.state = dict(status="ok", project="Demo",map="UEDPIE_1_Lab",target="p",
                          capabilities=dict(batch=True,scenario=True,experiments=True,setup=True,guard_aim=True),
                          fixtures=dict(revision=2), adapter_revision=1)

    def call(self,op,**kw):
        self.calls.append(op)
        if op == "describe":
            return self.state
        if op == "submit":
            self.sent = kw
            return dict(status="running")
        if op == "collect":
            return dict(status="completed",rows=[dict(step=i+1,cmd=s["cmd"],fields=dict(x=1))
                        for i,s in enumerate(self.sent["steps"])],cleanup=True,diagnostics=self.diag) | self.extra
        self.fail(op)

    def execute(self,steps,*flags,**kw):
        self.case.write_text(json.dumps(dict(version=1,steps=steps,**kw)))
        args = pw.parse(["case",str(self.case),"--output",str(self.receipt),*flags])
        return pw.execute(self.call,args)

    def test_inputs_case_evidence(self):
        steps = ["inputs --ticks 6 --button W", "bind start game.fact"]
        self.state["capabilities"]["inputs"] = True
        for label, detail, verdict in (("sent", dict(cleanup=True), "PASS"),
                                       ("missing", {}, "INCONCLUSIVE"),
                                       ("uncertain", dict(cleanup=False), "INCONCLUSIVE")):
            self.receipt = self.case.with_name(label + ".json")
            self.extra = dict(inherited_modified=False, after_input=False,
                              first_input=dict(step=1, tick=49, cmd="inputs"),
                              rows=[dict(step=1, cmd="inputs", status="delivered", **detail),
                                    dict(step=2, cmd="bind", fields=dict(x=1))])
            result = self.execute(steps, checks=[["start.x", "==", 1]])
            self.assertEqual(result["verdict"], verdict, result)

    def test_a_replay_at_another_rate_says_so(self):
        steps = ["inputs --ticks 290 --button W@0+288", "bind start game.fact"]
        self.state["capabilities"]["inputs"] = True
        for label, sim, recorded, notice in (
                ("slow", 6.0, 120, "Recorded at 120 fps, replayed at 48. Movement may differ."),
                ("same", 2.4, 120, None), ("close", 2.9, 120, None), ("unrecorded", 6.0, None, None),
                ("unmeasured", None, 120, None)):
            self.receipt = self.case.with_name(label + ".json")
            row = dict(step=1, cmd="inputs", status="delivered", cleanup=True, press_tick=10, release_tick=298)
            if sim:
                row.update(press_sim_s=1.0, release_sim_s=1.0 + sim)
            self.extra = dict(inherited_modified=False, after_input=False,
                              first_input=dict(step=1, tick=10, cmd="inputs"),
                              rows=[row, dict(step=2, cmd="bind", fields=dict(x=1))])
            extra = dict(recorded_fps=recorded) if recorded else {}
            with self.subTest(label):
                result = self.execute(steps, checks=[["start.x", "==", 1]], **extra)
                self.assertEqual((result["verdict"], result.get("notice")), ("PASS", notice))
                self.assertEqual(json.loads(self.receipt.read_text()).get("notice"), notice)

    def test_case_pins_player_before_submit(self):
        multiplayer = Path(__file__).resolve().parents[1] / "docs/examples/replica-motion.pw.json"
        with self.assertRaisesRegex(ValueError, "version 1"):
            pw.execute(self.call, pw.parse(["case", str(multiplayer), "--target", "p"]))
        self.assertFalse(self.calls)
        for old in ("previous", ""):
            refused = self.execute(["key Q"], "--target", old)
            self.assertEqual((refused["verdict"], refused["status"]), ("INCONCLUSIVE", "stale_target"))
            self.assertFalse(self.receipt.exists())
        self.assertNotIn("submit", self.calls)
        self.execute(["key Q"], "--target", "p")
        self.assertEqual(self.sent["target"], "p")

    def test_case_expansion_consent(self):
        self.state["actions"] = [dict(name="IA_MouseLook", handle="l", type="axis2d")]
        self.state["capabilities"].update(lab=True, set=True, invoke=True, probe=True, aim_point=True,
                                          batch_shot=True, frame_capture=True)
        for i, (text, flags) in enumerate((
                ("\u00a0repeat 1 setup set pawn:HP 1", []),
                ("repeat\u000b1 setup invoke pawn PawnWireLab_Test", []),
                ("aim --at=1,2,3 --shots", []),
                ("aim --at=1,2,3 --shots", ["--allow-setup"]),
                ("repeat 1 setup reset game.reset", ["--allow-setup"]),
                ("\u00a0repeat 1 read x --optional", ["--allow-setup", "--frames"]),
                ("setup reset game.reset", ["--frames"]),
                ("shot result", ["--allow-setup"]))):
            with self.subTest(step=text, flags=flags):
                self.calls.clear()
                self.receipt = self.case.with_name(f"denied-{i}.json")
                with self.assertRaisesRegex(ValueError, "one instruction|--optional|--frames|--allow-setup"):
                    self.execute([text], *flags)
                self.assertFalse(self.calls)
                self.assertFalse(self.receipt.exists())

    def test_expanded_capture_and_setup_controls(self):
        self.state["actions"] = [dict(name="IA_MouseLook", handle="l", type="axis2d")]
        self.state["capabilities"].update(probe=True, aim_point=True, batch_shot=True, frame_capture=True)
        aim = "aim --at=1,2,3"
        capture = aim + " --shots"
        alias = "setup reset game.reset"
        for flags, missing in (([], "--allow-setup"), (["--frames"], "--allow-setup"),
                               (["--allow-setup"], "--frames")):
            with self.assertRaisesRegex(ValueError, missing):
                self.execute([alias, "shot result"], *flags)
        self.assertFalse(self.calls)
        for i, (steps, flags, expected) in enumerate((
                ([aim], [], ["traverse", "wait"]),
                ([capture], ["--frames"], ["traverse", "wait", "shot"]),
                ([alias, "shot result"], ["--allow-setup", "--frames"], ["setup", "shot"]),
                ([{"other": capture}, {"other": alias}, "wait .1"], [], ["wait"]))):
            self.receipt = self.case.with_name(f"allowed-{i}.json")
            self.execute(steps, *flags)
            self.assertEqual([s["cmd"] for s in self.sent["steps"]], expected)
            if alias in steps:
                self.assertEqual(self.sent["steps"][0]["operation"], "call")
        pw.execute(self.call, pw.parse(["plan", "repeat 2 wait .1; " + capture]))
        self.assertEqual([s["cmd"] for s in self.sent["steps"]], ["wait", "wait", "traverse", "wait", "shot"])

    def test_expanded_rows_keep_later_bindings_and_setup_evidence(self):
        self.state["actions"] = [dict(name="IA_MouseLook", handle="l", type="axis2d")]
        self.state["capabilities"].update(probe=True, aim_point=True, batch_shot=True, frame_capture=True, state=True)
        steps = ["aim --at=1,2,3 --shots", "bind after game.fact", "bind hp pawn:HP", "setup inspect"]
        for operation, verdict in (("inspect", "PASS"), ("save", "INCONCLUSIVE")):
            self.receipt = self.case.with_name(operation + ".json")
            self.extra = dict(sheet="mock.png", inherited_modified=False, after_input=False,
                              rows=[dict(step=1, cmd="traverse"), dict(step=2, cmd="wait", fields=dict(x=0)),
                                    dict(step=3, cmd="shot"), dict(step=4, cmd="adapter", fields=dict(x=7)),
                                    dict(step=5, cmd="bind", value=10),
                                    dict(step=6, cmd="setup", operation=operation, status="ok", tick=42)])
            result = self.execute(steps, "--frames", "--allow-setup", checks=[["after.x", "==", 7], ["hp", "==", 10]])
            self.assertEqual(result["verdict"], verdict, result)
            self.assertEqual(json.loads(self.receipt.read_text())["bindings"], {"after.x": 7, "hp": 10})

    def test_v2_keeps_its_own_permissions(self):
        path = Path(__file__).resolve().parents[1] / "docs/examples/replica-motion.pw.json"
        with self.assertRaisesRegex(ValueError, "without frames"):
            pw.execute(self.call, pw.parse(["case", str(path), "--frames"]))
        doc = sc.load_case(path)
        doc["setup"] = ["setup set pawn:HP 1"]
        self.case.write_text(json.dumps(doc))
        for flags, reason in (([], "--allow-setup"), (["--allow-setup"], "outbound profiles")):
            with self.assertRaisesRegex(ValueError, reason):
                pw.execute(self.call, pw.parse(["case", str(self.case), *flags]))
        self.assertFalse(self.calls)

    def test_pawn_setup_advice(self):
        advice = " ".join(sc.doctor(dict(self.state, subject=dict(kind="pawn")), [])["advice"])
        self.assertIn("pose setup, registered fixtures", advice)
        self.assertIn("setup set and setup invoke require a possessed pawn", advice)
        self.assertFalse(sc.doctor(dict(self.state, subject=dict(kind="character")), [])["advice"])

    def test_invoke_consent(self):
        step = "setup invoke pawn PawnWireLab_Ping"
        with self.assertRaisesRegex(ValueError, "allow-setup"):
            self.execute([step], "--frames")
        self.state["capabilities"].update(lab=True, invoke=False)
        self.assertIn("invoke", self.execute([step], "--allow-setup")["missing"])
        self.assertNotIn("submit", self.calls)
        self.state["capabilities"]["invoke"] = True
        self.execute([step], "--allow-setup")
        self.assertEqual(self.sent["steps"], [dict(cmd="setup", operation="invoke",
                                                   args=dict(subject="pawn", action="PawnWireLab_Ping", inputs={}))])
        self.assertEqual(sc.expand(dict(version=1, steps=[{"other": step}, "wait .1"]), "main")[0], ["wait .1"])
        for bad in (step + " --optional", dict(cmd="setup", operation="invoke", args={})):
            with self.assertRaises(ValueError):
                sc.expand(dict(version=1, steps=[bad, "wait .1"]), "main")

    def test_lab_case_capability_advice(self):
        caps = self.state["capabilities"]
        caps["setup"] = False
        for extra, expected, excluded in (({}, "Update the PawnWire plugin", "Lab mode"),
                                          (dict(lab=False), "Lab mode", "Update the PawnWire plugin"),
                                          (dict(lab=True), "Update the PawnWire plugin", "Lab mode")):
            caps.update(extra)
            result = self.execute(["setup set pawn:HP 10"], "--allow-setup")
            self.assertEqual(result["status"], "requirements_missing")
            advice = " ".join(result["advice"])
            self.assertIn(expected, advice)
            self.assertNotIn(excluded, advice)
            self.assertNotIn("-PawnWireSetup", advice)
        self.state = dict(status="disconnected")
        result = self.execute(["setup set pawn:HP 10"], "--allow-setup")
        self.assertEqual(result["status"], "disconnected")
        self.assertEqual(result["missing"], {})
        self.assertIn("doctor --local", " ".join(result["advice"]))
        self.assertNotIn("Lab mode", " ".join(result["advice"]))
        self.assertNotIn("Update", " ".join(result["advice"]))
        self.assertNotIn("submit", self.calls)

    def test_lab_refusal_in_case_brief_and_saved_receipt(self):
        self.state["capabilities"].update(lab=True, invoke=True)
        refusal = dict(status="invoke_refused", reason="protected")
        for nested in (False, True):
            self.receipt = self.case.with_name(f"refused-{nested}.json")
            row = dict(refusal, cmd="setup", step=1, operation="invoke")
            self.extra = dict(status="invoke_refused", rows=[row]) if nested else dict(refusal, rows=[])
            brief = self.execute(["setup invoke pawn PawnWireLab_Ping"], "--allow-setup")
            saved = json.loads(self.receipt.read_text())
            for reply, key in ((brief, "writes"), (saved, "rows")):
                self.assertEqual(reply["verdict"], "INCONCLUSIVE")
                self.assertEqual((reply[key][0] if nested else reply)["reason"], "protected")
                self.assertIn("public", pw.diagnostic(reply))

    def test_set_consent(self):
        step = 'setup set "t1:Current HP" 10'
        for lab in (False, True):
            self.state["capabilities"].update(lab=lab, set=lab)
            with self.assertRaisesRegex(ValueError, "allow-setup"):
                self.execute([step], "--frames")
            with self.assertRaisesRegex(ValueError, "frames"):
                self.execute([step, "shot before"], "--allow-setup")
            self.assertNotIn("submit", self.calls)
            result = self.execute([step], "--allow-setup")
            if not lab:
                self.assertIn("lab", result["missing"])
                self.assertNotIn("submit", self.calls)
        self.assertEqual(self.sent["steps"][0]["args"], dict(path="t1:Current HP", value=10))
        for bad in ("setup unknown", step + " --optional", dict(cmd="setup", operation="set", args={})):
            with self.assertRaises(ValueError):
                sc.expand(dict(version=1, steps=[bad, "wait .1"]), "main")
        self.assertEqual(sc.expand(dict(version=1, steps=[{"other": step}, "wait .1"]), "main")[0], ["wait .1"])

    def test_set_selected_variant_and_frames(self):
        steps = [{"other": "setup set pawn:Health 7"}, "wait .1"]
        variants = {"main": {}, "other": {}}
        self.execute(steps, variants=variants)
        self.assertEqual([s["cmd"] for s in self.sent["steps"]], ["wait"])
        self.calls.clear()
        with self.assertRaisesRegex(ValueError, "allow-setup"):
            self.execute(steps, "--variant", "other", variants=variants)
        self.assertFalse(self.calls)
        with self.assertRaisesRegex(ValueError, "frames"):
            self.execute(["shot before"], "--allow-setup")

    def test_consent_and_bounds(self):
        for program in (["setup face pitch=0"], ["shot frame"], ["wait .1; key J"],
                        ["bind x a", "bind x b"], [], ["repeat 4 key X"]):
            with self.assertRaises(ValueError):
                self.execute(program)
        self.assertEqual(self.calls, [])
        with self.assertRaises(ValueError):
            self.execute(["key J"],map="Unknown")
        self.assertNotIn("submit",self.calls)

    def test_invalid_checks_never_drive(self):
        with self.assertRaises(ValueError):
            self.execute(["key J"],checks=[["start.x",">",float("nan")]])
        self.assertFalse(self.calls)

    def test_preflight(self):
        self.state["capabilities"]["setup"] = False
        r = self.execute(["setup inspect"],"--allow-setup")
        self.assertIn("setup",r["missing"])
        self.assertFalse(self.receipt.exists())
        self.assertEqual(self.calls, ["describe"])

    def test_one_batch(self):
        result = self.execute(["bind start game.fact", "setup place relative=start x=1 y=2 z=3",
                               "if_fact game.fact ok=true", "key J","end"],"--allow-setup",
                              map="Lab",checks=[["start.x","==",1]])
        self.assertEqual(self.calls,["describe","submit","collect"])
        self.assertTrue(self.sent["steps"][2]["fact_condition"])
        self.assertEqual(self.sent["steps"][1]["revision"],2)
        self.assertEqual(result["checks"][0]["verdict"],"PASS")
        self.assertEqual((result["verdict"],result["clean_pass"]),("PASS",False))
        with self.assertRaises(FileExistsError):
            self.execute(["key J"])
        self.assertEqual(self.calls.count("submit"),1)

    def test_overlays(self):
        state = dict(actions=[dict(name="Move",type="axis2d",handle="m")])
        self.assertEqual(sc.overlay(["0:Move:2:1:-1"], state, 2)[0]["action"],"m")
        for overlay in ("0:Move:3:0:0", "0:Move:2:0:nan","1:J:2"):
            with self.assertRaises(ValueError):
                sc.overlay([overlay], state, 2)

    def checked(self):
        return self.execute(["bind start game.fact"], checks=[["start.x","==",1]])

    def test_advisory_warning(self):
        self.diag["warning"]=True
        self.assertTrue(self.checked()["clean_pass"])

    def test_execution_evidence_in_summary_and_full_case(self):
        self.state["capabilities"]["lab"] = True
        first = dict(step=1, tick=49, cmd="key")
        last = dict(step=2, tick=52, operation="face")
        clean = dict(inherited_modified=False, after_input=False)
        inherited = dict(clean, inherited_modified=True, modified=True, setup="fixture")
        for label, commands, record, expected in (
                ("untouched", [], clean, True),
                ("normal", ["key J"], dict(clean, first_input=first), True),
                ("inherited", [], inherited, False),
                ("unknown", [], dict(clean, history_unknown=True), False),
                ("setup", ["setup face pitch=0"], dict(clean, modified=True, setup="fixture",
                                                        last_intervention=dict(last, step=1)), False),
                ("mixed", ["key J", "setup face pitch=0"], dict(inherited, first_input=first,
                                                                last_intervention=last, after_input=True), False)):
            with self.subTest(label=label):
                self.extra = dict(record)
                if commands:
                    self.extra["rows"] = [dict(step=i, cmd="setup", status="ok", operation="face", tick=52)
                                          if cmd.startswith("setup ") else
                                          dict(step=i, cmd="key", status="delivered", press_tick=49)
                                          for i, cmd in enumerate(commands, 1)]
                    self.extra["rows"].append(dict(step=len(commands)+1, cmd="bind", fields=dict(x=1)))
                self.receipt = self.case.with_name(label+".json")
                brief = self.execute([*commands, "bind start game.fact"], "--allow-setup",
                                     checks=[["start.x","==",1]])
                for reply in (brief, json.loads(self.receipt.read_text())):
                    self.assertEqual((reply["verdict"], reply["clean_pass"]), ("PASS", expected))
                    self.assertEqual({k: reply[k] for k in record}, record)

    def test_missing_boundary_truncation_and_cleanup(self):
        self.state["capabilities"]["lab"] = False
        for i, extra in enumerate(({}, dict(after_input=False), dict(inherited_modified=False),
                                   dict(inherited_modified=False, after_input=True),
                                   dict(inherited_modified=False, after_input=False, first_input={}),
                                   dict(inherited_modified=False, input_unknown=True),
                                   dict(inherited_modified=False, after_input=False, truncated=True),
                                   dict(inherited_modified=False, after_input=False, cleanup=False))):
            with self.subTest(extra=extra):
                self.receipt = self.case.with_name(f"gap{i}.json")
                self.extra = extra
                reply = self.checked()
                self.assertEqual((reply["verdict"], reply["clean_pass"]), ("INCONCLUSIVE", False))

    def test_setup_without_intervention_cannot_certify_clean(self):
        self.extra = dict(inherited_modified=False, after_input=False,
                          rows=[dict(step=1, cmd="setup", operation="face", status="ok", tick=12),
                                dict(step=2, cmd="bind", fields=dict(x=1))])
        reply = self.execute(["setup face pitch=0", "bind start game.fact"], "--allow-setup",
                             checks=[["start.x","==",1]])
        self.assertEqual((reply["verdict"], reply["clean_pass"]), ("INCONCLUSIVE", False))

    def test_execution_markers_must_agree_with_rows(self):
        clean = dict(inherited_modified=False, after_input=False)
        face = dict(step=1, cmd="setup", operation="face", status="ok", tick=41)
        last = dict(step=1, operation="face", tick=41)
        marked = dict(clean, modified=True, setup="fixture", last_intervention=last)
        key = dict(step=1, cmd="key", status="delivered", viewport_down=True, press_tick=43)
        first = dict(step=1, cmd="key", tick=43)
        for i, (command, row, record, expected) in enumerate((
                ("setup face pitch=0", face, marked, "PASS"),
                ("setup face pitch=0", face, dict(clean, last_intervention=last), "INCONCLUSIVE"),
                ("setup face pitch=0", face, dict(marked, last_intervention=dict(last, tick=40)), "INCONCLUSIVE"),
                ("setup face pitch=0", face, dict(marked, last_intervention=dict(last, operation="place")), "INCONCLUSIVE"),
                ("setup face pitch=0", dict(face, skipped=True), marked, "INCONCLUSIVE"),
                ("setup face pitch=0", dict(face, skipped=True), clean, "PASS"),
                ("setup inspect", dict(face, operation="inspect"), clean, "PASS"),
                ("setup save home", dict(face, operation="save"), clean, "PASS"),
                ("key J", key, clean, "INCONCLUSIVE"),
                ("key J", dict(key, status="ok"), clean, "INCONCLUSIVE"),
                ("key J", dict(step=1, cmd="key", status="delivered"), clean, "INCONCLUSIVE"),
                ("key J", key, dict(clean, first_input=dict(first, tick=39)), "INCONCLUSIVE"),
                ("key J", key, dict(clean, first_input=dict(first, cmd="bind", step=2)), "INCONCLUSIVE"),
                ("key J", key, dict(clean, first_input=dict(first, cmd="mouse")), "INCONCLUSIVE"),
                ("key J", key, dict(clean, first_input=dict(first, step=2)), "INCONCLUSIVE"),
                ("key J", dict(key, skipped=True), dict(clean, first_input=first), "INCONCLUSIVE"),
                ("key J", key, dict(clean, first_input=first), "PASS"))):
            with self.subTest(i=i):
                self.receipt = self.case.with_name(f"marker{i}.json")
                self.extra = dict(record, rows=[row, dict(step=2, cmd="bind", fields=dict(x=1))])
                reply = self.execute([command, "bind start game.fact"], "--allow-setup",
                                     checks=[["start.x","==",1]])
                self.assertEqual(reply["verdict"], expected)
                self.assertEqual(reply["clean_pass"], expected == "PASS" and not record.get("modified"))

    def test_marked_failure_and_observation(self):
        self.extra = dict(inherited_modified=True, after_input=False, modified=True, setup="fixture")
        for verdict, checks in (("FAIL", [["start.x","==",0]]), ("OBSERVED", [])):
            self.receipt = self.case.with_name(verdict+".json")
            reply = self.execute(["bind start game.fact"], checks=checks)
            self.assertEqual((reply["verdict"], reply["clean_pass"]), (verdict, False))
            self.assertTrue(reply["inherited_modified"])

    def test_modified_on_reconnect(self):
        self.state.update(modified=True,setup="fixture")
        r=self.checked()
        self.assertEqual((r["verdict"], r["setup"], r["clean_pass"]), ("PASS","fixture",False))

    def test_failed_cleanup(self):
        self.extra.update(cleanup=False)
        self.assertEqual(self.checked()["verdict_reason"],"cleanup_failed")

    def test_incomplete_receipt(self):
        self.extra.update(rows=[])
        self.assertEqual(self.checked()["verdict_reason"],"incomplete_steps")

    def test_interrupted_run_never_passes_partial_checks(self):
        for reason in ("adapter_changed","target_changed","paused","disconnected","world_ended","cancelled"):
            with self.subTest(reason=reason):
                self.receipt=self.case.with_name(reason+".json")
                self.extra.update(status=reason)
                r=self.checked()
                self.assertEqual(r["checks"][0]["verdict"],"PASS")
                self.assertEqual((r["verdict"],r["verdict_reason"]),("INCONCLUSIVE",reason))

    def test_no_checks_only_observed(self):
        self.assertEqual(self.execute(["key J"])["verdict"],"OBSERVED")

    def test_diagnostics_failure(self):
        self.diag.update(script_error="AccessViolation",unscoped_error=True)
        r=self.checked()
        self.assertEqual((r["execution_status"],r["verdict"],r["status"]),("completed","FAIL","assertion_failed"))
        self.assertEqual(json.loads(self.receipt.read_text())["verdict_reason"],"script_error")

    def test_ensure_and_log_one_reason(self):
        self.diag.update(ensure=True,unscoped_error=True)
        r=self.checked()
        self.assertEqual((r["verdict"],r["verdict_reason"]),("INCONCLUSIVE","unscoped_error"))

    def test_allow_errors_go_with_the_plan(self):
        allow=[dict(category="LogMyGame",contains="Missing optional table")]
        self.execute(["key J"],allow_errors=allow)
        self.assertEqual(self.sent["allow_errors"],allow)
        self.receipt=self.case.with_name("none.json")
        self.execute(["key J"])
        self.assertNotIn("allow_errors",self.sent)

    def test_allow_errors_need_both_parts(self):
        entry=dict(category="LogMyGame",contains="Missing optional table")
        for allow in (entry, [entry]*9, [dict(contains=entry["contains"])], [dict(category="LogMyGame")],
                      [dict(entry,category="")], [dict(entry,contains="short")], [dict(entry,extra="x")],
                      [dict(entry,contains="x"*257)], [dict(entry,category=1)], ["LogMyGame"]):
            with self.subTest(allow=allow), self.assertRaises(ValueError):
                self.execute(["key J"],allow_errors=allow)
        self.assertNotIn("submit",self.calls)

    def test_plan_text_names_errors(self):
        lines=pw.diagnostic_lines(dict(script_error="NonFatalError",ensure=True,overflow=True,dropped=3,
            script={"class":"BP_Door_C","function":"Open","message":"Accessed None"},
            errors=[dict(category="LogMyGame",message="no table",count=2,first_s=.5,last_s=1,seen_before=True)]))
        self.assertEqual(lines,[
            'script_error=NonFatalError class=BP_Door_C function=Open message="Accessed None"',
            'error category=LogMyGame message="no table" count=2 first_s=0.5 seen_before=1',
            "ensure=1","overflow=1 dropped=3"])
        # Old receipts have no list.
        self.assertEqual(pw.diagnostic_lines(dict(script_error="",ensure=False,unscoped_error=True)),[])
        reply=dict(status="ok",evicted=0,dropped=0,errors=[dict(category="LogA",message="x",count=1,first_s=2)])
        self.assertEqual(pw.render_result(1,reply,pw.parse(["errors"])),
                         "status=ok evicted=0 dropped=0\ncategory=LogA message=x count=1 first_s=2")

    def test_first_failed_check(self):
        r=self.execute(["bind start game.fact"],checks=[["start.x",">",1],["start.x","==",2]])
        self.assertEqual((r["first_failure"],r["verdict"]),("start.x","FAIL"))
