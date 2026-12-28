# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Offline checks of the shorter ways: aim at a place or instance, nearest instances, key combinations,
named refusals, one sheet for a plan's shots and no new file for a picture that shows the same."""
import os
import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import Mock

from cli import pw, sheet

STATE = dict(status="ok", target="p", world="w", actions=[dict(name="IA_MouseLook", handle="l", type="axis2d")],
             capabilities=dict(guard_aim=True, aim_point=True, chords=True, timed_input=True, experiments=True,
                               batch_shot=True, frame_capture=True, probe=True))


def sent(words, state=STATE, reply=None):
    """The fields of the submit that the command sends."""
    call = Mock(side_effect=[state, reply or dict(status="delivered")])
    pw.execute(call, pw.parse(words))
    return call.call_args.kwargs


def plan_steps(text, state=STATE):
    call = Mock(side_effect=[state, dict(status="completed", id="r", rows=[])])
    pw.execute(call, pw.parse(["plan", text, "--no-save"]))
    return call.call_args.kwargs["steps"]


class AimAtAPlace(unittest.TestCase):
    def test_a_place_and_an_instance_turn_the_camera_with_the_look_action(self):
        # Negative numbers and PowerShell's split X,Y,Z both reach the plugin as one place.
        for words in (["aim", "--at", "-100,20.5,3"], ["aim", "--at", "-100", "20.5", "3"]):
            args = pw.parse(words)
            self.assertIn("traverse @point --at=-100,20.5,3", args.steps, words)
            self.assertNotIn("shape", args.steps)
        step = plan_steps("aim --at -100,20.5,3; key E")[0]
        self.assertEqual((step["test"], step["actor"], step["at"], step["look"]), ("traverse", "@point", [-100, 20.5, 3], "l"))
        for name in ("key", "use", "jump", "jump_key", "fill", "flag", "require_hit", "instance"):
            self.assertNotIn(name, step, "the plugin refuses it for a place")
        steps = plan_steps("aim --mesh f00000000-1 --instance 12 --require-hit; key E")
        self.assertEqual([s["cmd"] for s in steps], ["track", "traverse", "wait", "key"])
        self.assertEqual((steps[1]["instance"], steps[1]["require_hit"]), (12, True))
        # An ordinary aim is as before, with its measurements and no new field.
        steps = plan_steps("aim --mesh f00000000-1; key E")
        self.assertEqual([s["cmd"] for s in steps], ["track", "traverse", "wait", "shape", "key"])
        self.assertNotIn("instance", steps[1])
        self.assertNotIn("require_hit", steps[1])

    def test_aim_guard_and_place(self):
        step = plan_steps("aim Gate --instance-at -42,7,3; key J")[1]
        self.assertEqual(step["instance_at"], [-42, 7, 3])
        self.assertTrue(step["guard_aim"])
        self.assertNotIn("guard_aim", plan_steps("aim Gate --allow-miss; key J")[1])
        old = dict(STATE, capabilities=dict(STATE["capabilities"]))
        del old["capabilities"]["guard_aim"]
        with self.assertRaisesRegex(pw.WireError, "guard_aim"):
            plan_steps("aim Gate; key J", old)
        from cli.verification import finalize
        result = dict(status="aim_blocked")
        finalize(result, [("damage", "FAIL")], verify=True)
        self.assertEqual(result["verdict"], "INCONCLUSIVE")

    def test_what_cannot_be_aimed_at_is_refused_before_input(self):
        for words in (["aim"], ["aim", "--at", "1,2"], ["aim", "--at", "1,2,3", "--require-hit"],
                      ["aim", "--at", "1,2,3", "--instance", "1"], ["aim", "Gate", "--instance", "-1"],
                      ["aim", "Gate", "--instance", "1", "--point", "left"], ["traverse", "@point"],
                      ["traverse", "t1", "--at", "1,2,3"], ["traverse", "@point", "--at", "1,2,3", "--key", "E"]):
            with self.assertRaises(SystemExit, msg=words), unittest.mock.patch("sys.stderr"):
                pw.parse(words)
        old = dict(STATE, capabilities=dict(STATE["capabilities"], aim_point=False))
        with self.assertRaisesRegex(pw.WireError, "aim_point"):
            plan_steps("aim --at 1,2,3", old)

    def test_view_restoration_cannot_interact(self):
        for target in ("@watch", "@view"):
            for flag, value in (("--key", "J"), ("--use", "IA_Fire"),
                                ("--jump", "IA_Jump"), ("--jump-key", "SpaceBar")):
                with self.subTest(target=target, flag=flag), self.assertRaises(SystemExit), unittest.mock.patch("sys.stderr"):
                    pw.parse(["traverse", target, "--restore-view", flag, value])
            self.assertTrue(pw.parse(["traverse", target, "--restore-view"]).restore_view)

    def test_client_preserves_cover_until_reaim_or_plain_mouse(self):
        blocked = dict(status="aimed", visibility_reason="in_way")
        delivered = dict(status="delivered")
        for tail in ("key J", "do IA_MouseLook", "stroke 1,0,3", "mouse 1 0 --hold J"):
            with self.subTest(tail=tail):
                call = Mock(side_effect=[STATE, blocked, dict(status="ok")])
                result = pw.execute(call, pw.parse(["plan", "--client", "traverse h1; read p1 pos; " + tail]))
                self.assertEqual((result["status"], result["step"]), ("aim_blocked", 3))
                self.assertEqual(result["rows"][-1]["status"], "aim_blocked")
                self.assertEqual(call.call_count, 3)
        for steps, replies in (("traverse h1 --allow-miss; key J", [blocked, delivered]),
                               ("traverse h1; mouse 1 0; key J", [blocked, delivered, delivered]),
                               ("traverse h1; traverse h2; key J", [blocked, dict(status="aimed"), delivered])):
            call = Mock(side_effect=[STATE, *replies])
            self.assertEqual(pw.execute(call, pw.parse(["plan", "--client", steps]))["status"], "completed")
            self.assertEqual(call.call_args.kwargs["key"], "J")

    def reply(self, **row):
        args = pw.parse(["aim", "Gate"])
        result = dict(status="completed", id="r", rows=[dict(step=2, cmd="traverse", status="aimed", **row)])
        return pw.live_output(1, result, args)

    def test_the_reply_says_why_the_crosshair_misses(self):
        hit = dict(visibility_target=False, visibility_hit="Wall_1.Mesh")
        for reason, said in (("target_no_collision", "no collision"), ("hit_behind_target", "lies behind it"),
                             ("nothing_hit", "nothing solid")):
            text = self.reply(visibility_reason=reason, **hit)
            self.assertIn("crosshair=" + reason, text)
            self.assertIn(said, text)
            self.assertNotIn("is in the way, or", text)
            self.assertNotIn("visibility_target=0", text)
        text = self.reply(visibility_reason="in_way", **hit)
        self.assertIn("visibility_target=0", text)
        self.assertIn("is in the way", text)
        # A target without collision is aimed at all the same, so no picture is needed.
        hint = pw.contextual_hint(dict(status="completed", rows=[
            dict(cmd="traverse", status="aimed", visibility_target=False, visibility_reason="target_no_collision")]),
            pw.parse(["plan", "aim Gate; key E"]))
        self.assertIn("a shot says whether it shows", hint)
        self.assertNotIn("Nothing is in the way", hint, "the trace ignores the player's own character")

    def test_a_place_or_instance_always_says_what_is_under_the_crosshair(self):
        text = self.reply(visibility_hit="Floor.Mesh#4", hit_cm=510, point_cm=512)
        self.assertIn('visibility_hit="Floor.Mesh#4"', text)
        self.assertIn("hit_cm=510", text)
        text = self.reply(instance=4, visibility_target=True, visibility_hit="Rocks.Mesh#4", hit_cm=510)
        self.assertIn("instance=4", text)
        self.assertIn("visibility_target=1", text)
        self.assertNotIn("visibility_hit", self.reply(visibility_target=True, visibility_hit="Gate"))
        text = self.reply(visibility_hit="None", point_cm=900)    # The sky.
        self.assertIn("crosshair=nothing_hit", text)
        self.assertNotIn("None", text)
        self.assertNotIn("None", self.reply(visibility_target=False, visibility_reason="target_no_collision",
                                            visibility_hit="None"))


