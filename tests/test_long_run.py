# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""The pass rules of the long run and of the frame cost's history mode, without an editor."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tests import long_run, recorder_blocks


def clip(**changes):
    return dict(dict(mode="Full", duration_s=600.0, history_reason="", loss_reasons={}, drops=0, ended_early=None,
                     opens=True, marks_expected=3, marks_missing=[], rows_per_second=300.0), **changes)


def report(*clips, **changes):
    return dict(dict(seconds=600, peak_tagged_mib=5.0, peak_admission_mib=40.0, clips=list(clips),
                     draft_issues=["multiplayer"]), **changes)


class LongRun(unittest.TestCase):
    def test_a_full_run_passes(self):
        self.assertEqual(long_run.failures(report(clip(), clip(marks_expected=4))), [])

    def test_each_rule_fails_on_its_own(self):
        for words, changed in (
                ("memory reached", report(clip(), peak_admission_mib=64.0)),
                ("was not measured", report(clip(), peak_tagged_mib=0)),
                ("is Lite history", report(clip(mode="Lite"))),
                ("kept 500", report(clip(duration_s=500))),
                ("Memory cap", report(clip(history_reason="Memory cap"))),
                ("1 dropped", report(clip(drops=1))),
                ("ended early: memory", report(clip(ended_early="memory"))),
                ("did not open", report(clip(opens=False))),
                ("known marks", report(clip(marks_missing=[10.0]))),
                ("known marks", report(clip(marks_expected=2))),
                ("rows a second", report(clip(rows_per_second=292.9))),
                ("multiplayer", report(clip(), draft_issues=[]))):
            with self.subTest(words):
                found = long_run.failures(changed)
                self.assertEqual(len(found), 1, found)
                self.assertIn(words, found[0])

    def test_an_untracked_run_is_judged_on_everything_but_the_tagged_peak(self):
        bare = dict(untracked=True, peak_tagged_mib=None)
        self.assertEqual(long_run.failures(report(clip(), **bare)), [])
        for words, changed in (("memory reached", report(clip(), peak_admission_mib=64.0, **bare)),
                               ("was not measured", report(clip(), peak_admission_mib=0, **bare)),
                               ("1 dropped", report(clip(drops=1), **bare))):
            with self.subTest(words):
                found = long_run.failures(changed)
                self.assertEqual(len(found), 1, found)
                self.assertIn(words, found[0])

    def test_a_run_is_judged_only_as_it_ran(self):
        log = ("PW_LONG start seconds=600 reports=4\nPW_LONG done saves=2 peak=0 budget=1\n"
               "Result={Success} Name={RecorderPeers}\n")
        with TemporaryDirectory() as folder:
            for untracked, text, words in ((False, log, "tracking was off"),
                                           (True, "LLM enabled\n" + log, "tracking was on")):
                (Path(folder) / "run.log").write_text(text, encoding="utf-8")
                with self.subTest(words), self.assertRaisesRegex(ValueError, words):
                    long_run.judge(Path(folder), untracked)

    def test_any_lost_row_fails_whatever_the_reason_reads(self):
        # recording_limit is what the memory limit writes. The clean twin is test_a_full_run_passes.
        for reason in ("recording_limit", "block_bytes", "block_rows", "frame_limit", "track_limit"):
            with self.subTest(reason):
                found = long_run.failures(report(clip(loss_reasons={"markers": reason})))
                self.assertEqual(len(found), 1, found)
                self.assertIn(reason, found[0])


class History(unittest.TestCase):
    def saved(self, *modes, **counts):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for number, mode in enumerate(modes):
            path = Path(folder.name) / f"store/PawnWire/Clips/{number}/manifest.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({"mode": mode, "counts": counts}), encoding="utf-8")
        return Path(folder.name)

    def test_full_is_judged_only_when_its_own_rows_were_recorded(self):
        recorder_blocks.full_work(self.saved("Full", "Full", motion=900, actors=40, visuals=12))
        # What the two-client run which was called Full held.
        with self.assertRaisesRegex(ValueError, "no motion, actors, visuals rows"):
            recorder_blocks.judge(self.saved("Full", "Full", peers=2268, markers=1), "Full")
        with self.assertRaisesRegex(ValueError, "no visuals rows"):
            recorder_blocks.full_work(self.saved("Full", motion=900, actors=40))

    def test_the_clips_name_the_history(self):
        for mode in recorder_blocks.LIMITS_MS:
            self.assertEqual(recorder_blocks.history_of(self.saved(mode, mode)), mode)

    def test_no_mode_two_modes_and_a_manual_clip_are_refused(self):
        for modes in ((), ("Lite", "Full"), ("Manual",)):
            with self.subTest(modes), self.assertRaisesRegex(ValueError, "one history mode"):
                recorder_blocks.history_of(self.saved(*modes))

    def test_another_history_than_asked_is_refused(self):
        with self.assertRaisesRegex(ValueError, "recorded Lite history, not Full"):
            recorder_blocks.judge(self.saved("Lite"), "Full")


if __name__ == "__main__":
    unittest.main()
