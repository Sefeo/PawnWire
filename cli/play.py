# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Start and stop Play. The editor answers at once and this side waits for the result.

A level can take longer to load than one request may take, and a dialog stops the editor from answering
at all. So every wait here is a series of short reads, and a lost read never repeats a start or a stop.
"""
import time

QUIET_SECONDS = 20      # This long without an answer and a person has to look at the editor.
READY_SECONDS = 10      # A started Play that still does not describe as ok is reported as it is.
LOST = ("response_timeout", "disconnected")


def register(sub):
    play = sub.add_parser("play", help="start, stop, restart or report Play in the running editor")
    actions = play.add_subparsers(dest="play_action", required=True)
    start = actions.add_parser("start", help="start Play with the user's own play settings")
    restart = actions.add_parser("restart", help="stop Play, wait for it to end, then start it")
    stop = actions.add_parser("stop", help="stop the Play that PawnWire started")
    actions.add_parser("status", help="whether Play is running and who started it")
    for command in (start, restart):
        command.add_argument("--single", action="store_true",
                             help="one standalone player, on a copy of the settings")
        command.add_argument("--players", type=int, choices=range(1, 5), metavar="1..4",
                             help="multiplayer with this many players, on a copy of the settings; needs --server")
        command.add_argument("--server", choices=("listen", "dedicated"),
                             help="listen counts the host as a player; needs --players")
        command.add_argument("--timeout", type=float, default=120, help="seconds to wait for Play, default 120")
    for command in (stop, restart):
        command.add_argument("--any", action="store_true", help="also stop a Play that something else started")


class Editor:
    """One connection, opened again after a read that got no answer."""

    def __init__(self, connect, request, failure):
        self.connect, self.request, self.failure = connect, request, failure   # The CLI's own error type.
        self.pipe, self.quiet = None, None

    def close(self):
        if self.pipe is not None:
            self.pipe.close()
            self.pipe = None

    def once(self, op, **fields):
        """One request. None when no answer came, so that the caller can read the state instead."""
        sent = time.monotonic()
        try:
            if self.pipe is None:
                self.pipe = self.connect()
            reply = self.request(self.pipe, op, **fields)
        except (self.failure, OSError) as error:
            if isinstance(error, self.failure) and str(error) not in LOST + ("pipe_busy",):
                raise
            self.close()
            self.quiet = self.quiet or sent
            if time.monotonic() - self.quiet >= QUIET_SECONDS:
                raise self.failure("editor_blocked: Unreal has not answered for 20 s. It may show a dialog or "
                                "still be loading. Ask the user to look at the editor.") from None
            time.sleep(.25)
            return None
        self.quiet = None
        return reply

    def read(self, op, **fields):
        while True:
            reply = self.once(op, **fields)
            if reply is not None:
                return reply


def _change(editor, action, **fields):
    """Send a start or a stop once. A lost answer is settled by reading the state, never by sending again."""
    reply = editor.once("play", action=action, **fields)
    if reply is not None:
        return reply
    state = editor.read("play", action="status")
    taken = (state.get("mine") and state.get("state") in ("starting", "playing")
             if action == "start" else state.get("state") in ("stopping", "none"))
    if taken or state.get("failure"):
        return dict(state, status="requested")
    return dict(state, status="request_lost")


def _stop(editor, any_owner, timeout):
    reply = _change(editor, "stop", any=any_owner)
    if reply["status"] != "requested":
        return reply
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = editor.read("play", action="status")
        if state.get("state") == "none":
            return dict(status="ok", state="none")
        time.sleep(.1)
    return dict(reply, status="stop_timeout")


def _start(editor, single, timeout, players=None, server=None):
    chosen = dict(players=players, server=server) if players or server else {}
    reply = _change(editor, "start", single=single, **chosen)
    if reply["status"] != "requested":
        return reply
    settings = {key: reply[key] for key in ("players", "net_mode", "server") if key in reply}
    deadline = time.monotonic() + timeout
    playing_since = seated_since = last = None
    state = "starting"
    while time.monotonic() < deadline:
        now = editor.read("play", action="status")
        state = now.get("state")
        if now.get("failure") or state == "none":
            return dict(status="startup_failed", reason=now.get("failure", "Play did not stay open."), **settings)
        if state == "playing":
            playing_since = playing_since or time.monotonic()
            described = editor.read("describe")
            if chosen:
                # Clients join over several seconds. A player with no pawn yet is reported, not waited for forever.
                seats = [n for n in described.get("peers", []) if n.get("seat")]
                last = described
                if len(seats) == players:
                    seated_since = seated_since or time.monotonic()
                    if described.get("ready") or time.monotonic() - seated_since >= READY_SECONDS:
                        return _session(described, settings)
                else:
                    seated_since = None
            elif described["status"] == "ok" or time.monotonic() - playing_since >= READY_SECONDS:
                result = dict(status=described["status"], state=state, **settings)
                result.update({key: described[key] for key in ("world", "map", "subject", "multiplayer_pie")
                               if key in described})
                if settings.get("players", 1) > 1 or settings.get("net_mode", "standalone") != "standalone":
                    result["note"] = "The user's play settings give several players. play start --single plays one."
                return result
        time.sleep(.25)
    result = _session(last, settings) if last else {}
    return dict(result, status="start_timeout", state=state, **{k: v for k, v in settings.items() if k not in result})


def _session(described, settings):
    """What a multiplayer start reached: each seat, and why it is not ready."""
    result = dict(status=described["status"], state="playing", **settings)
    result.update({key: described[key] for key in ("multiplayer_pie", "ready", "reason") if key in described})
    result["seats"] = [{key: n[key] for key in ("seat", "ready", "reason") if key in n}
                       for n in described.get("peers", []) if n.get("seat")]
    return result


def run(args, connect, request, failure):
    players, server = getattr(args, "players", None), getattr(args, "server", None)
    if (players is None) != (server is None) or players and args.single:
        raise failure("multiplayer needs --players and --server together, without --single")
    editor = Editor(connect, request, failure)
    try:
        if args.play_action == "status":
            return editor.read("play", action="status")
        if args.play_action == "stop":
            return _stop(editor, args.any, 60)
        if args.play_action == "restart":
            stopped = _stop(editor, args.any, 60)
            if stopped["status"] not in ("ok", "not_playing"):
                return stopped
        return _start(editor, args.single, args.timeout, players, server)
    finally:
        editor.close()
