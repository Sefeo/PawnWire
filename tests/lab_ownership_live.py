# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""One Third Person Play, Both, --no-setup. Characterize legacy setup and actor lifetimes."""
import time
import traceback

from tests import live
from tests.lab_live import batch, counts, fixture, key, setup, state, toggle, value_probe


def trace(call, mode):
    deadline = time.monotonic() + 2
    while True:
        row = fixture(call, "access_ownership_read")
        if row["later"]:
            break
        assert time.monotonic() < deadline, row
    print(mode, row, flush=True)
    assert row["editor_clean"] and row["gone"] and row["intact"] and not row["dirty_changed"], row
    assert row["single_use"]
    assert row["allocated"] == row["observed"] == (mode != "block"), row
    events = ["reserve"]
    if mode != "block":
        events += ["pin", "components", "begin"]
    if mode == "self":
        events += ["end", "removed"]
    events.append("return")
    if mode not in ("block", "self"):
        events.append("init")
    if mode == "replace":
        assert row["new_identity"]
        events += ["end", "removed"]
    if mode == "fail":
        events.append("failed")
    events += ["callback", "unwind"]
    if mode == "defer":
        assert row["ready"]
        events.append("ready")
    if mode not in ("block", "self", "replace"):
        events += ["release", "end", "removed"]
    assert row["events"].split(",") == events, events
    expected = mode not in ("block", "self")
    assert row["matched"] == row["returned"] == expected
    if mode in ("revoke", "defer"):
        assert row["during"] == ("lab_disabled_blocked" if mode == "revoke" else "running_blocked")
    else:
        assert row["during"] in ("running", "running_blocked")


def verify(pid):
    failed = []
    with live.session(pid) as call:
        live.command(call, "until", "grounded=true")
        assert not state(call)["capabilities"]["legacy_setup"]
        value_probe(call)
        try:
            fixture(call, "access_ownership")
            refusal = batch(call, setup("prepare"), key("K"), expected="invalid_prepare")
            print("prepare followed by K", refusal)
            counts(call)
            for mode in ("normal", "block", "self", "replace", "fail", "defer", "revoke"):
                try:
                    if mode in ("fail", "defer", "revoke"):
                        step = setup("call", "trial.spawn", mode=mode)
                        step["revision"] = state(call)["fixtures"]["revision"]
                        steps = [dict(cmd="wait", seconds=.15), step]
                        if mode != "defer":
                            steps.append(key("K"))
                        expected = dict(fail="fixture_failed", defer="completed", revoke="lab_disabled")
                        result = batch(call, *steps, expected=expected[mode])
                    else:
                        verb = dict(normal="spawn", block="remove", self="reset").get(mode, "spawn")
                        result = live.command(call, "plan", f"setup {verb} trial.{verb} mode={mode}",
                                              expected="completed")
                    print(mode, result["status"], result.get("cleanup"), flush=True)
                    assert result["modified"] and not result.get("first_input")
                    assert result["cleanup"] is True  # Baseline publishes even before deferred disposal.
                    trace(call, mode)
                except Exception:
                    traceback.print_exc()
                    failed.append(mode)
                counts(call)
            positive = key("K")
            batch(call, positive)
            seen = call("fixture", command="value_seen")["status"]
            # APawnWireValueProbe counts each simulation tick with K held.
            assert seen == f"{positive['ticks']} 0 4 4 4 9", seen
            print("K positive control", seen)
            assert not failed, failed
        finally:
            if state(call)["capabilities"]["lab"]:
                toggle(call, False)
