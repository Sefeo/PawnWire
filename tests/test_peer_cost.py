# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
import unittest

from tests.peer_cost import check_trajectory, distribution, span_summary


class MatchedFrames(unittest.TestCase):
    def test_timing_and_memory_are_not_workload_identity(self):
        base = [[0]*6 + [i]*18 for i in range(32)]
        actual = [[i]*24 for i in range(32)]
        check_trajectory(base, [r+[1]*7 for r in actual], "Lite")
        check_trajectory(base, actual, "Lite")
        for col in range(6,24):
            actual[30][col] += .001
            with self.assertRaisesRegex(ValueError, "frame 30"):
                check_trajectory(base, [r+[1]*7 for r in actual], "Lite")
            actual[30][col] = 30
        with self.assertRaisesRegex(ValueError, "counts"):
            check_trajectory(base, actual[:-1], "Dense")
        with self.assertRaisesRegex(ValueError, "stationary"):
            check_trajectory(base, [actual[0]]*32, "Sparse")

    def test_worker_is_separate_and_gc_filters_both_frames(self):
        off = [[0]*24 + [1,0,0,0,0,0,gc] for gc in (1,0,0)]
        arm = [[0]*24 + [1,2,3,4,10,20,gc] for gc in (0,1,0)]
        result = span_summary(off, arm)
        self.assertEqual(result["non_gc_pairs"], 1)
        self.assertEqual(result["spans_ms"]["game_total"]["p95"], 10)
        self.assertEqual(result["spans_ms"]["paired_delta_without_gc"]["p95"], 9)
        self.assertEqual(result["worker_elapsed_ms"], 90)
        arm[-1][-1] = 1
        self.assertIsNone(span_summary(off, arm)["spans_ms"]["paired_delta_without_gc"])
        arm[-1][-1] = 2
        with self.assertRaises(ValueError):
            span_summary(off, arm)

    def test_delta_is_paired_before_percentile(self):
        a, b = [1]*90+[2]*10, [2]*10+[1]*90
        self.assertEqual(distribution(a)["p95"], distribution(b)["p95"])
        self.assertEqual(distribution([y-x for x,y in zip(a,b)])["p95"], 1)
