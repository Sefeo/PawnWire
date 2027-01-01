# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""The pass rules of the long run and of the frame cost's history mode, without an editor."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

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

    def test_older_clips_of_the_cost_store_are_not_the_trials_own(self):
        folder = self.saved("Lite", peers=5)
        recorder_blocks.older_clips(folder / "store", clips=2, files=3, size=10)
        made = sorted((folder / "store/PawnWire/Clips").glob(recorder_blocks.FIXTURE + "*"))
        self.assertEqual([len(list(clip.iterdir())) for clip in made], [3, 3])
        self.assertEqual(recorder_blocks.history_of(folder), "Lite")
        self.assertEqual([clip["counts"] for clip in recorder_blocks.manifests(folder)], [{"peers": 5}])


class Safety(unittest.TestCase):
    """Frames of a copy which gets a block every two seconds and commits it three frames later."""
    HZ = 30

    def frames(self, seconds=130, late=3, **last):
        rows, through, written = [], 0, 0
        for n in range(seconds * self.HZ):
            now = n * 1_000_000 // self.HZ
            jobs = n // (2 * self.HZ)
            if jobs and n % (2 * self.HZ) == late:
                through, written = jobs * 2_000_000, written + 1
            rows.append(dict(jobs=jobs, now_us=now, through_us=through, written=written, retired=max(0, written - 15),
                             stored=1 << 20, drops=0, skipped=0, failed=0, conflicts=0, write_ms=2.0, retire_ms=1.0))
        rows[-1].update(last)
        return rows

    def test_a_copy_which_keeps_up_passes(self):
        copy = recorder_blocks.unbroken(self.frames())
        self.assertEqual(recorder_blocks.misses(copy), [])
        self.assertEqual((copy["commit_p95_s"], copy["commits"]), (0.1, 64))
        self.assertAlmostEqual(copy["lag_max_s"], 2.067, places=3)

    def test_each_limit_fails_on_its_own(self):
        for words, rows in (("shorter than two minutes", self.frames(seconds=100)), ("dropped rows", self.frames(drops=1)),
                            ("skipped blocks", self.frames(skipped=3)), ("failed copy", self.frames(failed=1)),
                            ("history files", self.frames(stored=(32 << 20) + 1))):
            with self.subTest(words):
                self.assertEqual(recorder_blocks.misses(recorder_blocks.unbroken(rows)), [words])
        growing = self.frames()
        for n, row in enumerate(growing):
            if row["through_us"]:
                row["through_us"] = max(1, row["through_us"] - n * 150)
        self.assertEqual(recorder_blocks.misses(recorder_blocks.unbroken(growing)), ["growing lag"])
        good = recorder_blocks.unbroken(self.frames())
        self.assertEqual(recorder_blocks.misses(dict(good, commit_p95_s=2.0)), ["commit time"])
        self.assertEqual(recorder_blocks.misses(dict(good, lag_max_s=4.001)), ["lag"])

    def test_a_copy_which_is_not_written_is_no_result(self):
        idle = [dict(row, jobs=0, through_us=0, written=0) for row in self.frames()]
        with self.assertRaisesRegex(ValueError, "no result"):
            recorder_blocks.unbroken(idle)

    def test_every_block_has_to_prove_its_side(self):
        def block(phase, half, on, commits):
            return [dict(phase=phase, pair=0, half=half, step=step, on=on, jobs=commits * (step > 100), retired=0,
                         written=commits * (step > 100), through_us=1 + commits * (step > 100)) for step in range(180)]
        off = block(recorder_blocks.CONTROL, 0, 0, 0) + block(recorder_blocks.CONTROL, 1, 0, 0)
        good = off + block(recorder_blocks.MEASURE, 0, 1, 1) + block(recorder_blocks.MEASURE, 1, 0, 0)
        recorder_blocks.proof(good)
        memory = [dict(r, phase=1, step=i, on=1, retired=i // 180)
                  for i, r in enumerate(self.frames(seconds=16))]
        rows = memory + [dict(r, jobs=r["jobs"] + memory[-1]["jobs"], written=r["written"] + memory[-1]["written"],
                              failed=0, skipped=0) for r in good]
        self.assertEqual(recorder_blocks.treatment(rows, 1, 1), memory)
        for bad in (memory, memory + good[360:], rows[:-1], rows[:500] + rows[501:],
                    [dict(r, retired=2) for r in rows]):
            with self.assertRaises(ValueError):
                recorder_blocks.treatment(bad, 1, 1)
        for words, rows in (("nothing was committed", off + block(recorder_blocks.MEASURE, 0, 1, 0)),
                            ("the copy changed", off + block(recorder_blocks.MEASURE, 0, 0, 1))):
            with self.subTest(words), self.assertRaisesRegex(ValueError, words):
                recorder_blocks.proof(rows)


    def test_final_safety_job_cannot_fail_in_control_unnoticed(self):
        memory = [dict(r, phase=1, step=i, on=1, retired=i // 180)
                  for i, r in enumerate(self.frames(seconds=16))]
        last = memory[-1]
        control = [dict(last, phase=2, pair=0, half=half, step=i, on=0, skipped=int(half or i >= 10))
                   for half in range(2) for i in range(180)]
        measure = [dict(r, phase=3, on=r["half"]) for r in control]
        rows = memory + control + measure
        with self.assertRaisesRegex(ValueError, "counters changed"):
            recorder_blocks.treatment(rows, 1, 1)
        last["jobs"] += 1
        with self.assertRaisesRegex(ValueError, "unsettled"):
            recorder_blocks.treatment(rows, 1, 1)

    def test_both_saves_need_published_data(self):
        with TemporaryDirectory() as root:
            folder = Path(root)
            for n in range(2):
                path = folder / "store/PawnWire/Clips" / str(n)
                path.mkdir(parents=True)
                manifest = path / "manifest.json"
                manifest.write_text(json.dumps(dict(mode="Lite", schema=4, drops=0)))
                with self.assertRaises(ValueError):
                    recorder_blocks.check_saves(folder)
                (path / "blocks.bin").write_bytes(b"data")
            recorder_blocks.check_saves(folder)
            manifest.write_text(json.dumps(dict(mode="Lite", schema=4, drops=1)))
            with self.assertRaises(ValueError):
                recorder_blocks.check_saves(folder)

    def test_pilot_deadlines(self):
        path = Mock()
        editor = Mock()
        editor.poll.return_value = None
        for log, times, expected in (("", [0, 91], 90), ("PW_BLOCKS safety=1 pilot=1", [0, 1, 1, 62], 60)):
            path.read_text.return_value = log
            with patch.object(recorder_blocks.time, "monotonic", side_effect=times):
                with self.assertRaises(recorder_blocks.subprocess.TimeoutExpired) as caught:
                    recorder_blocks.pilot_wait(editor, path)
                self.assertEqual(caught.exception.timeout, expected)


if __name__ == "__main__":
    unittest.main()
