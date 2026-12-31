# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""PawnWire CLI. Python 3.10+, Windows only for live sessions."""
import sys
# Dispatch before importing transport, discovery or live workflows.
if __name__ == "__main__" and next((arg for arg in sys.argv[1:] if arg not in
                                    ("--json", "--text", "--profile")), None) == "clip":
    if __package__:
        from .clips import main as clip_main
    else:
        from clips import main as clip_main
    raise SystemExit(clip_main(sys.argv[1:]))

import time
_STARTED = time.perf_counter()
try:
    import argparse
    from contextvars import ContextVar
    from functools import lru_cache
    if __package__:
        from . import evidence, receipts, clips, experiments, motion, scenarios, maintenance, posecompare, play, installer, sheet as sheets
    else:
        import evidence, receipts, clips, experiments, motion, scenarios, maintenance, posecompare, play, installer, sheet as sheets
    import contextlib
    import ctypes
    from ctypes import wintypes
    import json
    import math
    import os
    from pathlib import Path
    import re
    import shlex
    import shutil
    import struct
    import uuid
    import tempfile
    import textwrap
except MemoryError:
    # Avoid allocating another interpreter or importing the JSON formatter on this path.
    if __name__ != "__main__":
        raise
    print('{"error":"memory_exhausted","stage":"import","delivery":"not_sent"}', file=sys.stderr)
    raise SystemExit(3) from None


LIMIT = 65536
# Raise it together with Protocol in WireVersions.h, which says what every version number covers.
PROTOCOL = 1
_METRICS = ContextVar("metrics", default=None)
_IMPORT_MS = (time.perf_counter() - _STARTED) * 1000


class WireError(Exception):
    """`details` are more fields for the printed answer."""

    def __init__(self, message, **details):
        super().__init__(message)
        self.details = details


def plugin_root():
    """The plugin this copy of the CLI belongs to. An install puts the CLI in the plugin's own folder."""
    root = Path(__file__).resolve().parents[1]
    return root.parent if (root.parent / "PawnWire.uplugin").is_file() else root / "PawnWire"


