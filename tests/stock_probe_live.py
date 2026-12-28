# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Stage F decision probes: the same questions through PawnWire and through stock Unreal MCP.

These are decision probes, not benchmarks. Do not quote a number from them in Benchmarks.md or the README.
Run in the shared test editor on the Third Person level, which gives each run a fresh Play session:
py -3 -m tests.warm stock_probe_live
Receipts go to PAWNWIRE_OUTPUT_DIR, or Documents/Codex/PWB4-evidence/stage-F.

The stock route gets the engine's own toolsets and one helper script that it keeps and reuses,
tests/fixtures/stock_helper.py. Text is counted as bytes / 3.5, images by their size.
"""
import ast
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import traceback

from tests import live
from tests.art_bench_score import TEXT_BYTES_PER_TOKEN
from tests.art_compare import Attempt, Compare, ROOT

HELPER = ROOT / "tests/fixtures/stock_helper.py"
EVIDENCE = Path.home() / "Documents/Codex/PWB4-evidence/stage-F"
IMPORT = "import stock_helper as h\n"


class Probe(Compare):
    def __init__(self, pid, folder):
        super().__init__(pid, folder)
        owner = int(self.stock.python("import os\nos.getpid()"))
        assert owner == pid, ("the MCP server belongs to another editor", owner, pid)
        project = Path(self.fixture("adapter_docs", op="adapter_docs")["project_file"]).parent
        kept = project / "Saved/StockHelper"
        kept.mkdir(parents=True, exist_ok=True)
        shutil.copy(HELPER, kept)
        self.stock.python(f"import sys\nif {str(kept)!r} not in sys.path:\n    sys.path.append({str(kept)!r})\n"
                          "import importlib\nimport stock_helper\nimportlib.reload(stock_helper)\n'ok'")

    def fixture(self, name, op="fixture"):
        with live.session(self.pid) as call:
            return call(op, command=name) if op == "fixture" else call(op)

    def truth(self, name):
        return self.fixture(name)["status"]

    # PawnWire through its command line, so that what is printed is what gets counted.
    def pw(self, attempt, *args):
        options = ["--pid", str(self.pid), "--world", self.world, *args]
        done = subprocess.run([sys.executable, str(ROOT / "cli/pw.py"), *options], cwd=ROOT,
                              capture_output=True, timeout=180)
        text = (done.stdout + done.stderr).decode("utf8", "replace").replace("\r\n", "\n")
        attempt.sent(subprocess.list2cmdline([".\\pw.cmd", *options]))
        attempt.read(text)
        return text

    def script(self, attempt, code):
        return self.stock.script(attempt, IMPORT + code)

    def open(self, attempt, path):
        """An agent opens a saved picture with one more call."""
        attempt.sent(json.dumps({"file_path": str(path)}))
        attempt.image(Path(path).read_bytes(), "png", f"{attempt.row['variant']}-{attempt.row['route']}")

    def quiet(self, steps):
        """Setup between attempts. Not counted."""
        subprocess.run([sys.executable, str(ROOT / "cli/pw.py"), "--pid", str(self.pid), "--world", self.world,
                        "plan", "--delta", "off", "--no-save", steps], cwd=ROOT, capture_output=True, timeout=180,
                       check=True)


# State reads

def pw_enemy(c, a):
    text = c.pw(a, "inspect", "near", "--match", "HP", "--class", "Enemy")
    value = re.search(r" BP_CombatEnemy[^\n]*?:Current HP=(\d+)", text)
    return value is not None and value[1] == "3", {"health": value and value[1]}


def stock_enemy(c, a):
    rows = c.script(a, "await h.search(call_tool, 'HP', cls='Enemy')")
    value = next((v.get("current HP") for _, v in rows if "current HP" in v), None)
    return value == 3, {"health": value}


AMMO = {("Weapon", 12), ("Weapon", 48), ("SupplyCrate", 24), ("WeaponRack", 5), ("Magazine", 7),
        ("Magazine", 90)}


def pw_ammo(c, a):
    text = c.pw(a, "inspect", "near", "--match", "ammo")
    values = [int(v) for v in re.findall(r"[Aa]mmo\w*=(\d+)", text)]
    wanted = sorted(v for _, v in AMMO)
    head = text.split("\n", 1)[0]
    return sorted(values) == wanted, {"values": sorted(values), "wanted": wanted, "truncated": "truncated" in head}


def stock_ammo(c, a):
    rows = c.script(a, "await h.search(call_tool, 'ammo')")
    values = sorted(v for _, found in rows for v in found.values() if isinstance(v, int))
    wanted = sorted(v for _, v in AMMO)
    return values == wanted, {"values": values, "wanted": wanted}


def pw_score(c, a):
    text = c.pw(a, "state", "ps:Score")
    return "ps:Score = 1250" in text, {"reply": text.strip()[:80]}


def stock_score(c, a):
    value = c.script(a, "h.player_state().get_editor_property('score')")
    return float(value) == 1250, {"score": value}


# Waits

def pw_wait(key, path, expected):
    def body(c, a):
        text = c.pw(a, "plan", f"key {key}; expect {path}=true within=2", "--delta", "off")
        status = re.search(r"status=(\w+)", text)
        met = re.search(r"met_sim_s[=:]\s*([\d.]+)", text)
        ok = bool(status) and status[1] == ("completed" if expected else "condition_failed")
        return ok, {"status": status and status[1], "met_sim_s": met and float(met[1])}
    return body


def stock_wait(key, name, prop, expected):
    def body(c, a):
        result = c.script(a, f"await h.watch(call_tool, '{key}', '{name}', '{prop}')")
        return (result["became_true_s"] is not None) == expected and not result["before"], result
    return body


# Errors. Each route has a failing action of its own, so that its first press is really the first.

PW_FAIL, STOCK_FAIL = ("I", "save slot could not be written"), ("N", "inventory could not be loaded")


def pw_errors(key, message=None, seen=None):
    def body(c, a):
        text = c.pw(a, "plan", f"key {key}; wait .3", "--delta", "off")
        if message is None:
            return "status=completed" in text and "PawnWire expected" not in text, {"errors": "none reported"}
        said = message in text
        before = "seen_before" in text
        return said and before == seen, {"message_reported": said, "seen_before": before}
    return body


def stock_errors(key, message=None, seen=None):
    def body(c, a):
        rows = c.script(a, f"await h.during(call_tool, '{key}')")
        if message is None:
            return rows == [], {"errors": rows}
        found = [r for r in rows if message in r["error"]]
        return (len(found) == 1 and found[0]["logged_before"] == seen,
                {"message_reported": bool(found), "seen_before": bool(found) and found[0]["logged_before"]})
    return body


# Pictures. Whether each shows what was asked is judged by eye afterwards, from the saved images.

def shot_path(text):
    printed = re.search(r'(?:sheet=|path=|"path":)("(?:[^"\\]|\\.)*"|[^\n"]+?\.png)', text)
    value = printed[1]
    return json.loads(value) if value.startswith('"') else value


def pw_screen(c, a):
    text = c.pw(a, "shot", "--width", "640")
    c.open(a, shot_path(text))
    return None, {}


def stock_screen(c, a):
    c.stock.call(a, "SceneCaptureToolset.SceneCaptureToolset", "CaptureGameViewport",
                 world=c.stock_world, maxResolution=640)
    return None, {}


def pw_effect(c, a):
    text = c.pw(a, "plan", "key F; await fx CastBurst --timeout 2; wait .05; shot --width 640", "--delta", "off")
    c.open(a, shot_path(text))
    return None, {}


def stock_effect(c, a):
    result = c.script(a, "await h.shot_on_effect(call_tool, 'F', 'CastBurst')")
    c.open(a, result["path"])
    return None, {"active_after_s": result["active_after_s"]}


def pw_moments(c, a):
    steps = "key F; " + "; wait .2; ".join(["shot --width 320"] * 4)
    text = c.pw(a, "plan", steps, "--sheet", "2x2", "--delta", "off")
    c.open(a, shot_path(text))
    return None, {}


def pw_moments_apart(c, a):
    steps = "key F; " + "; wait .2; ".join(["shot --width 320"] * 4)
    text = c.pw(a, "plan", steps, "--delta", "off")
    paths = re.findall(r"path=(\S+\.png)", text)
    for path in paths:
        c.open(a, path)
    return None, {"pictures": len(paths)}


def stock_moments(c, a):
    result = c.script(a, "await h.shots(call_tool, 'F')")
    for _, path in result:
        c.open(a, path)
    return None, {"at_s": [at for at, _ in result]}


# Menus

def pressed(c):
    return [e for e in c.truth("menu_log").split(",") if e]


LISTED = ["Item 1", "Item 20", "Item 30", "Twin", "IconButton", "Common Play", "Start Game"]


def pressable_right(can):
    """Whether the buttons an answer calls pressable now are the right ones. Listing them all is judged apart."""
    return {"Item 1", "Twin", "IconButton", "Common Play", "Start Game"} <= can and not can & {
        "Disabled", "Covered", "Item 20", "Item 30"}


def pw_buttons(c, a):
    text = c.pw(a, "ui")
    rows = {m[1] or m[2]: m[0] for m in
            re.findall(r'(id=\S+ kind=button (?:label=("[^"]*"|\S+))?[^\n]*?name=(\S+)[^\n]*)', text)
            for m in [(m[0], m[1].strip('"'), m[2])]}
    # Off-screen buttons of a scroll box share one line, each by the text that clicks it.
    for line in re.findall(r"^offscreen scroll=.*? n=\d+: (.*)$", text, re.M):
        for quoted, bare in re.findall(r'("(?:[^"\\]|\\.)*")|([^,\s][^,]*)', line):
            rows[json.loads(quoted) if quoted else bare] = " offscreen"
    missing = [w for w in LISTED if w not in rows]
    ok = (not missing and "disabled" in rows.get("Disabled", "") and "covered" in rows.get("Covered", ""))
    can = {name for name, row in rows.items() if not re.search(r" (offscreen|disabled|covered)\b", row)}
    return ok, {"missing": missing, "pressable_right": pressable_right(can), "buttons": len(rows),
                "events": pressed(c)}


def stock_buttons(c, a):
    rows = c.script(a, "await h.menu(call_tool)")
    state = {label: why for label, why in rows}
    missing = [w for w in LISTED if w not in state]
    ok = (not missing and "disabled" in state.get("Disabled", "") and "belongs to SBorder" in state.get("Covered", ""))
    return ok, {"missing": missing, "pressable_right": pressable_right({n for n, why in state.items() if why == "ok"}),
                "buttons": len(rows), "events": pressed(c)}


def pw_covered(c, a):
    text = c.pw(a, "ui", "click", "Covered")
    events = pressed(c)
    return "blocked_widget" in text and not events, {"reply": text.strip()[:80], "events": events}


def stock_covered(c, a):
    result = c.script(a, "await h.click(call_tool, 'Covered')")
    events = pressed(c)
    return result.get("result") == "Refused" and not events, {"reason": result.get("errorMessage"), "events": events}


def pw_twentieth(c, a):
    tries = []
    for _ in range(8):
        text = c.pw(a, "ui", "click", "Item 20")
        tries.append(text.split()[0] if text.split() else "")
        if "scrolled_out" not in text:
            break
        c.pw(a, "ui", "scroll", "Levels", "5")
    time.sleep(.3)
    events = pressed(c)
    return events == ["item:20"], {"tries": tries, "events": events}


def stock_twentieth(c, a):
    result = c.script(a, "await h.click(call_tool, 'Item 20')")
    time.sleep(.3)
    events = pressed(c)
    return events == ["item:20"], {"result": result.get("result"), "events": events}


# The questions, their rows and the state each route starts from.

def doors(c):
    c.truth("compare_reset")


# The cast's effect stays on for some seconds after G switches it off.
RESTED = """import asyncio, stock_helper as h
fx = next(x for x in h.player().get_components_by_class(unreal.FXSystemComponent) if x.get_name() == 'CastBurst')
start = h.now()
while fx.is_active() and h.now() - start < 15:
    await asyncio.sleep(0)
