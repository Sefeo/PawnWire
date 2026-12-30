# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Stage E: live access turned on and off in the editor, and Play started and stopped.

Run in the shared test editor on the Third Person level: py -3 -m tests.warm access_checks
One check blocks the game thread on purpose for about 26 seconds.

One pipe serves one client, so every check closes its own session before the next one opens.
The fixture changes access the way the editor menu does, from a core ticker, while this side watches.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from cli import clips, pw
from tests import live
from tests.live import check, command, token

ROOT = Path(__file__).resolve().parents[1]
SESSIONS = Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Sessions"
MENU = "Tools > PawnWire > Live access"


def session(pid):
    return live.session(pid)    # Looked up at call time: tests.warm replaces it.


def manifest(pid):
    return SESSIONS / f"{pid}.json"


def until(what, probe, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        found = probe()
        if found:
            return found
        time.sleep(.05)
    raise AssertionError(f"never happened: {what}")


def send(pid, name):
    with session(pid) as call:
        return check(call("fixture", command=name), "ok")


def cli(pid, *args, expected="ok"):
    """The real command line, as an agent runs it."""
    done = subprocess.run([sys.executable, str(ROOT / "cli/pw.py"), "--pid", str(pid), *args], cwd=ROOT,
                          capture_output=True, text=True, encoding="utf8", timeout=300)
    text = done.stdout.strip() or done.stderr.strip().splitlines()[0]
    result = json.loads(text.splitlines()[0])
    status = result.get("status") or result.get("error", "").split(":")[0]
    assert status == expected, (args, result, done.stderr)
    assert (done.returncode == 0) == (expected == "ok"), (args, done.returncode, result)
    return result


def play(pid, *args, expected="ok"):
    return cli(pid, "play", *args, expected=expected)


def beats(pid):
    """The pipe name and the health files, taken while access is still on."""
    return pw.select(SESSIONS, pid)[1], set(SESSIONS.glob("*.health"))


def closed(pid, before):
    """Wait for access to close. Return what an agent is told while it is closed."""
    name, health = before
    until("access closes", lambda: not manifest(pid).exists())
    assert pw.pipe_state(name) == "missing", pw.pipe_state(name)
    gone = health - set(SESSIONS.glob("*.health"))
    assert len(gone) == 1, gone
    try:
        pw.select(SESSIONS, pid)
    except pw.WireError as error:
        told = str(error)
    else:
        raise AssertionError("a session was found while access was off")
    flags = "-PawnWire -PawnWireDrive -PawnWireScreenshots"
    assert told.startswith("no_session:") and MENU in told and flags in told and told.index(MENU) < told.index(flags), told
    assert "-PawnWire alone only reads" in told, told
    answer = cli(pid, "describe", expected="no_session")
    assert MENU in answer["error"], answer
    return told


def reopened(pid):
    until("access opens again", lambda: manifest(pid).exists(), 20)
    time.sleep(.2)


def elsewhere(pid):
    """The Play that the test editor's automation started is not PawnWire's to stop."""
    state = play(pid, "status")
    assert state["state"] == "playing" and state["mine"] is False, state
    refused = play(pid, "stop", expected="started_elsewhere")
    assert refused["state"] == "playing", refused
    again = play(pid, "start", expected="already_playing")
    assert again["mine"] is False, again
    started = play(pid, "restart", "--any")
    assert started["state"] == "playing" and started["players"] == 1 and "note" not in started, started
    assert play(pid, "status")["mine"] is True
    play(pid, "start", expected="already_playing")
    print("Play started elsewhere: stop refused, restart --any PASS, world", started["world"])


def held_key(pid):
    before = beats(pid)
    with session(pid) as call:
        state = check(call("describe"), "ok")
        command(call, "until", "grounded=true", "--timeout", "4s")
        ident = token()
        check(call("submit", id=ident, target=state["target"], test="key", key="W", hold_s=5, timeout=7), "running")
        check(call("fixture", command="access_cycle"), "ok")
        time.sleep(.3)
        assert check(call("read", fields="speed"), "ok")["speed"] > 0
        # A client that left first would end the run itself, as disconnected.
        until("access closes under the client", lambda: not manifest(pid).exists())
    told = closed(pid, before)
    print("access off: no pipe, no session file, told:", told)
    reopened(pid)
    with session(pid) as call:
        receipt = check(call("collect", id=ident), "access_off")
        assert receipt["viewport_down"] and receipt["press_tick"] <= receipt["release_tick"], receipt
        assert not receipt.get("release_unavailable"), receipt
        off, on = until("both steps", lambda: (lambda s: s if len(s) == 2 else None)(
            check(call("fixture", command="access_seen"), "ok")["steps"]))
        assert off == dict(level="off", held_before=True, manifest=False, workers=0), off
        assert on == dict(level="drive", held_before=False, manifest=True, workers=1), on
        command(call, "until", "speed<1", "--timeout", "4s")
    print("access off during a held key: released, run ended with access_off PASS")


def recording(pid):
    before = beats(pid)
    with session(pid) as call:
        if not check(call("describe"), "ok")["recorder"]:
            print("recording while access is off NOT TESTED: this host has no Recorder")
            return
        # Put the history back as found: a rolling history keeps effect and animation listeners bound.
        found = check(call("recorder_test", command="status"), "ok")["summary"].split()[0].lower()
        assert found in ("off", "lite", "full"), found
        check(call("recorder_test", command="full"), "ok")
        check(call("recorder_test", command="record"), "ok")
        began = time.monotonic()
        time.sleep(1)
        report = check(call("recorder_test", command="status"), "ok")
        assert report["summary"].startswith("REC "), report
        check(call("fixture", command="access_cycle"), "ok")
        asked = time.monotonic() - began
    closed(pid, before)
    reopened(pid)
    with session(pid) as call:
        report = check(call("recorder_test", command="status"), "ok")
        assert report["summary"].startswith("REC "), report
        time.sleep(.5)
        check(call("recorder_test", command="record"), "ok")
        report = until("the clip is written", lambda: (lambda r: r if not r["pending"] else None)(
            call("recorder_test", command="status")))
        check(call("recorder_test", command="share"), "ok")
        try:
            clip = clips.Clip(Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Clips", report["id"])
            duration = clip.info["duration"]
            # Access was off from about 2 s to 4 s after it was asked for.
            inside = clips.execute(pw.parse(["clip", "read", report["id"], "--tracks", "motion",
                                             "--from", f"{asked + 2.5:.2f}", "--to", f"{asked + 3.5:.2f}"]))
            assert duration > asked + 4 and inside["rows"], (asked, duration, inside)
        finally:
            check(call("recorder_test", command="withdraw"), "ok")
            check(call("recorder_test", command=found), "ok")
    print(f"recording continued while access was off PASS ({duration:.1f} s, "
          f"{len(inside['rows'])} motion rows inside the gap)")


def five_times(pid):
    before = len(list(SESSIONS.glob("*.health")))
    send(pid, "access_five")
    time.sleep(9)
    reopened(pid)
    with session(pid) as call:
        steps = until("all steps", lambda: (lambda s: s if len(s) == 17 else None)(
            check(call("fixture", command="access_seen"), "ok")["steps"]))
        for step in steps:
            is_open = step["level"] != "off"
            assert step["manifest"] is is_open and step["workers"] == int(is_open), steps
        assert [s["level"] for s in steps] == ["off", "read", "drive"] * 5 + ["off", "drive"], steps
        assert check(call("describe"), "ok")["drive"] is True
    time.sleep(1.5)
    assert len(list(SESSIONS.glob("*.health"))) == before, (before, list(SESSIONS.glob("*.health")))
    print("off, read, drive, off five times: one thread and one session file while open, none while off PASS")


def read_only(pid):
    send(pid, "menu_extra")
    time.sleep(.5)    # A click needs a painted widget.
    send(pid, "access_read")
    time.sleep(1.5)
    reopened(pid)
    try:
        with session(pid) as call:
            assert check(call("describe"), "ok")["drive"] is False
            command(call, "key", "W", "--seconds", ".1", expected="read_only")
            command(call, "ui", "click", "Row 1", expected="read_only")
            command(call, "ui", "type", "Notes", "x", expected="read_only")
            listed = command(call, "ui", expected="ok")["widgets"]
            assert {"Rows", "Notes", "Locked"} <= {row.get("name") for row in listed}, listed
            assert call("fixture", command="menu_log")["status"] == ""    # No press or commit was logged.
        for verb in ("start", "stop"):
            play(pid, verb, expected="read_only")
        assert play(pid, "status")["state"] == "playing"
    finally:
        send(pid, "access_restore")
        time.sleep(1.5)
        reopened(pid)
        send(pid, "menu_extra_close")
    print("read only: play start, play stop, key W, ui click and ui type answer read_only, ui still lists PASS")


def twice(pid):
    """Start, act, check and stop, two times over. Nothing from the first Play answers in the second."""
    old = None
    play(pid, "stop")
    play(pid, "stop", expected="not_playing")
    with tempfile.TemporaryDirectory() as folder:
        case = Path(folder) / "door.pw.json"
        case.write_text(json.dumps(dict(version=1, steps=[
            "key K --seconds .1", "expect actor(StateDoor):bOpen=true within=2"])), encoding="utf8")
        for attempt in (1, 2):
            started = play(pid, "start")
            with session(pid) as call:
                state = check(call("describe"), "ok")
                assert state["world"] == started["world"], (state["world"], started)
                command(call, "until", "grounded=true", "--timeout", "6s")
                handle = command(call, "nearby", "--limit", "1", expected="ok")["actors"][0]["handle"]
                if old:
                    assert state["world"] != old["world"] and state["target"] != old["target"]
                    check(call("read", target=old["target"]), "stale_target")
                    command(call, "inspect", old["handle"], expected="stale_actor")
                check(call("fixture", command="coverage_state"), "ok")
                verdict = command(call, "case", str(case), "--output", str(Path(folder) / f"{attempt}.json"),
                                  expected="completed")
                assert verdict["verdict"] == "PASS", verdict
                old = dict(world=state["world"], target=state["target"], handle=handle)
            stopped = play(pid, "stop")
            assert stopped["state"] == "none", stopped
            assert play(pid, "status")["state"] == "none"
    print("play start, action, expect, play stop, twice: both PASS, old handles refused")


def two_players(pid):
    """The user's own settings are used as they are. --single runs on a copy."""
    send(pid, "access_two_players")
    try:
        started = play(pid, "start")
        assert started["players"] == 2 and started["net_mode"] == "listen_server", started
        assert "--single" in started["note"], started
        play(pid, "stop")
        single = play(pid, "start", "--single")
        assert single["players"] == 1 and single["net_mode"] == "standalone" and "note" not in single, single
        assert single["subject"]["kind"] == "character", single
        saved = send(pid, "access_seen")
        assert saved["players"] == 2 and saved["net_mode"] == "listen_server", saved
        play(pid, "stop")
    finally:
        send(pid, "access_settings_restore")
    print("two players reported, --single plays one and leaves the settings PASS")


def broken_blueprint(pid):
    send(pid, "access_bp_break")
    try:
        refused = play(pid, "start", expected="blueprint_errors")
        assert any(name.startswith("PawnWireBroken") for name in refused["blueprints"]), refused
        assert refused["count"] == len(refused["blueprints"]) == 1, refused
        assert play(pid, "status")["state"] == "none"
    finally:
        send(pid, "access_bp_fix")
    play(pid, "start")
    print("a Blueprint that does not compile: blueprint_errors, then Play after the fix PASS")


def cancelled_start(pid):
    """Cancel a real queued request, then check an external start and a healthy retry."""
    from tests import warm
    play(pid, "stop")
    send(pid, "access_cancel_next")
    failed = play(pid, "start", expected="startup_failed")
    assert failed["reason"], failed
    state = play(pid, "status")
    assert state["state"] == "none" and not state["mine"] and state["failure"], state
    if pid in warm.editors("-PawnWireLocalReset"):
        warm.local_start(pid, None)
    else:
        from tests.art_recheck_live import Stock
        Stock().begin_play()
    until("external Play after cancellation", lambda: play(pid, "status")["state"] == "playing", 30)
    external = play(pid, "status")
    assert not external["mine"] and not external.get("failure"), external
    elsewhere(pid)
    print("cancelled Play cleared ownership, external Play protected, healthy retry PASS")


def blocked(pid):
    """A game thread that does not answer, as behind a dialog."""
    send(pid, "access_block")
    time.sleep(.6)
    began = time.monotonic()
    answer = play(pid, "status", expected="editor_blocked")
    waited = time.monotonic() - began
    assert answer["local"]["heartbeat"] == "stale" and answer["local"]["process_alive"], answer
    assert 19 <= waited <= 25, waited
    until("the editor answers again", lambda: pw.local_health(pid).get("heartbeat") == "recent", 30)
    assert play(pid, "status")["state"] == "playing"
    print(f"a silent editor: editor_blocked after {waited:.0f} s PASS")


def access(pid):
    try:
        elsewhere(pid)
        held_key(pid)
        recording(pid)
        five_times(pid)
        read_only(pid)
        twice(pid)
        two_players(pid)
        broken_blueprint(pid)
        cancelled_start(pid)
        blocked(pid)
    finally:
        # The caller finishes in a Play world, whatever happened here.
        reopened(pid)
        if play(pid, "status")["state"] == "none":
            play(pid, "start")


def verify(pid):
    access(pid)    # It opens and closes sessions of its own and ends in a Play that PawnWire started.
    with session(pid) as call:
        check(call("finish_benchmark", expected_world=check(call("describe"), "ok")["world"]), "ok")


if __name__ == "__main__":
    verify(int(sys.argv[1]))
