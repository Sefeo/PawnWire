# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
from copy import deepcopy
import unittest

from cli import guarded, lab_setup, pw, scenarios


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
