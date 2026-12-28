# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
import io
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from cli import pw


class BudgetAndMeasures(unittest.TestCase):
    def test_remaining_and_reset(self):
        args = pw.parse(["metrics", "start", "--budget-rounds", "2", "--budget-frames", "0"])
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / "workspace"
            start = pw.metrics_command(folder, "start", "a", budget_rounds=args.budget_rounds,
                                       budget_frames=args.budget_frames)
            self.assertEqual(start["remaining_rounds"], 1)
            run = (folder / "active").read_text()
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                pw.count_invocation(folder, run, SimpleNamespace(cmd="plan", round_id="a"),
                                    dict(client=dict(requests=1, polls=0, wall_ms=1), sheet="sheet",
                                         rows=[dict(cmd="shot", path="frame")] * 2))
            self.assertIn("rounds=1/2 frames=-2/0", stderr.getvalue())
            totals = pw.metrics_command(folder, "show", "b")
            self.assertEqual((totals["remaining_rounds"], totals["remaining_frames"]), (0, -2))
            self.assertEqual(totals["cli_total"], 3)
            self.assertNotIn("remaining_frames", pw.metrics_command(folder, "start", reset=True))
            with self.assertRaises(pw.WireError):
                pw.metrics_command(folder, "stop", budget_frames=1)
            with self.assertRaises(pw.WireError):
                pw.metrics_command(folder, "start", reset=True, budget_rounds=-1)

    def test_endpoint_constraints_and_replay(self):
        state = dict(status="ok", target="t", capabilities=dict(guard_aim=True, experiments=True),
                     actions=[dict(name="IA_MouseLook", handle="look")])
        for objective in ("asymmetry", "tip0", "tip1"):
            args = pw.parse(["experiment", "--watch", "w", "--undo", "Z", "--trial", "key A",
                             "--trial", "key B", "--minimize", objective, "--require", "tip0<=5",
                             "--require", "tip1<=5", "--require", "asymmetry<0.5"])
            rows = [dict(cmd=s.split()[0], tip0=4, tip1=5, symmetry=.75) for s in args.steps.split("; ")]
            for step, row in zip(args.steps.split("; "), rows):
                if "--mark m1_trial2" in step:
                    row.update(tip0=1, tip1=2, symmetry=.9)
            call = Mock(side_effect=[state, dict(id="a", status="completed", rows=rows),
                                     dict(id="b", status="completed", rows=[])])
            result = pw.execute(call, args)
            self.assertEqual(result["replay"], "m1_trial2")
            checks = call.call_args.kwargs["steps"][-1]["checks"]
            self.assertEqual([item["field"] for item in checks[1:]], ["tip0", "tip1", "asymmetry"])
