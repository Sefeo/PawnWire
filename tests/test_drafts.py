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

    def save(self, keys=None, changes=None):
        def sample(n, tick, value):
            return dict(t=tick/10, tick=tick, seq=n, source="adapter", event="fact",
                        data=dict(name="shop.use", world="w", pawn="p", peer="standalone",
                                  schema="uses:number", version=1, fields=dict(uses=value)))
        facts = [sample(1, 2, 0), *(changes or [sample(3, 5, 2)])]
        self.meta["counts"]["adapters"] = len(facts)
        self.block("adapters", 0, facts)
        self.block("keys", 0, keys or [self.down, self.up], possession=1, body_kind="character")
        (self.folder / "manifest.json").write_text(json.dumps(self.meta))

    def draft(self, *options):
        return clips.execute(pw.parse(["clip", "draft", self.key, "--output", str(self.output), *options]), self.root)

    def test_format4_possession_change(self):
        self.save()
        self.meta["duration"] = 4
        self.block("keys", 2, [dict(self.down,t=2.5,tick=25,seq=5),dict(self.up,t=2.8,tick=28,seq=6)],
                   possession=2, body_kind="character")
        blocks = [test_clips.Offline.packed(self, (self.folder/b["file"]).read_bytes(), b["track"],
                                            b["from"], b["n"], seq=b["first"]) for b in self.meta["blocks"]]
        meta = test_clips.Offline.format4(self, self.key, blocks, pawns=True)
        meta["counts"] = dict(keys=4, adapters=2)
        (self.folder / "manifest.json").write_text(json.dumps(meta))
        self.assertIn("uncertain_possession", self.draft()["issues"])

    def test_draft_preserves_evidence_without_learning_fault(self):
        self.save()
        self.assertEqual(self.draft()["issues"], [])
        doc = json.loads(self.output.read_bytes())
        self.assertEqual(doc["map"], "Level")
        self.assertEqual(doc["presses"][0]["ticks"], 3)
        self.assertEqual(doc["presses"][0]["wait_after"], .25)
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

    def test_mouse_motion_and_resets_between_presses(self):
        rows = []
        for i in range(3):
            tick = 4 + 3*i
            down = dict(self.down, track="keys", t=tick/10, tick=tick, seq=10*i+1)
            rows.extend([down, dict(down, event="axis", key="MouseX", value=1, count=2, seq=10*i+2),
                         dict(down, event="axis", key="MouseY", value=-2, seq=10*i+3),
                         dict(down, event="up", t=(tick+2)/10, tick=tick+2, seq=10*i+4),
                         dict(down, event="reset", source="mapping", t=(tick+2.5)/10, seq=10*i+5)])
        issues = set()
        presses = drafts.presses(rows, issues)
        self.assertEqual([p["down"]["tick"] for p in presses], [4, 7, 10])
        self.assertEqual(issues, {"mouse_motion_not_replayed"})
        self.meta["counts"]["keys"] = 3
        self.save([self.down, dict(self.down, event="axis", key="MouseX", value=1, seq=5), self.up])
        result = self.draft()
        self.assertEqual(result["presses"], 1)
        self.assertEqual(result["issues"], ["mouse_motion_not_replayed"])

    def test_reset_interrupts_only_current_keys(self):
        def read(events):
            issues = set()
            rows = [dict(track="keys", event=edge, key=key, source="viewport", t=i/10, tick=i, seq=i+1)
                    for i, (edge, key) in enumerate(events)]
            return [p["key"] for p in drafts.presses(rows, issues)], issues

        prefix = [("down", "F"), ("up", "F"), ("down", "W"), ("reset", ""), ("reset", "")]
        keys, issues = read(prefix + [("up", "W"), ("down", "F"), ("up", "F")])
        self.assertEqual(keys, ["F", "F"])
        self.assertIn("interrupted_input", issues)
        self.assertNotIn("unpaired_key", issues)
        for tail in [[("down", "W")], [("up", "Q")], [("up", "W"), ("up", "W")]]:
            self.assertIn("unpaired_key", read(prefix + tail)[1])
        self.assertEqual(read(prefix + [("down", "W"), ("up", "W")])[0], ["F", "W"])

    def test_focus_gap_between_presses_still_needs_review(self):
        self.meta["counts"]["keys"] = 4
        self.save([self.down, self.up, dict(self.up, event="reset", source="focus", t=.8, tick=8, seq=5),
                   dict(self.up, event="resume", source="focus", t=.9, tick=9, seq=6)])
        result = self.draft()
        self.assertEqual(result["presses"], 1)
        self.assertEqual(result["issues"], ["input_capture_gap"])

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

    def test_an_axis_without_its_value_is_refused_by_name(self):
        axis = dict(self.down, event="axis", key="Gamepad_LeftX", t=.05, tick=0, seq=5, invalid=["value"])
        self.save([axis, self.down, self.up])
        with self.assertRaisesRegex(ValueError, "invalid axis sample"):
            self.draft("--from", ".1")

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
        self.assertTrue({"unpaired_key", "lost_or_unknown_rows"} <= set(issues))

    def reviewed(self):
        doc = json.loads(self.output.read_bytes())
        doc.update(package="/Game/Level", issues=[], review=[])
        doc["check_candidates"][0].update(op="==", expected=1)
        return doc

    def test_a_key_the_plugin_refuses(self):
        for number, key in enumerate(("F5", "Tilde", "f5")):
            for alone, rows in (
                    (True, [dict(self.down, key=key), dict(self.up, key=key)]),
                    (False, [self.down, dict(self.down, key=key, t=.5, tick=5, seq=5), self.up,
                             dict(self.up, key=key, t=.8, tick=8, seq=6)])):
                with self.subTest(key=key, alone=alone):
                    self.output = self.base / f"{number}{alone}.pwdraft.json"
                    self.meta["blocks"] = []    # Each save appends blocks of its own.
                    self.save(rows)
                    result = self.draft()
                    self.assertIn("unsupported_key", result["issues"])
                    self.assertIn(key, result["fix"])
                    self.assertEqual(result["presses"], 0 if alone else 1)
        # Promotion checks again, so that an edited draft cannot name one.
        self.output, self.meta["blocks"] = self.base / "good.pwdraft.json", []
        self.save([self.down, dict(self.down, t=.5, tick=5, seq=5, key="T"), self.up,
                   dict(self.up, t=.8, tick=8, seq=6, key="T")])
        self.assertEqual(self.draft()["issues"], [])
        for key in ("F", "leftMouseButton"):    # T is the second press.
            doc = self.reviewed()
            doc["presses"][0]["key"] = key
            scenarios.guarded.promote(doc)
        for key in ("F5", "Tilde"):
            for index in (0, 1):
                doc = self.reviewed()
                doc["presses"][index]["key"] = key
                with self.subTest(key=key, index=index), self.assertRaisesRegex(ValueError, f"can press {key}"):
                    scenarios.guarded.promote(doc)
            doc = self.reviewed()
            del doc["presses"][1]
            doc["presses"][0]["key"] = key
            with self.assertRaisesRegex(ValueError, f"can press {key}"):
                scenarios.guarded.promote(doc)

    def test_unsupported_input_keeps_held_keys(self):
        def read(extra):
            rows = [("down", "W"), ("down", "SpaceBar"), *extra, ("up", "SpaceBar"), ("up", "W")]
            issues = set()
            keys = drafts.presses([dict(track="keys", event=edge, key=key, source="viewport", t=i/10, tick=i,
                                        seq=i+1) for i, (edge, key) in enumerate(rows)], issues)
            return sorted(key["key"] for key in keys), issues

        both = ["SpaceBar", "W"]
        self.assertEqual(read([("axis", "Gamepad_LeftX")]), (both, {"stick_motion_not_replayed"}))
        self.assertEqual(read([("down", "MouseScrollUp"), ("axis", "MouseWheelAxis"), ("up", "MouseScrollUp")]),
                         (both, {"wheel_not_replayed"}))
        self.assertEqual(read([("down", "F5"), ("up", "F5")]), (both, {"unsupported_key"}))
        self.assertEqual(read([("down", "Escape"), ("up", "Escape")]), (both, {"unsupported_input_or_reset"}))
        # A reset still ends what was held.
        self.assertEqual(read([("reset", "")]), ([], {"interrupted_input", "missing_input"}))

    def test_a_pause_shows_its_gap(self):
        jump = dict(self.down, t=1.7, tick=17, seq=6, key="SpaceBar")
        self.save([self.down, self.up, jump, dict(jump, t=1.8, tick=18, seq=7, event="up")])
        result = self.draft()
        self.assertEqual(result["issues"], ["review_input_gap"])
        self.assertIn("gap_before", result["fix"])
        doc = json.loads(self.output.read_bytes())
        first, second = doc["presses"]
        self.assertNotIn("gap_before", first)
        self.assertEqual(second["gap_before"], 1.0)
        doc.update(package="/Game/Level", issues=[], review=[])
        doc["check_candidates"][0].update(op="==", expected=1)
        self.assertNotIn("wait 1", scenarios.guarded.promote(doc)["steps"])
        second["wait_before"] = second["gap_before"]
        self.assertIn("wait 1", scenarios.guarded.promote(doc)["steps"])
        # A pause longer than one step may wait is split, as the last wait is.
        second["wait_before"] = 6
        case = scenarios.guarded.promote(doc)
        self.assertEqual(case["steps"][2:4], ["wait 3", "wait 3"])
        scenarios.compile_case(case, pw.parse(["case", "use.pw.json"]), pw.parse, pw._compile_plan)
        second["wait_before"] = 46
        with self.assertRaisesRegex(ValueError, "wait_before must be between"):
            scenarios.guarded.promote(doc)

    def test_the_recorded_frame_rate(self):
        # 120 ticks each second: F is held for 60 ticks and K overlaps it, so the case uses inputs.
        f = dict(self.down, t=.4, sim=2.4, tick=48)
        k = dict(self.down, t=.5, sim=2.5, tick=60, seq=5, key="K")
        change = dict(t=1.2, tick=144, seq=3, source="adapter", event="fact",
                      data=dict(name="shop.use", world="w", pawn="p", peer="standalone", schema="uses:number",
                                version=1, fields=dict(uses=2)))
        self.save([f, k, dict(f, t=.9, sim=2.9, tick=108, seq=4, event="up"),
                   dict(k, t=1.0, sim=3.0, tick=120, seq=6, event="up")], changes=[change])
        self.assertEqual(self.draft()["issues"], [])
        doc = self.reviewed()
        case = scenarios.guarded.promote(doc)
        self.assertEqual(case["recorded_fps"], 120)
        scenarios.compile_case(case, pw.parse(["case", "use.pw.json"]), pw.parse, pw._compile_plan)
        # A hand-edited value is refused by name. A case without one runs without the comparison.
        for value in ("fast", 0, -1, True, None, float("inf"), 1001):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "recorded_fps"):
                scenarios.expand(dict(case, recorded_fps=value), "main")
        del case["recorded_fps"]
        scenarios.expand(case, "main")
        # The rate follows game time. Five seconds paused under a held key do not make the recording slow.
        for press in doc["presses"]:
            press["up"]["seconds"] += 5
        self.assertEqual(scenarios.guarded.promote(doc)["recorded_fps"], 120)
        for press in doc["presses"]:
            del press["down"]["sim"], press["up"]["sim"]
        self.assertNotIn("recorded_fps", scenarios.guarded.promote(doc))

    def test_a_plain_walk_keeps_the_rate(self):
        walk = dict(self.down, t=.4, sim=.4, tick=24, key="W")
        for ticks, step in ((60, "key W --ticks 60"), (61, "inputs --ticks 61 --button W@0+61"),
                            (240, "inputs --ticks 240 --button W@0+240")):
            with self.subTest(ticks=ticks):
                self.output, self.meta["blocks"] = self.base / f"walk{ticks}.pwdraft.json", []
                released = .4 + ticks/200    # 200 ticks each second keep the longest walk inside the block.
                change = dict(t=1.8, tick=400, seq=3, source="adapter", event="fact",
                              data=dict(name="shop.use", world="w", pawn="p", peer="standalone",
                                        schema="uses:number", version=1, fields=dict(uses=2)))
                self.save([walk, dict(walk, t=released, sim=released, tick=24+ticks, seq=4, event="up")],
                          changes=[change])
                self.assertEqual(self.draft()["issues"], [])
                case = scenarios.guarded.promote(self.reviewed())
                self.assertEqual(case["steps"][1], step)
                self.assertEqual(case.get("recorded_fps"), 200 if ticks > 60 else None)

    def test_the_time_limit_follows_the_ticks(self):
        self.save()
        self.assertEqual(self.draft()["issues"], [])
        template = self.reviewed()

        def promoted(fps, holds, seconds, wait=None):
            doc = json.loads(json.dumps(template))
            base, doc["presses"], tick = doc["presses"][0], [], 10
            for number in range(holds):
                press = json.loads(json.dumps(base))
                press.pop("wait_after", None)
                length = round(seconds * fps)
                press.update(key="WA"[number % 2], ticks=length)
                press["down"].update(tick=tick, seconds=tick/fps)
                press["up"].update(tick=tick+length, seconds=(tick+length)/fps)
                doc["presses"].append(press)
                tick += length + 6
            if wait:
                doc["presses"][-1]["wait_after"] = wait
            case = scenarios.guarded.promote(doc)
            path, out = self.base / "timed.pwdraft.json", self.base / f"timed{fps}-{holds}-{seconds}.pw.json"
            path.write_text(json.dumps(doc))
            args = pw.parse(["review", str(path), "--output", str(out)])
            return case, scenarios.guarded.review(args, scenarios.compile_case, pw.parse, pw._compile_plan)

        # Two long holds, and eight short ones which pass the default limit only together.
        for fps, holds, seconds, least in ((144, 2, 7.6, 42), (120, 8, 2, 45)):
            with self.subTest(fps=fps, holds=holds):
                case, reviewed = promoted(fps, holds, seconds)
                self.assertGreaterEqual(case["timeout"], least)
                self.assertIn("needs about", reviewed["notice"])
        case, reviewed = promoted(144, 1, 7.6)
        self.assertEqual(case["timeout"], 42)    # 1,094 ticks at 30 fps, and 5 s
        self.assertIn("at least 37 fps", reviewed["notice"])    # Its one step may run 30 s.
        case, reviewed = promoted(60, 2, 2, wait=.5)
        self.assertNotIn("timeout", case)
        self.assertNotIn("notice", reviewed)
        # One step may run 30 s, so a longer one needs more than 30 fps although the case has time.
        case, reviewed = promoted(30, 1, 35)
        self.assertIn("1050 ticks and may run at most 30 s", reviewed["notice"])
        self.assertIn("at least 36 fps", reviewed["notice"])
        # 900 ticks take 30.07 s at 30 fps. The notice keeps a second to spare.
        case, reviewed = promoted(30, 1, 30)
        self.assertIn("at least 31 fps", reviewed["notice"])
        case, reviewed = promoted(30, 1, 29)
        self.assertNotIn("notice", reviewed)

    def test_a_long_hold_uses_inputs(self):
        hold = dict(self.down, t=.4, tick=4, key="W")
        self.save([hold, dict(hold, t=1.9, tick=605, seq=4, event="up")])
        self.assertEqual(self.draft()["issues"], [])
        case = scenarios.guarded.promote(self.reviewed())
        self.assertEqual(case["steps"][1], "inputs --ticks 601 --button W@0+601")
        self.assertNotIn("timeout", case)
        # A hold of 20 s can take longer at a lower frame rate, so the whole case gets more time.
        doc = self.reviewed()
        doc["presses"][0]["up"]["seconds"] = doc["presses"][0]["down"]["seconds"] + 20
        self.assertEqual(scenarios.guarded.promote(doc)["timeout"], 36)    # 20 s, the wait after and half again
        _, compiled, _, _ = scenarios.compile_case(case, pw.parse(["case", "use.pw.json"]), pw.parse, pw._compile_plan)
        self.output, self.meta["blocks"] = self.base / "longer.pwdraft.json", []
        self.save([hold, dict(hold, t=1.9, tick=1205, seq=4, event="up")])
        result = self.draft()
        self.assertIn("unsupported_hold", result["issues"])
        self.assertEqual(result["presses"], 0)
        self.assertIn("W is held for 1201 ticks", result["fix"])

    def test_one_tick_roll(self):
        self.save([self.down, dict(self.down, t=.6, tick=6, seq=6, key="K"), self.up,
                   dict(self.up, t=.9, tick=9, seq=7, key="K")])
        self.assertEqual(self.draft()["issues"], [])
        doc = self.reviewed()
        a, b = doc["presses"]
        self.assertEqual((a["up"]["seconds"], b["down"]["seconds"]), (.7, .6))
        self.assertEqual(a["up"]["tick"]-b["down"]["tick"], 1)
        case = scenarios.guarded.promote(doc)
        self.assertEqual(case["steps"][1], "inputs --ticks 5 --button F@0+3 --button K@2+3")
        scenarios.compile_case(case, pw.parse(["case", "use.pw.json"]), pw.parse, pw._compile_plan)

    def test_touching_presses(self):
        jump = dict(self.down, t=.72, tick=7, seq=6, key="SpaceBar")
        self.save([self.down, self.up, jump, dict(jump, t=.9, tick=9, seq=7, event="up")])
        self.assertEqual(self.draft()["issues"], [])
        case = scenarios.guarded.promote(self.reviewed())
        self.assertEqual(case["steps"][1], "inputs --ticks 5 --button F@0+3 --button SpaceBar@3+2")
        # The same button cannot be pressed again in the tick which releases it.
        doc = self.reviewed()
        doc["presses"][1]["key"] = "F"
        with self.assertRaisesRegex(ValueError, "at least one tick"):
            scenarios.guarded.promote(doc)

    def test_a_modifier_alone_uses_inputs(self):
        self.save([dict(self.down, key="LeftShift"), dict(self.up, key="LeftShift")])
        self.assertEqual(self.draft()["issues"], [])
        self.assertEqual(scenarios.guarded.promote(self.reviewed())["steps"][1],
                         "inputs --ticks 3 --button LeftShift@0+3")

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
        refresh = fact(5)
        refresh["data"]["fields"]["uses"] = 3
        fractional = fact(4)
        fractional["data"]["fields"]["uses"] = 3.5
        rows = [fact(1), fact(3), fractional]
        self.assertEqual(drafts.facts(rows, first, first, "w", issues)[1], [])
        self.assertEqual(drafts.facts(rows + [refresh], first, first, "w", issues)[1][0]["tick"], 5)

    def test_delayed_change_and_refresh(self):
        def change(seq, tick, value):
            return dict(t=.7 + (tick-7)/120, tick=tick, seq=seq, source="adapter", event="fact",
                        data=dict(name="shop.use", world="w", pawn="p", peer="standalone",
                                  schema="uses:number", version=1, fields=dict(uses=value)))
        self.save(changes=[change(5, 8, 1), change(6, 12, 0), change(7, 127, 1), change(8, 151, 1)])
        self.draft()
        doc = json.loads(self.output.read_bytes())
        doc.update(package="/Game/Level", review=[])
        check = doc["check_candidates"][0]
        self.assertEqual((check["event"], check["tick"]), ("e7", 127))
        check.update(op="==", expected=1)
        case = scenarios.guarded.promote(doc)
        self.assertEqual(case["steps"][2:], ["wait 1.5", "bind result1 shop.use"])
        _, compiled, checks, _ = scenarios.compile_case(case, pw.parse(["case", "use.pw.json"]), pw.parse, pw._compile_plan)
        elapsed = compiled.commands[2].seconds * 120
        for healthy, verdict in [(True, "PASS"), (False, "FAIL")]:
            value = int(healthy and elapsed >= 120)
            self.assertEqual(scenarios.evaluate({"status":"completed"}, checks, {"result1.uses":value})[0]["verdict"],
                             verdict)

        press = doc["presses"][0]
        del press["wait_after"]
        self.assertEqual(scenarios.guarded.promote(doc)["steps"][2:], ["bind result1 shop.use"])
        for wait in [True, 0, -1, float("inf"), float("nan"), 46, "3"]:
            press["wait_after"] = wait
            with self.assertRaisesRegex(ValueError, "wait_after"):
                scenarios.guarded.promote(doc)
        for wait in [4.000001, 45]:
            press["wait_after"] = wait
            case = scenarios.guarded.promote(doc)
            waits = [float(s.split()[1]) for s in case["steps"] if s.startswith("wait ")]
            self.assertTrue(all(.01 <= s <= 4 for s in waits))
            self.assertAlmostEqual(sum(waits), wait)
            self.assertGreater(case.get("timeout", 30), wait)
            scenarios.compile_case(case, pw.parse(["case", "use.pw.json"]), pw.parse, pw._compile_plan)

    def test_wait_counts_toward_step_limit(self):
        keys = [dict(up=dict(seconds=1)) for _ in range(45)]
        issues = set()
        drafts.suggest_wait(keys, [dict(fact="a", seconds=4)], issues)
        self.assertEqual(issues, {"step_limit"})
        self.assertEqual(keys[-1]["wait_after"], 4.5)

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

    def test_recovery_blocks_promotion_even_for_a_clean_window(self):
        from cli import guarded
        for custom in (False, True):
            for origin in (571.61, 0):
                test_clips.recovered(self.folder, custom=custom, origin=origin)
                for args in ((), ("--from", "0.05", "--to", "0.25")):
                    with self.subTest(origin=origin, custom=custom, args=args):
                        self.output = self.base / f"{custom}-{origin}-{len(args)}.pwdraft.json"
                        self.assertIn("interrupted_recording", self.draft(*args)["issues"])
                        draft = json.loads(self.output.read_bytes())
                        self.assertEqual(draft["window"], [.05, .25] if args else [0, 28.39])
                        self.assertEqual(draft["presses"][0]["down"]["seconds"], .1)
                        draft.update(review=[], issues=["interrupted_recording"])
                        with self.assertRaisesRegex(ValueError, "resolve every issue"):
                            guarded.promote(draft)
