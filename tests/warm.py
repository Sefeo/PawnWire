# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Run live tests one after another in a test editor that is already open. See docs/playtests.md.

py -3 -m tests.warm art_live surface_live    each starts in a fresh Play session
py -3 -m tests.warm --map Path/Level         change to /Game/Path/Level, then start Play
py -3 -m tests.warm match_live:join_and_leave,causes   only these checks of a module that names its checks
py -3 -m tests.warm --close                  close the editor, in any state
py -3 -m tests.warm --open --build --engine E:/UE_5.9 --project PATH [modules...]
                                             (--visible shows the editor window, for a check which needs one)
                                             close the old editor, build, open a new one and return when it is
                                             ready, then run the modules
py -3 -m tests.warm --open --private ...     clips and sessions go to a new folder in the test project instead of the
                                             user's. Later commands find that folder by themselves until --close

An editor belongs to the checkout that opened it, because it runs that checkout's plugin. Another checkout is refused.
Add --take to --open or --close to replace or close an editor whose chat has stopped.
"""
import argparse
import ctypes
from contextlib import contextmanager, redirect_stderr, redirect_stdout
import importlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import traceback
import uuid

from cli import pw
from tests import live

connect = live.session
SESSIONS = Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Sessions"
ROOT = Path(__file__).resolve().parents[1]
FOLDER = Path("Saved/PawnWire/Warm")
LOCAL_LEVELS = {None: "start", "/Game/ThirdPerson/Lvl_ThirdPerson": "third",
                "/MoverExamples/Maps/L_CharacterMovementBasics": "mover",
                "/Game/VehicleTemplate/Maps/Lvl_VehicleBasic": "vehicle", "/Game/Variant_Combat/Lvl_Combat": "combat"}
local_pid = None
PRIVATE = "PAWNWIRE_WARM_PRIVATE"    # Set for the process which opens an editor with a folder of its own.


def noted():
    """The data folder of the open editor if it has one of its own, or None. A note of a closed editor is removed."""
    note = FOLDER / "private.json"
    try:
        saved = json.loads(note.read_text(encoding="utf8"))
    except FileNotFoundError:
        return None
    if saved["pid"] in editors("-PawnWireBenchmark"):
        return Path(saved["local"])
    note.unlink()
    return None


def again(words, local):
    """This command in a process with another data folder. Modules read that folder while they are imported."""
    env = dict(os.environ, LOCALAPPDATA=str(local))
    # An empty folder must not cost the editor its caches. Python is named by its path, because the launcher would
    # install another one into the new folder.
    for key, sub in (("UE-LocalDataCachePath", "DerivedDataCache"), ("UE-ZenDataPath", "Zen/Data")):
        cache = Path(os.environ["LOCALAPPDATA"]) / "UnrealEngine/Common" / sub
        if cache.is_dir():
            env.setdefault(key, str(cache))
    if "--private" in words:
        env[PRIVATE] = str(local)
    return subprocess.run([sys.executable, "-B", "-m", "tests.warm", *words], env=env, cwd=ROOT).returncode


def elsewhere(args, words):
    """The exit code when this command had to run with another data folder, or None to go on here."""
    if os.environ.get(PRIVATE) == os.environ["LOCALAPPDATA"]:
        return None
    local = noted()
    if local and os.path.normcase(local) == os.path.normcase(os.environ["LOCALAPPDATA"]):
        return None
    if not args.open:
        return again(words, local) if local else None
    # Only its own data folder leads to the open editor, so that one is closed first.
    if local or args.private and editors("-PawnWireBenchmark"):
        code = again(["--close"] + (["--take"] if args.take else []), local or os.environ["LOCALAPPDATA"])
        if code:
            return code
        (FOLDER / "private.json").unlink(missing_ok=True)
    if not args.private:
        return None
    local = Path(args.project).resolve() / "Saved/PawnWire/Warm" / uuid.uuid4().hex
    (local / "PawnWire/Clips").mkdir(parents=True)
    return again(words, local)


def editors(marker):
    """Unreal editors whose command line holds the marker. It needs nothing from the editor itself."""
    query = ("Get-CimInstance Win32_Process -Filter \"Name='UnrealEditor.exe'\" | "
             "Where-Object CommandLine -like '*%s*' | ForEach-Object ProcessId" % marker.replace("'", "''"))
    reply = subprocess.run(["powershell", "-NoProfile", "-Command", query],
                           capture_output=True, text=True, timeout=60)
    return [int(pid) for pid in reply.stdout.split()]


def owner(pid):
    """The checkout that opened this editor, or None. It is read from the process, so a dead editor owns nothing."""
    query = ("[Console]::OutputEncoding = New-Object Text.UTF8Encoding $false; "
             f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}').CommandLine")
    reply = subprocess.run(["powershell", "-NoProfile", "-Command", query],
                           capture_output=True, encoding="utf8", errors="replace", timeout=60)
    found = re.search(r'-PawnWireCheckout="([^"]+)"', reply.stdout)
    return found[1] if found else None


def check_owner(pids):
    for pid in pids:
        other = owner(pid)
        if other is None or os.path.normcase(other) != os.path.normcase(str(ROOT)):
            raise SystemExit(f"editor {pid} was opened by {other or 'an unknown checkout'}, not by {ROOT}. It runs that "
                             "checkout's plugin. Wait until its chat closes it. If that chat has stopped, use --take "
                             "with --close or --open")


def detached(command, **options):
    """A process that stays when the command which started it ends."""
    # A hidden console, not none at all: PowerShell ends at once without one.
    flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    options.setdefault("stdin", subprocess.DEVNULL)
    try:
        return subprocess.Popen(command, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **options)
    except PermissionError:    # The caller's job does not let a child leave it.
        return subprocess.Popen(command, creationflags=flags, **options)


def editor(wait, take=False):
    """The one open test editor, in any state: in a match, between Play sessions or in one player."""
    deadline = time.monotonic() + wait
    while True:
        found = editors("-PawnWireBenchmark")
        if not take:
            check_owner(found)
        # One that is still starting has no session yet, or no pipe.
        found = [pid for pid in found if pw.local_health(pid)["pipe"] in ("available", "busy")]
        if len(found) == 1:
            return found[0]
        if found:
            raise SystemExit(f"several test editors are open: {found}. Pass --pid")
        if time.monotonic() >= deadline:
            raise SystemExit("no test editor is open. Use --open, or start tools/Start-WarmHost.ps1")
        time.sleep(1)


def close(pid, *, lab=False):
    """Only a benchmark in one-player Play can end itself, so Play is brought back to that first."""
    with connect(pid) as call:
        state = call("describe")
    # A match reports no benchmark time, and a stopped Play has no world.
    if "benchmark_remaining_s" not in state or not state.get("world"):
        from tests.match_live import command
        command(pid, "play", "restart", "--any", "--single")
    windows = ctypes.windll.kernel32
    process = windows.OpenProcess(0x100000, False, pid)    # SYNCHRONIZE
    if not process:
        raise SystemExit(f"cannot observe editor {pid} exit")
    try:
        with connect(pid) as call:
            current = call("describe").get("world")
            try:
                if lab:
                    from tests import lab_setup_live
                    ident = lab_setup_live.arm_close(call, current)
            finally:
                # Even a failed arm must close the requested editor.
                result = call("finish_benchmark", expected_world=current)
                print("close", result["status"], flush=True)
                if lab:
                    live.check(result, "ok")
            if lab:
                # The original connection must outlive the held key. Play will
                # already have ended by the time the terminal receipt arrives.
                receipt = call("collect", id=ident, block=True)
    finally:
        try:
            if windows.WaitForSingleObject(process, 60000):
                raise SystemExit(f"editor {pid} is still closing. Wait before you build")
        finally:
            windows.CloseHandle(process)
    if lab:
        lab_setup_live.verify_close(pid, current, ident, receipt, FOLDER)


def launch(engine, project, build, take=False, visible=False, no_setup=False):
    """Start tools/Start-WarmHost.ps1 on its own and return when it says the editor is ready."""
    found = editors("-PawnWireBenchmark")
    if not take:
        check_owner(found)
    for pid in found:
        close(pid)
    FOLDER.mkdir(parents=True, exist_ok=True)
    log = FOLDER / "launcher.log"
    command = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
               str(ROOT / "tools/Start-WarmHost.ps1"), "-EngineRoot", engine, "-HostRoot", project,
               "-Minutes", "720", "-PythonExe", sys.executable] + (["-Build"] if build else []) + (["-Visible"] if visible else [])
    if no_setup:
        command.append("-NoSetup")
    begin = time.monotonic()
    with log.open("wb") as out:
        launcher = detached(command, stdout=out, stderr=out, cwd=ROOT)
    while True:
        text = log.read_text(encoding="utf8", errors="replace")
        ready = re.search(r"Ready PID=(\d+)", text)
        if ready:
            print(f"ready PID={ready[1]} after {time.monotonic() - begin:.0f} s", flush=True)
            return int(ready[1])
        if launcher.poll() is not None or time.monotonic() - begin > 900:
            raise SystemExit(f"the editor did not open. End of {log}:\n" + text[-3000:])
        time.sleep(1)


def world(pid):
    with connect(pid) as call:
        return call("describe").get("world")


def stop(level=None):
    from tests.art_recheck_live import Stock
    stock = Stock()
    try:
        stock.end_play()
    except RuntimeError as error:    # A level change also works between Play sessions.
        if "not currently running" not in str(error):
            raise
    if level:
        scripting = "editor_toolset.toolsets.python_scripting.PythonScriptingTools"
        try:
            done = stock.tool(scripting, "execute_python",
                              script={"content": "import unreal\nunreal.get_editor_subsystem("
                                                 f"unreal.LevelEditorSubsystem).load_level({level!r})"})
        except RuntimeError as error:
            if str(error) != f"Toolset '{scripting}' not found":
                raise
            # 5.8 exposes SceneTools. Its load_level discards the engine's bool.
            scene = "editor_toolset.toolsets.scene.SceneTools"
            stock.tool(scene, "load_level", level_path=level)
            done = stock.tool(scene, "get_current_level") == level
        if done not in (True, "true", "True"):
            stock.begin_play()    # Leave a usable session behind.
            raise SystemExit(f"level not loaded: {level}")
    return stock


def control(call, action):
    result = call("fixture", command="access_warm_" + action)
    status = result.get("status")
    if status not in (("playing", "pending", "stopped") if action == "status" else ("ok",)):
        raise RuntimeError(f"warm {action} refused: {result}")
    return status


def local_start(pid, old, level=None):
    """Start externally after teardown and after the held-input pipe is free."""
    deadline = time.monotonic() + 60
    requested = False
    status = "unavailable"
    while time.monotonic() < deadline:
        try:
            with connect(pid) as call:
                status = control(call, "status")
                row = call("describe") if requested and status == "playing" else {}
        except (OSError, pw.WireError):
            time.sleep(.1)
            continue
        if not requested and status == "stopped":
            # A lost acknowledgement must never replay the request.
            with connect(pid) as call:
                control(call, LOCAL_LEVELS[level])
            requested = True
        elif row.get("status") == "ok" and row.get("world") and row["world"] != old and row.get("pawn"):
            if level and re.sub(r"^UEDPIE_\d+_", "", row.get("map", "")) != level.rsplit("/", 1)[1]:
                raise RuntimeError(f"wrong PIE level: {row.get('map')}, expected {level}")
            return
        time.sleep(.1)
    raise RuntimeError(f"warm reset timed out: {status}, requested={requested}, level={level}")


def reset(pid, old, level=None):
    if pid != local_pid:
        return start(pid, stop(level), old)
    if level not in LOCAL_LEVELS:
        raise ValueError(f"unsupported test level: {level}")
    with connect(pid) as call:
        status = control(call, "status")
        if status == "playing":
            if call("describe").get("world") != old:
                raise RuntimeError("world changed before reset")
            control(call, "stop")
        elif status != "stopped" or old:
            raise RuntimeError(f"unexpected Play state before reset: {status}")
    local_start(pid, old, level)


def start(pid, stock, old):
    stock.begin_play()
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            if world(pid) not in (None, old):
                return
        except (OSError, pw.WireError):
            pass
        time.sleep(.1)
    raise RuntimeError("Play did not restart within 60 s")


@contextmanager
def session(pid):
    """A test that would close the editor ends Play instead. Play starts again once the pipe is free."""
    ended = []
    try:
        with connect(pid) as call:
            def keep(op, **kw):
                if op == "finish_benchmark" or op == "fixture" and kw.get("command") == "done":
                    old = call("describe").get("world")
                    if pid == local_pid:
                        if kw.get("expected_world", old) != old:
                            raise RuntimeError("world changed before completion")
                        control(call, "stop")
                        ended.append((None, old))
                    else:
                        ended.append((stop(), old))
                    return {"status": "ok"}
                return call(op, **kw)
            yield keep
    finally:
        if ended:
            if pid == local_pid:
                local_start(pid, ended[-1][1])
            else:
                start(pid, *ended[-1])


def main():
    global local_pid
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("modules", nargs="*")
    parser.add_argument("--suite-trial", action="store_true", help="probe an isolated suite launch and exit")
    parser.add_argument("--pid", type=int)
    parser.add_argument("--map")
    parser.add_argument("--wait", type=float, default=150, help="seconds to wait for an editor that is still starting")
    parser.add_argument("--close", action="store_true")
    parser.add_argument("--lab-close", action="store_true", help="verify managed input release during --close")
    parser.add_argument("--open", action="store_true", help="close this checkout's test editor and open a new one")
    parser.add_argument("--build", action="store_true", help="with --open, build the C++ first")
    parser.add_argument("--no-setup", action="store_true", help="with --open, omit -PawnWireSetup")
    parser.add_argument("--visible", action="store_true",
                        help="with --open, show the editor window, for a check which needs one")
    parser.add_argument("--private", action="store_true",
                        help="with --open, keep clips and sessions in a new folder of the test project")
    parser.add_argument("--engine", help="with --open, the engine root")
    parser.add_argument("--project", help="with --open, the test project's folder")
    parser.add_argument("--take", action="store_true",
                        help="with --open or --close, also close an editor that another checkout opened")
    args = parser.parse_args()
    if args.suite_trial:
        if not args.engine or not args.project or any(value for key, value in vars(args).items()
                if key not in ("suite_trial", "engine", "project", "wait")):
            parser.error("--suite-trial requires only --engine and --project")
        from tests import suite_trial
        return suite_trial.verify(args.engine, args.project)
    if args.lab_close and (not args.close or args.take):
        parser.error("--lab-close requires --close on this checkout's editor")
    if args.no_setup and not args.open:
        parser.error("--no-setup needs --open")
    if args.private and not args.open:
        parser.error("--private needs --open")
    if args.take and (not (args.open or args.close) or args.modules and not args.open or args.map and not args.open):
        parser.error("--take only closes or replaces an editor. Its plugin is not this checkout's, so test nothing in it")
    live.session = session    # Before anything imports a test module.
    for module in args.modules:
        if module.startswith("match_live:"):
            from tests import match_live
            try:
                match_live.selected(module.partition(":")[2].split(","))
            except ValueError as error:
                parser.error(str(error))
    if args.open and (not args.engine or not args.project):
        parser.error("--open needs --engine and --project")
    code = elsewhere(args, sys.argv[1:])
    if code is not None:
        sys.exit(code)
    print("clips and sessions:", Path(os.environ["LOCALAPPDATA"]) / "PawnWire", flush=True)
    if args.open:
        pid = launch(args.engine, args.project, args.build, args.take, args.visible, args.no_setup)
        if args.private:
            (FOLDER / "private.json").write_text(json.dumps(dict(pid=pid, local=os.environ["LOCALAPPDATA"])), encoding="utf8")
    else:
        if args.pid and not args.take:
            check_owner([args.pid])
        pid = args.pid or editor(0 if args.close else args.wait, args.take)
    local_pid = pid if (args.modules or args.map or args.lab_close) and pid in editors("-PawnWireLocalReset") else None
    folder = FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    failed = []
    if args.map:
        # Without the leading slash, because Git Bash rewrites /Game into a Windows path.
        level = args.map if args.map.startswith("/") else "/Game/" + args.map
        begin = time.monotonic()
        old = world(pid)
        reset(pid, old, level)
        print(f"level {level} {time.monotonic() - begin:.1f} s")
    for index, module in enumerate(args.modules):
        name, _, only = module.partition(":")
        # Keep each disruptive Lab selector's evidence when a single invocation
        # spans several fresh Play sessions.
        stem = (name + "-" + only if name in ("lab_setup_live", "goal_capture_live", "bug_live", "guard_live")
                and re.fullmatch("[a-z_]+", only) else name)
        log, begin, error, old = folder / (stem + ".log"), time.monotonic(), None, world(pid)
        with log.open("w", encoding="utf8") as out, redirect_stdout(out), redirect_stderr(out):
            try:
                importlib.import_module("tests." + name).verify(pid, *([only.split(",")] if only else []))
            except (Exception, SystemExit) as problem:    # Later tests still run, so one launch shows every failure.
                traceback.print_exc()
                error = f"{type(problem).__name__}: {problem}"
        closing = args.close and not args.lab_close and index == len(args.modules) - 1
        if not closing and world(pid) == old:    # It stopped early and may have left things in the level.
            reset(pid, old)
        print(f"{'FAIL' if error else 'PASS'} {name} {time.monotonic() - begin:.1f} s", error[:600] if error else "",
              f"log={log}" if error else "", flush=True)
        failed += [name] if error else []
    if args.close:
        close(pid, lab=args.lab_close)
        (FOLDER / "private.json").unlink(missing_ok=True)
    sys.exit(bool(failed))


if __name__ == "__main__":
    main()
