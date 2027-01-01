# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Exercise the case compiler and wire client with a pinned, disposable Lab."""
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from cli import lab_setup, pw, receipts


class ManagedCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.case = self.root / "test.pw.json"
        self.setup = self.root / "setup.json"
        self.out = self.root / "result.json"
        self.words = ["case", str(self.case), "--lab-setup", str(self.setup), "--output", str(self.out),
                      "--json", "--allow-setup"]
        self.doc = dict(version=1, steps=[{"other": "key Q"}, "key W --ticks 3", "bind seen game.fact"],
                        checks=[["seen.count", "==", 3]])
        self.case.write_text(json.dumps(self.doc))
        self.data = dict(lab_setup=1, project="Game", map="Test", before=[["game.fact", "count", 2]],
                         ready=[["game.fact", "count", 3]], after=[["game.fact", "count", 2]],
                         create=[dict(type="game.actor", args=dict(secret="private-canary"))])
        self.setup.write_text(json.dumps(self.data))
        self.state = dict(status="ok", project="Game", map="UEDPIE_0_Test", drive=True, target="t", world="w",
                          adapter_revision=5, lab_types={"revision": 8, "game.actor": "secret:string"},
                          capabilities=dict(lab=True, prepare=True, scenario=True, batch=True))
        self.detail = dict(status="ok", adapter_revision=5, adapters=[
            dict(name="game.fact", status="ok", kind="fact", query=True, args="", fields="count:number")])
        self.rows = [dict(cmd="setup", step=1, operation="prepare", status="ok", world="w", tick=2, modified=True),
                     dict(cmd="key", step=2, status="delivered", world="w", key="W", tick=6,
                          press_tick=3, release_tick=6, viewport_down=True, viewport_up=True),
                     dict(cmd="adapter", step=3, status="ok", name="game.fact", fields=dict(count=3), world="w", tick=7)]
        self.result = dict(status="completed", world="w", lab_managed=True, inherited_modified=False,
                           modified=True, setup="fixture", cleanup=True, after_input=True,
                           first_input=dict(cmd="key", step=2, tick=3), last_intervention=dict(operation="dispose", tick=7),
                           lab_objects=[dict(ordinal=1, allocated=True, init_started=True, release_called=True,
                                             released=True, gone=True)], lab_start_tick=1, lab_input_check_tick=3,
                           lab_observation_tick=8, lab_cleanup_tick=8, rows=self.rows,
                           diagnostics=dict(script_error="", ensure=False, unscoped_error=False))
        self.submits = []

    def call(self, op, **kw):
        if op == "describe":
            return self.state
        self.assertEqual(kw["expected_world"], "w")
        if op == "adapters":
            return self.detail
        if op == "submit":
            self.submits.append(kw)
            self.result["id"] = self.rows[1]["id"] = kw["id"]
            return dict(status="running")
        self.assertEqual(op, "collect")
        self.assertEqual(kw["id"], self.submits[-1]["id"])
        return self.rows[kw["row"]] if "row" in kw else self.result.copy()

    def check_run(self, verdict, call=None):
        report = pw.execute(call or self.call, pw.parse(self.words))
        saved = receipts.load(self.out)
        self.out.unlink()
        for result in (report, saved, receipts.summary(saved)):
            self.assertEqual(result["verdict"], verdict, result)
            self.assertNotIn("private-canary", json.dumps(result))
            self.assertFalse(result["clean_pass"])
            for field in ("lab_objects", "lab_failure_phase", "lab_cleanup_error"):
                self.assertEqual(result.get(field), saved.get(field))
        return saved

    def test_managed_input_duration(self):
        self.state["capabilities"]["inputs"] = True
        self.doc["steps"][1] = "inputs --ticks 5 --button W@2+3"
        self.case.write_text(json.dumps(self.doc))
        self.rows[1].update(cmd="inputs", cleanup=True, scheduled_tick=1,
                            controls=[dict(key="W", sent=1, observed=1, release_attempts=1, releases_observed=1)])
        self.result["first_input"]["cmd"] = "inputs"
        self.check_run("PASS")
        self.rows[1]["release_tick"] = self.rows[1]["press_tick"]
        self.check_run("INCONCLUSIVE")

    def test_submit_once_paged_and_failed_assertion(self):
        del self.result["rows"]
        self.result.update(row_count=3)
        self.check_run("PASS")
        sent, = self.submits
        self.assertEqual((sent["adapter_revision"], sent["target"]), (5, "t"))
        setup, key, fact = sent["steps"]
        self.assertEqual(setup, dict(cmd="setup", operation="prepare", args=dict(self.data, revision=8)))
        self.assertEqual(fact["bind"], "seen")
        self.rows[2]["fields"]["count"] = 9
        self.assertEqual(self.check_run("FAIL")["first_failure"], "seen.count")
        self.result.update(status="plan_timeout", cleanup=False, step=3, lab_failure_phase="body",
                           lab_cleanup_error="release_failed")
        result = self.check_run("INCONCLUSIVE")
        self.assertEqual((result["case_step"], result["execution_status"], result["checks"][0]["verdict"]),
                         (3, "plan_timeout", "FAIL"))

    def test_missing_and_contradictory_evidence(self):
        for obj, key, value in (
                (self.result, "lab_failure_phase", "after"), (self.result, "lab_cleanup_error", "cleanup_timeout"),
                (self.result, "lab_cleanup_tick", 7), (self.result, "lab_input_check_tick", True),
                (self.result, "lab_objects", []), (self.result["lab_objects"][0], "gone", False),
                (self.result, "after_input", False), (self.result, "lab_managed", None),
                (self.rows[1], "key", "T"), (self.rows[1], "release_tick", None),
                (self.rows[1], "world", "other"), (self.rows[1], "viewport_up", False),
                (self.rows[2], "tick", 4), (self.rows[2], "name", "impostor"),
                (self.rows[2], "fields", dict(count="3")), (self.result, "rows", [None]),
                (self.result, "rows", []), (self.result, "world", "other")):
            with self.subTest(key=key, value=value), patch.dict(obj, {key: value}):
                self.check_run("INCONCLUSIVE")

    def test_guard_only_has_no_disposal_and_preserves_history(self):
        self.data.update(create=[])
        del self.data["after"]
        self.setup.write_text(json.dumps(self.data))
        self.result.update(lab_objects=[], after_input=False, inherited_modified=True)
        for name in ("last_intervention", "lab_observation_tick", "lab_cleanup_tick"):
            del self.result[name]
        self.check_run("PASS")
        self.result.update(last_intervention=dict(operation="dispose", tick=7))
        self.check_run("INCONCLUSIVE")

    def test_malformed_or_missing_page_preserves_run(self):
        del self.result["rows"]
        self.result["row_count"] = 3
        for bad in (None, dict(step=3), dict(status="unknown_run")):
            def broken(op, **fields):
                return bad if fields.get("row") == 1 else self.call(op, **fields)

            report = self.check_run("INCONCLUSIVE", broken)
            self.assertEqual(report["id"], self.submits[-1]["id"])
            self.assertFalse(report["retry_safe"])

    def test_invalid_before_contact(self):
        call = Mock()
        for steps in (["key Escape"], ["key W --seconds .2"], ["setup set pawn:HP 1"],
                      ["adapter read game.fact x=1"], ["bind seen pawn:HP"], ["wait .1"] * 48):
            self.case.write_text(json.dumps(dict(self.doc, steps=steps)))
            with self.assertRaises((ValueError, pw.WireError)):
                pw.execute(call, pw.parse(self.words))
        self.case.write_text(json.dumps(self.doc))
        for words in (self.words[:-1], self.words + ["--frames"], self.words + ["--validate"]):
            with self.assertRaises(ValueError):
                pw.execute(call, pw.parse(words))
        self.case.write_text('{"version":2}')
        with self.assertRaises(ValueError):
            pw.execute(call, pw.parse(self.words))
        call.assert_not_called()

    def test_strict_file(self):
        bad = [dict(lab_setup=True), dict(project="../Game"), dict(create=[]), dict(before=[]),
               dict(ready=self.data["ready"] * 2), dict(create=self.data["create"] * 9)]
        bad.extend(dict(ready=[["game.fact", "x", n]]) for n in (1.5, 2**53, None, float("nan")))
        for text in [json.dumps(self.data | change) for change in bad] + [
                '{"x":0,"x":1}', " " * 16385, json.dumps(self.data).replace('"args":', '"args":{},"args":')]:
            self.setup.write_text(text)
            with self.assertRaises(ValueError):
                lab_setup.load(self.setup)

    def test_preflight_pins_and_no_retry(self):
        for field, value in (("target", None), ("world", ""), ("lab_types", {})):
            with patch.dict(self.state, {field: value}), self.assertRaises(ValueError):
                pw.execute(self.call, pw.parse(self.words))
        with patch.dict(self.detail, adapter_revision=6), self.assertRaises(ValueError):
            pw.execute(self.call, pw.parse(self.words))
        with patch.dict(self.state["capabilities"], prepare=False):
            self.assertEqual(pw.execute(self.call, pw.parse(self.words))["status"], "requirements_missing")
        args = pw.parse(self.words + ["--target", "old"])
        self.assertEqual(pw.execute(self.call, args)["status"], "stale_target")
        with patch.dict(self.state, multiplayer_pie=True):
            self.assertEqual(pw.execute(self.call, pw.parse(self.words))["status"], "single_player_only")
        self.assertFalse(self.submits)
        for error in (dict(status="invalid_probe"), dict(status="id_conflict"), pw.WireError("disconnected"),
                      pw.WireError("request_too_large")):
            call = Mock(side_effect=[self.state, self.detail, error])
            saved = self.check_run("INCONCLUSIVE", call)
            self.assertEqual(call.call_count, 3)
            if str(error) == "request_too_large":
                self.assertEqual(saved["delivery"], "not_sent")

    def test_main_reconnects_to_collect_only(self):
        def request(pipe, ticket, op, **fields):
            self.assertEqual(ticket, "ticket")
            result = self.call(op, **fields)
            if op == "submit":
                self.setup.write_text("{}")
                raise pw.WireError("disconnected")
            return result

        with (patch.object(sys, "argv", ["pw", *self.words]), patch.object(sys, "stdout", new_callable=io.StringIO),
              patch.object(pw, "select", return_value=(1, "named", "ticket")) as select,
              patch.object(pw, "active_counters", return_value=[]), patch.object(pw, "connect") as connect,
              patch.object(pw, "request", side_effect=request), patch.object(pw, "adapter_note", return_value=None)):
            code = pw.main()
        self.assertEqual(code, 0)
        select.assert_called_once()
        self.assertEqual([c.args for c in connect.call_args_list], [("named",), ("named",)])
        self.assertEqual(len(self.submits), 1)
        self.assertEqual(receipts.load(self.out)["verdict"], "PASS")
