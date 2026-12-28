# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Healthy and faulty public cases in a disposable warm host made from the examples."""
import tempfile
from pathlib import Path

from cli import pw
from tests.live import session
from tests.match_live import command, editor_python, say, start as match_start, stock
from tests.warm import start, stop, world


CASES = {
    "minimal": ("jump", {"clock.value": .5, "rising": 0}, """
pawn.character_movement.set_editor_property('jump_z_velocity', 0.)
pawn.custom_time_dilation = .5
"""),
    "combat": ("hit", {"combat.hit.damage": 2}, """
pawn.set_editor_property('Melee Damage', 2.)
"""),
    "car": ("drive", {"second.gear": 1}, """
movement = pawn.get_component_by_class(unreal.ChaosWheeledVehicleMovementComponent)
movement.set_use_automatic_gears(False)
"""),
    "strategy": ("select", {"after.in_view_selected": 0}, """
action = unreal.load_asset('/Game/Variant_Strategy/Input/Actions/IA_Strategy_SelectAllDoubleClick')
trigger, = action.get_editor_property('triggers')
prop = 'number_of_taps_which_trigger_repeat'
assert trigger.get_editor_property(prop) == 2
trigger.set_editor_property(prop, 3)
"""),
}


def prompts(pid, empty):
    if empty:
        with session(pid) as call:
            assert call("fixture", command="hold_probe_off")["status"] == "ok"
        try:
            with session(pid) as call:
                catalog = call("adapters")
                assert pw.no_adapters(catalog), catalog
            first = say(pid, "key", "J")
            second = say(pid, "key", "J")
            assert first.count("No adapter here") == 1 and first.index("delivered") < first.index("No adapter here"), first
            assert "delivered" in second and "No adapter here" not in second, second
            description = say(pid, "describe")
            assert "No adapter here" in description, description
            print("First input, repeat and first description PASS")
        finally:
            with session(pid) as call:
                assert call("fixture", command="hold_probe_on")["status"] == "ok"
    else:
        description = say(pid, "describe")
        assert "Adapters here:" in description and "car.drivetrain" in description, description
        try:
            match_start(pid, 2, "dedicated")
            listing = say(pid, "adapters")
            assert "No adapter here" not in listing and "adapters" in listing, listing
            print("Project adapters and multiplayer listing PASS", listing[:200])
        finally:
            command(pid, "play", "restart", "--any", "--single")


def verify(pid, only):
    genre, = only
    if genre in ("prompts", "empty"):
        return prompts(pid, genre == "empty")
    name, misses, script = CASES[genre]
    engine = stock()
    assert int(editor_python(engine, "import os\nos.getpid()")) == pid
    path = Path("examples") / genre / (name + ".pw.json")
    with tempfile.TemporaryDirectory() as folder:
        for fault in (False, True):
            try:
                if fault and genre == "strategy":
                    # Enhanced Input copies the asset's triggers when Play begins.
                    editor_python(engine, "import unreal\n" + script)
                if fault:
                    old = world(pid)
                    start(pid, stop(), old)
                if fault and genre != "strategy":
                    editor_python(engine, """
import unreal
game = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()
pawn = unreal.GameplayStatics.get_player_pawn(game, 0)
""" + script)
                with session(pid) as call:
                    if fault and genre == "minimal":
                        assert call("adapter", name="demo.dilation", mode="read", args={})["fields"]["value"] == .5
                    args = pw.parse(["case", str(path), "--allow-setup", "--output",
                                     str(Path(folder) / f"{genre}-{fault}.json")])
                    result = pw.execute(call, args)
                print(genre, fault, result["verdict"], result.get("status"), result["checks"], flush=True)
                assert result["verdict"] == ("FAIL" if fault else "PASS"), result
                failed = {r["field"]: r["actual"] for r in result["checks"] if r["verdict"] != "PASS"}
                assert failed == (misses if fault else {}), failed
            finally:
                if fault and genre == "strategy":
                    editor_python(engine, "import unreal\n" + script.split("assert trigger")[0] + "trigger.set_editor_property(prop, 2)")
                if fault:
                    old = world(pid)
                    start(pid, stop(), old)