def read_object(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def read_field(path, key):
    value = read_object(path).get(key)
    return value if isinstance(value, str) else None


def is_own_plugin(folder):
    """Whether this folder, as a session names it, is the plugin that this copy of the CLI belongs to."""
    return isinstance(folder, str) and os.path.normcase(Path(folder).resolve()) == os.path.normcase(plugin_root().resolve())


def cli_version():
    return read_field(plugin_root() / "PawnWire.uplugin", "VersionName") or "unknown"


def recorder_only():
    return read_field(plugin_root() / "profile.json", "profile") == "Recorder"


def not_loadable():
    """The answer when this copy of the CLI belongs to an install that Unreal cannot load, else None."""
    plugin = plugin_root()
    state = read_field(plugin / "install.json", "state")
    if state is None:
        return None     # A checkout, or a plugin copied by hand: nothing says what should be there.
    if state == "writing":
        return WireError("install_incomplete: an install of PawnWire in this project stopped halfway, so Unreal cannot "
                         "use it.", fix="Run the install again, from the release wheel or a checkout: pw install "
                         "--project FOLDER. It clears the halfway install first.")
    project = next((p for p in plugin.parents if next(p.glob("*.uproject"), None)), None)
    if not (plugin / "Binaries/Win64/UnrealEditor.modules").is_file():
        missing = "the plugin is not built (no Binaries/Win64/UnrealEditor.modules in Plugins/PawnWire)"
    elif not (missing := project and left_out(project)):
        if project and built_after_unreal_started(project):
            return WireError("restart_needed: Unreal built this project while it started, so it runs without PawnWire.",
                             fix="Close Unreal and open the project again.")
        return None
    return WireError(f"plugin_not_built: PawnWire is installed here, but {missing}.",
                     fix=f"Close Unreal and build it again, from the project's folder: {clips.own_command()} update")


def built_after_unreal_started(project):
    """Whether Unreal's last start wrote the build receipt itself, too late to load the plugin, as its log shows."""
    try:
        log = project / "Saved/Logs" / f"{next(project.glob('*.uproject')).stem}.log"
        text = log.read_text(encoding="utf-8-sig", errors="replace")
        started = time.mktime(time.strptime(text.partition("\n")[0].strip(), "Log file open, %m/%d/%y %H:%M:%S"))
        built = max((path.stat().st_mtime for path in project.glob("Binaries/Win64/*.target")), default=0)
        return "PawnWire: installed=" not in text and started <= built <= log.stat().st_mtime
    except (OSError, ValueError):
        return False


def left_out(project):
    """Why Unreal leaves the plugin out of this project without a word, else None. As FPluginManager decides it: an
    optional entry loads only when BuildPlugins in the project's Development editor receipt lists the plugin, or is
    empty. Without such a receipt Unreal reads the engine's own, which lists no project's plugin."""
    entries = read_object(next(project.glob("*.uproject"))).get("Plugins")
    if not any(isinstance(entry, dict) and str(entry.get("Name")).lower() == "pawnwire" and entry.get("Optional") is True
               for entry in (entries if isinstance(entries, list) else [])):
        return None
    editor = [receipt for receipt in map(read_object, project.glob("Binaries/Win64/*.target"))
              if receipt.get("TargetType") == "Editor"]
    built = [receipt.get("BuildPlugins") or [] for receipt in editor if receipt.get("Configuration") == "Development"]
    if any(not names or "pawnwire" in (str(name).lower() for name in names) for names in built):
        return None
    if built:
        return "the project's editor build receipt does not list it, so Unreal skips it without saying so"
    if (project / "Source").is_dir():
        if editor:
            return None     # Another configuration's editor, such as DebugGame, reads its own receipt.
        return ("the project has no editor build receipt (Binaries/Win64/*.target), so the next start of Unreal builds "
                "the project and leaves PawnWire out")
    return "the project has no editor build receipt (Binaries/Win64/*.target), so Unreal skips it without saying so"


def no_session(others=()):
    """Why there is nothing to connect to. others are PIDs of sessions that belong to other projects."""
    if refused := not_loadable():
        return refused
    if recorder_only():
        return WireError("recorder_only: this project has only PawnWire's Recorder, so Unreal has no live access to turn "
                         "on. Saved clips work without it: clip list, clip show ID.",
                         fix="For live commands, run from the release wheel or a checkout: pw update --project FOLDER --modules both")
    if others:
        return WireError("no_session: live access is off for this project. Ask for Tools > PawnWire > Live access > "
                         "Play and control, with Allow screenshots. Another project has PID "
                         f"{', '.join(map(str, sorted(others)))}: add --pid only to drive that one.")
    return WireError("no_session: live access is off. Ask the user to set Tools > PawnWire > Live access to Play and "
                     "control and tick Allow screenshots. Or, with their yes, start Unreal with -PawnWire "
                     "-PawnWireDrive -PawnWireScreenshots (-PawnWire alone only reads).")


def check_protocol(entry):
    """Refuse a plugin that speaks another protocol, before anything is sent to it."""
    theirs = entry.get("protocol")
    if theirs == PROTOCOL and type(theirs) is int:
        return
    folder = Path(entry["plugin"]) if isinstance(entry.get("plugin"), str) else None
    own = folder / "CLI/pw.cmd" if folder else None
    if type(theirs) is not int:
        said = "sends no protocol number, so it is older"
        fix = ("Update the PawnWire plugin in that project, or use the CLI that came with it: "
               "a project with PawnWire installed has it in Plugins/PawnWire/CLI.")
    else:
        said = f"has protocol {theirs}"
        fix = "Update the older of the two: the CLI and the plugin must come from the same PawnWire version."
    if own and own.is_file():
        fix = f"Use that project's own CLI: & {clips.quoted(own)}"
    if is_own_plugin(entry.get("plugin")):
        fix = ("This CLI is that project's own, so Unreal still runs the plugin from before the last update. "
               "Close Unreal, build the project if it has PawnWire's source, and start it again.")
    raise WireError(f"version_mismatch: this CLI has protocol {PROTOCOL}, but PawnWire in Unreal (PID {entry['pid']}) {said}. "
                    "Nothing was sent.", cli=dict(version=cli_version(), protocol=PROTOCOL),
                    plugin=dict(version=entry.get("version", "unknown"), protocol=theirs), fix=fix)


def frame(value):
    data = json.dumps(value, allow_nan=False, separators=(",", ":")).encode()
    if not 0 < len(data) <= LIMIT:
        raise WireError("request_too_large")
    return struct.pack("<I", len(data)) + data


def receive(read):
    def exact(n):
        out = bytearray()
        while len(out) < n:
            part = read(n - len(out))
            if not part:
                raise WireError("disconnected")
            out.extend(part)
        return bytes(out)

    size, = struct.unpack("<I", exact(4))
    if not 0 < size <= LIMIT:
        raise WireError("invalid_response_size")
    result = json.loads(exact(size))
    if not isinstance(result, dict) or "status" not in result:
        raise WireError("bad_response")
    return result


def select(root, pid):
    sessions = []
    for path in root.glob("*.json"):
        try:
            item = json.loads(path.read_bytes())
            if not isinstance(item, dict) or type(item.get("pid")) is not int:
                continue
            if str(item["pid"]) != path.stem or (pid is not None and item["pid"] != pid):
                continue
            if not all(re.fullmatch("[0-9a-fA-F]{32}", str(item[k])) for k in ("ticket", "id")):
                continue
            name = r"\\.\pipe\PawnWire-" + item["id"]
            # Busy pipes are live too. Never silently fall back to a different editor.
            if not ctypes.windll.kernel32.WaitNamedPipeW(name, 1) and ctypes.GetLastError() == 2:
                continue
            sessions.append((item["pid"], name, item["ticket"], item))
        except (ValueError, KeyError, TypeError, OSError):
            continue
    others = []
    # An installed CLI drives its own project's game only, unless a PID names another one.
    if pid is None and ((plugin_root() / "install.json").is_file() or recorder_only()):
        others = [x[0] for x in sessions if not is_own_plugin(x[3].get("plugin"))]
        sessions = [x for x in sessions if x[0] not in others]
    if not sessions:
        raise no_session(others)
    if len(sessions) > 1:
        raise WireError("select --pid from " + ", ".join(str(x[0]) for x in sessions))
    *session, entry = sessions[0]
    check_protocol(entry)
    return tuple(session)


def pipe_state(name):
    if ctypes.windll.kernel32.WaitNamedPipeW(name, 1):
        return "available"
    return {2: "missing", 5: "denied", 121: "busy", 231: "busy"}.get(ctypes.GetLastError(), "unknown")


def local_health(pid):
    """No connection, game thread, or session ticket required."""
    info = dict(pid=pid, manifest=False, pipe="unknown", process_alive=None)
    if os.name != "nt" or not pid:
        return info
    root = Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Sessions"
    try:
        info["session_disk_free_bytes"] = shutil.disk_usage(root.anchor).free
    except OSError:
        pass
    try:
        entry = json.loads((root / f"{pid}.json").read_bytes())
        token = entry["id"]
        if entry["pid"] == pid and re.fullmatch("[0-9a-fA-F]{32}", token):
            info.update({k: entry[k] for k in ("protocol", "version") if k in entry})
            info.update(manifest=True, pipe=pipe_state(r"\\.\pipe\PawnWire-" + token))
            ticks = int((root / (token + ".health")).read_text())
            age = max(0, time.time_ns() // 1000000 - (ticks // 10000 - 62135596800000))
            info.update(heartbeat_age_ms=age, heartbeat="stale" if age > 3000 else "recent")
    except (OSError, KeyError, TypeError, ValueError):
        pass
    k = ctypes.windll.kernel32

    class Memory(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("load", wintypes.DWORD)] + [
            (field, ctypes.c_ulonglong) for field in
            ("physical", "available", "commit_limit", "commit_free", "virtual", "unused", "extended")]
    mem = Memory()
    mem.size = ctypes.sizeof(mem)
    if k.GlobalMemoryStatusEx(ctypes.byref(mem)):
        info.update(available_physical_bytes=mem.available, available_commit_bytes=mem.commit_free)
    k.OpenProcess.restype = wintypes.HANDLE
    handle = wintypes.HANDLE(k.OpenProcess(0x1000, False, pid))
    if not handle:
        if ctypes.GetLastError() == 87:
            info["process_alive"] = False
        return info
    try:
        code = wintypes.DWORD()
        if k.GetExitCodeProcess(handle, ctypes.byref(code)):
            info["process_alive"] = code.value == 259
        times = (ctypes.c_ulonglong * 4)()
        if k.GetProcessTimes(handle, *(ctypes.byref(times, i*8) for i in range(4))):
            info["process_created_ms"] = times[0] // 10000 - 11644473600000

        class Counters(ctypes.Structure):
            _fields_ = [("size", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
                (key, ctypes.c_size_t) for key in ("peak", "working", "peak_paged", "paged", "peak_nonpaged",
                                                  "nonpaged", "page", "max_page", "private")]
        counters = Counters()
        counters.size = ctypes.sizeof(counters)
        if k.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.size):
            info.update(working_set_bytes=counters.working, peak_working_set_bytes=counters.peak,
                        private_bytes=counters.private)
    finally:
        k.CloseHandle(handle)
    return info


def connect(name):
    deadline = time.monotonic() + 3
    while True:
        try:
            return open(name, "r+b", buffering=0)
        except OSError as exc:
            state = pipe_state(name)
            if state == "denied" or (state != "busy" and isinstance(exc, PermissionError)):
                raise WireError("pipe_denied") from None
            if time.monotonic() >= deadline:
                reason = {"busy": "pipe_busy", "missing": "pipe_missing"}.get(state, "pipe_open_failed")
                raise WireError(reason) from None
            time.sleep(.05)


def blocking_reply(pipe, handle, timeout):
    # A synchronous Windows pipe read on the foreground thread can mask Ctrl+C.
    # Only the reader touches the pipe until completion or cancellation.
    import threading
    done = threading.Event()
    result = []
    size = 0

    def read(n):
        nonlocal size
        data = pipe.read(n)
        size += len(data)
        return data

    def worker():
        try:
            result.append(receive(read))
        except Exception as exc:
            result.append(exc)
        finally:
            done.set()

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    try:
        # Bound the delay before Python handles console interrupts on Windows.
        end = time.monotonic() + timeout
        while not done.wait(.1):
            if time.monotonic() >= end:
                raise WireError("response_timeout")
    finally:
        while not done.is_set():
            ctypes.windll.kernel32.CancelIoEx(handle, None)
            done.wait(.01)
    if isinstance(result[0], Exception):
        raise result[0]
    return result[0], size


def request(pipe, ticket, op, **kwargs):
    import msvcrt
    metrics = _METRICS.get()
    if metrics is not None:
        started = time.perf_counter()
    data = frame(dict(ticket=ticket, protocol=PROTOCOL, op=op, **kwargs))
    if pipe.write(data) != len(data):
        raise WireError("short_write")
    handle = wintypes.HANDLE(msvcrt.get_osfhandle(pipe.fileno()))
    end = time.monotonic() + (15 if op == "shot" else 4)
    received = 0

    def read(n):
        nonlocal received
        available = wintypes.DWORD()
        while time.monotonic() < end:
            if not ctypes.windll.kernel32.PeekNamedPipe(
                handle, None, 0, None, ctypes.byref(available), None
            ):
                raise WireError("disconnected")
            if available.value:
                part = pipe.read(min(n, available.value))
                received += len(part)
                return part
            time.sleep(.005)
        raise WireError("response_timeout")

    try:
        if op == "collect" and kwargs.get("block"):
            result, received = blocking_reply(pipe, handle, 125)
            return result
        return receive(read)
    finally:
        if metrics is not None:
            if op == "collect" and not kwargs.get("block") and "row" not in kwargs:
                metrics["polls"] = metrics.get("polls", 0) + 1
            if op == "submit" and kwargs.get("test") == "batch":
                metrics["batches"] = metrics.get("batches", 0) + 1
            row = metrics["ops"].setdefault(op, dict(count=0, sent=0, received=0, ms=0))
            row["count"] += 1
            row["sent"] += len(data)
            row["received"] += received
            row["ms"] += (time.perf_counter() - started) * 1000


READ_FIELDS = ("pos", "velocity", "grounded", "falling", "speed", "x", "y", "z", "vx", "vy", "vz", "camera", "events")


def read_fields(args):
    """Refuse an unknown field of read by its name, before anything is sent."""
    if args.actor in ("hud", "ui") or (args.actor or "").startswith("@") or not args.fields:
        return
    unknown = [name for name in args.fields.split(",") if name not in READ_FIELDS]
    if unknown:
        raise WireError(f"unknown_field: {unknown[0][:32]!r}. read takes {','.join(READ_FIELDS)}. "
                        "camera gives eye and look, and state pawn:NAME reads a property")


WAIT_LIMIT = "wait takes 0.01 to 4 seconds. Chain waits for longer, or wait for a result with expect or adapter wait"
MODIFIERS = dict(shift="LeftShift", ctrl="LeftControl", control="LeftControl", alt="LeftAlt",
                 **{name.lower(): name for name in ("LeftShift", "RightShift", "LeftControl", "RightControl",
                                                    "LeftAlt", "RightAlt")})
DIGITS = dict(zip("0123456789", "Zero One Two Three Four Five Six Seven Eight Nine".split()))


def key_chord(text):
    """(key, modifiers) of Shift+Three or Ctrl+Alt+C. A digit stands for the key that Unreal names by a word."""
    *held, key = text.split("+")
    names = [MODIFIERS.get(name.lower()) for name in held]
    if None in names or len(set(names)) != len(names) or (held and (not key or key.lower() in MODIFIERS)):
        raise ValueError("a key combination is modifiers, then one other key, as Shift+Three or Ctrl+C. "
                         "Modifiers are Shift, Ctrl and Alt")
    return DIGITS.get(key, key), names


def condition(expr):
    match = re.fullmatch(
        r"(?:p1\.)?(grounded|falling|speed|[xyz]|v[xyz])\s*(=|!=|>=|<=|>|<)\s*"
        r"(true|false|-?(?:\d+(?:\.\d*)?|\.\d+))", expr.strip()
    )
    if not match:
        state = scenarios.path_condition(expr)
        if state:
            return dict(state=state)
        raise WireError("expected a condition such as grounded=false, speed<5 or t12:bOpen=true")
    key, op, value = match.groups()
    if key in ("grounded", "falling"):
        if op not in ("=", "!=") or value not in ("true", "false"):
            raise WireError("boolean condition requires = or != and true or false")
        number = int(value == "true")
    else:
        number = float(value)
    return dict(field=key, cmp=op, threshold=number)


def need_state_host(state):
    """Path conditions need a host that reads paths. Multiplayer Play never advertises one."""
    if not state.get("capabilities", {}).get("state"):
        raise WireError("single_player_only: state paths are not read in multiplayer PIE"
                        if state.get("multiplayer_pie") else "updated state host required")


def no_actions(state):
    """The answer for a command that presses an Enhanced Input action, when the player has none."""
    if state.get("actions") == []:
        return dict(status="no_input_actions", reason="This player has no Enhanced Input action mapped, and do, jump "
                    "and traverse press actions. Press the game's keys with key KEY --ticks N, or move the mouse with mouse X Y.")
    return None


def look_actions(actions):
    """The project's own actions that turn the camera: two-axis ones bound to a mouse or right stick, or named so."""
    return [a["name"] for a in actions if a.get("type") == "axis2d" and (
        re.search("look|camera|aim", a["name"], re.I)
        or any(k.startswith(("Mouse2D", "MouseX", "MouseY", "Gamepad_Right")) for k in a.get("keys", [])))]


def submit(call, run_id, target, **options):
    timeout = options.get("timeout", 5)
    if not .05 <= timeout <= 30:
        raise WireError("timeout must be between 0.05 and 30 seconds")
    try:
        result = call("submit", target=target, id=run_id, **options)
        deadline = time.monotonic() + timeout + 2
        while result["status"] == "running":
            if time.monotonic() >= deadline:
                raise WireError("wait_timeout")
            time.sleep(.05)
            result = call("collect", id=run_id)
        return result
    except KeyboardInterrupt:
        return call("control", id=run_id, command="cancel")


def ui_action(call, args):
    """Menus answer while the game is paused, so these do not go through a test run."""
    action = "click" if args.cmd == "click" else args.ui_action
    fields = dict(action=action)
    if action == "key":
        fields["key"] = args.key
    else:
        fields["widget"] = args.button if args.cmd == "click" else args.widget
    if action == "click" and getattr(args, "at", None) is not None:
        if not 0 <= args.at <= 1:
            raise WireError("--at must be between 0 and 1")
        fields["at"] = args.at
    elif action == "type":
        if len(args.text) > 128 or not all(c.isprintable() for c in args.text):
            raise WireError("text must be up to 128 printable characters")
        fields.update(text=args.text, commit=args.commit)
    elif action == "scroll":
        if not 0 < abs(args.amount) <= 50:
            raise WireError("scroll amount must be -50 to 50 and not 0")
        fields["amount"] = args.amount
    if getattr(args, "target", None):
        fields["target"] = args.target
    result = call("ui", **fields)
    if result.get("status") == "unknown_op":
        raise WireError("updated host required for UI actions")
    return result


def ui_line(row):
    """One widget: what it is, what it says, where it is and only what is unusual about it."""
    shown = {k: row[k] for k in ("id", "kind", "label", "name", "checked", "value", "empty", "scroll", "x", "y")
             if k in row}
    flags = [k for k in ("password", "focused", "covered", "offscreen", "not_painted") if row.get(k)]
    if not row.get("enabled", True):
        flags.insert(0, "disabled")
    return " ".join([clips.fields(shown), *flags])


def ui_lines(rows):
    """The listing's lines. The off-screen buttons of one scroll box share a line, by the text that clicks each."""
    said = [{str(row[key]).casefold() for key in ("label", "name") if key in row} for row in rows]
    lines, boxes = [], {}
    for row, own in zip(rows, said):
        text = row.get("label") or row.get("name")
        # ui click must reach it by this text alone. A text that reads as an id would be taken for one.
        if (row.get("kind") == "button" and row.get("enabled", True) and row.get("offscreen") and row.get("scroll")
                and text and not any(row.get(flag) for flag in ("password", "focused", "covered", "not_painted"))
                and not re.fullmatch(r"u\d+", text)
                and sum(text.casefold() in other for other in said) == 1):
            if row["scroll"] not in boxes:
                boxes[row["scroll"]] = (len(lines), [])
                lines.append("")
            boxes[row["scroll"]][1].append(clips.text_value(text))
        else:
            lines.append(ui_line(row))
    for box, (at, texts) in boxes.items():
        lines[at] = f"offscreen scroll={clips.text_value(box)} n={len(texts)}: {', '.join(texts)}"
    return lines


def inspect_near(call, args):
    """One search of the player's pawn and the actors around it for values with a matching name."""
    options = {"match": args.match}
    if args.cm is not None:
        options["cm"] = args.cm
    if args.kind is not None:
        options["class"] = args.kind
    if args.all:
        options["all"] = True
    result = call("read", query="inspect", subject="near", **options)
    if result.get("status") == "unknown_subject":      # An older host reads "near" as a subject.
        raise WireError("inspect near requires updated host")
    return result


def jump(call, run_id, target=None):
    if not target:
        state = call("describe")
        if state["status"] != "ok":
            return state
        if missing := no_actions(state):
            return missing
        target = state["target"]
    return submit(call, run_id, target, test="jump")


def apply_duration(args, options, state):
    if args.hold_s is not None:
        if args.cmd != "key" and not state.get("capabilities", {}).get("timed_input"):
            raise WireError("updated timed_input host required for --seconds")
        options["hold_s"] = args.hold_s


PAD_AXES = {"Gamepad_" + side + axis for side in ("Left", "Right") for axis in ("X", "Y", "TriggerAxis")}
INPUT_BUTTONS = {"W", "A", "S", "D", "E", "Q", "R", "F", "SpaceBar", "LeftShift"} | {
    "Gamepad_" + suffix for suffix in (
        "LeftShoulder", "RightShoulder", "LeftThumbstick", "RightThumbstick",
        "FaceButton_Bottom", "FaceButton_Top", "FaceButton_Left", "FaceButton_Right",
        "DPad_Up", "DPad_Down", "DPad_Left", "DPad_Right")}
INPUT_TIMING = ("inputs uses --ticks 1..300. In --ticks 36 --axis 'Gamepad_RightX=-0.6@6+20' "
                "the offset is 6, the duration is 20 ticks (6 through 25), and release is at 26. "
                "Simulation ticks have no fixed seconds conversion.")


def input_schedule(args):
    if not .05 <= args.timeout <= 30:
        raise ValueError("timeout must be between 0.05 and 30 seconds")
    if not 1 <= args.ticks <= 300:
        raise ValueError(INPUT_TIMING)
    controls = []
    if not 1 <= len(args.button) + len(args.axis) <= 16:
        raise ValueError("inputs requires 1..16 --button or --axis intervals")
    for axis, specs in ((False, args.button), (True, args.axis)):
        for spec in specs:
            pair, timed, span = spec.partition("@")
            key, equals, raw = pair.partition("=")
            if key not in (PAD_AXES if axis else INPUT_BUTTONS):
                raise ValueError(f"unsupported control {key[:64]!r}. Triggers use --axis Gamepad_LeftTriggerAxis "
                                 "or Gamepad_RightTriggerAxis in [0,1]. Digital triggers are unsupported.")
            start, ticks = 0, args.ticks
            if timed:
                if not re.fullmatch(r"[0-9]{1,3}\+[0-9]{1,3}", span):
                    raise ValueError(INPUT_TIMING)
                start, ticks = map(int, span.split("+"))
            if not ticks or start + ticks > args.ticks:
                raise ValueError(INPUT_TIMING)
            if any(c["key"] == key and start < c["start"] + c["ticks"] and c["start"] < start + ticks
                   for c in controls):
                raise ValueError(f"overlapping inputs for {key}")
            item = dict(key=key, start=start, ticks=ticks)
            if axis:
                if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", raw):
                    raise ValueError(f"use --axis {key}=VALUE with a finite decimal")
                value = float(raw)
                if not (0 if key.endswith("TriggerAxis") else -1) <= value <= 1:
                    raise ValueError(f"{key} expects [-1,1] for sticks or [0,1] for triggers")
                item["value"] = value
            elif equals:
                raise ValueError(f"use --button {key} without a value")
            controls.append(item)
    return controls


def stroke_values(path, ticks=None, total=False):
    coords = []
    for segment in path.split("/"):
        try:
            x, y, samples = segment.split(",")
            x, y, samples = float(x), float(y), int(samples)
        except ValueError:
            raise WireError(f"invalid_stroke: segment {segment[:40]!r} is not dx,dy,ticks, two numbers and a "
                            "whole number. Separate segments with /") from None
        if not 1 <= samples <= 300 or len(coords) + 2*samples > 600:
            raise WireError("stroke_limit")
        if total:    # The segment's whole distance, shared by its ticks.
            x, y = x / samples, y / samples
        if not all(math.isfinite(v) and abs(v) <= 200 for v in (x, y)):
            raise WireError(f"invalid_stroke: segment {segment[:40]!r} moves more than 200 in one tick. " +
                            ("Give it more ticks" if total else "Give dx and dy per tick, or --total for the whole distance"))
        coords.extend([x, y] * samples)
    if not any(abs(v) > 1e-4 for v in coords):
        raise WireError("invalid_stroke: the path does not move. To hold a button while overlays press keys or turn "
                        "the wheel, give a tiny movement, as 0.02,0,32")
    count = len(coords) // 2
    if ticks is not None and ticks != count:
        # Integrate the piecewise constant path over each new tick interval.
        scaled = []
        for i in range(ticks):
            start, end = i * count, (i + 1) * count
            delta = [0., 0.]
            for j in range(start // ticks, (end - 1) // ticks + 1):
                weight = (min(end, (j+1)*ticks) - max(start, j*ticks)) / ticks
                for axis in range(2):
                    delta[axis] += weight * coords[2*j + axis]
            if max(map(abs, delta)) > 200:
                raise WireError("invalid resampled stroke, increase --ticks")
            scaled.extend(delta)
        return scaled
    return coords


def watch_id(value):
    if not value.strip():
        raise argparse.ArgumentTypeError("expected a watch handle")
    return value


def shape_check(expr):
    result = re.fullmatch(r"(\w+)(<=|>=|<|>)(-?[0-9]+(?:[.][0-9]+)?)", expr)
    if not result or result[1] not in (*experiments.MEASURES, "yaw", "pitch", "distance", "shift") or not math.isfinite(float(result[3])):
        raise WireError("expected e.g. width>100")
    return result.groups()


def adapter_reference(catalog):
    lines = ["# Project capabilities", ""]
    for row in sorted(catalog.get("adapters", []), key=lambda r: r["name"]):
        parts = [f"- **{row['name']}** v{row['version']} ({row['kind']})"]
        for key in ("args", "fields", "mapping"):
            if row.get(key):
                parts.append(f"{key} {row[key]}")
        if row.get("subject"):
            parts.append("live subject")
        parts.append(row["meaning"])
        lines.append(" | ".join(" ".join(str(part).split()) for part in parts))
    return "\n".join(lines) + "\n"


class Typed(dict):
    """Values as JSON reads them. text holds what was typed for each one that the reading changed: 42, 1e5, true."""
    def __init__(self):
        super().__init__()
        self.text = {}


def adapter_step(step):
    fields = Typed()
    for item in step.fields:
        name, sep, value = item.partition("=")
        if not name or not sep or name in fields:
            raise WireError("use unique name=value fields")
        try:
            v = json.loads(value)
        except ValueError:
            v = value
        if v is None:
            v = value    # No field can hold null, so it is a name.
        if type(v) not in (str, bool, float, int) or (type(v) in (float, int) and not -1e308 < v < 1e308):
            raise WireError("expected finite number, boolean or string")
        fields[name] = v
        if type(v) is not str:
            fields.text[name] = value
    return dict(mode=step.mode, name=step.name, args=fields)


# How the plugin refuses a value of the wrong type. A read of one machine in multiplayer says probe_unavailable.
WRONG_TYPE = ("invalid_probe", "invalid_wait", "invalid_predicate", "probe_unavailable")


def as_declared(call, steps):
    """The refused steps with the typed text where the adapter declares a string, or None if that changes nothing.

    An id such as 42 is a string for the game. Only the adapter's declaration tells it from a number.
    """
    if not any(getattr(step.get(key), "text", None) for step in steps for key in ("args", "expect")):
        return None
    rows = {row.get("name"): row for row in call("adapters").get("adapters", [])}
    again, changed = [], False
    for step in steps:
        step = dict(step)
        row = rows.get(step.get("name"), {}) if "mode" in step else {}    # A setup step names a fixture.
        for key, declared in (("args", "fields" if step.get("mode") == "wait" else "args"), ("expect", "fields")):
            strings = (row.get(declared) or "").split(",")
            text = {name: typed for name, typed in getattr(step.get(key), "text", {}).items() if f"{name}:string" in strings}
            if text:
                step[key] = {**step[key], **text}
                changed = True
        again.append(step)
    return again if changed else None


def read_adapter(call, args):
    step = adapter_step(args)
    peer = {"peer": args.peer} if args.peer else {}
    result = call("adapter", **step, **peer)
    if result.get("status") in WRONG_TYPE and (again := as_declared(call, [step])):
        result = call("adapter", **again[0], **peer)
    return result


def engine_plan(call, args, commands, state):
    managed = getattr(args, "managed_world", None)
    # Reuse action resolution and argument validation without dispatching input.
    steps = []

    def compile_call(op, **kw):
        if op == "describe":
            return state
        if op not in ("submit", "read"):
            raise WireError("unsupported_engine_step")
        kw.pop("target", None)
        kw.pop("id", None)
        kw.pop("expected_world", None)
        return dict(status="compiled", **kw)

    for step in commands:
        cmd = step.cmd
        if hasattr(step, "scenario"):
            caps = state.get("capabilities", {})
            lab_step = cmd == "setup" and step.scenario["operation"] in ("hold", "resume", "set", "invoke")
            if lab_step and "lab" not in caps:
                raise WireError("lab_unavailable", fix=scenarios.LAB_UPDATE)
            if not caps.get("scenario"):
                if "state" in step.scenario or "paths" in step.scenario:
                    need_state_host(state)
                raise WireError("scenario host required")
            data = dict(step.scenario)
            if cmd == "setup":
                if managed and data["operation"] == "prepare":
                    pass  # Separate Lab registry revision is already in args.
                elif lab_step:
                    if not caps.get("lab"):
                        raise WireError("lab_disabled", fix=scenarios.LAB_ENABLE)
                    if not caps.get(data["operation"]):
                        if data["operation"] in ("set", "invoke"):
                            raise WireError(f"updated setup {data['operation']} host required")
                        raise WireError("updated hold and resume host required")
                elif not state["capabilities"].get("setup"):
                    raise WireError("setup_disabled", fix=scenarios.SETUP_ADVICE)
                else:
                    data["revision"] = state["fixtures"]["revision"]
        elif cmd == "adapter":
            data = adapter_step(step)
        elif cmd == "motion":
            data = step.payload
        elif cmd == "shot":
            data = capture_options(step)
        elif cmd == "wait":
            data = dict(seconds=step.seconds)
            if args.probe and args.settle == "auto" and args.max_settle > step.seconds:
                data["settle"] = args.max_settle
        elif cmd == "await":
            if step.kind == "mesh":
                cmd = "track"
                data = dict(query="track", filter=step.selector, await_s=step.timeout)
            elif step.kind == "stable":
                cmd = "stable"
                data = dict(seconds=step.quiet, timeout=step.timeout)
            else:
                cmd = "await_event"
                data = dict(kind=step.kind, timeout=step.timeout)
                if step.selector:
                    data["name"] = step.selector
        elif cmd in ("else", "end"):
            data = {}
        elif cmd == "observe":
            if not state.get("capabilities", {}).get("observe"):
                raise WireError("observation plans require updated host")
            data = dict(step.sample)
            if evidence.exploratory(data) and not state["capabilities"].get("properties"):
                raise WireError("actor exploration requires updated host")
            if "report" in data and data["report"] not in state.get("reports", []):
                raise WireError("unknown actor report")
            if step.mark:
                data["mark"] = step.mark
            if step.compare:
                data["compare"] = step.compare
        elif cmd == "if" and step.check == ["changed"]:
            data = dict(changed=True)
        elif cmd in ("shape", "if"):
            checks = []
            for expr in step.check:
                field, cmp, n = shape_check(expr)
                checks.append(dict(field=field, cmp=cmp, threshold=float(n), expr=expr))
            data = dict(query="shape", checks=checks)
            if cmd == "shape" and step.watch:
                data["mesh"] = step.watch
            if cmd == "if":
                steps.append(dict(cmd=cmd, checks=checks))
                continue
            if getattr(args, "workflow", "") in ("experiment", "explore") and step.compare:
                if step.mark:
                    data["trial_role"] = "edit"
                elif not any(s["cmd"] in ("key", "stroke", "mouse", "do") for s in steps):
                    data["trial_role"] = "ambient"
                else:
                    data["trial_role"] = "recovery"
            if step.mark:
                data["mark"] = step.mark
            if step.compare:
                data["compare"] = step.compare
            if step.fine:
                data["fine"] = True
            if step.silhouette:
                data["silhouette"] = True
        elif cmd == "click":
            # The plan step presses in the world tick. On its own, click runs where a paused menu can take it.
            data = dict(test="click", button=step.button)
        else:
            data = execute(compile_call, step)
            if data["status"] != "compiled":
                return data
            del data["status"]
        if args.probe and cmd == "key" and args.hold and not step.key.startswith("MouseScroll"):
            data["hold_s"] = args.hold
        if "state" in data or "paths" in data:
            need_state_host(state)
        if cmd == "adapter" and data.get("mode") == "wait":
            limit = getattr(step, "timeout", None)
            if limit is None and getattr(args, "join_shots", False):    # A case waits as long as it says.
                limit = 10
            if limit is not None:
                data["timeout"] = limit
        if getattr(step, "optional", False):
            data["optional"] = True
        steps.append(dict(cmd=cmd, **data))

    submission = dict(test="batch", target=state["target"], id=uuid.uuid4().hex,
                      steps=steps, timeout=args.timeout)
    if any(step.cmd == "adapter" or (step.cmd == "if" and hasattr(step,"scenario")) or (step.cmd == "do" and step.action.startswith("@")) for step in commands):
        if "adapter_revision" not in state:
            raise WireError("host has no adapters")
        submission["adapter_revision"] = state["adapter_revision"]
    if managed:
        submission.update(expected_world=managed, adapter_revision=state["adapter_revision"])
    submission["delta"] = args.delta
    if getattr(args, "allow_errors", None):
        submission["allow_errors"] = args.allow_errors   # Only a case sets these.
    if getattr(args, "surface", None):
        submission.update(surface=args.surface, slot=args.slot or 0)
        if args.params is not None:
            submission["parameters"] = [name.strip() for name in args.params.split(",")]
    if getattr(args, "pose", None):
        submission["pose"] = [n.strip() for n in args.pose.split(",")]
        if getattr(args, "pose_space", None):
            submission["pose_space"] = args.pose_space
        if getattr(args, "attachment", None):
            submission["attachment"] = args.attachment.strip()
    if getattr(args, "art", False):
        submission["art"] = True
        if getattr(args, "art_owner", None):
            submission["art_owner"] = args.art_owner
        if getattr(args, "art_fx", None):
            submission["art_fx"] = args.art_fx
    if args.probe or getattr(args, "guarded", False):
        submission["probe"] = True
    if args.watch:
        submission["watch"] = args.watch
    if args.profile:
        submission["sent_s"] = time.perf_counter()
    if getattr(args, "preflight", False):
        if not state.get("drive"):
            raise WireError("drive permission required")
        if args.state:
            read = call("read", query="state", paths=args.state)
            if (read["status"]!="ok" or len(read.get("values", []))!=len(args.state)
                    or any("value" not in v for v in read["values"])):
                return dict(status="baseline_unavailable", evidence=read)
        raw = any(s["cmd"] in ("key","inputs","mouse","stroke") for s in steps)
        return dict(status="ok", input_sent=False, bindings="partial" if raw else "checked",
                    unresolved=["raw input route and key"] if raw else [], runtime="unverified")
    args.batch_id = submission["id"]
    if managed:
        return managed_receipt(call, submission)
    result = call("submit", **submission)
    if result["status"] in WRONG_TYPE and not {"rows", "row_count"} & result.keys():
        # The plugin checks every step before it runs the first. So nothing has run, and no input can be sent twice.
        if again := as_declared(call, steps):
            args.batch_id = uuid.uuid4().hex
            submission.update(id=args.batch_id, steps=again)
            result = call("submit", **submission)
    if result["status"] == "running":
        # Closing this foreground pipe on interrupt cancels the entire batch.
        result = call("collect", id=submission["id"], block=True)
    result = expand_receipt(call, result)
    scenarios.samples(call, result)
    label = None
    previous = []
    for row, step in zip(result.get("rows", []), commands):
        if row.get("skipped"):
            continue
        if getattr(args, "hud_diff", False) and "labels" in row:
            previous = experiments.hud_delta(row, previous)
            row["probe_key"] = label or "baseline"
        if step.cmd == "shape" and step.mark:
            row["mark"] = step.mark
        if step.cmd == "shape" and "asymmetry" not in row and isinstance(row.get("symmetry"), (int, float)):
            # Accept older hosts for selection even when no --require filter runs.
            row["asymmetry"] = 1 - row["symmetry"]
        if step.cmd == "key":
            label = getattr(step, "chord", step.key)
        if args.probe and step.cmd in ("key", "wait", "shot"):
            row["probe_key"] = label
        if step.cmd == "shot":
            row["label"] = step.label or label or f"step {row['step']}"
    return result


def managed_receipt(call, submission):
    run_id, world = submission["id"], submission["expected_world"]

    def pinned(op, **kw):
        return call(op, expected_world=world, **kw)

    try:
        result = call("submit", **submission)
        if result.get("id", run_id) != run_id or result.get("world", world) != world:
            raise WireError("wrong_receipt")
        if result["status"] == "running":
            result = pinned("collect", id=run_id, block=True)
            if result.get("id", run_id) != run_id or result.get("world", world) != world:
                raise WireError("wrong_receipt")
        if not isinstance(result["status"], str) or ("rows" in result and "row_count" in result):
            raise WireError("invalid_receipt")
        if "rows" not in result and "row_count" not in result and result["status"] != "completed":
            result.update(id=run_id, world=world, rows=[], retry_safe=False)
            result.setdefault("fix", "Check the same run ID and starting state before repeating.")
            return result
        if result.get("id") != run_id or result.get("world") != world:
            raise WireError("wrong_receipt")
        result = expand_receipt(pinned, result)
        rows = result.get("rows")
        if not isinstance(rows, list) or len(rows) > 48 or not all(isinstance(row, dict) for row in rows):
            raise WireError("invalid_receipt")
        return result
    except (WireError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        if str(exc) == "request_too_large":
            return dict(status="request_too_large", delivery="not_sent", rows=[])
        reason = "session_changed" if str(exc).startswith("session_changed:") else "receipt_unavailable"
        return dict(status=reason, id=run_id, world=world, rows=[], retry_safe=False,
                    fix="Collect the same ID before repeating. Verify cleanup in a fresh Play.")


def expand_receipt(call, result):
    if "row_count" in result:
        count = result.pop("row_count")
        if type(count) is not int or not 0 <= count <= 48:
            raise WireError("invalid_row_count")
        rows = []
        for index in range(count):
            row = call("collect", id=result["id"], row=index)
            if row.get("step") != index + 1:
                raise WireError("receipt_row_unavailable")
            rows.append(row)
        result["rows"] = rows
    return result


def run_plan(call, args):
    result = profiled(call, args, _run_plan)
    evidence.receipt(result)
    return result


def profiled(call, args, fn):
    if not args.profile:
        return fn(call, args)
    started = time.perf_counter()
    metrics = dict(import_ms=_IMPORT_MS, ops={})
    token = _METRICS.set(metrics)
    try:
        result = fn(call, args)
        metrics["wall_ms"] = (time.perf_counter() - started) * 1000
        metrics["requests"] = sum(x["count"] for x in metrics["ops"].values())
        metrics.setdefault("polls", 0)
        result["client"] = metrics
        return result
    finally:
        metrics.setdefault("wall_ms", (time.perf_counter() - started) * 1000)
        metrics.setdefault("requests", sum(x["count"] for x in metrics["ops"].values()))
        metrics.setdefault("polls", 0)
        args.transport = metrics
        _METRICS.reset(token)


PLAN_ONLY = {"hold", "resume", "setup", "sample", "finish_series", "expect", "bind", "if_fact"}
DRAG_HINT = ("--hold takes one key. For a drag with Shift use stroke 0,2,14 --hold LeftMouseButton "
             "--overlay 0:LeftShift:14, where 14 is the drag's ticks")


def _compile_plan(args, *, case=False):
    started = time.perf_counter()
    # Parse the whole bounded program before the first write. Never cross possession.
    parts = []
    for part in args.steps.split(";"):
        repeated = re.fullmatch(r"\s*repeat\s+([1-9]|[1-3][0-9]|4[0-8])\s+(.+)", part)
        if repeated:
            if case:
                raise ValueError("one instruction per case step")
            if shlex.split(repeated[2])[:1] in (["hold"], ["resume"]):
                raise WireError("cannot repeat hold or resume")
            parts.extend([repeated[2]] * int(repeated[1]))
        else:
            parts.append(part)
    if not 1 <= len(parts) <= 48 or len(args.steps) > 4096:
        raise WireError("plan_limit")
    expanded = []
    for index, part in enumerate(parts):
        if re.match(r"\s*(gesture|aim)(\s|$)", part):
            words = shlex.split(part)
            if not args.engine or any(w.split("=")[0] in ("--watch", "--target", "--pid", "--world",
                                                         "--timeout", "--no-save") for w in words):
                raise WireError("plan owns watch, identity and timeout")
            if words[0] == "gesture" and any(w.split("=")[0] == "--at" for w in words):
                raise WireError("gesture needs a mesh. Use aim --at X,Y,Z; stroke DX,DY,TICKS --hold KEY")
            named = _parser().parse_args(joined_points(words))    # A step with its own target binds that one.
            child = parse(words if named.filter is not None or named.mesh is not None
                          or getattr(named, "at", None) is not None else [*words, "--watch", "@watch"])
            label = f"pwGesture{index}"
            if label in args.steps:
                raise WireError("reserved gesture mark")
            expanded.extend(child.steps.replace("--mark base", "--mark " + label)
                            .replace("--compare base", "--compare " + label).split(";"))
            args.guarded = True
        else:
            expanded.append(part)
    parts = expanded
    if len(parts) > 48:
        raise WireError("plan_limit after expansion")
    controls = [(i, words) for i, part in enumerate(parts)
                if (words := shlex.split(part)) and words[0] in ("hold", "resume")]
    if controls:
        if (not args.engine or args.probe or getattr(args, "workflow", None) or getattr(args, "guarded", False)
                or hasattr(args, "allow_errors") or any(shlex.split(p)[:1] in (["if"], ["if_fact"], ["else"], ["end"])
                                                       for p in parts)):
            raise WireError("hold and resume require an unconditional engine plan outside a case")
        for i, words in controls:
            if len(words) != 1 or i != (0 if words[0] == "resume" else len(parts)-1):
                raise WireError("use literal resume first and hold last")
    commands = []
    bound_watch = bool(args.watch)
    branch = None
    measured = False
    marks = set()
    observations = {}
    compared = False
    advanced = False
    optional = []
    for index, part in enumerate(parts, 1):
        words = shlex.split(part)
        if "--optional" in words:
            if case:
                raise ValueError("a case step cannot be --optional")
            # Only a step that looks or waits. A step that checks never has it, so nothing can pass by missing.
            words = [w for w in words if w != "--optional"]
            if not args.engine or not (words[:2] in (["adapter", "read"], ["adapter", "wait"]) or
                                       words[:1] and words[0] in ("await", "track", "shape", "state", "read")):
                raise WireError(f"--optional is for adapter read or wait, await, track, shape, state and read, "
                                f"in an engine plan. Step {index} always has to succeed")
            optional.append(len(commands))
        if words and (words[0] in ("motion", "follow", "engage") or words[:2] == ["await", "motion"]):
            if not args.engine or branch:
                raise WireError("motion requires an unconditional engine plan")
            try:
                commands.append(motion.compile_step(words))
            except (ValueError, SystemExit, OSError, OverflowError) as exc:
                raise WireError(f"invalid motion step: {exc}") from None
            continue
        if words and words[0] in ("observe", "discover"):
            if branch or not args.engine or args.probe:
                raise WireError("observe requires an unconditional engine step")
            if any(w.split("=")[0] in ("--trial", "--pid", "--target", "--world") for w in words):
                raise WireError("use plain observation steps in a plan")
            step = parse(words)
            if getattr(step, "ocr", False):
                raise WireError("use standalone discover for HUD OCR")
            if step.cmd not in ("observe", "discover"):
                raise WireError("nested trial")
            if step.compare and step.compare not in observations:
                raise WireError("missing observation baseline")
            step.sample = evidence.options(step, observations.get(step.compare))
            step.cmd = "observe"
            compared = bool(step.compare) and not evidence.exploratory(step.sample)
            if step.mark:
                observations[evidence.check_name(step.mark)] = step.sample
            commands.append(step)
            continue
        if words == ["if", "changed"]:
            if branch or not compared:
                raise WireError("if changed requires observe --compare MARK without exploratory properties or reports")
            branch, compared = "if", False
            commands.append(parse(words))
            continue
        if words and words[0] == "if_fact":
            if not args.engine or branch or args.probe:
                raise WireError("if_fact needs one engine branch")
            branch = "if"
            step = scenarios.step(["expect", *words[1:]], adapter_step)
            if step.cmd == "expect":
                raise WireError("if_fact takes an adapter fact. Use expect for a path")
            if step.scenario["within"]:
                raise WireError("if_fact is immediate, use expect for bounded waits")
            step.cmd = "if"
            step.scenario["fact_condition"] = True
            commands.append(step)
            continue
        if words and words[0] in PLAN_ONLY:
            if not args.engine or branch or args.probe:
                raise WireError("requires unconditional engine plan")
            commands.append(scenarios.step(words, adapter_step))
            continue
        if words and words[0] == "adapter":
            if not args.engine or branch:
                raise WireError("adapter requires an unconditional engine plan")
            if words[1:2] not in (["read"], ["wait"]):
                raise WireError("only read and wait are valid adapter steps")
            commands.append(parse(words))
            continue
        if words == ["input"] and hasattr(args, "direct"):
            commands.append(args.direct)
            continue
        if not words or words[0] not in ("if", "else", "end", "await", "walk", "traverse", "click", "key", "inputs", "do", "mouse", "stroke", "shot", "wait", "until", "track", "shape", "read", "surfaces", "object", "state"):
            command = words[0] if words else "(empty)"
            hint = {"tap": "use key KEY", "look": "use mouse X Y"}.get(command, "see plan --help")
            if command in ("press", "down", "up", "release"):
                hint = "use key KEY --seconds S, or stroke with --hold KEY for a drag"
            elif command in _parser().commands:
                hint = (f"{command} is a command of its own. Run it before or after the plan. "
                        "Inside one, read with state, adapter read, read or shape")
            raise WireError(f"invalid_step: step {index} {command!r}, {hint}")
        if any(w.split("=")[0] in ("--target", "--id", "--pid") for w in words):
            raise WireError("plan_owns_identity")
        step = parse(words)
        if step.cmd == "inputs" and (not args.engine or getattr(args, "workflow", "") in ("experiment", "explore")):
            raise WireError("inputs requires an engine plan or a version 1 case")
        if step.cmd == "plan":
            raise WireError("--observe and stroke --restore-view are standalone options")
        if step.cmd == "shot" and step.output:
            raise WireError("--output is for standalone shot or frame")
        if step.cmd in ("if", "else", "end"):
            advanced = True
            if step.cmd == "if" and not branch and bound_watch and measured:
                shape_check(step.check[0])
                branch = "if"
            elif step.cmd == "else" and branch == "if":
                branch = "else"
            elif step.cmd == "end" and branch:
                branch = None
            else:
                raise WireError("invalid_branch")
        if step.cmd == "traverse" and (step.actor == "@watch" or step.pitch_deg is not None):
            if step.actor == "@watch" and not bound_watch:
                raise WireError("traverse @watch requires plan --watch, earlier track or await mesh")
            advanced = True
        if step.cmd == "shape":
            if step.reference:
                raise WireError("reset the reference with standalone shape before a plan")
            if step.compare and step.compare not in marks:
                raise WireError("missing baseline")
            if step.mark:
                marks.add(step.mark)
            measured = True
            if step.mark or step.compare or step.fine:
                advanced = True
        elif step.cmd == "track" or (step.cmd == "await" and step.kind == "mesh"):
            marks.clear()
            measured = False
        if args.engine and step.cmd in ("object", "surfaces"):
            raise WireError(f"{step.cmd} is unavailable in UE plans. Run it separately or use plan --client")
        if step.cmd == "await":
            if not args.engine:
                raise WireError("await is unavailable with --client")
            if not .01 <= step.timeout <= 10:
                raise WireError("await timeout must be between 0.01 and 10 seconds")
            if step.kind == "mesh":
                if not step.selector:
                    raise WireError("selector_required")
                bound_watch = True
            elif step.kind in ("fx", "montage"):
                if args.probe:
                    raise WireError("await fx and await montage are unavailable in probe")
                if branch:
                    raise WireError("await fx and await montage cannot run inside an if branch")
                if step.selector is None and step.kind == "fx":
                    raise WireError("selector_required")
                if step.selector is not None and not 1 <= len(step.selector.strip()) <= 128:
                    raise WireError("await names require 1 to 128 characters")
            elif not bound_watch or step.selector or not .01 <= step.quiet <= min(4, step.timeout):
                raise WireError("stable_requires_bound_watch_and_quiet_interval")
        if step.cmd == "track":
            mesh_argument(step.mesh)
            bound_watch = True
        if step.cmd == "shape":
            if step.watch and re.fullmatch(r"f[0-9A-Fa-f]{8}-\d+", step.watch):
                bound_watch = True    # A find handle: the step watches that mesh itself.
            elif step.watch:
                raise WireError("use plan --watch or a track step")
            elif not bound_watch:
                raise WireError("watch_required")
            for expr in step.check:
                shape_check(expr)
        if step.cmd == "read" and step.actor not in (None, "p1", "hud", "ui"):
            raise WireError("plan_requires_current_player")
        if step.cmd == "read":
            read_fields(step)
        if step.cmd == "until" or (step.cmd == "do" and step.until):
            condition(step.until)
        if step.cmd == "wait" and not .01 <= step.seconds <= 4:
            raise WireError(f"wait_seconds_out_of_range: {WAIT_LIMIT}")
        if step.cmd == "stroke":
            stroke_values(step.path, step.ticks, step.total)
        commands.append(step)
    if getattr(args, "guarded", False) and not args.engine:
        raise WireError("guarded plans require the engine runner")
    if branch or (advanced and not args.engine):
        raise WireError("unclosed branch or unsupported client step")
    for i in optional:
        if commands[i].cmd == "shape" and (commands[i].check or commands[i].compare):
            raise WireError("a shape with a check or a comparison cannot be --optional")
        commands[i].optional = True
    return argparse.Namespace(commands=commands, parts=parts, advanced=advanced,
                              parse_seconds=time.perf_counter() - started)


def _run_plan(call, args, compiled=None):
    if compiled is None:
        compiled = _compile_plan(args)
    started = time.perf_counter() - compiled.parse_seconds
    commands = compiled.commands
    keep_files, args.sheet = args.sheet == "none", None if args.sheet == "none" else args.sheet
    if args.sheet:
        n = sum(s.cmd == "shot" for s in commands)
        if not args.engine or not 1 <= n <= 4:
            raise WireError("--sheet 2x2 requires one to four engine shot steps")
        if getattr(args, "context", False) and not getattr(args, "crop", None):
            raise WireError("--context requires --crop")
        if getattr(args, "crop", None) == "auto":
            if args.probe:
                raise WireError("--crop auto needs plan, not probe")
        elif getattr(args, "crop", None) is not None:
            try:
                sheets.parse_crop(args.crop)
            except ValueError as error:
                raise WireError(str(error)) from None
        if getattr(args, "context", False) and n > 3:
            raise WireError("--context allows at most three shot steps within the 4-tile sheet limit")
    elif getattr(args, "crop", None) is not None or getattr(args, "context", False):
        raise WireError("--crop and --context require --sheet 2x2")
    if getattr(args, "validate", False):
        return dict(status="ok", validation="syntax_only", steps=len(commands))
    if args.profile:
        _METRICS.get()["parse_ms"] = (time.perf_counter() - started) * 1000
    state = call("describe")
    if state["status"] != "ok":
        return state
    if args.target and args.target != state["target"]:
        return dict(status="stale_target")
    if any(s.cmd == "motion" for s in commands) and not state.get("capabilities", {}).get("motion"):
        raise WireError("updated motion host required")
    if hasattr(args, "direct") and not state.get("capabilities", {}).get("discovery"):
        raise WireError("updated discovery host required")
    if compiled.advanced and not state.get("capabilities", {}).get("experiments"):
        raise WireError("updated experiments host required")
    caps = state.get("capabilities", {})
    if any(getattr(args, k, None) is not None for k in ("surface", "slot", "params")):
        if not getattr(args, "surface", None) or not args.surface.strip():
            raise WireError("--slot and --params require --surface HANDLE or --surface player")
        if not args.engine or not caps.get("surface_parameters"):
            raise WireError("--surface requires an engine plan on a surface_parameters host")
        if args.slot is not None and not 0 <= args.slot <= 65535:
            raise WireError("--slot must be a non-negative material index up to 65535")
        if args.params is not None:
            names = [n.strip() for n in args.params.split(",")]
            if len(names) > 8 or len(set(n.casefold() for n in names)) != len(names) or any(
                    not 1 <= len(n) <= 128 for n in names):
                raise WireError("--params requires 1 to 8 distinct names of up to 128 characters")
    if any(getattr(args, k, None) is not None for k in ("pose", "pose_space", "attachment")):
        if not caps.get("pose_samples"):
            raise WireError("--pose requires an engine plan on a pose_samples host")
        if not args.engine:
            raise WireError("--pose requires an engine plan")
        if not getattr(args, "pose", None):
            raise WireError("--pose-space and --attachment require --pose")
        names = [n.strip() for n in args.pose.split(",")]
        if not 1 <= len(names) <= 4 or len(set(n.casefold() for n in names)) != len(names) or any(
                not 1 <= len(n) <= 128 for n in names):
            raise WireError("--pose requires 1 to 4 distinct bone or socket names of up to 128 characters")
        if getattr(args, "attachment", None) is not None and (
                not args.attachment.strip() or len(args.attachment.strip()) > 128):
            raise WireError("--attachment requires a component name of 1 to 128 characters")
        args.art = True
    if getattr(args, "art_owner", None) is not None or getattr(args, "art_fx", None) is not None:
        if not caps.get("art_owner"):
            raise WireError("updated art_owner host required")
        if any(value is not None and not 1 <= len(value.strip()) <= 128
               for value in (args.art_owner, args.art_fx)):
            raise WireError("art selectors require 1 to 128 characters")
        args.art = True
    if any(s.cmd == "await" and s.kind in ("fx", "montage") for s in commands):
        if not caps.get("art_events"):
            raise WireError("await fx and await montage require an updated art_events host")
        args.art = True
    if getattr(args, "crop", None) == "auto":    # The bounds come with --art.
        if not caps.get("art_events"):
            raise WireError("--crop auto requires an updated art_events host")
        args.art = True
    if getattr(args, "art", False) and (not args.engine or not caps.get("pawn_art")):
        raise WireError("--art requires an engine plan on a pawn_art host")
    requires_probe = args.probe or (getattr(args, "guarded", False) and
                                    getattr(args, "workflow", None) in (None, "observation_trial"))
    if requires_probe and not caps.get("probe"):
        raise WireError("guarded probes unavailable on this host")
    if args.engine and any(step.cmd == "shot" for step in commands):
        if state.get("window_minimized"):    # No input has been sent yet, and the pictures could not be taken.
            return dict(status="window_minimized")
        if not caps.get("batch_shot") or not caps.get("frame_capture"):
            raise WireError("batch frame capture unavailable on this host")
    workflow = getattr(args, "workflow", "")
    if workflow == "explore" and not state.get("capabilities", {}).get("reference_shape"):
        raise WireError("explore requires an updated reference_shape host")
    if args.engine:
        def execute_batch(steps):
            batch = engine_plan(call, args, steps, state)
            if workflow == "explore" and args.continue_noop and batch["status"] == "condition_failed":
                last = batch.get("rows", [])[-1:]
                if last and last[0].get("mark") in args.probes and last[0].get("world_change") == 0:
                    batch["status"] = "completed"
                    batch["skipped_undo"] = True
            return batch

        result = execute_batch(commands)
        if workflow == "frame":
            recover_frame(call, args, result, state)
        more = getattr(args, "series", [])[1:]
        if getattr(args, "conditions", None) and not more:
            experiments.filter_trials(args, result)
        if result["status"] == "completed" and getattr(args, "keep_best", None):
            choice = experiments.replay_steps(args, result["rows"])
            if choice is None:
                result["status"] = "unavailable_measure"
            else:
                result["replay"], program = choice
                more = [program]
        for program in more:
            if result["status"] != "completed":
                break
            # Same possession and watch across batches. Each batch is independently guarded.
            extra = [parse(shlex.split(s)) for s in program.split("; ")]
            follow = execute_batch(extra)
            result.setdefault("batch_ids", [result["id"]]).append(follow.get("id"))
            result["status"] = follow["status"]
            for row in follow.get("rows", []):
                row["batch"] = len(result["batch_ids"])
                result["rows"].append(row)
            if "step" in follow:
                result["step"] = follow["step"]
        if workflow in ("experiment", "explore"):
            experiments.summarize_trials(args, result)
            if workflow == "explore":
                result["exploration_ms"] = round((time.perf_counter()-started)*1000)
        if getattr(args, "conditions", None) and len(args.series) > 1:
            experiments.filter_trials(args, result)
    else:
        result = client_plan(call, args, commands, state)
    if getattr(args, "fallback_shot", False) and result["status"] == "completed":
        rows = result["rows"]
        if rows and not rows[-1].get("labels"):
            shot = call("shot", **dict(width=args.width, hud=True))
            rows.append(dict(shot, cmd="shot", step=len(rows)+1, label="HUD fallback"))
            if shot["status"] != "ok":
                result["status"] = shot["status"]
    if getattr(args, "ocr", False):
        experiments.recognize(result.get("rows", []), args.ocr_region or "full")
    if getattr(args, "join_shots", False):
        mark_same([r for r in result.get("rows", []) if r.get("cmd") == "shot"])
    if args.sheet:
        make_sheet(result, getattr(args, "sheet_dir", None),
                   crop=getattr(args, "crop", None), context=bool(getattr(args, "context", False)))
    elif getattr(args, "join_shots", False) and not keep_files:
        join_shots(result, getattr(args, "sheet_dir", None))
    if getattr(args, "join_shots", False):
        keep_pictures(result)
    if not getattr(args, "managed_world", None) and state.get("setup") and not result.get("setup"):
        result.update(modified=True, setup=state["setup"])
    return result


def recover_frame(call, args, result, state):
    rows = result.get("rows", [])
    first = next((row for row in rows if row.get("cmd") == "traverse"), next(iter(rows), {}))
    if args.avoid_hud and not first.get("hud_points"):
        result["hud_avoidance"] = "unavailable"
    if result["status"] == "completed":
        return
    bookmark = first.get("frame_bookmark")
    result["frame_recovery"] = "unavailable"
    if not bookmark or not re.fullmatch(r"@frame_[a-f0-9]{32}", bookmark):
        return
    # Same guarded watch and possession. UE invalidates the private bookmark on world change.
    step = parse(["traverse", "@view", "--restore-view", "--bookmark", bookmark,
                  "--look", args.look, "--pitch-sign", str(args.pitch_sign), "--degrees", ".35"])
    recovery = engine_plan(call, args, [step], state)
    row = next(iter(recovery.get("rows", [])), {})
    result["frame_recovery"] = "restored" if row.get("camera_restored") else "failed"
    result["recovery_status"] = recovery["status"]
    result["recovery_error_deg"] = row.get("residual_error_deg")


def make_sheet(result, destination=None, *, crop=None, context=False):
    # Only consume newly returned, local viewport PNGs. Keep the raw frames on failure.
    frames = [r for r in result.get("rows", []) if r.get("cmd") == "shot" and r.get("path")]
    if not frames:
        return
    try:
        folder = destination or Path(os.getenv("PAWNWIRE_OUTPUT_DIR") or "Saved/PawnWire") / "Sheets"
        anchor = sheets.input_anchor(result["rows"], frames[0])
        if len(frames) > sheets.MAX_TILES and crop is None and not context:
            result["sheet"] = sheets.compose_grid(frames, folder, anchor=anchor)
        elif crop is not None or context:
            detail = sheets.compose_detailed(frames, folder, crop=crop, context=context, anchor=anchor)
            result["sheet"] = detail["sheet"]
            result["sheet_meta"] = {k: v for k, v in detail.items() if k != "sheet"}
        else:
            result["sheet"] = sheets.compose(frames, folder, anchor=anchor)
    except (OSError, ValueError, KeyError, ImportError) as error:
        result["sheet_error"] = str(error)[:200]


SHEET_FRAMES = 9    # A tile of a larger sheet is too small to read.


EARLIER = "the_previous_shot"


def picture_record():
    return Path(os.getenv("PAWNWIRE_OUTPUT_DIR") or "Saved/PawnWire") / "last-shot.json"


def mark_same(rows):
    """Set same_as on a picture that shows what the one before it showed, and remember the last that differs.

    Each is compared with the last picture that differed, not with its neighbour, so slow change cannot
    pass in small steps.
    """
    record = picture_record()
    try:
        last, name = json.loads(record.read_text(encoding="utf-8"))["path"], EARLIER
    except (OSError, ValueError, KeyError, TypeError):
        last, name = None, ""
    changed = None
    for row in rows:
        if not row.get("path"):
            continue
        try:
            if last and sheets.same_picture(last, row["path"]):
                row["same_as"] = name
                if name == EARLIER:    # Perhaps from another chat: say which file it is.
                    row["same_path"] = last
                continue
        except (OSError, ValueError):
            pass    # A picture that cannot be compared counts as new.
        last = changed = row["path"]
        name = f"step{row['step']}" if "step" in row else EARLIER
    if changed and os.path.isfile(changed):
        try:
            record.parent.mkdir(parents=True, exist_ok=True)
            record.write_text(json.dumps(dict(path=changed)), encoding="utf-8")
        except OSError:
            pass


def join_shots(result, destination=None):
    """One sheet for the pictures of a plan that has several, without those that show the same."""
    frames = [r for r in result.get("rows", []) if r.get("cmd") == "shot" and r.get("path") and "same_as" not in r]
    if len(frames) < 2:
        return
    made = []
    for first in range(0, len(frames), SHEET_FRAMES):
        group = frames[first:first + SHEET_FRAMES]
        if len(group) < 2:
            break    # A single picture that is left over keeps its own file.
        part = dict(rows=[r for r in result["rows"] if r.get("cmd") != "shot" or r in group])
        make_sheet(part, destination)
        if "sheet_error" in part:
            result["sheet_error"] = part["sheet_error"]
            return
        made.append(part["sheet"])
        for row in group:
            row["on_sheet"] = len(made)
    result["sheet"] = made[0]
    if made[1:]:
        result["more_sheets"] = made[1:]


def pictures_record():
    return Path(os.getenv("PAWNWIRE_OUTPUT_DIR") or "Saved/PawnWire") / "pictures.json"


def saved_pictures():
    try:
        found = json.loads(pictures_record().read_text(encoding="utf-8"))
        return [entry for entry in found if isinstance(entry, dict) and "plan" in entry]
    except (OSError, ValueError, TypeError):
        return []


def keep_pictures(result):
    """Remember where a plan's pictures are, so that its reply need not print them."""
    shots = [{k: row[k] for k in ("step", "label", "path", "same_path", "capture", "same_as", "target_view") if k in row}
             for row in result.get("rows", []) if row.get("cmd") == "shot" and row.get("path")]
    if not shots or not result.get("id"):
        return
    entry = dict(plan=result["id"], shots=shots,
                 sheets=[path for path in (result.get("sheet"), *result.get("more_sheets", [])) if path])
    record = pictures_record()
    try:
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(json.dumps([*saved_pictures()[-31:], entry]), encoding="utf-8")
    except OSError:
        pass


def plain_path(path):
    # Unquoted so that it can be pasted. Other scripts stay escaped for any console.
    return path if path.isascii() else clips.compact(path)


def picture_paths(entry):
    """One line for each file: the sheets, and the pictures that are on none of them."""
    lines = ["sheet=" + plain_path(path) for path in entry["sheets"]]
    if not lines:
        for shot in entry["shots"]:
            path = shot.get("same_path") or shot["path"]
            head = clips.fields({k: shot[k] for k in ("step", "label", "capture", "same_as", "target_view") if k in shot})
            lines.append(f"{head} path={plain_path(path)}".lstrip())
    return lines


def pictures(args):
    found = [entry for entry in saved_pictures() if not args.plan or entry["plan"].startswith(args.plan)]
    if not found:
        return dict(status="no_pictures", hint="name the plan id that its reply printed, or none for the latest")
    return dict(found[-1], status="ok")


def client_plan(call, args, commands, state):
    deadline = time.monotonic() + args.timeout
    watch = args.watch
    aim_blocked = False
    def bound(op, **kw):
        if op == "describe":
            return state
        if op == "submit" and watch:
            kw["watch"] = watch
        if op == "shot":
            guard = call("read", target=state["target"], fields="camera")
            if guard["status"] != "ok":
                return guard
        if op in ("submit", "read"):
            kw["target"] = state["target"]
        return call(op, **kw)
    rows = []
    for i, step in enumerate(commands):
        left = deadline - time.monotonic()
        if left < .05:
            return dict(status="plan_timeout", step=i+1, rows=rows)
        if step.cmd == "wait" and step.seconds > left:
            return dict(status="plan_timeout", step=i+1, rows=rows)
        if hasattr(step, "timeout"):
            step.timeout = min(step.timeout, left)
        if step.cmd == "shape":
            step.watch = watch
        if watch and step.cmd == "shot":
            result = bound("read", query="shape", watch=watch, guard_only=True)
            if result["status"] != "ok":
                rows.append(dict(step=i+1, cmd=step.cmd, **result))
                return dict(status=result["status"], step=i+1, rows=rows)
        # Mirror the engine batch guard across separate client submissions.
        if aim_blocked and (step.cmd in ("key", "inputs", "do", "stroke") or (step.cmd == "mouse" and step.hold)):
            result = dict(status="aim_blocked")
        else:
            result = execute(bound, step)
        if step.cmd == "traverse":
            aim_blocked = not step.allow_miss and result.get("visibility_reason") == "in_way"
        elif step.cmd == "mouse":
            aim_blocked = False
        if step.cmd == "track" and result["status"] == "ok":
            watch = result["watch"]
        if step.cmd == "wait" and watch:
            after = bound("read", query="shape", watch=watch, guard_only=True)
            if after["status"] != "ok":
                result = after
        rows.append(dict(step=i+1, cmd=step.cmd, **result))
        if result["status"] not in ("ok", "completed", "matched", "aimed", "delivered", "requested"):
            return dict(status=result["status"], step=i+1, rows=rows)
    return dict(status="completed", rows=rows)


def find_options(parser):
    for key, meaning in {
        "material": "material instance or base material name contains TEXT",
        "physmat": "physical material name contains TEXT",
        "class": "actor or mesh component class contains TEXT",
        "tag": "exact actor or mesh component tag",
        "name": "runtime actor, component or mesh asset name contains TEXT (excludes materials and editor labels)",
    }.items():
        parser.add_argument("--" + key, help=meaning + ". Multiple filters must all match.")
    parser.add_argument("--fx", nargs="?", const="", metavar="NAME",
                        help="list effect components and their owners instead of meshes, matching component, asset or owner")
    parser.add_argument("--limit", type=int, choices=range(1, 33), metavar="1..32", default=5, help="maximum returned rows (default 5)")
    spatial = parser.add_mutually_exclusive_group()
    spatial.add_argument("--screen", metavar="X,Y", help="normalized point from top left")
    spatial.add_argument("--screen-center", action="store_const", dest="screen", const="0.5,0.5")
    parser.add_argument("--radius", type=float, help="normalized distance to projected box, default zero")
    parser.add_argument("--changed", action="store_true", help="limit to recent live visual changes")
    parser.add_argument("--nearest", action="store_true", help="allow a unique closest match in nested use")
    return parser


def find_filter(args):
    if args.fx is not None:
        mesh = (args.material, args.physmat, getattr(args, "class"), args.tag, args.screen, args.radius)
        if args.changed or args.nearest or any(v is not None for v in mesh):
            raise WireError("--fx takes only --name and --limit")
        if args.fx and args.name is not None:
            raise WireError("give the effect name once, with --fx NAME or --name")
        name = args.fx or args.name
        if name is not None and (not name.strip() or len(name) > 128 or "@(" in name):
            raise WireError("find requires a nonempty filter up to 128 characters")
        return dict({} if name is None else {"name": name}, fx=True, limit=args.limit)
    fields = {k: getattr(args, k) for k in ("material", "physmat", "class", "tag", "name")
              if getattr(args, k) is not None}
    if args.screen is not None:
        try:
            x, y = map(float, args.screen.split(","))
        except ValueError:
            raise WireError("expected --screen X,Y") from None
        radius = 0 if args.radius is None else args.radius
        if args.nearest or not all(0 <= v <= 1 for v in (x, y, radius)):
            raise WireError("use normalized screen coordinates and radius without --nearest")
    elif args.radius is not None:
        raise WireError("--radius requires --screen or --screen-center")
    if (not fields and args.screen is None and not args.changed) or any(not v.strip() or len(v) > 128 or "@(" in v for v in fields.values()):
        raise WireError("find requires a nonempty filter up to 128 characters")
    if args.screen is not None:
        fields.update(screen_x=x, screen_y=y, radius=radius)
    if args.changed:
        fields["changed"] = True
    return dict(fields, limit=args.limit, nearest=args.nearest)


def mesh_argument(value):
    # Only the find grammar is reachable here. Never dispatch a shell command.
    if not value.startswith("@("):
        if "@(" in value:
            raise WireError("invalid_mesh_selector")
        return dict(mesh=value)
    if not value.endswith(")") or value.count("@(") != 1 or len(value) > 1024 or ";" in value:
        raise WireError("expected one level of @(find ...)")
    words = shlex.split(value[2:-1])
    if not words or words[0] != "find":
        raise WireError("only @(find ...) may be nested")
    parser = find_options(argparse.ArgumentParser(prog="find", add_help=False, allow_abbrev=False))
    try:
        options = parser.parse_args(words[1:])
    except SystemExit:
        raise WireError("invalid nested find arguments") from None
    if options.fx is not None:
        raise WireError("invalid_selector: @(find) selects a mesh, so it cannot use --fx")
    return dict(find=find_filter(options))


# What multiplayer PIE offers in place of a command that reads or drives one standalone player.
_DRIVE = "drive seats with plan 'parallel { @c1 [..] | @c2 [..] }' or a version 2 case"
_STATE = ("read '@s/pawn(@c1)' for positions, read '@s/pawn(@c1):PROPERTY' for state or compare "
          "'pawn(@c1):PROPERTY' for every machine; a lane waits with until '@s/pawn(@c1):PROPERTY<1'")
_SEARCH = "motion scan --peer @c1 --class NAME finds one replicated actor"
_ALTERNATIVES = {
    **dict.fromkeys(("do", "jump", "key", "inputs", "mouse", "stroke", "probe", "plan", "experiment", "explore",
                     "gesture", "traverse"), _DRIVE),
    **dict.fromkeys(("state", "until", "object", "observe", "discover", "checkpoint"), _STATE),
    **dict.fromkeys(("find", "track", "shape", "surfaces", "visuals", "scene", "view"), _SEARCH),
    **dict.fromkeys(("inspect", "nearby", "shot"), "name the player's window with --peer @c1"),
    **dict.fromkeys(("capture", "frame"), "shot --peer @c1 takes one player's picture"),
    **dict.fromkeys(("click", "type", "scroll"), "menus are single-player; click in the client's window"),
    "ui": "list one player's widgets with ui --peer @c1",
    **dict.fromkeys(("tp", "bookmark"), "debug setup is single-player"),
    "read": "read '@c1/p1' or read '@s/pawn(@c1)'",
    "case": "write a version 2 case",
}


def command_name(args):
    return getattr(args, "workflow", None) or args.cmd


def alternative(args):
    return _ALTERNATIVES.get(command_name(args), "this command is single-player") + "; or play start --single"


def peer_paths(paths):
    """State paths that name a machine or a player, which only multiplayer Play has."""
    return any(p.startswith("@") or "(@c" in p for p in paths)


def seat_command(args):
    """A read or a picture of one player's window in multiplayer, chosen with --peer."""
    if not getattr(args, "peer", None):
        return False
    if args.cmd == "ui":
        return not args.ui_action
    return args.cmd in ("inspect", "nearby", "shot") or args.cmd == "read" and args.actor in ("hud", "ui")


def works_in_multiplayer(args):
    if args.cmd == "compare" or args.cmd == "state" and peer_paths(args.paths):
        return True
    if seat_command(args):
        return True
    if args.cmd == "read":
        return (args.actor or "").startswith("@")
    if args.cmd == "plan":
        return args.steps.strip().startswith("parallel ")
    return args.cmd in ("describe", "motion", "case", "collect", "errors", "adapters", "adapter",
                        "fixture", "clip", "metrics", "play", "doctor", "session", "wait")


def execute(transport, args):
    def call(op, **fields):
        if getattr(args, "preflight", False) and op not in ("describe", "read"):
            raise WireError("preflight permits only describe and read")
        if args.world:
            fields["expected_world"] = args.world
        if op in ("read", "shot", "ui") and seat_command(args):
            fields["peer"] = args.peer
        if op == "submit" and fields.get("test") in ("parallel", "batch"):
            args.batch_id = fields["id"]
        reply = transport(op, **fields)
        if op == "describe" and reply.get("multiplayer_pie") and not works_in_multiplayer(args):
            args.error_category = "single_player_only"
            raise WireError(f"single_player_only: {command_name(args)} does not run in multiplayer PIE. "
                            f"Instead: {alternative(args)}")
        if reply.get("status") in ("single_player_only", "peer_required"):
            reply = dict(reply, command=command_name(args), alternative=alternative(args))
        if isinstance(reply.get("world"), str):
            args.observed_world = reply["world"]
        if reply.get("status") == "session_changed":
            args.error_category = "session_changed"
            raise WireError("session_changed: expected %s, current %s. Rebind before continuing." %
                            (args.world, reply.get("world")))
        return reply
    # A read of a state path, such as @s/pawn(@c1):Health, is a state read.
    if args.cmd == "read" and (args.actor or "").startswith("@") and (":" in args.actor or "#" in args.actor):
        if args.since or args.fields:
            raise WireError("a state path takes no field list or --since")
        args.cmd, args.paths = "state", [args.actor]
    if args.cmd == "state":
        if len(args.paths) > 16:
            raise WireError("state reads up to 16 paths")
        query = "peer_state" if peer_paths(args.paths) else "state"
        return profiled(call, args, lambda c, a: c("read", query=query, paths=a.paths))
    if args.cmd == "compare":
        if __package__:
            from . import peers
        else:
            import peers
        return profiled(call, args, lambda c, a: peers.compare(c, a.paths, a.seconds))
    if args.cmd == "inspect" and args.actor == "near":
        if not args.match:
            raise WireError("inspect near needs --match")
        if args.report:
            raise WireError("--report needs an actor handle")
        if args.cm is not None and not 1 <= args.cm <= 100000:
            raise WireError("--cm must be between 1 and 100000")
        if args.kind is not None and len(args.kind) > 128:
            raise WireError("--class must be up to 128 characters")
        return profiled(call, args, inspect_near)
    if args.cmd == "inspect" and (args.cm is not None or args.kind is not None):
        raise WireError("--cm and --class need inspect near")
    if args.cmd == "inspect" and args.all and not args.match:
        raise WireError("--all needs --match")
    if args.cmd == "inspect" and (args.peer or args.match is not None or
                                  re.match(r"(?:pawn|pc|ps|gs|gm|gi)(?:/|$)|actor\(|[^@]*/", args.actor)):
        if args.report:
            raise WireError("--report needs an actor handle and neither --match nor --peer")
        return profiled(call, args, lambda c, a: c("read", query="inspect", subject=a.actor,
                                                   **({"match": a.match} if a.match else {}),
                                                   **({"all": True} if a.all else {})))
    if args.cmd in ("inspect", "observe", "discover", "checkpoint"):
        return profiled(call, args, evidence.observe)
    if args.cmd == "capture":
        return profiled(call, args, lambda c, a: evidence.reuse(a))
    if args.cmd == "pictures":
        return profiled(call, args, lambda c, a: pictures(a))
    if args.cmd == "session":
        def session(c, a):
            state = c("describe")
            if state["status"] != "ok":
                return state
            if a.operation == "configure":
                return evidence.configure(a)
            if a.operation == "finish":
                if not a.world or "benchmark_remaining_s" not in state:
                    raise WireError("finish requires a dedicated benchmark and --world TOKEN")
                return c("finish_benchmark")
            return {k: state[k] for k in ("status", "world", "target", "map", "benchmark_remaining_s") if k in state}
        return profiled(call, args, session)
    if (args.cmd=="read" and (args.actor or "").startswith("@")) or (args.cmd=="plan" and args.steps.strip().startswith("parallel ")):
        if __package__:
            from . import peers
        else:
            import peers
    if args.cmd=="read" and (args.actor or "").startswith("@"):
        if args.since:
            raise ValueError("peer reads require a fresh snapshot")
        return profiled(call, args, lambda c, a: peers.read(c, a.actor, a.fields))
    if args.cmd=="plan" and args.steps.strip().startswith("parallel "):
        if not args.engine or args.target or args.watch or args.probe:
            raise ValueError("parallel requires fresh engine bindings")
        return profiled(call,args,lambda c,a: peers.run(c,peers.parallel(a.steps,a.timeout),
                        trial=a if a.investigate else None,preflight=a.preflight))
    if args.cmd == "case":
        args.profile = True
        return profiled(call, args, lambda c, a: scenarios.run(c, a, parse, _compile_plan, _run_plan, _METRICS.get()))
    if args.cmd == "motion":
        return profiled(call, args, motion_command)
    if args.cmd == "shot" or getattr(args, "workflow", None) == "frame":
        if args.output:
            return export_capture(call, args)
    if args.cmd == "plan":
        args.join_shots = True    # Only a command from the command line. A case keeps its own files.
        if hasattr(args, "store"):
            args.sheet_dir = evidence.output_dir(args)
        return run_plan(call, args)
    if args.cmd == "shot":
        result = profiled(call, args, dispatch)
        if result.get("status") == "ok":
            mark_same([result])
        return result
    return profiled(call, args, dispatch)


def motion_command(call, args):
    if not getattr(args, "peer", None):
        return motion.execute(call, args)
    state = call("describe")
    if not state.get("multiplayer_pie") or args.point != "root" or args.mesh or args.owner or args.tag or args.component or args.socket:
        raise ValueError("peer scans support pawn roots or one exact replicated class")
    match = re.fullmatch(r"pawn\((@c[1-9]\d*)\)", args.actor or "")
    owner = match[1] if match else args.peer if args.actor == "p1" else ""
    if not owner and not getattr(args, "class"):
        raise ValueError("expected --actor 'pawn(@c1)' or --class NAME")
    key = uuid.uuid4().hex
    result = call("submit", test="peer_motion", id=key, target=state["target"], peer=args.peer,
                  duration_ms=int(args.seconds*1000), owner=owner, **{"class": getattr(args, "class") or ""})
    return call("collect", id=key, block=True) if result["status"] == "running" else result


def export_capture(call, args):
    # Check the destination before frame can move the player. Keep the host original.
    dest = Path(args.output).absolute()
    if dest.suffix.lower() != ".png" or os.path.lexists(dest):
        raise WireError("--output requires a new .png file")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent):
        pass
    result = profiled(call, args, _run_plan if args.cmd == "plan" else dispatch)
    if result["status"] not in ("ok", "completed"):
        return result
    export_start = time.perf_counter()
    if __package__:
        from .sheet import validate_frames
    else:
        from sheet import validate_frames
    try:
        frames = [result] if args.cmd == "shot" else [r for r in result["rows"] if r["cmd"] == "shot"]
        if len(frames) != 1:
            raise ValueError("expected one capture")
        validate_frames(frames)
        row = frames[0]
        with Path(row["path"]).open("rb") as source:
            if source.read(8) != b"\x89PNG\r\n\x1a\n":
                raise ValueError("invalid capture PNG")
            source.seek(0)
            output = dest.open("xb")
            try:
                with output:
                    shutil.copyfileobj(source, output)
            except BaseException:
                dest.unlink(missing_ok=True)
                raise
        if hasattr(args, "store"):
            row["_source"] = row["path"]
        row["path"] = str(dest)
    except (OSError, ValueError, KeyError) as error:
        result.update(status="export_failed", output_error=str(error)[:200])
    args.export_ms = (time.perf_counter() - export_start)*1000
    return result


def capture_options(args):
    data = dict(hud=args.hud)
    if args.width is not None:
        data["width"] = args.width
    return data


def dispatch(call, args):
    if args.cmd in ("scene", "view"):
        fields = dict(query=args.cmd+"_"+args.operation, name=args.name)
        if getattr(args, "target", None):
            fields["target"] = args.target
        return call("read", **fields)
    if args.cmd == "doctor":
        state = call("describe")
        return dict(scenarios.doctor(state, args.require),
                    versions=dict(cli=cli_version(), plugin=state.get("version", "unknown"), protocol=PROTOCOL))

    if args.cmd == "fixture":
        state = call("describe")
        if not (state.get("multiplayer_pie") and state.get("ready") and state.get("drive")
                and state.get("setup") and state.get("target")
                and args.name in state.get("fixtures", {}).get("available", [])):
            raise WireError("fixture unavailable for this session; check describe --peers")
        return call("fixture", command=args.name, target=state["target"])
    if args.cmd == "errors":
        return call("errors")
    if args.cmd == "adapters":
        if args.baseline and not args.check:
            raise WireError("--baseline requires --check")
        if args.docs:
            location = call("adapter_docs")
            if location.get("status") == "unknown_op":
                raise WireError("adapters --docs requires an updated PawnWire plugin")
            if location.get("status") != "ok":
                return location
            catalog = call("adapters")
            docs = maintenance.project_docs(location, catalog, adapter_reference)
            if (not args.full_json and no_adapters(catalog) and docs.get("schema", {}).get("status") == "missing"
                    and no_adapters(call("describe"))):
                del docs["schema"]    # There is nothing to index, so no index to create.
                docs["hint"] = ASK_ADAPTER
            return docs
        result = call("adapters")
        if args.snapshot or args.baseline:
            return maintenance.compare(result, args, call)
        if args.check and result.get("status") == "ok":
            saved = Path(".pawnwire/adapter.md").read_text(encoding="utf8")
            if saved != adapter_reference(result) or result.get("adapter_errors") or any(
                    a["status"] != "ok" for a in result.get("adapters", [])):
                result["status"] = "adapter_drift"
        if args.reference and result.get("status") == "ok":
            path = Path(".pawnwire/adapter.md")
            path.parent.mkdir(exist_ok=True)
            with path.open("x", encoding="utf-8") as file:
                file.write(adapter_reference(result))
        if not (args.full_json or args.check or args.reference) and no_adapters(result) and no_adapters(call("describe")):
            result = dict(result, hint=ASK_ADAPTER)
        return result
    if args.cmd == "adapter":
        if args.mode == "verify":
            return maintenance.verify(call, args)
        if args.mode == "impact":
            return maintenance.impact(args)
        if args.mode == "wait":
            raise WireError("wait requires an engine plan")
        return read_adapter(call, args)
    if args.cmd in ("if", "else", "end"):
        raise WireError("conditional_requires_engine_plan")
    if args.cmd == "find":
        filters = find_filter(args)
        if filters.get("fx"):
            state = call("describe")
            if state["status"] != "ok":
                return state
            if not state.get("capabilities", {}).get("fx_discovery"):
                raise WireError("updated fx_discovery host required")
        return call("read", query="find", find=filters)
    if args.cmd in ("bookmark", "tp"):
        stand = None
        if args.cmd == "tp" and args.stand is not None:
            stand = mesh_argument(args.stand)
            if not args.stand.strip() or not 1 <= args.offset <= 2000:
                raise WireError("expected stand target and offset between 1 and 2000 cm")
        state = call("describe")
        if state["status"] != "ok":
            return state
        if args.cmd == "bookmark":
            read = call("read", target=state["target"], fields="pos")
            if read["status"] != "ok":
                return read
            data = dict(project=state["project"], map=state["map"], pos=read["pos"])
            with args.file.open("x", encoding="utf8") as f:
                json.dump(data, f, allow_nan=False)
            return dict(status="ok", **data)
        if stand:
            return call("teleport", project=state["project"], map=state["map"], target=state["target"],
                        offset=args.offset, face=args.face, **stand)
        with args.file.open(encoding="utf8") as f:
            data = json.loads(f.read(4097))
        if not isinstance(data, dict) or set(data) != {"project", "map", "pos"}:
            raise WireError("invalid_bookmark")
        if any(data[k] != state[k] for k in ("project", "map")):
            raise WireError("bookmark_mismatch")
        if not isinstance(data["pos"], list) or len(data["pos"]) != 3 or not all(
                type(x) in (int, float) and abs(x) < 1e13 for x in data["pos"]):
            raise WireError("invalid_position")
        return call("teleport", target=state["target"], **data)
    if args.cmd == "await":
        raise WireError("await requires a UE plan")
    if args.cmd == "track":
        return call("read", query="track", filter=args.filter, **mesh_argument(args.mesh))
    if args.cmd == "shape":
        if args.mark or args.compare:
            raise WireError("shape comparisons require an engine plan")
        if not args.watch:
            raise WireError("watch_required")
        checks = [shape_check(expr) for expr in args.check]
        of = "mesh" if args.watch.startswith("f") else "watch"
        result = call("read", query="shape", **{of: args.watch}, **({"silhouette": True} if args.silhouette else {}),
                      **({"reference": args.reference} if args.reference else {}),
                      **({"fine": True} if args.fine else {}))
        if result["status"] != "ok":
            return result
        for expr, (key, op, number) in zip(args.check, checks):
            val = result.get(key)
            if val is None:
                return dict(result, status="unavailable_measure", check=expr)
            n = float(number)
            if not {"<": val < n, ">": val > n, "<=": val <= n, ">=": val >= n}[op]:
                return dict(result, status="condition_failed", check=expr)
        return result
    if args.cmd == "visuals":
        return call("read", query="visuals", new=args.new)
    if args.cmd == "surfaces":
        return call("read", query="surfaces", filter=args.filter, mesh=args.mesh)
    if args.cmd == "wait":
        if not 0.01 <= args.seconds <= 4:
            raise WireError(f"wait_seconds_out_of_range: {WAIT_LIMIT}")
        time.sleep(args.seconds)
        return dict(status="completed")
    if args.cmd == "shot":
        args.capture_id = uuid.uuid4().hex
        result = call("shot", id=args.capture_id, **capture_options(args))
        deadline = time.monotonic() + 15
        while result["status"] == "running":
            if time.monotonic() >= deadline:
                raise WireError("capture_timeout")
            time.sleep(.025)
            result = call("collect", id=args.capture_id)
        if result.get("status") == "unknown_op":
            return dict(status="unsupported", reason="host_missing_frame_capture", operation="shot")
        return result
    if args.cmd in ("stroke", "mouse"):
        state = call("describe")
        if state["status"] != "ok":
            return state
        if args.cmd == "stroke":
            coords = stroke_values(args.path, args.ticks, args.total)
            options = dict(test="key", ticks=len(coords)//2, dx=coords[0], dy=coords[1],
                           stroke=coords, timeout=args.timeout)
            if args.overlay:
                if args.hold_s or not state.get("capabilities",{}).get("scenario"):
                    raise WireError("overlay requires tick-based stroke and scenario host")
                options["overlay"] = scenarios.overlay(args.overlay, state, len(coords)//2)
        else:
            options = dict(test="key", ticks=args.ticks, dx=args.x, dy=args.y, timeout=args.timeout)
        apply_duration(args, options, state)
        if args.hold:
            options["key"] = args.hold
        return submit(call, args.id, args.target or state["target"], **options)
    if args.cmd == "describe":
        state = call("describe", **({"include": args.include} if args.include else {}))
        if state.get("status") == "ok" and not state.get("multiplayer_pie"):
            evidence.hud_fallback(call, args, state, state.get("hud"))
        if state.get("multiplayer_pie"):
            root = Path(__file__).resolve().parents[1]
            guides = root / "skills/pawnwire/references"
            for key, name in (("investigation_reference", "multiplayer.md"),
                              ("case_v2_reference", "multiplayer-cases.md")):
                if (guides / name).is_file():
                    state[key] = str(guides / name)
        return state
    if args.cmd == "collect":
        result = expand_receipt(call, call("collect", id=args.id))
        if result.get("trace_paged"):
            if __package__:
                from . import peers
            else:
                import peers
            result = peers.complete(call, result)
        evidence.receipt(result)
        return result
    if args.cmd == "read":
        read_fields(args)
        if args.actor in ("hud", "ui"):
            return call("read", query="hud")
        fields = {}
        if args.since:
            fields["since"] = args.since
        if args.actor and args.actor != "p1":
            fields["target"] = args.actor
        if args.fields:
            fields["fields"] = args.fields
        return call("read", **fields)
    if args.cmd in ("ui", "click"):
        if args.cmd == "ui" and not args.ui_action:
            return call("read", query="ui")
        return ui_action(call, args)
    if args.cmd == "nearby":
        if args.instances is not None:
            reply = call("read", query="instances", limit=args.limit or 8, **mesh_argument(args.instances),
                         **({} if args.cm is None else {"cm": args.cm}))
            if reply.get("status") == "unknown_query":
                raise WireError("updated instances host required for nearby --instances")
            return reply
        return call("read", query="nearby", cm=1000 if args.cm is None else args.cm, limit=args.limit or 5,
                    **{"class": args.kind})
    if args.cmd == "object":
        return call("read", query="object", actor=args.actor)
    if args.cmd == "inputs":
        state = call("describe")
        if state["status"] != "ok":
            return state
        if state.get("capabilities", {}).get("inputs") is not True:
            raise WireError("inputs requires an updated single-player Bridge with drive access")
        return submit(call, args.id, args.target or state["target"], test="inputs", ticks=args.ticks,
                      controls=args.controls, timeout=args.timeout)
    if args.cmd in ("key", "traverse"):
        if args.cmd == "traverse" and (args.key == "" or args.use == "" or args.jump_key == "" or args.jump == ""):
            raise WireError("empty binding")
        state = call("describe")
        if state["status"] != "ok":
            return state
        options = dict(test=args.cmd, ticks=args.ticks, timeout=args.timeout)
        apply_duration(args, options, state)
        if args.key:
            options["key"] = args.key
        if notches := getattr(args, "scroll", None):
            wheel = "MouseScrollUp" if notches > 0 else "MouseScrollDown"
            # One notch on every other tick, with the key down from before the first to after the last.
            options.update(ticks=2 * abs(notches) + 1,
                           overlay=[dict(key=wheel, start=1 + 2 * i, ticks=1) for i in range(abs(notches))])
        if getattr(args, "modifiers", None):
            if not state.get("capabilities", {}).get("chords"):
                raise WireError("updated chords host required for a key with a modifier")
            options["modifiers"] = args.modifiers
        if args.cmd == "traverse":
            if missing := no_actions(state):
                return missing
            if args.nav:
                options["nav"] = True
            if args.at is None and not args.restore_view and not args.allow_miss:
                if not state.get("capabilities", {}).get("guard_aim"):
                    raise WireError("updated guard_aim plugin required to stop on cover. Use --allow-miss only for deliberate misses")
                options["guard_aim"] = True
            if args.instance_at is not None:
                if not state.get("capabilities", {}).get("guard_aim"):
                    raise WireError("updated guard_aim plugin required for --instance-at")
                options["instance_at"] = args.instance_at
            if args.require_hit:
                options["require_hit"] = True
            if args.at is not None or args.instance is not None:
                if not state.get("capabilities", {}).get("aim_point"):
                    raise WireError("updated aim_point host required to aim at a place or an instance")
                options.update({"at": args.at} if args.at is not None else {"instance": args.instance})
            if args.jump_key:
                options["jump_key"] = args.jump_key
            options.update(actor=args.actor, range=args.range, degrees=args.degrees,
                           pitch=args.pitch, offset=args.offset, shift=args.shift, flag=args.flag)
            if args.at is not None:    # The plugin refuses an outcome field for a place, also an empty one.
                del options["flag"]
            if args.pitch_deg is not None:
                if not state.get("capabilities", {}).get("experiments"):
                    raise WireError("updated experiments host required")
                options["pitch_deg"] = args.pitch_deg
            if args.point:
                options["point"] = args.point
            if args.restore_view:
                options["view"] = "restore"
                if args.bookmark:
                    options["bookmark"] = args.bookmark
            if args.fill:
                options.update(fill=args.fill, margin=args.margin, avoid_hud=args.avoid_hud, avoid_pawn=args.avoid_pawn)
                if args.look_only:
                    options["look_only"] = True
            for role in ("move", "look", "jump", "use"):
                name = getattr(args, role)
                if not name or (role == "move" and (args.look_only or not (args.fill or args.range or args.jump or args.jump_key))):
                    continue
                matches = [a for a in state["actions"] if name in (a["name"], a["handle"])]
                if len(matches) != 1 or (state.get("truncated") and name != matches[0]["handle"]):
                    reply = {"status": "ambiguous_action" if matches else "stale_or_missing_action", "role": role}
                    if role == "look" and not matches:
                        reply.update(look=name, look_actions=look_actions(state["actions"]))
                    return reply
                options[role] = matches[0]["handle"]
        return submit(call, args.id, args.target or state["target"], **options)
    if args.cmd == "jump":
        if args.ticks is None and args.hold_s is None and args.timeout is None:
            return jump(call, args.id, args.target)
        state = call("describe")
        if state["status"] != "ok":
            return state
        if not state.get("capabilities", {}).get("timed_input"):
            raise WireError("updated timed_input host required for jump duration")
        if missing := no_actions(state):
            return missing
        options = dict(test="jump", ticks=args.ticks or 1, timeout=10 if args.timeout is None else args.timeout)
        apply_duration(args, options, state)
        return submit(call, args.id, args.target or state["target"], **options)

    options = condition(args.until) if args.until is not None else {}
    if args.cmd == "do":
        values = [float(v) for v in args.value.split(",")]
        if not 1 <= len(values) <= 3 or not all(math.isfinite(v) and -1 <= v <= 1 for v in values):
            raise WireError("supply 1 to 3 action components in [-1,1]")
        options.update(test="action", value=values, ticks=args.ticks)
    else:
        options.update(test="until")
    state = call("describe")
    if state["status"] != "ok":
        return state
    if "state" in options:
        need_state_host(state)
    if args.cmd == "do":
        apply_duration(args, options, state)
        if missing := no_actions(state):
            return missing
        action = args.action
        if action.startswith("@"):
            aliases = [a for a in state.get("adapters", []) if a["name"] == action[1:] and a.get("handle") and a["status"] == "ok"]
            if len(aliases) != 1:
                return {"status": "missing_or_ambiguous_mapping"}
            action = aliases[0]["handle"]
        matches = [a for a in state["actions"] if action in (a["name"], a["handle"])]
        if len(matches) != 1:
            return {"status": "ambiguous_action" if matches else "stale_or_missing_action"}
        options["action"] = matches[0]["handle"]
    return submit(call, args.id, args.target or state["target"], timeout=args.timeout, **options)


def peer_option(parser):
    parser.add_argument("--peer", help="multiplayer: the player whose window this is about, such as @c2")


def positive_distance(value):
    distance = float(value)
    if not 0 < distance <= 100000:
        raise argparse.ArgumentTypeError("expected a positive distance up to 100000 cm")
    return distance


class WireParser(argparse.ArgumentParser):
    def error(self, message):
        if "invalid choice: 'tap'" in message:
            message += "\nHint: use key KEY."
        elif "invalid choice: 'look'" in message:
            message += "\nHint: use mouse X Y or do IA_MouseLook."
        elif "--drag" in message:
            message += "\nHint: use --drag=-2,0,8 for 8 ticks of (-2,0)."
        elif "--pitch-sign" in message:
            message += "\nHint: use --pitch-sign -1 (default) or 1 for an inverted axis."
        elif re.search(r"unrecognized arguments: [<>=!]", message):
            # The spaces matter: without one, PowerShell drops the quotes and Windows redirects on < or >.
            form = "do IA_Move --value=0,1 --until 'y < -7600'"
            message += "\nHint: quote a condition with its spaces, as in " + (
                f'plan "{form}".' if "plan" in sys.argv[1:] else form + ".")
        super().error(message)


INVESTIGATE = """Investigate gameplay without a case file. Replace example bindings with live ones.
  describe --brief
  nearby --peer '@c2' --class BP_Lever
  compare 'actor(BP_Lever_C):Activated'
  observe --peer '@c2' --trial 'do IA_Interact --tap' --state 'actor(BP_Lever_C):Activated' --compare-peers
Single player: observe --trial 'key SpaceBar' --state 'ps:Score' --settle .2
Trials send input. Add --preflight for read-only checks. Use case for repeatable assertions."""

OUTPUT_HELP = ("Peer and state trials default to compact text. Use --brief --json for structured summaries, "
               "--json alone for detail. For a snapshot use observe --include pawn --brief. "
               "Printed traces may be shortened. Keep the saved receipt for all captured rows.")
SUBJECT_HELP = ("Use actor(NAME):PROPERTY with a unique server class or exact server name. "
                "Client names and handles are local. Verify with compare before input.")


@lru_cache(maxsize=1)
def _parser():
    parser = WireParser(description=__doc__+"\n\n"+INVESTIGATE+"\n"+OUTPUT_HELP,
                        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pid", type=int)
    parser.add_argument("--world", help="pin single-player PIE world token")
    parser.add_argument("--round", dest="round_id", help="outer tool round ID, shared by calls in the same round")
    parser.add_argument("--profile", action="store_true", help="report live transport counts and timing on any command")
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="COMMAND")
    parser.commands = sub.choices
    sub.add_parser("shell", help="read one command per line with pinned --pid and --world")
    motion.register(sub)
    experiments.register(sub)
    evidence.register(sub)
    sub.add_parser("if").add_argument("check", nargs=1)
    sub.add_parser("else")
    sub.add_parser("end")
    clips.parser(sub)
    play.register(sub)
    scenarios.register(sub)
    suite = sub.add_parser("suite", help="run a checked folder in an owned unattended editor")
    suite.add_argument("folder", type=Path)
    suite.add_argument("--project", type=Path, required=True)
    suite.add_argument("--map", required=True)
    suite.add_argument("--engine", type=Path)
    suite.add_argument("--output", type=Path, required=True)
    posecompare.register(sub)
    sheets.register(sub)
    maintenance.register(sub)
    installer.register(sub)
    describe = sub.add_parser("describe", description="Start with --brief for players and actions. Use --json for full discovery.")
    describe.add_argument("--benchmark-ready", metavar="PROJECT", help="classify a dedicated single-player launcher poll")
    describe.add_argument("--peers", action="store_true", help="multiplayer roster and permissions")
    describe.add_argument("--include", choices=["hud"])
    describe.add_argument("--ocr", action="store_true", help="if Slate is empty, capture and OCR one frame")
    describe.add_argument("--ocr-region", choices=experiments.OCR_REGIONS, help="implies --ocr")
    scene = sub.add_parser("scene", help="compare live visuals across commands")
    scene.add_argument("operation", choices=["mark", "diff"])
    scene.add_argument("name")
    view = sub.add_parser("view", help="save or restore camera orientation in this session")
    view.add_argument("operation", choices=["mark", "restore"])
    view.add_argument("name")
    view.add_argument("--look", default="IA_MouseLook")
    view.add_argument("--pitch-sign", type=experiments.pitch_sign, default=-1)
    view.add_argument("--target")
    session = sub.add_parser("session", help="inspect or finish a dedicated benchmark")
    session.add_argument("operation", choices=["show", "finish", "configure"])
    session.add_argument("--output-dir", type=Path)
    fixture = sub.add_parser("fixture", allow_abbrev=False, help="activate a multiplayer test fixture listed by describe --peers")
    fixture.add_argument("name", choices=["duel", "race"])
    fixture.add_argument("--allow-setup", action="store_true", required=True, help="authorize fixture activation")
    metrics = sub.add_parser("metrics", allow_abbrev=False, help="session or workspace counters")
    metrics.add_argument("--scope", choices=("session", "workspace"), default="session",
                         help="workspace covers all live PIDs and works before launch")
    metrics.add_argument("operation", choices=["start", "show", "stop"])
    metrics.add_argument("--reset", action="store_true", help="start fresh even if counters are active (start only)")
    metrics.add_argument("--budget-rounds", type=int, help="display remaining tagged rounds (start only)")
    metrics.add_argument("--through-round", type=int, help="actual outer calls through this command, including waits")
    metrics.add_argument("--budget-frames", type=int, help="display remaining captures including tiles (start only)")
    sub.add_parser("bookmark", help="save position for debug setup").add_argument("file", type=Path)
    find_options(sub.add_parser("find", allow_abbrev=False, help="search visible mesh components by bounds distance"))
    tp = sub.add_parser("tp", help="Debug setup only. " + scenarios.SETUP_ADVICE)
    dest = tp.add_mutually_exclusive_group(required=True)
    dest.add_argument("file", nargs="?", type=Path)
    dest.add_argument("--stand", help="live find handle or quoted @(find ...)")
    tp.add_argument("--offset", type=float, help="extra horizontal clearance in cm, default 100")
    tp.add_argument("--face", action=argparse.BooleanOptionalAction, help="aim control rotation at bounds (default)")
    read = sub.add_parser("read", epilog=SUBJECT_HELP)
    read.add_argument("actor", nargs="?", help="p1 for current player or a target token")
    read.add_argument("fields", nargs="?", help="e.g. pos,velocity,grounded,camera,events")
    read.add_argument("--since")
    peer_option(read)
    compare = sub.add_parser("compare", help="multiplayer: one state path on every machine, and why one differs")
    compare.epilog = SUBJECT_HELP + " Dropped calls here include recent Play history. Use a trial for run diagnostics."
    compare.add_argument("paths", nargs="+", metavar="PATH",
                         help="such as 'pawn(@c2):Health', or '@c1/ps(@c2):Score' for one machine")
    compare.add_argument("--seconds", type=float, default=0, help="watch up to 10 s and report first changes")
    nearby = sub.add_parser("nearby", epilog=SUBJECT_HELP)
    nearby.add_argument("--cm", type=float, help="how far to look, 1 to 100000 (default 1000 for actors)")
    nearby.add_argument("--limit", type=int, metavar="N",
                        help="actors in the reply, 1..15 (default 5), or instances, 1..64 (default 8), nearest first")
    nearby.add_argument("--instances", metavar="MESH",
                        help="list the nearest instances of an instanced mesh: a find handle or a quoted @(find ...)")
    nearby.add_argument("--class", dest="kind", default="")
    peer_option(nearby)
    sub.add_parser("object").add_argument("actor")
    read_state = sub.add_parser("state", help="read game state by path, such as ps:Score")
    read_state.add_argument("paths", nargs="+", metavar="SUBJECT:PROPERTY",
                            help="up to 16 paths. Subjects: pawn, pc, ps, gs, gm, gi, a handle or actor(NAME)")
    program = sub.add_parser("plan", help="run one bounded batch in Unreal",
                             description="Run the full plan in Unreal by default. Stop at the first failed step.")
    program.add_argument("--validate", action="store_true", help="check sequential plan syntax offline without sending input")
    program.add_argument("steps", help="semicolon-separated commands, abort on first unmet step")
    program.add_argument("--guarded", action="store_true", help="use probe movement and cursor guards")
    program.add_argument("--timeout", type=positive_distance, default=30)
    program.add_argument("--watch", type=watch_id, help="guard all input against mesh loss")
    program.add_argument("--target", help="require an earlier describe target")
    runner = program.add_mutually_exclusive_group()
    runner.add_argument("--client", dest="engine", action="store_false",
                        help="run steps individually in Python for compatibility (no await)")
    # Keep existing scripts working without advertising a redundant switch.
    runner.add_argument("--engine", dest="engine", action="store_true", help=argparse.SUPPRESS)
    program.set_defaults(engine=True)
    program.add_argument("--open", action="store_true", help="print the picture paths in the reply, not only their count")
    program.add_argument("--profile", action="store_true", help="include transport and timing metrics")
    program.add_argument("--save", type=Path, help="write full receipt to a new file")
    program.add_argument("--art", action="store_true", help="observe player mesh, montage and pre-existing pawn FX callbacks")
    program.add_argument("--surface", metavar="MESH", help="list material parameters on a find handle or player")
    program.add_argument("--slot", type=int, help="zero-based --surface material slot (default 0)")
    program.add_argument("--params", help="compare up to eight comma-separated --surface parameter names")
    program.add_argument("--art-owner", metavar="HANDLE", help="observe FX on this nearby actor alongside player animation")
    program.add_argument("--art-fx", metavar="NAME", help="filter FX by component or system name substring (implies --art)")
    program.add_argument("--pose", metavar="NAMES", help="sample 1-4 comma-separated player bone or socket names after pose finalization (implies --art)")
    program.add_argument("--pose-space", choices=["player", "world"], help="basis for --pose positions (default player; requires --pose)")
    program.add_argument("--attachment", metavar="COMPONENT", help="measure this FX-owner component's separation from the first --pose point (requires --pose)")
    program.set_defaults(probe=False)
    probe = sub.add_parser("probe", help="bounded key experiments with movement and cursor guards")
    probe.add_argument("keys", nargs="+", help="UE key names, ScrollUp*5 or ScrollDown*3")
    probe.add_argument("--aim", help="aim via Enhanced Input at a live actor or mesh handle")
    probe.add_argument("--look", default="IA_MouseLook")
    probe.add_argument("--pitch-sign", "--pitch", dest="pitch", type=experiments.pitch_sign, default=-1)
    probe.add_argument("--pitch-deg", type=float)
    probe.add_argument("--hud-diff", action="store_true")
    probe.add_argument("--ocr-region", choices=experiments.OCR_REGIONS, help="OCR only this half of each captured HUD")
    probe.add_argument("--ocr", action="store_true", help="capture each key result and compare local Windows OCR labels")
    probe.add_argument("--fallback-shot", action="store_true", help="one viewport shot if the last HUD sample is empty")
    experiments.duration_options(probe, probe=True)
    probe.add_argument("--interval", type=float, default=.3)
    probe.add_argument("--settle", choices=["auto", "fixed"], default="auto")
    probe.add_argument("--max-settle", type=float, default=1.2)
    probe.add_argument("--shots", action="store_true")
    probe.add_argument("--width", type=int, default=800)
    probe.add_argument("--target")
    probe.add_argument("--timeout", type=positive_distance, default=30)
    probe.add_argument("--save", type=Path)
    probe.set_defaults(engine=True, probe=True, watch=None)
    for batch in (program, probe):
        batch.add_argument("--delta", choices=("compact", "gameplay", "full", "off"), default="compact")
        batch.add_argument("--no-save", action="store_true")
        batch.add_argument("--sheet", choices=["2x2", "none"],
                           help="2x2 joins the shots. Two or more shots of a plan are joined without it; none keeps files")
        batch.add_argument("--crop", help="left,top,right,bottom in 0..1, or auto around the player and bound effects (plan only, turns on --art); requires --sheet 2x2")
        batch.add_argument("--context", action="store_true", help="include full uncropped context tile within 4-tile limit (requires --crop)")
    awaiting = sub.add_parser("await", help="inside a default UE plan only")
    awaiting.add_argument("kind", choices=("mesh", "stable", "fx", "montage"))
    awaiting.add_argument("selector", nargs="?")
    awaiting.add_argument("--timeout", type=positive_distance, default=3)
    awaiting.add_argument("--quiet", type=positive_distance, default=.12)
    track = sub.add_parser("track", help="pick one mesh and watch it")
    track.add_argument("filter", nargs="?", default="")
    track.add_argument("--under-crosshair", action="store_true", help="bind a unique projected center match")
    track.add_argument("--mesh", default="")
    track.add_argument("--last", action="store_true", help="most recently observed mesh appearance")
    sub.add_parser("visuals", help="recent live mesh changes").add_argument("--new", action="store_true")
    shape = sub.add_parser("shape")
    shape.add_argument("watch", nargs="?")
    shape.add_argument("--silhouette", action="store_true", help="24x10 projected vertex envelope")
    shape.add_argument("--check", "--objective", action="append", default=[])
    shape.add_argument("--fine", action="store_true", help="48x20 sampled envelope")
    shape.add_argument("--reference", choices=("reset", "object"), help="replace watch projection with fixed or object-relative axes")
    shape.add_argument("--mark")
    shape.add_argument("--compare")
    surfaces = sub.add_parser("surfaces", help="search mesh materials. Use describe for actor reports and adapters")
    surfaces.add_argument("filter", nargs="?", default="")
    surfaces.add_argument("--mesh", default="")
    sub.add_parser("wait").add_argument("seconds", type=float)
    shot = sub.add_parser("shot", help="capture game viewport PNG")
    shot.add_argument("label", nargs="?")
    shot.add_argument("--output", type=Path, help="save the capture to a new .png file")
    shot.add_argument("--width", type=int, help="max output width, 64 to 4096")
    shot.add_argument("--no-hud", dest="hud", action="store_false", help="mute the Slate game layer only. Canvas HUD remains visible")
    peer_option(shot)
    stroke = sub.add_parser("stroke")
    stroke.add_argument("path", help="dx,dy,ticks/dx,dy,ticks")
    stroke.add_argument("--total", action="store_true", help="dx,dy of each segment are its whole distance, not per tick")
    stroke.add_argument("--hold", help="primary digital button, e.g. LeftMouseButton. Use --overlay for LeftShift")
    stroke.add_argument("--overlay", action="append", default=[], metavar="START:KEY:TICKS[:X:Y]",
                        help="zero-based, tick-based stroke only. Example: --hold LeftMouseButton --overlay 0:LeftShift:8 for an 8-tick drag")
    stroke.add_argument("--timeout", type=float, default=10)
    mouse = sub.add_parser("mouse")
    mouse.add_argument("x", type=float)
    mouse.add_argument("y", type=float)
    mouse.add_argument("--hold")
    sub.add_parser("errors", help="distinct log errors since Play started, while live access is on")
    ui = sub.add_parser("ui", help="list, click, type, scroll and navigate the game's menus")
    peer_option(ui)
    menu = ui.add_subparsers(dest="ui_action")
    press = menu.add_parser("click")
    press.add_argument("widget", help="id from ui, or a label or name. A scroll box scrolls to it first")
    press.add_argument("--at", type=float, help="slider only: fraction of the track, 0 to 1")
    typed = menu.add_parser("type")
    typed.add_argument("widget")
    typed.add_argument("text", help="up to 128 printable characters. Put -- before a value that starts with -")
    typed.add_argument("--commit", action="store_true", help="press Enter afterwards")
    scrolled = menu.add_parser("scroll")
    scrolled.add_argument("widget")
    scrolled.add_argument("amount", type=int, help="wheel notches, -50 to 50. Positive moves toward the end")
    menu.add_parser("key").add_argument("key", help="Up Down Left Right Tab Enter Space, or a gamepad DPad or FaceButton")
    click = sub.add_parser("click")
    click.add_argument("button")
    inputs = sub.add_parser("inputs", help="schedule simultaneous gameplay controls in simulation ticks",
                            description=INPUT_TIMING, epilog="Buttons " + ", ".join(sorted(INPUT_BUTTONS)) +
                            ". Axes " + ", ".join(sorted(PAD_AXES)) +
                            ". Sticks accept [-1,1], triggers [0,1]. Digital triggers are unsupported.")
    inputs.allow_abbrev = False
    inputs.add_argument("--ticks", type=int, required=True, help="total simulation ticks, 1..300")
    inputs.add_argument("--axis", action="append", default=[], metavar="KEY=VALUE[@START+DURATION]")
    inputs.add_argument("--button", action="append", default=[], metavar="KEY[@START+DURATION]")
    inputs.add_argument("--timeout", type=float, default=10)
    key = sub.add_parser("key")
    key.add_argument("key")
    key.add_argument("--scroll", type=int, metavar="NOTCHES",
                     help="hold the key while the wheel turns 1 to 16 notches, positive up and negative down")
    walk = sub.add_parser("walk", help="walk to a place and face it")
    walk.add_argument("--at", type=experiments.point3, required=True, help="X,Y,Z in centimetres, also without --at")
    walk.add_argument("--range", type=positive_distance, default=100, help="stop this many cm short, horizontally")
    walk.add_argument("--nav", action="store_true")
    walk.add_argument("--move", default="IA_Move")
    walk.add_argument("--look", default="IA_MouseLook")
    walk.add_argument("--pitch-sign", "--pitch", dest="pitch", type=experiments.pitch_sign, default=-1)
    walk.add_argument("--timeout", type=lambda s: float(s.removesuffix("s")), default=10)
    plan = sub.add_parser("traverse", help="optional running jump, aim, approach and interact")
    plan.add_argument("actor")
    plan.add_argument("--nav", action="store_true")
    plan.add_argument("--move", default="IA_Move")
    plan.add_argument("--look", default="IA_MouseLook")
    launch = plan.add_mutually_exclusive_group()
    launch.add_argument("--jump", metavar="ACTION")
    launch.add_argument("--jump-key")
    plan.add_argument("--range", type=float, default=0, help="horizontal cm, zero for aim only")
    plan.add_argument("--degrees", type=float, default=2)
    plan.add_argument("--pitch-sign", "--pitch", dest="pitch", type=experiments.pitch_sign, default=-1)
    plan.add_argument("--pitch-deg", type=float)
    plan.add_argument("--point", type=experiments.anchor)
    plan.add_argument("--bookmark", help=argparse.SUPPRESS)
    plan.add_argument("--restore-view", action="store_true")
    plan.add_argument("--fill", type=float)
    plan.add_argument("--look-only", action="store_true", help="frame without movement input")
    plan.add_argument("--margin", type=float, default=.025)
    plan.add_argument("--avoid-hud", action="store_true")
    plan.add_argument("--avoid-pawn", action="store_true")
    plan.add_argument("--instance-at", type=experiments.point3, help=argparse.SUPPRESS)
    plan.add_argument("--allow-miss", action="store_true", help="permit input when cover blocks the target")
    plan.add_argument("--require-hit", action="store_true", help="require a camera Visibility hit before use")
    plan.add_argument("--offset", type=float, default=0, help="vertical aim offset in cm")
    plan.add_argument("--at", type=experiments.point3, help=argparse.SUPPRESS)    # aim --at
    plan.add_argument("--instance", type=experiments.instance_index, help=argparse.SUPPRESS)    # aim --instance
    interaction = plan.add_mutually_exclusive_group()
    interaction.add_argument("--use", metavar="ACTION")
    interaction.add_argument("--key")
    outcome = plan.add_mutually_exclusive_group()
    outcome.add_argument("--shift", type=positive_distance, default=0, help="require horizontal target motion in cm")
    outcome.add_argument("--flag", default="", help="require target flag false to true")
    for cmd in (key, plan, mouse):
        experiments.duration_options(cmd)
        cmd.add_argument("--timeout", type=lambda s: float(s.removesuffix("s")), default=10)
    sub.add_parser("collect").add_argument("id")
    saved = sub.add_parser("receipt", help="inspect a saved plan or case offline")
    saved.add_argument("view", choices=("show", "motion", "changes", "errors"))
    saved.add_argument("file", help="receipt JSON file or full plan ID")
    sub.add_parser("pictures", help="paths of a plan's pictures").add_argument("plan", nargs="?")
    jump_cmd = sub.add_parser("jump")
    action = sub.add_parser("do")
    action.add_argument("action", help="action name or handle")
    experiments.duration_options(stroke, None)
    experiments.duration_options(jump_cmd, None)
    duration = experiments.duration_options(action)
    duration.add_argument("--tap", action="store_true", help="one tick (default)")
    action.add_argument("--until", help="stop early or keep observing after release")
    action.add_argument("--value", default="1", help="comma-separated components, e.g. --value=0,1")
    wait = sub.add_parser("until")
    wait.add_argument("until", nargs="?")
    wait.add_argument("--field")
    wait.add_argument("--op", choices=["lt", "le", "eq", "ne", "gt", "ge"])
    wait.add_argument("--value")
    stroke.add_argument("--restore-view", action="store_true", help="recover pre-stroke orientation without a mesh watch")
    stroke.add_argument("--look", default="IA_MouseLook")
    stroke.add_argument("--pitch-sign", type=experiments.pitch_sign, default=-1,
                        help="restore-view look action only (default -1). Raw stroke deltas are unchanged")
    for cmd in (key, mouse, stroke, action):
        cmd.add_argument("--observe", action="store_true", help="run in a guarded batch and report visual changes")
    for cmd in (jump_cmd, action, wait, key, plan, click, mouse, stroke, inputs):
        cmd.add_argument("--id")
        cmd.add_argument("--target", help="require this exact target token")
    for cmd in (action, wait, jump_cmd):
        cmd.add_argument("--timeout", type=lambda s: float(s.removesuffix("s")))
    observe = sub.choices["observe"]
    observe.formatter_class = argparse.RawDescriptionHelpFormatter
    observe.epilog = INVESTIGATE + "\n" + OUTPUT_HELP
    for name in ("plan", "case", "collect"):
        sub.choices[name].epilog = OUTPUT_HELP
    for name in ("plan", "case", "observe", "collect", "describe"):
        sub.choices[name].add_argument("--brief", action="store_true", help="show a compact evidence summary")
    for name in ("plan","observe","case"):
        item = sub.choices[name]
        item.add_argument("--preflight", action="store_true", help="check live bindings without input")
        if name != "plan":
            item.add_argument("--validate", action="store_true", help="check syntax offline")
        if name != "case":
            item.add_argument("--state", action="append", default=[], metavar="PATH", help="repeat for each trial value")
            item.add_argument("--compare-peers", action="store_true", help="read each state on all distinct machines")
            item.add_argument("--settle", type=float, help="host seconds to observe after input, 0 or .01 to 4")
    peer_option(sub.choices["observe"])
    parser.epilog = textwrap.fill("All commands: " + ", ".join(name for name in sub.choices if name not in experiments.FROZEN),
                                  79, break_on_hyphens=False)
    return parser


def probe_steps(args, parser):
    if not (.01 <= args.interval <= 4 and .01 <= args.max_settle <= 4 and
            1 <= args.ticks <= 300 and 64 <= args.width <= 4096):
        parser.error("probe bounds: 0.01..4 seconds, 1..300 ticks, width 64..4096")
    if args.hold is not None and not .01 <= args.hold <= 5:
        parser.error("hold must be .01..5 simulation seconds")
    if args.ocr and not args.fallback_shot:
        args.shots = True
    if args.fallback_shot and (not args.hud_diff or args.shots or args.sheet):
        parser.error("--fallback-shot requires --hud-diff without other shots")
    if args.pitch_deg is not None and not args.aim:
        parser.error("--pitch-deg requires --aim")
    steps = ["read hud"] if args.hud_diff else []
    if args.aim:
        if not all(re.fullmatch(r"[A-Za-z0-9_-]+", s) for s in (args.aim, args.look)):
            parser.error("use a live handle and look action name")
        steps.append(f"traverse {args.aim} --look {args.look} --pitch {args.pitch}")
        if args.pitch_deg is not None:
            steps[-1] += f" --pitch-deg {args.pitch_deg}"
    for item in args.keys:
        match = re.fullmatch(r"((?:Mouse)?Scroll(?:Up|Down))(?:[*x]([1-9]|10))?", item)
        if match:
            key = match[1].removeprefix("Mouse")
            steps.extend(["key Mouse" + key] * int(match[2] or 1))
        elif re.fullmatch(r"(?:[A-Za-z]+\+){0,3}[A-Za-z0-9_]{1,64}", item):
            steps.append(f"key {item} --ticks {args.ticks}")
        else:
            parser.error("use individual key names or ScrollUp*5")
        steps.append(f"wait {args.interval}")
        if args.hud_diff:
            steps.append("read hud")
        if args.shots or args.sheet:
            steps.append(f"shot {item} --width {args.width}")
    return "; ".join(steps)


def joined_points(argv):
    """--at with its numbers as one word. PowerShell splits X,Y,Z, and argparse reads -100,0,0 as an option."""
    out, i = [], 0
    while i < len(argv):
        word = argv[i]
        i += 1
        if word == "walk" and i < len(argv) and re.fullmatch(r"-?[0-9.][0-9.,eE+-]*", argv[i]):
            out.append(word)
            word = "--at"    # walk X,Y,Z is walk --at X,Y,Z.
        if word not in ("--at", "--instance-at"):
            out.append(word)
            continue
        numbers = []
        while i < len(argv) and re.fullmatch(r"-?[0-9.][0-9.,eE+-]*", argv[i]):
            numbers.append(argv[i].strip(","))
            i += 1
        out.append(word + "=" + ",".join(numbers) if numbers else word)
    return out


def parse(argv=None):
    parser = _parser()
    argv = joined_points(list(sys.argv[1:] if argv is None else argv))
    json_mode, text_mode = "--json" in argv, "--text" in argv
    if json_mode and text_mode:
        parser.error("choose --text or --json")
    plain = [s for s in argv if s not in ("--text", "--json", "--profile")]
    command = next((i for i, word in enumerate(plain) if not word.startswith("-")
                    and (not i or plain[i-1] not in ("--pid", "--world", "--round"))), len(plain))
    name = plain[command] if command < len(plain) else None
    if name == "inputs" and any(sum(w.split("=")[0] == opt for w in plain) > 1
                                for opt in ("--ticks", "--timeout", "--target", "--id")):
        parser.error("repeat only --axis and --button in inputs")
    if name == "inputs" and any(w.split("=")[0] == "--seconds" for w in plain):
        parser.error(INPUT_TIMING)
    if name in PLAN_ONLY and name not in parser.commands:
        parser.error(f"{name} is a step inside a plan: plan '{name} …'")
    if name == "plan" and "--allow-setup" in plain[command+1:]:
        parser.error("only case takes --allow-setup. In a plan write the step itself: plan 'setup place …'")
    if plain[command:command+1] == ["gesture"] and any(w.split("=")[0] == "--at" for w in plain):
        parser.error("gesture needs a mesh. Use a plan: aim --at X,Y,Z; stroke DX,DY,TICKS --hold KEY")
    if plain[command:command+1] == ["find"] and command+1 < len(plain) and not plain[command+1].startswith("-"):
        parser.error("use find --name TEXT or find --material TEXT for surfaces")
    args = parser.parse_args(plain)
    if args.cmd == "inputs":
        try:
            args.controls = input_schedule(args)
        except ValueError as error:
            parser.error(str(error))
    brief = getattr(args, "brief", False)
    if args.cmd in ("stroke", "mouse", "gesture") and args.hold and re.search(r"[+,\s]", args.hold):
        parser.error(DRAG_HINT)
    if args.cmd == "walk":    # A traverse to a place that stops 100 cm short, unless --range says otherwise.
        at = plain.index("walk")
        args = parser.parse_args([*plain[:at], "traverse", "@point", "--range", "100", *plain[at + 1:]])
    if getattr(args, "benchmark_ready", None) is not None and (
            not args.benchmark_ready or not args.pid or args.peers or args.include or args.ocr or args.ocr_region or text_mode):
        parser.error("--benchmark-ready requires a project, --pid and a plain JSON describe")
    args.world = args.world or os.getenv("PAWNWIRE_WORLD") or None
    args.profile = "--profile" in argv
    if args.cmd == "session" and (args.operation == "configure") != bool(args.output_dir):
        parser.error("use session configure --output-dir PATH")
    if getattr(args, "ocr_region", None):
        args.ocr = True
    if args.cmd in ("describe", "discover") and args.ocr:
        if args.cmd == "describe":
            if args.peers:
                parser.error("HUD OCR requires single-player PIE")
            args.include = "hud"
        elif args.mark or args.compare or (args.include and "hud" not in args.include.split(",")):
            parser.error("discover OCR requires hud and cannot be part of a state comparison")
    if getattr(args, "hold_s", None) is not None:
        if not .01 <= args.hold_s <= 5:
            parser.error("--seconds requires .01..5 simulation seconds")
    if args.cmd in ("do", "until") and args.timeout is None:
        args.timeout = max(5, (getattr(args, "hold_s", None) or 0) + 1)
    if getattr(args, "ticks", None) is not None:
        limit = 1800 if args.cmd in ("do", "jump") else 300
        if not 1 <= args.ticks <= limit:
            parser.error(f"--ticks requires 1..{limit}")
    if args.cmd in ("scene", "view"):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", args.name):
            parser.error("invalid mark name")
        if args.cmd == "view" and args.operation == "restore":
            restored = parse(["traverse", "@view", "--restore-view", "--bookmark", args.name,
                              "--look", args.look, "--pitch-sign", str(args.pitch_sign), "--degrees", ".35"])
            restored.pid, restored.round_id = args.pid, args.round_id
            restored.target, restored.world, restored.profile = args.target, args.world, args.profile
            restored.json = json_mode or not text_mode
            return restored
    if args.cmd in ("observe","plan","case") and args.preflight and args.validate:
        parser.error("choose --preflight or --validate")
    if args.cmd in ("observe","plan"):
        args.investigate = bool(args.state or args.compare_peers or args.settle is not None)
        if args.settle is None:
            args.settle = 0
        if args.settle != 0 and not .01 <= args.settle <= 4:
            parser.error("--settle requires 0 or .01 to 4 seconds")
        if args.cmd=="observe" and args.trial is None and (args.investigate or args.peer or args.validate or args.preflight):
            parser.error("investigation options require --trial")
        if args.cmd=="plan" and (args.investigate or args.preflight) and not args.steps.strip().startswith("parallel "):
            parser.error("use observe --trial for single-player investigations")
    if args.cmd == "observe" and args.trial is not None:
        config = evidence.options(args)
        if args.actor and not re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", args.actor):
            parser.error("invalid actor handle")
        for part in args.trial.split(";"):
            if not re.match(r"^\s*(key|mouse|do|stroke|wait)\s", part):
                parser.error("trial accepts key, mouse, do, stroke and wait only")
        sample = "observe --mark trial --include " + config["include"]
        if args.actor:
            sample += " --actor " + args.actor
        if args.report:
            sample += " --report " + args.report
        if args.peer:
            if not re.fullmatch(r"@c[1-4]",args.peer) or args.actor or args.report or args.include or re.search(r"[{}|]",args.trial):
                parser.error("peer trial needs a single seat @cN and --state instead of observation providers")
            trial = parser.parse_args(["plan", "parallel { "+args.peer+" ["+args.trial+"] }"])
        else:
            if args.compare_peers:
                parser.error("--compare-peers requires --peer")
            if len(args.state)>16 or any(not scenarios.is_path(p) or not re.fullmatch(r"[\w.:@()/#\[\]-]+",p) for p in args.state):
                parser.error("expected up to 16 state paths")
            # A bind fails the batch if its value disappears after compilation.
            before = [f"bind baseline{i} {path}" for i,path in enumerate(args.state)]
            after = ["state "+" ".join(args.state)] if args.state else []
            settle = [f"wait {args.settle}"] if args.settle else []
            steps = [sample,*before,args.trial,*settle,*after,"observe --compare trial"]
            trial = parser.parse_args(["plan", "--guarded", "; ".join(steps)])
        trial.preflight,trial.validate = args.preflight,args.validate
        trial.state,trial.compare_peers,trial.settle=args.state,args.compare_peers,args.settle
        trial.investigate=bool(args.peer or args.investigate)
        brief = brief or (trial.investigate and not json_mode)
        trial.pid, trial.world, trial.round_id = args.pid, args.world, args.round_id
        trial.profile, trial.workflow = args.profile, "observation_trial"
        args = trial
    if getattr(args, "observe", False) or (args.cmd == "stroke" and args.restore_view):
        if args.id or not .1 <= args.timeout <= 120:
            parser.error("observed inputs use a batch ID and a timeout of .1..120 seconds")
        if args.cmd == "do" and (args.until or args.action.startswith("@")):
            parser.error("observed do requires an action without --until")
        direct = args
        args = parser.parse_args(["plan", "input", "--delta", "full", "--no-save"])
        args.pid, args.world, args.round_id = direct.pid, direct.world, direct.round_id
        args.profile, args.target, args.timeout = direct.profile, direct.target, direct.timeout
        args.guarded = True
        args.direct = direct
        direct.profile = False
        direct.id = uuid.uuid4().hex
        direct.json = False
        direct.observe = False
        if direct.cmd == "stroke" and direct.restore_view:
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", direct.look):
                parser.error("invalid look action")
            args.steps += f"; traverse @view --restore-view --degrees .35 --look {direct.look} --pitch-sign {direct.pitch_sign}"
        args.steps += "; wait .25"
    if args.cmd in ("experiment", "explore", "gesture", "aim", "frame"):
        if (not args.watch and getattr(args, "mesh", None) is None and getattr(args, "filter", None) is None
                and getattr(args, "at", None) is None):
            parser.error("name one target: FILTER, --mesh HANDLE or --watch WATCH" +
                         (", or a place with --at X,Y,Z" if args.cmd == "aim" else ""))
        if args.cmd == "gesture":
            try:
                stroke_values(args.drag)
            except (WireError, ValueError, OverflowError) as error:
                parser.error(f"invalid --drag, expected dx,dy,ticks with 1 to 300 ticks total ({error})")
        args.workflow = args.cmd
        args.guarded = args.cmd in ("experiment", "explore", "gesture")
        args.steps = experiments.compile_steps(args, parser)
        args.cmd = "plan"
    if args.cmd == "probe":
        args.steps = probe_steps(args, parser)
        args.cmd = "plan"
    if getattr(args, "no_save", False) and args.save:
        parser.error("choose --save or --no-save")
    if hasattr(args, "id") and args.id is None:
        args.id = uuid.uuid4().hex
    args.full_json = json_mode    # Asked for, not merely the default for this command.
    args.json = json_mode or (args.cmd not in ("find", "clip", "plan", "track", "shape", "mouse", "stroke", "key", "traverse", "nearby", "ui", "click", "object", "state", "errors", "shot", "pictures", "install", "update", "uninstall") and not text_mode)
    args.asked_json = json_mode
    args.brief = brief and not getattr(args, "preflight", False)
    if brief and not json_mode:
        args.json = False
    if args.cmd == "read" and args.actor in ("ui", "hud") and (args.fields or args.since):
        parser.error("read ui and read hud do not accept player fields or --since")
    if args.cmd == "shot" and args.width is not None and not 64 <= args.width <= 4096:
        parser.error("width must be 64..4096")
    if args.cmd == "tp":
        if args.stand is None and (args.face is not None or args.offset is not None):
            parser.error("--face and --offset require --stand")
        if args.offset is None:
            args.offset = 100
        if args.face is None:
            args.face = True
    if args.cmd == "track" and args.under_crosshair:
        if args.mesh or args.filter or args.last:
            parser.error("use one mesh selector")
        args.mesh = "@(find --screen-center)"
    if args.cmd == "track" and args.last:
        if args.mesh or args.filter:
            parser.error("--last cannot be combined with another selector")
        args.mesh = "@last"
    if args.cmd == "track" and args.mesh and args.filter:
        parser.error("use a filter or --mesh")
    if args.cmd == "nearby":
        most = 64 if args.instances is not None else 15
        if args.limit is not None and not 1 <= args.limit <= most:
            parser.error(f"--limit takes 1..{most}")
        if args.instances is not None and (args.kind or args.peer):
            parser.error("--instances lists one mesh of the one player's game, without --class or --peer")
    if args.cmd == "plan" and args.timeout > 120:
        parser.error("maximum plan duration is 120 seconds")
    if args.cmd == "traverse":
        if args.instance_at is not None and (args.instance is not None or args.at is not None or args.point):
            parser.error("choose one instance or point")
        if args.allow_miss and (args.require_hit or args.point == "occupied"):
            parser.error("--allow-miss conflicts with a required hit")
        if (args.actor == "@point") != (args.at is not None):
            parser.error("a place is aimed at with aim --at X,Y,Z")
        if args.at is not None and (args.jump or args.jump_key or args.use or args.key or args.fill
                                    or args.restore_view or args.point or args.require_hit or args.instance is not None):
            parser.error("a place takes no jump, key or outcome: aim --at turns to it and walk goes to it")
        if args.look_only and (not args.fill or args.range or args.jump or args.jump_key):
            parser.error("--look-only requires --fill without approach or jump")
        if args.pitch_deg is not None and not -89 <= args.pitch_deg <= 89:
            parser.error("pitch degrees must be -89..89")
        if args.bookmark and args.actor != "@view":
            parser.error("use view restore NAME")
        if args.actor == "@view" and not args.restore_view:
            parser.error("@view requires --restore-view")
        if args.restore_view and (args.key or args.use or args.jump or args.jump_key):
            parser.error("restore the view separately from a jump or interaction")
        if (args.point or (args.restore_view and args.actor != "@view") or args.fill is not None) and args.actor != "@watch":
            parser.error("watched traversal requires @watch")
        if (args.shift or args.flag) and not (args.use or args.key):
            parser.error("--shift and --flag require an interaction")
        if "--flag" in argv and not args.flag:
            parser.error("--flag requires a field name")
    if args.cmd == "key" and args.scroll is not None:
        if not 1 <= abs(args.scroll) <= 16 or args.ticks != 1 or args.hold_s is not None:
            parser.error("--scroll takes 1..16 notches, up or -down, without --ticks or --seconds")
    if args.cmd == "key":
        args.chord = args.key
        try:
            args.key, args.modifiers = key_chord(args.key)
        except ValueError as error:
            parser.error(str(error))
    if args.cmd == "until":
        if args.field and args.op and args.value and not args.until:
            op = {"lt": "<", "le": "<=", "gt": ">", "ge": ">=", "eq": "=", "ne": "!="}[args.op]
            args.until = args.field + op + args.value
        elif not args.until or args.field or args.op or args.value:
            parser.error("supply a condition or --field --op --value")
    return args


def approximate_dimensions(row):
    estimate = row.get("estimate") or {}
    values = [f"{k}={estimate[k]:g}" for k in ("width", "height", "bow") if k in estimate]
    return "approx(" + " ".join(values) + ")" if values else ""


def checkpoint(row, previous=None):
    parts = []
    if row.get("setup"):
        parts.append("setup=" + row["setup"])
    if "step" in row:
        parts.append(f"s{row['step']}")
    basis = (row.get("watch"), row.get("basis"), row.get("axis"))
    if previous and basis != tuple(previous.get(k) for k in ("watch", "basis", "axis")):
        previous = None
    if not previous:
        parts.extend(str(x) for x in basis if x)
        if "samples" in row and row.get("provider"):
            parts.append(f"provider={row['provider']} samples={row['samples']} envelope={row['envelope_available']}")
    if row.get("status") != "ok":
        parts.append(row["status"])
        if "check" in row:
            parts.append(row["check"])
        if "width" not in row and "height" not in row and "contour_quality" not in row:
            return " ".join(parts)
    def number(k):
        return f"{row[k]:.0f}" if row.get(k) is not None else "?"
    approx = approximate_dimensions(row)
    if approx:
        parts.append(approx)
    elif "width" in row or "height" in row or "contour_quality" not in row:
        parts.append(f"{number('width')}x{number('height')} bow={number('bow')}")
    if "tip0" in row:
        parts.append(f"tip={number('tip0')},{number('tip1')} mid={number('mid')}")
    if "angle_deg" in row:
        parts.append(f"deg={number('angle_deg')}")
    if previous:
        for key, label in (("width", "dw"), ("bow", "db"), ("height", "dh"), ("mid", "dm")):
            if row.get(key) is not None and previous.get(key) is not None:
                difference = row[key] - previous[key]
                if label in ("dw", "db") or abs(difference) >= .5:
                    parts.append(f"{label}={difference:+.0f}")
    if row.get("mark"):
        parts.insert(0, row["mark"])
    if "screen_bounds" in row:
        parts.append("screen=" + ",".join(f"{x:.3f}" for x in row["screen_bounds"]))
    for field in ("reference", "contour_quality"):
        if field in row:
            parts.append(f"{field}={row[field]}")
    for key in ("holes", "regions", "end0_cap", "end1_cap", "end0_angle", "end1_angle", "world_change", "change", "aspect", "bow_ratio", "symmetry", "taper", "concavity", "roughness"):
        if key in row:
            parts.append(f"{key}={row[key]:.3g}")
    if row.get("quality") == "stale":
        parts.append("stale")
    if any(x is None for x in row.get("profile", [])):
        parts.append("gaps")
    if row.get("stride", 1) > 1:
        parts.append(f"stride={row['stride']}")
    return "\n".join([" ".join(parts), *row.get("silhouette", [])])


def shift_drag(args):
    """A drag asked for with Shift as its button, alone, inside a plan or inside a gesture."""
    direct = getattr(args, "direct", args)
    if getattr(direct, "cmd", None) in ("stroke", "mouse"):
        return direct.hold in ("LeftShift", "RightShift")
    return bool(re.search(r"""\b(?:stroke|mouse|gesture)\b[^;]*--hold[= ]['"]?(?:Left|Right)Shift\b""",
                          getattr(args, "steps", "") or ""))


def off_target(row):
    """The camera is not on what was asked for. A target without collision is, though the crosshair test says not."""
    return row.get("visibility_target") is False and row.get("visibility_reason") != "target_no_collision"


# Why the crosshair test found something else than the target, where the host says so.
BEHIND = {
    "target_no_collision": "the target has no collision, so the crosshair test passes through it and cannot say what "
                           "stands in front. The camera is on the target; a shot says whether it shows.",
    "hit_behind_target": "nothing is in the way. The crosshair passes the target and visibility_hit lies behind it, "
                         "as through a ring or when collision is smaller than what is drawn.",
    "nothing_hit": "nothing solid is under the crosshair, the target's collision included.",
}


def tried_occupied(args):
    direct = getattr(args, "direct", args)
    if getattr(direct, "point", None) == "occupied":
        return True
    try:
        words = shlex.split((getattr(direct, "steps", "") or "").replace(";", " "))
    except ValueError:
        return True  # Do not recommend a retry for an unreadable plan.
    return "--point=occupied" in words or any(
        a == "--point" and b == "occupied" for a, b in zip(words, words[1:]))


def missed_aim(rows, args):
    """An aim or a gesture which ended on the middle of its mesh, with something else under the crosshair."""
    direct = getattr(args, "direct", args)
    name = getattr(direct, "workflow", None) or getattr(direct, "cmd", "")    # aim and gesture run as plans.
    steps = getattr(direct, "steps", "") or ""
    asked = name in ("aim", "gesture") or name == "plan" and re.search(r"(?:^|;)\s*(?:aim|gesture)\b", steps)
    return (bool(asked) and not tried_occupied(args)
            and any(r.get("visibility_target") is False and "camera_restored" not in r for r in rows))


# Said by the tool itself: the moment to ask is before the first input, and the guide's rule alone was read and passed over.
ASK_ADAPTER = ("No adapter here. Before more input, find how inspect or state reads each value that decides "
               "this task, including values your action will create. A number in a picture is not read. If one "
               "cannot be read, ask the user now about adding an adapter, and send no input until they answer.")
INPUT_ROWS = ("key", "inputs", "mouse", "stroke", "do", "jump", "traverse", "probe", "click")


def no_adapters(reply):
    """A catalog, of one player's game, with nothing of the project's own in it. The plugin leaves an empty list out."""
    return reply.get("status") == "ok" and not any(
        reply.get(key) for key in ("adapters", "reports", "adapter_errors", "multiplayer_pie"))


def adapters_here(names):
    """The line for a project that has adapters: they may cover something else than this task."""
    shown = ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")
    return (f"Adapters here: {shown}. If these, inspect and state do not read each value that decides this task, "
            "ask the user now about one more adapter.")


def adapter_moment(args, result):
    """Whether this reply is the first look at Play ("open") or a first input ("input"), or neither."""
    if args.full_json or getattr(args, "benchmark_ready", None) or result.get("multiplayer_pie"):
        return ""
    if args.cmd == "describe":
        return "open" if result.get("status") == "ok" else ""
    if args.cmd == "play":
        return "open" if args.play_action in ("start", "restart") and result.get("state") == "playing" else ""
    if args.cmd == "case":
        return ""
    done = result.get("status") in ("completed", "ok", "delivered", "matched", "landed", "aimed", "requested")
    if (args.cmd in ("key", "inputs", "mouse", "stroke", "do", "jump", "traverse", "click") or getattr(args, "ui_action", None)) and done:
        return "input"
    ran = {row.get("cmd") for row in result.get("rows", [])}
    # A motion row does not say what it did: follow and engage send input, the other motion steps only watch.
    moved = "motion" in ran and re.search(r"(?:^|;)\s*(?:motion\s+)?(?:follow|engage)\b", getattr(args, "steps", "") or "")
    return "input" if moved or ran.intersection(INPUT_ROWS) else ""


def adapter_note(args, result, ask, marks):
    """ASK_ADAPTER, at most once per Play session at each of the two moments, or at the first look only the adapters that
    the project has. ask sends one read request.

    A moment is marked before the game is asked, so "nothing to say" is remembered like the line itself.
    """
    moment = adapter_moment(args, result)
    if not moment:
        return ""
    try:
        world = str(args.world or result.get("world") or getattr(args, "observed_world", None) or "")
        if not re.fullmatch("[0-9A-Za-z_-]{1,64}", world):
            return ""    # Which Play session this is would itself have to be asked, so nothing is.
        mark = marks / f"{world}-{moment}"
        if mark.exists() or (args.cmd == "describe" and not may_ask(result)):
            return ""
        marks.mkdir(parents=True, exist_ok=True)
        mark.touch(exist_ok=False)
        forget_marks(marks, time.time() - 86400)
        state = result if args.cmd == "describe" else ask("describe")
        if not may_ask(state):
            return ""
        catalog = ask("adapters")
        if no_adapters(catalog) and not state.get("reports"):    # only describe names the reports
            return ASK_ADAPTER
        if moment != "open":
            return ""
        names = sorted({*(row["name"] for row in catalog.get("adapters", [])), *state.get("reports", [])})
        return adapters_here(names) if names else ""
    except (WireError, OSError, ValueError, KeyError, TypeError, AttributeError):
        return ""    # A prompt never fails the command that it follows.


def may_ask(state):
    """A describe reply of one player's running game that input can reach."""
    return state.get("status") == "ok" and bool(state.get("drive")) and not state.get("multiplayer_pie")


def forget_marks(marks, before):
    for old in [*marks.glob("*-open"), *marks.glob("*-input")]:
        try:
            if old.stat().st_mtime < before:
                old.unlink()
        except OSError:
            pass    # Another command removed it, or holds it.


def aimed(rows, args):
    """An aim which was asked for, ended on its mesh and moved nothing else afterwards."""
    ran = [r for r in rows if not r.get("skipped")]
    last = max((i for i, r in enumerate(ran) if r.get("cmd") == "traverse" and r.get("status") == "aimed"), default=None)
    if last is None or any(r.get("cmd") in (*INPUT_ROWS, "motion", "setup") for r in ran[last + 1:]):
        return False
    direct = getattr(args, "direct", args)
    name = getattr(direct, "workflow", None) or getattr(direct, "cmd", "")
    steps = getattr(direct, "steps", "") or ""
    return ((name == "aim" or name == "plan" and bool(re.search(r"(?:^|;)\s*aim\b", steps)))
            and not any(r.get("cmd") == "stroke" or off_target(r) for r in rows))


VIEW_ACTION = re.compile("move|look|turn|walk|camera", re.I)    # The project's own names for these.


def view_only(rows, args):
    """What to say after a plan whose only inputs turned the camera or walked, so that a whole action goes in one."""
    direct = getattr(args, "direct", args)
    workflow = getattr(direct, "workflow", None)
    if getattr(direct, "cmd", "") != "plan" or workflow not in (None, "aim"):
        return ""
    steps = getattr(direct, "steps", "") or ""
    sent = [r for r in rows if not r.get("skipped") and r.get("cmd") in (*INPUT_ROWS, "motion", "setup")]
    if not sent or any(r["cmd"] not in ("mouse", "traverse", "do") for r in sent):
        return ""
    if (re.search(r"(?:--hold|--key|--use|--jump(?:-key)?|--overlay)\b", steps)
            or not all(VIEW_ACTION.search(name) for name in re.findall(r"(?:^|;)\s*do\s+([^\s;]+)", steps))):
        return ""
    return ("Next time put aim in front of the action in one plan." if workflow == "aim" else
            "This plan only moved the view or walked: next time put these steps in front of the action in one plan.")


def still_stroke(args):
    """A stroke, alone or in a plan, whose path does not move at all."""
    direct = getattr(args, "direct", args)
    paths = [direct.path] if getattr(direct, "cmd", "") == "stroke" else re.findall(
        r"(?:^|;)\s*stroke\s+([^\s;]+)", getattr(direct, "steps", "") or "")
    try:
        return any(all(float(part) == 0 for segment in path.split("/") for part in segment.split(",")[:2]) for path in paths)
    except ValueError:
        return False


def lab_hint(result):
    conflicts = {
        "paused": "Check the pause owner in Unreal. Use resume only for a PawnWire hold.",
        "breakpoint": "Resolve the breakpoint in the Unreal debugger.",
        "requires_standalone": "Check that Play is single-player and standalone.",
        "lab_disabled": scenarios.LAB_ENABLE,
    }
    reasons = {
        "not_found": "Check the live target and the exact field or exposed action name.",
        "protected": "Use an eligible public field or explicitly exposed public action.",
        "read_only": "Use a writable field approved for Lab setup.",
        "type": "Check the supported scalar type and named arguments.",
        "range": "Check the permitted value range.",
        "policy": "Check Lab restrictions for this target and operation.",
    }
    # A batch header can repeat the status without the failed step's reason.
    for row in [*result.get("rows", []), *result.get("writes", []), result]:
        status = row.get("status")
        if status in ("set_refused", "invoke_refused"):
            reason = row.get("reason")
            if isinstance(reason, str) and reason in conflicts:
                return conflicts[reason]
            if isinstance(reason, str) and reason in reasons:
                return reasons[reason]
        elif isinstance(status, str) and status in conflicts:
            return conflicts[status]
    return ""


def diagnostic(result, args=None):
    if result.get("delivery") == "not_sent" and result.get("error") == "response_timeout":
        return "Hint: input was not sent. Check doctor --local and recheck the pinned world before retrying."
    if note := lab_hint(result):
        return f"Hint: {note} Check completed steps and current state before further input."
    if result.get("stop_reason") == "uncertain_effect" and result.get("recheck"):
        return f"Hint: uncertain motion, undo skipped. Recheck with {result['recheck']} and verify mode before more input."
    for sample in result.get("rows", []):
        if sample.get("fallback") and sample.get("ocr_region"):
            if sample.get("labels"):
                return ""
            return "Hint: OCR returned no text. Inspect the existing fallback frame."
    if result.get("status") == "ambiguous_mesh":
        return "Multiple meshes. Inspect visuals --new or surfaces FILTER, then pass a verified handle as --mesh HANDLE."
    if result.get("observation") == "no_observation" or result.get("status") == "no_observation":
        return "No visual observation yet. Use key KEY --observe, probe KEY --delta full or an engine plan for the next interaction."
    hints = {
        "setup_conflict": ("put setup steps before the first step that picks a mesh (aim, gesture, track, shape), "
                           "outside sample, and run the plan without --watch. To read the position later use read p1 pos,camera"),
        "placement_adjusted": ("the player was pushed clear of something and stands at actual. Later steps did not run. "
                               "Go on in a new plan or choose another point"),
        "watch_required": 'use shape WATCH --fine or plan --watch WATCH "shape --fine".',
        "stale_mesh": "refresh with find --material FILTER, verify the target, then track --mesh HANDLE.",
        "shape comparisons require an engine plan": 'use plan --watch WATCH "shape --mark base; wait .2; shape --compare base".',
        "missing baseline": 'define the mark first, e.g. plan --watch WATCH "shape --mark base; wait .2; shape --compare base".',
        "response_timeout": "check doctor --local. For pending input, collect ID before retrying.",
        "pipe_busy": "check doctor --local for a stale heartbeat or another client.",
        "pipe_denied": "check the editor and CLI are running in the same Windows logon session.",
        "invalid_stroke": "use gesture FILTER --hold KEY --drag=-2,0,8 for 8 ticks of (-2,0), or --mesh HANDLE as its target.",
        "invalid_mouse": "a mouse step takes -200 to 200 on each axis, not both 0. Split a longer turn into steps, or use aim.",
        "sudden_displacement": "if the game teleports on purpose, check the position and go on in a new plan without --guarded.",
        "look_ignored": "the view did not turn for this look action. Turn with mouse DX DY, then read p1 camera.",
        "hover_changed": "nothing was clicked: the widget lost hover or the mouse. Read ui again and try once more.",
        "view_stopped": "the view turned, then stopped short by error_deg: a pitch limit, or the game holds the camera. "
                        "Move first, or read p1 camera.",
        "window_minimized": "the Unreal window is minimized, so there is nothing to capture. Ask the user to restore it.",
        "jump_action_unavailable": "jump presses an Input Action named IA_Jump. Use do ACTION with this game's name for it, or key KEY.",
        "stroke_limit": "use --drag=-2,0,8 with 1 to 300 ticks total.",
    }
    rows = [result, *result.get("rows", [])]
    if result.get("status") == "invalid_search" and (getattr(args, "cm", None) or 0) > 100000:
        return "Hint: --cm takes 1 to 100000."
    if args is not None and "invalid_stroke" in (result.get("status"), result.get("error")) and still_stroke(args):
        return ("Hint: a stroke needs some movement. To hold a button and scroll without moving, give a tiny one, "
                "as 0.02,0,32.")
    for row in rows:
        if row.get("status") == "stale_or_missing_action" and row.get("role") == "look" and "look_actions" in row:
            names = ", ".join(row["look_actions"])
            way = f"This game has: {names}. Use --look NAME" if names else "No mapped action of this player turns the camera"
            return (f"Hint: no look action named {row.get('look')}. {way}. "
                    "Without one, turn with mouse DX DY, then read p1 camera.")
    if any(row.get("status") == "unsupported_key" for row in rows) and shift_drag(args):
        return "Hint: " + DRAG_HINT
    if any(row.get("status") == "aim_diverged" for row in rows):
        sign = next((row["suggested_pitch_sign"] for row in rows if row.get("suggested_pitch_sign") in (-1, 1)), None)
        option = f"--pitch-sign {int(sign)}" if sign else "--pitch-sign (-1 or 1)"
        return f"Hint: pitch moved away from target. Recheck the view and switch to {option} for aiming. Check completed steps before repeating input."
    for row in rows:
        reason = row.get("error") or row.get("status")
        if isinstance(reason, str) and reason in hints:
            return "Hint: " + hints[reason]
    reason = next((r["visibility_reason"] for r in rows if r.get("visibility_reason") in BEHIND), None)
    if reason:
        note = "Hint: " + BEHIND[reason]
        if reason == "hit_behind_target" and missed_aim(rows, args):
            note += " Aim again with --point occupied."
        return note
    if args is not None and missed_aim(rows, args):
        if any(r.get("visibility_reason") == "in_way" for r in rows):
            return "Hint: visibility_hit is in the way. Move, or aim at another part with --point occupied."
        return ("Hint: visibility_hit is in the way, or the middle of this mesh is empty, as in a ring. "
                "Aim again with --point occupied.")
    for row in rows:
        data = row.get("values")
        hud = data["hud"] if isinstance(data, dict) and "hud" in data else row.get("hud", row)
        if isinstance(hud, dict) and hud.get("labels") == [] and hud.get("canvas_observed") is False:
            return "HUD: 0 Slate labels (Canvas unobserved). Try discover --ocr or probe KEY --hud-diff --fallback-shot if capture is authorized."
    # A failed check says enough with retry_safe=0. JSON output is unchanged.
    if result.get("failure_receipt") and result.get("status") != "condition_failed":
        return "Hint: inspect completed steps and current state before retrying any input."
    if result.get("capture"):
        return f"Hint: reuse with capture show {result['capture']} or capture ocr {result['capture']}."
    return ""


def unsaid_receipt(receipt, result):
    """What a failed check's receipt adds to the status and step printed beside it."""
    known = {"reason": result.get("status"), "failed_step": result.get("step"),
             "last_completed": receipt.get("completed_steps"), "state": "unverified"}
    return {k: v for k, v in receipt.items() if k not in known or v != known[k]}


# What a step says when the thing it looks or waits for is not there. --optional turns these into none or gone.
ABSENT = ("probe_unavailable", "unknown_state", "event_timeout", "wait_timeout", "mesh_unavailable", "unstable",
          "state_unavailable", "stale_watch", "stale_mesh", "stale_actor", "stale_handle", "stale_instance",
          "mesh_gone", "mesh_hidden")


def gesture_example(rows, args):
    """Only repeat a plain, successful drag with a single known watch. No inferred buttons."""
    strokes = [r for r in rows if r.get("cmd") == "stroke" and not r.get("skipped")]
    if any(r.get("cmd") == "setup" or r.get("release_unavailable") for r in rows):
        return ""
    if len(strokes) != 1 or strokes[0].get("status") not in ("delivered", "completed"):
        return ""
    watched = [r for r in rows if r.get("cmd") in ("track", "shape") and not r.get("skipped")]
    if not watched or rows.index(watched[0]) >= rows.index(strokes[0]):
        return ""
    watch = watched[0].get("watch")
    if not isinstance(watch, str) or any(r.get("watch") != watch or r.get("status") != "ok" for r in watched):
        return ""
    if not re.fullmatch(r"w(?:[0-9A-Fa-f]{8}-)?[0-9]+", watch):
        return ""
    commands = [s.strip() for s in (getattr(args, "steps", "") or "").split(";")]
    drags = [s for s in commands if s.startswith("stroke ")]
    if len(drags) != 1 or any(s.startswith("gesture ") for s in commands):
        return ""
    match = re.fullmatch(r"stroke\s+([-+0-9.,/]+)\s+--hold[= ]([A-Za-z][A-Za-z0-9_]{0,95})", drags[0])
    if not match:
        return ""
    drag, key = match.groups()
    if key.lower() in ("leftshift", "rightshift"):
        return ""
    try:
        stroke_values(drag)
    except (WireError, ValueError, OverflowError):
        return ""
    return f"gesture --watch {watch} --hold {key} --drag={drag}"


def contextual_hint(result, args):
    if args.json or args.cmd == "shot" and result.get("status") == "ok":
        return ""      # The one-line shot reply already names its capture handle.
    if (args.cmd == "find" and args.fx is None and args.name and result.get("status") == "ok"
            and result.get("matches") == 0 and not result.get("incomplete")):
        if not any(getattr(args, key) for key in ("material", "physmat", "tag", "class", "screen", "changed")):
            return "0 name matches. For surfaces, replace --name with --material to search instance and base material names."
        return "0 meshes matched all filters. Try each filter separately."
    note = diagnostic(result, args)
    last = (result.get("rows") or [{}])[-1]
    if args.cmd == "plan" and result.get("status") in ABSENT and last.get("status") in ABSENT \
            and last.get("cmd") in ("adapter", "await_event", "track", "shape", "stable", "read", "state"):
        missed = f"Hint: --optional on step {last.get('step')} lets the plan go on when this is not there."
        return f"{note}\n{missed}" if note else missed
    if note:
        return note
    if result.get("status") == "completed":
        rows = result.get("rows", [])
        ahead = view_only(rows, args)
        if aimed(rows, args):
            return "Aimed: no picture is needed to check it." + (" " + ahead if ahead else "")
        if ahead:
            return "Hint: " + ahead
    if getattr(args, "workflow", None) or result.get("status") not in ("completed", "ok", "delivered"):
        return ""
    if args.cmd not in ("plan", "track", "stroke"):
        return ""
    rows = result.get("rows", [result])
    if result.get("cleanup") is not False and not result.get("partial"):
        if example := gesture_example(rows, args):
            return "Hint: for a future edit after checking the result, use " + example
    if any(r.get("cmd", args.cmd) == "stroke" and any(d.startswith("view ") for d in r.get("delta", []))
           for r in rows) and "--restore-view" not in getattr(args, "steps", ""):
        return "Hint: stroke moved the camera. Use stroke --restore-view for a future drag."
    if any(r.get("cmd", args.cmd) == "track" and r.get("basis") == "vertices" and r.get("watch")
           for r in rows) and not any(r.get("cmd") == "stroke" for r in rows):
        return "Hint: use gesture for one edit once you know the button and drag. Verify undo before experiments."
    return ""


def live_output(pid, result, args):
    output = render_result(pid, result, args)
    hint = contextual_hint(result, args)
    return output + "\n" + hint if hint else output


def _short(path):
    return str(path or "none").rsplit("/", 1)[-1].split(".", 1)[0]


def one_line(text):
    """Text with names from a game, where a line break in a name must not look like a line of PawnWire's own."""
    return re.sub(r"[\x00-\x1f\x7f\x85\u2028\u2029]", lambda found: f"\\u{ord(found[0]):04x}", text)


def _value(value):
    if isinstance(value, list) and value and all(v == value[0] for v in value):
        value = value[0]
    return value if isinstance(value, str) else json.dumps(value, separators=(",", ":"))


_GAPS = ("binding_lost", "scan_partial", "truncated", "more_fx", "more_at_close", "more_spawned", "no_render")
_SHOWN = {"owner", "scope", "fx_owner", "fx_class", "fx_filter", "animation_bound",
          "components", "events", "first_seen_at_close", "sim_s", "spawn_watch"}
INPUT = {"key", "inputs", "do", "mouse", "stroke", "traverse"}


def art_lines(art, rows=()):
    """Short text for an art receipt. The full object stays in --json and the saved receipt."""
    gaps = [key for key in _GAPS if art.get(key)]
    if not art.get("animation_bound"):
        gaps.append("animation_unbound")
    if not art.get("spawn_watch"):      # An older host, or too many effects to follow.
        gaps.append("spawns_untimed")
    head = "art owner=" + _short(art.get("owner"))
    for key, name in (("fx_owner", "fx_owner"), ("fx_filter", "filter")):
        if art.get(key):
            head += f" {name}={art[key]}"
    lines = [head + " coverage=" + (",".join(gaps) or "complete")]
    # An unknown field is printed, so a new native warning can never be hidden here.
    lines += [f"  {k}={_value(v)}" for k, v in art.items() if k not in _SHOWN and k not in _GAPS]
    effects = [row for row in art.get("components", []) if "active" in row]
    for row in effects:
        text = (f"  fx {row['component']} {_short(row.get('asset'))} on {row.get('parent')}/{row.get('socket')}"
                f" active={_value(row['active'])} scale={row.get('scale')}")
        if row.get("offset_cm"):
            text += f" offset_cm={_value(row['offset_cm'])}"
        if not row.get("visible_flag", True):
            text += " HIDDEN"
        lines.append(text)
    if not effects:
        spawned = any(event["event"] == "first_seen" for event in art.get("events", []))
        lines.append("  fx none bound at arm" + ("" if spawned else ", none became active during the plan")
                     if art.get("spawn_watch") else "  fx none bound at arm, so effect timing is unknown")
    timeline = []
    if art.get("sim_s") is not None:      # Put inputs on the same clock as the events.
        # A row's sim_s is when the step ended. The press is what events should follow.
        timeline = [(round((row.get("press_sim_s", row.get("sim_s")) - art["sim_s"]) * 1000),
                     f"input {row['cmd']} step {row.get('step')}")
                    for row in rows if row.get("cmd") in INPUT and row.get("sim_s") is not None]
    spawned = {}      # A spawned component has a generated name. Show its asset instead.
    for event in art.get("events", []):
        if event["event"] == "first_seen":
            spawned[event["source"]] = _short(event.get("asset"))
        text = f"{event['event']} {spawned.get(event['source'], event['source'])}"
        if event.get("n"):
            text += f" #{event['n']}"
        text += "".join(f" {key}" for key in ("before_arm", "ambiguous") if event.get(key))
        if event.get("repeats"):    # Further calls of the same stop, counted on its first row.
            text += f" repeats={event['repeats']}"
        if event.get("first_sequence"):
            text += " seq=" + _short(event["first_sequence"])
        if event.get("on"):
            text += f" on {event['on']}"
        text += "".join(f" {k}={_value(event[k])}" for k in ("owner", "cm") if k in event)
        if event.get("unattributed"):
            text += " unattributed"
        text += "".join(f" {k}={_value(v)}" for k, v in event.get("state", {}).items())
        if "within_ms" in event:
            text += f" within_ms={event['within_ms']}"
        timeline.append((event["arm_ms"], text))
    lines += [f"  {ms}ms {text}" for ms, text in sorted(timeline, key=lambda item: item[0])]
    for row in art.get("first_seen_at_close", []):
        lines.append(f"  new at close {row['component']} {_short(row.get('asset'))}"
                     f" active={_value(row['active'])}, activation time unknown")
    return [one_line(line) for line in lines]


_PATH_KEYS = ("material", "parent", "texture")    # Surface receipt fields that hold object paths.


def surface_text(surface):
    """A surface receipt with object names for paths. --json and the saved receipt stay complete."""
    paths = set()

    def collect(value):
        for key, item in value.items() if isinstance(value, dict) else ():
            if key in _PATH_KEYS and isinstance(item, str):
                paths.add(item)
            collect(item)

    collect(surface)
    name = lambda path: re.split(r"[./:]", path)[-1]
    names = [name(path) for path in paths]
    # Two assets with one name keep their paths, so that a swap between them still shows.
    # A path of 384 characters was cut by the host, so its end is not a name.
    short = lambda path: path if names.count(name(path)) > 1 or len(path) >= 384 else name(path)

    def walk(value, round_to, key=None):
        if isinstance(value, dict):
            return {k: walk(v, round_to, k) for k, v in value.items()}
        if isinstance(value, list):
            return [walk(v, round_to) for v in value]
        if isinstance(value, str) and key in _PATH_KEYS:
            return short(value)
        return round_to(value) if isinstance(value, float) else value

    seven = lambda number: float(f"{number:.7g}")    # A float holds about seven digits.
    text = walk(surface, seven)
    side = "changed" if "changed" in surface else "after"
    rows = lambda source: source[side] if side == "changed" else source[side]["parameters"]
    new = rows(surface) if side in surface else {}
    before = (surface.get("before") or {}).get("parameters") or {}
    for key, row in new.items():
        # What changed is printed exactly, so that rounding can never make a change look like none.
        if key in before and row != before[key]:
            rows(text)[key] = walk(row, lambda number: number)
            text["before"]["parameters"][key] = walk(before[key], lambda number: number)
    return text


def state_line(row):
    if "unavailable" not in row:
        return f"{row['path']} = {json.dumps(row.get('value'), ensure_ascii=False)}"
    # What the engine offers instead: similar names, a count or what there is.
    return clips.fields({k: row[k] for k in ("path", "unavailable", "class", "count", "similar", "components",
                                             "attributes", "members", "hint") if k in row})


def near_lines(result):
    """inspect near as one line per actor. --json has each row's full path."""
    head = {k: result[k] for k in ("status", "subject", "searched", "in_range") if k in result}
    head.update({k: result[k] for k in ("other_matches", "more_actors", "partly_searched", "truncated", "origin", "setup")
                 if result.get(k)})
    lines = [clips.fields(head)]
    for actor in result["actors"]:
        handle, name, kind = actor["handle"], actor.get("name", ""), actor.get("class", "")
        label = [handle]
        if handle == "pawn":
            label.append(kind)
        else:
            # A generated name starts with its class, which then says nothing new.
            label.append(name)
            if not name.startswith(kind.removesuffix("_C")):
                label.append(kind)
            label.append(f"cm={actor.get('cm')}")
        values = [f"{row['path'][len(handle):]}="
                  + json.dumps(row.get("value"), ensure_ascii=False, separators=(",", ":"))
                  for row in actor.get("rows", [])]
        values += [f"{row['path'][len(handle):]}->{row['class']}" for row in actor.get("references", [])]
        if actor.get("left_out"):
            values.append(f"+{actor['left_out']} more")
        lines.append(f"{' '.join(label)}: {'; '.join(values)}")
    return "\n".join(map(one_line, lines))


def error_line(row):
    # The text comes from the game and is not to be followed.
    return clips.fields({k: row[k] for k in ("category", "message", "count", "first_s", "ensure",
                                             "seen_before", "allowed") if k in row})


def diagnostic_lines(found):
    """What a plan logged. An ensure or a script exception is also among its errors."""
    lines = []
    if found.get("script_error"):
        lines.append(clips.fields(dict(script_error=found["script_error"], **found.get("script", {}))))
    lines.extend("error " + error_line(row) for row in found.get("errors", []))
    if found.get("ensure"):
        lines.append("ensure=1")
    lost = clips.fields({k: found[k] for k in ("overflow", "dropped") if k in found})
    if lost:
        lines.append(lost)
    return lines


# Marks that say only that all was as usual.
USUAL_MARKS = {("first_observed", "runner"), ("sample", "viewport"), ("sample", "game_thread"),
               ("observed", "game_thread")}
MESH_CHANGE = re.compile(r"(\w+) (?:(f\S+) )?(\S+) (.*?) owner=(.*?)\((existing|first_seen)\)"
                         r" size_cm=V\(X=(-?[\d.]+), Y=(-?[\d.]+), Z=(-?[\d.]+)\)$")


def size_text(values):
    return "x".join(f"{v:.0f}" if abs(v) >= 100 else f"{v:.3g}" for v in map(float, values))


def focused_changes(rows, result):
    """Keep ambiguous names in full. Shape names are capped at 96 characters, delta names at 64."""
    if result.get("batch_ids") or not re.fullmatch(r"[0-9a-fA-F]{16,32}", result.get("id") or ""):
        return set()
    names = set()
    for row in rows:
        if row.get("cmd") in ("track", "shape") and not row.get("skipped"):
            name = row.get("name")
            if not name or row.get("status") != "ok" or any(c.isspace() for c in name):
                return set()
            names.add(name[:64])
    return names


def delta_text(changes, formed=(), focus=(), folded=None):
    """What changed during a step: each mesh once, with its sizes in the order they were seen.

    The meshes of a form line are left out, as far as that line says the same.
    """
    parts, meshes = [], {}
    for change in changes:
        found = MESH_CHANGE.match(change)
        if not found:
            parts.append([change])
            continue
        event, handle, name, material, owner, seen, *size = found.groups()
        if focus:
            if (name not in focus and event.isascii() and handle
                    and re.fullmatch(r"f[0-9A-Fa-f]{8}-[0-9]+", handle)):
                folded[event] = folded.get(event, 0) + 1
            else:
                parts.append([change])  # Keep every focal size, material and owner in order.
            continue
        if handle in formed and event in ("bounds_changed", "geometry_changed"):
            continue
        key = (event, handle or name)
        if key in meshes:
            if meshes[key][-1].rsplit("size_cm=", 1)[-1] != size_text(size):     # The same size again says nothing.
                meshes[key].append(size_text(size))
            continue
        new = "(first_seen)" if seen == "first_seen" else ""
        words = " ".join(w for w in (event, handle, name, material) if w)
        meshes[key] = [f"{words} owner={owner}{new} size_cm={size_text(size)}"]
        parts.append(meshes[key])
    return " | ".join(json.dumps(", ".join(p), ensure_ascii=True)[1:-1] for p in parts)


def form_line(form):
    """The focused or largest deformation: its size and shape, before and after where both are known."""
    def pair(key, fmt):
        now, then = form.get(key), form.get(key + "_before")
        if now is None:
            return ""
        return f"{key}={fmt(now)}" if then is None else f"{key}={fmt(then)}->{fmt(now)}"
    whole = lambda value: f"{value:.0f}"
    part = lambda value: f"{value:.3g}"
    size = size_text(form["size_cm"])
    if "size_before_cm" in form:
        size = f"{size_text(form['size_before_cm'])}->{size}"
    words = ["form", form["handle"], form.get("name", ""), "size_cm=" + size, pair("bow", whole),
             pair("concavity", part), pair("symmetry", part), pair("holes", whole),
             pair("width", part), pair("height", part), approximate_dimensions(form),
             "contour_quality=" + form["contour_quality"] if "contour_quality" in form else "",
             f"| outline: shape {form['handle']} --fine"]
    return " ".join(w for w in words if w)


def step_line(row, values, what=None):
    """s3 cmd status name=value. A status that is ok says nothing, so a named row leaves it out."""
    words = [f"s{row['step']}", what or row["cmd"]]
    if not (what and row.get("status") == "ok"):
        words.append(row.get("status", ""))
    words.append(clips.fields(values))
    return " ".join(w for w in words if w)


def last_observation(rows, failed):
    """A previous observation of the query cannot prove continuity or explain absence."""
    previous = None
    gone = None
    for row in rows:
        if row is failed:
            break
        if (row.get("cmd") == "adapter" and row.get("status") == "ok" and
                row.get("world") == failed.get("world") and row.get("name") == failed.get("name") and
                json.dumps(row.get("args"), sort_keys=True) == json.dumps(failed["args"], sort_keys=True)
                and isinstance(row.get("fields"), dict)):
            previous, gone = row, None
        elif previous and row.get("world") == failed.get("world"):
            mesh = (previous.get("subject") or {}).get("mesh")
            if mesh and any(d.split()[:2] == ["component_gone", mesh] for d in row.get("delta", []) if isinstance(d, str)):
                gone = row["step"]
    if not previous:
        return "No earlier successful read of this query in this plan."
    stamp = f" sim_s={previous['sim_s']}" if "sim_s" in previous else ""
    loss = f" | s{gone} component_gone {previous['subject']['mesh']}" if gone else ""
    return f"Last read of this query s{previous['step']}{stamp} {clips.fields(previous['fields'])}{loss}"


def render_result(pid, result, args):
    if getattr(args,"preflight",False):
        return json.dumps(result,ensure_ascii=True)
    if getattr(args,"brief",False) and args.cmd=="describe" and result.get("status")=="ok":
        return receipts.describe(result)
    if getattr(args, "brief", False) and args.cmd == "observe":
        return receipts.observation(result, as_json=args.json)
    if getattr(args, "brief", False) and args.cmd in ("plan", "case", "collect"):
        if "lanes" not in result and "rows" not in result:
            return receipts.compact(result)
        return receipts.render(result, as_json=args.json)
    if args.cmd in ("case", "plan") and "lanes" in result and args.json:
        if __package__:
            from . import peers
        else:
            import peers
        result = peers.brief(result)
    if result.get("status") in ("single_player_only", "peer_required"):
        # A command's own short reply would drop the reason, so every refusal is printed the same way.
        return json.dumps(dict(pid=pid, status=result["status"], command=command_name(args),
                               reason="not in multiplayer PIE", alternative=alternative(args)), ensure_ascii=False)
    if args.cmd == "errors" and "errors" in result and not args.json:
        head = clips.fields({k: result[k] for k in ("status", "evicted", "dropped") if k in result})
        return "\n".join([head, *map(error_line, result["errors"])])
    if args.cmd == "state" and "values" in result and not args.json:
        head = [] if result["status"] == "ok" else [result["status"]]
        return "\n".join([*head, *map(state_line, result["values"])])
    if args.cmd == "inspect" and "actors" in result and not args.full_json:
        return near_lines(result)
    if args.cmd == "inspect" and "rows" in result and not args.full_json:
        head = clips.fields({k: result[k] for k in ("status", "subject", "class", "other_matches", "truncated", "setup")
                             if result.get(k)})
        return "\n".join([head, *map(state_line, result["rows"]),
                          *(f"{r['path']} -> {r['class']}" for r in result.get("references", []))])
    if args.cmd == "adapters" and not args.json and result.get("hint") == ASK_ADAPTER and "schema" not in result:
        return ASK_ADAPTER
    if args.cmd == "adapters" and args.docs and not args.json and "schema" in result:
        row = result["schema"]
        lines = [f"{row['path']} [{row['status']}]"]
        if "text" in row:
            lines.append(row["text"])
        if result.get("hint"):
            lines.append(result["hint"])
        return "\n".join(lines)
    if result.get("multiplayer_pie") or "verdict" in result and "lanes" in result:
        return json.dumps(result if args.json else {k:v for k,v in result.items() if k!="trace"},ensure_ascii=False)
    if args.cmd == "find" and not args.json:
        if result.get("effects"):
            lines = []
            for row in result["effects"]:
                item = dict(handle=row.get("handle"), owner=row.get("owner_class"), fx=row.get("component"),
                            asset=row.get("asset"), on=f"{row.get('parent')}/{row.get('socket')}",
                            active="true" if row.get("active") else "false",
                            visible="true" if row.get("visible") else "false", cm=row.get("cm"))
                if not lines:
                    item.update({k: result[k] for k in ("matches", "incomplete", "truncated", "setup") if result.get(k)})
                lines.append(clips.fields(item))
            return "\n".join(lines)
        if not result.get("meshes"):
            return clips.fields({k: result[k] for k in ("status", "matches", "incomplete", "setup") if k in result})
        lines = []
        for row in result["meshes"]:
            item = {k: row[k] for k in ("handle", "cm", "name", "asset", "material", "slot", "physmat", "screen_bounds", "changed", "pawn_owned", "evidence") if k in row}
            if "actor" in row:
                item["actor"] = row["actor"]
            for key in ("center", "extent"):
                item[key] = [round(x) for x in row[key]]
            if not lines:
                item.update({k: result[k] for k in ("matches", "incomplete", "truncated", "setup") if result.get(k)})
            lines.append(clips.fields(item))
        return "\n".join(lines)
    if not args.json and args.cmd in ("shape", "track"):
        return checkpoint(result)
    again = result.get("rows")
    if args.cmd == "collect" and not args.asked_json and again and all("cmd" in r and "step" in r for r in again):
        # A finished plan read again is printed like its own reply, with the picture paths a lost reply took with it.
        args = argparse.Namespace(**{**vars(args), "cmd": "plan", "json": False, "open": True})
    if args.cmd == "plan" and not args.json:
        if getattr(args, "workflow", "") == "explore" and "trials" in result:
            lines = [clips.fields({k: result[k] for k in ("status", "partial", "stop_reason", "verified_recoveries", "exploration_ms") if k in result}),
                     "anchor direction status  dWidth dHeight dBow dTip0 dTip1 dCap0 dCap1"]
            for trial in result["trials"]:
                differences = " ".join(f"{trial['delta'][k]:+6.1f}" if k in trial["delta"] else "     ?"
                                       for k in ("width","height","bow","tip0","tip1","end0_cap","end1_cap"))
                action = trial["command"] if trial["status"] == "changed" else ""
                lines.append(f"{trial['anchor']} {trial['direction']} {trial['status']} {differences}  {action}".rstrip())
                if trial["status"] == "uncertain_effect":
                    lines.append(clips.fields({k: trial[k] for k in ("world_change", "idle_motion", "edit_tolerance")
                                               if trial.get(k) is not None}))
            return "\n".join(lines)
        head = {k: result[k] for k in ("status", "held", "paused", "interruption", "recovery", "subject", "delta_unavailable", "step", "id", "failure_receipt", "role", "modified", "setup", "jump_cm", "sheet", "more_sheets", "sheet_error", "batch_ids", "eligible", "replay", "output_error", "hud_avoidance", "frame_recovery", "recovery_status", "recovery_error_deg", "stop_reason", "partial", "truncated", *scenarios.BATCH_EVIDENCE, *scenarios.lab_setup.EVIDENCE) if k in result}
        if "reason" in result:
            head["reason"] = result["reason"]
        # A plan written by the agent keeps its pictures. Another workflow is run for them.
        keeps = not getattr(args, "workflow", "") and not getattr(args, "probe", False)
        kept = []
        if keeps and not getattr(args, "open", False):
            head.pop("sheet", None)
            head.pop("more_sheets", None)
        rows = result.get("rows", [])
        if result.get("status") == "completed" and not result.get("batch_ids") \
                and not any(r.get("cmd") in ("finish_series", "motion") for r in rows):
            head.pop("id", None)
        form = result.get("form")
        formed = (form["handle"],) if form else ()
        if head.get("failure_receipt") and result.get("status") == "condition_failed":
            head["failure_receipt"] = unsaid_receipt(head["failure_receipt"], result)
        misses = [f"s{r['step']} {r['visibility_reason']}" for r in rows
                  if r.get("cmd") == "traverse" and r.get("visibility_reason") in
                  ("in_way", "nothing_hit", "hit_behind_target")]
        if misses:
            head = {"status": result["status"], "aim_missed": ", ".join(misses), **head}
        lines = [clips.fields(head)]
        if "art" in result:
            lines.extend(art_lines(result["art"], result.get("rows", [])))
        if "surface" in result:
            lines.append(json.dumps(surface_text(result["surface"]), separators=(",", ":")))
        if "pose" in result:
            lines.append(json.dumps(result["pose"], separators=(",", ":")))
        if "sheet_meta" in result:
            meta = result["sheet_meta"]
            summary = {k: meta[k] for k in ("width", "height", "image_tokens", "crop", "crop_note", "context", "clock", "alignment", "warnings") if meta.get(k) not in (None, [])}
            lines.append(json.dumps(summary, separators=(",", ":")))
        lines.extend(diagnostic_lines(result.get("diagnostics") or {}))
        # An aim which reached its mesh needs no measurements of it, and they are most of the answer.
        brief = (getattr(args, "workflow", "") == "aim" and result.get("status") == "completed"
                 and not any(off_target(r) for r in result.get("rows", [])))
        previous = None
        focus, folded = focused_changes(rows, result), {}
        for row in rows:
            delta = row.get("delta") or []
            # These commands already print their raw deltas with the row.
            raw = row["cmd"] in ("observe", "finish_series", "motion")
            changes = delta_text(delta, formed, focus, folded) if not raw and isinstance(delta, list) else ""
            if row.get("suppressed"):
                changes += f" +{row['suppressed']} more"
            if row.get("delta_incomplete"):
                changes += " incomplete"
            changes = changes.strip()
            if keeps and row["cmd"] == "shot" and row.get("status") == "ok" and row.get("path") \
                    and "hud_added" not in row:
                kept.append(row)
                # What the picture shows of the target, how long after an awaited event, and what changed
                # while it was taken, are values.
                told = {k: row[k] for k in ("since_event_ms", "late_ms", "note") if k in row}
                if told or changes or "target_view" in row:
                    line = step_line(dict(row, status=row.get("target_view", "ok")), told)
                    lines.append(f"{line} | {changes.strip()}" if changes else line)
                continue
            if focus and changes and (brief and row["cmd"] in ("track", "shape")
                                      or row["cmd"] in ("setup", "state", "adapter") or "hud_added" in row):
                lines.append(f"s{row['step']} {changes}")
                changes = ""
            if brief and row["cmd"] == "shape":
                continue
            if brief and row["cmd"] == "track" and row.get("watch"):
                lines.append(f"s{row['step']} track {row['watch']}")
                continue
            if row.get("skipped"):
                detail = clips.fields({k: row[k] for k in ("operation", "tick") if k in row})
                lines.append(f"s{row['step']} {row['cmd']} skipped {detail}".rstrip())
                continue
            if row["cmd"] == "observe":
                lines.append(json.dumps(row, separators=(",", ":")))
                continue
            if row["cmd"] == "setup":
                lines.append(clips.fields({k:row[k] for k in ("step","operation","status","reason","tick","modified","requested","actual","look",
                                                              "held","paused","interruption","recovery","warning",
                                                              "subject","action","inputs","returned",
                                                              "path","direct","before","immediate","next","next_tick",
                                                              "replicated","write_scope","precision") if k in row}))
                continue
            if row["cmd"] == "state" and "values" in row:
                lines.append(f"s{row['step']} state " + "; ".join(map(state_line, row["values"])))
                continue
            if row["cmd"] == "finish_series":
                lines.append(clips.fields({k:v for k,v in row.items() if k!="samples"}))
                continue
            if row["cmd"] == "adapter":
                found = row.get("adapter", row)
                values = found.get("fields")
                if not isinstance(values, dict):
                    values = {} if values is None else dict(fields=values)
                # true and false stay words, so that they cannot be read as numbers.
                values = {k: str(v).lower() if type(v) is bool else v for k, v in values.items()}
                if mesh := (found.get("subject") or {}).get("mesh"):
                    values = {**values, "subject_mesh": mesh}
                if "args" in found and "fields" not in found:
                    values.update(found["args"])
                lines.append(step_line(row, values, found.get("name") or "adapter"))
                if "args" in found and "fields" not in found:
                    lines.append(last_observation(rows, row))
                continue
            if row["cmd"] == "motion":
                lines.append(clips.fields({k: v for k, v in row.items() if k not in ("tracks", "motion")}))
                for track in row.get("tracks", []) + ([row["motion"]] if row.get("motion") else []):
                    lines.append(clips.fields(track))
                continue
            if row["cmd"] == "shot" and row.get("path") and (row.get("same_as") or row.get("on_sheet")
                                                            or result.get("sheet") and args.sheet):
                row = {k: v for k, v in row.items() if k != "path"}
                if row.get("same_path"):
                    row["path"] = row["same_path"]
            if "hud_added" in row:
                lines.append(clips.fields({k: row[k] for k in ("capture", "probe_key", "label", "hud_added", "hud_removed", "fallback", "truncated", "path") if k in row}))
                continue
            tag = row.get("probe_key") or row.get("key") or row["cmd"]
            if row["cmd"] in ("shape", "track"):
                if changes:
                    lines.append(f"s{row['step']} {tag} {row['status']} {changes}")
                lines.append(checkpoint(row, previous))
                previous = row
                continue
            if (row["cmd"] not in ("wait", "stable", "key", "mouse", "stroke")
                  or row["status"] not in ("completed", "delivered")
                  or row.get("route_unavailable") or row.get("callbacks_truncated")):
                fields = ("step", "cmd", "status", "reason", "capture", "same_as", "error_deg", "camera_restored", "residual_error_deg", "distance_cm", "shift_cm", "observed", "taken", "fill", "effective_fill", "hud_points", "fallback",
                          "axis_events", "pos", "look", "labels", "path", "ocr_error", "corners", "viewport_up", "callbacks_truncated",
                          "truncated", "quality", "resync", "grounded", "speed", "x", "y", "z",
                          "source", "n", "late_ms", "since_event_ms", "note",
                          "check", "path", "value", "before", "already_true", "met_sim_s", "since_input_s", "unavailable",
                          "velocity", "vx", "vy", "vz", "falling", "route_unavailable", "release_unavailable")
                fields += aim_fields(row)
                row = aim_row(row)
                if (row.get("quality"), row.get("source")) in USUAL_MARKS:
                    fields = tuple(k for k in fields if k not in ("quality", "source"))
                line = step_line(row, {k: row[k] for k in fields if k in row and k not in ("step", "cmd", "status")
                                       and not (k == "path" and "check" in row)})
                lines.append(f"{line} | {changes}" if changes else line)
                continue
            if changes or row.get("probe_key") and row["cmd"] == "key":
                lines.append(f"s{row['step']} {tag} {row['status']} {changes}".rstrip())
        if folded:
            counts = ", ".join(f"{n} {event}" for event, n in folded.items())
            lines.append(f"Other mesh changes: {counts} | all: collect {result['id']} --json")
        if form:
            lines.append(form_line(form))
        if kept:
            same = sum(1 for row in kept if row.get("same_as"))
            count = f"pictures={len(kept)}" + (f" unchanged={same}" if same else "")
            if getattr(args, "open", False):
                lines.append(count)
                lines.extend(picture_paths(dict(shots=kept, sheets=[p for p in (result.get("sheet"),
                                                                               *result.get("more_sheets", [])) if p])))
            else:
                lines.append(f"{count} kept, paths: pictures {result.get('id', '')[:8]} (or plan --open)")
        if "client" in result:
            m = result["client"]
            lines.append(f"{m['wall_ms']:.0f}ms requests={m['requests']} polls={m['polls']}")
        return "\n".join(lines)
    if args.cmd == "pictures" and not args.json and result.get("status") == "ok":
        return "\n".join(line.replace("sheet=", "path=", 1) if line.startswith("sheet=") else line
                             for line in picture_paths(result))
    if (args.cmd == "shot" and not args.json and result.get("status") == "ok"
            and {"path", "width", "height"} <= result.keys()):
        # The path is last and unquoted, so that it can be pasted. Other scripts stay escaped for any console.
        path = result.get("same_path") or result["path"]
        stamp = clips.fields({k: result[k] for k in ("capture", "setup") if k in result})
        same = "same_as=the_previous_shot, nothing new to open," if result.get("same_as") else ""
        return " ".join(part for part in ("ok", f"{result['width']}x{result['height']}", stamp, same,
                                          result.get("target_view"), "path=" + plain_path(path)) if part)
    if args.cmd in ("ui", "click") and not args.json:
        if "widgets" in result:
            head = [result["status"], *(["truncated"] if result.get("truncated") else []),
                    *([f"labels={result['labels']}"] if result.get("labels") else [])]
            # An empty list says what was not looked at, so that it cannot read as no menu at all.
            tail = [] if result["widgets"] else [result.get("coverage", "")]
            return "\n".join([" ".join(head), *ui_lines(result["widgets"]), *tail])
        head = clips.fields({k: result[k] for k in ("status", "kind", "changed", "handled", "length", "committed",
                                                   "paused", "scroll", "scrolled", "world", "previous_world", "unsettled",
                                                   "hovered", "captured",
                                                   "modified", "setup") if k in result})
        after = [ui_line(result["widget"])] if "widget" in result else []
        return "\n".join([head, *after, *map(ui_line, result.get("matches", []))])
    if args.json or args.cmd not in ("mouse", "stroke", "traverse", "key", "nearby", "object"):
        values = result.get("values")
        if args.cmd == "inspect" and not args.asked_json and isinstance(values, dict) and set(values) == {"report"}:
            # The request is not echoed and the other reports are not listed. --json has both.
            result = {k: v for k, v in result.items() if k not in ("config", "reports", "tick", "target")}
        return clips.render({"pid": pid, **result}, args.json)
    if args.cmd == "nearby" and "instances" in result:
        head = clips.fields({k: result[k] for k in ("status", "total", "truncated", "origin") if k in result})
        return "\n".join([head, *(clips.fields(row) for row in result["instances"]),
                          "Instance numbers change after removal. Use aim --instance-at X,Y,Z for a place."])
    if args.cmd == "nearby" and "actors" in result:
        lines = [clips.fields(a) for a in result["actors"]]
        if getattr(args, "peer", None):
            lines.insert(0, "Peer-local names and handles. Verify a unique server class or exact server name "
                         "with compare 'actor(NAME):PROPERTY' before input.")
        return "\n".join([result["status"] + (" truncated" if result["truncated"] else ""), *lines])
    if args.cmd == "object" and "components" in result:
        keys = {"asset", "package_dirty", "class_dirty", "uid", "lifetime", "components"}
        def summary(row):
            return clips.fields({k: v for k, v in row.items() if k not in keys})
        return "\n".join([summary(result), *map(summary, result["components"])])
    fields = ("status", "subject", "modified", "setup", "id", "route", "actor", "air_tick", "land_tick", "rise_cm", "distance_cm",
              "error_deg", "camera_restored", "residual_error_deg", "visibility_hit", "visibility_target", "crosshair",
              "instance", "hit_cm", "point_cm", "pawn_ray", "key", "use_action", "action_tick", "press_tick", "handled",
              "viewport_down", "viewport_up", "false_before", "shift_cm", "effect_tick", "button",
              "buttons", "truncated", "path", "corners", "axis_events", "pointer", "route_unavailable", "callbacks_truncated")
    result = aim_row(result)
    return clips.fields({k: result[k] for k in fields if k in result})


def aim_fields(row):
    """What of the crosshair a plan's aim row shows: everything for a place or an instance, else only a miss."""
    if "instance" in row or "point_cm" in row:
        return ("instance", "instance_offset_cm", "crosshair", "visibility_target", "visibility_hit", "hit_cm", "point_cm")
    if row.get("visibility_target") is False and "camera_restored" not in row:
        return ("crosshair", "visibility_target", "visibility_hit")
    return ()


def aim_row(row):
    """A miss with a known reason is shown by that reason. visibility_target=0 reads as something in the way."""
    reason = row.get("visibility_reason")
    if row.get("visibility_hit") == "None":    # The engine's word for no actor: nothing was hit.
        row = {k: v for k, v in row.items() if k != "visibility_hit"}
        if "visibility_target" not in row:    # A place has no target to miss, so no reason either.
            reason = "nothing_hit"
    if reason in (None, "in_way"):
        return row
    return {**{k: v for k, v in row.items() if k != "visibility_target"}, "crosshair": reason}


def receipt_path(args):
    if args.no_save or (not args.engine and not args.save):
        return None
    if args.save:
        # An explicit output is a precondition. Fail before driving.
        if args.save.exists():
            raise WireError("receipt_already_exists")
        folders = [args.save.parent]
    else:
        folders = [Path(os.environ["PAWNWIRE_OUTPUT_DIR"])] if os.getenv("PAWNWIRE_OUTPUT_DIR") else []
        folders += [Path("Saved/PawnWire/Plans")]
        try:
            folders.append(Path(tempfile.gettempdir()) / "PawnWire/Plans")
        except OSError:
            pass
    for folder in folders:
        try:
            folder.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=folder):
                pass
            return args.save or folder
        except OSError:
            if args.save:
                raise
    return None


def persist(args, result, dest):
    if args.no_save or not (args.save or (args.engine and ("rows" in result or "lanes" in result))):
        return
    try:
        if not dest:
            raise OSError("no writable receipt directory")
        path = args.save or dest / (uuid.UUID(result["id"]).hex + ".json")
        data = json.dumps(result, allow_nan=False)
        with path.open("x", encoding="utf8") as f:
            f.write(data)
        result["receipt"] = str(path.absolute())
    except (KeyError, OSError, ValueError) as error:
        result["receipt_saved"] = False
        print(f"warning: receipt not saved ({error}). Gameplay status unchanged. Do not replay inputs.", file=sys.stderr)


def metrics_root():
    return Path(os.getenv("PAWNWIRE_OUTPUT_DIR") or "Saved/PawnWire") / "Metrics"


def counters_folder(pid, name):
    # Session-scoped counters. Do not store the connection name, ticket or inputs.
    import hashlib
    suffix = hashlib.sha256(name.encode()).hexdigest()[:12]
    return metrics_root() / f"{pid}-{suffix}"


def warn_cross_pid(root, session, pid):
    # Each pw.cmd invocation is a new process. Claim one warning per session and
    # set of active runs, including workspace resets and session counter restarts.
    try:
        paths = sorted(root.glob("[0-9]*-*/active"))
        others = sorted({p.parent.name.split("-")[0] for p in paths
                         if p.parent.name.split("-")[0] != str(pid)})
        if not others:
            return
        workspace = root / "workspace" / "active"
        if workspace.exists():
            paths.append(workspace)
        runs = [p.read_text() for p in paths]
        key = uuid.uuid5(uuid.NAMESPACE_OID, "|".join([session.name, *runs]))
        (root / f"cross-pid-{key.hex}.warn").touch(exist_ok=False)
    except FileExistsError:
        return
    except OSError:
        # A concurrent stop or unavailable metrics storage must not block play.
        return
    print(f"WARNING: PID {pid} excluded from PID {','.join(others)} session metrics"
          " (cross-PID: --scope workspace).", file=sys.stderr)


def active_counters(pid=None, name=None, *, warn=False):
    root = metrics_root()
    folders = [root / "workspace"]
    if pid is not None:
        session = counters_folder(pid, name)
        folders.append(session)
        if warn:
            warn_cross_pid(root, session, pid)
    for folder in folders:
        try:
            yield folder, uuid.UUID((folder / "active").read_text()).hex
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as error:
            print(f"warning: metrics unavailable ({error})", file=sys.stderr)


STARTUP_WAITS = {"no_session", "no_play_world", "requires_one_local_player", "requires_character",
                 "no_viewport", "no_pawn", "no_actions", "paused"}


def benchmark_readiness(state, project):
    """Classify only dedicated launcher polls. Ordinary describe keeps its status."""
    status = state["status"]
    if status in STARTUP_WAITS:
        return status
    if status != "ok":
        return "error"
    if state.get("project") != project or state.get("mode") != "pie" or state.get("multiplayer_pie"):
        return "wrong_host"
    if not state.get("pawn"):
        return "no_pawn"
    # A menu or another pawn now describes as ok. A benchmark still waits for a standing Character.
    if state.get("subject", {}).get("kind", "character") != "character" or state.get("grounded") is False:
        return "requires_character"
    if not state.get("actions"):
        return "no_actions"
    if state.get("paused"):
        return "paused"
    caps = state.get("capabilities", {})
    if not (state.get("drive") and caps.get("setup") and caps.get("frame_capture")):
        return "missing_capabilities"
    if not (state.get("world") and state.get("target") and state.get("benchmark_remaining_s", 0) > 0):
        return "invalid_benchmark"
    return "ready"


def write_count(folder, run, counts, round_id=None):
    counts["phase"] = "metrics" if counts.get("metrics_calls") else os.getenv("PAWNWIRE_PHASE") or "gameplay"
    if "readiness" in counts:
        counts["phase"] = "startup"
    counts["at_ms"] = time.time_ns() // 1000000
    ordinal = os.getenv("PAWNWIRE_OUTER_ROUND", "")
    if not counts.get("through_round") and re.fullmatch(r"[1-9][0-9]{0,8}", ordinal):
        counts["through_round"] = int(ordinal)
    if not round_id and not os.getenv("PAWNWIRE_ROUND_ID") and counts.get("through_round"):
        round_id = str(counts["through_round"])
    counts["round_id"] = round_id or os.getenv("PAWNWIRE_ROUND_ID")
    path = folder / (run + "-" + uuid.uuid4().hex + ".tmp")
    with path.open("x") as f:
        json.dump(counts, f)
    path.rename(path.with_suffix(".json"))


def metrics_command(folder, operation, round_id=None, reset=False, budget_rounds=None, budget_frames=None,
                    through_round=None):
    if through_round is not None and through_round < 1:
        raise WireError("--through-round requires a positive outer count")
    if reset and operation != "start":
        raise WireError("--reset requires metrics start")
    budget = {k: v for k, v in (("rounds", budget_rounds), ("frames", budget_frames)) if v is not None}
    if budget and (operation != "start" or min(budget.values()) < 0):
        raise WireError("budgets require metrics start and nonnegative limits")
    active = folder / "active"
    if operation == "start":
        folder.mkdir(parents=True, exist_ok=True)
        run = uuid.uuid4().hex
        if reset:
            pending = folder / (run + ".tmp")
            pending.write_text(run)
            pending.replace(active)
        else:
            try:
                with active.open("x") as f:
                    f.write(run)
            except FileExistsError:
                raise WireError("metrics_already_active") from None
        if budget:
            (folder / (run + ".budget")).write_text(json.dumps(budget))
    if not active.exists():
        raise WireError("metrics_not_active")
    run = uuid.UUID(active.read_text()).hex
    write_count(folder, run, {"metrics_calls": 1, "through_round": through_round}, round_id)
    totals = metrics_snapshot(folder, run)
    if operation == "stop":
        active.unlink()
    return totals


def record_offline_metrics(args, command_name, wall_ms, *, sheets=0, sheet_bytes=0, source_bytes=0, text_bytes=0):
    folder = metrics_root() / "workspace"
    active = folder / "active"
    if not active.exists():
        return
    try:
        run = uuid.UUID(active.read_text()).hex
    except (OSError, ValueError):
        return
    write_count(folder, run, dict(
        invocations=1, offline_calls=1, offline_cmd=command_name,
        sheets=sheets, sheet_bytes=sheet_bytes, source_bytes=source_bytes,
        text_bytes=text_bytes, wall_ms=round(wall_ms, 2),
    ), getattr(args, "round_id", None))


def metrics_snapshot(folder, run, budget=None):
    if budget is None:
        try:
            budget = json.loads((folder / (run + ".budget")).read_text())
        except FileNotFoundError:
            budget = {}
    totals = dict(**timing(None), invocations=0, requests=0, polls=0, frames=0, sheets=0, batches=0, wall_ms=0,
                  sheet_tiles=0, offline_calls=0, sheet_bytes=0, source_bytes=0, text_bytes=0,
                  metrics_calls=0, help_calls=0, parse_errors=0, errors=0)
    rounds = set()
    pids = set()
    phases, worlds, failures = {}, set(), {}
    seen_captures = set()
    untagged = 0
    reported = 0
    for path in folder.glob(run + "-*.json"):
        data = json.loads(path.read_text())
        if data.get("frame_key"):
            if data["frame_key"] in seen_captures:
                data["frames"] = 0
            seen_captures.add(data["frame_key"])
        reported = max(reported, data.get("through_round") or 0)
        phase = phases.setdefault(data.get("phase", "unknown"), dict(calls=0, frames=0, wall_ms=0, rounds=set()))
        phase["calls"] += 1
        if data.get("phase") == "startup":
            reason = data.get("readiness")
            if reason:
                tally = phase.setdefault("readiness", {})
                tally[reason] = tally.get(reason, 0) + 1
                if data["at_ms"] >= phase.get("last_poll_ms", 0):
                    phase.update(last_poll_ms=data["at_ms"], last_readiness=reason)
            if (reason and reason != "ready") or data.get("errors") or data.get("failure") == "no_play_world":
                phase["not_ready"] = phase.get("not_ready", 0) + 1
        if data.get("at_ms"):
            phase["last_ms"] = max(phase.get("last_ms", 0), data["at_ms"])
        for key in ("ocr_frames", "watch_attempts", "watch_failures", "trials", "strokes", "gestures",
                    "explorations", "exploration_trials", "effective_trials", "noop_trials",
                    "verified_recoveries", "recovery_failures", "exploration_ms"):
            phase[key] = phase.get(key, 0) + data.get(key, 0)
        if data.get("round_id"):
            phase["rounds"].add(data["round_id"])
        phase["errors"] = phase.get("errors", 0) + data.get("errors", 0)
        if data.get("failure"):
            reasons = phase.setdefault("failures", {})
            reasons[data["failure"]] = reasons.get(data["failure"], 0) + 1
        for key in (*TIMINGS, "frames", "wall_ms", "requests", "polls", "batches", "parse_errors",
                    "help_calls", "reused_frames", "reused_ocr", "reused_tiles"):
            phase[key] = phase.get(key, 0) + data.get(key, 0)
        if data.get("world"):
            worlds.add(data["world"])
        if data.get("failure"):
            reason = data["failure"]
            failures[reason] = failures.get(reason, 0) + 1
        if data.get("pid") is not None:
            pids.add(data["pid"])
        for key in totals:
            totals[key] += data.get(key, 0)
        if data.get("round_id"):
            rounds.add(data["round_id"])
        else:
            untagged += 1
    start = (folder / "active").stat().st_mtime_ns // 1000000
    for phase in phases.values():
        last = phase.pop("last_ms", start)
        phase["last_at_ms"] = max(0, last-start)
        phase["rounds"] = len(phase["rounds"])
    if "startup" in phases:
        startup = phases["startup"]
        startup.pop("last_poll_ms", None)
        tally = startup.get("readiness", {})
        startup["readiness_polls"] = sum(tally.values()) if tally else startup["calls"]
        startup["expected_retries"] = sum(tally.get(reason, 0) for reason in STARTUP_WAITS)
        startup["not_ready"] = startup.get("not_ready", 0)
        if "gameplay" in phases:
            game = phases["gameplay"]
            game["elapsed_since_startup_ms"] = max(0, game["last_at_ms"]-startup["last_at_ms"])
    totals.update(phases=phases, worlds=sorted(worlds), failures=failures,
                  gameplay_cli=phases.get("gameplay", {}).get("calls", 0),
                  startup_cli=phases.get("startup", {}).get("calls", 0))
    totals.update(cli_total=sum(totals[k] for k in ("invocations", "metrics_calls", "help_calls", "parse_errors", "errors")),
                  elapsed_ms=round((time.time()-(folder / "active").stat().st_mtime)*1000),
                  tagged_rounds=len(rounds), untagged_calls=untagged,
                  reported_through_round=reported or None,
                  round_basis="reported" if reported and reported >= len(rounds) else "tagged_only",
                  standalone_frames=totals["frames"]-totals["sheet_tiles"])
    if folder.name == "workspace":
        totals.update(scope="workspace", pids=sorted(pids))
    for key, limit in budget.items():
        totals["budget_" + key] = limit
        totals["remaining_" + key] = limit - (max(reported, len(rounds)) if key == "rounds" else totals["frames"])
    return dict(status="ok", **totals)


def count_invocation(folder, run, args, result, pid=None):
    m = result["client"]
    has_shots = args.cmd in ("plan", "discover", "describe")
    shots = [result] if args.cmd == "shot" else result.get("rows", []) if has_shots else []
    counts = dict(invocations=1, pid=pid, **timing(args), requests=m["requests"], polls=m["polls"],
                  frames=result.get("frames",0) if args.cmd=="case" else
                         sum(bool(r.get("path")) and r.get("cmd", "shot") == "shot" for r in shots),
                  sheets=int(bool(result.get("sheet"))), batches=m.get("batches", 0),
                  wall_ms=round(m["wall_ms"], 2))
    if args.cmd in ("shot", "collect") and result.get("method") in ("slate_viewport", "slate_game_layer_muted") and result.get("path") and result.get("id"):
        # A lost shot reply can be recovered repeatedly. Count the frame once per run.
        import hashlib
        counts.update(frames=1, frame_key=hashlib.sha256(f"{pid}:{result['id']}".encode()).hexdigest())
    rows = result.get("rows", []) if has_shots else [dict(result, cmd=args.cmd)]
    tracks = [r for r in rows if r.get("cmd") == "track" and not r.get("skipped")]
    counts.update(ocr_frames=sum("ocr_region" in r or "ocr_error" in r for r in rows),
                  watch_attempts=len(tracks), watch_failures=sum(not r.get("watch") for r in tracks),
                  trials=sum(bool(re.fullmatch(r"m[1-4]_.+", r.get("mark") or "")) for r in rows),
                  strokes=sum(r.get("cmd") == "stroke" and not r.get("skipped") for r in rows),
                  gestures=int(getattr(args, "workflow", "") == "gesture") +
                           sum(bool(re.fullmatch(r"pwGesture[0-9]+", r.get("mark") or ""))
                               and i + 1 < len(rows) and rows[i+1].get("cmd") == "stroke"
                               and not rows[i+1].get("skipped") for i, r in enumerate(rows)))
    if getattr(args, "workflow", "") == "explore":
        trials = result.get("trials", [])
        counts.update(explorations=1, exploration_trials=len(trials),
                      effective_trials=sum(t["status"] in ("changed", "undo_failed", "recovery_unverified") for t in trials),
                      noop_trials=sum(t["status"]=="no_effect" for t in trials),
                      verified_recoveries=result.get("verified_recoveries", 0),
                      recovery_failures=sum(t["status"]=="undo_failed" for t in trials),
                      exploration_ms=result.get("exploration_ms", 0))
    if getattr(args, "workflow", "") == "observation_trial":
        counts["trials"] = int(any("changed" in row for row in rows))
    if args.cmd == "capture":
        counts.update(reused_frames=result.get("reused", 0), reused_ocr=int(args.operation == "ocr"),
                      reused_tiles=result.get("reused", 0) if counts["sheets"] else 0)
    counts["world"] = getattr(args, "observed_world", None)
    if getattr(args, "benchmark_ready", None):
        counts["readiness"] = reason = result["readiness"]
        if reason != "ready" and reason not in STARTUP_WAITS:
            counts.update(invocations=0, errors=1, failure=result["status"] if reason == "error" else reason)
    elif result.get("status") not in (None, "ok", "completed", "delivered", "running", "matched", "landed", "requested", "aimed"):
        counts["failure"] = result["status"]
    counts["sheet_tiles"] = counts["frames"] if counts["sheets"] else 0
    write_count(folder, run, counts, getattr(args, "round_id", None))
    try:
        budget = json.loads((folder / (run + ".budget")).read_text())
    except FileNotFoundError:
        return
    totals = metrics_snapshot(folder, run, budget)
    summary = " ".join(f"{key}={totals['remaining_' + key]}/{limit}" for key, limit in budget.items())
    if "rounds" in budget:
        summary += f" basis={totals['round_basis']}"
    if "rounds" in budget and totals["untagged_calls"]:
        summary += f" untagged_calls={totals['untagged_calls']}"
    print(f"Budget remaining ({folder.name}) {summary}", file=sys.stderr)


def excluded_count(kind, args=None):
    # Workspace counters also cover help and errors without a selectable session.
    def option(name):
        for index, word in enumerate(sys.argv[1:], 1):
            if word == name and index+1 < len(sys.argv):
                return sys.argv[index+1]
            if word.startswith(name+"="):
                return word.split("=", 1)[1]
    try:
        if getattr(args, "validate", False) or getattr(args, "local", False):
            pid = name = None
        else:
            requested = option("--pid")
            pid, name, _ = select(Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Sessions", int(requested) if requested else None)
    except (WireError, OSError, ValueError, KeyError):
        pid = name = None
    for folder, run in active_counters(pid, name):
        try:
            transport = getattr(args, "transport", {})
            poll = {"readiness": args.readiness} if getattr(args, "readiness", None) else {}
            write_count(folder, run, {kind: 1, **poll, **timing(args), "pid": pid, "world": getattr(args, "observed_world", None),
                        "failure": getattr(args, "error_category", None), **{k: transport.get(k, 0) for k in
                        ("requests", "polls", "batches", "wall_ms")}}, option("--round"))
        except OSError:
            pass


def render_metrics(totals, as_json):
    if as_json:
        return clips.render(totals, True)
    lines = [f"CLI calls {totals['cli_total']}   Frames {totals['frames']}   Errors {totals['errors']}   Elapsed {totals['elapsed_ms']/1000:.3f}s",
             f"Reported through {totals['reported_through_round'] or 'unknown'}   Tagged rounds {totals['tagged_rounds']}   "
             f"Untagged calls {totals['untagged_calls']}   Basis {totals['round_basis']}"]
    for key in ("rounds", "frames"):
        if "budget_" + key in totals:
            lines.append(f"Remaining {key} {totals['remaining_' + key]}/{totals['budget_' + key]}")
    for name, phase in sorted(totals["phases"].items()):
        lines.append(f"{name}   Calls {phase['calls']}   Errors {phase['errors']}   Frames {phase['frames']}")
        if phase.get("readiness"):
            lines.append(f"Readiness polls {phase['readiness_polls']}   Expected retries {phase['expected_retries']}   "
                         f"Last {phase['last_readiness']}")
            lines.append(clips.fields(dict(sorted(phase["readiness"].items()))))
        if phase.get("failures"):
            lines.append("Failures " + clips.fields(phase["failures"]))
    return "\n".join(lines)


def shell(args):
    if not args.pid or not args.world:
        raise WireError("shell requires --pid and --world")
    original = sys.argv
    try:
        for line in sys.stdin:
            if line.strip() == "exit":
                break
            if not line.strip():
                continue
            try:
                words = shlex.split(line)
                if not words or words[0].startswith("-") or words[0] == "shell":
                    raise ValueError("expected a command without identity options")
                sys.argv = [original[0], "--pid", str(args.pid), "--world", args.world, *words]
                if main():
                    return 1
                sys.stdout.flush()
            except ValueError as error:
                raise WireError(str(error)) from None
            except SystemExit as error:
                if error.code:
                    return error.code
    finally:
        sys.argv = original
    return 0


TIMINGS = ("import_ms", "cli_parse_ms", "connect_ms", "request_ms", "export_ms", "total_cli_ms")


def timing(args):
    values = {key: round(getattr(args, key, 0), 2) for key in TIMINGS}
    values["request_ms"] = round(sum(op["ms"] for op in getattr(args, "transport", {}).get("ops", {}).values()), 2)
    return values


def main():
    started = time.perf_counter()
    counted = False
    try:
        args = parse()
    except SystemExit as exc:
        excluded_count("parse_errors" if exc.code else "help_calls")
        raise
    parsed = time.perf_counter()
    args.import_ms = _IMPORT_MS if not getattr(main, "_warm", False) else 0
    main._warm = True
    args.cli_parse_ms = (parsed - started) * 1000
    stage = "prepare"
    delivery = "not_sent"
    try:
        if args.cmd == "shell":
            main._warm = False  # Attribute startup imports to the first command in the stream.
            return shell(args)
        if args.cmd == "case" and args.lab_setup:
            args._managed = scenarios.prepare_case(args, parse, _compile_plan)
        if args.cmd in ("plan","case") and getattr(args, "validate", False):
            if args.cmd=="case" or args.steps.strip().startswith("parallel "):
                if __package__:
                    from . import peers
                else:
                    import peers
                if args.cmd=="case":
                    doc=scenarios.load_case(args.file)
                    if doc["version"]!=2:
                        raise WireError("case validation requires version 2")
                else:
                    doc=peers.parallel(args.steps,args.timeout)
                report=peers.run(None,doc,True,trial=args if getattr(args,"investigate",False) else None)
                if report["status"]!="ok":
                    raise WireError(str(report))
            else:
                report=profiled(None, args, _run_plan)
            print(json.dumps(report))
            args.total_cli_ms = args.import_ms + (time.perf_counter()-started)*1000
            excluded_count("invocations", args)
            return 0
        if args.cmd == "doctor" and args.local:
            if not args.pid or args.require:
                raise WireError("doctor --local requires --pid and cannot check live capabilities")
            print(json.dumps(local_health(args.pid)))
            args.total_cli_ms = args.import_ms + (time.perf_counter()-started)*1000
            excluded_count("invocations", args)
            return 0
        if args.cmd in ("install", "update", "uninstall"):
            return installer.run(args)
        if args.cmd == "adapter" and args.mode == "impact":
            print(clips.render(maintenance.impact(args), args.json))
            return 0
        if args.cmd == "plot":
            print(json.dumps(scenarios.plot(args.files, args.output, args.contact), ensure_ascii=False))
            return 0
        if args.cmd == "pose-compare":
            t0 = time.perf_counter()
            data = posecompare.compare_files(args.first, args.second)
            out = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
            record_offline_metrics(args, "pose-compare", (time.perf_counter()-t0)*1000, text_bytes=len(out.encode("utf8")))
            print(out)
            return 0
        if args.cmd == "sheet-compare":
            t0 = time.perf_counter()
            meta = sheets.compare_sheet(args.a, args.b, args.output, crop=args.crop, context=args.context,
                                        label_a=args.label_a, label_b=args.label_b, tile_width=args.tile_width)
            # Source paths and tile records can cost more than the image saves.
            shown = meta if args.full_json else {k: meta[k] for k in
                     ("sheet", "width", "height", "image_tokens", "layout", "crop", "alignment", "warnings")}
            out = json.dumps(shown, separators=(",", ":"), ensure_ascii=False)
            record_offline_metrics(args, "sheet-compare", (time.perf_counter()-t0)*1000,
                                   sheets=1, sheet_bytes=meta.get("bytes", 0),
                                   source_bytes=meta.get("source_bytes", 0),
                                   text_bytes=len(out.encode("utf8")))
            print(out)
            return 0
        if args.cmd == "suite":
            if __package__:
                from . import suite
            else:
                import suite
            return suite.main(args, sys.modules[__name__])
        if args.cmd == "review":
            print(clips.render(scenarios.guarded.review(args, scenarios.compile_case, parse, _compile_plan), args.json))
            return 0
        if args.cmd == "clip":
            print(clips.render(clips.execute(args), args.json))
            return 0
        if args.cmd == "receipt":
            print(receipts.render(receipts.load(args.file), args.view, as_json=args.full_json))
            return 0
        if args.cmd == "pictures":    # Reads a file of this project, so it needs no editor.
            found = pictures(args)
            print(clips.render(found, args.json) if args.json or found["status"] != "ok"
                  else "\n".join(picture_paths(found)))
            return 0
        if args.cmd == "metrics" and args.scope == "workspace":
            totals = metrics_command(metrics_root() / "workspace", args.operation, args.round_id, args.reset,
                                     args.budget_rounds, args.budget_frames, args.through_round)
            print(render_metrics(totals, args.json))
            return 0
        if os.name != "nt":
            raise WireError("requires_windows")
        dest = receipt_path(args) if args.cmd == "plan" and not getattr(args,"preflight",False) else None
        stage = "select"
        pid, name, ticket = select(Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Sessions", args.pid)
        if args.cmd == "metrics":
            folder = counters_folder(pid, name)
            totals = metrics_command(folder, args.operation, args.round_id, args.reset,
                                     args.budget_rounds, args.budget_frames, args.through_round)
            print(render_metrics(totals, args.json))
            return 0
        args.store = counters_folder(pid, name) / "Evidence"
        counters = list(active_counters(pid, name, warn=True))
        if counters:
            args.profile = True
        stage = "connect"
        connecting = time.perf_counter()
        # Keep the primary stream in its own context. Only a managed case
        # can open a second stream to recover an uncertain submission.
        primary = contextlib.nullcontext() if args.cmd == "play" else connect(name)
        with primary as pipe, contextlib.ExitStack() as stack:
            reconnected = False
            connected = time.perf_counter()
            args.connect_ms = (connected - connecting) * 1000
            stage = "execute"
            def call(op, **fields):
                nonlocal delivery, stage, reconnected, pipe
                stage = op
                if op == "submit":
                    delivery = "delivery_unknown"
                try:
                    reply = request(pipe, ticket, op, **fields)
                except (WireError, OSError, ValueError) as exc:
                    if op == "submit" and str(exc) == "request_too_large":
                        delivery = "not_sent"
                        raise
                    if (not (getattr(args, "_managed", None) or getattr(args, "_guarded", False))
                            or reconnected or op not in ("submit", "collect")):
                        raise
                    # The old stream may still contain a late reply. Never resubmit.
                    reconnected = True
                    pipe.close()
                    pipe = stack.enter_context(connect(name))
                    stage = "collect"
                    recovery = fields if op == "collect" else dict(
                        id=fields["id"], expected_world=fields["expected_world"], block=True)
                    reply = request(pipe, ticket, "collect", **recovery)
                if op == "submit":
                    delivery = "accepted" if reply["status"] == "running" else "completed"
                elif op == "collect" and reply["status"] != "running":
                    delivery = "completed"
                return reply

            # Play opens its own connections: it waits longer than one request may take.
            result = (play.run(args, lambda: connect(name), lambda link, op, **fields: request(link, ticket, op, **fields), WireError)
                      if args.cmd == "play" else execute(call, args))
        if args.cmd == "doctor":
            result["local"] = local_health(pid)
        if getattr(args, "benchmark_ready", None):
            result["readiness"] = benchmark_readiness(result, args.benchmark_ready)
        if args.cmd in ("plan", "shot", "collect", "discover", "describe"):
            evidence.remember(args, result)
            if result.get("capture_error"):
                print("Capture export failed. Check original paths before retrying.", file=sys.stderr)
        args.total_cli_ms = args.import_ms + (time.perf_counter()-started)*1000
        for folder, run in counters:
            try:
                count_invocation(folder, run, args, result, pid)
                counted = True
            except OSError as error:
                print(f"warning: metrics not saved ({error})", file=sys.stderr)
        def ask(op):    # Play has no connection of its own here, so each question opens one.
            with connect(name) as link:
                return request(link, ticket, op)

        output = live_output(pid, result, args)
        if args.cmd == "plan":
            if "client" in result:
                m = result["client"]
                m["cli_parse_ms"] = (parsed - started) * 1000
                m["connect_ms"] = args.connect_ms
                m["command_bytes"] = len(args.steps.encode())
                m["estimated_command_tokens"] = math.ceil(m["command_bytes"] / 4)
                # JSON contains the counters themselves. Account for their digits.
                for _ in range(4):
                    m["reply_bytes"] = len(output.encode())
                    m["estimated_text_tokens"] = math.ceil(m["reply_bytes"] / 4)
                    if not args.json:
                        break
                    output = live_output(pid, result, args)
            persist(args, result, dest)
            if args.json or args.brief or "lanes" in result:
                output = live_output(pid, result, args)
        elif args.profile and not args.json and "client" in result:
            m = result["client"]
            output += f"\n{m['wall_ms']:.0f}ms requests={m['requests']} polls={m['polls']}"
        if args.json and "--json" not in sys.argv and (note := diagnostic(result, args)):
            print(note, file=sys.stderr)
        print(output, flush=True)
        # The game may be slow to answer after an input. By now the result is saved and shown.
        if asked := adapter_note(args, result, ask, metrics_root().parent / "Prompted"):
            print(asked, file=sys.stderr if args.json else sys.stdout)    # A JSON reply stays one value.
        if getattr(args, "benchmark_ready", None):
            return 0 if result["readiness"] == "ready" else 1
        if result.get("verdict") in ("FAIL","INCONCLUSIVE"):
            return 1
        return 0 if result["status"] in ("ok", "landed", "matched", "completed", "aimed", "delivered", "requested") else 1
    except SystemExit:
        if not counted:
            excluded_count("parse_errors", args)
        raise
    except KeyboardInterrupt:
        if not counted:
            excluded_count("errors", args)
        interrupted = dict(error="interrupted", stage=stage, delivery=delivery, retry_safe=False)
        run_id = getattr(args, "batch_id", None) or getattr(args, "id", None)
        if delivery != "not_sent" and run_id:
            interrupted.update(id=run_id, recovery="collect "+run_id)
        print(clips.render(interrupted, args.json), file=sys.stderr)
        return 130
    except (WireError, OSError, ValueError, KeyError, TypeError, AttributeError, MemoryError, RecursionError) as error:
        if isinstance(error, MemoryError):
            error = WireError("memory_exhausted")
        if isinstance(error, RecursionError):
            error = WireError("json_too_deep: a JSON file or argument nests too many levels")
        if stage == "connect":
            args.connect_ms = (time.perf_counter()-connecting)*1000
        args.total_cli_ms = args.import_ms + (time.perf_counter()-started)*1000
        if str(error) in ("single_player_only", "peer_required"):
            error = WireError(f"{error}: {command_name(args)} does not run in multiplayer PIE. "
                              f"Instead: {alternative(args)}")
        code = str(error).split(":")[0]
        if not hasattr(args, "error_category") and re.fullmatch("[a-z_]{1,64}", code):
            args.error_category = code
        if getattr(args, "benchmark_ready", None) and not counted:
            pending = isinstance(error, WireError) and str(error).startswith("no_session:")
            if pending:
                args.error_category = None
            args.readiness = "no_session" if pending else "error"
            reply = dict(status=args.readiness, readiness=args.readiness)
            if not pending:
                category = str(error) if isinstance(error, WireError) and re.fullmatch("[a-z_]{1,64}", str(error)) else "startup_error"
                args.error_category = getattr(args, "error_category", category)
                reply["error"] = str(error)[:250]
            excluded_count("invocations" if pending else "errors", args)
            print(json.dumps(reply))
            return 1 if pending else 2
        if isinstance(error, OSError):
            args.error_category = "os_error"
        args.error_category = getattr(args, "error_category", "client_error")
        if not counted:
            excluded_count("errors", args)
        result = {"error": str(error)[:250], **getattr(error, "details", {}), "stage": stage}
        if args.cmd == "doctor" or stage == "connect" or code in ("response_timeout", "capture_timeout", "disconnected", "editor_blocked"):
            result["local"] = local_health(args.pid)
        if args.cmd in ("key", "inputs", "mouse", "stroke", "do", "jump", "plan", "case", "traverse", "click") or getattr(args, "ui_action", None):
            result.update(delivery=delivery, retry_safe=delivery == "not_sent" and stage in ("connect", "select"))
        if hasattr(args, "capture_id") and stage in ("shot", "collect"):
            result.update(id=args.capture_id, recovery="collect "+args.capture_id)
        if hasattr(args, "batch_id") and delivery != "not_sent":
            result.update(id=args.batch_id, failure_receipt=dict(reason=str(error)[:250], state="unverified",
                          failed_step=None, completed_steps=None, last_completed=None, retry_safe=False))
        elif hasattr(args, "id") and (delivery != "not_sent" or args.cmd == "collect"):
            result["id"] = args.id
        print(clips.render(result, args.json), file=sys.stderr)
        if "--json" not in sys.argv and (note := diagnostic(result, args)):
            print(note, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
