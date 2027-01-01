# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""The interruption trial's own checks, on made-up stores: a wrong recovery must fail them."""
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from cli import clips
from tests import exit_trial, interruption_trial as trial
from tests.test_clips import recovered

ROOT = trial.ROOT


class InterruptionTrial(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Path(temp.name).resolve() / "Interrupt-test"
        self.clips = self.store / "PawnWire/Clips"
        self.clips.mkdir(parents=True)
        shutil.copytree(ROOT / "tests/fixtures/Clips" / trial.SEED, self.clips / trial.SEED)

    def clip(self, folder, kind):
        m = recovered(folder, source="f9" if kind == "save" else kind, press="verified", origin=6 if kind == "history" else 0)
        if kind == "save":
            for key in ("recovery", "recovered_utc", "ended_early"):
                del m[key]
            m.update(schema=4, saved_utc="2027-01-01T12:00:00Z", sample_p95_us=1, sample_peak_us=1)
            (folder / "manifest.json").write_text(json.dumps(m))
        if kind == "manual":
            block = next(n for n, b in enumerate(m["blocks"]) if b["track"] == "fx")
            m["recovery"]["evidence"]["recent"] = [dict(seq=11, s=27.3, track="fx", event="activated", block=block)]
            (folder / "manifest.json").write_text(json.dumps(m))
        (folder / "shared.json").unlink()
        return m

    def killed(self):
        """A store as the panel editor leaves it, when all went well."""
        done, lines, ids = {}, [], []
        for number, (phase, kinds) in enumerate(trial.PHASES.items()):
            # The recording starts just after the cut at 100 s. What the history keeps starts with the one at 106 s.
            notes, record = ["cut 99.999990", "cut 106.000000"], dict(kinds={}, expect={}, files={})
            expect = []
            for other, kind in enumerate(kinds):
                clip = f"{number}{other}".rjust(16, "a")
                m = self.clip(self.clips / clip, kind)
                through = 34_390_000 if kind == "history" else 28_390_000
                record["kinds"][kind] = clip
                if kind == "save":
                    record["files"][f"{clip}/{kinds[kind]}"] = trial.inventory(self.clips / clip)["manifest.json"]
                else:
                    end = 100 + through / 1e6
                    record["expect"][kind] = (clip, through, end, 100)
                    expect.append(f"expect {kind} {clip} {through} {end:.6f} 100.000000")
                lines.append(f"Killed check {clip} state=2 press=0 through={through} "
                             f"action={'finish' if kind == 'save' else 'recover'}")
                ids.append(clip)
                if not other:       # Both recordings of the last phase have the same rows here.
                    rows = [(row["seq"], block["track"]) for block in m["blocks"]
                            for row in clips.read_block(self.clips / clip, block)["rows"]]
                    notes += [f"row {seq} 0 {track}" for seq, track in sorted(rows)]
            # The history has one block more than the recording here. The rows after an end were lost with the process.
            notes += ["cut 128.390000", "ready", "row 900 2 motion", "cut 134.390000", *expect, "row 901 0 motion"]
            (self.store / f"witness-{phase}.txt").write_text("\n".join(notes) + "\nrow 9")
            done[phase] = record
        torn = done["PauseBeforePublish"]["kinds"]["save"]
        self.clip(self.store / "Torn/PawnWire/Clips" / torn, "f9")
        lines += [f"Killed found {','.join(ids)}", f"Torn found {torn}",
                  f"Torn check {torn} state=2 press=1 through=28390000 action=recover"]
        (self.store / "trial.json").write_text(json.dumps(done))
        self.log = self.store / "panel.log"
        self.log.write_text("".join(f"[1] LogTemp: Display: PW_KILLED {line}\n" for line in lines))
        return done

    def verify(self, readers=()):
        # `own` needs rows of one view only. The rows here belong to both, which `compare` is tested for below.
        real = trial.compare
        with patch.object(trial, "compare", lambda *a: real(*a) or {1}), patch("builtins.print"):
            trial.verify(self.store, self.log, readers)

    def test_a_good_store_passes_with_both_readers(self):
        self.killed()
        staged = self.store / "Reader/cli"
        staged.mkdir(parents=True)
        for name, to in (("clips", "pw"), ("drafts", "drafts"), ("input_rules", "input_rules")):
            shutil.copy(ROOT / f"cli/{name}.py", staged / f"{to}.py")
        self.verify([staged / "pw.py", ROOT / "cli/pw.py"])
        self.assertFalse(list(self.clips.glob("a*/shared.json")), "its own grants must go")
        with patch.object(trial, "read", return_value=0), self.assertRaisesRegex(RuntimeError, "no recovered clip named"):
            self.verify([ROOT / "cli/pw.py"])

    def test_rows_lost_at_an_edge_fail(self):
        lost = "".join(f"row {n} VIEW motion\n" for n in range(200, 400))
        for phase, cut, view, kind in (("DuringTail", "cut 128.390000", 0, "f9"), ("Record", "cut 128.390000", 2, "manual"),
                                       ("Record", "cut 134.390000", 1, "history"), ("Record", "cut 106.000000", 2, "manual"),
                                       ("PauseAfterPublish", "cut 128.390000", 0, "save")):
            with self.subTest(kind, cut=cut):
                shutil.rmtree(self.store)
                self.setUp()
                self.killed()
                path = self.store / f"witness-{phase}.txt"
                text = path.read_text()
                self.assertEqual(text.count(cut + "\n"), 1)
                path.write_text(text.replace(cut + "\n", lost.replace("VIEW", str(view)) + cut + "\n"))
                with self.assertRaisesRegex(RuntimeError, f"{phase} {kind} .*missing .'motion': 200"):
                    self.verify()

    def test_wrong_results_fail(self):
        def witness(phase, change):
            path = self.store / f"witness-{phase}.txt"
            path.write_text(change(path.read_text()))

        def log(old, new):
            text = self.log.read_text()
            self.assertIn(old, text)
            self.log.write_text(text.replace(old, new))

        f9, save, both = "a" * 14 + "10", "a" * 14 + "20", "a" * 14 + "41"
        cases = {
            "nobody witnessed": lambda: witness("DuringTail", lambda t: t.replace("row 8 0 actions", "row 8 0 anim")),
            "witnessed rows are missing": lambda: witness("Record", lambda t: t.replace("row 9 0 anim", "row 9 2 anim")),
            "instead of": lambda: log(f"{f9} state=2 press=0 through=28390000", f"{f9} state=2 press=0 through=26390000"),
            "found": lambda: log("Torn found ", "Torn found x"),
            "another manifest": lambda: (self.clips / save / "manifest.json").write_text(
                (self.clips / save / "manifest.json").read_text() + " "),
            "files of": lambda: (self.clips / both / "journal.bin").write_bytes(b"x"),
            "existing clip changed": lambda: (self.clips / trial.SEED / "00001.json").write_text("{}"),
            "appeared or went": lambda: (self.clips / ("b" * 16)).mkdir(),
            "counted as a finished save": lambda: log("press=1 through=28390000 action=recover",
                                                      "press=1 through=28390000 action=finish"),
        }
        # The history of the last phase keeps row 9, which its witness then gives to the recording alone.
        for problem, change in cases.items():
            with self.subTest(problem):
                shutil.rmtree(self.store)
                self.setUp()
                self.killed()
                change()
                expected = "nobody witnessed" if problem == "witnessed rows are missing" else problem
                with self.assertRaisesRegex(RuntimeError, expected):
                    self.verify()

    def test_rows_are_compared_by_view(self):
        seen = trial.witness("cut 9\nrow 1 0 motion\nrow 2 1 motion\nrow 3 2 motion\nrow 4 0 objects\nrow 5 0 motion\ncut 10\n"
                             "row 6 0 motion\ncut 11\nready\nexpect manual ab 1 10 9\nexpect history cd 1 10.000002 9\n"
                             "expect f9 ef 1 10.1 9\n")
        whole = trial.span("manual", seen, 0, "")
        self.assertEqual((whole, trial.span("history", seen, 0, ""), trial.span("save", seen, 0, "")), ((1, 1), (1, 1), (None, 2)))
        for kind, retained in (("f9", 0), ("history", .5)):
            with self.assertRaisesRegex(RuntimeError, "no cut at"):
                trial.span(kind, seen, retained, "")
        row = lambda *ids: [("motion", dict(seq=n)) for n in ids]
        self.assertEqual(trial.compare("manual", row(1, 3, 5), seen, {}, "", whole), {3})
        self.assertEqual(trial.compare("history", row(1, 2, 5), seen, {}, "", whole), {2})
        self.assertEqual(trial.compare("manual", row(1, 5), seen, {"motion": 1}, "", whole), set(), "a gap the clip reports")
        self.assertEqual(trial.compare("history", row(1, 2), seen, {"motion": 1}, "", whole), {2}, "also at the end")
        self.assertEqual(trial.compare("save", row(2, 5), seen, {}, "", (None, 1)), {2}, "F9 may start later")
        for kind, ids, problem in (("manual", (1, 2, 5), "nobody witnessed"), ("manual", (1, 5), "missing"),
                                   ("history", (1, 2), "missing"), ("manual", (3, 5), "missing"),
                                   ("history", (1, 1), "IDs"), ("history", (), "0 rows")):
            with self.assertRaisesRegex(RuntimeError, problem):
                trial.compare(kind, row(*ids), seen, {}, "", whole)

    def test_a_cut_line_and_a_failure_of_the_witness(self):
        seen = trial.witness("row 1 0 motion\nbeat 7\ncut 12.5\nexpect f9 ab 300 12.5 12.4997\nheld\nbeat 1")
        self.assertEqual((seen["beats"], seen["cuts"], seen["expect"], seen["marks"]), (7, [12.5], {"f9": ("ab", 300, 12.5, 12.4997)}, {"held"}))
        with self.assertRaisesRegex(RuntimeError, "failed recording"):
            trial.witness("failed recording\n")

    def test_what_a_held_process_must_leave(self):
        folder = self.clips / ("c" * 16)
        folder.mkdir()
        (folder / "journal.bin").write_bytes(b"x")
        hold = f"PW_KILL hold PauseBeforePublish {folder.name}"
        with patch.object(trial, "leased", return_value=True):
            with self.assertRaisesRegex(RuntimeError, "holds"):       # No manifest yet: held too early.
                trial.left("PauseBeforePublish", self.clips, [folder.name], dict(expect={}), hold)
            (folder / "manifest.json.part").write_text("{}")
            self.assertEqual(trial.left("PauseBeforePublish", self.clips, [folder.name], dict(expect={}), hold),
                             {"save": folder.name})
            with self.assertRaisesRegex(RuntimeError, "recordings"):
                trial.left("Unsaved", self.clips, [folder.name], dict(expect={}), "")
        with self.assertRaisesRegex(RuntimeError, "nobody holds"):
            trial.left("PauseBeforePublish", self.clips, [folder.name], dict(expect={}), hold)

    @unittest.skipUnless(os.name == "nt", "Windows sharing")
    def test_a_lease_is_seen(self):
        import ctypes
        path = self.store / "journal.bin"
        path.write_bytes(b"x")
        self.assertFalse(trial.leased(path))
        create = ctypes.windll.kernel32.CreateFileW
        create.restype = ctypes.c_void_p
        handle = create(str(path), 0xC0000000, 1, None, 3, 0, None)     # Read and write, lets others read.
        try:
            self.assertTrue(trial.leased(path))
        finally:
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(handle))
        self.assertEqual(path.read_bytes(), b"x")

    def test_an_upload_is_seen(self):
        log = self.store / "Saved/Logs/CrashReportClient.log"
        log.parent.mkdir(parents=True)
        log.write_text("nothing")
        self.assertEqual(trial.sent([self.store, self.store / "none"], 0), [])
        log.write_text("CompressAndSendData have 3 pending files")
        self.assertEqual(trial.sent([self.store], 0), [log])
        self.assertEqual(trial.sent([self.store], log.stat().st_mtime + 1), [])

    def test_a_map_change_is_judged(self):
        good = ["copy made=1", "copy travelled old=1 protecting=1", "copy expired left=0 new=1 seconds=31",
                "copy ended left=0 protecting=1"]
        self.assertEqual(exit_trial.check_travel(good, "", []), dict(expired_s=31))
        for number, bad in ((0, "copy made=0"), (1, "copy travelled old=0 protecting=1"), (3, "copy ended left=1 protecting=1"),
                            (2, "copy expired left=1 new=1 seconds=46"), (2, "copy expired left=0 new=1 seconds=2")):
            lines = list(good)
            lines[number] = bad
            with self.assertRaises(RuntimeError):
                exit_trial.check_travel(lines, "", [])
        with self.assertRaises(RuntimeError):
            exit_trial.check_travel(good, "", ["left"])

    def test_the_torn_copy_leaves_the_original(self):
        clip = "d" * 16
        folder = self.clips / clip
        folder.mkdir()
        (folder / "journal.bin").write_bytes(b"12345")
        trial.tear(self.store, dict(kinds=dict(save=clip)))
        self.assertEqual((folder / "journal.bin").read_bytes(), b"12345")
        self.assertEqual((self.store / "Torn/PawnWire/Clips" / clip / "journal.bin").read_bytes(), b"1234")


if __name__ == "__main__":
    unittest.main()
