# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
import io
import unittest
from contextlib import redirect_stderr
from unittest.mock import Mock

from cli import pw
from tests.host import single_submission


class DiscoveryInputs(unittest.TestCase):
    def batch(self, *words):
        state = dict(status="ok", target="t", capabilities=dict(discovery=True, probe=True),
                     actions=[dict(name="IA_MouseLook", handle="look"), dict(name="Move", handle="move")])
        batch = single_submission(state, pw.parse(["--world", "world", *words]))
        self.assertEqual(batch["expected_world"], "world")
        self.assertEqual(batch["target"], "t")
        self.assertTrue(batch["probe"])
        self.assertEqual(batch["delta"], "full")
        return batch["steps"]

    def test_standalone_uses_one_guarded_batch(self):
        for words in (["key", "G"], ["do", "Move"], ["mouse", "2", "1"], ["stroke", "2,1,4"]):
            steps = self.batch(*words, "--observe")
            self.assertEqual([s["cmd"] for s in steps], [words[0], "wait"])
            self.assertNotIn("expected_world", steps[0])

    def test_recover_after_release(self):
        steps = self.batch("stroke", "--restore-view", "--hold", "LeftMouseButton", "--", "-2,0,4")
        self.assertEqual(steps[0]["key"], "LeftMouseButton")
        self.assertEqual(steps[0]["stroke"], [-2, 0]*4)
        self.assertEqual((steps[1]["actor"], steps[1]["view"]), ("@view", "restore"))
        self.assertNotIn("move", steps[1])

    def test_screen_selection(self):
        center = pw.mesh_argument(pw.parse(["track", "--under-crosshair"]).mesh)["find"]
        self.assertEqual((center["screen_x"], center["screen_y"], center["radius"]), (.5, .5, 0))
        result = pw.find_filter(pw.parse(["find", "--screen", ".1,.2", "--changed", "--radius", ".15"]))
        self.assertTrue(result["changed"])
        self.assertEqual(result["radius"], .15)
        for args in (["--radius", "1"], ["--screen", "nan,.2"], ["--screen", "1.1,0"],
                     ["--screen-center", "--nearest"], ["--screen", ".7"]):
            with self.assertRaises(pw.WireError):
                pw.find_filter(pw.parse(["find", *args]))

    def test_stale_target_blocks_observation(self):
        call = Mock(return_value=dict(status="ok", target="different"))
        result = pw.execute(call, pw.parse(["key", "G", "--observe", "--target", "pinned"]))
        self.assertEqual(result["status"], "stale_target")
        call.assert_called_once_with("describe")

    def test_reject_ambiguous_syntax(self):
        for words in (["view", "restore", "x;key"], ["track", "--under-crosshair", "--last"],
                      ["stroke", "2,1,3", "--restore-view", "--look", "x;key G"]):
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                pw.parse(words)
