# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""The CLI says when to ask about an adapter: at the first look at Play and at the first input, where none exists."""
import io
import json
import os
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from cli import pw

PLAYING = dict(status="ok", drive=True, world="W1", pid=42)
NONE = dict(status="ok")    # The plugin leaves the list out when the project has no adapter.
ONE = dict(status="ok", adapters=[dict(name="demo.power", status="ok")])


def game(describe=PLAYING, catalog=NONE):
    return Mock(side_effect=lambda op, **_: dict(describe) if op == "describe" else dict(catalog))


class AdapterPrompt(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.marks = self.folder / "Prompted"

    def note(self, words, result, ask=None, world="W1"):
        words = ["--world", world, *words] if world else words
        return pw.adapter_note(pw.parse(words), result, ask or game(), self.marks)

    def test_once_at_each_of_the_two_moments(self):
        opened = dict(PLAYING)
        self.assertEqual(self.note(["describe"], opened), pw.ASK_ADAPTER)
        self.assertEqual(self.note(["describe"], opened), "")
        started = dict(status="ok", state="playing", world="W1")
        self.assertEqual(self.note(["play", "start"], started), "")    # describe came first.
        pressed = dict(status="completed", rows=[dict(cmd="key", status="delivered")])
        self.assertEqual(self.note(["key", "E"], pressed), pw.ASK_ADAPTER)
        for words in (["key", "E"], ["plan", "mouse 1 0"]):
            self.assertEqual(self.note(words, pressed), "")
        # Another Play session is asked again, and play start counts as the first look.
        other = game(dict(PLAYING, world="W2"))
        self.assertEqual(self.note(["play", "start"], dict(started, world="W2"), other, None), pw.ASK_ADAPTER)
        self.assertEqual(self.note(["describe"], dict(PLAYING, world="W2"), other, None), "")
        for words, rows in ((["aim", "Gate"], ["track", "traverse"]), (["plan", "do IA_Jump"], ["do"]),
                            (["probe", "E"], ["probe"]), (["plan", "click Start"], ["click"]),
                            (["plan", "motion follow @bot"], ["motion"]),
                            (["plan", "motion arm r --class Rock; engage @r --key L"], ["motion", "motion"])):
            self.marks = self.folder / words[0] / words[-1]
            result = dict(status="completed", rows=[dict(cmd=cmd) for cmd in rows])
            self.assertEqual(self.note(words, result), pw.ASK_ADAPTER, words)

    def test_nothing_where_it_does_not_apply(self):
        pressed = dict(status="completed", rows=[dict(cmd="key")])
        for why, words, result, ask in (
                ("an adapter exists, at the first input", ["key", "E"], pressed, game(catalog=ONE)),
                ("a report exists, at the first input", ["key", "E"], pressed, game(dict(PLAYING, reports=["x.y"]))),
                ("the plugin does not know the request", ["key", "E"], pressed, game(catalog=dict(status="unknown_op"))),
                ("an adapter failed to load", ["key", "E"], pressed, game(catalog=dict(NONE, adapter_errors=["x"]))),
                ("read access only", ["key", "E"], pressed, game(dict(PLAYING, drive=False))),
                ("several players", ["key", "E"], pressed, game(dict(PLAYING, multiplayer_pie=True))),
                ("Play is not running", ["describe"], dict(PLAYING, status="no_play_world"), None),
                ("JSON was asked for", ["key", "E", "--json"], pressed, None),
                ("a readiness poll", ["--pid", "42", "describe", "--benchmark-ready", "Demo"], dict(PLAYING), None),
                ("only reads", ["plan", "read p1 pos"], dict(status="completed", rows=[dict(cmd="read")]), None),
                ("motion that only watches", ["plan", "motion arm r --class Rock; await motion @r --event launch"],
                 dict(status="completed", rows=[dict(cmd="motion"), dict(cmd="motion")]), None),
                ("a refused key", ["key", "E"], dict(status="unsupported_key"), None),
                ("a menu listing", ["ui"], dict(status="ok"), None),
                ("a case run", ["case", "x.pw.json"], dict(status="completed", rows=[dict(cmd="key")]), None),
                ("the game does not answer", ["key", "E"], pressed, Mock(side_effect=pw.WireError("disconnected")))):
            self.marks = self.folder / why
            self.assertEqual(self.note(words, result, ask), "", why)

    def test_a_project_with_adapters_is_named_them_at_the_first_look_only(self):
        rows = lambda *names: dict(status="ok", adapters=[dict(name=name, status="ok") for name in names])
        line = pw.adapters_here(["demo.power"])
        self.assertIn("Adapters here: demo.power. ", line)
        self.assertIn("inspect and state do not read each value that decides this task", line)
        self.assertIn("ask the user now about one more", line)
        self.assertEqual(self.note(["describe"], dict(PLAYING), game(catalog=ONE)), line)
        self.assertEqual(self.note(["describe"], dict(PLAYING), game(catalog=ONE)), "")    # once per Play session
        pressed = dict(status="completed", rows=[dict(cmd="key")])
        self.assertEqual(self.note(["key", "E"], pressed, game(catalog=ONE)), "")
        started = dict(status="ok", state="playing", world="W2")
        self.assertEqual(self.note(["play", "start"], started, game(dict(PLAYING, world="W2"), ONE), None), line)

        # At most five names, then the number of the rest. An actor report is an adapter too.
        for name, catalog, state, said in (
                ("five", rows("a.e", "a.b", "a.c", "a.d", "a.a"), PLAYING, "a.a, a.b, a.c, a.d, a.e. "),
                ("seven", rows("a.g", "a.f", "a.e", "a.d", "a.c", "a.b", "a.a"), PLAYING,
                 "a.a, a.b, a.c, a.d, a.e and 2 more. "),
                ("a report alone", NONE, dict(PLAYING, reports=["x.y"]), "x.y. "),
                ("both kinds", ONE, dict(PLAYING, reports=["x.y"]), "demo.power, x.y. ")):
            self.marks = self.folder / name
            self.assertIn("Adapters here: " + said, self.note(["describe"], dict(state), game(state, catalog)), name)

        # The same silence as without adapters, and nothing where no adapter could be loaded.
        for why, words, state, catalog in (
                ("JSON", ["describe", "--json"], PLAYING, ONE), ("a case", ["case", "x.pw.json"], PLAYING, ONE),
                ("several players", ["describe"], dict(PLAYING, multiplayer_pie=True), ONE),
                ("read access only", ["describe"], dict(PLAYING, drive=False), ONE),
                ("only a broken file", ["describe"], PLAYING, dict(status="ok", adapters=[], adapter_errors=["x"]))):
            self.marks = self.folder / why
            ask = game(state, catalog)
            self.assertEqual(self.note(words, dict(state), ask), "", why)
            self.assertLessEqual(ask.call_count, 1, why)

    def test_at_most_two_requests_per_play_session_and_moment_whatever_the_answer(self):
        pressed = dict(status="completed", rows=[dict(cmd="key")])
        for name, ask, said in (("with an adapter", game(catalog=ONE), 0), ("without one", game(), 1),
                                ("read access only", game(dict(PLAYING, drive=False)), 0),
                                ("no answer", Mock(side_effect=pw.WireError("disconnected")), 0)):
            self.marks = self.folder / name
            lines = [self.note(["key", "E"], pressed, ask) for _ in range(5)]
            self.assertEqual(lines.count(pw.ASK_ADAPTER), said, name)
            self.assertLessEqual(ask.call_count, 2, name)
            # The first look is the other moment, and describe has already brought half the answer.
            before = ask.call_count
            for _ in range(5):
                self.note(["describe"], dict(PLAYING), ask)
            self.assertLessEqual(ask.call_count - before, 1, name)
        # Where neither the command nor its reply names the Play session, the game is not asked for it.
        ask = game()
        self.marks = self.folder / "unnamed"
        self.assertEqual([self.note(["key", "E"], pressed, ask, None) for _ in range(5)], [""] * 5)
        ask.assert_not_called()

    def test_a_new_mark_removes_those_older_than_a_day(self):
        self.marks.mkdir()
        old, recent, other = (self.marks / name for name in ("OLD-input", "NEW-open", "notes.txt"))
        for path, age in ((old, 90000), (recent, 3600), (other, 90000)):
            path.touch()
            os.utime(path, (time.time() - age,) * 2)
        self.note(["describe"], dict(PLAYING))
        self.assertEqual(sorted(p.name for p in self.marks.iterdir()), ["NEW-open", "W1-open", "notes.txt"])

    def test_adapters_answers_with_the_same_line(self):
        def run(words, catalog):
            args = pw.parse(words)
            return pw.render_result(42, pw.execute(game(catalog=catalog), args), args)
        self.assertIn(pw.ASK_ADAPTER, run(["adapters"], NONE))
        reported = game(dict(PLAYING, reports=["x.y"]))    # only describe names a report
        self.assertNotIn("ask the user", pw.render_result(42, pw.execute(reported, pw.parse(["adapters"])), pw.parse(["adapters"])))
        # In multiplayer the list leaves out the adapters for one player, so an empty one proves nothing. Only describe says so.
        shared = game(dict(PLAYING, multiplayer_pie=True))
        self.assertNotIn("ask the user", pw.render_result(42, pw.execute(shared, pw.parse(["adapters"])), pw.parse(["adapters"])))
        self.assertNotIn("ask the user", run(["adapters"], ONE))
        self.assertNotIn("ask the user", run(["adapters", "--json"], NONE))

        (self.folder / "Demo.uproject").write_text("{}")
        location = dict(status="ok", project="Demo", project_file=str(self.folder / "Demo.uproject"))
        def docs(words, catalog, state=PLAYING):
            args = pw.parse(["adapters", "--docs", *words])
            replies = dict(adapter_docs=location, adapters=catalog, describe=state)
            return pw.render_result(42, pw.execute(Mock(side_effect=lambda op, **_: dict(replies[op])), args), args)
        self.assertEqual(docs(["--text"], NONE), pw.ASK_ADAPTER)
        self.assertEqual(json.loads(docs([], NONE))["hint"], pw.ASK_ADAPTER)
        self.assertNotIn("--reference", docs([], NONE))
        self.assertNotIn("ask the user", docs([], NONE, dict(PLAYING, multiplayer_pie=True)))
        self.assertIn("--reference", docs(["--text"], ONE))    # With adapters, the missing index is still said.
        self.assertIn("--reference", docs(["--json"], NONE))

    def test_printed_beside_a_json_reply_and_after_a_text_one(self):
        def run(words, reply):
            out, err = io.StringIO(), io.StringIO()
            answers = lambda pipe, ticket, op, **_: dict(reply) if op != "adapters" else dict(NONE)
            with patch.dict(os.environ, LOCALAPPDATA=str(self.folder), PAWNWIRE_OUTPUT_DIR=str(self.folder / words[0]),
                            PAWNWIRE_WORLD=""), \
                    patch.object(pw, "select", return_value=(42, "pipe", "ticket")), \
                    patch.object(pw, "connect", return_value=nullcontext(None)), \
                    patch.object(pw, "request", side_effect=answers), \
                    patch.object(sys, "argv", ["pw", "--pid", "42", *words]), redirect_stdout(out), redirect_stderr(err):
                pw.main()
            return out.getvalue(), err.getvalue()
        out, err = run(["describe"], PLAYING)
        self.assertEqual(json.loads(out)["world"], "W1")    # The reply is still one JSON value.
        self.assertIn(pw.ASK_ADAPTER, err)
        out, err = run(["errors"], dict(PLAYING, errors=[]))
        self.assertNotIn("ask the user", out + err)

    def test_the_result_is_saved_and_shown_before_the_game_is_asked(self):
        """The input has run by then. Whoever loses the result may send it again."""
        for slow in (False, True):
            with self.subTest(slow=slow):
                folder = self.folder / str(slow)
                dest, out, seen = folder / "out.json", io.StringIO(), []

                def answers(pipe, ticket, op, **_):
                    if op == "submit":
                        return dict(status="completed", world="W1", rows=[dict(step=1, cmd="key", status="delivered")])
                    if op == "adapters":
                        seen.append((dest.is_file() and "delivered" in dest.read_text(), out.getvalue()))
                        if slow:
                            raise KeyboardInterrupt    # Ctrl+C, or the time limit of an agent's shell.
                        return dict(NONE)
                    return dict(PLAYING, target="t", actions=[], capabilities=dict(batch=True))
                folder.mkdir()
                with patch.dict(os.environ, LOCALAPPDATA=str(folder), PAWNWIRE_OUTPUT_DIR=str(folder), PAWNWIRE_WORLD=""), \
                        patch.object(pw, "select", return_value=(42, "pipe", "ticket")), \
                        patch.object(pw, "connect", return_value=nullcontext(None)), \
                        patch.object(pw, "request", side_effect=answers), \
                        patch.object(sys, "argv", ["pw", "--pid", "42", "plan", "key E", "--save", str(dest)]), \
                        redirect_stdout(out), redirect_stderr(io.StringIO()):
                    pw.main()
                (saved, shown), = seen
                self.assertTrue(saved)
                self.assertIn("completed", shown)
                self.assertEqual(out.getvalue().endswith(pw.ASK_ADAPTER + "\n"), not slow)


if __name__ == "__main__":
    unittest.main()
