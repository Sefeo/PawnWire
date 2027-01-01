# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
from copy import deepcopy
import json
from pathlib import Path
import re
import tempfile
import unittest

from cli import guarded, lab_setup, pw, scenarios

ROOT = Path(__file__).resolve().parents[1]


def case():
    return dict(version=1, project="WireTest", map="Level", requires=["start_guard"],
                start=dict(package="/Game/Level", facts=[["shop.use", "uses", 0]],
                           contracts={"shop.use": dict(fields="uses:number", version=1)}),
                steps=["guard start", "wait 0.1", "key F --ticks 3", "bind actual shop.use"],
                checks=[["actual.uses", "==", 1]])


class Guard(unittest.TestCase):
    def setUp(self):
        args = pw.parse(["case", "use.pw.json"])
        _, compiled, _, _ = scenarios.compile_case(case(), args, pw.parse, pw._compile_plan)
        self.commands = compiled.commands
        self.commands[-1].fact_fields = {"uses":"number"}
        rows = [dict(cmd=s.cmd, step=i, status=status, id="id", world="w", tick=tick)
                for i, (s, status, tick) in enumerate(zip(self.commands, ("ok", "completed", "delivered", "ok"),
                                                         (1, 4, 9, 10)), 1)]
        rows[0].update(source="guard", quality="observed")
        rows[2].update(press_tick=6, release_tick=9, viewport_down=True, viewport_up=True, key="F")
        rows[3].update(name="shop.use", bind="actual", fields=dict(uses=1))
        self.receipt = dict(id="id", world="w", status="completed", rows=rows, cleanup=True, start_guard=True,
                            inherited_modified=False, after_input=False, guard_input_tick=6,
                            first_input=dict(cmd="key", step=3, tick=6))

    def gap(self, receipt):
        return lab_setup.evidence_gap(receipt, {"world":"w"}, self.commands, "id")

    def test_schedule_evidence(self):
        step = pw.parse("inputs --ticks 6 --button F@1+1 --button F@4+1 --axis Gamepad_LeftX=.5@1+2 "
                        "--axis Gamepad_LeftX=-.5@3+2".split())
        self.commands[2] = step
        self.receipt["first_input"]["cmd"] = "inputs"
        row = self.receipt["rows"][2]
        row.update(cmd="inputs", tick=10, release_tick=10, cleanup=True)
        button = dict(key="F", sent=2, observed=2, release_attempts=2, releases_observed=2)
        axis = dict(key="Gamepad_LeftX", sent=4, observed=4, release_attempts=1, releases_observed=1)
        row["controls"] = [axis, button]
        self.assertIsNone(self.gap(self.receipt))
        for evidence in ([axis,dict(button, sent=1, observed=1, release_attempts=1, releases_observed=1)],
                         [axis,dict(key="F",sent=2,observed=2)], [axis,button,button],
                         [dict(axis,release_attempts=0,releases_observed=0),button],
                         [dict(axis,release_attempts=True,releases_observed=True),button],
                         [dict(axis,sent=3,observed=3),button], [axis]):
            row["controls"] = evidence
            self.assertEqual(self.gap(self.receipt),"missing_guard_evidence",evidence)

    def test_inline_and_paged(self):
        for paged in (False, True):
            def call(op, **kwargs):
                self.assertEqual(kwargs["expected_world"], "w")
                if op == "submit":
                    return dict(status="running", id="id")
                if "row" in kwargs:
                    return self.receipt["rows"][kwargs["row"]]
                value = deepcopy(self.receipt)
                if paged:
                    value["row_count"] = len(value.pop("rows"))
                return value
            receipt = pw.managed_receipt(call, dict(expected_world="w", id="id"))
            self.assertIsNone(self.gap(receipt))
            for i in range(4):
                for field in ("step", "world", "tick", "id", "cmd", "status"):
                    bad = deepcopy(receipt)
                    bad["rows"][i].pop(field)
                    self.assertTrue(self.gap(bad))
            for i, changes in [(3, dict(bind="other")), (3, dict(fields=dict(uses=True))),
                               (2, dict(release_tick=8)), (2, dict(viewport_up=1)), (1, dict(tick=7))]:
                bad = deepcopy(receipt)
                bad["rows"][i].update(changes)
                self.assertTrue(self.gap(bad))
            for changes in [dict(guard_input_tick=5), dict(after_input=0), dict(modified=True),
                            dict(history_unknown=True), dict(cleanup=False), dict(start_guard=1)]:
                self.assertTrue(self.gap(dict(receipt, **changes)))

    def test_the_plugin_accepts_every_key_of_a_guarded_request(self):
        doc = case()
        doc.update(timeout=20, recorded_fps=30,
                   allow_errors=[dict(category="LogGame", contains="missing optional table")])
        doc["steps"][2:2] = ["inputs --ticks 6 --button W"]
        state = dict(status="ok", project="WireTest", map="UEDPIE_0_Level", target="p", world="w", drive=True,
                     capabilities=dict(batch=True, scenario=True, experiments=True, start_guard=True, inputs=True),
                     fixtures=dict(revision=2), adapter_revision=1)
        sent = {}

        def call(op, **kwargs):
            if op == "describe":
                return state
            if op == "adapters":
                return dict(status="ok", adapter_revision=1, adapters=[dict(name="shop.use", version=1, kind="fact",
                            status="ok", args="", query=True, fields="uses:number")])
            self.assertEqual(op, "submit")
            sent.update(kwargs)
            return dict(status="denied")

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"use.pw.json"
            path.write_text(json.dumps(doc))
            pw.execute(call, pw.parse(["case", str(path), "--output", str(path.with_name("run.json")), "--profile"]))
        self.assertLessEqual({"allow_errors", "sent_s", "expected_world"}, set(sent))
        source = (ROOT/"PawnWire/Source/PawnWireBridge/Private/WireLab.cpp").read_text(encoding="utf-8")
        block = re.search(r"bool FLabRun::Program\(.*?Keys\(Q,\{(.*?)\}\)", source, re.S)[1]
        self.assertLessEqual(set(sent), set(re.findall(r'TEXT\("(\w+)"\)', block)))

    def test_bad_identity_no_repeat(self):
        for status in ("denied", "running"):
            calls = []
            def call(op, **kw):
                calls.append(op)
                return dict(status=status, id="changed")
            result = pw.managed_receipt(call, dict(expected_world="w", id="id"))
            self.assertEqual(result["status"], "receipt_unavailable")
            self.assertEqual(calls, ["submit"])

    def test_invalid_case(self):
        for cmd in ("setup hold", "guard start", "key F --ticks 0", "key Escape --ticks 3",
                    "key F --ticks 3; wait 1", "key F --ticks 301", "bind actual shop.use"):
            doc = case()
            doc["steps"][2] = cmd
            with self.assertRaises(ValueError):
                guarded.validate(doc)
        for value in (True, .5, 2**53, "$actual.uses", None):
            doc = case()
            doc["start"]["facts"][0][2] = value
            with self.assertRaises(ValueError):
                guarded.validate(doc)
