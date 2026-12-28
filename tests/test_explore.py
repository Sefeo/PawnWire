# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Contract tests for guarded exploration, measurements and recovery."""
import io
import tempfile
from pathlib import Path
import unittest
from contextlib import redirect_stderr
from unittest.mock import Mock

from cli import pw
from tests.host import action_host, single_submission


class ExplorationTests(unittest.TestCase):
    def setUp(self):
        self.state = action_host(experiments=True, reference_shape=True, probe=True)
        self.words = ["explore", "--watch", "w", "--hold", "J", "--undo", "Z"]

    def test_metric_accounting(self):
        args = pw.parse(self.words)
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            result = dict(status="completed", client=dict(requests=3, polls=0, wall_ms=15),
                          trials=[dict(status="changed"), dict(status="no_effect")],
                          verified_recoveries=1, exploration_ms=12)
            pw.metrics_command(folder, "start")
            pw.count_invocation(folder, (folder / "active").read_text(), args, result)
            totals = pw.metrics_command(folder, "stop")
            self.assertEqual(totals["frames"], 0)
            phase = totals["phases"]["gameplay"]
            self.assertEqual([phase[k] for k in ("explorations","exploration_trials","effective_trials",
                              "noop_trials","verified_recoveries","recovery_failures","exploration_ms")],
                              [1, 2, 1, 1, 1, 0, 12])

    def test_reference_reset_only_outside_plan(self):
        call = Mock(return_value=dict(status="ok"))
        pw.execute(call, pw.parse(["shape", "w", "--reference", "object"]))
        self.assertEqual(call.call_args.kwargs["reference"], "object")
        with self.assertRaisesRegex(pw.WireError, "standalone"):
            pw.execute(call, pw.parse(["plan", "--watch", "w", "shape --reference reset"]))

    def test_no_recovery_on_stale_frame(self):
        args = pw.parse(["frame", "--watch", "w", "--look-only"])
        call = Mock(side_effect=[self.state, dict(status="stale_target")])
        result = pw.execute(call, args)
        self.assertEqual(result["frame_recovery"], "unavailable")
        self.assertEqual(call.call_count, 2)

    def test_view_identity(self):
        a = pw.parse(["--pid", "123", "--world", "abc", "view", "restore", "start", "--target", "t"])
        self.assertEqual((a.pid, a.world, a.target, a.bookmark), (123, "abc", "t", "start"))

    def test_budget_and_anchors(self):
        a = pw.parse(self.words)
        self.assertEqual(len(a.probes), 12)
        self.assertEqual(len(a.series), 3)
        self.assertTrue(all("shot" not in program for program in a.series))
        a = pw.parse(self.words + ["--anchors", "0,.5;1,.5", "--max-trials", "5"])
        self.assertEqual(len(a.probes), 5)
        self.assertEqual(pw.parse(a.probes["m1_e5"]["command"].split()).point, "1,.5")
        for options in (["--max-trials", "25"], ["--directions", "up,up"], ["--anchors", "1,1.1"],
                        ["--shots"], ["--edit-tolerance", "nan"], ["--anchors", "left;key J"]):
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                pw.parse(self.words + options)

    def test_independent_thresholds(self):
        a = pw.parse(self.words + ["--ambient-tolerance", "1", "--edit-tolerance", "5",
                                   "--undo-tolerance", "2", "--max-trials", "1"])
        batch = single_submission(self.state, a)
        steps = batch["steps"]
        self.assertEqual([step["checks"][0]["expr"] for step in steps if step.get("checks")],
                         ["world_change<=1.0", "world_change<=1.0", "world_change>5.0", "world_change<=2.0"])
        self.assertEqual([step["trial_role"] for step in steps if "trial_role" in step],
                         ["ambient", "ambient", "edit", "recovery"])

    def test_partial_matrix(self):
        a = pw.parse(self.words)
        rows = [dict(cmd="shape", mark="base", width=100),
                dict(cmd="shape", mark="m1_e1", status="ok", width=160, world_change=30),
                dict(cmd="key"), dict(cmd="shape", status="ok", world_change=0),
                dict(cmd="shape", mark="m1_e2", status="condition_failed", width=100, world_change=0)]
        result = dict(status="condition_failed", rows=rows)
        pw.experiments.summarize_trials(a, result)
        self.assertTrue(result["partial"])
        self.assertEqual(result["verified_recoveries"], 1)
        self.assertEqual(result["trials"][0]["delta"]["width"], 60)
        self.assertEqual(result["stop_reason"], "no_effect")
        rows[-1]["world_change"] = 1.1
        pw.experiments.summarize_trials(a, result)
        self.assertEqual(result["stop_reason"], "uncertain_effect")
        self.assertTrue(result["undo_skipped"])
        self.assertIn("shape w", pw.diagnostic(result))
        self.assertEqual(result["trials"][-1]["edit_tolerance"], 3)
        rows.pop()
        rows[-1]["status"] = "condition_failed"
        pw.experiments.summarize_trials(a, result)
        self.assertEqual(result["stop_reason"], "undo_failed")

    def test_failed_frame_recovers_same_target(self):
        a = pw.parse(["frame", "--watch", "w", "--look-only", "--avoid-hud"])
        first = dict(status="no_clear_frame", rows=[dict(cmd="traverse", frame_bookmark="@frame_"+"a"*32)])
        recovered = dict(status="completed", rows=[dict(cmd="traverse", camera_restored=True, residual_error_deg=.1)])
        call = Mock(side_effect=[self.state, first, recovered])
        result = pw.execute(call, a)
        self.assertEqual(result["status"], "no_clear_frame")
        self.assertEqual(result["frame_recovery"], "restored")
        self.assertEqual(result["hud_avoidance"], "unavailable")
        self.assertEqual(call.call_args.kwargs["target"], "t")
        self.assertEqual(call.call_args.kwargs["watch"], "w")
