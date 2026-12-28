# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from unittest.mock import patch

from cli import pw


class BenchmarkReadiness(unittest.TestCase):
    def setUp(self):
        self.ready = dict(status="ok", project="Demo", mode="pie", pawn="Player", actions=["Move"],
                          paused=False, drive=True, capabilities=dict(setup=True, frame_capture=True),
                          world="w", target="t", benchmark_remaining_s=100)

    def test_reasons_and_host_guards(self):
        for reason in ("no_play_world", "requires_one_local_player", "requires_character", "no_viewport"):
            self.assertEqual(pw.benchmark_readiness(dict(status=reason), "Demo"), reason)
        for change, expected in [
            ({}, "ready"), (dict(pawn=""), "no_pawn"), (dict(actions=[]), "no_actions"),
            (dict(paused=True), "paused"), (dict(status="peer_required"), "error"),
            (dict(mode="editor"), "wrong_host"), (dict(project="Other"), "wrong_host"),
            (dict(multiplayer_pie=True), "wrong_host"), (dict(drive=False), "missing_capabilities"),
            (dict(capabilities={}), "missing_capabilities"), (dict(benchmark_remaining_s=0), "invalid_benchmark"),
            (dict(world=""), "invalid_benchmark"), (dict(target=""), "invalid_benchmark"),
            # A menu or another pawn now describes as ok, and a benchmark must not start on one.
            (dict(pawn="", subject=dict(kind="none")), "no_pawn"),
            (dict(subject=dict(kind="pawn")), "requires_character"),
            (dict(subject=dict(kind="character"), grounded=False), "requires_character"),
            (dict(subject=dict(kind="character"), grounded=True), "ready"),
        ]:
            with self.subTest(change=change):
                self.assertEqual(pw.benchmark_readiness(self.ready | change, "Demo"), expected)

    def test_poll_accounting_and_report(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, PAWNWIRE_OUTPUT_DIR=tmp,
                LOCALAPPDATA=tmp, PAWNWIRE_WORLD="", PAWNWIRE_OUTER_ROUND="1"):
            folder = pw.metrics_root() / "workspace"
            pw.metrics_command(folder, "start", budget_rounds=10)
            os.environ["PAWNWIRE_OUTER_ROUND"] = "4"
            with patch.object(pw, "select", return_value=(42, "pipe", "ticket")) as select, \
                    patch.object(pw, "connect", return_value=nullcontext(None)), \
                    patch.object(pw, "request") as request, redirect_stderr(io.StringIO()):
                for reason, reply, code in [
                    ("no_session", None, 1),
                    ("no_play_world", dict(status="no_play_world"), 1),
                    ("no_actions", self.ready | dict(actions=[]), 1),
                    ("error", pw.WireError("disconnected"), 2),
                    ("wrong_host", self.ready | dict(project="Other"), 1),
                    ("ready", self.ready, 0)
                ]:
                    select.side_effect = pw.WireError("no_session: unavailable") if reply is None else None
                    request.side_effect = [reply]
                    output = io.StringIO()
                    with patch.object(sys, "argv", ["pw", "--pid", "42", "describe", "--benchmark-ready", "Demo"]), redirect_stdout(output):
                        self.assertEqual(pw.main(), code)
                    self.assertEqual(json.loads(output.getvalue())["readiness"], reason)
                select.side_effect = pw.WireError("no_session: unavailable")
                with patch.object(sys, "argv", ["pw", "--pid", "42", "describe"]):
                    self.assertEqual(pw.main(), 2)
            totals = pw.metrics_command(folder, "stop", through_round=6)
            startup = totals["phases"]["startup"]
            self.assertEqual(startup["readiness_polls"], 6)
            self.assertEqual(startup["expected_retries"], 3)
            self.assertEqual(startup["errors"], 2)
            self.assertEqual(startup["failures"], {"disconnected": 1, "wrong_host": 1})
            self.assertEqual(startup["not_ready"], 5)
            self.assertEqual(totals["phases"]["gameplay"]["errors"], 1)
            self.assertEqual(totals["cli_total"], 9)
            self.assertEqual(json.loads(pw.render_metrics(totals, True)), totals)
            summary = pw.render_metrics(totals, False)
            self.assertIn("Expected retries 3", summary)
            self.assertIn("Reported through 6", summary)
            self.assertIn("Remaining rounds 4/10", summary)
