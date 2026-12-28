# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Path conditions and reads. No Unreal process required."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from cli import pw, scenarios as sc

HOST = dict(status="ok", project="Demo", map="UEDPIE_1_Lab", target="p",
            capabilities=dict(batch=True, scenario=True, state=True, timed_input=True), fixtures=dict(revision=1),
            actions=[dict(name="IA_Fire", handle="a1")])


class Paths(unittest.TestCase):
    def test_conditions(self):
        for expr, path, cmp, value in (
                ("t12:bOpen=true", "t12:bOpen", "=", "true"),
                ("gs:MatchState != InProgress", "gs:MatchState", "!=", "InProgress"),
                ("actor(BP_Dummy_C):Health<50", "actor(BP_Dummy_C):Health", "<", "50"),
                ('ps:Name="Big Bob"', "ps:Name", "=", "Big Bob"),
                ("pawn/Health:Current>=-1.5", "pawn/Health:Current", ">=", "-1.5"),
                ("t12#exists=false", "t12#exists", "=", "false"),
                ("pawn#attr:Health>0", "pawn#attr:Health", ">", "0"),
                ("ps#tag:State.Stunned=true", "ps#tag:State.Stunned", "=", "true")):
            with self.subTest(expr=expr):
                self.assertEqual(pw.condition(expr), dict(state=dict(path=path, cmp=cmp, value=value)))
        self.assertEqual(pw.condition("speed<5"), dict(field="speed", cmp="<", threshold=5))
        for expr in ("t12:bOpen", "t12:Health>low", "t12:bOpen=", ":bOpen=true", "bOpen=true"):
            with self.subTest(expr=expr), self.assertRaises(pw.WireError):
                pw.condition(expr)

    def test_steps(self):
        step = sc.step(["expect", "t12:bOpen=true", "within=2"], None)
        self.assertEqual((step.cmd, step.scenario), ("expect", dict(
            state=dict(path="t12:bOpen", cmp="=", value="true"), within=2)))
        self.assertEqual(sc.step(["bind", "start", "ps:Score"], None).scenario, dict(paths=["ps:Score"], bind="start"))
        self.assertEqual(sc.step(["sample", "ps:Score", "pawn#exists"], None).scenario,
                         dict(paths=["ps:Score", "pawn#exists"], sample=True))
        for words in (["expect", "t12:bOpen=true", "within=11"], ["expect", "t12:bOpen"],
                      ["bind", "a", "ps:Score", "more"], ["sample", *["ps:Score"] * 17]):
            with self.subTest(words=words), self.assertRaises(ValueError):
                sc.step(words, None)

    def test_state_and_inspect_requests(self):
        call = Mock(return_value=dict(status="ok", values=[]))
        pw.execute(call, pw.parse(["state", "ps:Score", "gs:MatchState"]))
        call.assert_called_with("read", query="state", paths=["ps:Score", "gs:MatchState"])
        for subject in ("pawn", "gs", "actor(Door_1)", "t12ab/Hinge", "pawn/Health"):
            pw.execute(call, pw.parse(["inspect", subject]))
            call.assert_called_with("read", query="inspect", subject=subject)
        pw.execute(call, pw.parse(["inspect", "t12ab", "--match", "health"]))
        call.assert_called_with("read", query="inspect", subject="t12ab", match="health")
        with self.assertRaises(pw.WireError):
            pw.execute(call, pw.parse(["state", *["ps:Score"] * 17]))

    def test_render(self):
        args = pw.parse(["state", "ps:Score", "ps:Scor"])
        text = pw.render_result(1, dict(status="no_property", values=[
            dict(path="ps:Score", value=3), dict(path="ps:Scor", unavailable="no_property", similar=["Score"])]), args)
        self.assertEqual(text.splitlines()[:2], ["no_property", "ps:Score = 3"])
        self.assertIn("similar", text)
        args = pw.parse(["inspect", "pawn", "--match", "health"])
        text = pw.render_result(1, dict(status="ok", subject="pawn", rows=[
            dict(path="pawn:Health", type="float", value=50)], references=[{"path": "pawn:Weapon", "class": "Gun"}]), args)
        self.assertEqual(text.splitlines()[1:], ["pawn:Health = 50", "pawn:Weapon -> Gun"])

    def test_near_search_requests(self):
        call = Mock(return_value=dict(status="ok", actors=[]))
        pw.execute(call, pw.parse(["inspect", "near", "--match", "ammo"]))
        call.assert_called_with("read", query="inspect", subject="near", match="ammo")
        pw.execute(call, pw.parse(["inspect", "near", "--match", "HP", "--cm", "300", "--class", "Weapon", "--all"]))
        call.assert_called_with("read", query="inspect", subject="near", match="HP", cm=300.0,
                                **{"class": "Weapon", "all": True})
        pw.execute(call, pw.parse(["inspect", "t12ab", "--match", "HP", "--all"]))
        call.assert_called_with("read", query="inspect", subject="t12ab", match="HP", all=True)
        call.reset_mock()
        for argv in (["near"], ["near", "--match", ""], ["near", "--match", "a", "--report", "x"],
                     ["near", "--match", "a", "--cm", "0"], ["near", "--match", "a", "--cm", "nan"],
                     ["near", "--match", "a", "--cm", "100001"], ["near", "--match", "a", "--class", "c" * 129],
                     ["pawn", "--match", "a", "--cm", "5"], ["t12ab", "--class", "Gun"], ["pawn", "--all"]):
            with self.subTest(argv=argv), self.assertRaises(pw.WireError):
                pw.execute(call, pw.parse(["inspect", *argv]))
        call.assert_not_called()
        old = Mock(return_value=dict(status="unknown_subject"))
        with self.assertRaisesRegex(pw.WireError, "updated host"):
            pw.execute(old, pw.parse(["inspect", "near", "--match", "ammo"]))

    def test_near_search_text(self):
        args = pw.parse(["inspect", "near", "--match", "ammo"])
        crate = dict(handle="t0000000a-7", name="SupplyCrate", cm=361, rows=[
            dict(path="t0000000a-7:AmmoCount", type="int", value=24),
            dict(path="t0000000a-7/Magazine:AmmoInClip", type="int", value=7)],
            references=[dict(path="t0000000a-7:AmmoSource", **{"class": "Gun"})], left_out=3)
        crate["class"] = "PawnWireCrateProbe"
        enemy = dict(handle="t0000000b-8", name="BP_Enemy_C_0", cm=40, rows=[
            dict(path="t0000000b-8:Ammo Label", type="string", value='9 "mm"\n')])
        enemy["class"] = "BP_Enemy_C"
        own = dict(handle="pawn", name="BP_Me_C_0", rows=[dict(path="pawn#attr:Ammo", type="float", value=2.5)])
        own["class"] = "BP_Me_C"
        result = dict(status="ok", subject="near", searched=9, in_range=9, truncated=False, search_ms=1.2,
                      actors=[own, enemy, crate])
        self.assertEqual(pw.render_result(1, result, args).splitlines(), [
            "status=ok subject=near searched=9 in_range=9",
            "pawn BP_Me_C: #attr:Ammo=2.5",
            r't0000000b-8 BP_Enemy_C_0 cm=40: :Ammo Label="9 \"mm\"\n"',
            "t0000000a-7 SupplyCrate PawnWireCrateProbe cm=361: :AmmoCount=24; /Magazine:AmmoInClip=7; "
            ":AmmoSource->Gun; +3 more"])
        # Nothing found must still say how far it looked, and whether that was everything.
        empty = dict(status="ok", subject="near", searched=0, in_range=4, truncated=True, actors=[],
                     other_matches=0, more_actors=2, partly_searched="Big House", origin="camera")
        self.assertEqual(pw.render_result(1, empty, args),
                         "status=ok subject=near searched=0 in_range=4 more_actors=2 partly_searched=\"Big House\" truncated=1 origin=camera")
        self.assertEqual(json.loads(pw.render_result(1, result, pw.parse(
            ["inspect", "near", "--match", "ammo", "--json"]))), dict(result, pid=1))

    def test_old_host_is_refused(self):
        host = dict(HOST, capabilities=dict(HOST["capabilities"], state=False))
        for argv in (["until", "ps:Score>1"], ["plan", "expect ps:Score=1", "--no-save"]):
            call = Mock(return_value=host)
            with self.subTest(argv=argv), self.assertRaises(pw.WireError):
                pw.execute(call, pw.parse(argv))
            call.assert_called_once_with("describe")

    def test_multiplayer_is_named(self):
        host = dict(HOST, multiplayer_pie=True, ready=True, capabilities=dict(batch=True))
        for argv in (["until", "ps:Score>1"], ["plan", "expect ps:Score=1", "--no-save"]):
            with self.subTest(argv=argv), self.assertRaisesRegex(pw.WireError, "single_player_only"):
                pw.execute(Mock(return_value=host), pw.parse(argv))