class NearestInstances(unittest.TestCase):
    def test_one_call_lists_them(self):
        reply = dict(status="ok", total=54, truncated=True,
                     instances=[dict(index=7, cm=120, pos=[1, -2, 3], yaw=4)])
        call = Mock(return_value=reply)
        args = pw.parse(["nearby", "--instances", "f00000000-1", "--limit", "54"])
        text = pw.live_output(1, pw.execute(call, args), args)
        call.assert_called_once_with("read", query="instances", limit=54, mesh="f00000000-1")
        self.assertIn("total=54", text)
        self.assertIn("index=7 cm=120", text)
        call = Mock(return_value=dict(status="ok", actors=[], truncated=False))
        pw.execute(call, pw.parse(["nearby"]))
        call.assert_called_once_with("read", query="nearby", cm=1000, limit=5, **{"class": ""})

    def test_an_old_host_and_wrong_limits_are_refused(self):
        with self.assertRaisesRegex(pw.WireError, "instances host"):
            pw.execute(Mock(return_value=dict(status="unknown_query")), pw.parse(["nearby", "--instances", "m00000000"]))
        for words in (["nearby", "--limit", "16"], ["nearby", "--instances", "m", "--limit", "65"],
                      ["nearby", "--instances", "m", "--class", "X"]):
            with self.assertRaises(SystemExit, msg=words), unittest.mock.patch("sys.stderr"):
                pw.parse(words)


