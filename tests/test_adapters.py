# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from cli import pw, clips, scenarios
from tests.host import single_submission


PARTS = dict(name="demo.part", kind="fact", status="ok", args="id:string", fields="id:string,health:number,open:bool")
SLOTS = dict(name="demo.slot", kind="fact", status="ok", args="slot:number,open:bool", fields="slot:number")
HITS = dict(name="demo.hit", kind="event", status="ok", args="", fields="target:string,amount:number,open:bool")
KINDS = dict(string=str, number=(int, float), bool=bool)


class Host:
    """Answers as the plugin does: each type must match exactly, and a plan is checked whole before it runs."""
    def __init__(self, peers=False, runs=True):
        self.peers, self.runs, self.ops, self.sent = peers, runs, [], []

    def matches(self, declared, values, partial=False):
        types = dict(part.split(":") for part in declared.split(",") if part)
        return (partial or len(values) == len(types)) and all(
            name in types and isinstance(v, KINDS[types[name]]) and (types[name] == "bool" or type(v) is not bool)
            for name, v in values.items())

    def refusal(self, step):
        row = {r["name"]: r for r in (PARTS, SLOTS, HITS)}[step["name"]]
        if step["mode"] == "wait":
            return None if self.matches(row["fields"], step["args"], True) else "invalid_wait"
        if not self.matches(row["args"], step["args"]):
            return "probe_unavailable" if self.peers else "invalid_probe"
        return None if self.matches(row["fields"], step.get("expect", {}), True) else "invalid_predicate"

    def __call__(self, op, **sent):
        self.ops.append(op)
        if op == "describe":
            return dict(status="ok", target="t", adapter_revision=1, actions=[], capabilities=dict(scenario=True, batch=True))
        if op == "adapters":
            return dict(status="ok", adapters=[PARTS, SLOTS, HITS])
        self.sent.append(json.loads(json.dumps(sent)))    # As the pipe carries it.
        if op == "adapter":
            return dict(status=self.refusal(sent) or "ok")
        why = next(filter(None, (self.refusal(step) for step in sent["steps"] if "mode" in step)), None)
        if why and self.runs:
            return dict(status=why)
        return dict(status=why or "completed", rows=[dict(step=1, cmd="key", status="delivered")])


