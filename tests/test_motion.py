# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
import unittest
from unittest.mock import Mock, patch

from cli import pw, motion
from tests.host import single_submission


class MotionTests(unittest.TestCase):
    def test_numeric_presets(self):
        with patch("pathlib.Path.read_text", return_value='{"bow":{"speed":7000,"delay_ms":50}}'):
            params = motion.compile_step("engage @x --mode projectile --preset bow --delay-ms 15 --key J".split()).payload
            self.assertEqual(params["speed"], 7000)
            self.assertEqual(params["delay_ms"], 15)
            self.assertEqual(params["name"], "x")
        with patch("pathlib.Path.read_text", return_value='{"bow":{"key":"J"}}'):
            with self.assertRaises(ValueError):
                motion.compile_step("engage @x --key K --preset bow".split())

    def test_preflight(self):
        for args in ("engage @x --mode projectile --key L", "follow @x --gain nan"):
            with self.assertRaises(ValueError):
                motion.compile_step(args.split())

    def test_batch(self):
        state = dict(status="ok", target="a", capabilities=dict(motion=True))
        script = "motion arm rock --class Rock; key Q; await motion @rock --event launch; engage @rock --mode melee --key L"
        batch = single_submission(state, pw.parse(["plan", script]))
        self.assertEqual([s.get("op", s["cmd"]) for s in batch["steps"]], ["arm","key","await","engage"])
        call = Mock(return_value=state)
        with self.assertRaises(pw.WireError):
            pw.execute(call, pw.parse(["plan", script, "--client"]))
        call.assert_not_called()
