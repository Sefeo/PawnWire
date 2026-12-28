# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Stage C: the same staged faults through PawnWire and through stock Unreal MCP.

Run once on a fresh rendered WireTest benchmark built with -WithMCP. Ends the benchmark.
Set PAWNWIRE_OUTPUT_DIR to a folder outside the repository first.
py -3 -m tests.art_compare PID

Each row records what an agent would send and read: calls, request bytes, reply text bytes and
image sizes. It also records whether that evidence holds the deciding fact.
"""
import ast
import base64
import json
import math
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import textwrap
import time
import traceback

from cli import sheet
from tests.art_bench_score import TEXT_BYTES_PER_TOKEN
from tests.art_recheck_live import CROP, Stock, TRUTH
from tests.live import check, session

ROOT = Path(__file__).resolve().parents[1]
PY = "editor_toolset.toolsets.python_scripting.PythonScriptingTools"
INPUT_SET, CAPTURE_SET = "InputToolset.InputToolset", "SceneCaptureToolset.SceneCaptureToolset"
MEDIA_SET = "MediaToolset.MediaToolset"
PARAMS = "Base Texture,Paint Tint,MetalPaintRoughness"
USED_TOOLS = [f"{INPUT_SET}.ApplyInput", f"{CAPTURE_SET}.ListWorlds", f"{CAPTURE_SET}.CaptureGameViewport",
              f"{CAPTURE_SET}.StartViewportRecording", f"{CAPTURE_SET}.StopViewportRecording",
              f"{MEDIA_SET}.SkimVideo", f"{PY}.execute_python"]
# The effect completes about 4.6 s after it is deactivated, which arming a variant does.
SETTLE_S = 5

# Stock Python. Each script is counted in full as request bytes.
WORLD = """world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()
"""
PAWN = WORLD + """pawn = unreal.GameplayStatics.get_player_character(world, 0)
"""
FX = PAWN + """fx = next(c for c in pawn.get_components_by_class(unreal.NiagaraComponent) if c.get_name() == 'CastBurst')
"""
PRESS = """call_tool('InputToolset.InputToolset.ApplyInput',
    request={'entries': [{'key': {'keyName': 'F'}, 'value': {'x': 1, 'y': 0, 'z': 0}}]})"""
SAMPLER = "import asyncio\n" + FX + """anim = pawn.mesh.get_anim_instance()
def state():
    m = anim.get_current_active_montage()
    return [[m.get_name(), round(m.get_play_length(), 2)] if m else None, fx.is_active()]
last, changes = state(), []
press = asyncio.ensure_future(""" + PRESS + """)
start = t = unreal.GameplayStatics.get_time_seconds(world)
for frame in range(2000):
    if t - start >= 1.0:
        break
    await asyncio.sleep(0)
    t = unreal.GameplayStatics.get_time_seconds(world)
    now = state()
    if now != last:
        changes.append([round(t - start, 3)] + now)
        last = now
await press
{'t_montage_fxActive': changes}
"""
OFFSET_READ = """l = fx.get_editor_property('relative_location')
{'relative_location': [l.x, l.y, l.z], 'parent': fx.get_attach_parent().get_name(),
 'socket': str(fx.get_attach_socket_name())}
"""
SCALE_READ = """s = fx.get_editor_property('relative_scale3d')
{'relative_scale': [s.x, s.y, s.z], 'active': fx.is_active()}
"""
SURFACE = PAWN + """def read():
    m = pawn.mesh.get_material(0)
    c = m.get_vector_parameter_value('Paint Tint')
    return {'material': m.get_name(),
            'Base Texture': m.get_texture_parameter_value('Base Texture').get_name(),
            'Paint Tint': [round(c.r, 3), round(c.g, 3), round(c.b, 3), round(c.a, 3)],
            'MetalPaintRoughness': round(m.get_scalar_parameter_value('MetalPaintRoughness'), 3)}
