# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Compare the same two walks on fresh listen matches in the disposable door project.

Run with tests.warm door_compare. Inspect the replies before scoring. A pass requires
the named dropped call and closed on both peers after the client, open after the host.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap
import time
import traceback

from tests.art_compare import Attempt, Metered, ROOT
from tests.match_live import start


READ = """import unreal
worlds = {unreal.GameplayStatics.get_player_controller(w, 0).has_authority(): w
          for w in unreal.EditorLevelLibrary.get_pie_worlds(False)}
assert len(worlds) == 2
def door(w):
    return next(a for a in unreal.GameplayStatics.get_all_actors_of_class(w, unreal.Actor)
                if a.get_class().get_name() == 'BP_Door_C')
def opened():
    return [door(worlds[h]).get_editor_property('Opened') for h in (True, False)]
"""

WALK = READ + """import asyncio, uuid
marker = 'walk' + uuid.uuid4().hex
unreal.log(marker)
move = unreal.load_asset('/Game/Input/Actions/IA_Move')
async def enter(host):
    w = worlds[host]
    pawn = unreal.GameplayStatics.get_player_character(w, 0)
    subsystem = next(s for s in unreal.ObjectIterator(unreal.EnhancedInputLocalPlayerSubsystem)
                     if s.get_world() == w)
    distance = []
    for tick in range(75):
        before = unreal.GameplayStatics.get_time_seconds(w)
        subsystem.inject_input_vector_for_action(move, unreal.Vector(0, 1, 0), [], [])
        while unreal.GameplayStatics.get_time_seconds(w) == before:
            await asyncio.sleep(0)
        distance.append(pawn.get_distance_to(door(w)))
    await asyncio.sleep(1)
    return dict(closest_cm=round(min(distance)), opened=opened())
client = await enter(False)
lines = await call_tool('Engine.LogSubsystem.GetLogEntries', pattern=marker+'|No owning connection', maxEntries=0)
at = max(i for i, line in enumerate(lines) if marker in line)
host = await enter(True)
{'client': client, 'host': host, 'warnings': lines[at+1:]}
"""


def drive(pid, attempt):
    for seat in ("@c2", "@c1"):
        for command in (["plan", f"parallel {{ {seat} [do IA_Move --value=0,1 --ticks 75; wait 1] }}"],
                        ["compare", "--seconds", "2", "actor(BP_Door_C):Opened"]):
            args = ["--pid", str(pid), *command]
            attempt.sent(subprocess.list2cmdline([".\\pw.cmd", *args]))
            result = subprocess.run([sys.executable, str(ROOT / "cli/pw.py"), *args],
                                    capture_output=True, encoding="utf8", timeout=45)
            attempt.read(result.stdout + result.stderr)
            result.check_returncode()


def verify(pid):
    stock = Metered()
    assert int(stock.python("import os\nos.getpid()")) == pid
    folder = Path(os.environ["PAWNWIRE_OUTPUT_DIR"])
    folder.mkdir(parents=True, exist_ok=True)
    body, result = WALK.rstrip().rsplit("\n", 1)
    source = "async def run(call_tool):\n" + textwrap.indent(body + "\nreturn " + result, "    ")
    (folder / "door_walk.py").write_text(source, encoding="utf8", newline="\n")
    setup = Attempt("door", "stock", "import", folder)
    stock.script(setup, f"import sys\nsys.path.insert(0,{str(folder)!r})\nimport door_walk\nsys.path.pop(0)\n'ok'")
    print(json.dumps(dict(source_bytes=len(source.encode()), setup=setup.finish(), log=setup.log)))
    rows = []
    for number in (1, 2):
        for method in ("pawnwire", "script", "saved"):
            start(pid, 2, "listen")
            assert stock.python(READ + "opened()") == [False, False]
            attempt = Attempt("door", "pawnwire" if method == "pawnwire" else "stock", method, folder)
            begin = time.perf_counter()
            try:
                if method == "pawnwire":
                    drive(pid, attempt)
                else:
                    code = WALK if method == "script" else "import door_walk as h\nawait h.run(call_tool)"
                    stock.script(attempt, code)
            except Exception:
                attempt.row["error"] = traceback.format_exc()
            attempt.row.update(elapsed_ms=round((time.perf_counter() - begin) * 1000, 2),
                               number=number, transcript=attempt.log)
            rows.append(attempt.finish())
            print(json.dumps(rows[-1]), flush=True)
            (folder / "door.json").write_text(json.dumps(rows, indent=1), encoding="utf8")
