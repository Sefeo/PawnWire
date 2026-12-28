# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Time the hit effects of Epic's Third Person combat template, a project written without PawnWire.

Run on a disposable Bridge copy whose start map is Variant_Combat/Lvl_Combat.
py -3 -m tests.art_combat_live PID
"""
import json
import sys

from cli import pw
from tests.live import check, command, session


def dummy(call):
    found = command(call, "find", "--class", "Dummy", "--limit", "32", expected="ok")
    return next(m for m in found["meshes"] if m["name"] == "Dummy")


def verify(pid):
    """NS_Damage plays for about a second, so `find --fx`, a separate scan, says whether each swing landed."""
    rows = []
    with session(pid) as call:
        state = check(call("describe"), "ok")
        try:
            assert command(call, "find", "--fx", expected="ok")["matches"] == 0
            # Close, far, then twice from the same place while the hanging dummy swings: natural hits and misses.
            for offset in ("60", "600", "60", None, None) * 3:
                if offset:
                    command(call, "tp", "--stand", dummy(call)["handle"], "--offset", offset, expected="ok")
                command(call, "plan", "wait 1.2", expected="completed")
                assert command(call, "find", "--fx", "Damage", expected="ok")["matches"] == 0
                art = command(call, "plan", "--delta", "off", "--art", "do IA_ComboAttack; wait .7",
                              expected="completed")["art"]
                playing = command(call, "find", "--fx", "Damage", expected="ok")["matches"]
                seen = [e for e in art["events"] if e["event"] == "first_seen"]
                rows.append(dict(offset=offset, playing=playing,
                                 first_seen=[(e["asset"].split(".")[-1], e["arm_ms"], e["within_ms"]) for e in seen]))
                print(json.dumps(rows[-1]), flush=True)
                assert art["spawn_watch"] and "coverage=complete" in pw.art_lines(art)[0], art
            command(call, "tp", "--stand", dummy(call)["handle"], "--offset", "60", expected="ok")
            waited = command(call, "plan", "--delta", "off", "wait 1; do IA_ComboAttack; await fx Damage --timeout 2",
                             expected="completed")
            print("await fx", json.dumps(waited["rows"][-1]))
        finally:
            print(call("finish_benchmark", expected_world=call("describe")["world"])["status"])
    hits = [r for r in rows if r["playing"]]
    print("hits", len(hits), "misses", len(rows) - len(hits))
    assert len(hits) >= 3 and all(not r["playing"] for r in rows if r["offset"] == "600"), rows
    for row in rows:
        assert len(row["first_seen"]) == row["playing"], row
        assert all(name == "NS_Damage" for name, *_ in row["first_seen"]), row


if __name__ == "__main__":
    verify(int(sys.argv[1]))