"""
SURFACE_ONE = "import asyncio\n" + SURFACE + """before = read()
await """ + PRESS + """
await asyncio.sleep(.2)
after = read()
{'before': before, 'changed_after': {k: after[k] for k in after if after[k] != before[k]}}
"""
OWNERS = WORLD + """[[a.get_name(), a.get_class().get_name(), c.get_name(), c.get_asset().get_name() if c.get_asset() else None]
 for a in unreal.GameplayStatics.get_all_actors_of_class(world, unreal.Actor)
 for c in a.get_components_by_class(unreal.NiagaraComponent)]
"""


def image_size(data):
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", data[16:24])
    at = 2
    while at < len(data):
        marker, length = data[at + 1], struct.unpack(">H", data[at + 2:at + 4])[0]
        if marker in (0xC0, 0xC1, 0xC2):
            height, width = struct.unpack(">HH", data[at + 5:at + 9])
            return width, height
        at += 2 + length
    raise ValueError("no image size")


class Attempt:
    """What one attempt sent and read."""

    def __init__(self, variant, route, method, images_dir):
        self.row = dict(variant=variant, route=route, method=method, calls=0, request_bytes=0,
                        reply_text_bytes=0, images=[], fact=None, detail={}, notes=[])
        self.images_dir = images_dir
        self.log = []

    def sent(self, text):
        self.row["calls"] += 1
        self.row["request_bytes"] += len(text.encode("utf8"))
        self.log.append(">>> " + text)

    def read(self, text):
        self.row["reply_text_bytes"] += len(text.encode("utf8"))
        self.log.append(text)

    def image(self, data, suffix, name):
        path = self.images_dir / f"{name.replace(':', '_')}-{len(self.row['images'])}.{suffix}"
        path.write_bytes(data)
        width, height = image_size(data)
        self.row["images"].append([width, height])
        self.log.append(f"[image {width}x{height} {path.name}]")

    def finish(self):
        row = self.row
        row["image_tokens"] = sum(sheet.image_tokens(w, h) for w, h in row["images"])
        row["tokens"] = round((row["request_bytes"] + row["reply_text_bytes"]) / TEXT_BYTES_PER_TOKEN
                              + row["image_tokens"])
        return row


class Metered(Stock):
    def call(self, attempt, toolset, tool, /, **arguments):
        request = dict(toolset_name=toolset, tool_name=tool, arguments=arguments)
        attempt.sent(json.dumps(request, separators=(",", ":")))
        reply = self.rpc("tools/call", name="call_tool", arguments=request)
        texts = []
        for part in reply.get("content", []):
            if part.get("type") == "image":
                attempt.image(base64.b64decode(part["data"]), part["mimeType"].split("/")[1],
                              f"{attempt.row['variant']}-{attempt.row['method']}".replace(":", "_"))
            else:
                attempt.read(part.get("text", ""))
                texts.append(part.get("text", ""))
        text = "".join(texts)
        if reply.get("isError"):
            raise RuntimeError(text[:2000])
        data = json.loads(text) if text else {}
        return data.get("returnValue")

    def script(self, attempt, code):
        value = self.call(attempt, PY, "execute_python", script={"content": code})
        return json.loads(value) if isinstance(value, str) and value.startswith(("[", "{")) else value

    def press(self, attempt):
        result = self.call(attempt, INPUT_SET, "ApplyInput",
                           request={"entries": [{"key": {"keyName": "F"}, "value": {"x": 1, "y": 0, "z": 0}}]})
        assert result["entries"][0]["handledTicks"] >= 1, result


class Compare:
    def __init__(self, pid, folder):
        self.pid, self.folder = pid, folder
        self.images = folder / "images"
        self.images.mkdir(parents=True, exist_ok=True)
        self.stock = Metered()
        self.rows, self.logs = [], []
        setup = Attempt("setup", "pawnwire", "describe", self.images)
        described = self.pawnwire("describe", pinned=False, attempt=setup)
        self.describe_bytes = setup.row["reply_text_bytes"]
        state = json.loads(described)
        assert state["status"] == "ok" and state["benchmark_remaining_s"] > 600, state
        self.world = state["world"]
        worlds = self.stock.tool(CAPTURE_SET, "ListWorlds")
        self.stock_world = next(w["world"] for w in worlds if w["worldType"] == "PIE")

    # PawnWire, through the real command line so that the printed text is what gets counted.
    def pawnwire(self, *args, pinned=True, attempt=None):
        options = ["--pid", str(self.pid), *(["--world", self.world] if pinned else []), *args]
        done = subprocess.run([sys.executable, str(ROOT / "cli/pw.py"), *options], cwd=ROOT,
                              capture_output=True, timeout=180)
        stdout, stderr = (data.decode("utf8", "replace").replace("\r\n", "\n")
                          for data in (done.stdout, done.stderr))
        text = stdout + stderr
        if attempt:
            attempt.sent(subprocess.list2cmdline([".\\pw.cmd", *options]))
            attempt.read(text)
        assert not done.returncode, (args, done.returncode, text[-1500:])
        return stdout

    def arm(self, name):
        start = time.perf_counter()
        with session(self.pid) as call:
            check(call("fixture", command=name), "ok")
        time.sleep(SETTLE_S)
        self.fixture_seconds = getattr(self, "fixture_seconds", 0) + time.perf_counter() - start

    def attempt(self, variant, route, method, body):
        attempt = Attempt(variant, route, method, self.images)
        offset = TRUTH.stat().st_size if TRUTH.exists() else 0
        def truth():
            return [json.loads(line) for line in TRUTH.read_bytes()[offset:].decode("utf8").splitlines()] if TRUTH.exists() else []
        self.fixture_seconds = 0
        start = time.perf_counter()
        try:
            fact, detail = body(self, attempt, truth)
            attempt.row.update(fact=fact, detail=detail)
        except Exception as error:    # A failed attempt is a result. Record it and go on.
            traceback.print_exc()
            attempt.row.update(fact=None, detail={"error": repr(error)[:1500]})
        attempt.row["elapsed_ms"] = round(1000 * (time.perf_counter() - start - self.fixture_seconds), 2)
        try:
            attempt.row["truth"] = [[round(r["sim_s"], 3), r["event"]] for r in truth()]
        except (ValueError, KeyError, OSError) as error:
            attempt.row.update(fact=None, detail={"error": repr(error)[:1500]})
        row = attempt.finish()
        self.rows.append(row)
        self.logs.append(f"===== {variant} {route} {method} =====\n" + "\n".join(attempt.log))
        print(variant, route, method, "fact=", row["fact"], "tokens=", row["tokens"],
              json.dumps(row["detail"])[:600], flush=True)
        return row


def truth_ms(rows, *events):
    """Milliseconds from the logged montage start to each named event."""
    at = {r["event"]: r["sim_s"] for r in rows}
    return [round((at[e] - at["montage_start"]) * 1000) for e in events]


def event_ms(text, name):
    found = re.search(rf"^\s*(-?\d+)ms {name}\b.*$", text, re.M)
    return (int(found[1]), found[0]) if found else (None, "")


# Faults

def art_plan(c, attempt, *options, steps="key F; wait .8"):
    return c.pawnwire("plan", "--art", "--delta", "off", *options, steps, attempt=attempt)


def pw_interrupted(c, attempt, truth):
    text = art_plan(c, attempt)
    start, stop, fx = (event_ms(text, name)[0] for name in
                       ("montage_start", "montage_interrupted", "activated CastBurst"))
    want_stop, want_fx = truth_ms(truth(), "montage_stop", "fx_activate")
    fact = (None not in (start, stop, fx) and abs(fx - start - want_fx) <= 34
            and abs(stop - start - want_stop) <= 34)
    return fact, {"stop_ms": None if stop is None else stop - start, "true_stop_ms": want_stop,
                  "fx_ms": None if fx is None else fx - start, "true_fx_ms": want_fx}


def stock_video(c, attempt, truth):
    s = c.stock
    recording = s.call(attempt, CAPTURE_SET, "StartViewportRecording", options={"world": c.stock_world})
    s.press(attempt)
    time.sleep(1)
    video = s.call(attempt, CAPTURE_SET, "StopViewportRecording", recordingId=recording["recordingId"])
    frames = s.call(attempt, MEDIA_SET, "SkimVideo", path=video["filesystemPath"])
    times = [float(f["label"].split("=")[1].rstrip("s")) for f in frames]
    attempt.row["notes"].append("frames only: neither the interruption nor the delay is stated, not judged")
    return None, {"frame_times_s": times, "recorded_fps": round(video["achievedFrameRate"], 1),
                  "true_stop_and_fx_ms": truth_ms(truth(), "montage_stop", "fx_activate")}


def stock_sampler(c, attempt, truth, code=SAMPLER):
    changes = c.stock.script(attempt, code)["t_montage_fxActive"]
    start = next((t for t, m, _ in changes if m), None)
    stop = next((t for t, m, _ in changes if start is not None and t > start and not m), None)
    fx = next((t for t, _, active in changes if active), None)
    want_stop, want_fx = truth_ms(truth(), "montage_stop", "fx_activate")
    ms = lambda t: None if t is None or start is None else round((t - start) * 1000)
    fact = (ms(stop) is not None and ms(fx) is not None and abs(ms(fx) - want_fx) <= 34
            and abs(ms(stop) - want_stop) <= 34)
    return fact, {"stop_ms": ms(stop), "true_stop_ms": want_stop, "fx_ms": ms(fx), "true_fx_ms": want_fx}


def pw_offset(c, attempt, truth):
    text = art_plan(c, attempt)
    found = re.search(r"offset_cm=([\d.]+)", event_ms(text, "activated CastBurst")[1])
    value = float(found[1]) if found else None
    return value is not None and abs(value - 27) <= 2, {"offset_cm": value}


def offset_result(read):
    cm = math.hypot(*read["relative_location"])
    return abs(cm - 27) <= 2 and read["socket"] == "hand_r", {"offset_cm": round(cm, 2), "socket": read["socket"]}


def stock_offset(c, attempt, truth):
    c.stock.press(attempt)
    time.sleep(.8)
    return offset_result(c.stock.script(attempt, FX + OFFSET_READ))


OFFSET_ONE = "import asyncio\n" + FX + "await " + PRESS + "\nawait asyncio.sleep(.5)\n" + OFFSET_READ


def stock_offset_one(c, attempt, truth, code=OFFSET_ONE):
    return offset_result(c.stock.script(attempt, code))


def scale_2(text):
    return re.search(r"scale=2(\.0)?\b", event_ms(text, "activated CastBurst")[1])


def sheet_plan(c, attempt):
    """One cast with the timeline and a cropped shot, then open the sheet."""
    text = art_plan(c, attempt, "--open", "--sheet", "2x2", "--crop", CROP, steps="key F; wait .2; shot")
    printed = re.search(r'sheet=("(?:[^"\\]|\\.)*"|\S+)', text)[1]    # Quoted and escaped when printed.
    path = Path(json.loads(printed) if printed.startswith('"') else printed)
    attempt.sent(json.dumps({"file_path": str(path)}))    # Opening the sheet is one more call.
    attempt.image(path.read_bytes(), "png", f"{attempt.row['variant']}-{attempt.row['method']}")
    return text


# The art guide's route.
def pw_obscure_one(c, attempt, truth):
    scaled = scale_2(sheet_plan(c, attempt))
    return None if scaled else False, {"scale_2_reported": bool(scaled), "inspect_image": True}


# The plan's original route: time one cast, then take the shot on a second.
def pw_obscure_two(c, attempt, truth):
    scaled = scale_2(art_plan(c, attempt))
    c.arm("art_bench:visual_obscure")
    sheet_plan(c, attempt)
    return None if scaled else False, {"scale_2_reported": bool(scaled), "inspect_image": True}


def stock_obscure(size, code=FX + SCALE_READ):
    def body(c, attempt, truth):
        c.stock.press(attempt)
        time.sleep(.2)    # The effect activates a frame or more after the press.
        read = c.stock.script(attempt, code)
        c.stock.call(attempt, CAPTURE_SET, "CaptureGameViewport", world=c.stock_world, maxResolution=size)
        fact = all(abs(v - 2) <= .01 for v in read["relative_scale"]) and len(attempt.row["images"]) == 1
        return None if fact else False, {"scale": read["relative_scale"], "inspect_image": True}
    return body


def surface_fact(variant, before, after):
    changed = sorted(k for k in after if after[k] != before[k])
    if variant == "unrelated_field_only":
        fact = not changed
    else:
        fact = changed == ["Base Texture"] and after["Base Texture"] == "T_Manny_01_D"
    return fact, {"changed": changed, "before_texture": before["Base Texture"], "after_texture": after["Base Texture"]}


def pw_surface(variant):
    def body(c, attempt, truth):
        text = c.pawnwire("plan", "--surface", "player", "--params", PARAMS, "--delta", "off",
                          "key F; wait .2", attempt=attempt)
        line = next(line for line in text.splitlines() if line.startswith("{") and '"before"' in line)
        surface = json.loads(line)
        # "changed" holds only the new values of what differs from "before".
        old = surface["before"]["parameters"]["Base Texture"]["texture"].rsplit(".", 1)[-1]
        changed = surface["changed"]
        new = changed.get("Base Texture", {}).get("texture", "").rsplit(".", 1)[-1]
        fact = not surface["material_changed"] and (
            not changed if variant == "unrelated_field_only"
            else sorted(changed) == ["Base Texture"] and new == "T_Manny_01_D" and old != new)
        return fact, {"changed": sorted(changed), "before_texture": old, "after_texture": new or old}
    return body


def stock_surface(variant):
    def body(c, attempt, truth):
        before = c.stock.script(attempt, SURFACE + "read()\n")
        c.stock.press(attempt)
        time.sleep(.2)
        return surface_fact(variant, before, c.stock.script(attempt, SURFACE + "read()\n"))
    return body


def stock_surface_one(variant, code=SURFACE_ONE):
    def body(c, attempt, truth):
        result = c.stock.script(attempt, code)
        before = result["before"]
        return surface_fact(variant, before, {**before, **result["changed_after"]})
    return body


def pw_owners(c, attempt, truth):
    text = c.pawnwire("find", "--fx", "CastBurst", attempt=attempt)
    owners = re.findall(r"owner=(\S+)", text)
    return (len(owners) == 2 and any("TestAnchor" in o for o in owners)
            and any("Character" in o for o in owners)), {"owners": owners}


def stock_owners(c, attempt, truth, code=OWNERS):
    rows = c.stock.script(attempt, code)
    owners = rows if code != OWNERS else [r[1] for r in rows if r[2] == "CastBurst"]
    return (len(owners) == 2 and any("TestAnchor" in o for o in owners)
            and any("Character" in o for o in owners)), {"owners": owners}


# Fixed costs, paid once however many questions follow.

def fixed_costs(c):
    size = lambda path: len((ROOT / path).read_bytes())
    listed = c.stock.rpc("tools/list")

    def top(name, **arguments):
        reply = c.stock.rpc("tools/call", name=name, arguments=arguments)
        text = "".join(p.get("text", "") for p in reply["content"])
        if reply.get("isError"):
            raise RuntimeError(text[:500])
        for tool in arguments.get("tool_names", []):
            if tool.split(".")[-1] not in text:
                raise RuntimeError(f"Missing stock tool: {tool}")
        return text

    read_me = c.stock.rpc("tools/call", name="call_tool",
                          arguments=dict(toolset_name=PY, tool_name="read_me", arguments={}))
    parts = {
        "pawnwire": {"SKILL.md": size("skills/pawnwire/SKILL.md"), "art.md": size("skills/pawnwire/references/art.md"),
                     "describe_reply": c.describe_bytes},
        "stock": {"server_tool_list": len(json.dumps(listed, separators=(",", ":")).encode()),
                  "list_toolsets": len(top("list_toolsets").encode()),
                  "describe_tools_used": len(top("describe_tools", tool_names=USED_TOOLS).encode()),
                  "python_read_me": len("".join(p.get("text", "") for p in read_me["content"]).encode())},
    }
    return {route: {"bytes": rows, "tokens": round(sum(rows.values()) / TEXT_BYTES_PER_TOKEN)}
            for route, rows in parts.items()}


def verdict(pawnwire, stock):
    """The plan's table. pawnwire is one row, stock is every stock row for the same fault."""
    working = [r for r in stock if r["fact"] is True]
    if pawnwire["fact"] is None or not stock:
        return {"verdict": "inconclusive"}
    if not pawnwire["fact"]:
        return {"verdict": "defect", "pawnwire_tokens": pawnwire["tokens"]}
    if not working:
        if not all(r["fact"] is False and r.get("reason") for r in stock):
            return {"verdict": "inconclusive"}
        return {"verdict": "pass_more_capable", "pawnwire_tokens": pawnwire["tokens"]}
    best = min(working, key=lambda r: r["tokens"])
    ours, theirs = pawnwire["tokens"], best["tokens"]
    name = "pass_cheaper" if ours <= .7 * theirs else "loss" if theirs <= .7 * ours else "tie"
    return {"verdict": name, "pawnwire_tokens": ours, "stock_tokens": theirs,
            "stock_method": best["method"], "saving_percent": round(100 * (1 - ours / theirs), 1)}


