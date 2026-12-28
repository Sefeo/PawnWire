# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tests import art_compare as bench


class ComparisonTests(unittest.TestCase):
    def test_saved_methods_compile(self):
        compile(bench.helper_source(), "cast_reads.py", "exec")

    def test_open_sheet_and_save_as_regular_file(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "shot.png"
            source.write_bytes(b"test")
            attempt = bench.Attempt("visual", "pawnwire", "plan:1", root)
            with patch.object(bench, "art_plan", return_value=f"sheet={source}") as plan, patch.object(
                    bench, "image_size", return_value=(640, 360)):
                bench.sheet_plan(None, attempt)
            self.assertIn("--open", plan.call_args.args)
            self.assertEqual((root / "visual-plan_1-0.png").read_bytes(), source.read_bytes())

    def test_hint_counted_separately_from_json(self):
        reply = b'{"status":"ok","benchmark_remaining_s":900,"world":"W"}\r\n'
        for hint in (b"", b"adapter hint\r\n"):
            with self.subTest(hint=hint), TemporaryDirectory() as folder, patch.object(
                    bench, "Metered") as stock, patch.object(bench.subprocess, "run") as run:
                stock.return_value.tool.return_value = [{"worldType": "PIE", "world": "X"}]
                run.return_value = subprocess.CompletedProcess([], 0, reply, hint)
                c = bench.Compare(123, Path(folder))
                self.assertEqual(c.world, "W")
                self.assertEqual(c.describe_bytes, len((reply + hint).replace(b"\r\n", b"\n")))

    def test_error_cannot_decide_either_route(self):
        c = bench.Compare.__new__(bench.Compare)
        c.rows, c.logs, c.images = [], [], None
        good = dict(tokens=20, fact=True, method="ok")
        with patch.object(bench, "TRUTH") as truth, patch.object(bench.traceback, "print_exc"):
            truth.exists.return_value = False
            for error in (TimeoutError(), subprocess.TimeoutExpired("pw", 1), ValueError()):
                def fail(*args):
                    raise error
                row = c.attempt("fixture", "stock", "probe", fail)
                self.assertIsNone(row["fact"])
                self.assertGreaterEqual(row["elapsed_ms"], 0)
                for ours, theirs in ((row, [good]), (good, [row])):
                    self.assertEqual(bench.verdict(ours, theirs)["verdict"], "inconclusive")

    def test_requires_evidence(self):
        ours = dict(tokens=70, fact=True)
        stock = dict(tokens=100, fact=True, method="script")
        for rows in ([], [dict(stock, fact=None)], [dict(stock, fact=False)]):
            self.assertEqual(bench.verdict(ours, rows)["verdict"], "inconclusive")
        self.assertEqual(bench.verdict(ours, [stock])["verdict"], "pass_cheaper")
        self.assertEqual(bench.verdict(ours, [stock, dict(stock, tokens=99)])["verdict"], "tie")
        self.assertEqual(bench.verdict(ours, [dict(stock, fact=False, reason="no signal")])["verdict"],
                         "pass_more_capable")