class NamedRefusals(unittest.TestCase):
    def refusal(self, words, state=STATE):
        call = Mock(return_value=state)
        with self.assertRaises(pw.WireError) as caught:
            pw.execute(call, pw.parse(words))
        self.assertNotIn("submit", [c.args[0] for c in call.call_args_list])
        return str(caught.exception)

    def test_an_unknown_field_is_named_with_the_valid_ones(self):
        for words in (["read", "p1", "look,camera"], ["plan", "key E; read p1 look"]):
            text = self.refusal(words)
            self.assertIn("unknown_field: 'look'", text, words)
            self.assertIn("pos,velocity,grounded", text)
            self.assertLessEqual(len(text), 250, "the CLI cuts a longer refusal")
        call = Mock(return_value=dict(status="ok"))
        pw.execute(call, pw.parse(["read", "p1", "pos,camera"]))
        call.assert_called_once_with("read", fields="pos,camera")

    def test_an_invalid_stroke_says_why(self):
        for path, said in (("1,2", "is not dx,dy,ticks"), ("300,0,4", "--total"), ("0,0,8", "does not move"),
                           ("a,b,3", "is not dx,dy,ticks")):
            for words in (["stroke", path], ["plan", "stroke " + path]):
                text = self.refusal(words)
                self.assertIn("invalid_stroke", text, words)
                self.assertIn(said, text, words)
                self.assertLessEqual(len(text), 250)
        self.assertEqual(pw.stroke_values("0.02,0,2"), [.02, 0, .02, 0])

    def test_a_total_distance_is_shared_by_the_ticks(self):
        options = sent(["stroke", "300,-40,4/0,8,2", "--total"])
        self.assertEqual(options["stroke"], [75, -10, 75, -10, 75, -10, 75, -10, 0, 4, 0, 4])
        self.assertEqual(sent(["stroke", "30,-4,4"])["stroke"], [30, -4] * 4)    # Per tick, as before.
        self.assertIn("Give it more ticks", self.refusal(["stroke", "900,0,4", "--total"]))

    def test_wait_states_its_limit(self):
        for words in (["plan", "wait 5"], ["wait", "5"]):
            self.assertIn("0.01 to 4 seconds", self.refusal(words))


class KeyCombinations(unittest.TestCase):
    def test_modifiers_are_held_for_one_key(self):
        for typed, key, held in (("Shift+3", "Three", ["LeftShift"]), ("Ctrl+Alt+C", "C", ["LeftControl", "LeftAlt"]),
                                 ("rightshift+Tab", "Tab", ["RightShift"])):
            options = sent(["key", typed])
            self.assertEqual((options["key"], options["modifiers"]), (key, held), typed)
        options = sent(["key", "3"])
        self.assertEqual(options["key"], "Three")
        self.assertNotIn("modifiers", options)
        step = plan_steps("key Shift+Three --ticks 5")[0]
        self.assertEqual((step["key"], step["modifiers"], step["ticks"]), ("Three", ["LeftShift"], 5))

    def test_a_wrong_combination_or_an_old_host_sends_nothing(self):
        for typed in ("Shift+", "Three+Shift", "Shift+Shift+A", "Shift+Ctrl"):
            with self.assertRaises(SystemExit, msg=typed), unittest.mock.patch("sys.stderr"):
                pw.parse(["key", typed])
        call = Mock(return_value=dict(STATE, capabilities={}))
        with self.assertRaisesRegex(pw.WireError, "chords"):
            pw.execute(call, pw.parse(["key", "Shift+E"]))
        call.assert_called_once_with("describe")


def png(path, width, height, paint=lambda x, y: (60, 90, 120)):
    raw = b"".join(b"\0" + bytes(v for x in range(width) for v in paint(x, y)) for y in range(height))
    chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    return str(path.resolve())


