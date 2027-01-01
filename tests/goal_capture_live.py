# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Rendered Both host with Workshop. Use one selector per fresh Play."""
import os
from pathlib import Path

from cli import clips
from tests import live
from tests.pie import fixture
from tests.record import rec, wait


def verify(pid, only):
    mode, = only
    assert mode in ("fx_on", "fx_off", "adapter_on", "adapter_off")
    enabled = mode.endswith("_on")
    effects = mode.startswith("fx")
    with live.session(pid) as call:
        live.command(call, "until", "grounded=true")
        original = rec(call, "status")["summary"].split()[0].lower()
        assert original in ("lite", "full", "off")
        try:
            rec(call, "custom_live" if enabled or not effects else "custom_muted")
            if effects:
                fixture(call, "lab_mesh_aim_clear")
                mesh, = live.command(call, "find", "--name", "LabArch", expected="ok")["meshes"]
                # Aim before the component exists. No look input may precede J in the measured goal.
                live.command(call, "traverse", mesh["handle"], expected="aimed")
                fixture(call, "goal_fx")
                changed = False

                def remap(op, **kw):
                    nonlocal changed
                    response = call(op, **kw)
                    if op == "submit" and response["status"] == "running":
                        fixture(call, "mapping_extra")
                        changed = True
                    return response

                try:
                    result = live.command(remap, "traverse", mesh["handle"], "--key", "J", "--ticks", "20",
                                          expected="delivered")
                    assert changed and result["mapping_changed"], result
                finally:
                    if changed:
                        fixture(call, "mapping_restore")
                print(result)
                fired = [r for r in result.get("callbacks", []) if r["event"] == "activated"]
                assert len(fired) == 1 and fired[0]["object"] == "FirstGoalFX", fired
                assert "steer_tick" not in result and result["viewport_down"] and result["viewport_up"], result
            else:
                switched = False

                def switch(op, **kw):
                    nonlocal switched
                    response = call(op, **kw)
                    if op == "submit" and response["status"] == "running":
                        assert not switched
                        rec(call, "custom_live" if enabled else "custom_muted")
                        switched = True
                    return response

                result = live.command(switch, "plan", "wait .8; key T; key E; key F; adapter wait workshop.event",
                                      "--no-save", expected="completed")
                print(result)
                event = result["rows"][-1]["adapter"]
                assert switched and event["fields"]["amount"] > 0, event

            ident = rec(call, "save")["id"]
            wait(call)
            rec(call, "share")
            try:
                clip = clips.Clip(Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Clips", ident)
                track = "fx" if effects else "adapters"
                assert clip.info["drops"] == 0 and (clip.policy[track] != "off") == enabled
                rows = [r for b in clip.info["blocks"] if b["track"] == track
                        for r in clips.read_block(clip.base, b)["rows"]]
                if not enabled:
                    assert not rows, rows
                elif effects:
                    assert [r["seq"] for r in rows if r["event"] == "activated"] == [fired[0]["seq"]]
                else:
                    assert any(r.get("data", {}).get("name") == "workshop.event" for r in rows), rows
                print(mode, ident, len(rows), "saved rows")
            finally:
                rec(call, "withdraw")
        finally:
            rec(call, original)