class Cases(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def run_case(self, name, steps, rows, status="completed", **doc):
        case = self.folder / f"{name}.pw.json"
        case.write_text(json.dumps(dict(version=1, steps=steps, **doc)))
        diagnostics = dict(script_error="", ensure=False, unscoped_error=False, warning=False)

        def call(op, **kw):
            if op == "describe":
                return HOST
            if op == "submit":
                self.sent = kw
                return dict(status="running")
            return dict(status=status, rows=[dict(step=i + 1, **row) for i, row in enumerate(rows)],
                        cleanup=True, diagnostics=diagnostics)
        return pw.execute(call, pw.parse(["case", str(case), "--output", str(self.folder / f"{name}.json")]))

    def test_expect_decides_and_bind_keeps_a_value(self):
        steps = ["bind start ps:Score", "do IA_Fire --until actor(Dummy):Health<50", "expect ps:Score>0 within=1"]
        rows = [dict(cmd="bind", status="ok", value=0), dict(cmd="do", status="matched"),
                dict(cmd="expect", status="ok", check="ps:Score>0", value=1)]
        result = self.run_case("pass", steps, rows)
        self.assertEqual(result["verdict"], "PASS")
        self.assertEqual(self.sent["steps"][1]["state"], dict(path="actor(Dummy):Health", cmp="<", value="50"))
        rows.append(dict(cmd="bind", status="ok", value=2))
        steps.append("bind end ps:Score")
        result = self.run_case("checks", steps, rows, checks=[["end", ">", "$start"]])
        self.assertEqual((result["verdict"], result["checks"][0]["actual"]), ("PASS", 2))

    def test_never_met_fails_and_unreadable_is_inconclusive(self):
        steps = ["expect ps:Score>0 within=1"]
        for status, verdict in (("condition_failed", "FAIL"), ("state_unavailable", "INCONCLUSIVE")):
            row = dict(cmd="expect", status=status, check="ps:Score>0", value=0)
            result = self.run_case(status, steps, [row], status=status)
            self.assertEqual(result["verdict"], verdict)


if __name__ == "__main__":
    unittest.main()
