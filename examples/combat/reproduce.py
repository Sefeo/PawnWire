# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""From the project root, run py -3 reproduce.py PID WORLD in fresh single-player
Lvl_Combat with WireCombat, Play and control and Lab mode already enabled.
Use the PID and world from pw describe. This places the player twice, writes
enemy HP directly and taps attack once. Review the receipts before another Play.
"""
import argparse
import json
import math
from pathlib import Path
from queue import Empty, Queue
import re
import shlex
import subprocess
import sys
import tempfile
from threading import Thread
import uuid


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def token(value):
    require(re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", value), "invalid identity")
    return value


def prepare_case():
    return dict(version=1, map="Lvl_Combat", requires=["combat.hit", "combat.last_hit"], timeout=15,
                allow_errors=[
                    dict(category="LogStateTree", contains="Could not find context actor of type BP_CombatEnemy_C. StateTree will not update."),
                    dict(category="LogStateTree", contains="Missing external data requirements. StateTree will not update.")],
                steps=["bind start combat.last_hit", "expect combat.last_hit hit=0 exists=false",
                       "setup place x=150 y=1750 z=443 yaw=0 pitch=0", "wait 1",
                       "setup place x=2650 y=1800 z=310 yaw=0 pitch=0", "setup inspect"],
                checks=[["start.hit", "==", 0], ["start.exists", "==", False]])


def enemy(reply):
    require(reply["truncated"] is False and len(reply["actors"]) == 1 and reply.get("origin") != "camera",
            "need one unambiguous enemy")
    actor = reply["actors"][0]
    require(actor["class"] == "BP_CombatEnemy_C" and re.fullmatch(r"BP_CombatEnemy_C_\d+", actor["name"])
            and re.fullmatch(r"t[\w-]+", actor["handle"]) and 0 < actor["cm"] <= 180 and abs(actor["yaw"]) <= 20,
            "enemy not ready in front of player")
    return actor


def attack_case(actor):
    path = actor["handle"] + ":Current HP"
    return dict(version=1, map="Lvl_Combat", requires=["combat.hit", "combat.last_hit"], timeout=15,
                steps=["bind start combat.last_hit", "expect combat.last_hit hit=0 exists=false",
                       f'expect "{path}=5"', f'setup set "{path}" 10', f'expect "{path}=10"',
                       f'bind before "{path}"', "expect combat.last_hit hit=0 exists=false",
                       "do IA_ComboAttack --tap",
                       "adapter wait combat.hit by_player=true to_player=false --timeout 2",
                       "bind last combat.last_hit", f'bind after "{path}"'],
                checks=[["start.hit", "==", 0], ["start.exists", "==", False], ["before", "==", 10],
                        ["combat.hit.by_player", "==", True], ["combat.hit.to_player", "==", False],
                        ["combat.hit.damage", "==", 1], ["combat.hit.victim", "==", actor["name"]],
                        ["combat.hit.hit", "==", 1], ["last.hit", "==", "$combat.hit.hit"],
                        ["last.enemy", "==", "$combat.hit.victim"], ["last.exists", "==", True],
                        ["after", "==", 9]])


def verify_hit(result, actor):
    write, tap, event = result["rows"][3], result["rows"][7], result["rows"][8]["adapter"]
    require(write["path"] == actor["handle"] + ":Current HP" and write["before"] == 5 and write["direct"]
            and write["requested"] == write["immediate"] == write["next"] == 10
            and result["last_intervention"] == dict(step=4, operation="set", tick=write["tick"]),
            "missing HP write evidence")
    require(result["inherited_modified"] and result["after_input"] is False
            and result["first_input"] == dict(cmd="do", step=8, tick=tap["press_tick"])
            and tap["action"] == "IA_ComboAttack" and tap["route"] == "enhanced_action"
            and write["tick"] < write["next_tick"] < tap["press_tick"] <= tap["action_tick"] <= tap["release_tick"]
            and event["name"] == "combat.hit" and event["world"] == result["world"] and event["role"] == "standalone"
            and tap["action_tick"] < event["tick"] <= result["rows"][8]["tick"],
            "unconfirmed input or hit timing")
    hit, last = event["fields"], result["rows"][9]["fields"]
    require(hit["by_player"] is True and hit["to_player"] is False and hit["damage"] == 1
            and hit["victim"] == last["enemy"] == actor["name"] and hit["hit"] == last["hit"] == 1
            and last["exists"] is True, "hit does not identify this enemy")


def verify_health(result):
    rows = result["rows"]
    before, after = rows[5], rows[10]
    require(before["path"] == rows[3]["path"] == after["path"] and before["value"] == 10 and after["value"] == 9
            and before["tick"] < rows[7]["press_tick"] < rows[8]["adapter"]["tick"] < after["tick"],
            "missing same-enemy HP change")


def relative_setup(run, case, folder, world, target):
    """The 5.7 enemy can wander before the second placement. Never move the enemy."""
    doc = prepare_case()
    activation = dict(doc, steps=doc["steps"][:4] + ["setup inspect"])
    started = case("activate", activation, target)
    first, pose = started["rows"][2], started["rows"][-1]
    require(not started["inherited_modified"] and "first_input" not in started
            and first["actual"] == [150, 1750, 443] and pose["target"] == first["target"] != target,
            "activation not confirmed")
    near = ("nearby", "--class", "BP_CombatEnemy", "--cm", "100000", "--limit", "15")
    seen = run(*near)
    require(seen["truncated"] is False and len(seen["actors"]) == 1 and seen.get("origin") != "camera",
            "need one enemy after activation")
    actor = seen["actors"][0]
    require(actor["class"] == "BP_CombatEnemy_C" and re.fullmatch(r"BP_CombatEnemy_C_\d+", actor["name"])
            and re.fullmatch(r"t[\w-]+", actor["handle"]), "unexpected enemy")
    obj = run("object", actor["handle"])
    (folder / "enemy.json").write_text(json.dumps(obj), encoding="utf8")
    x, y, z = obj["pos"]
    require(obj["world"] == world and obj["class"] == actor["class"] and obj["object"] == actor["name"]
            and all(type(v) in (int, float) and math.isfinite(v) for v in (x, y, z))
            and obj["velocity"] == [0, 0, 0] and math.dist([x, y, z], [2790, 1750, 300]) <= 500,
            "enemy not stationary in the Combat arena")
    place = [round(x) - 105, round(y), 310]
    command = f"setup place x={place[0]} y={place[1]} z=310 yaw=0 pitch=0"
    positioned = case("prepare", dict(doc, steps=doc["steps"][:2] + [command, "setup inspect"]), pose["target"])
    second, final = positioned["rows"][2:]
    require(positioned["inherited_modified"] and "first_input" not in positioned
            and second["actual"] == place and final["target"] == second["target"] != pose["target"]
            and math.dist(final["actual"], place) <= 10 and final["look"] == [1, 0, 0], "placement not confirmed")
    nearby = run(*near)
    current = enemy(nearby)
    require(current["name"] == actor["name"] and current["handle"] != actor["handle"], "enemy not reacquired")
    check = run("object", current["handle"])
    require(check["world"] == world and check["object"] == obj["object"] and check["class"] == obj["class"]
            and check["uid"] == obj["uid"] and check["lifetime"] == obj["lifetime"], "enemy changed")
    return final, nearby


def reproduce(pid, world, *, timeout=25, relative=False):
    # Keep one installed CLI alive while the enemy moves. The shell stops on
    # the first failed command. Closing stdin never resubmits an uncertain tap.
    # Own the Python process directly. Killing a Windows batch wrapper can leave
    # the client running with the reply pipe open.
    command = [sys.executable, "Plugins/PawnWire/CLI/cli/pw.py", "--pid", str(pid), "--world", token(world), "shell"]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as shell:
        replies = Queue()

        def read():
            for line in shell.stdout:
                replies.put(line)
            replies.put(None)

        Thread(target=read, daemon=True).start()

        def run(*args):
            shell.stdin.write(shlex.join([*args, "--json"]) + "\n")
            shell.stdin.flush()
            try:
                line = replies.get(timeout=timeout)
            except Empty:
                shell.kill()
                shell.wait()
                raise ValueError("command timed out") from None
            require(line, "CLI disconnected")
            reply = json.loads(line)
            require(reply.get("pid") == pid and reply.get("world") == world and reply["status"] in ("ok", "completed"),
                    f"{args[0]} {reply.get('status')} {reply.get('verdict')}")
            return reply

        try:
            actor, result = encounter(run, world, relative=relative)
        finally:
            shell.stdin.close()
            try:
                code = shell.wait(timeout=5)
            except subprocess.TimeoutExpired:
                shell.kill()
                shell.wait()
                raise
        require(code == 0, f"shell exit {code}")
    print("PASS modified=true clean_pass=false", actor["name"], actor["handle"], "HP 5 -> 10 -> 9",
          "input", result["first_input"], "hit tick", result["rows"][8]["adapter"]["tick"])


def encounter(run, world, *, relative=False):
    folder = Path("Saved/PawnWire/Cases") / uuid.uuid4().hex
    folder.mkdir(parents=True)
    print("Evidence", folder, flush=True)

    def case(name, doc, target):
        output = folder / (name + ".json")
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            source = Path(temp) / "case.pw.json"
            source.write_text(json.dumps(doc), encoding="utf8")
            brief = run("case", str(source), "--target", token(target), "--allow-setup", "--output", str(output))
        saved = json.loads(output.read_text(encoding="utf8"))
        for row in (brief, saved):
            require(row["world"] == world and row["id"] == brief["id"] and row["verdict"] == "PASS"
                    and row["status"] == "completed" and row["modified"] is True and row["clean_pass"] is False
                    and row["cleanup"] is True and row["setup"] and not row.get("history_unknown")
                    and not row.get("input_unknown"), f"{name} not verified")
        require(len(saved["rows"]) == len(doc["steps"]) and brief["checks"] == saved["checks"]
                and [c["field"] for c in saved["checks"]] == [c[0] for c in doc["checks"]]
                and all(c["verdict"] == "PASS" for c in saved["checks"]),
                "missing check")
        return saved

    initial = run("describe")
    require(re.sub(r"^UEDPIE_\d+_", "", initial["map"]) == "Lvl_Combat" and not initial.get("multiplayer_pie")
            and not initial.get("modified") and not initial.get("history_unknown")
            and initial["capabilities"]["lab"] and initial["capabilities"]["set"], "need fresh Combat Play with Lab")
    near = ("nearby", "--class", "BP_CombatEnemy", "--cm", "100000", "--limit", "15")
    empty = run(*near)
    require(empty["truncated"] is False and not empty["actors"], "already activated")
    if relative:
        pose, nearby = relative_setup(run, case, folder, world, initial["target"])
    else:
        prep = case("prepare", prepare_case(), initial["target"])
        first, second, pose = (prep["rows"][i] for i in (2, 4, 5))
        require(not prep["inherited_modified"] and "first_input" not in prep
                and first["actual"] == [150, 1750, 443] and second["actual"] == [2650, 1800, 310]
                and pose["target"] == second["target"] and math.dist(pose["actual"], second["actual"]) <= 10
                and pose["look"] == [1, 0, 0], "placement not confirmed")
        nearby = run(*near)
    actor = enemy(nearby)
    (folder / "nearby.json").write_text(json.dumps(nearby), encoding="utf8")
    result = case("attack", attack_case(actor), pose["target"])
    verify_hit(result, actor)
    verify_health(result)
    return actor, result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pid", type=int)
    parser.add_argument("world")
    parser.add_argument("--relative", action="store_true", help="place the player relative to the stationary enemy in the 5.7 arena")
    args = parser.parse_args()
    try:
        reproduce(args.pid, args.world, relative=args.relative)
    except (OSError, ValueError, KeyError, TypeError, IndexError, subprocess.TimeoutExpired) as error:
        sys.exit(f"Combat not verified. Do not replay in this Play. {error}")
