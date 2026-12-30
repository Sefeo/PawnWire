# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""One clear answer when parts do not match or something is missing. Run it with tests.warm on the Third Person level.

Harmless checks first. The last one takes the player's Enhanced Input away, which only a Play restart gives back.
"""
import json
import os
from pathlib import Path
import tempfile
import time

from cli import pw, scenarios
from tests.live import check, command, idle, session, token


def fixture(call, name):
    return check(call("fixture", command=name), "ok")


def said(call, *words):
    """The error a command ends with."""
    try:
        pw.execute(call, pw.parse(words))
    except ValueError as error:
        return str(error)
    raise AssertionError(words)


def catalog(call):
    reply = check(call("adapters"), "ok")
    return {row["name"]: row for row in reply["adapters"]}, reply.get("adapter_errors", [])


def numbers(call, pid):
    found = pw.local_health(pid)
    assert found["protocol"] == pw.PROTOCOL, found
    state = call("describe")
    assert state["protocol"] == pw.PROTOCOL and state["version"] == found["version"], (state, found)
    print("protocol", state["protocol"], "plugin", state["version"], "cli", pw.cli_version())


def flags(call):
    """One adapter with and one without each flag, then a refused one beside its healthy twin."""
    try:
        fixture(call, "flag_probe")
        rows, errors = catalog(call)
        found = {name: (rows[name]["multiplayer"], rows[name]["capture"]) for name in
                 ("test.flagged", "test.refused", "board.order", "board.preview")}
        assert found == {"test.flagged": (True, "Full"), "test.refused": (False, "None"),
                         "board.order": (False, "Any"), "board.preview": (False, "None")}, found
        assert not errors, errors
        print("flags", found)
        fixture(call, "flag_probe_faulty")    # A meaning of 257 characters.
        rows, errors = catalog(call)
        assert "test.flagged" in rows and "test.refused" not in rows, sorted(rows)
        line, = errors
        assert "test.refused" in line and "257 characters" in line, errors
        verdict = scenarios.doctor(call("describe"), [])
        assert verdict["status"] == "requirements_missing" and verdict["adapter_errors"] == errors, verdict
        print("refused", line)
        fixture(call, "flag_probe")
        rows, errors = catalog(call)
        assert "test.refused" in rows and not errors, (sorted(rows), errors)
    finally:
        fixture(call, "flag_probe_off")


def other_protocol(call):
    """A request with no protocol number, as an older CLI sends it, or with another one, reaches no key."""
    def since(seq):
        return [(e["event"], e.get("action")) for e in call("read", fields="events")["events"] if e["seq"] > seq]

    command(call, "until", "grounded=true")
    target, own = call("describe")["target"], pw.PROTOCOL
    seq = call("read", fields="events")["events"][-1]["seq"]
    for theirs in (None, own + 1):
        key = dict(test="key", key="SpaceBar", ticks=5, target=target, id=token())
        try:
            pw.PROTOCOL = theirs
            found = call("submit", **key)
        finally:
            pw.PROTOCOL = own
        assert found["status"] == "version_mismatch" and "Nothing was done." in found["reason"], found
        time.sleep(.3)
        assert since(seq) == [], ("input arrived", theirs, since(seq))
        print("refused protocol", theirs, "|", found["reason"], "|", found["fix"])
    # The same key with this CLI's number does arrive, so the silence above means something.
    command(call, "key", "SpaceBar", "--ticks", "5", expected="delivered")
    command(call, "until", "grounded=true")
    assert ("down", "IA_Jump") in since(seq), since(seq)
    print("own protocol:", since(seq))


def many_requests(call):
    """A long session forgets its oldest request numbers, and the editor does not refuse further actions."""
    fixture(call, "retired_ids")
    print("request numbers: only the oldest is forgotten")


def nesting(call):
    """A request may nest 64 levels, itself included. Brackets inside a string are not nesting."""
    def nested(levels):
        value = []
        for _ in range(levels - 1):
            value = [value]
        return value

    check(call("describe", extra=nested(63)), "ok")
    check(call("describe", extra=nested(64)), "bad_json")
    check(call("describe", extra=dict(text='["\\' + "[{" * 5000)), "ok")
    print("nesting: 64 levels are read, 65 are refused")


def nearby_limit(call):
    refused = call("read", query="nearby", cm=1000, limit=16, **{"class": ""})
    assert refused["status"] == "invalid_search" and "1 to 15" in refused["reason"], refused
    check(call("read", query="nearby", cm=1000, limit=15, **{"class": ""}), "ok")
    print("limit 16:", refused["reason"])


def case_files(call, folder):
    state = call("describe")
    here = dict(project=state["project"], map=state["map"].split("_", 2)[-1] if state["map"].startswith("UEDPIE_")
                else state["map"])
    path = folder / f"here-{token()}.pw.json"    # The receipt is named after the file.

    def write(**fields):
        path.write_text(json.dumps(fields), encoding="utf8")

    for wrong, key in ((dict(here, map="Lvl_Nowhere"), "map"), (dict(here, project="Nobody"), "project")):
        write(version=1, name="here", steps=["wait .1"], checks=[], **wrong)
        line = said(call, "case", str(path))
        assert line.startswith("case_host_mismatch: ") and repr(wrong[key]) in line and repr(here[key]) in line, line
        print(line)
    write(version=1, name="here", steps=["wait .1"], checks=[], **here)
    result = pw.execute(call, pw.parse(["case", str(path), "--output", str(folder / "observed.json")]))
    # This legacy case deliberately has no checks.
    assert result["verdict"] == "OBSERVED" and result["cleanup"], result
    print("matching case:", result["verdict"])
    write(hello=1)
    line = said(call, "case", str(path))
    assert line.startswith("not_a_case"), line
    print(line)


def direct_keys(call):
    """A level that binds keys itself: keys and the mouse work, and do, jump and traverse say why they cannot."""
    command(call, "do", "IA_Jump", "--tap", "--until", "grounded=false")    # With Enhanced Input it jumps.
    command(call, "until", "grounded=true")
    idle(call)
    fixture(call, "direct_keys")
    deadline = time.monotonic() + 5
    while (state := call("describe")).get("actions") != []:
        assert time.monotonic() < deadline, state
        time.sleep(.05)
    assert state["capabilities"]["enhanced_input"] is False, state["capabilities"]
    advice = scenarios.doctor(state, [])["advice"]
    assert any("Use key and mouse" in line for line in advice), advice
    for words in (["do", "IA_Jump", "--tap"], ["jump"], ["traverse", "t1", "--use", "IA_Jump"]):
        found = pw.execute(call, pw.parse(words))
        assert found["status"] == "no_input_actions" and "key KEY" in found["reason"], (words, found)
    print(found["reason"])
    command(call, "key", "SpaceBar", "--ticks", "5", expected="delivered")
    command(call, "until", "grounded=false", "--timeout", "1s")
    command(call, "until", "grounded=true")
    before = call("describe")["look"]
    command(call, "mouse", "40", "0", expected="delivered")
    after = call("describe")["look"]
    assert after != before, (before, after)
    print("direct keys: SpaceBar jumped, the mouse turned the view from", before, "to", after)


def verify(pid):
    with session(pid) as call, tempfile.TemporaryDirectory() as folder:
        numbers(call, pid)
        flags(call)
        other_protocol(call)
        many_requests(call)
        nesting(call)
        nearby_limit(call)
        case_files(call, Path(folder))
        direct_keys(call)
        check(call("finish_benchmark", expected_world=call("describe").get("world")), "ok")
