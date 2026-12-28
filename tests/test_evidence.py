# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Session evidence, observation compilation, and partial command accounting."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from cli import pw, evidence
from tests.host import single_submission


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = dict(status="ok", target="t", world="w",
                          capabilities=dict(observe=True, probe=True, guard_aim=True, experiments=True),
                          actions=[dict(name="IA_MouseLook", handle="a")])

    def args(self, *words):
        args = pw.parse(words)
        args.store = self.root
        return args

    def test_saved_diff_and_identity(self):
        before = dict(status="ok", world="w", target="t", values={"pawn": [1]})
        call = Mock(side_effect=[before, dict(before, values={"pawn": [2]}),
                                 dict(before, target="new"), dict(before, world="new")])
        pw.execute(call, self.args("observe", "--mark", "a", "--include", "pawn"))
        pw.execute(call, self.args("checkpoint", "mark", "b", "--include", "pawn"))
        result = pw.execute(call, self.args("checkpoint", "compare", "a", "b"))
        self.assertEqual(result["changes"], {"pawn": {"before": [1], "after": [2]}})
        self.assertEqual(call.call_count, 2)
        for _ in range(2):
            with self.assertRaises(ValueError):
                pw.execute(call, self.args("checkpoint", "diff", "a"))
        with self.assertRaises(ValueError):
            pw.execute(call, self.args("observe", "--mark", "../bad"))

    def test_discover_single_request(self):
        call = Mock(return_value=dict(status="ok", world="w", target="t", values={"hud": {}}))
        pw.execute(call, self.args("discover"))
        call.assert_called_once_with("read", query="observe", include="inputs,hud,nearby,focus")

    def test_inspect_and_checkpoint_properties(self):
        def reading(hint):
            return dict(status="ok", world="w", target="t", values={
                "properties": dict(quality="exploratory", fields=dict(Hint=hint, Seed=1), truncated=False)})
        call = Mock(side_effect=[reading("lift"), reading("lift"), reading("throw")])
        pw.execute(call, self.args("inspect", "t1"))
        call.assert_called_once_with("read", query="observe", include="properties", actor="t1")
        pw.execute(call, self.args("checkpoint", "mark", "a", "--actor", "t1", "--include", "properties"))
        delta = pw.execute(call, self.args("observe", "--compare", "a"))
        self.assertEqual(delta["changes"], {"properties.Hint": {"before": "lift", "after": "throw"}})
        with self.assertRaises(ValueError):
            pw.execute(call, self.args("checkpoint", "diff", "a", "--actor", "t2"))
        self.assertEqual(call.call_count, 3)

    def test_report_diff_tracks_collection_and_truncation(self):
        before = dict(report=dict(fields=dict(items=[{"id": "1"}], free=0), truncated=False))
        after = dict(report=dict(fields=dict(items=[{"id": "2"}]), truncated=True))
        self.assertEqual(evidence.changes(before, after), {
            "report.items": dict(before=[{"id": "1"}], after=[{"id": "2"}]),
            "report.free": dict(before=0, after=None),
            "report.$truncated": dict(before=False, after=True)})
        with self.assertRaises(ValueError):
            evidence.changes(before, {})

    def test_report_inheritance_and_guidance_only(self):
        self.state["capabilities"]["properties"] = True
        self.state["reports"] = ["game.inventory"]
        args = ("observe", "--actor", "t1", "--include", "properties", "--report", "game.inventory")
        steps = self.compile(*args, "--trial", "key J")["steps"]
        for row in (steps[0], steps[-1]):
            self.assertEqual(row["include"], "properties,report")
            self.assertEqual(row["report"], "game.inventory")
            self.assertEqual(row["actor"], "t1")
        for extra in ("--include properties", "--report game.inventory"):
            with self.assertRaises(pw.WireError):
                self.compile("plan", f"observe --actor t1 {extra} --mark a; observe --compare a; if changed; key J; end")
        with self.assertRaises(pw.WireError):
            self.compile("observe", "--actor", "t1", "--report", "game.unknown", "--trial", "key J")
        for invalid in (["--include", "properties"], ["--actor", "t1", "--include", "report"],
                        ["--actor", "t1", "--report", "game.bad; key J"]):
            with self.assertRaises(ValueError):
                pw.execute(Mock(), self.args("observe", *invalid))

    def compile(self, *words):
        return single_submission(self.state, self.args(*words))

    def test_changed_and_trial(self):
        program = self.compile("plan", "--guarded", "observe --include pawn --mark a; key J; "
                               "observe --compare a; if changed; read p1 pos; else; read hud; end")
        self.assertTrue(program["probe"])
        self.assertTrue(program["steps"][3]["changed"])
        self.assertEqual(program["steps"][2]["include"], "pawn")
        trial = self.compile("observe", "--actor", "t1", "--trial", "key J; wait .1")
        self.assertEqual([s["cmd"] for s in trial["steps"]], ["observe","key","wait","observe"])
        self.assertEqual(trial["steps"][-1]["actor"], "t1")
        self.assertTrue(trial["probe"])

    def test_fail_before_input(self):
        for code in ("key J; if changed; key K; end", "key J; observe --compare missing",
                     "observe --mark a; key J; observe --include hud --compare a",
                     "observe --trial 'key J'", "observe --include unknown"):
            call = Mock()
            with self.assertRaises((pw.WireError, ValueError)):
                pw.execute(call, self.args("plan", code))
            call.assert_not_called()

    def test_gesture_expansion(self):
        result = self.compile("plan", "--watch", "w", "key J; gesture --hold K --drag=2,0,5; "
                              "gesture --hold K --drag=-2,0,5; aim --point left")
        self.assertTrue(result["probe"])
        marks = [s["mark"] for s in result["steps"] if "mark" in s]
        self.assertEqual(len(set(marks)), 2)
        self.assertEqual(marks, [s["compare"] for s in result["steps"] if "compare" in s])

    def test_inline_cost(self):
        pw.metrics_command(self.root, "start")
        run = (self.root / "active").read_text()
        result = dict(status="completed", client=dict(requests=3, polls=0, wall_ms=2),
                      rows=[dict(cmd="shape", mark="pwGesture0"), dict(cmd="stroke"),
                            dict(cmd="shape", mark="pwGesture1"), dict(cmd="stroke", skipped=True)])
        pw.count_invocation(self.root, run, self.args("plan", "wait .2"), result)
        phase = pw.metrics_snapshot(self.root, run)["phases"]["gameplay"]
        self.assertEqual((phase["strokes"], phase["gestures"]), (1, 1))

    def test_capture_reuse(self):
        dest = self.root / "frames"
        evidence.configure(self.args("session", "configure", "--output-dir", str(dest)))
        source = self.root / "Saved/PawnWire/Shots" / ("a"*32 + ".png")
        source.parent.mkdir(parents=True)
        source.write_bytes(b"image")
        shot = dict(path=str(source), width=10, height=10)
        with patch.object(evidence.sheet, "validate_frames"):
            evidence.remember(self.args("shot"), shot)
            handle = shot["capture"]
            self.assertTrue(Path(shot["path"]).parent.samefile(dest))
            call = Mock()
            with patch.object(evidence.sheet, "compose", return_value="joined"):
                result = pw.execute(call, self.args("capture", "compare", handle, handle))
                self.assertEqual(result["frames"], 0)
                self.assertTrue(result["same_png"])
            source.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "changed"):
                pw.execute(call, self.args("capture", "show", handle))
            call.assert_not_called()
        with self.assertRaises(ValueError):
            evidence.reuse(self.args("capture", "show", "../bad"))

    def test_partial(self):
        result = dict(status="stale_actor", step=3, rows=[
            dict(status="delivered", step=1), dict(status="ok", skipped=True, step=2),
            dict(status="stale_actor", step=3)])
        call = Mock(side_effect=[self.state, result])
        result = pw.execute(call, self.args("plan", "key J; wait .1; observe --actor missing"))
        self.assertTrue(result["partial"])
        self.assertEqual(result["failure_receipt"]["completed_steps"], 1)
        self.assertFalse(result["failure_receipt"]["retry_safe"])

    def test_discover_and_describe_ocr_fallback(self):
        for cmd in ("discover", "describe"):
            for enabled, labels in ((False, []), (True, ["present"]), (True, [])):
                hud = dict(status="ok", labels=labels, canvas_observed=False)
                state = dict(status="ok", world="w", target="t", hud=hud, values={"hud": hud})
                call = Mock(side_effect=[state, dict(status="ok", path="one.png")])
                args = self.args(cmd, *(["--ocr-region", "right"] if enabled else []))
                with patch.object(pw.experiments, "recognize") as recognize:
                    result = pw.execute(call, args)
                if enabled and not labels:
                    recognize.assert_called_once_with(result["rows"], "right")
                    call.assert_called_with("shot", hud=True, width=1920, expected_world="w")
                    self.assertEqual(len(result["rows"]), 1)
                    self.assertIs(result["hud"], hud)
                else:
                    recognize.assert_not_called()
                    self.assertEqual(call.call_count, 1)

    def test_external_round_reporting(self):
        pw.metrics_command(self.root, "start", budget_rounds=20)
        run = (self.root / "active").read_text()
        with patch.dict("os.environ", PAWNWIRE_PHASE="startup"):
            for _ in range(11):
                pw.write_count(self.root, run, dict(invocations=1))
        for n in range(5, 20):
            pw.write_count(self.root, run, dict(invocations=1), str(n))
        estimate = pw.metrics_snapshot(self.root, run)
        self.assertEqual(estimate["round_basis"], "tagged_only")
        self.assertEqual(estimate["tagged_rounds"], 15)
        final = pw.metrics_command(self.root, "show", through_round=20)
        self.assertEqual(final["remaining_rounds"], 0)
        self.assertEqual(final["reported_through_round"], 20)
        self.assertEqual(final["startup_cli"], 11)
        with self.assertRaises(pw.WireError):
            pw.metrics_command(self.root, "show", through_round=0)

    def test_phase_costs(self):
        with patch.dict("os.environ", PAWNWIRE_PHASE="startup"):
            pw.metrics_command(self.root, "start")
            run = (self.root / "active").read_text()
            pw.write_count(self.root, run, dict(errors=1, failure="no_play_world", requests=3))
        with patch.dict("os.environ", PAWNWIRE_PHASE="gameplay"):
            pw.write_count(self.root, run, dict(invocations=1, requests=5, reused_frames=2))
        result = pw.metrics_snapshot(self.root, run)
        self.assertEqual(result["startup_cli"], 1)
        self.assertEqual(result["phases"]["startup"]["not_ready"], 1)
        self.assertEqual(result["gameplay_cli"], 1)
        self.assertEqual(result["phases"]["gameplay"]["requests"], 5)
        self.assertEqual(result["phases"]["gameplay"]["reused_frames"], 2)
