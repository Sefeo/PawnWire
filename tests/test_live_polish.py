# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
import io
import sys
import unittest
from contextlib import redirect_stderr
from unittest.mock import Mock, patch

from cli import pw, scenarios


class LivePolish(unittest.TestCase):
    def test_failure_hints_and_json_suppression(self):
        for reason, example in (("watch_required", "shape WATCH"), ("stale_mesh", "track --mesh"),
                                ("response_timeout", "collect ID"), ("aim_diverged", "--pitch-sign"),
                                ("shape comparisons require an engine plan", "plan --watch")):
            note = pw.contextual_hint(dict(status=reason), pw.parse(["frame", "--watch", "w"]))
            self.assertIn(example, note)
            self.assertEqual(len(note.splitlines()), 1)
        self.assertFalse(pw.contextual_hint(dict(status="stale_mesh"), pw.parse(["track", "Panel", "--json"])))
        self.assertEqual(pw.checkpoint(dict(status="stale_mesh")), "stale_mesh")
        self.assertIn("--pitch-sign -1", pw.diagnostic(dict(status="aim_diverged", rows=[dict(suggested_pitch_sign=-1)])))

    def test_shift_stroke_hint(self):
        failure = dict(status="unsupported_key")
        for flags in ([], ["--restore-view"]):
            args = pw.parse(["stroke", "1,0,8", "--hold", "LeftShift", *flags])
            self.assertIn("--overlay 0:LeftShift", pw.contextual_hint(failure, args))
        other = pw.parse(["stroke", "1,0,8", "--hold", "AnyKey"])
        self.assertNotIn("LeftShift", pw.contextual_hint(failure, other))
        self.assertIn("completed steps", pw.diagnostic(dict(status="aim_diverged", partial=True)))

    def refused(self, words):
        err = io.StringIO()
        call = Mock()
        with redirect_stderr(err), self.assertRaises(SystemExit):
            args = pw.parse(words)
            if args.cmd == "plan":
                pw.run_plan(call, args)
        call.assert_not_called()
        return err.getvalue()

    def validate(self, text):
        call = Mock()
        self.assertEqual(pw.run_plan(call, pw.parse(["plan", "--validate", text]))["status"], "ok")
        call.assert_not_called()

    def test_drag_hold_alone_and_in_plans(self):
        drag = "stroke 0,2,14 --hold LeftMouseButton --overlay 0:LeftShift:14"
        hint = f"--hold takes one key. For a drag with Shift use {drag}, where 14 is the drag's ticks"
        for command in ("stroke 0,2,14", "mouse 0 2", "gesture Panel --drag=0,2,14"):
            for keys in ("Shift+LeftMouseButton", "LeftShift,LeftMouseButton"):
                step = f"{command} --hold {keys}"
                for words in (step.split(), ["plan", "key J; "+step], ["plan", "--validate", step]):
                    with self.subTest(words=words):
                        self.assertIn(hint, self.refused(words))
            step = command+" --hold LeftShift"
            for words in (step.split(), ["plan", step]):
                self.assertIn(hint, pw.contextual_hint(dict(status="unsupported_key"), pw.parse(words)))
            for key in ("LeftMouseButton", "J"):
                step = f"{command} --hold {key}"
                pw.parse(step.split())
                self.validate(step)
        self.validate(drag)
        self.validate("aim --mesh HANDLE; "+drag)
        self.validate("key LeftShift+Three")
        self.assertEqual(pw.parse(["probe", "J", "--hold", ".3"]).hold, .3)

    def test_commands_and_steps(self):
        for name in ("setup", "expect", "bind", "hold", "resume", "sample", "finish_series", "if_fact"):
            message = self.refused(["--pid", "42", name])
            self.assertIn(f"{name} is a step inside a plan: plan '{name} …'", message)
            self.assertNotIn("invalid choice", message)
        self.assertIn("only case takes --allow-setup. In a plan write the step itself: plan 'setup place …'",
                      self.refused(["plan", "--allow-setup", "setup inspect"]))
        self.assertTrue(pw.parse(["case", "FILE", "--allow-setup"]).allow_setup)
        self.validate("setup place x=0 y=100 z=240 floor=true; read p1 pos")
        for word in ("inspect", "find", "press", "down", "up", "release", "tap", "look", "bogus"):
            with self.assertRaises(pw.WireError) as caught:
                self.validate(word+" X")
            if word in ("inspect", "find"):
                expected = (f"{word} is a command of its own. Run it before or after the plan. "
                            "Inside one, read with state, adapter read, read or shape")
            elif word in ("press", "down", "up", "release"):
                expected = "use key KEY --seconds S, or stroke with --hold KEY for a drag"
            else:
                expected = {"tap": "use key KEY", "look": "use mouse X Y", "bogus": "see plan --help"}[word]
            self.assertIn(expected, str(caught.exception))
        self.assertIn("use key KEY", self.refused(["tap"]))
        self.assertIn("use mouse X Y", self.refused(["look"]))
        self.assertIn("invalid choice", self.refused(["bogus"]))

    def test_setup_hints(self):
        args = pw.parse(["plan", "setup inspect"])
        for status, hint in (
                ("setup_conflict", "put setup steps before the first step that picks a mesh (aim, gesture, track, shape), "
                 "outside sample, and run the plan without --watch. To read the position later use read p1 pos,camera"),
                ("placement_adjusted", "the player was pushed clear of something and stands at actual. "
                 "Later steps did not run. Go on in a new plan or choose another point")):
            for result in (dict(status=status), dict(status="failed", rows=[dict(status=status)])):
                self.assertEqual(pw.contextual_hint(result, args), "Hint: "+hint)
        self.validate("read p1 pos,camera")

    def test_each_way_out_alone_and_inside_a_plan(self):
        hint = lambda result, words: pw.contextual_hint(result, pw.parse(words))
        for status, said, alone, inside in (
                ("look_ignored", "mouse DX DY, then read p1 camera", ["traverse", "t"], ["aim", "Gate"]),
                ("view_stopped", "a pitch limit, or the game holds the camera", ["traverse", "t"], ["plan", "aim Gate"]),
                ("window_minimized", "Ask the user to restore it", ["shot"], ["plan", "shot now"]),
                ("hover_changed", "nothing was clicked", ["click", "u1"], ["plan", "click u1"]),
                ("invalid_mouse", "-200 to 200", ["mouse", "300", "0"], ["plan", "mouse 300 0"]),
                ("sudden_displacement", "a new plan without --guarded", ["probe", "J"], ["plan", "--guarded", "key J"]),
                ("invalid_stroke", "gesture FILTER", ["stroke", "1,0,8"], ["plan", "stroke 1,0,8"]),
                ("unsupported_key", "--overlay 0:LeftShift", ["stroke", "1,0,8", "--hold", "LeftShift"],
                 ["plan", "wait .1; stroke 1,0,8 --hold LeftShift"])):
            with self.subTest(status=status):
                self.assertIn(said, hint(dict(status=status), alone))
                self.assertIn(said, hint(dict(status=status, rows=[dict(step=1, cmd="key", status=status)]), inside))
        # The other two ways to ask for a Shift drag, and the right one, which needs no hint.
        for words in (["gesture", "Gate", "--hold", "RightShift", "--drag", "1,0,8"],
                      ["plan", "gesture Gate --hold=LeftShift --drag=1,0,8"]):
            self.assertIn("--overlay 0:LeftShift", hint(dict(status="unsupported_key"), words))
        for words in (["plan", "key LeftShift"], ["plan", "stroke 1,0,8 --hold LeftMouseButton --overlay 0:LeftShift:8"]):
            self.assertNotIn("overlay", hint(dict(status="unsupported_key"), words))
        # A stroke that Python itself refuses reaches the reader as an error, not a status.
        self.assertIn("gesture FILTER", pw.diagnostic(dict(error="invalid_stroke")))

    def test_a_missed_aim_offers_the_occupied_point(self):
        hint = lambda words, **row: pw.contextual_hint(
            dict(status="completed", rows=[dict(step=2, cmd="traverse", status="aimed", **row)]), pw.parse(words))
        for words in (["aim", "Ring"], ["plan", "aim Ring"], ["gesture", "Ring", "--hold", "J", "--drag", "1,0,2"]):
            self.assertIn("--point occupied", hint(words, visibility_target=False), words)
            self.assertNotIn("occupied", hint(words, visibility_target=True), words)
        for words in (["traverse", "t"], ["frame", "Ring"], ["aim", "Ring", "--point", "occupied"],
                      ["plan", "aim Ring --point occupied"]):
            self.assertNotIn("Aim again", hint(words, visibility_target=False), words)
        # The turn back after a gesture is not an aim at the mesh.
        self.assertNotIn("Aim again", hint(["aim", "Ring"], visibility_target=False, camera_restored=True))

    def test_a_plan_with_a_shot_is_refused_before_input_when_minimized(self):
        host = dict(status="ok", target="t", window_minimized=True, actions=[],
                    capabilities=dict(batch_shot=True, frame_capture=True, probe=True))
        call = Mock(return_value=host)
        result = pw.execute(call, pw.parse(["plan", "key J; shot now"]))
        self.assertEqual(result, dict(status="window_minimized"))
        call.assert_called_once_with("describe")

    def test_doctor_says_that_the_window_is_minimized(self):
        state = dict(status="ok", actions=[dict(name="IA_MouseLook")])
        found = scenarios.doctor(dict(state, window_minimized=True), [])
        self.assertTrue(found["window_minimized"])
        self.assertIn("minimized", " ".join(found["advice"]))
        found = scenarios.doctor(state, [])
        self.assertNotIn("window_minimized", found)
        self.assertEqual(found["advice"], [])

    def test_a_successful_aim_needs_no_picture(self):
        rows = [dict(cmd="track", status="ok", watch="w1", basis="vertices"),
                dict(cmd="traverse", status="aimed", error_deg=.1, visibility_target=True)]
        for words in (["aim", "Gate"], ["plan", "aim Gate; shot"]):
            note = pw.contextual_hint(dict(status="completed", rows=rows), pw.parse(words))
            self.assertEqual(note, "Aimed: no picture is needed to check it. " + (
                "Next time put aim in front of the action in one plan." if words[0] == "aim" else
                "This plan only moved the view or walked: next time put these steps in front of the action "
                "in one plan."), words)
        hidden = [rows[0], dict(rows[1], visibility_target=False, visibility_hit="Wall")]
        note = pw.contextual_hint(dict(status="completed", rows=hidden), pw.parse(["aim", "Gate"]))
        self.assertIn("--point occupied", note)
        note = pw.contextual_hint(dict(status="completed", rows=rows[:1]), pw.parse(["plan", "track Gate"]))
        self.assertIn("gesture", note)

    def test_an_aim_that_the_view_has_left_is_not_called_aimed(self):
        aim = [dict(cmd="track", status="ok", watch="w1"), dict(cmd="traverse", status="aimed", visibility_target=True)]
        said = "Aimed: no picture is needed to check it."
        for steps, after, still in (("shot", ["shot"], True), ("wait .1; read p1", ["wait", "read"], True),
                                    ("mouse 300 0; aim Gate", ["mouse", "track", "aim"], True),
                                    ("mouse 300 0", ["mouse"], False), ("key W --ticks 60", ["key"], False),
                                    ("do IA_Look --value=1,0; shot", ["do", "shot"], False),
                                    ("motion follow @bot", ["motion"], False)):
            rows = [*aim, *(aim[1] if cmd == "aim" else dict(cmd=cmd, status="ok") for cmd in after)]
            note = pw.contextual_hint(dict(status="completed", rows=rows), pw.parse(["plan", "aim Gate; " + steps]))
            self.assertEqual(note.startswith(said), still, steps)
        # A step in a branch that was not taken moved nothing.
        rows = [*aim, dict(cmd="mouse", skipped=True)]
        note = pw.contextual_hint(dict(status="completed", rows=rows), pw.parse(["plan", "aim Gate; mouse 9 0"]))
        self.assertTrue(note.startswith(said), note)

    def test_only_a_plan_that_just_looked_or_walked_is_told_to_act_in_it(self):
        def note(words, *cmds, status="completed"):
            rows = [dict(cmd=cmd, status="ok") for cmd in cmds]
            return pw.contextual_hint(dict(status=status, rows=rows), pw.parse(words))
        for steps, cmds in (("mouse 40 0; wait .2; read p1 camera; shot", ["mouse", "wait", "read", "shot"]),
                            ("do IA_Move --value=0,1 --seconds 1; wait .2", ["do", "wait"]),
                            ("do IA_MouseLook --value=1,0; mouse 0 -9", ["do", "mouse"])):
            self.assertIn("in front of the action", note(["plan", steps], *cmds), steps)
        for steps, cmds in (("mouse 40 0; key E", ["mouse", "key"]), ("do IA_Fire", ["do"]),
                            ("mouse 40 0 --hold LeftMouseButton", ["mouse"]), ("read p1 pos", ["read"]),
                            ("mouse 4 0; stroke 1,0,8", ["mouse", "stroke"])):
            self.assertNotIn("in front of the action", note(["plan", steps], *cmds), steps)
        self.assertEqual(note(["plan", "mouse 40 0"], "mouse", status="condition_failed"), "")
        self.assertEqual(note(["mouse", "40", "0"], status="delivered"), "")    # Not a plan.

    def test_a_still_stroke_names_the_way_to_scroll_without_moving(self):
        for words in (["stroke", "0,0,32"], ["plan", "stroke 0,0,32 --hold LeftMouseButton"]):
            note = pw.contextual_hint(dict(status="invalid_stroke"), pw.parse(words))
            self.assertIn("0.02,0,32", note, words)
        note = pw.contextual_hint(dict(status="invalid_stroke"), pw.parse(["stroke", "0,0,4/1,0,4"]))
        self.assertIn("gesture FILTER", note)

    def test_an_unquoted_condition_is_told_to_quote_it(self):
        form = "do IA_Move --value=0,1 --until 'y < -7600'"
        for words, shown in ((["do"], "as in " + form), (["plan", "..."], f'as in plan "{form}".')):
            for step in ("do IA_Move --value=0,1 --until y < -7600", "do IA_Move --until y > 5"):
                with patch.object(sys, "argv", ["pw", *words]), redirect_stderr(io.StringIO()) as said, \
                        self.assertRaises(SystemExit):
                    pw.parse(step.split())    # A plan step is parsed by the same parser.
                self.assertIn(shown, said.getvalue(), step)
        with redirect_stderr(io.StringIO()) as said, self.assertRaises(SystemExit):
            pw.parse(["do", "IA_Move", "extra"])
        self.assertNotIn("quote", said.getvalue())
        self.assertEqual(pw.parse(["do", "IA_Move", "--until", "y < -7600"]).until, "y < -7600")

    def test_nearby_names_its_limit(self):
        for cm, expected in (("1000000", True), ("100000", False)):
            note = pw.contextual_hint(dict(status="invalid_search"), pw.parse(["nearby", "--cm", cm]))
            self.assertEqual("1 to 100000" in note, expected, cm)

    def test_no_session_says_what_playing_needs(self):
        with patch.object(pw, "not_loadable", return_value=None), patch.object(pw, "recorder_only", return_value=False):
            for others in ((), (7,)):
                text = str(pw.no_session(others))
                self.assertIn("Play and control", text)
                self.assertIn("Allow screenshots", text)
                self.assertLessEqual(len(text), 250)    # A reply keeps no more of an error.
            self.assertIn("-PawnWireDrive -PawnWireScreenshots", str(pw.no_session()))

    def test_parser_hints(self):
        for words, example in ((["--drag"], "--drag=-2,0,8"),
                               (["--drag=1,,2"], "--drag=-2,0,8"),
                               (["--drag=1,0,2", "--pitch-sign", "0"], "--pitch-sign -1")):
            err = io.StringIO()
            with redirect_stderr(err), self.assertRaises(SystemExit):
                pw.parse(["gesture", "--watch", "w", "--hold", "J", *words])
            self.assertIn("Hint:", err.getvalue())
            self.assertIn(example, err.getvalue())

    def test_slate_coverage(self):
        hud = dict(labels=[], canvas_observed=False)
        for data in (hud, dict(hud=hud), dict(rows=[hud])):
            self.assertIn("Canvas unobserved", pw.diagnostic(data))
        self.assertIn("--fallback-shot", pw.diagnostic(data))
        self.assertFalse(pw.diagnostic(dict(labels=["Hello"], canvas_observed=False)))
        self.assertFalse(pw.diagnostic(dict(labels=[])))

    def test_frame_rejects_anchor_and_fill_separately(self):
        for flags, message in ((["--fill", ".54", "--point", "0.5,0.78"], "aim FILTER --point POINT"),
                               (["--look-only", "--point", "top"], "center only"),
                               (["--fill", ".91"], "--fill must")):
            err = io.StringIO()
            with redirect_stderr(err), self.assertRaises(SystemExit):
                pw.parse(["frame", "--watch", "w", *flags])
            self.assertIn(message, err.getvalue())
        for fill in (".05", ".9"):
            pw.parse(["frame", "--watch", "w", "--point", "center", "--fill", fill])

    def test_frame_without_move_binding(self):
        state = dict(status="ok", target="t", capabilities=dict(guard_aim=True, experiments=True),
                     actions=[dict(name="IA_MouseLook", handle="look")])
        call = Mock(side_effect=[state, dict(status="completed", rows=[])])
        pw.execute(call, pw.parse(["frame", "--watch", "w", "--look-only", "--avoid-pawn"]))
        step = call.call_args.kwargs["steps"][0]
        self.assertTrue(step["look_only"] and step["avoid_pawn"])
        self.assertNotIn("move", step)
        self.assertEqual(step["pitch"], -1)
