# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
import types
import unittest
from unittest import mock

from cli import play, pw


class Clock:
    def __init__(self):
        self.now = 100.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Link:
    """Answers in order. An exception is raised after the time a real request waits for it."""

    def __init__(self, clock, *replies):
        self.clock, self.replies, self.sent, self.opened = clock, list(replies), [], 0

    def connect(self):
        self.opened += 1
        return types.SimpleNamespace(close=lambda: None)

    def request(self, pipe, op, **fields):
        self.sent.append((op, fields.get("action")))
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            self.clock.now += 4
            raise reply
        return dict(reply)


def lost():
    return pw.WireError("response_timeout")


REQUESTED = dict(status="requested", players=1, net_mode="standalone")
STARTING = dict(status="ok", state="starting", mine=True)
PLAYING = dict(status="ok", state="playing", mine=True)
NONE = dict(status="ok", state="none", mine=False)
DESCRIBED = dict(status="ok", world="A" * 32, map="UEDPIE_0_Map", subject=dict(kind="character"))


class PlayTests(unittest.TestCase):
    def run_play(self, argv, *replies):
        clock = Clock()
        link = Link(clock, *replies)
        args = pw.parse(["play", *argv])
        with mock.patch.object(play, "time", clock):
            result = play.run(args, link.connect, link.request, pw.WireError)
        return result, link, clock

    def test_start_waits_until_describe_answers(self):
        result, link, _ = self.run_play(["start"], REQUESTED, STARTING, PLAYING, dict(status="not_ready"),
                                        PLAYING, DESCRIBED)
        self.assertEqual(("ok", "playing", DESCRIBED["world"], 1),
                         (result["status"], result["state"], result["world"], result["players"]))
        self.assertNotIn("note", result)
        self.assertEqual([("play", "start")], [sent for sent in link.sent if sent[1] not in ("status", None)])

    def test_several_players_are_reported_with_the_way_to_play_one(self):
        result, _, _ = self.run_play(["start"], dict(status="requested", players=2, net_mode="listen_server"),
                                     PLAYING, DESCRIBED)
        self.assertEqual(2, result["players"])
        self.assertIn("--single", result["note"])

    def test_a_refusal_is_returned_as_it_is(self):
        refusal = dict(status="blueprint_errors", blueprints=["BP_Door"], count=1)
        result, link, _ = self.run_play(["start"], refusal)
        self.assertEqual(refusal, result)
        self.assertEqual([("play", "start")], link.sent)

    def test_a_lost_reply_is_never_sent_again(self):
        result, link, _ = self.run_play(["start"], lost(), STARTING, PLAYING, DESCRIBED)
        self.assertEqual("ok", result["status"])
        self.assertEqual(1, link.sent.count(("play", "start")))
        self.assertGreater(link.opened, 1)

    def test_a_lost_reply_that_changed_nothing_says_so(self):
        result, link, _ = self.run_play(["start"], lost(), NONE)
        self.assertEqual("request_lost", result["status"])
        self.assertEqual(1, link.sent.count(("play", "start")))

    def test_play_that_ends_while_starting_is_a_failure_with_its_reason(self):
        result, _, _ = self.run_play(["start"], REQUESTED, STARTING, dict(NONE, failure="No player start."))
        self.assertEqual(("startup_failed", "No player start."), (result["status"], result["reason"]))

    def test_an_editor_that_stays_quiet_asks_for_a_person(self):
        clock_at = None
        with self.assertRaisesRegex(pw.WireError, "^editor_blocked: .*Ask the user"):
            clock = Clock()
            link = Link(clock, lost())
            with mock.patch.object(play, "time", clock):
                try:
                    play.run(pw.parse(["play", "status"]), link.connect, link.request, pw.WireError)
                finally:
                    clock_at = clock.now
        self.assertTrue(20 <= clock_at - 100 < 25, clock_at)

    def test_stop_waits_for_the_world_to_go(self):
        result, link, _ = self.run_play(["stop"], dict(status="requested"), dict(PLAYING, state="stopping"), NONE)
        self.assertEqual(dict(status="ok", state="none"), result)
        self.assertEqual(1, link.sent.count(("play", "stop")))

    def test_restart_does_not_start_after_a_refused_stop(self):
        refused = dict(status="started_elsewhere", state="playing")
        result, link, _ = self.run_play(["restart"], refused)
        self.assertEqual(refused, result)
        self.assertEqual([("play", "stop")], link.sent)


if __name__ == "__main__":
    unittest.main()
