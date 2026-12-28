# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
import unittest
from unittest.mock import Mock

from cli import pw


class FindTests(unittest.TestCase):
    def test_empty_name_search_hint(self):
        args = pw.parse(["find", "--name", "Water"])
        empty = dict(status="ok", meshes=[], matches=0, incomplete=False)
        hint = "0 name matches. For surfaces, replace --name with --material to search instance and base material names."
        output = pw.live_output(1, empty, args)
        self.assertEqual(output.splitlines(), ["status=ok matches=0 incomplete=0", hint])
        combined = pw.parse(["find", "--name", "Pool", "--material", "Water"])
        self.assertIn("all filters", pw.live_output(1, empty, combined))
        for options in (["--name", "Water", "--json"], ["--material", "Water"]):
            self.assertNotIn(hint, pw.live_output(1, empty, pw.parse(["find", *options])))
        for change in (dict(matches=1), dict(incomplete=True), dict(status="session_changed")):
            self.assertNotIn(hint, pw.live_output(1, empty | change, args))

    def test_search_combines_filters_without_driving(self):
        call = Mock(return_value={"status": "ok"})
        args = pw.parse(["find", "--name", "Pool", "--class", "Static", "--material", "Blue",
                         "--physmat", "Ice", "--tag", "Pond", "--limit", "2", "--nearest"])
        pw.execute(call, args)
        call.assert_called_once_with("read", query="find", find={
            "name": "Pool", "class": "Static", "material": "Blue", "physmat": "Ice",
            "tag": "Pond", "limit": 2, "nearest": True})

    def test_extended_limit(self):
        for n in (1, 5, 28, 32):
            args = pw.parse(["find", "--material", "Blue", "--limit", str(n)])
            self.assertEqual(pw.find_filter(args)["limit"], n)

    def test_nested_stand_is_one_setup_request(self):
        state = dict(status="ok", target="t", project="demo", map="M")
        call = Mock(side_effect=[state, dict(status="ambiguous_mesh")])
        args = pw.parse(["tp", "--stand", '@(find --name "Stone Block" --nearest)', "--offset", "75"])
        self.assertEqual(pw.execute(call, args)["status"], "ambiguous_mesh")
        self.assertEqual(call.call_count, 2)
        call.assert_called_with("teleport", target="t", project="demo", map="M", offset=75, face=True,
                                find=dict(name="Stone Block", nearest=True, limit=5))

    def test_handle_and_no_face(self):
        call = Mock(side_effect=[dict(status="ok", target="t", map="M", project="P"), dict(status="stale_mesh")])
        result = pw.execute(call, pw.parse(["tp", "--stand", "f1", "--no-face"]))
        self.assertEqual(result["status"], "stale_mesh")
        call.assert_called_with("teleport", target="t", map="M", project="P", mesh="f1", face=False, offset=100)

    def test_reject_nested_errors_before_input(self):
        for expr in ["@(find --name @(find --tag A))", "@(tp p)", "@(find --name A; key J)",
                     "@(find)", "@(find --name A", "@(find --name A) @(find --name B)"]:
            call = Mock()
            with self.assertRaises(pw.WireError):
                pw.execute(call, pw.parse(["tp", "--stand", expr]))
            call.assert_not_called()
        for args in [["find"], ["find", "--name", " "], ["find", "--tag", "x"*129],
                     ["tp", "--stand", "f1", "--offset", "nan"],
                     ["plan", 'key J; track --mesh "@(tp file)"']]:
            call = Mock()
            with self.assertRaises(pw.WireError):
                pw.execute(call, pw.parse(args))
            call.assert_not_called()

    def test_track_compiles_filter_into_batch(self):
        call = Mock(side_effect=[dict(status="ok", target="t"), dict(status="running"), dict(status="completed")])
        args = pw.parse(["plan", 'track --mesh "@(find --tag Panel --nearest)"; shape'])
        pw.execute(call, args)
        self.assertEqual([c.args[0] for c in call.call_args_list], ["describe", "submit", "collect"])
        step = call.call_args_list[1].kwargs["steps"][0]
        self.assertEqual(step["find"], dict(tag="Panel", nearest=True, limit=5))
        self.assertNotIn("mesh", step)

    def test_compact_find_keeps_incomplete_and_setup(self):
        args = pw.parse(["find", "--material", "blue"])
        row = dict(handle="f1", actor="Pool", cm=15, center=[1, 2, 3], extent=[4, 5, 6], material="Blue")
        result = dict(status="ok", meshes=[row], matches=1, incomplete=True, setup="teleport")
        output = pw.live_output(1, result, args)
        self.assertEqual(len(output.splitlines()), 1)
        self.assertIn("actor=Pool", output)
        for part in ("handle=f1", "cm=15", "extent=(4,5,6)", "incomplete=1", "setup=teleport"):
            self.assertIn(part, output)
        result["meshes"] = []
        result["matches"] = 0
        self.assertIn("matches=0", pw.live_output(1, result, args))

    def test_effect_search_rejects_mesh_filters_before_any_call(self):
        for options in (["--material", "Blue"], ["--physmat", "Ice"], ["--class", "Static"], ["--tag", "A"],
                        ["--screen", "0.5,0.5"], ["--screen-center"], ["--radius", "0.1"], ["--changed"],
                        ["--nearest"]):
            call = Mock()
            with self.assertRaises(pw.WireError, msg=options):
                pw.execute(call, pw.parse(["find", "--fx", "Burst", *options]))
            call.assert_not_called()
        for options in (["--fx", "Burst", "--name", "Other"], ["--fx", "x" * 129], ["--fx", "--name", " "]):
            call = Mock()
            with self.assertRaises(pw.WireError, msg=options):
                pw.execute(call, pw.parse(["find", *options]))
            call.assert_not_called()

    def test_effect_search_needs_the_capability(self):
        call = Mock(return_value=dict(status="ok", capabilities=dict(find=True)))
        with self.assertRaisesRegex(pw.WireError, "fx_discovery"):
            pw.execute(call, pw.parse(["find", "--fx", "Burst"]))
        self.assertEqual([c.args[0] for c in call.call_args_list], ["describe"])

    def test_effect_search_sends_only_name_and_limit(self):
        for options, expected in ((["--fx", "Burst"], dict(name="Burst", fx=True, limit=5)),
                                  (["--fx", "--name", "Burst", "--limit", "2"], dict(name="Burst", fx=True, limit=2)),
                                  (["--fx"], dict(fx=True, limit=5))):
            call = Mock(side_effect=[dict(status="ok", capabilities=dict(fx_discovery=True)), dict(status="ok")])
            pw.execute(call, pw.parse(["find", *options]))
            call.assert_called_with("read", query="find", find=expected)

    def test_effect_search_is_not_nested(self):
        call = Mock()
        with self.assertRaisesRegex(pw.WireError, "invalid_selector"):
            pw.execute(call, pw.parse(["tp", "--stand", "@(find --fx Burst)"]))
        call.assert_not_called()

    def test_effect_rows_and_material_slot_are_printed(self):
        row = dict(handle="t1", owner_class="BP_Caster_C", component="CastBurst", asset="NS_JumpPad",
                   parent="CharacterMesh0", socket="hand_r", active=True, visible=False, cm=85)
        result = dict(status="ok", effects=[row, dict(row, handle="t2")], matches=7, truncated=True, incomplete=False)
        output = pw.live_output(1, result, pw.parse(["find", "--fx", "Burst"])).splitlines()
        self.assertEqual(output[0], "handle=t1 owner=BP_Caster_C fx=CastBurst asset=NS_JumpPad "
                                    "on=CharacterMesh0/hand_r active=true visible=false cm=85 matches=7 truncated=1")
        self.assertEqual(len(output), 2)
        empty = dict(status="ok", effects=[], matches=0, incomplete=False)
        self.assertEqual(pw.live_output(1, empty, pw.parse(["find", "--fx", "--name", "Burst"])),
                         "status=ok matches=0 incomplete=0")
        mesh = dict(handle="f1", cm=1, center=[0, 0, 0], extent=[1, 1, 1], slot=0)
        output = pw.live_output(1, dict(status="ok", meshes=[mesh]), pw.parse(["find", "--material", "A"]))
        self.assertIn("slot=0", output)
