# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from cli import pw
from tests.host import action_host, single_submission


class Workflows(unittest.TestCase):
    def setUp(self):
        self.state = action_host(experiments=True, batch_shot=True, frame_capture=True)

    def experiment(self, *options):
        return pw.parse(["experiment", "--watch", "w", "--undo", "Z", *options])

    def test_sequences_and_guard_order(self):
        args = self.experiment("--trial", "repeat 2 key J; wait .1; stroke 1,0,4",
                               "--trial", "key K", "--hold", "L", "--ambient", ".6", "--tolerance", "5")
        batch = single_submission(self.state, args)
        steps = batch["steps"]
        self.assertEqual([s["seconds"] for s in steps[3:7:2]], [.3, .3])
        self.assertEqual([s["checks"][0]["expr"] for s in steps[4:7:2]], ["world_change<=5.0"]*2)
        self.assertEqual([s["key"] for s in steps if s["cmd"] == "key"], ["J", "J", "Z", "K", "Z"])
        self.assertEqual(steps[10]["key"], "L")
        self.assertEqual(sum(s.get("view") == "restore" for s in steps), 1)
        self.assertTrue(batch["probe"])

    def test_selection(self):
        rows = [dict(mark="base", width=90), dict(mark="m1_trial1", width=90, taper=.1),
                dict(mark="m1_trial2", width=110, taper=.3), dict(mark="m1_trial3", width=120, taper=.4)]
        for flag, expected in [("--minimize", "m1_trial2"), ("--maximize", "m1_trial3")]:
            args = self.experiment("--trial", "key A", "--trial", "key B; wait .2; key C",
                                   "--trial", "key D", flag, "taper", "--require", "width>=100",
                                   "--require", "taper<.5")
            name, program = pw.experiments.replay_steps(args, rows)
            self.assertEqual(name, expected)
            self.assertIn("--check taper<0.5", program)
            self.assertNotIn("key Z", program)
            if flag == "--minimize":
                self.assertIn("key B; wait .2; key C", program)

    def test_empty_selection_and_filter_only(self):
        for threshold, expected in [(100, "no_matching_trial"), (5, "completed")]:
            args = self.experiment("--trial", "key J", "--require", f"width>{threshold}",
                                   *(["--maximize", "width"] if threshold == 100 else []))
            rows = [dict(cmd=part.split()[0], width=20) for part in args.steps.split("; ")]
            call = Mock(side_effect=[self.state, dict(status="completed", rows=rows)])
            result = pw.execute(call, args)
            self.assertEqual(result["status"], expected)
            self.assertEqual(result["eligible"], [] if threshold == 100 else ["m1_trial1"])
            self.assertEqual(call.call_count, 2)

    def test_invalid_trials(self):
        for options in (["--trial", "key A; setup reset"], ["--trial", "key A; track --last"],
                        ["--trial", "wait .4"], ["--trial", "repeat 48 key A"],
                        ["--trial", "key J", "--require", "width>=nan"],
                        ["--trial", "key J", "--ambient", "nan"],
                        ["--trial", "key A", "--maximize", "width", "--minimize", "mid"]):
            with self.subTest(options=options), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.experiment(*options)

    def test_output_preflight(self):
        with tempfile.TemporaryDirectory() as root:
            existing = Path(root) / "existing.png"
            existing.write_bytes(b"old")
            for dest in (existing, Path(root) / "bad.jpg"):
                for command in (["shot"], ["frame", "--watch", "w"]):
                    call = Mock()
                    with self.assertRaises(pw.WireError):
                        pw.execute(call, pw.parse([*command, "--output", str(dest)]))
                    call.assert_not_called()
            self.assertEqual(existing.read_bytes(), b"old")

    def test_tracking_and_camera_hints(self):
        args = pw.parse(["plan", "track --last; stroke 1,0,2"])
        tracked = dict(status="ok", cmd="track", basis="vertices", watch="w")
        result = dict(status="completed", rows=[tracked])
        self.assertIn("experiment", pw.contextual_hint(result, args))
        result["rows"].append(dict(cmd="stroke", delta=["view R(Y=10)"]))
        hint = pw.contextual_hint(result, args)
        self.assertEqual(len(hint.splitlines()), 1)
        self.assertIn("camera", hint)
        args.json = True
        self.assertFalse(pw.contextual_hint(result, args))
        self.assertFalse(pw.contextual_hint(result, pw.parse(["gesture", "--watch", "w", "--hold", "J",
                                                              "--drag", "1,0,2"])))

    def test_profiled_reads_and_motion(self):
        for words in (["read", "@c1/p1"], ["motion", "scan", "--seconds", "1"]):
            result = pw.execute(Mock(return_value=dict(status="ok")), pw.parse(["--profile", *words]))
            self.assertIn("client", result)

    def test_workspace_lifecycle(self):
        def invoke(*words):
            output = io.StringIO()
            with patch.object(sys, "argv", ["pw", *words]), redirect_stdout(output):
                self.assertEqual(pw.main(), 0)
            return json.loads(output.getvalue())

        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {"PAWNWIRE_OUTPUT_DIR": root,
                                                                          "LOCALAPPDATA": root}), \
                patch.object(pw, "os", Mock(wraps=os, name="os", **{"environ": os.environ})) as platform, \
                patch.object(pw, "select") as select:
            platform.name = "nt"
            invoke("metrics", "start", "--scope", "workspace", "--reset")
            select.assert_not_called()
            session = pw.counters_folder(101, "first")
            pw.metrics_command(session, "start")
            errors = io.StringIO()
            with patch.object(pw, "connect", return_value=nullcontext(None)), redirect_stderr(errors), \
                    patch.object(pw, "request", return_value=dict(status="ok", path="test.png")):
                for pid, name in [(101, "first"), (202, "second")]:
                    select.return_value = pid, name, "ticket"
                    invoke("--pid", str(pid), "--round", "3", "shot", "--json")
            self.assertIn("WARNING: PID 202", errors.getvalue())
            self.assertEqual(errors.getvalue().count("WARNING"), 1)
            select.reset_mock()
            totals = invoke("metrics", "stop", "--scope", "workspace")
            select.assert_not_called()
            self.assertEqual(totals["pids"], [101, 202])
            self.assertEqual(totals["frames"], 2)
            self.assertEqual(totals["invocations"], 2)
            self.assertEqual(pw.metrics_command(session, "stop")["frames"], 1)
