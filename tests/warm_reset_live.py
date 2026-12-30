# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Leave the warm host between worlds or in a match for the next --map reset."""
from tests import access_checks as access, match_live


def verify(pid, only=()):
    if only == ["stopped"]:
        access.elsewhere(pid)
        access.cancelled_start(pid)
        access.play(pid, "stop")
        state = access.play(pid, "status")
        assert state["state"] == "none", state
        print("stopped between Play sessions")
    elif only == ["match"]:
        match_live.start(pid, 2, "listen")
        print("two seats ready, leaving listen match running")
    elif only == ["external"]:
        state = access.play(pid, "status")
        assert state["state"] == "playing" and state["players"] == 1 and not state["mine"], state
        with access.session(pid) as call:
            row = call("describe")
            assert row.get("pawn") and row.get("world"), row
            print("external single player", row["world"], row["map"])
    else:
        raise ValueError("choose stopped, match or external")
