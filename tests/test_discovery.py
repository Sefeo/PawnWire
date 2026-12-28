# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import Mock, patch
from cli import pw


class DiscoveryTests(unittest.TestCase):
    def batch(self, *args):
        caps = dict(guard_aim=True, probe=True, batch_shot=True, frame_capture=True)
        state = dict(status="ok", target="t", capabilities=caps,
                     actions=[dict(name="IA_MouseLook", handle="a")])
        call = Mock(side_effect=[state, dict(status="running"), dict(status="completed", rows=[])])
        pw.execute(call, pw.parse(args))
        self.assertEqual(call.call_count, 3)
        return call.call_args_list[1].kwargs

    def test_default_delta(self):
        self.assertEqual(self.batch("plan", "key Two")["delta"], "compact")
        self.assertEqual(self.batch("plan", "key Two", "--delta", "off")["delta"], "off")

    def test_probe(self):
        batch = self.batch("probe", "E", "ScrollUp*5", "--aim", "fabc-2", "--ticks", "8")
        self.assertTrue(batch["probe"])
        steps = batch["steps"]
        self.assertEqual(steps[0]["actor"], "fabc-2")
        self.assertEqual(steps[1]["ticks"], 8)
        self.assertEqual(steps[2]["settle"], 1.2)
        self.assertEqual(sum(s.get("key") == "MouseScrollUp" for s in steps), 5)
        self.assertEqual(steps[-1]["seconds"], .3)

    def test_malformed_probes(self):
        for args in (["E; key R"], ["ScrollUp*11"], ["E", "--aim", "f;key"], ["E", "--ticks", "301"]):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                pw.parse(["probe", *args])

    def test_capture_preflight(self):
        batch = self.batch("probe", "F", "One", "--sheet", "2x2")
        self.assertEqual([s["width"] for s in batch["steps"] if s["cmd"] == "shot"], [800, 800])
        call = Mock()
        with self.assertRaises(pw.WireError):
            pw.execute(call, pw.parse(["probe", "One", "Two", "Three", "Four", "E", "--sheet", "2x2"]))
        call.assert_not_called()

    def test_ui_and_shape(self):
        steps = self.batch("plan", "read ui; track --mesh fA-1; shape; shape --silhouette")["steps"]
        self.assertEqual(steps[0]["query"], "hud")
        self.assertNotIn("silhouette", steps[2])
        self.assertTrue(steps[3]["silhouette"])
        row = dict(status="ok", watch="w", width=10, height=5, tip0=2, tip1=1,
                   mid=4, angle_deg=30, silhouette=[".#.", "###"])
        self.assertIn("tip=2,1 mid=4 deg=30\n.#.\n###", pw.checkpoint(row))
        self.assertTrue(pw.parse(["--profile", "describe"]).profile)
        self.assertTrue(pw.parse(["read", "ui", "--profile"]).profile)

    def test_metrics_reset(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            pw.metrics_command(folder, "start")
            old = (folder / "active").read_text()
            pw.write_count(folder, old, {"requests": 42})
            with self.assertRaisesRegex(pw.WireError, "metrics_already_active"):
                pw.metrics_command(folder, "start")
            for op in ("show", "stop"):
                with self.assertRaises(pw.WireError):
                    pw.metrics_command(folder, op, reset=True)
            args = pw.parse(["metrics", "start", "--reset"])
            totals = pw.metrics_command(folder, args.operation, reset=args.reset)
            self.assertNotEqual(old, (folder / "active").read_text())
            self.assertEqual((totals["cli_total"], totals["requests"]), (1, 0))
            self.assertTrue(list(folder.glob(old + "-*.json")))
            (folder / "active").write_text("stale")
            self.assertEqual(pw.metrics_command(folder, "start", reset=True)["cli_total"], 1)

    def test_session_counters(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            pw.metrics_command(folder, "start")
            run = (folder / "active").read_text()
            args = pw.parse(["probe", "E", "--hold", ".25"])
            pw.count_invocation(folder, run, args, dict(client=dict(requests=3, polls=0, wall_ms=9),
                                                        rows=[dict(cmd="shot", path="frame.png")]))
            total = pw.metrics_command(folder, "stop")
            self.assertEqual((total["requests"], total["frames"], total["invocations"]), (3, 1, 1))
            self.assertFalse((folder / "active").exists())
        self.assertEqual(self.batch("probe", "E", "--hold", ".25")["steps"][0]["hold_s"], .25)
        self.assertEqual(self.batch("plan", "track --last")["steps"][0]["mesh"], "@last")

    def test_receipt_collision_preserves_result(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, PAWNWIRE_OUTPUT_DIR=root):
            args = pw.parse(["plan", "key E"])
            dest = pw.receipt_path(args)
            result = dict(status="completed", id="1"*32, rows=[])
            pw.persist(args, result, dest)
            saved = Path(result["receipt"])
            self.assertEqual(json.loads(saved.read_text())["status"], "completed")
            with redirect_stderr(io.StringIO()):
                pw.persist(args, result, dest)
            self.assertFalse(result["receipt_saved"])
            self.assertEqual(result["status"], "completed")
            self.assertIsNone(pw.receipt_path(pw.parse(["plan", "key E", "--no-save"])))
