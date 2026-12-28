# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Find, hit and check an enemy's health in Epic's Third Person combat level, a game nobody prepared.

Run in the shared test editor on Variant_Combat/Lvl_Combat. Nothing about the level is assumed beyond
what nearby and inspect --match answer. The level spawns enemies only when the player walks into its
activation volume, 24 m ahead and 5.5 m higher. A wall 4 m tall stands in front of the spawn point, the
character has no jump action and traverse walks straight, so the test teleports there. That is setup.
Prints every command with the size of its reply.
"""
import json
import math
from pathlib import Path
import sys
import tempfile
import time

from cli import pw
from tests.live import check, command, session


def verify(pid):
    calls = []
    with session(pid) as call:
        check(call("describe"), "ok")

        def ask(*args, expected="ok"):
            """One command as an agent sends it, with the reply it would read."""
            parsed = pw.parse(args)
            result = pw.execute(call, parsed)
            assert result["status"] in expected.split(), result
            text = pw.render_result(pid, result, parsed)
            calls.append((len(" ".join(args).encode()), len(text.encode())))
            print(">", " ".join(args))
            print(text)
            return result

        try:
            volume = ask("nearby", "--class", "ActivationVolume", "--cm", "100000")["actors"][0]["handle"]
            where = ask("inspect", volume, "--match", "RelativeLocation")["rows"]
            at = [next(r["value"] for r in where if r["path"].endswith("RelativeLocation." + axis)) for axis in "XYZ"]
            with tempfile.TemporaryDirectory() as folder:
                bookmark = Path(folder) / "volume.json"
                command(call, "bookmark", str(bookmark), expected="ok")
                saved = json.loads(bookmark.read_text(encoding="utf8"))
                saved["pos"] = [at[0], at[1], at[2] + 100]
                bookmark.write_text(json.dumps(saved), encoding="utf8")
                command(call, "tp", str(bookmark), expected="ok")

            deadline, enemies = time.monotonic() + 30, []
            while not enemies and time.monotonic() < deadline:
                time.sleep(1)
                enemies = command(call, "nearby", "--class", "BP_CombatEnemy", "--cm", "100000",
                                  expected="ok")["actors"]
            enemy = ask("nearby", "--class", "BP_CombatEnemy", "--cm", "100000")["actors"][0]
            handle = enemy["handle"]
            listed = ask("inspect", handle, "--match", "HP")
            own = [r for r in listed["rows"] if r["path"].startswith(handle + ":") and r["type"] in ("int", "float")]
            health = next(r for r in own if "max" not in r["path"].lower())
            path, before = health["path"], health["value"]
            assert before > 0, own

            # The character attacks the way it faces, so it takes a step toward the enemy first.
            # An attack can miss a moving enemy. Each try is one plan.
            for attempt in range(1, 9):
                run = ask("plan", f"traverse {handle} --move IA_Move --look IA_MouseLook --range 120; "
                                  "do IA_Move --value=0,1 --seconds .1; "
                                  f"do IA_ComboAttack --until '{path}<{before:g}' --timeout 2",
                          "--delta", "off", "--no-save", "--timeout", "20",
                          expected="completed timeout no_progress")
                if run["status"] == "completed":
                    break
            hit = run["rows"][-1]
            assert run["status"] == "completed", run
            assert hit["before"] == before and hit["value"] < before and "already_true" not in hit, hit
            assert ask("state", path)["values"][0]["value"] < before
            # One search of the whole level, outside the counted calls. It must not hold up the game.
            wide = command(call, "inspect", "near", "--match", "HP", "--cm", "100000", expected="ok")
            assert any(actor["handle"] != "pawn" and actor["class"].startswith("BP_CombatEnemy")
                       for actor in wide["actors"]), wide
            assert wide["search_ms"] < 50, wide
            print(f"inspect near 1 km: {wide['searched']} of {wide['in_range']} actors, {wide['search_ms']} ms, "
                  f"truncated {wide['truncated']}, more_actors {wide.get('more_actors', 0)}, "
                  f"left_out {[a['left_out'] for a in wide['actors'] if 'left_out' in a]}, "
                  f"partly_searched {wide.get('partly_searched')}")
            assert wide["searched"] == wide["in_range"] and "partly_searched" not in wide, wide
            sent, received = map(sum, zip(*calls))
            print(f"{enemy['class']} {path} fell from {before} to {hit['value']} on attempt {attempt}: "
                  f"{len(calls)} calls, about {math.ceil(sent / 4)} tokens sent and "
                  f"{math.ceil(received / 4)} received, with one teleport and its polling left out")
        finally:
            check(call("finish_benchmark", expected_world=check(call("describe"), "ok")["world"]), "ok")


if __name__ == "__main__":
    verify(int(sys.argv[1]))
