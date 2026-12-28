# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Offline checks of looking less: pictures kept until asked for, shorter replies, the form of a deformed mesh,
what a picture shows of its target, a walk to a place, optional steps and a key held under wheel notches."""
import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from cli import pw, scenarios
from tests.test_fewer_steps import STATE, plan_steps, sent

ADAPTED = dict(STATE, adapter_revision=1)
MESH = "f0A1B2C3D-4"


def reply(result, *words):
    return pw.live_output(7, result, pw.parse(list(words or ["plan", "wait .1"])))


def shot(step, **more):
    return dict(step=step, cmd="shot", status="ok", capture="c%016x" % step, quality="sample", source="viewport",
                path=f"C:/Saved/{step}.png", label=f"step {step}", **more)


def done(*rows, **more):
    return dict(status="completed", id="0123456789abcdef", rows=list(rows), **more)


def player_replies():
    miss = dict(step=1, cmd="traverse", status="aimed", visibility_target=False,
                visibility_reason="in_way", visibility_hit="Wall.Mesh")
    press = dict(step=2, cmd="key", status="delivered", key="J")
    query = dict(cmd="adapter", name="demo.item", args={"id": "a"}, world="w")
    read = dict(query, step=1, status="ok", fields={"amount": 38}, subject={"mesh": "f1"}, sim_s=1.25)
    loss = dict(press, world="w", delta=["component_gone f1 Box"])
    failed = dict(query, step=3, status="probe_unavailable")
    return done(miss, press), dict(done(read, loss, failed), status="probe_unavailable", partial=True)


class PlayerEvidence(unittest.TestCase):
    def test_miss_and_query_history(self):
        aimed, lost = player_replies()
        self.assertIn("aim_missed", reply(aimed).splitlines()[0])
        aimed["rows"][0] = dict(cmd="traverse", step=1, status="aimed", visibility_target=True)
        self.assertNotIn("aim_missed", reply(aimed))
        before, change, failed = lost["rows"]
        line = reply(lost)
        for fact in ("demo.item", "id=a", "Last read of this query s1", "amount=38", "s2 component_gone f1"):
            self.assertIn(fact, line)
        change["delta"] = ["component_gone f10 Box"]
        self.assertNotIn("s2 component_gone f1", reply(lost).splitlines()[-1])
        for mismatch in (dict(args={"id": "b"}), dict(world="new"), dict(name="demo.other")):
            lost["rows"][-1] = dict(failed, **mismatch)
            self.assertIn("No earlier", reply(lost))
        lost["rows"] = [dict(failed, status="provider_failed")]
        self.assertIn("No earlier", reply(lost))


class PicturesAreKept(unittest.TestCase):
    def test_a_plan_reply_counts_its_pictures_and_names_the_command_for_the_paths(self):
        result = done(shot(1), shot(2, same_as="step1"), sheet="C:/Saved/sheet.png")
        text = reply(result)
        self.assertIn("pictures=2 unchanged=1 kept, paths: pictures 01234567", text)
        self.assertNotIn(".png", text)
        self.assertNotIn("capture=", text)
        opened = reply(result, "plan", "wait .1", "--open")
        self.assertIn("sheet=C:/Saved/sheet.png", opened)
        self.assertNotIn("pictures 01234567", opened)
        # --json and a standalone shot are as before.
        self.assertIn("C:/Saved/1.png", reply(result, "plan", "wait .1", "--json"))
        alone = reply(dict(status="ok", width=4, height=3, path="C:/Saved/9.png"), "shot")
        self.assertIn("path=C:/Saved/9.png", alone)

    def test_a_picture_that_failed_and_one_after_an_event_keep_their_line(self):
        failed = dict(step=1, cmd="shot", status="capture_failed", quality="sample", source="viewport")
        text = reply(dict(status="capture_failed", id="abc", step=1, rows=[failed]))
        self.assertIn("s1 shot capture_failed", text)
        self.assertNotIn("pictures=", text)
        self.assertIn("s2 shot ok since_event_ms=67", reply(done(shot(2, since_event_ms=67))))

    def test_the_command_finds_the_files_of_the_latest_plan_or_a_named_one(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, PAWNWIRE_OUTPUT_DIR=folder):
            self.assertEqual(pw.pictures(pw.parse(["pictures"]))["status"], "no_pictures")
            pw.keep_pictures(done(shot(1), shot(2), sheet="C:/Saved/first.png"))
            pw.keep_pictures(dict(done(shot(3)), id="fedcba9876543210"))
            latest = pw.pictures(pw.parse(["pictures"]))
            self.assertIn("path=C:/Saved/3.png", reply(latest, "pictures"))
            named = pw.pictures(pw.parse(["pictures", "01234567"]))
            self.assertEqual(reply(named, "pictures"), "path=C:/Saved/first.png")
            self.assertEqual(pw.pictures(pw.parse(["pictures", "99"]))["status"], "no_pictures")
            pw.keep_pictures(done(dict(step=1, cmd="wait", status="completed")))
            self.assertEqual(pw.pictures(pw.parse(["pictures"]))["plan"], "fedcba9876543210", "no pictures, no record")
            # It reads a file, so it answers with the editor closed.
            said = io.StringIO()
            with patch.object(sys, "argv", ["pw", "pictures"]), contextlib.redirect_stdout(said), \
                    patch.object(pw, "select", Mock(side_effect=pw.WireError("no_session"))):
                self.assertEqual(pw.main(), 0)
            self.assertEqual(said.getvalue().strip(), "step=3 label=\"step 3\" capture=c0000000000000003 "
                                                      "path=C:/Saved/3.png")


class ShorterReplies(unittest.TestCase):
    def test_marks_that_say_all_is_usual_are_left_out(self):
        aim = dict(step=1, cmd="traverse", status="aimed", error_deg=.3, quality="first_observed", source="runner")
        read = dict(step=2, cmd="read", status="ok", look=[1, 0, 0], quality="sample", source="game_thread")
        text = reply(done(aim, read))
        self.assertIn("s1 traverse aimed error_deg=0.3", text)
        self.assertIn("s2 read ok look=", text)
        for mark in ("quality=", "source=", "id=", "step=1", "cmd="):
            self.assertNotIn(mark, text)
        # Anything unusual is said.
        odd = reply(done(dict(read, quality="stale")))
        self.assertIn("quality=stale source=game_thread", odd)

    def test_a_plan_that_stopped_keeps_its_id_and_every_value(self):
        row = dict(step=1, cmd="adapter", status="condition_failed", name="shop.till", fields=dict(coins=3, open=False))
        text = reply(dict(status="condition_failed", id="0123456789abcdef", step=1, rows=[row]))
        self.assertIn("id=0123456789abcdef", text)
        self.assertIn("s1 shop.till condition_failed coins=3 open=false", text)
        fine = reply(done(dict(row, status="ok")))
        self.assertIn("s1 shop.till coins=3 open=false", fine)
        self.assertNotIn("id=", fine)

    def test_a_change_names_its_mesh_once_and_keeps_each_size(self):
        line = "bounds_changed f1 ProceduralMeshComponent_2 M_Paint owner=Easel_0(existing) size_cm=V(X={}, Y=20.00, Z=5.00)"
        row = dict(step=1, cmd="key", key="E", status="delivered",
                   delta=["montage None -> Swing", line.format("264.68"), line.format("66.32"), line.format("66.31")])
        text = reply(done(row))
        self.assertIn("s1 E delivered montage None -> Swing | bounds_changed f1 ProceduralMeshComponent_2 M_Paint "
                      "owner=Easel_0 size_cm=265x20x5, 66.3x20x5", text)
        self.assertEqual(text.count("ProceduralMeshComponent_2"), 1)
        self.assertEqual(text.count("66.3x20x5"), 1, "the same size seen again says nothing")
        # A step with a row of its own says both on one line.
        aim = dict(step=3, cmd="traverse", status="aimed", error_deg=.1, delta=["view R(Y=2.00)"])
        self.assertIn("s3 traverse aimed error_deg=0.1 | view R(Y=2.00)", reply(done(aim)))
        # What changed while a kept picture was taken is a value too.
        shot = dict(step=4, cmd="shot", status="ok", path="C:/Saved/4.png", capture="c4", late_ms=40,
                    delta=["airborne", "velocity V(X=5.00)"])
        self.assertIn("s4 shot ok late_ms=40 | airborne | velocity V(X=5.00)", reply(done(shot)))

    def test_a_finished_plan_read_again_is_printed_like_its_reply(self):
        rows = [dict(step=1, cmd="key", key="E", status="delivered", delta=["montage None -> Swing"], seq=91, ms=5.5),
                dict(step=2, cmd="shot", status="ok", path="C:/Saved/2.png", capture="c2", sim_s=3.5)]
        result = dict(done(*rows), cleanup=True, world="w")
        text = reply(result, "collect", "0123456789abcdef")
        self.assertIn("s1 E delivered montage None -> Swing", text)
        self.assertIn("path=C:/Saved/2.png", text, "a lost reply took the pictures with it")
        self.assertNotIn("seq", text)
        self.assertIn('"seq":91', reply(result, "collect", "0123456789abcdef", "--json"))
        self.assertIn('"status":"running"', reply(dict(status="running", id="0" * 16), "collect", "0" * 16))

    def test_a_report_read_does_not_echo_the_request(self):
        result = dict(status="ok", values=dict(report=dict(status="ok", name="Till_0", fields=dict(coins=3))),
                      config=dict(include="report"), reports=["shop.a", "shop.b"], tick=4, target="t", world="w")
        text = reply(result, "inspect", "t1", "--report", "shop.a")
        self.assertIn('"coins":3', text)
        self.assertIn('"world":"w"', text)
        self.assertNotIn("shop.b", text)
        self.assertIn("shop.b", reply(result, "inspect", "t1", "--report", "shop.a", "--json"))


def synthetic_plan():
    rows = []
    for step, cmd in enumerate(("track", "shape"), 1):
        delta = [
            f"bounds_changed f0A1B2C3D-{i} Panel_{i} M_Paint owner=Stand_{i}(existing) "
            f"size_cm=V(X={step}.00, Y=20.00, Z=30.00)" for i in range(8)
        ]
        rows.append(dict(step=step, cmd=cmd, status="ok", watch="w1", name="Panel_4",
                         basis="vertices", width=20, height=30, bow=0, delta=delta,
                         suppressed=2, delta_incomplete=True))
    return done(*rows)


SYNTHETIC_ARGS = ("plan", "track --mesh f0A1B2C3D-4; shape")


class FocusedOutput(unittest.TestCase):
    def test_frozen_track_and_shape(self):
        result = synthetic_plan()
        text = reply(result, *SYNTHETIC_ARGS)
        self.assertLessEqual(len(text.encode()), 2709 * .60)  # Original synthetic rendering at 9c693aa.
        self.assertEqual(text.count(f"bounds_changed {MESH}"), 2)
        for step in (1, 2):
            self.assertEqual(text.count(f"X={step}.00"), 1)
        self.assertEqual(text.count("+2 more incomplete"), 2)
        self.assertIn("14 bounds_changed", text)
        self.assertIn("collect 0123456789abcdef --json", text)
        self.assertEqual(reply(result, *SYNTHETIC_ARGS, "--json").count("bounds_changed"), 16)
        self.assertEqual(result, synthetic_plan())

    def test_unfocused_ambiguous_and_unrecoverable(self):
        result = synthetic_plan()
        for row in result["rows"]:
            row.pop("name")
        text = reply(result, *SYNTHETIC_ARGS)
        self.assertEqual(text.count("bounds_changed"), 16)
        for row in result["rows"]:
            row.update(cmd="key", status="delivered")
        self.assertEqual(reply(result).count("bounds_changed"), 16)
        result = synthetic_plan()
        result["rows"][0]["name"] = "Panel_0"
        result["rows"][0]["delta"].append("actor_appeared Stand")
        text = reply(result, *SYNTHETIC_ARGS)
        self.assertEqual(text.count("Panel_0"), 2)
        self.assertEqual(text.count("Panel_4"), 2)
        self.assertIn("actor_appeared Stand", text)
        result.pop("id")
        self.assertEqual(reply(result, *SYNTHETIC_ARGS).count("bounds_changed"), 16)

    def test_occupied_is_not_recommended_twice(self):
        for reason in ("hit_behind_target", "in_way", None):
            row = dict(step=1, cmd="traverse", status="aimed", visibility_target=False, visibility_reason=reason)
            self.assertIn("--point occupied", reply(done(row), "aim", "Gate"))
            for words in (("aim", "Gate", "--point", "occupied"), ("plan", "aim Gate --point=occupied"),
                          ("plan", "aim Gate --point   'occupied'")):
                self.assertNotIn("--point occupied", reply(done(row), *words))

    def test_only_copy_a_known_plain_drag(self):
        track = dict(step=1, cmd="track", status="ok", watch="w1234ABCD-5", basis="vertices")
        stroke = dict(step=2, cmd="stroke", status="delivered", delta=["view moved"])
        steps = "track Gate; stroke 1,0,8 --hold LeftMouseButton"
        text = reply(done(track, stroke), "plan", steps)
        command = "gesture --watch w1234ABCD-5 --hold LeftMouseButton --drag=1,0,8"
        self.assertIn(command, text)
        self.assertEqual(pw.parse(command.split()).workflow, "gesture")
        for case, plan in ((dict(track, watch="w1; key J"), steps), (track, steps+" --total"),
                           (track, "track Gate; stroke 1,0,8"), (track, steps+"; stroke 2,2,2")):
            self.assertNotIn("gesture --watch", reply(done(case, stroke), "plan", plan))


class FormOfADeformedMesh(unittest.TestCase):
    FORM = dict(handle=MESH, name="ProceduralMeshComponent_2", size_cm=[10, 300, 40], size_before_cm=[10, 200, 40],
                bow=-69.2, bow_before=0, concavity=.215, symmetry=.907, holes=0)

    def test_one_line_replaces_the_size_changes_of_that_mesh_only(self):
        line = "{} {} ProceduralMeshComponent_2 M_Paint owner=Easel_0(existing) size_cm=V(X=1.00, Y=2.00, Z=3.00)"
        row = dict(step=1, cmd="key", key="E", status="delivered",
                   delta=[line.format("bounds_changed", MESH), line.format("bounds_changed", "f9"),
                          line.format("material_changed", MESH)])
        text = reply(done(row, form=self.FORM))
        self.assertIn(f"form {MESH} ProceduralMeshComponent_2 size_cm=10x200x40->10x300x40 bow=0->-69 "
                      f"concavity=0.215 symmetry=0.907 holes=0 | outline: shape {MESH} --fine", text)
        self.assertNotIn(f"bounds_changed {MESH}", text)
        self.assertIn("bounds_changed f9", text)
        self.assertIn(f"material_changed {MESH}", text)
        self.assertIn(f"bounds_changed {MESH}", reply(done(row)), "without a form line nothing is left out")

    def test_estimates_are_labelled_and_never_promoted(self):
        for quality in ("bounds_estimate", "vertex_estimate_includes_unreferenced", "sampled_estimate"):
            row = dict(status="unavailable_measure", contour_quality=quality,
                       estimate=dict(width=100, height=48, bow=10))
            for line in (pw.checkpoint(row), pw.form_line(dict(row, handle=MESH, size_cm=[0, 200, 48]))):
                self.assertIn("approx(width=100 height=48 bow=10)", line)
                self.assertIn("contour_quality=" + quality, line)
            self.assertNotIn("width", row)
        empty = pw.checkpoint(dict(status="ok", contour_quality="empty"))
        self.assertEqual(empty, "contour_quality=empty")
        exact = pw.checkpoint(dict(status="ok", width=100, height=48, bow=10, contour_quality="projected_mask"))
        self.assertEqual(exact, "100x48 bow=10 contour_quality=projected_mask")

    def test_shape_takes_a_mesh_handle_alone_and_in_a_plan(self):
        call = Mock(return_value=dict(status="ok"))
        pw.execute(call, pw.parse(["shape", MESH, "--fine"]))
        self.assertEqual(call.call_args.kwargs, dict(query="shape", mesh=MESH, fine=True))
        pw.execute(call, pw.parse(["shape", "w12"]))
        self.assertEqual(call.call_args.kwargs, dict(query="shape", watch="w12"))
        step, = plan_steps(f"shape {MESH} --fine")
        self.assertEqual((step["cmd"], step["mesh"], step["fine"]), ("shape", MESH, True))
        for text in ("shape w12", "shape"):
            with self.assertRaises(pw.WireError, msg=text):
                plan_steps(text)


class WhatAPictureShows(unittest.TestCase):
    def test_the_reply_says_it_for_each_picture_with_a_target(self):
        text = reply(done(shot(1, target_view="blocked_by=Hero_0(2_of_5_points)"), shot(2, target_view="in_view"),
                          shot(3)))
        self.assertIn("s1 shot blocked_by=Hero_0(2_of_5_points)", text)
        self.assertIn("s2 shot in_view", text)
        self.assertNotIn("s3 shot", text)
        self.assertIn("pictures=3 kept", text)


class WalkToAPlace(unittest.TestCase):
    STATE = dict(STATE, actions=[*STATE["actions"], dict(name="IA_Move", handle="m", type="axis2d")])

    def test_walk_is_a_traverse_to_a_place_with_the_move_action(self):
        for words, far, nav in (("walk -100,20,3", 100, None), ("walk --at 1,2,3 --range 250 --nav", 250, True)):
            step, = plan_steps(words, self.STATE)
            self.assertEqual((step["cmd"], step["actor"], step["range"], step.get("nav")), ("traverse", "@point", far, nav))
            self.assertEqual((step["move"], step["look"]), ("m", "l"))
        step = sent(["walk", "-100,20,3"], self.STATE, dict(status="aimed"))
        self.assertEqual((step["at"], step["range"]), ([-100, 20, 3], 100))
        # aim --at still only turns, and a place still takes no key.
        self.assertNotIn("move", plan_steps("aim --at 1,2,3", self.STATE)[0])
        for words in (["traverse", "@point", "--at", "1,2,3", "--range", "90", "--key", "E"], ["walk"],
                      ["walk", "1,2,3", "--range", "0"]):
            with self.assertRaises(SystemExit, msg=words), patch("sys.stderr"):
                pw.parse(words)


class OptionalSteps(unittest.TestCase):
    def test_only_a_step_that_looks_or_waits_can_be_optional(self):
        steps = plan_steps(f"adapter read shop.till --optional; track --mesh {MESH} --optional; shape --optional; "
                           "await montage Wave --optional; adapter wait shop.sale --optional",
                           dict(ADAPTED, capabilities=dict(ADAPTED["capabilities"], art_events=True, pawn_art=True)))
        self.assertEqual([s.get("optional") for s in steps], [True] * 5)
        self.assertNotIn("optional", plan_steps("adapter read shop.till", ADAPTED)[0])
        for text in ("key E --optional", "until grounded=true --optional", "expect pawn:Coins=1 within=1 --optional",
                     "walk 1,2,3 --optional", "track x; shape --optional --check bow>1",
                     "if_fact shop.till open=true --optional; end"):
            with self.assertRaises(pw.WireError, msg=text):
                plan_steps(text, ADAPTED)

    def test_no_case_can_hold_an_optional_step(self):
        case = dict(version=1, steps=["adapter read shop.till --optional"], checks=[])
        with self.assertRaisesRegex(ValueError, "cannot be --optional"):
            scenarios.expand(case, "main")
        scenarios.expand(dict(case, steps=["wait .1"]), "main")

    def test_a_wait_has_a_limit_of_its_own_in_a_plan(self):
        steps = plan_steps("adapter wait shop.sale; adapter wait shop.sale --timeout 2; adapter read shop.till", ADAPTED)
        self.assertEqual([s.get("timeout") for s in steps], [10, 2, None])

    def test_a_plan_that_stops_on_an_absent_thing_names_the_way_on(self):
        row = dict(step=2, cmd="adapter", status="probe_unavailable", name="shop.till")
        result = dict(status="probe_unavailable", id="abc", step=2, rows=[row])
        self.assertIn("--optional on step 2", reply(result))
        other = dict(result, status="invalid_probe", rows=[dict(row, status="invalid_probe")])
        self.assertNotIn("--optional", reply(other))
        # What was missed says so, with what the host would have said.
        missed = reply(done(dict(row, status="none", reason="probe_unavailable")))
        self.assertIn("s2 shop.till none", missed)


class KeyHeldUnderTheWheel(unittest.TestCase):
    def test_the_notches_are_overlay_taps_inside_one_hold(self):
        fields = sent(["key", "LeftShift", "--scroll", "-3"])
        self.assertEqual((fields["test"], fields["key"], fields["ticks"]), ("key", "LeftShift", 7))
        self.assertEqual(fields["overlay"], [dict(key="MouseScrollDown", start=s, ticks=1) for s in (1, 3, 5)])
        step, = plan_steps("key F --scroll 16")
        self.assertEqual((step["ticks"], len(step["overlay"]), step["overlay"][0]["key"]), (33, 16, "MouseScrollUp"))
        self.assertNotIn("overlay", sent(["key", "F"]))
        for words in (["key", "F", "--scroll", "0"], ["key", "F", "--scroll", "17"],
                      ["key", "F", "--scroll", "2", "--ticks", "9"]):
            with self.assertRaises(SystemExit, msg=words), patch("sys.stderr"):
                pw.parse(words)


if __name__ == "__main__":
    unittest.main()
