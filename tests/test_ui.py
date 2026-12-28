# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""The menu commands, without an editor."""
import json
import unittest

from cli import pw


class Menus(unittest.TestCase):
    def sent(self, *args, reply=None):
        calls = []

        def call(op, **fields):
            calls.append((op, fields))
            return reply or dict(status="delivered")

        pw.execute(call, pw.parse(list(args)))
        return calls

    def test_listing_is_the_same_read(self):
        self.assertEqual(self.sent("ui"), [("read", dict(query="ui"))])

    def test_actions_are_one_request_without_a_run(self):
        self.assertEqual(self.sent("ui", "click", "New Game"),
                         [("ui", dict(action="click", widget="New Game"))])
        # click keeps working, and needs neither a pawn nor a describe first.
        self.assertEqual(self.sent("click", "u4"), [("ui", dict(action="click", widget="u4"))])
        self.assertEqual(self.sent("ui", "click", "Volume", "--at", "0.5")[0][1]["at"], .5)
        self.assertEqual(self.sent("ui", "type", "Name", "Ada L", "--commit")[0][1],
                         dict(action="type", widget="Name", text="Ada L", commit=True))
        self.assertEqual(self.sent("ui", "type", "Name", "--", "-x")[0][1]["text"], "-x")
        self.assertEqual(self.sent("ui", "scroll", "Levels", "-3")[0][1],
                         dict(action="scroll", widget="Levels", amount=-3))
        self.assertEqual(self.sent("ui", "key", "Down")[0][1], dict(action="key", key="Down"))

    def test_bad_values_send_nothing(self):
        for args in (["ui", "scroll", "Levels", "0"], ["ui", "scroll", "Levels", "51"],
                     ["ui", "click", "V", "--at", "1.5"], ["ui", "type", "Name", "a\nb"],
                     ["ui", "type", "Name", "a" * 129]):
            with self.subTest(args=args), self.assertRaises(pw.WireError):
                self.sent(*args)

    def test_an_older_host_is_named(self):
        with self.assertRaisesRegex(pw.WireError, "updated host"):
            self.sent("ui", "key", "Down", reply=dict(status="unknown_op"))

    def test_a_row_says_only_what_is_unusual(self):
        row = dict(id="u3", kind="button", label="New Game", name="Start", enabled=True, x=64, y=20)
        self.assertEqual(pw.ui_line(row), 'id=u3 kind=button label="New Game" name=Start x=64 y=20')
        self.assertTrue(pw.ui_line(dict(row, enabled=False, covered=True)).endswith("disabled covered"))

    def test_an_empty_listing_says_what_was_not_searched(self):
        args = pw.parse(["ui"])
        empty = dict(status="ok", widgets=[], buttons=[], truncated=False, coverage="main viewport only")
        self.assertEqual(pw.render_result(1, empty, args), "ok\nmain viewport only")

    def test_offscreen_buttons_of_a_box_share_a_line(self):
        def entry(number, label, **more):
            return dict(dict(id=f"u{number}", kind="button", label=label, name=f"Item_{number}", enabled=True,
                             offscreen=True, scroll="Levels"), **more)

        widgets = [dict(id="u1", kind="scroll", name="Levels", enabled=True, x=1, y=2),
                   entry(2, "Item 2"), entry(3, 'Say "hi", then go'), entry(4, "Twin"), entry(5, "twin"),
                   dict(entry(6, ""), label="", name="Icon Button"), entry(7, "Off", enabled=False),
                   entry(8, "Row", kind="checkbox"), entry(9, "Held", focused=True), entry(10, "u7"),
                   dict(id="u11", kind="button", label="Back", enabled=True, x=3, y=4),
                   entry(12, "Back"), entry(13, "Other", scroll="Saves")]
        args = pw.parse(["ui"])
        text = pw.render_result(1, dict(status="ok", widgets=widgets, buttons=[], truncated=False), args)
        lines = text.splitlines()
        self.assertEqual(lines[2], 'offscreen scroll=Levels n=3: "Item 2", "Say \\"hi\\", then go", "Icon Button"')
        self.assertEqual(lines[-1], "offscreen scroll=Saves n=1: Other")
        # Twice the same words, a disabled or other kind of widget, a focus and an id-like text keep their rows.
        self.assertEqual([line.split()[0] for line in lines[3:-1]],
                         ["id=u4", "id=u5", "id=u7", "id=u8", "id=u9", "id=u10", "id=u11", "id=u12"])
        args = pw.parse(["ui", "--json"])
        self.assertEqual(len(json.loads(pw.render_result(1, dict(status="ok", widgets=widgets), args))["widgets"]), 13)

    def test_a_click_reports_its_effect(self):
        args = pw.parse(["ui", "click", "Resume"])
        text = pw.render_result(1, dict(status="delivered", changed=True, paused=False, world="w"), args)
        self.assertEqual(text, "status=delivered changed=1 paused=0 world=w")


if __name__ == "__main__":
    unittest.main()