@unittest.skipUnless(os.name == "nt", "GDI+ reads the pixels")
class SamePicture(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_only_a_change_that_cannot_be_seen_is_the_same(self):
        base = (60, 90, 120)
        first = png(self.root / "a.png", 70, 45)
        noise = lambda x, y: tuple(v + ((x + y) % 2) * 6 - 3 for v in base)
        self.assertTrue(sheet.same_picture(first, first))
        self.assertTrue(sheet.same_picture(first, png(self.root / "noise.png", 70, 45, noise)))
        for name, paint, size in (
                ("dot", lambda x, y: (200, 90, 120) if x in (30, 31) and y in (10, 11) else base, (70, 45)),
                ("one_pixel", lambda x, y: (90, 90, 120) if (x, y) == (69, 44) else base, (70, 45)),
                ("faint_patch", lambda x, y: (64, 94, 124) if 16 <= x < 24 and 8 <= y < 16 else base, (70, 45)),
                ("faint_everywhere", lambda x, y: (63, 90, 120), (70, 45)),
                ("faint_edge", lambda x, y: (60, 90, 124) if x >= 64 else base, (70, 45)),
                ("size", lambda x, y: base, (70, 44))):
            self.assertFalse(sheet.same_picture(first, png(self.root / (name + ".png"), *size, paint)), name)

    def test_an_unlabelled_shot_says_its_step_once(self):
        frames = [dict(step=4, label=name, path=png(self.root / "Saved" / "PawnWire" / f"{name[-1]}.png", 320, 180))
                  for name in ("step 4", "door b")]
        tiles = sheet.compose_detailed(frames, self.root / "out", tile_width=320, legacy_labels=True,
                                       allow_external=True)["tiles"]
        self.assertEqual([tile["label"].count("step 4") for tile in tiles], [1, 1])
        self.assertIn("door b", tiles[1]["label"])

    def shots(self, *colours):
        rows = []
        for index, colour in enumerate(colours, 1):
            path = self.root / "Saved" / "PawnWire" / "Shots" / f"{os.urandom(16).hex()}.png"
            rows.append(dict(step=index, cmd="shot", status="ok", width=64, height=32,
                             path=png(path, 64, 32, lambda x, y: colour)))
        return rows

    def run_plan(self, rows, *options):
        words = "; ".join(f"wait .1; shot s{n}" for n in range(len(rows)))
        rows = [dict(r, step=2 * n + 2) for n, r in enumerate(rows)]
        args = pw.parse(["plan", words, "--no-save", *options])
        reply = dict(status="completed", id="r", rows=[x for r in rows for x in
                                                      (dict(step=r["step"] - 1, cmd="wait", status="completed"), r)])
        result = pw.execute(Mock(side_effect=[STATE, reply]), args)
        return result, pw.live_output(1, result, args)

    def test_shots_come_back_as_one_sheet_without_repeats(self):
        previous = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, previous)
        red, blue, green = (200, 0, 0), (0, 0, 200), (0, 200, 0)
        rows = self.shots(red, red, blue)
        result, text = self.run_plan(rows)
        self.assertTrue(Path(result["sheet"]).is_file())
        self.assertEqual(result["rows"][3]["same_as"], "step2")
        self.assertIn("pictures=3 unchanged=1", text)
        self.assertNotIn(rows[0]["path"], text)
        self.assertNotIn(rows[2]["path"], text)
        # The next command's first picture shows what the last one showed: no file for it.
        again = self.shots(blue)
        result, text = self.run_plan(again, "--open")
        self.assertIn("pictures=1 unchanged=1", text)
        self.assertIn("same_as=the_previous_shot", text)
        self.assertNotIn(again[0]["path"], text)
        self.assertNotIn("sheet", result)
        # Another chat may have taken that earlier picture, so the answer names its file.
        self.assertIn(rows[2]["path"], text.replace("\\\\", "\\"))
        args = pw.parse(["shot"])
        reply = self.shots(blue)[0]
        text = pw.live_output(1, pw.execute(Mock(return_value=reply), args), args)
        self.assertIn("nothing new to open", text)
        self.assertNotIn(reply["path"], text)
        self.assertIn("path=" + rows[2]["path"], text)
        reply = self.shots(green)[0]
        text = pw.live_output(1, pw.execute(Mock(return_value=reply), args), args)
        self.assertIn("path=" + reply["path"], text)
        # Single files on request, and more than four shots on one larger sheet.
        rows = self.shots(red, blue)
        result, text = self.run_plan(rows, "--sheet", "none", "--open")
        self.assertNotIn("sheet", result)
        self.assertIn(rows[0]["path"].replace("\\", "\\\\"), text.replace("\\", "\\\\").replace("\\\\\\\\", "\\\\"))
        result, _ = self.run_plan(self.shots(*((n * 20, 0, 0) for n in range(1, 8))))
        self.assertNotIn("sheet_error", result)
        self.assertTrue(Path(result["sheet"]).is_file())
        self.assertEqual([r.get("on_sheet") for r in result["rows"] if r["cmd"] == "shot"], [True] * 7)


if __name__ == "__main__":
    unittest.main()
