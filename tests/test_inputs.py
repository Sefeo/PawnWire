# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
from contextlib import redirect_stderr
import io
import unittest
from unittest.mock import Mock

from cli import pw
from tests.host import action_host, single_submission


class Inputs(unittest.TestCase):
    example = "inputs --ticks 36 --button Gamepad_LeftShoulder --axis Gamepad_LeftY=0.8 --axis Gamepad_RightX=-0.6@6+20"

    def test_same_schedule_in_plan_and_standalone(self):
        state = action_host(inputs=True)
        direct = single_submission(state, pw.parse(self.example.split()), expected="inputs")
        plan = single_submission(state, pw.parse(["plan", "key W; " + self.example]))
        row = plan["steps"][1]
        self.assertEqual((row["cmd"], row["test"], row["ticks"]), ("inputs", "inputs", 36))
        self.assertEqual(direct["controls"], row["controls"])
        self.assertEqual(row["controls"][-1], dict(key="Gamepad_RightX", start=6, ticks=20, value=-.6))
        self.assertEqual(row["controls"][0], dict(key="Gamepad_LeftShoulder", start=0, ticks=36))

    def test_refuse_old_host_before_first_key(self):
        call = Mock(return_value=action_host())
        with self.assertRaisesRegex(pw.WireError, "updated"):
            pw.execute(call, pw.parse(["plan", "key W; " + self.example]))
        call.assert_called_once_with("describe")

    def test_boundaries(self):
        args = pw.parse("inputs --ticks 300 --button W@0+1 --button W@1+299 --axis Gamepad_LeftTriggerAxis=1".split())
        self.assertEqual(len(args.controls), 3)
        with self.assertRaisesRegex(pw.WireError, "engine plan"):
            pw._compile_plan(pw.parse(["plan", "--client", self.example]))

    def test_malformed_intervals(self):
        for suffix in ("--ticks 0 --button W", "--ticks 301 --button W", "--ticks 3.5 --button W", "--ticks 1",
                       "--seconds 1 --button W", "--ticks 6 --button W@5+2", "--ticks 6 --button E@2+0",
                       "--ticks 2 --button W --timeout nan", "--ticks 3 --ticks 4 --button W",
                       "--ticks 3 --button W --timeout 31", "--ticks 3 --button Gamepad_LeftTrigger",
                       "--ticks 6 --button W --button W@3+1", "--ticks 1 --button F9",
                       "--ticks 1 --button Gamepad_RightTrigger", "--ticks 1 --axis Gamepad_RightTriggerAxis=-0.1",
                       "--ticks 1 --axis Gamepad_Left2D=1", "--ticks 1 --axis Gamepad_RightY=nan",
                       "--ticks 1 --axis Gamepad_RightY=1.01", "--ticks 1 --button W=0",
                       "--ticks 17 " + " ".join(f"--button W@{i}+1" for i in range(17))):
            with self.subTest(suffix=suffix), redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
                pw.parse(["inputs", *suffix.split()])
            if "--seconds" in suffix:
                self.assertIn("6 through 25", err.getvalue())
