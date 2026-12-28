# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import Mock, patch

from cli import experiments, pw


class BenchmarkWorkflow(unittest.TestCase):
    def test_cross_pid_warning_once_per_run_and_session(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, PAWNWIRE_OUTPUT_DIR=root):
            workspace = pw.metrics_root() / "workspace"
            other = pw.counters_folder(101, "first")
            pw.metrics_command(workspace, "start")
            pw.metrics_command(other, "start")
            pw.metrics_command(pw.counters_folder(303, "third"), "start")
            errors = io.StringIO()
            with redirect_stderr(errors):
                for _ in range(46):
                    counters = list(pw.active_counters(202, "second", warn=True))
                    self.assertEqual([folder for folder, run in counters], [workspace])
                self.assertEqual(len(errors.getvalue().splitlines()), 1)
                self.assertIn("PID 202 excluded from PID 101,303", errors.getvalue())
                pw.metrics_command(workspace, "start", reset=True)
                list(pw.active_counters(202, "second", warn=True))
                pw.metrics_command(other, "start", reset=True)
                list(pw.active_counters(202, "second", warn=True))
                list(pw.active_counters(404, "fourth", warn=True))
            self.assertEqual(len(errors.getvalue().splitlines()), 4)
            self.assertEqual(pw.metrics_command(workspace, "show")["cli_total"], 2)

    def test_pinned_world_and_finish(self):
        with patch.dict(os.environ, PAWNWIRE_WORLD="original"):
            args = pw.parse(["session", "finish"])
        changed = Mock(return_value=dict(status="session_changed", world="replacement"))
        with self.assertRaisesRegex(pw.WireError, "session_changed"):
            pw.execute(changed, args)
        changed.assert_called_once_with("describe", expected_world="original")
        current = Mock(side_effect=[dict(status="ok", world="original", benchmark_remaining_s=10),
                                    dict(status="ok")])
        pw.execute(current, args)
        self.assertEqual(current.call_count, 2)
        current.assert_called_with("finish_benchmark", expected_world="original")

    def test_weighted_selection(self):
        args = pw.parse(["experiment", "--watch", "w", "--undo", "Z", "--trial", "key A",
                         "--trial", "key B", "--trial", "key C", "--weight", "width=1",
                         "--weight", "roughness=-2", "--target-range", "height=2..5"])
        rows = [dict(mark="base", width=50),
                dict(mark="m1_trial1", width=5000, roughness=.2, height=2),
                dict(mark="m1_trial2", width=50, roughness=.1, height=5),
                dict(mark="m1_trial3", width=9999, roughness=0, height=6)]
        name, steps = experiments.replay_steps(args, rows)
        self.assertEqual(name, "m1_trial2")
        self.assertIn("--check height<=5", steps)
        del rows[1]["width"]
        self.assertIsNone(experiments.replay_steps(args, rows))

    def test_invalid_objectives(self):
        for flags in (["--weight", "width=nan"], ["--weight", "width=0"],
                      ["--weight", "bow=1", "--maximize", "width"], ["--target-range", "bow=4..2"]):
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                pw.parse(["experiment", "--watch", "w", "--undo", "Z", "--trial", "key A", *flags])

    def test_probe_ocr_fallback_is_deferred(self):
        args = pw.parse(["probe", "A", "--hud-diff", "--fallback-shot", "--ocr-region", "right"])
        self.assertTrue(args.ocr)
        self.assertNotIn("shot ", args.steps)
        self.assertIn("probe", pw.diagnostic({"observation": "no_observation"}))

    def test_bounds_coverage_is_visible(self):
        result = dict(status="ok", watch="w", provider="bounds", samples=0,
                      basis="bounds", envelope_available=False, width=10, height=5)
        self.assertIn("envelope=False", pw.checkpoint(result))

    def test_single_fallback_reuses_capture(self):
        args = pw.parse(["probe", "J", "--hud-diff", "--fallback-shot", "--ocr-region", "top"])
        state = dict(status="ok", target="t", capabilities=dict(probe=True))
        call = Mock(side_effect=[state, dict(status="completed", rows=[dict(cmd="read", labels=[])]),
                                 dict(status="ok", path="captured.png")])
        with patch.object(experiments, "recognize") as ocr:
            result = pw.execute(call, args)
        self.assertEqual(sum(x.args[0] == "shot" for x in call.call_args_list), 1)
        self.assertEqual(result["rows"][-1]["path"], "captured.png")
        ocr.assert_called_once_with(result["rows"], "top")

    def test_phases(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / "workspace"
            pw.metrics_command(folder, "start", "one")
            run = (folder / "active").read_text()
            with patch.dict(os.environ, PAWNWIRE_PHASE="startup"):
                pw.write_count(folder, run, dict(errors=1), "two")
                pw.write_count(folder, run, dict(invocations=1, world="a"), "two")
            with patch.dict(os.environ, PAWNWIRE_PHASE="gameplay"):
                pw.write_count(folder, run, dict(invocations=1, world="b", frames=1, ocr_frames=1,
                                                 failure="session_changed"), "three")
            summary = pw.metrics_snapshot(folder, run)
            self.assertEqual(summary["phases"]["startup"]["readiness_polls"], 2)
            self.assertEqual(summary["phases"]["startup"]["not_ready"], 1)
            self.assertEqual(summary["phases"]["gameplay"]["ocr_frames"], 1)
            self.assertEqual(summary["worlds"], ["a", "b"])
            self.assertEqual(summary["failures"]["session_changed"], 1)
