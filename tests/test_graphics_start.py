# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
import unittest

from tests.graphics_start import verdict


class VisibleStart(unittest.TestCase):
    def test_only_a_rendered_survivor_counts(self):
        loaded = "PawnWire: installed=Both mode=Both\n"
        play = "PIE: Play in editor total start time 0.1 seconds.\n"
        self.assertEqual(verdict(loaded + play, True), "clean")
        self.assertEqual(verdict(loaded + play, False), "invalid")
        self.assertEqual(verdict(play, True), "invalid")
        self.assertEqual(verdict(loaded, True), "invalid")
        for loss in ("GPU Crashed or D3D Device Removed", "DXGI_ERROR_DEVICE_HUNG"):
            self.assertEqual(verdict(loaded + loss + play, False), "invalid")
            self.assertEqual(verdict(loaded + play + loss, False), "crash")
            self.assertEqual(verdict(loaded + play + loss, True), "crash")