def helper_source():
    """Save the same stock scripts as reusable functions, including their final expressions."""
    source = "import unreal\n"
    for name, code in (("sample", SAMPLER), ("offset", OFFSET_ONE), ("scale", FX + SCALE_READ),
                       ("surface", SURFACE_ONE), ("owners", OWNERS)):
        if name == "owners":
            code = WORLD + """[a.get_name() for a in unreal.GameplayStatics.get_all_actors_of_class(world, unreal.Actor)
 if any(c.get_name() == 'CastBurst' for c in a.get_components_by_class(unreal.NiagaraComponent))]
"""
        last = ast.parse(code).body[-1]
        assert isinstance(last, ast.Expr)
        lines = code.splitlines(keepends=True)
        lines[last.lineno - 1] = "return " + lines[last.lineno - 1]
        source += f"\nasync def {name}(call_tool):\n" + textwrap.indent("".join(lines), "    ")
    return source


def run(pid, folder):
    c = Compare(pid, folder)
    faults = []
    assert int(c.stock.python("import os\nos.getpid()")) == pid, "wrong editor"
    fixed = fixed_costs(c)
    helper = folder / "cast_reads.py"
    helper.write_text(helper_source(), encoding="utf8", newline="\n")
    setup = Attempt("setup", "stock", "import", c.images)
    c.stock.script(setup, f"import sys\nsys.path.insert(0, {str(folder)!r})\nimport cast_reads\nsys.path.pop(0)\n'ok'")
    c.logs.append("\n".join(setup.log))

    def saved(name):
        return f"import cast_reads as h\nawait h.{name}(call_tool)"

    def fault(name, fixture, pawnwire, stock):
        rows = []
        ours = pawnwire if isinstance(pawnwire, list) else [("plan", pawnwire, 1)]
        for route, methods in (("pawnwire", ours), ("stock", stock)):
            for method, body, attempts in methods:
                for number in range(1, max(2, attempts) + 1):
                    c.arm(fixture)
                    if name == "ownership":
                        c.arm("art_bench_owner")
                    row = c.attempt(name, route, f"{method}:{number}", body)
                    rows.append(row)
                    (folder / "attempts.json").write_text(json.dumps(c.rows, indent=1), encoding="utf8")
                    (folder / "replies.txt").write_text("\n\n".join(c.logs), encoding="utf8")
                    if number >= 2 and row["fact"]:
                        break
        faults.append((name, rows))

    # Verify input and capture on the normal fixture before the first measured fault.
    c.arm("art_bench:normal")
    c.pawnwire("plan", "--delta", "off", "key F; wait 1")
    c.arm("art_bench:normal")
    probe = Attempt("preflight", "stock", "capture", c.images)
    c.stock.press(probe)
    c.stock.call(probe, CAPTURE_SET, "CaptureGameViewport", world=c.stock_world, maxResolution=512)
    assert probe.row["images"]

    fault("interrupted", "art_bench:interrupted", pw_interrupted,
          [("video", stock_video, 1), ("python_sampler", stock_sampler, 3),
           ("saved", lambda *args: stock_sampler(*args, saved("sample")), 3)])
    fault("wrong_socket", "art_bench:wrong_socket", pw_offset,
          [("press_then_read", stock_offset, 1), ("one_script", stock_offset_one, 1),
           ("saved", lambda *args: stock_offset_one(*args, saved("offset")), 1)])
    fault("visual_obscure", "art_bench:visual_obscure",
          [("one_command", pw_obscure_one, 1), ("two_commands", pw_obscure_two, 1)],
          [("read_and_capture_768", stock_obscure(768), 1), ("read_and_capture_512", stock_obscure(512), 1),
           ("saved_512", stock_obscure(512, saved("scale")), 1)])
    for variant in ("texture_swap", "unrelated_field_only"):
        fault(variant, "surface_bench:" + variant, pw_surface(variant),
              [("two_reads", stock_surface(variant), 1), ("one_script", stock_surface_one(variant), 1),
               ("saved", stock_surface_one(variant, saved("surface")), 1)])
    with session(pid) as call:
        check(call("fixture", command="surface_bench_reset"), "ok")
    fault("ownership", "art_bench:normal", pw_owners, [("python_list", stock_owners, 1),
          ("saved", lambda *args: stock_owners(*args, saved("owners")), 1)])

    results = {
        "crop": CROP, "text_bytes_per_token": TEXT_BYTES_PER_TOKEN,
        "verdicts": {f"{name}:{number}": verdict(
            next(r for r in rows if r["route"] == "pawnwire" and r["method"].endswith(f":{number}")),
            [r for r in rows if r["route"] == "stock" and r["method"].endswith(f":{number}")])
            for name, rows in faults for number in (1, 2)},
        "visual_grid": {f"{p['method']} vs {s['method']}": verdict(p, [s])
                        for p in c.rows if p["variant"] == "visual_obscure" and p["route"] == "pawnwire"
                        for s in c.rows if s["variant"] == "visual_obscure" and s["route"] == "stock"},
        "fixed": fixed, "helper_bytes": helper.stat().st_size, "helper_import": setup.finish(),
        "rows": c.rows,
    }
    (folder / "art-compare.json").write_text(json.dumps(results, indent=1), encoding="utf8")
    (folder / "replies.txt").write_text("\n\n".join(c.logs), encoding="utf8")
    with session(pid) as call:
        check(call("finish_benchmark", expected_world=c.world), "ok")
    print(json.dumps(results["verdicts"], indent=1))
    print(json.dumps(results["visual_grid"], indent=1))
    print(json.dumps(results["fixed"]))