'on' if fx.is_active() else 'off'"""


def rest(c):
    c.quiet("key G; wait 1")
    assert c.stock.python("import unreal\n" + RESTED) == "off", "the last cast is still on screen"


def menu(c):
    assert c.truth("menu_main") == "ok"
    time.sleep(1.5)


def nothing(c):
    pass


QUESTIONS = [
    ("state", "enemy_health", "What is the enemy's health?", nothing, pw_enemy, stock_enemy),
    ("state", "ammo", "List every ammo value on the player and within 10 m.", nothing, pw_ammo, stock_ammo),
    ("state", "score", "What is the player's score?", nothing, pw_score, stock_score),
    ("waits", "door", "Did StateDoor open within 2 s of the key K?", doors,
     pw_wait("K", "actor(StateDoor):bOpen", True), stock_wait("K", "StateDoor", "bOpen", True)),
    ("waits", "three_frames", "Did StateFlash's bFlash turn true after the key O?", doors,
     pw_wait("O", "actor(StateFlash):bFlash", True), stock_wait("O", "StateFlash", "bFlash", True)),
    ("waits", "never", "Did StateLocked open within 2 s of the key K?", doors,
     pw_wait("K", "actor(StateLocked):bOpen", False), stock_wait("K", "StateLocked", "bOpen", False)),
    ("errors", "what_failed", "What failed during this action?", nothing,
     pw_errors(*PW_FAIL, seen=False), stock_errors(*STOCK_FAIL, seen=False)),
    ("errors", "is_it_new", "The same action again: is its error new?", nothing,
     pw_errors(*PW_FAIL, seen=True), stock_errors(*STOCK_FAIL, seen=True)),
    ("errors", "clean", "Is this other action clean?", nothing, pw_errors("E"), stock_errors("E")),
    ("pictures", "screen_now", "What does the screen look like now?", rest, pw_screen, stock_screen),
    ("pictures", "effect_start", "Show the moment the cast's effect starts.", rest, pw_effect, stock_effect),
    ("pictures", "four_moments", "Show four moments of one cast, 0.2 s apart.", rest, pw_moments, stock_moments),
    # The same question without PawnWire's contact sheet. Stock's pictures are the ones above.
    ("pictures", "four_apart", "Four moments again, as separate pictures.", rest, pw_moments_apart),
    # Last, because the menu removes the player's pawn.
    ("ui", "which_buttons", "Which buttons can I press?", menu, pw_buttons, stock_buttons),
    ("ui", "behind_overlay", "Click the button behind the overlay.", menu, pw_covered, stock_covered),
    ("ui", "twentieth", "Click the 20th entry of the list.", menu, pw_twentieth, stock_twentieth),
]


def setup_costs(c):
    """What each route reads once before its first question. Reported apart from the questions."""
    size = lambda path: len((ROOT / path).read_bytes())
    listed = c.stock.rpc("tools/list")

    def top(name, **arguments):
        reply = c.stock.rpc("tools/call", name=name, arguments=arguments)
        return "".join(p.get("text", "") for p in reply["content"])

    used = ["editor_toolset.toolsets.python_scripting.PythonScriptingTools.execute_python",
            "InputToolset.InputToolset.ApplyInput", "EditorToolset.ObjectToolset.ListProperties",
            "EditorToolset.ObjectToolset.GetProperties", "Engine.LogSubsystem.GetLogEntries",
            "WidgetFinder.WidgetFinderSubsystem.Query", "WidgetExecutor.WidgetExecutorSubsystem.Click",
            "WidgetExecutor.WidgetExecutorSubsystem.HitTest",
            "SceneCaptureToolset.SceneCaptureToolset.CaptureGameViewport"]
    read_me = c.stock.rpc("tools/call", name="call_tool", arguments=dict(
        toolset_name="editor_toolset.toolsets.python_scripting.PythonScriptingTools", tool_name="read_me",
        arguments={}))
    parts = {
        "pawnwire": {"SKILL.md": size("skills/pawnwire/SKILL.md"),
                     "playtest.md": size("skills/pawnwire/references/playtest.md"),
                     "menus.md": size("skills/pawnwire/references/menus.md"),
                     "state.md": size("skills/pawnwire/references/state.md"),
                     "describe_reply": c.describe_bytes},
        "stock": {"server_tool_list": len(json.dumps(listed, separators=(",", ":")).encode()),
                  "list_toolsets": len(top("list_toolsets").encode()),
                  "describe_tools_used": len(top("describe_tools", tool_names=used).encode()),
                  "python_read_me": len("".join(p.get("text", "") for p in read_me["content"]).encode())},
    }
    return {route: {"bytes": rows, "tokens": round(sum(rows.values()) / TEXT_BYTES_PER_TOKEN)}
            for route, rows in parts.items()}


# The helper functions that each row's scripts name. The "now" picture needs none.
USES = {"state": ["search", "player_state"], "waits": ["watch"], "errors": ["during"],
        "pictures": ["shot_on_effect", "shots"], "ui": ["menu", "click"]}


def helper_parts():
    """Bytes of the helper that each row needs: its functions, what those call, and the shared header."""
    source = HELPER.read_text(encoding="utf8")
    functions = {n.name: n for n in ast.parse(source).body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    size = {name: len(ast.get_source_segment(source, node).encode()) for name, node in functions.items()}
    header = len(source.encode()) - sum(size.values())
    parts = {}
    for row, names in USES.items():
        needed, pending = set(), list(names)
        while pending:
            name = pending.pop()
            if name in functions and name not in needed:
                needed.add(name)
                pending += [n.id for n in ast.walk(functions[name]) if isinstance(n, ast.Name)]
        parts[row] = header + sum(size[name] for name in needed)
    return parts


def verify(pid, folder=None, only=()):
    folder = Path(folder or os.getenv("PAWNWIRE_OUTPUT_DIR") or EVIDENCE).resolve()
    assert ROOT not in folder.parents, "keep receipts out of the repository"
    folder.mkdir(parents=True, exist_ok=True)
    os.environ["PAWNWIRE_OUTPUT_DIR"] = str(folder / "pawnwire")
    c = Probe(pid, folder)
    for name in ("compare_setup", "art_cast", "art_bench:normal"):
        assert c.truth(name) == "ok", name
    c.quiet("key F; wait 1.5")    # The first cast after binding is discarded.
    time.sleep(2)
    results = []
    try:
        for row, question, asked, reset, *routes in QUESTIONS:
            if only and question not in only:
                continue
            for route, body in zip(("pawnwire", "stock"), routes):
                reset(c)
                attempt = Attempt(question, route, route, c.images)
                try:
                    ok, detail = body(c, attempt)
                except Exception as error:    # A failed attempt is a result. Record it and go on.
                    traceback.print_exc()
                    ok, detail = False, {"error": repr(error)[:600]}
                attempt.row.update(row=row, question=question, asked=asked, correct=ok, detail=detail)
                done = attempt.finish()
                results.append(done)
                c.logs.append(f"===== {row} / {question} / {route} =====\n" + "\n".join(attempt.log))
                print(question, route, "correct=", ok, "calls=", done["calls"], "tokens=", done["tokens"],
                      json.dumps(detail)[:300], flush=True)
        report = {"helper_bytes": len(HELPER.read_bytes()),
                  "helper_tokens": round(len(HELPER.read_bytes()) / TEXT_BYTES_PER_TOKEN),
                  "helper_bytes_by_row": helper_parts(), "setup": setup_costs(c), "rows": results}
        (folder / "probe.json").write_text(json.dumps(report, indent=1), encoding="utf8")
        (folder / "replies.txt").write_text("\n\n".join(c.logs), encoding="utf8")
    finally:
        with live.session(pid) as call:
            call("finish_benchmark", expected_world=call("describe")["world"])


if __name__ == "__main__":
    verify(int(sys.argv[1]), only=sys.argv[2:])
