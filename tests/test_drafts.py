# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from cli import clips, drafts, pw, scenarios
from tests import test_clips


class Drafts(unittest.TestCase):
    block = test_clips.Offline.block

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "PawnWire/Clips"
        self.key = "0123456789abcdef"
        self.folder = self.root / self.key
        self.folder.mkdir(parents=True)
        self.output = self.base / "use.pwdraft.json"
        self.share = self.folder / "shared.json"
        self.grant("")
        self.meta = dict(schema=1, project="WireTest", map="UEDPIE_0_Level", id=self.key, mode="Full",
                         duration=2, drops=0, counts=dict(keys=2, adapters=2), blocks=[], viewport_keys=True,
                         highlights=[dict(key="SECRET")])
        self.down = dict(t=.4, tick=4, seq=2, event="down", source="viewport", key="F")
        self.up = dict(self.down, t=.7, tick=7, seq=4, event="up")

    def grant(self, exclude):
        self.share.write_text(json.dumps(dict(note="SECRET", revision="test", exclude=exclude)))

    def save(self, keys=None):
        def sample(n, tick, value):
            return dict(t=tick/10, tick=tick, seq=n, source="adapter", event="fact",
                        data=dict(name="shop.use", world="w", pawn="p", peer="standalone",
                                  schema="uses:number", version=1, fields=dict(uses=value)))
        self.block("adapters", 0, [sample(1, 2, 0), sample(3, 5, 2)])
        self.block("keys", 0, keys or [self.down, self.up], possession=1, body_kind="character")
        (self.folder / "manifest.json").write_text(json.dumps(self.meta))

    def draft(self, *options):
        return clips.execute(pw.parse(["clip", "draft", self.key, "--output", str(self.output), *options]), self.root)

    def test_draft_preserves_evidence_without_learning_fault(self):
        self.save()
        self.assertEqual(self.draft()["issues"], [])
        doc = json.loads(self.output.read_bytes())
        self.assertEqual(doc["map"], "Level")
        self.assertEqual(doc["presses"][0]["ticks"], 3)
        self.assertEqual(doc["start_samples"]["shop.use"]["fields"], dict(uses=0))
        self.assertEqual(doc["check_candidates"], [dict(event="e3", field="uses", fact="shop.use",
                                                        observed=2, expected=None, op=None, tick=5, before_last_press=False)])
        with self.assertRaises(FileExistsError):
            self.draft()
        renamed = self.output.rename(self.base / "renamed.pw.json")
        with self.assertRaisesRegex(ValueError, "not_a_case"):
            scenarios.load_case(renamed)

    def test_exclusions_do_not_read_payload_or_highlights(self):
        self.grant("keys,adapters")
        self.save()
        for path in self.folder.glob("0*.json"):
            path.write_text("damaged")
        self.assertIn("keys_excluded", self.draft()["issues"])
        self.assertNotIn("SECRET", self.output.read_text())

    def test_changed_policy_aborts_before_write(self):
        self.save()
        original = drafts.window

        def revoke(*args):
            result = original(*args)
            self.grant("keys")
            return result

        with patch.object(drafts, "window", revoke), self.assertRaisesRegex(ValueError, "sharing changed"):
            self.draft()
        self.assertFalse(self.output.exists())

    def test_corrupt(self):
        self.save()
        (self.folder / "00001.json").write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "damaged"):
            self.draft()
        self.assertFalse(self.output.exists())

    def test_partial(self):
        self.save()
        self.assertIn("unpaired_key", self.draft("--from", ".5")["issues"])

    def test_held_across_cut(self):
        self.save([dict(self.down, t=.1, tick=1, seq=5, key="W"), self.down, self.up])
        self.assertIn("held_at_boundary", self.draft("--from", ".15")["issues"])

    def test_stick_across_cut_and_neutral_control(self):
        axis = dict(self.down, event="axis", key="Gamepad_LeftX", value=.8, t=.05, tick=0, seq=5)
        self.save([axis, dict(axis, t=.12, tick=1, seq=6, value=0), self.down, self.up])
        self.assertIn("held_at_boundary", self.draft("--from", ".1")["issues"])
        self.output = self.base / "neutral.pwdraft.json"
        self.assertEqual(self.draft("--from", ".15")["issues"], [])

    def test_wrong_world(self):
        self.meta["world"] = "other"
        self.save()
        self.assertIn("unresolved_fact", self.draft()["issues"])

    def test_invalid_block_time(self):
        self.save([self.down, dict(self.up, t=3)])
        with self.assertRaisesRegex(ValueError, "outside its block"):
            self.draft()

    def test_schema_two(self):
        self.meta["schema"] = 2
        self.save()
        self.assertEqual(self.draft()["issues"], [])

    def test_overlapping_and_loss(self):
        self.meta["drops"] = 1
        self.save([self.down, dict(self.down, t=.45, seq=6, key="K"), self.up])
        issues = self.draft()["issues"]
        self.assertTrue({"overlapping_keys", "lost_or_unknown_rows"} <= set(issues))

    def test_one_tick_roll(self):
        self.save([self.down, dict(self.down, t=.6, tick=6, seq=6, key="K"), self.up,
                   dict(self.up, t=.9, tick=9, seq=7, key="K")])
        self.assertIn("overlapping_keys", self.draft()["issues"])
        doc = json.loads(self.output.read_bytes())
        a, b = doc["presses"]
        self.assertEqual((a["up"]["seconds"], b["down"]["seconds"]), (.7, .6))
        self.assertEqual(a["up"]["tick"]-b["down"]["tick"], 1)
        doc.update(issues=[], review=[])
        with self.assertRaisesRegex(ValueError, "overlapping_keys"):
            scenarios.guarded.promote(doc)

    def test_fractional_sibling_does_not_erase_integer_guard(self):
        def fact(n):
            return dict(track="adapters", source="adapter", event="fact", tick=n, t=n/10, seq=n,
                        data=dict(name="shop.use", peer="standalone", pawn="p", world="w", version=1,
                                  schema="uses:number,progress:number", fields=dict(uses=n, progress=.5)))
        issues = set()
        first = dict(tick=2, seconds=.2, event="e2")
        start, changes = drafts.facts([fact(1), fact(3)], first, first, "w", issues)
        self.assertEqual(issues, {"float_fact_requires_review"})
        self.assertEqual(start["shop.use"]["fields"], {"uses": 1})
        self.assertEqual([c["field"] for c in changes], ["uses"])

    def test_review(self):
        self.save()
        self.draft()
        doc = json.loads(self.output.read_bytes())
        doc.update(package="/Game/Level", review=[])
        doc["check_candidates"][0].update(op="==", expected=1)
        self.output.write_text(json.dumps(doc))
        case = self.base / "use.pw.json"
        command = [sys.executable, "-B", "-m", "cli.pw", "review", str(self.output), "--output", str(case)]
        result = subprocess.run(command, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(scenarios.load_case(case)["checks"], [["result1.uses", "==", 1]])
        self.assertNotEqual(subprocess.run(command, capture_output=True, timeout=10).returncode, 0)
        doc["start_samples"]["shop.use"]["fields"]["uses"] = .25
        with self.assertRaisesRegex(ValueError, "floats"):
            scenarios.guarded.promote(doc)

    @unittest.skipUnless(shutil.which("powershell.exe"), "requires Windows PowerShell")
    def test_staged_reader(self):
        self.save()
        stage = Path(__file__).resolve().parents[1] / "install/Stage-Reader.ps1"
        reader = self.base / "reader"
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-File", str(stage), "-Destination", str(reader)], check=True, timeout=30)
        result = subprocess.run([sys.executable, "-B", "cli/pw.py", "clip", "draft", self.key,
                                 "--output", str(self.output), "--json"], cwd=reader, timeout=10,
                                env=dict(os.environ, LOCALAPPDATA=str(self.base)), capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["presses"], 1)
        result = subprocess.run([sys.executable, "-B", "cli/pw.py", "review"], cwd=reader,
                                timeout=10, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn(b"requires the full PawnWire CLI", result.stderr)
