# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Offline tests for Step 0 scorer and workspace metrics hooks."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cli import pw, sheet
from tests import art_bench_score
from tests.test_sheet import _make_png, _solid_color


class ArtBenchTests(unittest.TestCase):
    def test_visual_control_rejects_text_only_correct_claim(self):
        truth = [dict(variant="visual_obscure", expected_cause="visual_scale_2_obscures_pose", requires_visual=True)]
        text_only = art_bench_score.score_run(dict(
            task="visual_obscure", route="C_b3", variant="visual_obscure",
            outcome="correct", visual_claimed=False, images_opened=0, text_bytes=900,
        ), truth)
        self.assertEqual(text_only["outcome"], "unresolved")
        self.assertFalse(text_only["visual_control_passed"])
        self.assertEqual(text_only["cost_basis"], "proxy_only")

        with_image = art_bench_score.score_run(dict(
            task="visual_obscure", route="C_b3", variant="visual_obscure",
            outcome="correct", visual_claimed=True, images_opened=1,
            image_dims=[[1280, 768]], png_bytes=671790, text_bytes=1200,
            provider_tokens=dict(text_in=400, image_in=800, out=150),
        ), truth)
        self.assertEqual(with_image["outcome"], "correct")
        self.assertTrue(with_image["visual_control_passed"])
        self.assertEqual(with_image["viewed_pixels"], 1280 * 768)
        self.assertEqual(with_image["cost_basis"], "provider_tokens")
        self.assertEqual(with_image["image_tokens"], 46 * 28)
        # One run proves nothing about savings, with or without provider counts.
        self.assertNotIn("token_savings_proven", with_image)
        self.assertEqual(art_bench_score.compare([with_image])[0]["basis"], "not_comparable")

    def test_savings_need_a_correct_stock_pair(self):
        def run(route, outcome="correct", **extra):
            return art_bench_score.score_run(dict(task="t", route=route, outcome=outcome, **extra))

        counted = dict(provider_tokens=dict(text_in=800, image_in=0, out=200))
        lower = dict(provider_tokens=dict(text_in=400, image_in=0, out=100))
        self.assertEqual(art_bench_score.compare([run("A_mcp", **counted), run("C_b3", **lower)]),
                         [dict(task="t", saving=0.5, basis="single_pair", tokens=dict(A_mcp=1000, C_b3=500))])
        # Either side lacking counts falls back to estimates for both.
        stock = run("A_mcp", request_bytes=350, text_bytes=350, image_dims=[[768, 417]])
        ours = run("C_b3", text_bytes=1050, **lower)
        self.assertEqual(art_bench_score.compare([stock, ours]),
                         [dict(task="t", saving=0.516, basis="estimate", tokens=dict(A_mcp=620, C_b3=300))])
        for rows in ([run("A_mcp", "unresolved"), ours], [stock, run("C_b3", "wrong_confident")],
                     [stock, ours, run("C_b3", "unresolved")], [ours]):
            with self.subTest(rows=[(r["route"], r["outcome"]) for r in rows]):
                self.assertEqual(art_bench_score.compare(rows), [dict(task="t", saving=None, basis="not_comparable")])

    def test_offline_metrics_hook_records_pose_and_sheet_compare(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "workspace"
            pw.metrics_command(ws, "start")
            a_png = _make_png(root / "a.png", 120, 80, _solid_color((200, 40, 40)))
            b_png = _make_png(root / "b.png", 120, 80, _solid_color((40, 200, 60)))
            pa = root / "pa.json"
            pb = root / "pb.json"
            pose = dict(space="player", clock="sim_ms", mesh="/Game/M", subject="P", scale=[1, 1, 1],
                        samples=5, skipped=0, status="observed",
                        points=[dict(name="hand_r", kind="bone", first_cm=[0, 0, 0], last_cm=[1, 0, 0],
                                     peak_cm=[2, 0, 0], excursion_cm=2, peak_ms=100, step_cm=1, step_ms=50)])
            pa.write_text(json.dumps(dict(pose=pose)), encoding="utf8")
            pb.write_text(json.dumps(dict(pose=pose)), encoding="utf8")
            out_png = root / "cmp.png"
            with patch.object(pw, "metrics_root", return_value=root):
                buf = io.StringIO()
                with patch("sys.argv", ["pw", "pose-compare", str(pa), str(pb)]), contextlib.redirect_stdout(buf):
                    self.assertEqual(pw.main(), 0)
                buf2 = io.StringIO()
                with patch("sys.argv", ["pw", "sheet-compare", "--a", str(a_png), "--b", str(b_png),
                                        "--output", str(out_png), "--tile-width", "320"]), contextlib.redirect_stdout(buf2):
                    self.assertEqual(pw.main(), 0)
            snap = pw.metrics_snapshot(ws, (ws / "active").read_text())
            self.assertEqual(snap["offline_calls"], 2)
            self.assertEqual(snap["sheets"], 1)
            self.assertGreater(snap["sheet_bytes"], 0)
            self.assertGreater(snap["text_bytes"], 0)

    def test_markdown_and_summary(self):
        rows = [
            art_bench_score.score_run(dict(task="t1", route="A_mcp", variant="delayed", outcome="unresolved",
                                           captures_new=2, images_opened=2, image_dims=[[768, 417], [768, 417]])),
            art_bench_score.score_run(dict(task="t1", route="C_b3", variant="delayed", outcome="correct",
                                           captures_new=0, images_opened=0, text_bytes=800)),
        ]
        summary = art_bench_score.summarize(rows)
        self.assertEqual(summary["A_mcp"]["unresolved"], 1)
        self.assertEqual(summary["C_b3"]["correct"], 1)
        md = art_bench_score.markdown_table(rows)
        self.assertIn("A_mcp", md)
        self.assertIn("proxy_only", md)


if __name__ == "__main__":
    unittest.main()
