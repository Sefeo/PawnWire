# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
from contextlib import redirect_stderr
import io
import unittest
from unittest.mock import Mock

from cli import input_rules, pw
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
        args = pw.parse("inputs --ticks 300 --button W@0+1 --button W@2+298 --axis Gamepad_LeftTriggerAxis=1".split())
        self.assertEqual(len(args.controls), 3)
        with self.assertRaisesRegex(pw.WireError, "engine plan"):
            pw._compile_plan(pw.parse(["plan", "--client", self.example]))

    def test_long_holds_get_a_longer_limit(self):
        for ticks, seconds in ((300, 10), (301, 301/24 + 5), (480, 25), (1200, 30)):
            with self.subTest(ticks=ticks):
                args = pw.parse(["inputs", "--ticks", str(ticks), "--button", "W"])
                self.assertEqual((args.controls[0]["ticks"], args.timeout), (ticks, seconds))
                self.assertEqual(input_rules.case_step(f"inputs --ticks {ticks} --button W")[0]["ticks"], ticks)
        self.assertEqual(pw.parse(["inputs", "--ticks", "1200", "--button", "W", "--timeout", "12"]).timeout, 12)
        with self.assertRaises(ValueError):
            input_rules.case_step("inputs --ticks 1201 --button W")
        # One key press keeps its own limit.
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            pw.parse(["key", "W", "--ticks", "301"])

    def test_names_and_touching_intervals(self):
        args = pw.parse("inputs --ticks 6 --button w@0+2 --button leftmousebutton --button LeftControl@1+2 "
                        "--button C@2+2 --button three@3+1".split())
        self.assertEqual([c["key"] for c in args.controls],
                         ["W", "LeftMouseButton", "LeftControl", "C", "Three"])
        axis = pw.parse("inputs --ticks 6 --axis Gamepad_LeftX=1@0+3 --axis Gamepad_LeftX=-1@3+3".split())
        self.assertEqual([c["value"] for c in axis.controls], [1, -1])
        for suffix, why in (("--button W@0+3 --button w@3+3", "at least one tick"),
                            ("--button Escape", "Escape"), ("--button Tilde", "console"),
                            ("--button MouseScrollUp", "wheel"), ("--button LeftCommand", "command"),
                            ("--button F5", "function"), ("--button MouseX", "unsupported"),
                            ("--button AnyKey", "unsupported")):
            with self.subTest(suffix=suffix), redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
                pw.parse(["inputs", "--ticks", "6", *suffix.split()])
            self.assertIn(why, err.getvalue())

    def test_case_steps(self):
        step = "inputs --ticks 20 --button W --button SpaceBar@5+5 --axis Gamepad_RightX=-0.5@2+3"
        self.assertEqual([c["key"] for c in input_rules.case_step(step)], ["W", "SpaceBar", "Gamepad_RightX"])
        for bad in ("inputs --ticks 20", "inputs --ticks 20 --button", "inputs --button W --ticks 20",
                    "inputs --ticks 20 --button W --timeout 3", "inputs --ticks 0 --button W",
                    "inputs --ticks 20 --button=W", "inputs --ticks 20 --button Escape"):
            with self.subTest(step=bad), self.assertRaises(ValueError):
                input_rules.case_step(bad)

    def test_malformed_intervals(self):
        for suffix in ("--ticks 0 --button W", "--ticks 1201 --button W", "--ticks 3.5 --button W", "--ticks 1",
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