def verify(pid):
    """Warm host follow-up. Keep the question fixed and test smaller stock images."""
    folder = Path(os.environ["PAWNWIRE_OUTPUT_DIR"]).resolve() / "resolution"
    c = Compare(pid, folder)
    assert int(c.stock.python("import os\nos.getpid()")) == pid
    source = helper_source()
    (folder / "cast_reads.py").write_text(source, encoding="utf8", newline="\n")
    setup = Attempt("setup", "stock", "import", c.images)
    c.stock.script(setup, f"import sys\nsys.path.insert(0,{str(folder)!r})\nimport cast_reads\nsys.path.pop(0)\n'ok'")
    c.logs.append("\n".join(setup.log))
    for number in (1, 2):
        for method, body in (("one_command", pw_obscure_one), ("two_commands", pw_obscure_two)):
            c.arm("art_bench:visual_obscure")
            c.attempt("visual_obscure", "pawnwire", f"{method}:{number}", body)
        for size in (512, 384, 256, 128):
            c.arm("art_bench:visual_obscure")
            c.attempt("visual_obscure", "stock", f"saved_{size}:{number}",
                      stock_obscure(size, "import cast_reads as h\nawait h.scale(call_tool)"))
        (folder / "replies.txt").write_text("\n\n".join(c.logs), encoding="utf8")
        (folder / "resolution.json").write_text(json.dumps(dict(rows=c.rows, helper_bytes=len(source.encode()),
            helper_import=setup.finish()), indent=1), encoding="utf8")


if __name__ == "__main__":
    out = Path(os.environ["PAWNWIRE_OUTPUT_DIR"]).resolve()
    assert ROOT not in out.parents, "keep receipts out of the repository"
    run(int(sys.argv[1]), out)