class TypedValues(unittest.TestCase):
    """The id of an object is a string, also when it reads like a number, a bool or null."""
    IDS = ("42", "007", "1e5", "true", "null", "76561198000000001", "crate-1")

    def test_a_read_sends_an_id_as_it_was_typed(self):
        for text in self.IDS:
            for peers in (False, True):
                host = Host(peers)
                words = ["adapter", "read", "demo.part", "id=" + text, *(["--peer", "@s"] if peers else [])]
                self.assertEqual(pw.execute(host, pw.parse(words))["status"], "ok", words)
                self.assertEqual(host.sent[-1]["args"], {"id": text})
                self.assertEqual(host.sent[-1].get("peer"), "@s" if peers else None)
        self.assertEqual(host.ops, ["adapter"])    # crate-1 was right at once, so no second question.

    def test_a_number_and_a_bool_stay_what_they_are(self):
        host = Host()
        self.assertEqual(pw.execute(host, pw.parse(["adapter", "read", "demo.slot", "slot=42", "open=true"]))["status"], "ok")
        self.assertEqual((host.ops, host.sent[0]["args"]), (["adapter"], {"slot": 42, "open": True}))
        # A wrong value stays refused, and is not sent again unchanged.
        for fields in (["slot=42", "open=1"], ["slot=null", "open=true"]):
            host = Host()
            self.assertEqual(pw.execute(host, pw.parse(["adapter", "read", "demo.slot", *fields]))["status"], "invalid_probe")
            self.assertEqual(host.ops.count("adapter"), 1)

    def test_a_plan_sends_ids_as_typed_and_its_input_once(self):
        for text in self.IDS:
            host = Host()
            args = pw.parse(["plan", f"adapter read demo.part id={text}; adapter read demo.slot slot=42 open=true; "
                             f"bind before demo.part id={text}; sample demo.part id={text}; finish_series; key E; "
                             f"adapter wait demo.hit target={text} amount=5 open=true; expect demo.part id={text} health=7 open=true"])
            # `expect` reads a fact without arguments, so it gets one here.
            with patch.dict(PARTS, args="id:string"), patch.object(Host, "refusal", self.lenient_expect(Host.refusal)):
                self.assertEqual(pw.execute(host, args)["status"], "completed", text)
            read, slot, bound, sample, _, key, wait, expected = host.sent[-1]["steps"]
            for step in (read, bound, sample):
                self.assertEqual(step["args"], {"id": text})
            self.assertEqual(slot["args"], {"slot": 42, "open": True})
            self.assertEqual(wait["args"], {"target": text, "amount": 5, "open": True})
            self.assertEqual(expected["expect"], {"id": text, "health": 7, "open": True})
            tries = [sent["id"] for sent in host.sent]
            self.assertEqual((len(tries), len(set(tries))), ((1, 1) if text in ("007", "null", "crate-1") else (2, 2)))
            self.assertEqual(args.batch_id, tries[-1])

    @staticmethod
    def lenient_expect(refusal):
        def check(self, step):
            return refusal(self, dict(step, args={"id": ""}) if "expect" in step else step)
        return check

    def test_a_plan_that_has_run_is_never_sent_again(self):
        host = Host(runs=False)    # The refusal comes with a row, so a step has run.
        result = pw.execute(host, pw.parse(["plan", "key E; adapter read demo.part id=42"]))
        self.assertEqual((result["status"], host.ops.count("submit")), ("invalid_probe", 1))

    def test_a_case_binds_an_id_that_looks_like_a_number(self):
        with tempfile.TemporaryDirectory() as folder:
            case = Path(folder, "id.pw.json")
            case.write_text(json.dumps(dict(version=1, steps=["bind part demo.part id=42"])))
            host = Host()
            state = dict(host("describe"), project="Demo", map="Lab")
            pw.execute(lambda op, **sent: state if op == "describe" else host(op, **sent),
                       pw.parse(["case", str(case), "--output", str(Path(folder, "out.json"))]))
        self.assertEqual(host.sent[-1]["steps"][0]["args"], {"id": "42"})

    def test_a_setup_step_is_not_read_as_an_adapter(self):
        step = scenarios.step(["setup", "call", "demo.part", "id=42"], pw.adapter_step)
        call = Mock(return_value=dict(status="ok", adapters=[PARTS]))
        self.assertIsNone(pw.as_declared(call, [dict(cmd="setup", **step.scenario)]))


class Adapters(unittest.TestCase):
    def test_plan(self):
        state = dict(status="ok", target="t", adapter_revision=3,
                     actions=[dict(handle="h", name="IA_Jump")],
                     adapters=[dict(handle="h", name="demo.jump", status="ok")])
        script = "adapter read board.preview cell=2; do @demo.jump; adapter wait board.order"
        batch = single_submission(state, pw.parse(["plan", script]))
        self.assertEqual(batch["adapter_revision"], 3)
        read, action, wait = batch["steps"]
        self.assertEqual(read["args"], {"cell": 2})
        self.assertEqual(action["action"], "h")
        self.assertEqual(wait["mode"], "wait")
        call = Mock(return_value=state)
        with self.assertRaises(pw.WireError):
            pw.execute(call, pw.parse(["plan", script, "--client"]))
        call.assert_not_called()

    def test_arguments(self):
        for fields in ("x=false x=1", "x=NaN", "x=[]", "x"):
            with self.assertRaises(pw.WireError):
                pw.adapter_step(pw.parse(["adapter", "read", "demo.x", *fields.split()]))

    def test_coverage(self):
        clip = object.__new__(clips.Clip)
        clip.policy, clip.recovery = {}, None
        clip.info = dict(schema=1, mode="Full", id="a", counts={"adapters": 2}, drops=1, gaps={"adapters": 1})
        for excluded, expected in ((set(), "loss"), ({"adapters"}, "excluded")):
            clip.excluded = excluded
            row = clip.coverage()["rows"][-1]
            self.assertEqual(row["status"], expected)
            self.assertEqual(row["source"], "adapter")
            if excluded:
                self.assertNotIn("count", row)

    def test_descriptors(self):
        for path in ("PawnWire/PawnWire.uplugin", "tests/WireExample/WireExample.uplugin"):
            modules = json.loads(Path(path).read_text())["Modules"]
            self.assertTrue(modules, path)
            for module in modules:
                self.assertEqual(module["TargetAllowList"], ["Editor"])
                self.assertIn("Shipping", module["TargetConfigurationDenyList"])
