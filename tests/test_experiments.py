# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
import io
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import Mock

from cli import pw
from tests.host import action_host, single_submission


class ExperimentTests(unittest.TestCase):
    def setUp(self):
        self.state = action_host(experiments=True, probe=True, batch_shot=True, frame_capture=True)

    def compile(self, *words):
        return single_submission(self.state, pw.parse(words))

    def test_dynamic_watch(self):
        for bind in ("track --mesh f1", "track --last", "await mesh Panel"):
            batch = self.compile("plan", bind + "; traverse @watch --point occupied; shape")
            self.assertNotIn("watch", batch)
            self.assertEqual(batch["steps"][0]["cmd"], "track")
            self.assertEqual(batch["steps"][1]["actor"], "@watch")
        with self.assertRaisesRegex(pw.WireError, "earlier track"):
            self.compile("plan", "traverse @watch; track Panel")

    def test_one_target(self):
        for words, track in ((["aim", "Gate"], dict(filter="Gate", mesh="")),
                             (["aim", "--mesh", "f1-2"], dict(filter="", mesh="f1-2")),
                             (["aim", "--mesh", "@(find --name Gate)"], dict(filter="", find=dict(name="Gate", limit=5, nearest=False))),
                             (["gesture", "My Gate", "--hold", "J", "--drag", "1,0,2"], dict(filter="My Gate", mesh="")),
                             (["gesture", "--hold", "J", "--drag", "1,0,2", "Gate"], dict(filter="Gate", mesh="")),
                             (["frame", "Gate", "--look-only"], dict(filter="Gate", mesh="")),
                             (["aim", "--no-save", "--", "-odd"], dict(filter="-odd", mesh=""))):
            with self.subTest(words=words):
                batch = self.compile(*words)
                first, then = batch["steps"][0], batch["steps"][1]
                self.assertEqual({k: v for k, v in first.items() if k not in ("cmd", "query")}, track)
                self.assertEqual((first["cmd"], then["cmd"], then["actor"]), ("track", "traverse", "@watch"))
                self.assertNotIn("watch", batch)
        bound = self.compile("aim", "--watch", "w")
        self.assertEqual((bound["watch"], bound["steps"][0]["cmd"]), ("w", "traverse"))
        for words in (["aim"], ["aim", "Gate", "--mesh", "f1"], ["aim", "Gate", "--watch", "w"],
                      ["aim", "a;key J"], ["aim", " "], ["aim", "--mesh", ""],
                      ["gesture", "--hold", "J", "--drag", "1,0,2"], ["frame", "--watch", ""]):
            with self.subTest(refused=words), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                pw.parse(words)

    def test_a_handle_typed_as_the_filter(self):
        for words, mesh in ((["aim", "f3B143094-41"], "f3B143094-41"), (["frame", "m0a1b2c3d"], "m0a1b2c3d"),
                            (["gesture", "f3B143094-41", "--hold", "J", "--drag", "1,0,2"], "f3B143094-41")):
            with self.subTest(words=words):
                track = self.compile(*words)["steps"][0]
                self.assertEqual((track["filter"], track["mesh"]), ("", mesh))
        self.assertEqual(self.compile("plan", "aim f3B143094-41")["steps"][0]["mesh"], "f3B143094-41")
        # A name which only looks like one stays a filter.
        for text in ("f3B143094", "w3B143094-41", "Gate_f3B143094-41"):
            self.assertEqual(self.compile("aim", text)["steps"][0]["filter"], text)

    def test_a_successful_aim_leaves_the_measurements_out(self):
        def text(words, **end):
            result = dict(status="completed", rows=[
                dict(step=1, cmd="track", status="ok", watch="w7", width=60, height=60),
                dict(step=2, cmd="traverse", status="aimed", error_deg=.2, **end),
                dict(step=4, cmd="shape", status="ok", watch="w7", width=60, height=60)])
            return pw.live_output(1, result, pw.parse(words))
        short = text(["aim", "Gate"], visibility_target=True)
        self.assertIn("s1 track w7", short)
        self.assertIn("error_deg=0.2", short)
        self.assertNotIn("60x60", short)
        # With something in the way, inside a plan and as JSON, nothing is left out.
        self.assertIn("60x60", text(["aim", "Gate"], visibility_target=False))
        self.assertIn("60x60", text(["plan", "aim Gate"], visibility_target=True))
        self.assertIn('"width":60', text(["aim", "Gate", "--json"], visibility_target=True).replace(" ", ""))

    def test_target_inside_a_plan(self):
        for program, cmds in (("aim Gate; shape", ["track", "traverse", "wait", "shape", "shape"]),
                              ("aim --mesh f1-2", ["track", "traverse", "wait", "shape"]),
                              ("track Gate; aim", ["track", "traverse", "wait", "shape"]),
                              ("track Gate; aim --point occupied", ["track", "traverse", "wait", "shape"])):
            with self.subTest(program=program):
                steps = self.compile("plan", program)["steps"]
                self.assertEqual([s["cmd"] for s in steps], cmds)
                self.assertEqual(sum(s["cmd"] == "track" for s in steps), 1)
        steps = self.compile("plan", "gesture Gate --hold J --drag=1,0,2")["steps"]
        self.assertEqual([s["cmd"] for s in steps[:3]], ["track", "traverse", "shape"])
        self.assertEqual(steps[0]["filter"], "Gate")
        # Without a target the step keeps meaning the mesh that the plan already watches.
        steps = self.compile("plan", "aim; shape", "--watch", "w")["steps"]
        self.assertEqual([s["cmd"] for s in steps], ["traverse", "wait", "shape", "shape"])
        with self.assertRaisesRegex(pw.WireError, "earlier track"):
            self.compile("plan", "aim")
        for program in ("aim --watch w", "aim Gate --no-save"):
            with self.assertRaisesRegex(pw.WireError, "plan owns watch"):
                self.compile("plan", program)

    def test_missing_look_action(self):
        self.state["actions"] = [dict(name="IA_Move", handle="m", type="axis2d", keys=["W", "Gamepad_Left2D"]),
                                 dict(name="IA_Orbit", handle="o", type="axis2d", keys=["Mouse2D"]),
                                 dict(name="IA_Look", handle="l", type="axis2d", keys=[]),
                                 dict(name="IA_Fire", handle="f", type="bool", keys=["LeftMouseButton"])]
        for words in (["aim", "Gate"], ["plan", "aim Gate"], ["traverse", "t1"]):
            with self.subTest(words=words):
                call = Mock(return_value=self.state)
                args = pw.parse(words)
                result = pw.execute(call, args)
                self.assertEqual((result["status"], result["role"]), ("stale_or_missing_action", "look"))
                self.assertEqual(result["look_actions"], ["IA_Orbit", "IA_Look"])
                self.assertEqual([request.args[0] for request in call.call_args_list], ["describe"])
                text = pw.live_output(1, result, args)
                self.assertIn("This game has: IA_Orbit, IA_Look. Use --look NAME", text)
                self.assertIn("mouse DX DY", text)
        self.state["actions"] = [dict(name="IA_Move", handle="m", type="axis2d", keys=["W"])]
        args = pw.parse(["aim", "Gate"])
        text = pw.live_output(1, pw.execute(Mock(return_value=self.state), args), args)
        self.assertIn("No mapped action of this player turns the camera", text)
        self.assertNotIn("--look NAME", text)

    def test_what_is_under_the_crosshair(self):
        args = pw.parse(["aim", "Gate"])
        for hit, restore, shown in ((False, {}, True), (True, {}, False), (False, dict(camera_restored=True), False)):
            row = dict(step=2, cmd="traverse", status="aimed", visibility_target=hit, visibility_hit="Wall_1", **restore)
            text = pw.live_output(1, dict(status="completed", rows=[row]), args)
            self.assertEqual("visibility_hit=Wall_1" in text, shown, text)

    def test_timing(self):
        self.state["capabilities"]["timed_input"] = True
        steps = self.compile("plan", "do IA_Move --value=0,1 --seconds 2; key J --seconds .2; "
                             "mouse 1 2 --seconds .1; traverse f1 --key E --seconds .3; "
                             "stroke 2,0,3 --seconds .4")["steps"]
        self.assertEqual([s["hold_s"] for s in steps], [2, .2, .1, .3, .4])
        self.assertEqual(self.compile("probe", "J", "--seconds", ".2")["steps"][0]["hold_s"], .2)
        for option, value, field, expected in (("--seconds", ".2", "hold_s", .2), ("--ticks", "3", "ticks", 3)):
            with self.subTest(option=option):
                jump = single_submission(self.state, pw.parse(["jump", option, value]), expected="jump")
                self.assertEqual(jump[field], expected)
        self.assertEqual(pw.stroke_values("2,0,2/0,3,2", 2), [4, 0, 0, 6])
        gesture = self.compile("gesture", "--watch", "w", "--hold", "J", "--drag", "2,0,4", "--ticks", "2")
        self.assertEqual(gesture["steps"][2]["stroke"], [4, 0, 4, 0])
        for cmd in ("do IA_Move", "key E", "mouse 1 2", "jump", "stroke 1,1,1", "traverse f1", "probe J",
                    "gesture --watch w --hold J --drag 1,2,3", "experiment --watch w --hold J --undo Z"):
            for bad in ("--seconds .5 --ticks 2", "--seconds nan", "--seconds 0", "--ticks 0"):
                with self.subTest(cmd=cmd, invalid=bad), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    pw.parse((cmd + " " + bad).split())

    def test_trial_ocr_reuses_sheet_frames(self):
        self.state["capabilities"]["timed_input"] = True
        args = pw.parse(["experiment", "--watch", "w", "--hold", "J", "--undo", "Z",
                         "--seconds", ".4", "--ocr", "--sheet", "2x2"])
        call = Mock(side_effect=[self.state, dict(status="completed", rows=[])])
        with unittest.mock.patch.object(pw.experiments, "recognize") as recognize:
            pw.execute(call, args)
            recognize.assert_called_once_with([], "full")
        steps = call.call_args.kwargs["steps"]
        self.assertEqual(sum(s["cmd"] == "shot" for s in steps), 4)
        self.assertEqual([s["hold_s"] for s in steps if s["cmd"] == "stroke"], [.4]*4)
        result = dict(status="completed", sheet="combined.png", rows=[
            dict(cmd="shot", step=1, label="m1_up", path="raw.png", hud_added=["Ready"])])
        output = pw.live_output(1, result, args)
        self.assertIn("combined.png", output)
        self.assertIn("m1_up", output)
        self.assertNotIn("raw.png", output)
        self.assertEqual(result["rows"][0]["path"], "raw.png")

    def test_two_modes_fit_one_sheet_batch(self):
        batch = self.compile("experiment", "--watch", "w", "--hold", "J", "--undo", "Z",
                             "--gestures", "right,up", "--cycle", "K", "--modes", "2", "--sheet", "2x2")
        self.assertEqual(len(batch["steps"]), 48)
        self.assertEqual(sum(s["cmd"] == "shot" for s in batch["steps"]), 4)

    def test_comparative(self):
        batch = self.compile("experiment", "--watch", "w", "--hold", "LeftMouseButton",
                             "--undo", "Z", "--sheet", "2x2")
        self.assertTrue(batch["probe"])
        steps = batch["steps"]
        self.assertLessEqual(len(steps), 48)
        self.assertEqual(len([s for s in steps if s["cmd"] == "shot"]), 4)
        self.assertEqual(len([s for s in steps if s.get("view") == "restore"]), 4)
        undo = [i for i, step in enumerate(steps) if step.get("key") == "Z"]
        self.assertEqual(len(undo), 4)
        for i in undo:
            self.assertEqual(steps[i-2]["checks"][0]["expr"], "world_change>3")
            self.assertEqual(steps[i+3]["checks"][0]["expr"], "world_change<=3")

    def test_modes(self):
        batch = self.compile("experiment", "--watch", "w", "--hold", "LeftMouseButton",
                             "--undo", "Z", "--gestures", "up", "--cycle", "M", "--modes", "3")
        self.assertEqual([s["key"] for s in batch["steps"] if s["cmd"] == "key"],
                         ["Z", "M", "Z", "M", "Z"])

    def test_matrix_and_stop(self):
        args = pw.parse(["experiment", "--watch", "w", "--hold", "J", "--gestures", "right,up,down",
                         "--undo", "Z", "--cycle", "M", "--modes", "3"])
        self.assertEqual(len(args.series), 3)
        call = Mock(side_effect=[self.state, dict(status="completed", id="1", rows=[]),
                                 dict(status="condition_failed", id="2", rows=[])])
        result = pw.execute(call, args)
        self.assertEqual(result["batch_ids"], ["1", "2"])
        self.assertEqual(result["status"], "condition_failed")
        self.assertEqual(call.call_count, 3)
        self.assertEqual(call.call_args.kwargs["watch"], "w")

    def test_replay_selects_best(self):
        args = pw.parse(["experiment", "--watch", "w", "--hold", "J", "--gestures", "right,up",
                         "--undo", "Z", "--keep-best", "width", "--sheet", "2x2"])
        name, steps = pw.experiments.replay_steps(args, [dict(mark="base", width=90),
            dict(mark="m1_right", width=110), dict(mark="m1_up", width=120)])
        self.assertEqual(name, "m1_up")
        self.assertIn("stroke 0,4.0,15", steps)
        self.assertNotIn("key Z", steps)
        self.assertNotIn("shot", steps)

    def test_repeat(self):
        steps = self.compile("plan", "repeat 3 key J")["steps"]
        self.assertEqual(len(steps), 3)
        with self.assertRaises(pw.WireError):
            self.compile("plan", "repeat 48 key J; key J")

    def test_frame(self):
        steps = self.compile("frame", "--watch", "w", "--shots", "--width", "1920")["steps"]
        self.assertEqual(steps[0]["move"], "move")
        self.assertEqual(steps[0]["fill"], .45)
        self.assertEqual(steps[-1]["width"], 1920)

    def test_invalid(self):
        for args in (["probe", "J", "--pitch", "-12"], ["probe", "J", "--fallback-shot"],
                     ["gesture", "--watch", "w", "--hold", "J;key P", "--drag", "3,2,5"],
                     ["experiment", "--watch", "w", "--hold", "J", "--undo", "K", "--modes", "2"]):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                pw.parse(args)
        for steps in ("if width>5; key P", "else; key P", "if bow<0; if bow<1; end; end"):
            with self.assertRaises(pw.WireError):
                self.compile("plan", steps, "--watch", "w")

    def test_branch_and_pitch(self):
        steps = self.compile("plan", "shape --mark A; if symmetry>0.8; key J; else; shape --compare A; end",
                             "--watch", "w")["steps"]
        self.assertEqual(steps[1]["checks"][0]["field"], "symmetry")
        self.assertEqual(steps[4]["compare"], "A")
        step = self.compile("probe", "E", "--aim", "f1", "--pitch-deg", "-12")["steps"][0]
        self.assertEqual(step["pitch_deg"], -12)
        self.assertEqual(step["pitch"], -1)

    def test_hud(self):
        for labels in ([], [dict(text="Build")]):
            rows = [dict(cmd="read", labels=[dict(text="Select")]), dict(cmd="key"),
                    dict(cmd="wait"), dict(cmd="read", labels=labels)]
            call = Mock(side_effect=[self.state, dict(status="completed", rows=rows),
                                     dict(status="ok", path="new.png")])
            pw.execute(call, pw.parse(["probe", "E", "--hud-diff", "--fallback-shot"]))
            self.assertEqual(rows[3]["hud_removed"], ["Select"])
            self.assertEqual(rows[3]["hud_added"], ["Build"] if labels else [])
            self.assertEqual(call.call_count, 2 if labels else 3)

    def test_totals(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            pw.metrics_command(folder, "start", "1")
            run = (folder / "active").read_text()
            pw.write_count(folder, run, {"help_calls": 1}, "1")
            pw.write_count(folder, run, {"parse_errors": 1}, "1")
            totals = pw.metrics_command(folder, "stop", "2")
            self.assertEqual(totals["tagged_rounds"], 2)
            self.assertEqual(totals["cli_total"], 4)
            self.assertEqual(totals["invocations"], 0)
