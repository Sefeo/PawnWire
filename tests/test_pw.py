# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
import io
import json
import struct
import unittest
from unittest.mock import Mock

from cli import pw
from tests.host import action_host, single_submission


class ProtocolTests(unittest.TestCase):
    def test_lab_refusal_text_and_json(self):
        args = pw.parse(["plan", "hold"])
        raw = pw.parse(["plan", "hold", "--json"])
        for status in ("set_refused", "invoke_refused"):
            for reason, hint in (("not_found", "live target"), ("protected", "public"),
                                 ("read_only", "writable"), ("type", "scalar"), ("range", "range"),
                                 ("policy", "Lab restrictions"), ("paused", "pause owner"),
                                 ("breakpoint", "debugger"), ("future_reason", "")):
                refusal = dict(status=status, reason=reason)
                row = dict(refusal, cmd="setup", step=1, operation=status.split("_")[0])
                for result in (refusal, dict(status=status, rows=[row])):
                    with self.subTest(result=result):
                        text = pw.live_output(42, result, args)
                        self.assertIn(status, text)
                        self.assertIn("reason=" + reason, text)
                        if hint:
                            self.assertIn(hint, text)
                            self.assertIn("completed steps", text)
                        else:
                            self.assertNotIn("Hint:", text)
                        self.assertEqual(json.loads(pw.live_output(42, result, raw)), dict(pid=42, **result))
        for status, hint in (("paused", "pause owner"), ("breakpoint", "debugger"),
                             ("requires_standalone", "single-player")):
            self.assertIn(hint, pw.diagnostic(dict(status=status)))
        for status in ("future_status", "disconnected", "response_timeout"):
            self.assertNotIn("writable", pw.diagnostic(dict(status=status, reason="read_only")))

    def test_surface_plan(self):
        state = action_host(surface_parameters=True)
        args = pw.parse(["plan", "--surface", "m1", "--slot", "2", "--params", "Tint, Base Texture", "key J"])
        sent = single_submission(state, args)
        self.assertEqual((sent["surface"], sent["slot"], sent["parameters"]), ("m1", 2, ["Tint", "Base Texture"]))
        listing = single_submission(state, pw.parse(["plan", "--surface", "player", "wait .1"]))
        self.assertEqual(listing["slot"], 0)
        self.assertNotIn("parameters", listing)
        self.assertNotIn("surface", single_submission(state, pw.parse(["plan", "key J"])))
        for invalid in (["--slot", "-1"], ["--params", "a,A"], ["--params", "a,,b"],
                        ["--params", "a,b,c,d,e,f,g,h,i"], ["--client"]):
            with self.assertRaises(pw.WireError):
                single_submission(state, pw.parse(["plan", "--surface", "player", *invalid, "key J"]))
        with self.assertRaisesRegex(pw.WireError, "require --surface"):
            single_submission(state, pw.parse(["plan", "--params", "Tint", "key J"]))

    def test_art_owner(self):
        state = action_host(pawn_art=True, art_owner=True)
        args = pw.parse(["plan", "--art-owner", "a1", "--art-fx", "Gale", "key Q"])
        sent = single_submission(state, args)
        self.assertEqual((sent["art"], sent["art_owner"], sent["art_fx"]), (True, "a1", "Gale"))
        with self.assertRaisesRegex(pw.WireError, "selectors"):
            single_submission(state, pw.parse(["plan", "--art-fx", " ", "key Q"]))

    def test_pawn_art_is_opt_in(self):
        state = action_host(pawn_art=True)
        self.assertNotIn("art", single_submission(state, pw.parse(["plan", "key J"])))
        self.assertTrue(single_submission(state, pw.parse(["plan", "--art", "key J"]))["art"])

    def test_await_art_events(self):
        state = action_host(pawn_art=True, art_events=True)
        args = pw.parse(["plan", "key J; await fx CastBurst --timeout 2; await montage; await montage Cast"])
        sent = single_submission(state, args)
        self.assertTrue(sent["art"])
        self.assertEqual(sent["steps"][1:], [
            dict(cmd="await_event", kind="fx", timeout=2.0, name="CastBurst"),
            dict(cmd="await_event", kind="montage", timeout=3),
            dict(cmd="await_event", kind="montage", timeout=3, name="Cast")])
        for steps, reason in (("await fx", "selector_required"),
                              ("await fx ' '", "1 to 128"),
                              ("await montage " + "x" * 129, "1 to 128"),
                              ("await fx CastBurst --timeout 11", "between 0.01 and 10"),
                              ("await stable", "stable_requires_bound_watch")):
            with self.subTest(steps=steps), self.assertRaisesRegex(pw.WireError, reason):
                pw.run_plan(Mock(return_value=state), pw.parse(["plan", steps]))
        with self.assertRaisesRegex(pw.WireError, "unavailable with --client"):
            pw.run_plan(Mock(return_value=state), pw.parse(["plan", "--client", "await montage"]))
        for branch in ("if changed; await fx A; end", "if changed; wait .1; else; await montage; end"):
            with self.subTest(branch=branch), self.assertRaisesRegex(pw.WireError, "inside an if branch"):
                pw.run_plan(Mock(return_value=state), pw.parse(["plan", "observe --mark a; observe --compare a; " + branch]))
        probing = pw.parse(["plan", "await fx CastBurst"])
        probing.probe = True
        with self.assertRaisesRegex(pw.WireError, "unavailable in probe"):
            pw.run_plan(Mock(return_value=state), probing)
        checked = pw.run_plan(Mock(), pw.parse(["plan", "--validate", "key J; await fx CastBurst"]))
        self.assertEqual(checked["validation"], "syntax_only")

    def test_await_rows_are_printed(self):
        rows = [dict(cmd="await_event", step=2, status="ok", source="CastBurst", n=1, late_ms=12),
                dict(cmd="shot", step=3, status="ok", path="x.png", since_event_ms=67),
                dict(cmd="await_event", step=4, status="event_timeout", note="no bound effect matches the name")]
        text = pw.render_result(1, dict(status="event_timeout", step=4, rows=rows), pw.parse(["plan", "wait .1"]))
        for part in ("source=CastBurst", "n=1", "late_ms=12", "since_event_ms=67", "no bound effect matches"):
            self.assertIn(part, text)

    def test_pose_plan(self):
        state = action_host(pawn_art=True, pose_samples=True)
        args = pw.parse(["plan", "--pose", "hand_r, hand_l", "--pose-space", "world",
                         "--attachment", "CastBurst", "key T"])
        sent = single_submission(state, args)
        self.assertEqual(sent["pose"], ["hand_r", "hand_l"])
        self.assertEqual((sent["pose_space"], sent["attachment"], sent["art"]), ("world", "CastBurst", True))
        plain = single_submission(state, pw.parse(["plan", "--pose", "hand_r", "wait .1"]))
        self.assertEqual(plain["pose"], ["hand_r"])
        self.assertNotIn("pose_space", plain)
        self.assertNotIn("attachment", plain)
        self.assertTrue(plain["art"])
        for invalid in (["--pose-space", "world"], ["--attachment", "CastBurst"]):
            with self.assertRaisesRegex(pw.WireError, "require --pose"):
                single_submission(state, pw.parse(["plan", *invalid, "key T"]))
        for bad in ("", "hand_r,hand_r", "hand_r,HAND_R", "a,b,c,d,e", "a,,b", "x" * 129):
            with self.assertRaises(pw.WireError):
                single_submission(state, pw.parse(["plan", "--pose", bad, "key T"]))
        with self.assertRaisesRegex(pw.WireError, "attachment"):
            single_submission(state, pw.parse(["plan", "--pose", "hand_r", "--attachment", " ", "key T"]))
        with self.assertRaises(SystemExit):
            pw.parse(["plan", "--pose", "hand_r", "--pose-space", "bogus", "key T"])

    def test_pose_compare(self):
        import json
        import tempfile
        from pathlib import Path
        from cli import posecompare
        base_point = dict(name="hand_r", kind="socket", first_cm=[0, 0, 0], last_cm=[10, 0, 0],
                          peak_cm=[20, 0, 0], excursion_cm=20, peak_ms=100, step_cm=4, step_ms=50)
        att = dict(component="CastBurst", relative_to="hand_r", min_cm=2, max_cm=2, end_cm=2,
                   peak_ms=100, peak_offset_cm=[2, 0, 0])
        a = dict(pose=dict(space="player", mesh="M", subject="P1", scale=[1, 1, 1], status="observed",
                           samples=30, skipped=0, max_gap_ms=16, points=[base_point], attachment=att))
        b_point = dict(base_point, peak_cm=[24, 0, 0], excursion_cm=24)
        b_att = dict(att, max_cm=27, peak_offset_cm=[27, 0, 0])
        b = dict(space="player", mesh="M", subject="P1", scale=[1, 1, 1], status="observed",
                 samples=30, skipped=0, max_gap_ms=16, points=[b_point], attachment=b_att)
        diff = posecompare.compare(a, b)
        self.assertTrue(diff["comparable"])
        self.assertEqual(diff["warnings"], [])
        self.assertEqual(diff["points"][0]["excursion_delta_cm"], 4)
        self.assertEqual(diff["points"][0]["peak_shift_cm"], 4)
        self.assertEqual(diff["attachment"]["max_delta_cm"], 25)
        self.assertEqual(diff["attachment"]["peak_offset_shift_cm"], 25)
        bad = dict(b, space="world", binding_lost=True, status="partial",
                   points=[dict(b_point, name="hand_l")])
        flagged = posecompare.compare(a, bad)
        self.assertFalse(flagged["comparable"])
        self.assertTrue(any("space changed" in w for w in flagged["warnings"]))
        self.assertTrue(any("binding_lost" in w for w in flagged["warnings"]))
        with tempfile.TemporaryDirectory() as tmp:
            f1, f2 = Path(tmp) / "a.json", Path(tmp) / "b.json"
            f1.write_text(json.dumps(a), encoding="utf8")
            f2.write_text(json.dumps({"pose": b}), encoding="utf8")
            args = pw.parse(["pose-compare", str(f1), str(f2)])
            self.assertEqual(args.cmd, "pose-compare")
            self.assertTrue(posecompare.compare_files(f1, f2)["comparable"])
            with self.assertRaises(ValueError):
                posecompare.compare_files(f1, f1.parent / "missing.json")

    @staticmethod
    def _cast(**extra):
        """One cast as the native observer reports it."""
        return dict(dict(
            owner="/Game/ThirdPerson/Blueprints/BP_ThirdPersonCharacter.BP_ThirdPersonCharacter_C",
            scope="pawn_at_arm", animation_bound=True, spawn_watch=True,
            components=[
                dict(component="CharacterMesh0", asset="/Game/M/SKM_Quinn.SKM_Quinn", parent="CollisionCylinder",
                     socket="None", visible_flag=True, scale="X=1.000 Y=1.000 Z=1.000"),
                dict(component="CastBurst", asset="/Game/LevelPrototyping/JumpPad/NS_JumpPad.NS_JumpPad",
                     parent="CharacterMesh0", socket="hand_r", visible_flag=True,
                     scale="X=0.200 Y=0.200 Z=0.200", active=True)],
            events=[dict(event="montage_start", arm_ms=0, source="MM_Pistol_Fire_Montage",
                         first_sequence="/Game/Anims/MM_Pistol_Fire.MM_Pistol_Fire"),
                    dict(event="activated", arm_ms=307, source="CastBurst")]), **extra)

    def test_art_text_is_short_and_json_stays_complete(self):
        art = self._cast()
        text = "\n".join(pw.art_lines(art))
        self.assertLessEqual(len(text.encode("utf8")), 400)
        self.assertIn("coverage=complete", text)
        self.assertIn("307ms activated CastBurst", text)
        self.assertNotIn("/Game/", text)
        result = dict(status="completed", id="i", art=art, rows=[])
        self.assertNotIn("/Game/", pw.render_result(1, result, pw.parse(["plan", "wait .1"])))
        full = pw.render_result(1, result, pw.parse(["plan", "--json", "wait .1"]))
        self.assertIn(art["owner"], full)
        self.assertIn(art["components"][1]["asset"], full)

    def test_surface_text_prints_names_and_json_keeps_paths(self):
        mid = "/Game/Maps/UEDPIE_0_L.L:PersistentLevel.BP_C_0.Mesh0.MID_Skin_0"
        surface = dict(slot=0, material_changed=False, changed={"Base": dict(texture="/Game/T/T_New.T_New")},
                       before=dict(material=mid, parent="/Game/M/MI_Skin.MI_Skin", parameters={
                           "Base": dict(texture="/Game/T/T_Old.T_Old"), "Tint": dict(vector=[0.43229201436042786, 1])}))
        result = dict(status="completed", id="x", surface=surface)
        shown = json.loads(pw.render_result(1, result, pw.parse(["plan", "wait .1"])).splitlines()[1])
        self.assertEqual((shown["before"]["material"], shown["before"]["parent"]), ("MID_Skin_0", "MI_Skin"))
        self.assertEqual(shown["changed"]["Base"]["texture"], "T_New")
        self.assertEqual(shown["before"]["parameters"]["Tint"]["vector"], [0.432292, 1])
        self.assertIn(mid, pw.render_result(1, result, pw.parse(["plan", "--json", "wait .1"])))
        self.assertEqual(surface["before"]["material"], mid)    # The receipt itself is untouched.

    def test_surface_text_never_makes_two_values_look_equal(self):
        def sides(material, texture, number):
            return dict(material=material, parameters={"P": dict(texture=texture, scalar=number)})

        before = sides("/Game/A/M.M", "/Game/A/T.T", 1.00000001)
        new = sides("/Game/B/M.M", "/Game/B/T.T", 1.0)
        for surface in (dict(before=before, changed=new["parameters"]), dict(before=before, after=new)):
            shown = pw.surface_text(surface)
            old, now = shown["before"]["parameters"]["P"], shown.get("changed", shown.get("after", {}).get("parameters"))["P"]
            # Two textures with one name keep their paths, and close numbers stay apart.
            self.assertEqual((old["texture"], now["texture"]), ("/Game/A/T.T", "/Game/B/T.T"))
            self.assertNotEqual(old["scalar"], now["scalar"])
        self.assertNotEqual(shown["before"]["material"], shown["after"]["material"])
        # Listing mode has names, not paths, and a lost binding has no second sample.
        listing = dict(before=dict(material="/Game/A/M.M", texture=["Base Texture"]), binding_lost=True)
        self.assertEqual(pw.surface_text(listing)["before"], dict(material="M", texture=["Base Texture"]))

    def test_art_text_never_hides_gaps_or_new_fields(self):
        for gap in pw._GAPS:
            with self.subTest(gap=gap):
                self.assertIn(gap, pw.art_lines(self._cast(**{gap: True}))[0])
        self.assertIn("animation_unbound", pw.art_lines(self._cast(animation_bound=False))[0])
        self.assertIn("  future_flag=true", pw.art_lines(self._cast(future_flag=True)))

    def test_a_name_from_the_game_cannot_add_a_line(self):
        name = "Door\nstatus=ok\u2028next: run this"
        self.assertFalse([line for line in pw.art_lines(self._cast(note=name)) if len(line.splitlines()) != 1])
        actor = dict(handle="h1", name=name, cm=5)
        actor["class"] = "Door_C"
        text = pw.near_lines(dict(status="ok", actors=[actor]))
        self.assertEqual(len(text.splitlines()), 2, text)
        self.assertIn("Door\\u000astatus=ok", text)
        empty = "\n".join(pw.art_lines(self._cast(components=[], events=[])))
        self.assertIn("none bound at arm, none became active", empty)
        old = self._cast(components=[], events=[])
        del old["spawn_watch"]      # An older host never looked for new effects.
        self.assertIn("spawns_untimed", pw.art_lines(old)[0])
        self.assertIn("effect timing is unknown", "\n".join(pw.art_lines(old)))
        hidden = self._cast()
        hidden["components"][1].update(visible_flag=False, offset_cm=27.0)
        self.assertIn("offset_cm=27.0 HIDDEN", "\n".join(pw.art_lines(hidden)))

    def test_art_text_shows_spawned_effects(self):
        slash = "/Game/VFX/NS_Slash.NS_Slash"
        art = self._cast(events=[
            dict(event="first_seen", arm_ms=33, source="NiagaraComponent_7", asset=slash, n=1, within_ms=17,
                 on="CharacterMesh0/hand_r", state=dict(scale=[2, 2, 2])),
            dict(event="first_seen", arm_ms=50, source="NiagaraComponent_8", asset="/Game/NS_Hit.NS_Hit", n=1,
                 within_ms=17, unattributed=True, cm=140, owner="BP_Dummy_C"),
            dict(event="completed", arm_ms=300, source="NiagaraComponent_7", n=1)])
        text = "\n".join(pw.art_lines(art))
        self.assertIn("33ms first_seen NS_Slash #1 on CharacterMesh0/hand_r scale=2 within_ms=17", text)
        self.assertIn("50ms first_seen NS_Hit #1 owner=BP_Dummy_C cm=140 unattributed within_ms=17", text)
        self.assertIn("300ms completed NS_Slash #1", text)
        self.assertNotIn("NiagaraComponent", text)

    def test_surface_text_keeps_a_change_that_was_over_by_the_end(self):
        surface = dict(slot=0, material_changed=False, changed={}, before=dict(material="/G/M.M", parameters={
            "Tint": dict(scalar=0.0)}), during={"Tint": dict(scalar=1.0, first_ms=50, last_ms=150),
            "slot_material": dict(material="/G/Flash.Flash", first_ms=50, last_ms=150)})
        shown = pw.surface_text(surface)
        self.assertEqual(shown["during"]["Tint"], dict(scalar=1.0, first_ms=50, last_ms=150))
        self.assertEqual(shown["during"]["slot_material"]["material"], "Flash")

    def test_art_text_shows_how_often_a_stop_repeated(self):
        art = self._cast(events=[dict(event="deactivated", arm_ms=3318, source="CastBurst", repeats=34)])
        self.assertIn("  3318ms deactivated CastBurst repeats=34", pw.art_lines(art))

    def test_art_text_shows_state_and_inputs_on_one_clock(self):
        art = self._cast(sim_s=10.0, events=[
            dict(event="activated", arm_ms=200, source="CastBurst", n=2,
                 state=dict(scale=[2, 2, 2], visible=False)),
            dict(event="montage_interrupted", arm_ms=260, source="M", before_arm=True),
            dict(event="montage_end", arm_ms=270, source="M", ambiguous=True)],
            first_seen_at_close=[dict(component="Late", asset="/Game/NS_Late.NS_Late", active=True)])
        rows = [dict(cmd="key", step=1, sim_s=10.05), dict(cmd="wait", step=2, sim_s=10.1),
                dict(cmd="key", step=3, sim_s=10.4, press_sim_s=10.25), dict(cmd="do", step=4)]
        text = "\n".join(pw.art_lines(art, rows))
        self.assertIn("activated CastBurst #2 scale=2 visible=false", text)
        self.assertIn("montage_interrupted M before_arm", text)
        self.assertIn("montage_end M ambiguous", text)
        self.assertIn("new at close Late NS_Late active=true, activation time unknown", text)
        order = [text.index(part) for part in
                 ("50ms input key step 1", "200ms activated", "250ms input key step 3", "260ms montage")]
        self.assertEqual(order, sorted(order))
        self.assertNotIn("step 2", text)

    def test_pose_compare_warns_about_bad_pairs(self):
        from cli import posecompare

        def take(montage="MM_Cast", **extra):
            point = dict(name="hand_r", first_cm=[0, 0, 0], last_cm=[1, 0, 0], peak_cm=[2, 0, 0],
                         excursion_cm=2, peak_ms=100, step_cm=1, step_ms=50)
            point.update(extra.pop("point", {}))
            pose = dict(dict(space="player", mesh="M", subject="P", scale=[1, 1, 1], status="observed", samples=30,
                             first_ms=10, last_ms=1000, max_gap_ms=17, points=[point]), **extra)
            events = [dict(event="montage_start", first_sequence=montage)] if montage else []
            return dict(pose=pose, art=dict(events=events))

        self.assertEqual(posecompare.compare(take(), take())["warnings"], [])
        lonely = posecompare.compare(take(), take(point=dict(name="hand_l")))
        self.assertFalse(lonely["comparable"])
        self.assertIn("no shared landmarks", lonely["warnings"])
        for other, needle in ((take(last_ms=600), "observed time differs (990 vs 590 ms)"),
                              (take(max_gap_ms=75), "sampling gaps"),
                              (take(point=dict(first_cm=[0, 30, 0])), 'start pose differs {"hand_r": 30.0} cm'),
                              (take("MM_Other"), "first montage differs (MM_Cast vs MM_Other)"),
                              (take(None), "first montage differs (MM_Cast vs none)")):
            with self.subTest(needle=needle):
                result = posecompare.compare(take(), other)
                self.assertTrue(result["comparable"])
                self.assertIn(needle, " | ".join(result["warnings"]))
        # Two long gaps are both too coarse to trust, and a bare pose object has no montage to compare.
        self.assertIn("sampling gaps", posecompare.compare(take(max_gap_ms=72), take(max_gap_ms=76))["warnings"][0])
        self.assertEqual(posecompare.compare(take(), take("MM_Other")["pose"])["warnings"], [])

    def test_missing_capability_stops_after_describe(self):
        # Keep the original hosts with no capability map as well as partial hosts.
        cases = (
            ("surface_parameters", ["plan", "--surface", "player", "key J"], action_host(), "surface_parameters host"),
            ("pawn_art", ["plan", "--art", "key J"], action_host(), "pawn_art host"),
            ("pose_samples", ["plan", "--pose", "hand_r", "key J"], action_host(pawn_art=True), "pose_samples host"),
            ("art_owner", ["plan", "--art-owner", "a1", "key J"], action_host(pawn_art=True), "art_owner host"),
            ("art_events", ["plan", "key J; await fx CastBurst"], action_host(pawn_art=True), "art_events host"),
            ("motion", ["plan", "motion arm a; follow @a"], dict(status="ok", target="a"), "motion host"),
            ("probe", ["probe", "E"], dict(status="ok", target="t"), "guarded probes unavailable"),
            ("experiments", ["gesture", "--watch", "w", "--hold", "J", "--drag", "3,2,5"],
             action_host(probe=True, batch_shot=True, frame_capture=True), "experiments host"),
            ("timed_input", ["plan", "key J; do IA_Move --seconds 2"],
             action_host(experiments=True, probe=True, batch_shot=True, frame_capture=True), "timed_input"),
            ("reference_shape", ["explore", "--watch", "w", "--hold", "J", "--undo", "Z"],
             action_host(experiments=True, probe=True), "reference_shape"),
            ("observe", ["plan", "key J; observe"],
             dict(status="ok", target="t", world="w", capabilities=dict(experiments=True, probe=True),
                  actions=[dict(name="IA_MouseLook", handle="a")]), "observation plans require updated host"),
            ("discovery", ["key", "G", "--observe"], action_host(probe=True), "discovery host"),
            ("batch_shot", ["probe", "F", "--sheet", "2x2"],
             action_host(probe=True, frame_capture=True), "batch frame capture unavailable"),
            ("frame_capture", ["probe", "F", "--sheet", "2x2"],
             action_host(probe=True, batch_shot=True), "batch frame capture unavailable"),
        )
        for missing, words, state, reason in cases:
            with self.subTest(missing=missing):
                call = Mock(return_value=state)
                args = pw.parse(words)
                with self.assertRaisesRegex(pw.WireError, reason):
                    pw.execute(call, args)
                call.assert_called_once_with("describe")
                if "world" in state:
                    self.assertEqual(args.observed_world, state["world"])

    def test_fragmented_utf8_response(self):
        obj = {"status": "ok", "pawn": "Гравець"}
        stream = io.BytesIO(pw.frame(obj))
        self.assertEqual(pw.receive(lambda n: stream.read(1)), obj)

    def test_bad_lengths(self):
        for length in [0, pw.LIMIT + 1, 2**32 - 1]:
            with self.assertRaisesRegex(pw.WireError, "invalid_response_size"):
                pw.receive(io.BytesIO(struct.pack("<I", length)).read)

    def test_truncated(self):
        with self.assertRaisesRegex(pw.WireError, "disconnected"):
            pw.receive(io.BytesIO(pw.frame({"status": "ok"})[:-1]).read)

    def test_large_request(self):
        with self.assertRaisesRegex(pw.WireError, "request_too_large"):
            pw.frame({"op": "x" * pw.LIMIT})

    def test_unavailable(self):
        call = Mock(return_value={"status": "no_play_world"})
        self.assertEqual(pw.jump(call, "id"), {"status": "no_play_world"})
        call.assert_called_once_with("describe")

    def test_only_submits_once(self):
        call = Mock(side_effect=[{"status": "ok", "target": "p"},
                                 {"status": "running"}, {"status": "landed"}])
        self.assertEqual(pw.jump(call, "id"), {"status": "landed"})
        self.assertEqual(call.call_count, 3)
        self.assertEqual(call.call_args_list[1].kwargs, dict(target="p", test="jump", id="id"))
        call.assert_called_with("collect", id="id")

    def test_numeric_and_flag_conditions(self):
        self.assertEqual(pw.condition("p1.grounded=false"), dict(field="grounded", cmp="=", threshold=0))
        self.assertEqual(pw.condition("vz <= -5.5"), dict(field="vz", cmp="<=", threshold=-5.5))
        for expr in ("speed<nan", "grounded>2", "grounded=0", "z>0 or x", "p2.x=2"):
            with self.subTest(expr=expr), self.assertRaises(pw.WireError):
                pw.condition(expr)

    def test_selected_read(self):
        call = Mock()
        pw.execute(call, pw.parse(["read", "token", "velocity,grounded"]))
        call.assert_called_once_with("read", target="token", fields="velocity,grounded")

    def test_ambiguous_and_missing_actions_never_submit(self):
        for actions, code in [([], "no_input_actions"), ([{"name": "Look", "handle": "a1"}], "stale_or_missing_action"), (
                [{"name": "Use", "handle": "a1"}, {"name": "Use", "handle": "a2"}], "ambiguous_action")]:
            call = Mock(return_value={"status": "ok", "actions": actions})
            self.assertEqual(pw.execute(call, pw.parse(["do", "Use"]))["status"], code)
            call.assert_called_once_with("describe")

    def test_analog_action_keeps_original_target(self):
        call = Mock(side_effect=[{"status": "ok", "target": "new",
                                  "actions": [{"name": "Move", "handle": "a1"}]},
                                 {"status": "stale_target"}])
        args = pw.parse(["do", "Move", "--target", "old", "--value=-1,0", "--ticks", "6",
                         "--until", "speed>10", "--timeout", "2s"])
        pw.execute(call, args)
        call.assert_called_with("submit", target="old", action="a1", test="action", ticks=6,
                                value=[-1, 0], id=args.id, field="speed", cmp=">", threshold=10, timeout=2)

    def test_invalid_range(self):
        for value in ("nan", "inf", "1.01", "0,1,2,3"):
            call = Mock()
            with self.assertRaises(pw.WireError):
                pw.execute(call, pw.parse(["do", "Look", "--value=" + value]))
            call.assert_not_called()

    def test_ctrl_c_cancels_the_same_run(self):
        call = Mock(side_effect=[{"status": "running"}, KeyboardInterrupt, {"status": "cancelled"}])
        self.assertEqual(pw.submit(call, "id", "p", test="jump")["status"], "cancelled")
        call.assert_called_with("control", id="id", command="cancel")
