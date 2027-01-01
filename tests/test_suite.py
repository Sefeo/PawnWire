# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
import json
import os
from contextlib import nullcontext
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET

from cli import pw, suite
from tests.test_guarded import case


class Suite(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.folder, self.output = root/"cases", root/"out"
        self.folder.mkdir()
        project = root/"WireTest.uproject"
        project.write_text("{}")
        self.args = pw.parse(["suite", str(self.folder), "--project", str(project),
                              "--map", "/Game/Level", "--output", str(self.output)])
        self.path = self.folder/"test.pw.json"
        self.save(case())

    def save(self, doc):
        self.path.write_text(json.dumps(doc))

    @patch.object(suite.time, "sleep")
    def test_startup_stall_resets_idle_checks(self, sleep):
        editor = Mock()
        idle = dict(status="ok", idle=True, package=self.args.map, project_file=str(self.args.project))
        editor.once.side_effect = [idle, None, idle, idle, idle]
        suite.await_idle(editor, self.args, float("inf"))
        self.assertEqual([c.args for c in editor.once.call_args_list], [("suite_status",)] * 5)
        editor.once.side_effect = [idle, idle, dict(idle, package="/Game/Other")]
        with self.assertRaisesRegex(suite.Refusal, "unexpected_editor"):
            suite.await_idle(editor, self.args, float("inf"))
        with self.assertRaisesRegex(suite.Refusal, "startup_failed"):
            suite.await_idle(editor, self.args, 0)

    @unittest.skipUnless(os.name == "nt", "Windows editor launch")
    def test_total_timeout_stops_play_and_closes_editor(self):
        self.assertEqual((self.args.startup_timeout, self.args.total_timeout), (180, 1800))
        args = pw.parse(["suite", str(self.folder), "--project", str(self.args.project), "--map", self.args.map,
                         "--output", str(self.output), "--startup-timeout", "90", "--total-timeout", "5"])
        self.output.mkdir()
        rows = []
        cases = suite.discover(pw, args, rows)
        plugin = args.project.parent / suite.installer.PLUGIN
        plugin.mkdir(parents=True)
        manifest = args.project.parent / "PawnWire/Sessions/42.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps(dict(plugin=str(plugin))))
        clock = Mock(return_value=100)
        wait = Mock(side_effect=[None, 0])
        editor = Mock()
        editor.read.side_effect = [dict(play_package=args.map, idle=False),
                                   dict(project="WireTest", drive=True, world="w", target="t"),
                                   dict(idle=False), dict(idle=True), dict(idle=True)]

        def response(pipe, ticket, op, **kwargs):
            if op == "play":
                return dict(mine=True)
            if op == "submit":
                return dict(status="running", id="batch")
            if op == "collect":
                clock.return_value = 105
                return dict(status="running", id="batch")
            self.assertEqual(op, "suite_close")
            manifest.unlink()
            return dict(status="closing")

        def execute(request, case):
            case.batch_id = "batch"
            return pw.managed_receipt(request, dict(id="batch", expected_world=case.world))

        with (patch.dict(os.environ, LOCALAPPDATA=str(args.project.parent)),
              patch.object(suite.owned, "child", return_value=nullcontext((42, wait))),
              patch.object(suite.time, "monotonic", clock),
              patch.object(pw, "select", return_value=(None, "pipe", "ticket")),
              patch.object(suite.play, "Editor", return_value=editor),
              patch.object(suite, "await_idle") as idle,
              patch.object(suite.play, "_start", return_value={"status":"ok"}),
              patch.object(suite.play, "_stop", return_value={"status":"ok"}) as stop,
              patch.object(suite, "interrupt_batch") as interrupt,
              patch.object(pw, "execute", execute), patch.object(pw, "request", response),
              self.assertRaisesRegex(suite.Refusal, "suite_timeout")):
            suite.launch(pw, args, cases, "mock")
        idle.assert_called_once_with(editor, args, 105)
        stop.assert_called_once()
        interrupt.assert_called_once()
        self.assertTrue(args._exited and rows[0]["stopped"])
        self.assertEqual(rows[0]["reason"], "suite_timeout")
        self.assertFalse(manifest.exists())

    def test_frozen_variants(self):
        control = dict(version=1, variants={"second": {}, "first": {}},
                       steps=case()["steps"][1:], checks=case()["checks"])
        self.save(control)
        rows = []
        prepared = suite.discover(pw, self.args, rows)
        self.save({})
        self.assertEqual([c.variant for _, c in prepared], ["first", "second"])
        self.assertEqual(prepared[0][1]._prepared[0], control)
        self.assertIsNot(prepared[0][1]._prepared[2], prepared[1][1]._prepared[2])

    def test_invalid_before_launch(self):
        for doc in (dict(case(), version=2), dict(case(), map="Other"), dict(case(), steps=["shot"]),
                    dict(case(), checks=[]), dict(case(), variants={}), dict(case(), draft=True),
                    dict(version=1, steps=["bind x shop.use"], checks=[["x.uses", "==", 0]]),
                    dict(version=1, steps=["bind x shop.use", "key F --ticks 3"], checks=[["x.uses", "==", 0]])):
            self.save(doc)
            with self.subTest(doc=doc), self.assertRaises(suite.Refusal):
                suite.discover(pw, self.args, [])

    def test_draft_blocks_siblings(self):
        (self.folder/"bad.pwdraft.json").write_text("{}")
        with patch.object(suite, "launch") as launch:
            self.assertEqual(suite.main(self.args, pw), 2)
            launch.assert_not_called()
        report = json.loads((self.output/"suite.json").read_bytes())
        self.assertEqual([r["reason"] for r in report["cases"]], ["invalid_case", "blocked", "preflight_failed"])
        self.assertFalse((self.output/"complete").exists())

    def test_limit(self):
        for i in range(63):
            (self.folder/f"{i}.pw.json").write_bytes(self.path.read_bytes())
        self.assertEqual(len(suite.inventory(self.folder)), 64)
        (self.folder/"extra.pw.json").write_text("{}")
        with self.assertRaises(suite.Refusal):
            suite.inventory(self.folder)

    def test_wrong_start_is_safe_only_before_input(self):
        _, args = suite.discover(pw, self.args, [])[0]
        args.world, args.batch_id = "world", "id"
        row = dict(cmd="guard", status="wrong_start", step=1, source="guard", world="world", id="id")
        result = dict(start_guard=True, suite_case=True, modified=False, inherited_modified=False,
                      after_input=False, guard_phase="before", guard_index=1, rows=[row])
        self.assertTrue(suite.verified_refusal(result, args))
        for patch in (dict(guard_index=True), dict(guard_phase="unknown"), dict(first_input={}),
                      dict(rows=[dict(row, id="stale")]), dict(rows=[dict(row, press_tick=1)])):
            self.assertFalse(suite.verified_refusal(dict(result, **patch), args))

    def test_process_ambiguity(self):
        for line in (None, "UnrealEditor.exe", f'UnrealEditor.exe "{self.args.project}"'):
            with patch.object(suite.subprocess, "run") as run:
                run.return_value.stdout = json.dumps({"CommandLine": line})
                with self.assertRaises(suite.Refusal):
                    suite.check_owner(self.args.project)

    def test_output_collision(self):
        self.output.mkdir()
        sentinel = self.output/"complete"
        sentinel.write_bytes(b"old")
        with patch.object(suite, "launch") as launch:
            self.assertEqual(suite.main(self.args, pw), 2)
            launch.assert_not_called()
        self.assertEqual(sentinel.read_bytes(), b"old")

    def test_junit(self):
        for index, (failure, closed, expected) in enumerate([("", True, 1), ("stop_failed", False, 2),
                                                            ("interrupted", True, 130)]):
            root = self.output/str(index)
            root.mkdir(parents=True)
            rows = [dict(name="ok", outcome="pass"), dict(name="a&b", outcome="failure", reason="assertion_failed")]
            self.assertEqual(suite.publish(root, rows, failure, closed), expected)
            xml = ET.parse(root/"junit.xml").getroot()
            self.assertEqual(xml[1].get("name"), "a&b")
            self.assertEqual(xml.get("errors"), str(int(bool(failure))))
            self.assertEqual((root/"complete").exists(), closed and not failure)

    def test_nonpasses(self):
        row = dict(execution_status="completed", verdict="PASS", status="completed", clean_pass=True,
                   diagnostics=dict(ensure=False, unscoped_error=False, script_error=""),
                   cleanup=True, modified=False, suite_case=True, checks=[dict(verdict="PASS")])
        self.assertEqual(suite.verdict(row)[0], "pass")
        for change in (dict(verification=False, checks=[]), dict(cleanup=False), dict(evidence_gap="wrong_id"),
                       dict(history_unknown=True), dict(verdict="OBSERVED"), dict(modified=True),
                       dict(checks=[dict(verdict="FAIL")])):
            self.assertEqual(suite.verdict(dict(row, **change))[0], "error")
        failed = dict(row, status="assertion_failed", verdict="FAIL", checks=[dict(verdict="FAIL")],
                      verdict_reason="assertion_failed", clean_pass=False)
        self.assertEqual(suite.verdict(failed)[0], "failure")
        for diag in (None, {}, dict(row["diagnostics"], ensure=True), dict(row["diagnostics"], unscoped_error=True)):
            self.assertEqual(suite.verdict(dict(failed, diagnostics=diag))[0], "error")

    def test_expected_errors_reach_guarded_and_ordinary_plans(self):
        allow = [dict(category="LogGame", contains="missing optional table")]
        for doc in (case(), dict(version=1, steps=case()["steps"][1:], checks=case()["checks"])):
            self.save(dict(doc, allow_errors=allow))
            _, prepared = suite.discover(pw, self.args, [])[0]
            self.assertEqual(prepared._prepared[1].allow_errors, allow)
            for bad in [allow * 9, [dict(category="LogGame")], [dict(category="LogGame", contains="short")]]:
                self.save(dict(doc, allow_errors=bad))
                with self.assertRaises(suite.Refusal):
                    suite.discover(pw, self.args, [])
        diagnostic = dict(ensure=False, unscoped_error=False, script_error="")
        clean = dict(execution_status="completed", diagnostics=diagnostic, verdict="PASS", clean_pass=True,
                     status="completed", suite_case=True, modified=False, cleanup=True, checks=[dict(verdict="PASS")])
        self.assertEqual(suite.verdict(clean)[0], "pass")
        self.assertEqual(suite.verdict(dict(clean, diagnostics=dict(diagnostic, unscoped_error=True)))[0], "error")
        diagnostic = dict(diagnostic, script_error="unexpected")
        self.assertEqual(suite.verdict(dict(execution_status="completed", diagnostics=diagnostic,
            verdict="FAIL", verdict_reason="script_error", status="assertion_failed", suite_case=True,
            modified=False, cleanup=True, checks=[dict(verdict="PASS")])), ("failure", "script_error"))

    def test_inconclusive_continues_only_after_confirmed_stop(self):
        self.output.mkdir()
        for i in range(3):
            (self.folder/f"{i}.pw.json").write_text(json.dumps(case()))

        def execute(request, args):
            args.batch_id = args.world
            receipt = dict(id=args.world, world=args.world, execution_status="completed", status="completed",
                           verdict="PASS", clean_pass=True, checks=[dict(verdict="PASS")], cleanup=True,
                           suite_case=True, modified=False, diagnostics=dict(ensure=False, unscoped_error=False,
                                                                           script_error=""))
            if args.world == "w3":
                receipt["notice"] = "Recorded at 120 fps, replayed at 48. Movement may differ."
            if args.world == "w1":
                receipt.update(execution_status="plan_timeout", status="plan_timeout", cleanup=False)
            elif args.world == "w2":
                receipt.update(verdict="FAIL", verdict_reason="assertion_failed", status="assertion_failed",
                               checks=[dict(verdict="FAIL")])
            args.output.write_bytes(json.dumps(receipt).encode())
            args._suite_receipt = receipt
            return receipt

        for died in (False, True):
            rows = []
            cases = suite.discover(pw, self.args, rows)
            editor = Mock()
            editor.read.side_effect = [reply for i in range(4) for reply in (
                dict(play_package=self.args.map, idle=False),
                dict(project="WireTest", drive=True, world=f"w{i}", target=f"t{i}"), dict(idle=False),
                OSError("editor exited") if died and i == 1 else dict(idle=True))]
            with patch.object(suite.play, "_start", return_value={"status":"ok"}), \
                 patch.object(suite.play, "_stop", return_value={"status":"ok"}), patch.object(pw, "execute", execute):
                if died:
                    with self.assertRaises(OSError):
                        suite.execute_cases(editor, lambda *a, **kw: dict(mine=True), pw, self.args, cases)
                    self.assertEqual([row["reason"] for row in rows[2:]], ["blocked", "blocked"])
                else:
                    suite.execute_cases(editor, lambda *a, **kw: dict(mine=True), pw, self.args, cases)
                    self.assertEqual([row["outcome"] for row in rows], ["pass", "error", "failure", "pass"])
                    self.assertEqual(rows[1]["reason"], "plan_timeout")
                    self.assertEqual([row.get("notice", "")[:8] for row in rows], ["", "", "", "Recorded"])
                    self.assertEqual(suite.publish(self.output, rows, "", True), 2)
                    cases = ET.parse(self.output/"junit.xml").getroot()
                    self.assertEqual([case.findtext("system-out", "")[:8] for case in cases],
                                     ["", "", "", "Recorded"])

    def test_missing_or_wrong_world_never_sends_case(self):
        self.output.mkdir()
        for cause in ("wrong_package", "uncertain_owner", "no_world", "lost_drive"):
            rows = []
            cases = suite.discover(pw, self.args, rows)
            editor = Mock()
            editor.read.side_effect = [
                dict(play_package="/Game/Wrong" if cause == "wrong_package" else "/Game/Level", idle=False),
                dict(project="WireTest", drive=cause != "lost_drive",
                     world="" if cause == "no_world" else "w", target="t"),
                dict(idle=False), dict(idle=True)]
            with patch.object(suite.play, "_start", return_value={"status":"ok"}), \
                 patch.object(suite.play, "_stop", return_value={"status":"ok"}) as stop, \
                 patch.object(pw, "execute") as execute, self.assertRaises(suite.Refusal):
                suite.execute_cases(editor, lambda *a, **kw: dict(mine=cause != "uncertain_owner"), pw, self.args, cases)
            execute.assert_not_called()
            stop.assert_called_once_with(editor, False, 30)
            self.assertTrue(rows[0]["stopped"])

    def test_interruption_and_stop_failure(self):
        self.output.mkdir()
        rows = []
        cases = suite.discover(pw, self.args, rows)
        editor = Mock()
        editor.read.side_effect = [dict(play_package="/Game/Level", idle=False),
                                   dict(project="WireTest", drive=True, world="w", target="t"), dict(idle=False)]
        with patch.object(suite.play, "_start", return_value={"status":"ok"}), \
             patch.object(suite.play, "_stop", return_value={"status":"stop_timeout"}), \
             patch.object(pw, "execute", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            suite.execute_cases(editor, lambda *a, **kw: dict(mine=True), pw, self.args, cases)
        self.assertEqual(rows[0]["stop_error"], "stop_failed")
        self.assertEqual(rows[0]["reason"], "interrupted")
        self.assertFalse(rows[0]["stopped"])
        self.assertEqual(rows[0]["outcome"], "error")

    def test_reports_fail_closed(self):
        def interrupt_and_fail():
            try:
                raise KeyboardInterrupt
            finally:
                raise suite.Refusal("close_failed")

        with patch.object(suite, "host", side_effect=lambda args: interrupt_and_fail()):
            self.assertEqual(suite.main(self.args, pw), 130)
        rows = json.loads((self.output/"suite.json").read_bytes())["cases"]
        self.assertEqual([r["reason"] for r in rows[-2:]], ["close_failed", "interrupted"])
        self.assertFalse((self.output/"complete").exists())
        self.output = self.output.parent/"cancel"
        self.args.output = self.output
        with patch.object(suite, "host", side_effect=KeyboardInterrupt):
            self.assertEqual(suite.main(self.args, pw), 130)
        self.assertFalse((self.output/"complete").exists())
        self.assertEqual(json.loads((self.output/"suite.json").read_bytes())["exit"], 130)
        self.args.output = self.output.parent/"other"
        with patch.object(suite, "host", return_value=None), patch.object(suite, "launch"), \
             patch.object(suite.ET, "parse", side_effect=ET.ParseError):
            self.assertEqual(suite.main(self.args, pw), 2)
        self.assertFalse((self.args.output/"complete").exists())

    def test_interrupt_disconnects_before_collecting_original_batch(self):
        _, case = suite.discover(pw, self.args, [])[0]
        case._suite_target = "player"
        case.world, case.batch_id = "world", "id"
        editor = Mock()
        key = dict(id="id", world="world", step=1, press_tick=10, release_tick=11,
                   viewport_down=True, viewport_up=True)
        receipt = dict(id="id", world="world", status="disconnected", suite_case=True,
                       cleanup=True, rows=[key], first_input=dict(step=1, tick=10, cmd="key"))
        def observe(op, **kw):
            editor.close.assert_called_once()
            if op == "describe":
                self.assertEqual(kw, dict(expected_world="world"))
                return dict(world="world", target="player", tick=12)
            self.assertEqual((op, kw), ("collect", dict(id="id", expected_world="world")))
            return receipt
        editor.read.side_effect = observe
        row = {}
        suite.interrupt_batch(editor, pw, case, row)
        self.assertTrue(row["cleanup"])
        for bad in (dict(world="other"), dict(id="other"), dict(rows=[]),
                    dict(rows=[dict(key, viewport_up=False)])):
            editor.reset_mock()
            editor.read.side_effect = None
            editor.read.return_value = dict(receipt, **bad)
            with self.assertRaises(suite.Refusal):
                suite.interrupt_batch(editor, pw, case, {})

        # An inputs row has no viewport fields. It confirms its release with a count for each control.
        schedule = SimpleNamespace(cmd="inputs", controls=[dict(key="W", start=0, ticks=5)])
        case._prepared = (None, None, SimpleNamespace(commands=[schedule]), None, None)
        control = dict(key="W", sent=1, observed=1, release_attempts=1, releases_observed=1)
        row = dict(id="id", world="world", step=1, press_tick=10, release_tick=15, cleanup=True, controls=[control])
        def read(changed, **top):
            editor.reset_mock()
            done = dict(receipt, first_input=dict(step=1, tick=10, cmd="inputs"),
                        rows=[dict(row, **changed)], **top)
            editor.read.side_effect = lambda op, **kw: (
                dict(world="world", target="player", tick=16) if op == "describe" else done)
            result = {}
            suite.interrupt_batch(editor, pw, case, result)
            return result
        self.assertTrue(read({})["cleanup"])
        lost = dict(controls=[dict(control, releases_observed=0)])
        stopped = dict(cleanup=False, release_tick=12)
        for changed, top, reason in (
                (lost, {}, "unconfirmed_release"), (dict(lost, cleanup=False), dict(cleanup=False), "unconfirmed_cleanup"),
                (stopped, dict(cleanup=False), "inputs_release_unprocessed"),
                (dict(release_tick=12), {}, "unconfirmed_release")):
            with self.subTest(changed=changed), self.assertRaises(suite.Refusal) as refused:
                read(changed, **top)
            self.assertEqual(refused.exception.args[0], reason)
