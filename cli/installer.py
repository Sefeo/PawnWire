# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Install PawnWire from this copy (a wheel or a checkout) into an Unreal project, replace it and remove it.

Everything is staged in a temporary folder first. The checks, --dry-run and the real run read that
one copy, so the list a dry run prints is the list an install writes. Standard library only.
"""
import contextlib
import ctypes
from datetime import datetime, timezone
import errno
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]      # the folder that holds cli/, in a checkout, a wheel and an install
TYPED = Path(os.path.abspath(__file__)).parents[1]      # the same as it was typed: a link in it can lead to another project
PLUGIN = "Plugins/PawnWire"
CLI = PLUGIN + "/CLI"
COMMAND = f"./{CLI}/pw"         # pw.cmd for PowerShell, the shell script `pw` for Git Bash
MANIFEST = PLUGIN + "/install.json"            # a team commits it, so nothing in it depends on the computer
LOCAL = PLUGIN + "/install.local.json"         # what does: the engine, the date and the folders that a build made here
SKILLS = ("pawnwire", "pawnwire-adapter", "pawnwire-maintain")
# Developers link these folders on purpose, so they are followed. Any other link on the way to a file is not.
LINKABLE = ("plugins", ".claude", ".claude/skills", ".agents", ".agents/skills")
SKILL_COMMAND = "./pw.cmd"      # how every skill names the CLI. A copy gets the installed path instead
ASK_ADAPTER = ("Last step, now, while Unreal is closed: find what PawnWire cannot read in this game and ask the user once "
               'about an adapter. Do this before you report the install as done, as "After an install" in {guide} says.')
MODULES = {"both": ("PawnWire", "PawnWireRecorder", "PawnWireBridge"), "bridge": ("PawnWire", "PawnWireBridge"),
           "recorder": ("PawnWire", "PawnWireRecorder"), "reader": ()}
# Optional: a project still opens after someone deletes the plugin's folder. The platforms repeat the plugin's own list,
# because the editor otherwise asks to update the project file at every start.
ENTRY = {"Name": "PawnWire", "Enabled": True, "Optional": True, "SupportedTargetPlatforms": ["Win64"], "TargetAllowList": ["Editor"]}
TESTED_ENGINES = {(5, 7): "5.7.4", (5, 8): "5.8.4", (5, 9): "5.9.0"}
RENAME_TRIES = 20               # a quarter of a second apart
SPACE = 4 << 30                 # bytes free before a source build, which left 3.2 GB in a new Blueprint project
BUILD_LIMIT_S = 3600
SILENCE_S = 20                  # the build tool says nothing while another build holds its lock
# What a build adds to the project itself. Unreal writes caches into Intermediate/Build when it only starts, so the folder
# of the compiled files, several GB, is named as well.
OUTPUTS = ("Binaries", "Intermediate/Build", "Intermediate/Build/Win64", "Intermediate/Source")
PART = ".pawnwire-part"         # a file on its way to its place, so that a killed install leaves no half file
WORK = "Saved/PWUpdate"         # the previous version waits here while an update builds. Short, for Windows' path limit
KEPT = "PawnWireKept"           # where the user's own versions of installed files go, before anything replaces them
# --example: what to copy from examples/NAME/ in this copy, and where in the project.
CASES = ".pawnwire/cases"       # where `affected` looks for a project's cases
EXAMPLES = {"minimal": ("adapters", ".pawnwire/adapters"), "car": ("WireCar", "Plugins/WireCar"),
            "combat": ("WireCombat", "Plugins/WireCombat"), "strategy": ("WireStrategy", "Plugins/WireStrategy")}


class Refusal(Exception):
    """Stops the install before anything is written. `reason` is stable and meant for programs."""

    def __init__(self, reason, message):
        super().__init__(message)
        self.reason, self.message = reason, message

    def row(self):
        return {"reason": self.reason, "message": self.message}


class BuildFailed(Exception):
    """`reason` tells the project's own errors from everything else."""

    def __init__(self, message, reason="build_failed"):
        super().__init__(message)
        self.reason = reason


def register(sub):
    def command(name, help):
        p = sub.add_parser(name, allow_abbrev=False, help=help)
        p.add_argument("--project", help="the project's folder or its .uproject file (default: here)")
        p.add_argument("--dry-run", action="store_true", help="list every file and change, and write nothing")
        return p

    install = command("install", "install PawnWire into an Unreal project")
    install.add_argument("--modules", choices=tuple(MODULES), default="both",
                         help="both, only live tools, only recording, or only the offline clip reader")
    install.add_argument("--skills", default="auto", metavar="auto|none|PATH",
                         help="where the agent guides go: the folder of the agent this project uses, nowhere, or PATH")
    install.add_argument("--example", choices=tuple(EXAMPLES), help="also copy one example adapter into the project")
    update = command("update", "replace an installed PawnWire with this version")
    update.add_argument("--modules", choices=tuple(MODULES), help="change the modules (default: keep them)")
    for p in (install, update):
        p.add_argument("--engine", metavar="PATH", help="Unreal Engine folder (default: the one the project names)")
        p.add_argument("--build-elsewhere", action="store_true", help="for a project without C++ in a folder that "
                       "Unreal cannot compile in: build in a temporary folder and copy the result")
    command("uninstall", "remove an installed PawnWire")


# The project file ---------------------------------------------------------------------------------

def find_project(path):
    path = Path(os.path.abspath(os.path.expanduser(path)))
    if path.is_file() and path.suffix.lower() == ".uproject":
        return path
    found = sorted(path.glob("*.uproject")) if path.is_dir() else []
    if len(found) == 1:
        return found[0]
    raise Refusal("no_project", f"{path} holds {len(found)} .uproject files. Name one with --project FILE.uproject."
                  if found else f"No .uproject file in {path}. Give the project's folder with --project PATH.")


def read_text(path):
    """(text, function that turns text back into the file's bytes)."""
    return decoded(path.read_bytes())


def decoded(data):
    for mark, encoding in ((b"\xef\xbb\xbf", "utf-8"), (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be"), (b"", "utf-8")):
        if data.startswith(mark):
            return data[len(mark):].decode(encoding), lambda text: mark + text.encode(encoding)


_JSON = json.JSONDecoder(strict=False)


def _skip(text, at):
    return re.compile(r"[ \t\r\n]*").match(text, at).end()


def _children(text, start):
    """[(key, value, start, end)] of the object or array at `start`, and where it closes."""
    closing = {"{": "}", "[": "]"}[text[start]]
    found, at = [], _skip(text, start + 1)
    while text[at] != closing:
        key = None
        if closing == "}":
            key, at = _JSON.raw_decode(text, at)
            at = _skip(text, _skip(text, at) + 1)       # past the colon
        value, end = _JSON.raw_decode(text, at)
        found.append((key, value, at, end))
        at = _skip(text, end)
        if text[at] == ",":
            at = _skip(text, at + 1)
    return found, at


def plugin_entry(text, optional=True, wanted=None):
    """The one replacement that lists PawnWire for the Editor only: {at, removed, added}, or None if it is there.

    Copied binaries load only without "Optional", so `optional` is False for them. `wanted` is another entry to add.

    Undo it by putting `removed` back in place of `added`. Everything else in the file stays as it was.
    """
    _JSON.decode(text)          # the walk below trusts the syntax
    wanted = wanted or {k: v for k, v in ENTRY.items() if optional or k != "Optional"}
    root = _skip(text, 0)
    members, close = _children(text, root)
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = re.search(r"\n([ \t]+)\S", text)
    unit = lines[1] if lines else ""

    def margin(at):
        """The white space before `at` when `at` starts its line, else None."""
        before = text[text.rfind("\n", 0, at) + 1:at]
        return before if lines and not before.strip() else None

    def shown(value, indent):
        if indent is None:
            return json.dumps(value, ensure_ascii=False)
        return json.dumps(value, ensure_ascii=False, indent=unit).replace("\n", newline + indent)

    def append(items, opening, closing, value, key=""):
        """Add a value behind the last of `items` in the container text[opening:closing + 1]."""
        if items:
            last = items[-1]
            start = text.rfind(f'"{last[0]}"', 0, last[2]) if key else last[2]
            indent = margin(start)
            return last[3], last[3], "," + (" " if indent is None else newline + indent) + key + shown(value, indent)
        if not lines:
            return opening + 1, closing, key + shown(value, None)
        line = text[text.rfind("\n", 0, opening) + 1:opening]
        outer = re.match(r"[ \t]*", line)[0]
        return opening + 1, closing, newline + outer + unit + key + shown(value, outer + unit) + newline + outer

    listed = next((m for m in members if m[0].lower() == "plugins"), None)
    if listed is None:
        start, end, added = append(members, root, close, [wanted], '"Plugins": ')
    elif not isinstance(listed[1], list):
        raise ValueError("its Plugins value is not a list")
    else:
        items, last = _children(text, listed[2])
        mine = next((i for i in items if isinstance(i[1], dict) and str(i[1].get("Name")).lower() == "pawnwire"), None)
        if mine:
            merged = {k: v for k, v in {**mine[1], **wanted}.items() if optional or k != "Optional"}
            if {**merged, "Name": mine[1]["Name"]} == mine[1]:
                return None
            start, end = mine[2], mine[3]
            added = shown(merged, margin(start) if "\n" in text[start:end] else None)
        else:
            start, end, added = append(items, listed[2], last, wanted)
    return {"at": start, "removed": text[start:end], "added": added}


def replace(text, change):
    at = change["at"]
    return text[:at] + change["added"] + text[at + len(change["removed"]):]


def put_back(text, change):
    """Undo replace(). When the file was edited or formatted since, take only the PawnWire entry out."""
    added, at = change["added"], change["at"]
    if text[at:at + len(added)] == added:
        return text[:at] + change["removed"] + text[at + len(added):]
    items, mine = listed_entry(text)
    if mine is None:
        return text
    (_, _, start, end), before = items[mine], change["removed"].strip()
    if before:                                  # the project had its own entry, and gets it back
        return text[:start] + before + text[end:]
    return without_entry(text, items, mine)


def listed_entry(text):
    """The members of the Plugins list, and the number of PawnWire's own entry or None."""
    members, _ = _children(text, _skip(text, 0))
    listed = next((m for m in members if m[0].lower() == "plugins" and isinstance(m[1], list)), None)
    items = _children(text, listed[2])[0] if listed else []
    return items, next((n for n, i in enumerate(items) if isinstance(i[1], dict) and str(i[1].get("Name")).lower() == "pawnwire"), None)


def without_entry(text, items, mine):
    _, _, start, end = items[mine]
    if mine:
        start = items[mine - 1][3]
    elif items[1:]:
        end = items[1][2]
    return text[:start] + text[end:]


BROKEN = (ValueError, AttributeError, IndexError, KeyError, TypeError)     # what a file that is not a project file raises


def undone(now, before, after):
    """The text `now` with the change from `before` to `after` taken back, or None when that change is not in it any more.
    Whatever else was edited since stays."""
    if now == after:
        return before
    try:
        entry, was, made = ((items[n] if n is not None else None) for items, n in map(listed_entry, (now, before, after)))
        value = lambda item: item and item[1]
        if value(entry) == value(was):
            return now
        if value(entry) != value(made):
            return None
        if entry and was:
            return now[:entry[2]] + before[was[2]:was[3]] + now[entry[3]:]
        return replace(now, plugin_entry(now, wanted=was[1])) if was else without_entry(now, *listed_entry(now))
    except BROKEN:
        return None


def edit_project(project, edit, note=None):
    """Write the project file with `edit` applied to the text that is in it now. Unreal, Git or the user can write it at any
    time, so it is compared once more just before it is replaced. `note` gets the bytes before and after, before the write."""
    for _ in range(5):
        data = project.read_bytes()
        text, encode = decoded(data)
        new = edit(text)
        if new == text:
            return
        if note:
            note(data, encode(new))
        if linked(part(project)):
            part(project).unlink()
        try:
            part(project).write_bytes(encode(new))
            if project.read_bytes() == data:
                os.replace(part(project), project)
                return
        finally:
            with contextlib.suppress(OSError):
                part(project).unlink(missing_ok=True)
    raise OSError(f"{project} is changed by another program all the time. Close that program")


# The engine and the compiler ----------------------------------------------------------------------

def registry(root, key, name, view=0):
    import winreg
    try:
        with winreg.OpenKey(getattr(winreg, root), key, 0, winreg.KEY_READ | view) as handle:
            return winreg.QueryValueEx(handle, name)[0]
    except OSError:
        return None


def engine_version(engine):
    """(5, 9, 0) from the engine's own file, or None when this is no engine that can build."""
    try:
        data = json.loads((engine / "Engine/Build/Build.version").read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            return None
        version = tuple(data.get(k) for k in ("MajorVersion", "MinorVersion", "PatchVersion"))
        if any(type(v) is not int or v < 0 for v in version):
            return None
    except (OSError, ValueError, KeyError):
        return None
    return version if (engine / "Engine/Build/BatchFiles/Build.bat").is_file() else None


def registered_engine(name):
    """(folder, where it is written) of an engine by the name a project uses for it."""
    found = registry("HKEY_LOCAL_MACHINE", rf"SOFTWARE\EpicGames\Unreal Engine\{name}", "InstalledDirectory", 0x100)
    if found:
        return Path(found), "registry"
    try:
        listed = Path(os.environ["ProgramData"], "Epic/UnrealEngineLauncher/LauncherInstalled.dat")
        data = json.loads(listed.read_text(encoding="utf-8-sig"))
        rows = data.get("InstallationList") if isinstance(data, dict) else None
        for row in rows if isinstance(rows, list) else ():
            if isinstance(row, dict) and row.get("AppName") == "UE_" + name:
                location = row.get("InstallLocation")
                if isinstance(location, str) and location.strip():
                    return Path(location), "Epic launcher"
    except (OSError, ValueError, KeyError):
        pass
    found = registry("HKEY_CURRENT_USER", r"SOFTWARE\Epic Games\Unreal Engine\Builds", name)
    return (Path(found), "registered build") if found else (None, None)


def engine_root(path):
    root = Path(os.path.abspath(path))
    if root.name.lower() == "engine" and not (root / "Engine").is_dir():
        return root.parent
    return root


def find_engine(project, association, given=None):
    wanted = " or ".join(f"{major}.{minor}" for major, minor in sorted(TESTED_ENGINES))
    numbered = re.fullmatch(r"(\d+)\.(\d+)", association)
    requested = tuple(map(int, numbered.groups())) if numbered else None
    if requested and requested not in TESTED_ENGINES:
        raise Refusal("engine_version", f"This project uses Unreal Engine {association}. PawnWire needs {wanted}.")

    # A number identifies a minor. A custom ID or enclosing tree identifies a specific build.
    if given and requested:
        engine, how = None, None
    elif association:
        engine, how = registered_engine(association)
        if engine:
            engine = engine_root(engine)
    else:
        engine = next((p for p in project.parents if engine_version(p)), None)
        how = "the folder above"
    if given:
        explicit = engine_root(given)
        if engine and engine.resolve() != explicit.resolve():
            raise Refusal("engine_version", f"The project points to {engine}, but --engine points to {explicit}.")
        how = "--engine"
        if association and not requested and not engine:
            how += f" (could not verify project ID {association})"
        engine = explicit

    version = engine and engine_version(engine)
    if not version:
        raise Refusal("no_engine", (f"No Unreal Engine that can build in {engine}." if engine else
                      f"Cannot find the engine '{association}' that the project names." if association else
                      "The project names no engine.") + " Give its folder with --engine PATH.")
    actual = ".".join(map(str, version))
    if requested and requested != version[:2]:
        raise Refusal("engine_version", f"The project uses Unreal Engine {association}, but {engine} is {actual}.")
    if version[:2] not in TESTED_ENGINES:
        raise Refusal("engine_version", f"{engine} is Unreal Engine {actual}. PawnWire needs {wanted}.")
    return {"path": str(engine), "version": actual, "found": how, "tested": TESTED_ENGINES[version[:2]]}


def _version(text):
    return tuple(int(part) for part in text.split("."))[:3]


def file_version(path):
    """The version in a program's file, such as (19, 50, 35732) for cl.exe."""
    api, name = ctypes.windll.version, str(path)
    size = api.GetFileVersionInfoSizeW(name, None)
    data = ctypes.create_string_buffer(size)
    value, length = ctypes.c_void_p(), ctypes.c_uint()
    if not size or not api.GetFileVersionInfoW(name, 0, size, data) or not api.VerQueryValueW(
            data, "\\", ctypes.byref(value), ctypes.byref(length)):
        return None
    high, low = ctypes.cast(value, ctypes.POINTER(ctypes.c_uint32 * 4))[0][2:4]
    return high >> 16, high & 0xffff, low >> 16


def compiler_versions():
    """Every installed MSVC x64 compiler, by the version Unreal's build tool reads from cl.exe."""
    where = Path(os.environ.get("ProgramFiles(x86)", ""), "Microsoft Visual Studio/Installer/vswhere.exe")
    if not where.is_file():
        return []
    done = subprocess.run([str(where), "-products", "*", "-prerelease", "-format", "json", "-utf8"], capture_output=True, timeout=60)
    found = []
    for row in json.loads(done.stdout.decode("utf-8", "replace") or "[]"):
        for cl in Path(row["installationPath"], "VC/Tools/MSVC").glob("*/bin/Hostx64/x64/cl.exe"):
            version = file_version(cl)
            if version:
                found.append((version[0] - 5, *version[1:]))
    return sorted(found)


def sdk_versions():
    kits = registry("HKEY_LOCAL_MACHINE", r"SOFTWARE\Microsoft\Windows Kits\Installed Roots", "KitsRoot10", 0x200)
    kits = Path(kits or Path(os.environ.get("ProgramFiles(x86)", ""), "Windows Kits/10"))
    return sorted(_version(p.parents[1].name) for p in kits.glob("Include/10.*/um/Windows.h"))


def compiler_limits(engine):
    """What a build needs from Microsoft, judged by the limits this engine's own file sets."""
    try:
        limits = json.loads(Path(engine, "Engine/Config/Windows/Windows_SDK.json").read_text(encoding="utf-8-sig"))
        banned = []
        for span in limits["BannedVisualCppVersions"]:
            low, high = span.split("-")
            banned.append((_version(low), _version(high)))
        minimum, sdk_min, sdk_max = (_version(limits[k]) for k in ("MinimumVisualCppVersion", "MinVersion", "MaxVersion"))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return [], (14, 38, 33130), (10, 0, 22621), (10, 9, 99999), "14.44", []
    preferred = limits.get("PreferredVisualCppVersions")
    wanted = ".".join(map(str, minimum))
    if isinstance(preferred, list) and preferred and isinstance(preferred[0], str):
        wanted = preferred[0].split("-")[0]
    ranges = []
    for span in preferred if isinstance(preferred, list) else []:
        try:
            low, high = span.split("-")
            ranges.append((_version(low), _version(high)))
        except (AttributeError, ValueError):
            continue
    return banned, minimum, sdk_min, sdk_max, wanted, ranges


def msvc_exclusion(version, banned, minimum):
    if version < minimum:
        return "below Unreal's minimum"
    if any(low <= version <= high for low, high in banned):
        return "excluded by Unreal"
    # Older engine SDK lists can predate the UE 5.9 exclusion for MSVC 14.51.
    if version[:2] == (14, 51):
        return "excluded by PawnWire on all engine versions"
    return None


def find_compiler(engine):
    banned, minimum, sdk_min, sdk_max, wanted, ranges = compiler_limits(engine)
    msvc, sdk = compiler_versions(), sdk_versions()
    reasons = {v: reason for v in msvc if (reason := msvc_exclusion(v, banned, minimum))}
    good = [v for v in msvc if v not in reasons]
    preferred = [v for v in good if any(low <= v <= high for low, high in ranges)]
    good_sdk = [v for v in sdk if sdk_min <= v <= sdk_max]
    text = lambda versions: [".".join(map(str, v)) for v in versions]
    rejected = dict(zip(text(reasons), reasons.values()))
    return {"msvc": text(good), "msvc_preferred": text(preferred), "msvc_rejected": list(rejected), "msvc_exclusions": rejected,
            "windows_sdk": text(good_sdk),
            "ok": bool(good and good_sdk), "wanted": wanted}


def check_compiler(found):
    if found["ok"] or os.environ.get("UE_SDKS_ROOT"):       # a studio's own SDK folder is for Unreal to judge
        return
    missing = []
    if not found["msvc"]:
        details = ", ".join(f"{v} {reason}" for v, reason in found["msvc_exclusions"].items())
        rejected = f" ({details})" if details else ""
        missing.append(f"Microsoft's C++ compiler, MSVC {found['wanted']}{rejected}")
    if not found["windows_sdk"]:
        missing.append("the Windows 11 SDK")
    raise Refusal("no_compiler", f"Building PawnWire needs {' and '.join(missing)}. Open the Visual Studio Installer "
                  "and add 'Desktop development with C++'. The free Build Tools are enough.")


# Other checks -------------------------------------------------------------------------------------

def system(name):
    """A program of Windows by its whole path. By name alone, Windows looks in the current folder first, and that can be a
    downloaded project."""
    return str(Path(os.environ["SystemRoot"], "System32", name))


def batch(command):
    """The command line that runs a batch file, or any program, through cmd.exe. Outside quotes, `&` in the name of a folder
    would start another command, and Python puts quotes only around a value with a space."""
    quoted = [word if re.fullmatch(r"[\w.:/\\=-]+", word, re.ASCII) else f'"{word}"' for word in command[1:]]
    return f'"{system("cmd.exe")}" /d /v:off /s /c ""{command[0]}" {" ".join(quoted)}"'


UNQUOTABLE = "%!^"              # Unreal's Build.bat hands its arguments on with `call`, and that changes these also in quotes


def check_batch_path(path, what):
    if bad := [c for c in UNQUOTABLE if c in str(path)]:
        raise Refusal("path_characters", f"The path of {what}, {path}, has {' and '.join(bad)} in it. Unreal's build script cannot "
                      "handle that. Rename or move the folder and try again.")


def powershell(*args):
    return subprocess.run([system("WindowsPowerShell/v1.0/powershell.exe"), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", *map(str, args)],
                          capture_output=True, timeout=300)


def running(name):
    """[(process id, parent's id, command line or None when Windows hides it)] of programs, by a WMI name pattern."""
    done = powershell("-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-CimInstance Win32_Process "
                      f"-Filter \"Name LIKE '{name}'\" | Select-Object ProcessId,ParentProcessId,Name,CommandLine | "
                      "ConvertTo-Json -Compress")
    if done.returncode:
        raise OSError("cannot list the running programs: " + done.stderr.decode("utf-8", "replace").strip()[:200])
    rows = json.loads(done.stdout.decode("utf-8", "replace").strip() or "[]")
    return [(row["ProcessId"], row["ParentProcessId"], row["CommandLine"])
            for row in (rows if isinstance(rows, list) else [rows]) if re.match(r"(UnrealEditor[-.]|dotnet)", row["Name"], re.I)]


def running_builds():
    """[(process id, parent's id, command line)] of every Unreal build tool."""
    return [row for row in running("dotnet.exe") if "unrealbuildtool.dll" in (row[2] or "").lower()]


def check_editor(project):
    for pid, _, line in running("UnrealEditor%"):
        if line is None:
            raise Refusal("editor_open", f"An Unreal Editor (process {pid}) is running, and Windows does not show "
                          "which project it has open. Close it and try again.")
        for quoted, plain in re.findall(r'"([^"]+\.uproject)"|(\S+\.uproject)', line, re.IGNORECASE):
            named = Path(quoted or plain)
            same = (os.path.normcase(os.path.normpath(named)) == os.path.normcase(project) if named.is_absolute()
                    else named.name.lower() == project.name.lower())
            if same:
                raise Refusal("editor_open", f"This project is open in Unreal Editor (process {pid}). Close it and try again.")


def check_folder(folder, skills, ours=()):
    """Never write over something this installer did not put there. `ours` are folders that are its own already."""
    target = folder / PLUGIN
    if os.path.lexists(target) and PLUGIN not in ours:
        if manifest := read_manifest(folder):
            raise Refusal("already_installed", f"PawnWire {manifest.get('version')} is already installed in {target}, "
                          f"modules: {manifest.get('modules')}. To put this version in its place, run `pw update`. To change "
                          "the modules, run `pw update --modules both`, `bridge`, `recorder` or `reader`. To remove it, run "
                          "`pw uninstall`.")
        raise Refusal("folder_not_ours", f"{target} exists, and this installer did not create it. Move it away first.")
    for place, names, files in os.walk(folder / "Plugins"):
        if "PawnWire.uplugin" in files and Path(place) != target:
            raise Refusal("folder_not_ours", f"{place} already holds a PawnWire plugin. Two copies cannot load together.")
        if any(name.lower().endswith(".uplugin") for name in files):
            names[:] = [n for n in names if n not in ("Binaries", "Content", "Intermediate", "Source")]
    for place in skills:
        for name in SKILLS:
            if os.path.lexists(folder / place / name) and f"{place}/{name}" not in ours:
                raise Refusal("folder_not_ours", f"{folder / place / name} exists, and this installer did not create it. "
                              "Move it away, or use --skills none.")


def example_files(name):
    """{path in the project: file of this copy} for one example."""
    source, destination = EXAMPLES[name]
    root = ROOT / "examples" / name / source
    found = {f"{destination}/{p.relative_to(root).as_posix()}": p for p in own_files(root)}
    cases = (ROOT / "examples" / name).glob("*.pw.json") if found else ()
    return found | {f"{CASES}/{p.name}": p for p in sorted(cases)}


def case_command(name):
    """The command that runs the example's case, and what the editor needs for it."""
    path = next((ROOT / "examples" / name).glob("*.pw.json"))
    case = json.loads(path.read_text(encoding="utf-8"))
    setup = any(str(step).startswith("setup ") for step in case["steps"])
    return {"map": case["map"], "setup": setup,
            "command": f"{COMMAND} case {CASES}/{path.name}" + (" --allow-setup" if setup else "")}


def example_folder(manifest):
    """The plugin folder of the installed example, or None."""
    destination = EXAMPLES.get(manifest.get("example"), ("", ""))[1]
    return destination if destination.startswith("Plugins/") else None


def check_example(folder, name, modules, ours=()):
    """An example is copied whole or not at all, and never over anything."""
    if modules == "reader":
        raise Refusal("example_needs_plugin", "An example is an adapter for the plugin, and `reader` installs none. "
                      "Use --modules both, bridge or recorder.")
    source, destination = EXAMPLES[name]
    files = example_files(name)
    if not files:
        raise Refusal("not_a_bundle", f"This copy of the command line tool has no example '{name}'. "
                      "Run it from the release wheel or from a checkout.")
    theirs = lambda path: Refusal("folder_not_ours", f"{path} exists, and this installer did not create it. The example "
                                  "never writes over a file. Move it away, or leave --example out.")
    if not destination.startswith("Plugins/") and through_link(folder, destination) or through_link(folder, CASES):
        raise Refusal("folder_not_ours", f"{folder / '.pawnwire'} holds a link to another folder, and the example would be "
                      "written there. Leave --example out.")
    for target in files:
        if not target.startswith("Plugins/") and os.path.lexists(folder / target) and target not in ours:
            raise theirs(folder / target)
    if destination.startswith("Plugins/"):
        if destination in ours:
            return
        if os.path.lexists(folder / destination):
            raise theirs(folder / destination)
        for other in other_plugins(folder):
            if other.name.lower() == source.lower() + ".uplugin":
                raise theirs(other.parent)
        return
    declared = lambda path: str(json.loads(path.read_text(encoding="utf-8-sig"))["name"])
    names = {declared(path) for target, path in files.items() if target.startswith(destination + "/")}
    for path in sorted((folder / destination).glob("*.json")):
        try:
            taken = declared(path)
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if taken in names and path.relative_to(folder).as_posix() not in ours:
            raise Refusal("adapter_name_taken", f"{path} already declares an adapter named {taken}. Two adapters with one "
                          "name make both unavailable. Rename or remove it, or leave --example out.")


def project_data(project):
    try:
        data = _JSON.decode(read_text(project)[0])
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def other_plugins(folder, project=None):
    """The .uplugin of every plugin the project has, PawnWire's own aside."""
    extra = project_data(project).get("AdditionalPluginDirectories") if project else None
    roots = [folder / "Plugins", folder / "Mods", *(folder / str(p) for p in extra or ())]
    for root in roots:
        for place, names, files in os.walk(root):
            found = [name for name in files if name.lower().endswith(".uplugin")]
            if found:
                names[:] = [n for n in names if n not in ("Binaries", "Content", "Intermediate", "Source")]
            if Path(place) != folder / PLUGIN:
                yield from (Path(place, name) for name in found)


def own_name(folder, path):
    """The name in the project of a file that a step failed on, also when it failed on the copy of it that an update keeps."""
    path = Path(path)
    name = path.with_name(path.name.removesuffix(PART))
    if name.is_relative_to(folder / KEPT) and (parts := name.relative_to(folder / KEPT).parts[1:]):
        name = folder.joinpath(*parts)
    for place, real in ((folder / WORK / "files", folder), (folder / WORK / "binaries", folder), (folder / WORK / "old", folder / PLUGIN)):
        if name.is_relative_to(place):
            name = real / name.relative_to(place)
    return shown_path(name, folder)


def explained(error, folder, command):
    """{reason, message, next} for a program, from any error that stops a command halfway."""
    again, code = f"run `pw {command}` again", getattr(error, "winerror", None)
    named = isinstance(error, OSError) and (error.filename2 or error.filename)
    name = own_name(folder, named) if isinstance(named, (str, Path)) and named else None
    if getattr(error, "errno", None) == errno.ENOSPC or code in (39, 112):
        return {"reason": "no_space", "message": f"The disk is full. {name or 'A file'} could not be written.",
                "next": f"Free some space and {again}."}
    if name:
        return {"reason": "write_failed", "message": f"{name} cannot be read or changed: {error.strerror}.",
                "next": f"Close the program that uses it, or give yourself access to it, and {again}."}
    step = f"Fix that and {again}." if isinstance(error, BuildFailed) else f"Close programs that use the project and {again}."
    return {"reason": getattr(error, "reason", "write_failed"), "message": str(error), "next": step}


def shown_path(path, folder):
    return path.relative_to(folder).as_posix() if path.is_relative_to(folder) else str(path)


def needing_pawnwire(folder, project, ours=()):
    """Plugins and C++ modules of the project that stop working without PawnWire. `ours` are folders that go with it."""
    listed = project_data(project).get("Plugins") or []
    disabled = {str(p.get("Name")).lower() for p in listed if isinstance(p, dict) and p.get("Enabled") is False}
    found = []
    for path in other_plugins(folder, project):
        if shown_path(path.parent, folder) in ours or path.stem.lower() in disabled:
            continue
        try:
            needs = any(str(p.get("Name")).lower() == "pawnwire" and p.get("Enabled", True)
                        for p in _JSON.decode(read_text(path)[0]).get("Plugins") or ())
        except (ValueError, AttributeError, TypeError):
            needs = b"PawnWire" in path.read_bytes()        # Unreal may read what Python cannot
        if needs:
            found.append(shown_path(path.parent, folder))
    for path in sorted((folder / "Source").rglob("*.Build.cs")):
        if re.search(rb'"PawnWire\w*"', path.read_bytes()):
            found.append(shown_path(path, folder))
    return found


def check_needing(folder, project, ours):
    if found := needing_pawnwire(folder, project, ours):
        raise Refusal("plugins_need_pawnwire", "These need PawnWire, and the project would not build or start without it: "
                      f"{', '.join(found)}. For each plugin, delete its folder, move it out of the project or set "
                      '"Enabled": false for it in the .uproject. For a Build.cs file, take PawnWire out of its modules. '
                      "Then run this again.")


def check_space(folder, need):
    free = shutil.disk_usage(folder).free
    if free < need:
        raise Refusal("no_space", f"{folder.anchor} has {free >> 20} MB free. The install needs {need >> 20} MB.")


def check_python():
    """Run the pw.cmd that will be installed, on the PATH that later commands will see."""
    env = dict(os.environ)
    if sys.prefix != sys.base_prefix:       # uvx puts its own temporary Python first, and it is gone afterwards
        own = os.path.normcase(Path(sys.executable).parent)
        env["PATH"] = os.pathsep.join(p for p in env.get("PATH", "").split(os.pathsep) if os.path.normcase(p) != own)
    # The path goes there as a variable. cmd.exe puts its value in once and does not look for `%` in it again.
    done = subprocess.run(batch(["%PAWNWIRE_PW%", "clip", "--help"]), capture_output=True, timeout=300,
                          env={**env, "PAWNWIRE_PW": str(ROOT / "pw.cmd")})
    if done.returncode:
        raise Refusal("python_missing", "The installed pw.cmd needs Python 3.10 or newer, or uv, on PATH, and finds neither. "
                      "If you have just installed one, open a new terminal and try again.")


# Agent guides -------------------------------------------------------------------------------------

def skill_folders(folder, choice, modules):
    """([folders for the guides], why)."""
    if choice == "none":
        return [], "--skills none"
    if choice != "auto":
        place = Path(os.path.abspath(folder / choice))
        try:
            inside = place.relative_to(folder).as_posix()
        except ValueError:
            inside = "."
        if inside == ".":
            raise Refusal("skills_path", f"--skills must name a folder inside {folder}. The guides give commands that start there.")
        if through_link(folder, inside):
            raise Refusal("skills_path", f"{folder / inside} is a link or lies behind one, and an update or uninstall would "
                          "refuse to touch files there. Name a folder without a link.")
        return [inside], "--skills"
    if modules == "reader":
        return [], "the guides are for the full command line tool, and the reader has only `clip`"
    has = lambda *names: next((n for n in names if (folder / n).exists()), None)
    found = []
    if name := has(".claude", "CLAUDE.md"):
        found.append((".claude/skills", f"{name}: Claude Code"))
    shared = has(".agents", ".codex", "AGENTS.md")
    copilot = None if found else has(".github/copilot-instructions.md", ".github/skills", ".github/agents")
    if name := shared or copilot:
        found.append((".agents/skills", f"{name}: Codex and Copilot"))
    if not found:
        return [], (f"no files of Claude Code, Codex or Copilot here. The guides are in {CLI}/skills; "
                    "--skills PATH copies them to your agent's folder")
    return [place for place, _ in found], ", ".join(why for _, why in found)


def installed_skill(data):
    """A guide with the path of the installed command, which starts at the project's folder."""
    return data.decode("utf-8").replace(SKILL_COMMAND, COMMAND).encode("utf-8")


# Staging, writing and undoing ---------------------------------------------------------------------

def own_files(folder):
    return [p for p in sorted(folder.rglob("*")) if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"]


def check_bundle():
    listed = ROOT / "install/product.txt"
    entries = listed.read_text(encoding="utf-8").split() if listed.is_file() else []
    if not entries or not all((ROOT / entry).exists() for entry in entries):
        raise Refusal("not_a_bundle", "This copy of the command line tool has no plugin beside it. "
                      "Run this from the release wheel or a checkout.")


def installed_batch(text):
    """pw.cmd as it is installed, where `uninstall` deletes it while cmd.exe is in it.

    cmd.exe reads its next line after a command, and fails when the file is gone. It reads a whole line before the first
    command on it runs, so each run line also says what to do then: leave the batch and hand the run's exit code on.
    A script that called pw.cmd goes on. The arguments are never looked at, so no character in them can break this.
    """
    after = rb' & if not exist "%~f0" ((goto) 2>nul & call "%ComSpec%" /c exit /b %%errorlevel%%)'
    return re.sub(rb'(?m)^([ \t]*".* %\*)$', lambda match: match[1] + after, text)


def stage(temp, modules, skills, example=None):
    """Build the installed tree in a temporary folder, laid out like the project."""
    if modules == "reader":
        done = powershell("-File", ROOT / "install/Stage-Reader.ps1", "-Destination", temp / CLI)
    else:
        done = powershell("-File", ROOT / "install/Stage-Profile.ps1", "-Destination", temp / PLUGIN, "-Profile", modules)
    if done.returncode:
        raise OSError("staging failed: " + " ".join((done.stderr or done.stdout).decode("utf-8", "replace").split())[:400])

    def put(name, data):
        (temp / name).parent.mkdir(parents=True, exist_ok=True)
        (temp / name).write_bytes(data)

    # Git can check either file out with the other line end, and then cmd.exe or sh trips over it.
    lines = lambda name: (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
    put(PLUGIN + "/LICENSE", lines("LICENSE"))
    # A team commits this folder. Git then passes over what each computer records or builds in it.
    put(PLUGIN + "/.gitignore", f"/{PurePosixPath(LOCAL).name}\n/Binaries/\n/Intermediate/\n__pycache__/\n".encode())
    put(CLI + "/pw", lines("install/pw.sh"))
    put(CLI + "/pw.cmd", installed_batch(lines("pw.cmd")).replace(b"\n", b"\r\n"))
    if modules != "reader":
        for path in own_files(ROOT / "cli"):
            put(f"{CLI}/{path.relative_to(ROOT).as_posix()}", path.read_bytes())
        skills = [CLI + "/skills", *skills]
    for name in SKILLS:
        for path in own_files(ROOT / "skills" / name) if skills else ():
            data = installed_skill(path.read_bytes())
            for place in skills:
                put(f"{place}/{path.relative_to(ROOT / 'skills').as_posix()}", data)
    for name, path in (example_files(example).items() if example else ()):
        put(name, path.read_bytes())
    return {p.relative_to(temp).as_posix(): digest(p.read_bytes()) for p in own_files(temp)}


def digest(data):
    """A file's fingerprint. Git may turn LF into CRLF and back, and that is not a change of the user's."""
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def part(path):
    return path.with_name(path.name + PART)


def write_whole(path, data):
    """Write a file so that it is either the old one or the new one, even when this process is killed."""
    if linked(part(path)):
        part(path).unlink()         # never write through someone's link
    part(path).write_bytes(data)
    if path.is_file() and not linked(path):
        path.chmod(stat.S_IWRITE)   # Perforce and Git LFS make files read-only, and Windows then refuses to replace them
    os.replace(part(path), path)


def linked(path):
    """Whether this is a symbolic link or a junction. What is behind it belongs to someone else."""
    try:
        return path.lstat().st_reparse_tag in (stat.IO_REPARSE_TAG_SYMLINK, stat.IO_REPARSE_TAG_MOUNT_POINT)
    except (OSError, ValueError):
        return False


def plain(name):
    """Whether `name` is written the way this installer writes one: a/b/c, with no way up or out of the folder."""
    return isinstance(name, str) and not re.search(r'[\\:*?"<>|\x00-\x1f]', name) and all(
        part and part == part.rstrip(". ") for part in name.split("/"))


def through_link(folder, name):
    """Whether a link that nobody expects stands at `name` or on the way to it."""
    ways = [PurePosixPath(name), *PurePosixPath(name).parents][:-1] if name != "." else []
    return any(str(way).lower() not in LINKABLE and linked(folder / way) for way in ways)


def reached(folder, name):
    """The path of a name from a record or a journal, checked just before it is used. A downloaded project can bring both."""
    if not plain(name) or through_link(folder, str(PurePosixPath(name).parent)):
        raise ValueError(f"{name} is behind a link or outside the project")
    return folder / name


def home(name):
    """The folder that an installed file belongs to and that only an install creates, or None."""
    for place in (PLUGIN, *(to for _, to in EXAMPLES.values() if to.startswith("Plugins/"))):
        if name.startswith(place + "/"):
            return place
    parts = name.split("/")
    return next(("/".join(parts[:n + 1]) for n, part in enumerate(parts[:-1]) if part in SKILLS), None)


def ours_to_write(folder, name):
    """Whether an install puts files at this name. No record makes this installer touch another one."""
    if not plain(name):
        return False
    top = home(name)        # a link below it is the user's, and `behind_link` leaves it alone
    above = PurePosixPath(top or name).parent
    return (top is not None or name.startswith((CASES + "/", EXAMPLES["minimal"][1] + "/"))) and not through_link(folder, str(above))


def ours_to_make(folder, name):
    """Whether an install can have made this folder. It is removed only when it is empty."""
    return plain(name) and not through_link(folder, str(PurePosixPath(home(name + "/x") or name + "/x").parent))


def behind_link(folder, name):
    """Whether a link now stands where the install made a folder."""
    top = home(name)
    return top is not None and any(linked(folder / p) for p in map(str, PurePosixPath(name).parents)
                                   if p == top or p.startswith(top + "/"))


def read_manifest(folder):
    """The record of an install, or None when there is none that can be trusted."""
    if linked(folder / PLUGIN):
        return None
    try:
        found = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
        change = found.setdefault("uproject", None)
        folders = [*found["folders"], *(f"{place}/{SKILLS[0]}" for place in found.get("skills") or [])]
        known = (found["state"] in ("writing", "complete") and found["format"] == 1
                 and found.get("modules", "both") in MODULES and (found.get("example") or "minimal") in EXAMPLES
                 and all(isinstance(value, str) for value in found["files"].values())
                 and all(ours_to_write(folder, name) for name in found["files"])
                 and all(ours_to_make(folder, name) for name in folders)
                 and (change is None or isinstance(change["at"], int) and change["at"] >= 0
                      and isinstance(change["removed"], str) and isinstance(change["added"], str)))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None
    try:
        made = json.loads((folder / LOCAL).read_text(encoding="utf-8"))["outputs"] if (folder / LOCAL).exists() else found.get("outputs")
        found["outputs"] = [name for name in OUTPUTS if name in (made or ())]       # installs before 1.0 had it in install.json
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        found["outputs"] = []
    found["files"] = {name: mark for name, mark in found["files"].items() if not behind_link(folder, name)}
    return found if known else None


def write_manifest(folder, manifest):
    """When the shared record says `complete`, everything is, so then it goes last. Before that it goes first, because it says
    what a killed run has to clear away."""
    shared = {key: value for key, value in manifest.items() if key not in ("engine", "written", "outputs")}
    steps = [lambda: write_json(folder / MANIFEST, shared), lambda: write_local(folder, manifest)]
    for step in reversed(steps) if manifest["state"] == "complete" else steps:
        step()


def write_local(folder, manifest):
    write_json(folder / LOCAL, {key: manifest[key] for key in ("engine", "written", "outputs") if key in manifest})


def write_json(path, data):
    write_whole(path, (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))


def json_file(path):
    try:
        found = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return {}
    return found if isinstance(found, dict) else {}


def build_files(owner, *copies):
    """The files in the Binaries of a project or plugin that a build of its editor made. The rest is the user's.

    Unreal keeps no list and adds files later, so this goes by its names and by what the files say. `UnrealEditor.modules` and
    `.uclasses` name the modules, and a `.target` says that it is an editor's. A module's files are UnrealEditor-NAME.dll and
    .pdb, with a number or `.patch_N` after hot reload. They come first in the list: whoever removes them can start again.
    `copies` are other places of the same Binaries, whose module names count as well.
    """
    modules, lists, programs = {owner.name, *(p.stem for kind in ("*.uproject", "*.uplugin") for p in owner.glob(kind))}, [], []
    if owner.name == PurePosixPath(PLUGIN).name:
        modules |= {*MODULES["both"]}
    for place in (owner, *copies):
        if linked(place / "Binaries") or linked(place / "Binaries/Win64") or not (place / "Binaries/Win64").is_dir():
            continue
        for path in sorted((place / "Binaries/Win64").iterdir()):
            if linked(path) or not path.is_file():
                continue
            if re.fullmatch(r"UnrealEditor(-Win64-\w+)?\.(modules|uclasses)", path.name):
                named = json_file(path).get("Modules")
                modules |= {*named} if isinstance(named, dict) else set()
            elif path.suffix != ".target" or json_file(path).get("TargetType") != "Editor":
                if place == owner:
                    programs.append(path)
                continue
            if place == owner:
                lists.append(path)
    known = {name.lower() for name in modules}
    form = r"UnrealEditor-(.+?)(-Win64-\w+)?(-\d{4})?(\.patch_\d+)?(\.exe|\.dll)?\.(dll|pdb|exe|exp|lib|ilk|map)"
    return [p for p in programs if (match := re.fullmatch(form, p.name)) and match[1].lower() in known] + lists


def foreign(owner):
    """The files in the Binaries of a project or plugin that no build of its editor made."""
    made = set(build_files(owner))
    return [p for p in below(owner / "Binaries") if p not in made]


def remove_build(failed, folder, name="."):
    """Remove what a build made in the Binaries of the project or of one plugin, and the folder when nothing else is in it."""
    before = len(failed)
    for path in build_files(folder / name):
        if len(failed) > before and path.suffix in (".modules", ".uclasses", ".target"):
            break               # the next run finds the rest by them
        attempt(failed, folder, unlink, path)
    remove_empty(failed, folder / name, ["Binaries", "Binaries/Win64"])


def put_build(source, owner):
    """Replace what a build made in the Binaries of `owner` by the copy in source/Binaries. Other files stay, and a file that
    is the same already can be in use."""
    copies = [p.relative_to(source) for p in below(source / "Binaries")]
    for path in build_files(owner, source):
        if path.relative_to(owner) not in copies:
            unlink(path)
    for name in copies:
        (owner / name).parent.mkdir(parents=True, exist_ok=True)
        if not (owner / name).is_file() or (owner / name).read_bytes() != (source / name).read_bytes():
            unlink(owner / name)
            shutil.copy2(source / name, owner / name)


def installed_plugins(folder, manifest):
    return [n for n in (PLUGIN, example_folder(manifest)) if n and not linked(folder / n)]


def generated(folder, plugins):
    """What Unreal's build and Python add to these plugins: files, and folders that go whole."""
    caches = [p for p in below(folder / CLI, folders=True) if p.name == "__pycache__"] if PLUGIN in plugins else []
    return [*caches, *(p for n in plugins for p in (folder / n / "Intermediate", *build_files(folder / n)) if p.exists())]


def remove_generated(failed, folder, plugins):
    for path in generated(folder, plugins):
        if path.is_dir():
            attempt(failed, folder, remove_tree, path)
    for name in plugins:
        remove_build(failed, folder, name)


def own_build(folder, project, manifest):
    """The build folders in the project itself that came with this install and can go with it. A project without its own C++
    had none before. A C++ project needs them to open, and so may another plugin that has built something since."""
    if (folder / "Source").exists() or built_by_others(folder, project, installed_plugins(folder, manifest)):
        return []
    return [n for n in OUTPUTS if n in (manifest.get("outputs") or ()) and (folder / n).is_dir() and not through_link(folder, n)]


def remove_own_build(failed, folder, names):
    for name in names:
        remove_build(failed, folder) if name == "Binaries" else attempt(failed, folder, remove_tree, folder / name)
    remove_empty(failed, folder, ["Intermediate"] if names else [])


def below(folder, folders=False):
    """Every file under the folder, or every folder. A link is one entry, and nothing behind it is looked at."""
    for entry in sorted(folder.iterdir()) if folder.is_dir() and not linked(folder) else ():
        link = linked(entry)
        if link or entry.is_dir() == folders:
            yield entry
        if entry.is_dir() and not link:
            yield from below(entry, folders)


def records(folder):
    """The installer's own files, also half written."""
    return {place for name in (MANIFEST, LOCAL) for place in (folder / name, part(folder / name))}


def not_ours(folder, manifest):
    """Files in the places of an install that it did not write, or that someone has changed since."""
    written = manifest["files"]
    found = [name for name, mark in written.items() if (folder / name).is_file() and digest((folder / name).read_bytes()) != mark]
    known = {folder / n for n in written} | {part(folder / n) for n in written} | records(folder)
    added = generated(folder, installed_plugins(folder, manifest))
    for name in manifest["folders"]:
        if name in (PLUGIN, example_folder(manifest)) or name.endswith(tuple("/" + skill for skill in SKILLS)):
            found += [p.relative_to(folder).as_posix() for p in below(folder / name)
                      if p not in known and not any(a == p or a in p.parents for a in added)]
    return sorted(set(found))


def remove_tree(path):
    if linked(path):
        return os.rmdir(path) if path.is_dir() else os.unlink(path)     # the link alone

    def writable(function, name, _):
        os.chmod(name, stat.S_IWRITE)
        function(name)
    shutil.rmtree(path, onerror=writable)


def attempt(failed, folder, function, path):
    """Do one step of a removal. A file that is in use is named instead of stopping the rest."""
    try:
        function(path)
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        failed.append(shown_path(path, folder))


def unlink(path):
    if linked(path):
        remove_tree(path)
    elif path.is_file():
        path.chmod(stat.S_IWRITE)
        path.unlink()


def remove_empty(failed, folder, names):
    for name in reversed(names):
        if not linked(folder / name) and not behind_link(folder, name) and (folder / name).is_dir() and not any((folder / name).iterdir()):
            attempt(failed, folder, Path.rmdir, folder / name)


def built_by_others(folder, project, ours):
    """Other plugins of the project that have built files. Their build may use the project's own. `ours` go with the install."""
    return [p.stem for p in other_plugins(folder, project)
            if shown_path(p.parent, folder) not in ours and any((p.parent / n).is_dir() for n in ("Binaries", "Intermediate"))]


def take_back(folder, project, manifest):
    """Remove what an install wrote, and nothing else. Return the names of what stays.

    Every step can be repeated, and the manifest goes last. So a stop in the middle leaves the next run enough to go on.
    """
    left = not_ours(folder, manifest)
    failed = []

    def restore(path):      # first, because Unreal refuses a project that names a missing plugin
        part(path).unlink(missing_ok=True)
        try:
            edit_project(path, lambda text: put_back(text, manifest["uproject"]))
        except BROKEN as error:
            raise ValueError(f"{path} cannot be read") from error

    if manifest["uproject"]:
        attempt(failed, folder, restore, project)
    # The descriptors go before the rest, so Unreal ignores whatever a locked file leaves behind.
    for name in sorted(manifest["files"], key=lambda n: not n.endswith(".uplugin")):
        attempt(failed, folder, unlink, part(folder / name))
        if name not in left:
            attempt(failed, folder, unlink, folder / name)
    remove_generated(failed, folder, installed_plugins(folder, manifest))
    remove_own_build(failed, folder, own_build(folder, project, manifest))
    if not left and not failed:
        for path in sorted(records(folder), key=lambda p: p == folder / MANIFEST):
            attempt(failed, folder, unlink, path)
    remove_empty(failed, folder, manifest["folders"])
    return left + failed


def check_no_build(project):
    for pid, _, line in running_builds():
        if os.path.normcase(project) in os.path.normcase(line):
            raise Refusal("install_running", f"The build of an interrupted install is still running (process {pid}). "
                          "Try again when it has ended.")


def unfinished(folder, project):
    """The manifest of an install that was killed halfway and can be cleared away, or None."""
    target = folder / PLUGIN
    manifest = read_manifest(folder)
    if not manifest:        # killed before it wrote its manifest: at most an empty folder
        if target.is_dir() and not linked(target) and set(target.iterdir()) <= records(folder) - {folder / MANIFEST}:
            return {"files": {}, "folders": [PLUGIN], "uproject": None}
        return None
    if manifest["state"] == "complete":
        return None
    changed = not_ours(folder, manifest)
    if changed:
        raise Refusal("unfinished_install", "An earlier install or removal stopped halfway, and these files are not as it "
                      f"left them: {', '.join(changed[:5])}{' and more' if changed[5:] else ''}. Move them out of the project "
                      "and try again. The rest is then cleared away by itself. `pw uninstall` moves them into "
                      f"{KEPT} for you.")
    check_no_build(project)
    return manifest


def interrupted(work):
    """The journal of a change that was not finished, or None. Without the previous folder, nothing was changed yet."""
    if not (work / "journal.json").is_file():
        return None
    folder = work.parents[1]
    straight = lambda name: plain(name) and not through_link(folder, name)
    build = lambda name: straight(name) and PurePosixPath(name).name in ("Binaries", "Intermediate")
    written = lambda name: name == LOCAL or ours_to_write(folder, name)
    checks = {"new": written, "folders": lambda name: ours_to_make(folder, name), "saved": build, "absent": build,
              "adapters": lambda name: name == "." or straight(name + "/Intermediate/Build")}
    try:
        copies = [work, *work.iterdir(), *below(work / "files"), *below(work / "binaries"), *below(work / "binaries", folders=True)]
        journal = json.loads((work / "journal.json").read_text(encoding="utf-8"))
        fits = (not any(map(linked, copies)) and all(written(p.relative_to(work / "files").as_posix()) for p in below(work / "files"))
                and all(isinstance(journal[key], list) and all(map(check, journal[key])) for key, check in checks.items()))
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        fits = False
    if not fits:
        raise Refusal("unfinished_install", f"{work / 'journal.json'} says that an update stopped halfway, but this installer "
                      f"did not write it. Nothing was changed. Move the folder {work} away and try again.")
    return None if finished(folder, journal) or not journal.get("in_place") and not (work / "old").is_dir() else journal


def finished(folder, journal):
    """Whether everything of this update was written, and only its work folder was not removed yet."""
    if not journal.get("in_place"):     # until the rename there is no `old`, and the record is still that of the old version
        return (folder / WORK / "old").is_dir() and (read_manifest(folder) or {}).get("state") == "complete"
    try:
        return json.loads((folder / LOCAL).read_text(encoding="utf-8"))["written"] == journal["written"]
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return False


def finish(folder):
    """Remove the work folder of a complete update. What a virus scanner still holds goes at the next run."""
    work = folder / WORK
    for _ in range(RENAME_TRIES):
        try:
            unlink(work / "journal.json")
            break
        except OSError:
            time.sleep(.25)
    attempt([], folder, remove_tree, work)
    remove_empty([], folder, ["Saved"])


def changed_since(folder, journal):
    """{name: where it is} of the files that a restore would delete or replace, and that the stopped update did not write."""
    files = (read_manifest(folder) or {}).get("files", {})
    copies = folder / WORK / "files"
    names = [*journal["new"], *(p.relative_to(copies).as_posix() for p in below(copies))]
    if not journal.get("in_place"):
        built = generated(folder, [PLUGIN])
        names += [p.relative_to(folder).as_posix() for p in below(folder / PLUGIN) if not any(b == p or b in p.parents for b in built)]

    def same(name):
        now = digest((folder / name).read_bytes())
        return now == files.get(name) or (copies / name).is_file() and now == digest((copies / name).read_bytes())
    builds = [folder / name for name in journal["saved"] if not through_link(folder, name)]
    theirs = [p for place in builds for p in foreign(place.parent) if not linked(p)
              and (copy := folder / WORK / "binaries" / p.relative_to(folder)).is_file() and copy.read_bytes() != p.read_bytes()]
    return {p.relative_to(folder).as_posix(): p for p in theirs} | {name: folder / name for name in names if folder / name not in records(folder) and not name.endswith(PART)
            and not behind_link(folder, name) and (linked(folder / name) or (folder / name).is_file() and not same(name))}


def restore(folder, project, saved=None):
    """Put the previous version back after an update that failed or was killed. Return what could not be put back.

    The previous version's folder returns last. Until then, every step can be done again. What someone changed since goes to
    PawnWireKept first, and `saved` then says which files and where.
    """
    work = folder / WORK
    failed, saved = [], {} if saved is None else saved
    journal = interrupted(work)
    if journal:
        try:        # moved, so that a second run does not save them again
            if mine := changed_since(folder, journal):
                saved.update({"in": keep(folder, mine, move=True), "files": sorted(mine)})
        except OSError as error:
            return [own_name(folder, getattr(error, "filename", None) or KEPT)]

        def copy_back(target):
            source = work / "files" / target.relative_to(folder)
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.is_file() or target.read_bytes() != source.read_bytes():
                write_whole(target, source.read_bytes())
            shutil.copymode(source, target)

        def each(names, *functions):
            """The user can have linked a folder since the update stopped. What is behind it is left alone."""
            for name in names:
                for function in () if behind_link(folder, name) else functions:
                    attempt(failed, folder, lambda path: function(reached(folder, name)), folder / name)

        each(journal["new"], lambda path: unlink(part(path)), unlink)
        each([p.relative_to(work / "files").as_posix() for p in below(work / "files")], lambda path: unlink(part(path)), copy_back)

        def project_back(path):
            part(path).unlink(missing_ok=True)
            before = (work / "uproject").read_bytes()
            after = (work / "uproject.new").read_bytes() if (work / "uproject.new").is_file() else before

            def edit(text):
                found = undone(text, decoded(before)[0], decoded(after)[0])
                if found is None:       # their file stays as it is, and they get the one from before the update to compare
                    saved["uproject"] = keep(folder, {path.name: work / "uproject"}) + "/" + path.name
                return text if found is None else found
            edit_project(path, edit)
            for name in ("uproject.new", "uproject"):
                (work / name).unlink(missing_ok=True)
        if (work / "uproject").is_file():
            attempt(failed, folder, project_back, project)
        for name in journal["saved"]:
            attempt(failed, folder, lambda path: put_build((work / "binaries" / name).parent, reached(folder, name).parent), folder / name)
        for name in journal["absent"]:
            if name.endswith("Intermediate"):
                attempt(failed, folder, lambda path: remove_tree(reached(folder, name)), folder / name)
            elif not through_link(folder, name):
                remove_build(failed, folder, str(PurePosixPath(name).parent))
        # An adapter may have been compiled against the new headers already. Its next build starts afresh.
        for name in journal["adapters"]:
            place = "Intermediate/Build" if name == "." else name + "/Intermediate/Build"
            attempt(failed, folder, lambda path: remove_tree(reached(folder, place)), folder / place)
        if not journal.get("in_place"):
            if not failed and (folder / PLUGIN).exists():
                attempt(failed, folder, remove_tree, folder / PLUGIN)
            if not failed:
                attempt(failed, folder, lambda p: os.rename(work / "old", p), folder / PLUGIN)
        remove_empty(failed, folder, journal["folders"])
    if not failed:
        attempt(failed, folder, remove_tree, work)
        remove_empty(failed, folder, ["Saved"])
    return failed


def saved_text(saved):
    """What a restore moved out of the way, in words."""
    lines = []
    if saved.get("files"):
        lines.append(f"Files that were changed since the update started, saved in {saved['in']}: {', '.join(saved['files'])}.")
    if saved.get("uproject"):
        lines.append("The PawnWire entry in your .uproject was edited since the update started, so the file was left as it is. "
                     f"The one from before the update is {saved['uproject']}. Compare the two entries.")
    return lines


def recover(folder, project, dry_run, say, answer):
    """Undo an update that was killed, before anything else looks at the project."""
    work = folder / WORK
    if interrupted(work):
        if dry_run:
            raise Refusal("unfinished_install", "An update of this project stopped halfway. Run `pw update` or "
                          "`pw uninstall` without --dry-run: it first puts the previous version back.")
        check_editor(project)
        check_no_build(project)
        say("An update stopped halfway. Putting the previous version back.")
        saved = {}
        left = restore(folder, project, saved)
        if saved.get("files") or saved.get("uproject"):
            answer["saved"] = saved
        if left:
            raise Refusal("unfinished_install", "An update stopped halfway, and these cannot be put back: "
                          f"{', '.join(left[:5])}. Close the programs that use them, or make them writable if they are "
                          "read-only. Then run the same command again: it goes on from there.")
    elif work.is_dir() and not dry_run:     # nothing was changed yet, or the update was complete
        remove_tree(work)
        remove_empty([], folder, ["Saved"])


def keep(folder, files, move=False):
    """Save the user's own versions of installed files. `files` is {name in the project: where it is now}."""
    if not files:
        return None
    if linked(folder / KEPT):
        raise OSError(f"{folder / KEPT} is a link. Your own versions of files are saved there, so it has to be a normal folder")
    stamp, number = datetime.now().strftime("%Y%m%d-%H%M%S"), 1
    place = folder / KEPT / stamp
    while place.exists():
        number += 1
        place = folder / KEPT / f"{stamp}-{number}"
    for name, source in files.items():
        (place / name).parent.mkdir(parents=True, exist_ok=True)
        (move_file if move or linked(source) else shutil.copy2)(source, place / name)
    return place.relative_to(folder).as_posix()


OTHER_DRIVE = 17                # Windows cannot rename across drives, and a linked Plugins folder can lie on another one


def move_file(source, target):
    try:
        os.replace(source, target)
    except OSError as error:
        if error.winerror != OTHER_DRIVE or linked(source):
            raise
        shutil.copy2(source, target)
        unlink(source)


@contextlib.contextmanager
def one_at_a_time(project):
    """Windows drops this lock when the process ends, however it ends."""
    import msvcrt
    name = hashlib.sha256(os.path.normcase(project).encode("utf-8")).hexdigest()[:16]
    handle = os.open(Path(tempfile.gettempdir(), f"pawnwire-{name}.lock"), os.O_CREAT | os.O_RDWR | os.O_TEMPORARY)
    try:
        try:
            msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
        except OSError:
            raise Refusal("install_running", "Another PawnWire install, update or removal of this project is running. "
                          "Wait until it ends.") from None
        yield
    finally:
        os.close(handle)


def compiler_pin(compiler):
    # Older UBT can prefer a locally installed compiler that PawnWire excludes.
    # Leave a studio SDK and ordinary single-policy installations under UBT control.
    if compiler and compiler.get("msvc_rejected") and compiler["msvc"] and not os.environ.get("UE_SDKS_ROOT"):
        return max(compiler.get("msvc_preferred") or compiler["msvc"], key=_version)
    return None


def build_command(engine, project, compiler=None):
    # The type finds a C++ project's own editor target, and Unreal's for a Blueprint project.
    command = [str(Path(engine, "Engine/Build/BatchFiles/Build.bat")), "-TargetType=Editor", "Win64", "Development",
               f"-Project={project}", "-WaitMutex", "-NoHotReloadFromIDE"]
    if version := compiler_pin(compiler):
        command.append(f"-CompilerVersion={version}")
    return command


TOOLCHAIN = re.compile(r"\bUsing .+? (14\.\d+\.\d+)(?:\.\d+)? toolchain\b")


def build(command, log, say):
    """Compile the project's editor with the plugin in it. The whole output goes to `log`."""
    errors, stopped, waiting = [], [], []
    selected = set()
    heard = threading.Event()

    def watch():
        """Unreal builds one at a time and waits without a word. Say so once."""
        while child.poll() is None and not waiting:
            if heard.wait(SILENCE_S):
                heard.clear()
                continue
            try:
                others = [str(pid) for pid, parent, _ in running_builds() if parent != child.pid]
            except (OSError, ValueError, subprocess.SubprocessError):
                others = []
            if others and child.poll() is None:
                waiting.append(True)
                say(f"  Waiting: another Unreal build is running (process {', '.join(others)}). This one starts when it ends.")

    def stop():
        subprocess.run([system("taskkill.exe"), "/PID", str(child.pid), "/T", "/F"], capture_output=True)

    def out_of_time():
        stopped.append(True)
        stop()

    with open(log, "wb") as out, subprocess.Popen(batch(command), stdin=subprocess.DEVNULL,
                                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as child:
        limit = threading.Timer(BUILD_LIMIT_S, out_of_time)
        limit.daemon = True
        limit.start()
        threading.Thread(target=watch, daemon=True).start()
        try:
            for raw in child.stdout:
                heard.set()
                out.write(raw)
                line = raw.decode("utf-8", "replace").strip()
                choice = TOOLCHAIN.search(line)
                if choice:
                    selected.add(choice[1])
                if re.match(r"\[\d+/\d+\]", line):
                    say("  " + line)
                elif "waiting for existing script" in line and not waiting:       # the lock of Build.bat itself
                    waiting.append(True)
                    say("  Waiting: another Unreal build is running. This one starts when it ends.")
                elif re.search(r"\berror\b[^:]*:|^ERROR|^Unable to ", line, re.IGNORECASE) and line not in errors:
                    errors.append(line)
            code = child.wait()
        except BaseException:
            stop()
            child.wait()
            raise
        finally:
            limit.cancel()
    if stopped:
        raise BuildFailed(f"The build did not end within {BUILD_LIMIT_S // 60} minutes and was stopped.")
    if Path(command[0]).name.lower() == "build.bat":
        # Build.bat lives under Engine/Build/BatchFiles. Check studio SDK overrides too.
        banned, minimum, *_ = compiler_limits(Path(command[0]).resolve().parents[3])
        requested = next((a.split("=", 1)[1] for a in command if a.startswith("-CompilerVersion=")), None)
        for version in sorted(selected):
            if reason := msvc_exclusion(_version(version), banned, minimum):
                raise BuildFailed(f"Unreal selected MSVC {version}, {reason}. Choose a compatible compiler and rebuild.")
            if requested and version != requested:
                raise BuildFailed(f"Unreal selected MSVC {version} despite requesting {requested}. Check the build configuration.")
        if not selected and not code:
            say("Unreal did not report an MSVC toolchain. Compiler selection is unverified.")
    if code:
        raise build_error(errors, code, next(a[9:] for a in command if a.startswith("-Project=")))
    return sorted(selected)


def build_error(errors, code, project):
    """Say what failed: a path the compiler cannot open, the project's own code by the files the errors name, or the rest."""
    shown = " | ".join(errors[:5])[:1500] or f"Unreal's build tool ended with code {code}"
    # The build's output comes in more than one encoding. Without the letters that differ, a path still matches.
    plain = lambda text: re.sub(r"[^ -~]|\?", "", os.path.normcase(text))
    folder, lines = plain(os.path.join(os.path.dirname(project), "")), [plain(line) for line in errors]
    opened = (re.search(r"error c1083:[^']*'(.*?)'", line) for line in lines)
    if not project.isascii() and any(match and match[1].startswith(folder) for match in opened):
        return BuildFailed(f"Unreal's compiler could not build in this folder: {os.path.dirname(project)}. Its path has letters "
                           "outside A-Z. Move the project to a folder whose whole path has English letters only, and try "
                           "again" + ("" if os.path.isdir(os.path.join(os.path.dirname(project), "Source")) else
                           ", or add --build-elsewhere to build in a temporary folder and copy the result") +
                           ". The compiler said: " + shown, "path_not_ascii")
    if any(folder + plain(PLUGIN) in line for line in lines) or not any(line.startswith(folder) for line in lines):
        return BuildFailed(shown)
    return BuildFailed("This project's own code does not build, so PawnWire cannot be built with it. Fix these errors, "
                       "check that the project builds alone, and try again: " + shown, "project_build_failed")


def check_build(folder, modules):
    binaries = folder / PLUGIN / "Binaries/Win64"
    try:
        receipt = json.loads((binaries / "UnrealEditor.modules").read_text(encoding="utf-8-sig"))
        built = receipt.get("Modules") if isinstance(receipt, dict) else None
    except (OSError, ValueError):
        built = None
    if not isinstance(built, dict) or set(built) != set(MODULES[modules]):
        names = sorted(built) if isinstance(built, dict) else []
        raise BuildFailed(f"The build ended without an error, but it made {names or 'no PawnWire files'}.")
    for module, filename in built.items():
        expected = binaries / f"UnrealEditor-{module}.dll"
        if filename != expected.name or not expected.is_file() or not expected.stat().st_size:
            raise BuildFailed(f"The editor build has a missing or unexpected DLL for {module}: {filename!r}.")


def plain_folder():
    """A folder whose path the compiler can open, for --build-elsewhere."""
    for place in (tempfile.gettempdir(), os.environ.get("PUBLIC"), os.environ.get("ProgramData")):
        if place and place.isascii() and not set(UNQUOTABLE) & set(place) and os.path.isdir(place):
            return Path(place)
    raise Refusal("no_plain_folder", "--build-elsewhere needs a temporary folder whose path has English letters only, and none of %!^. "
                  "Set TEMP to one and try again.")


def build_elsewhere(folder, engine, association, manifest, log, say, compiler):
    """Compile the installed plugins in a project of their own on a plain path, and copy their binaries back."""
    work = Path(tempfile.mkdtemp(prefix="pawnwire-build-", dir=plain_folder()))
    try:
        plugins = installed_plugins(folder, manifest)
        for name in plugins:
            shutil.copytree(folder / name, work / name)
        project = work / "PawnWireBuild.uproject"
        entry = {k: v for k, v in ENTRY.items() if k != "Optional"}
        project.write_text(json.dumps({"FileVersion": 3, "EngineAssociation": association, "Plugins": [entry]}), encoding="utf-8")
        compiler["selected_msvc"] = build(build_command(engine, project, compiler), log, say)
        check_build(work, manifest["modules"])
        for name in plugins:
            if (work / name / "Binaries").is_dir():
                put_build(work / name, folder / name)
        check_build(folder, manifest["modules"])
    finally:
        shutil.rmtree(work, ignore_errors=True)


def builder(folder, project, engine, association, manifest, log, say, compiler):
    """The function that compiles what was just written."""
    if manifest["copied"]:
        return lambda: build_elsewhere(folder, engine, association, manifest, log, say, compiler)

    def compile_here():
        compiler["selected_msvc"] = build(build_command(engine, project, compiler), log, say)
        check_build(folder, manifest["modules"])
    return compile_here


def parents(names):
    """Every folder above these files, the outermost first."""
    found = {parent.as_posix() for name in names for parent in PurePosixPath(name).parents if parent.name}
    return sorted(found, key=lambda n: (n.count("/"), n))


def entry_edit(folder, project, manifest, plan):
    """The edit of the project file. The record says what is changed before the change is there."""
    def edit(text):
        new, change = plan(text)
        if change != manifest["uproject"]:
            manifest["uproject"] = change
            write_manifest(folder, manifest)
        return new
    return edit


def write(temp, folder, project, manifest, missing, plan, compile, hold=(), note=None):
    """Write the staged files and the project file, then build. The manifest says `writing`. The caller marks it done."""
    (folder / PLUGIN).mkdir(parents=True)
    write_manifest(folder, manifest)        # before the first file, so that a killed run can be cleared away
    for name in missing:
        (folder / name).mkdir(exist_ok=True)
    for name in manifest["files"]:
        if name not in hold:
            write_whole(folder / name, (temp / name).read_bytes())
    edit_project(project, entry_edit(folder, project, manifest, plan), note)
    if compile:
        compile()


def new_outputs(folder, builds_here):
    """The build folders that a build in this project creates."""
    return [n for n in OUTPUTS if builds_here and not (folder / n).exists() and not (folder / "Source").exists()]


def apply(temp, folder, project, manifest, plan, compile):
    """A first install: everything or nothing."""
    missing = [n for n in parents([*manifest["files"], MANIFEST]) if not (folder / n).exists()]
    manifest["folders"] = missing
    manifest["outputs"] = new_outputs(folder, compile and not manifest["copied"])
    try:
        write(temp, folder, project, manifest, missing, plan, compile)
        manifest["state"] = "complete"
        write_manifest(folder, manifest)
    except BaseException as error:
        error.left = take_back(folder, project, manifest)
        raise


def built_folders(folder, project):
    """The Binaries that exist outside PawnWire's own folder. An update copies them first."""
    return [n for n in ("Binaries", *(f"{o}/Binaries" for o in own_plugins(folder, project)))
            if (folder / n).is_dir() and not through_link(folder, n)]


def own_plugins(folder, project):
    """The other plugins below the project's folder. AdditionalPluginDirectories and links can name any place on the machine,
    and nothing there is copied, put back or removed."""
    return [name for path in other_plugins(folder, project)
            if plain(name := shown_path(path.parent, folder)) and not through_link(folder, name)]


def size_of(folder, names):
    return sum(p.stat().st_size for n in names for p in (folder / n).rglob("*") if p.is_file())


def set_aside(folder, work, files, binaries, journal):
    """Copy what an update can change and then write the journal. A copy that fails leaves no work folder behind."""
    try:
        work.mkdir(parents=True)
        for name in files:
            (work / "files" / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(folder / name, work / "files" / name)
        for name in binaries:
            shutil.copytree(folder / name, work / "binaries" / name)
        write_whole(work / "journal.json", json.dumps(journal).encode("utf-8"))
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        remove_empty([], folder, ["Saved"])
        raise


def apply_update(temp, folder, project, old, manifest, plan, compile, hold, kept):
    """Replace an install. Whatever goes wrong, the previous version comes back. Returns where kept files went."""
    work = folder / WORK
    if work.exists():
        remove_tree(work)
    inside = PLUGIN + "/"
    outside = [n for n in sorted({*old["files"], *manifest["files"], *kept})
               if not n.startswith(inside) and (folder / n).is_file()]
    saved = built_folders(folder, project)
    wanted = parents([*manifest["files"], MANIFEST])
    missing = [n for n in wanted if (n + "/").startswith(inside) or not (folder / n).exists()]
    created = [n for n in missing if not (folder / n).exists()]
    manifest["folders"] = sorted({*old["folders"], *missing}, key=lambda n: (n.count("/"), n))
    manifest["outputs"] = sorted({*old.get("outputs", ()), *new_outputs(folder, compile and not manifest["copied"])})
    needing = needing_pawnwire(folder, project, [example_folder(old)])
    adapters = {n if (folder / n).is_dir() else "." for n in needing if plain(n) and not through_link(folder, n)}   # "." for the project's own C++
    # A build folder behind a link is not ours to remove, and the way back refuses a journal that names one.
    adapters = sorted(n for n in adapters if not through_link(folder, "Intermediate/Build" if n == "." else n + "/Intermediate/Build"))
    journal = {"new": [n for n in manifest["files"] if not n.startswith(inside) and n not in outside and n not in hold],
               "folders": created, "saved": saved, "adapters": adapters if compile else [],
               "absent": ["Binaries"] if compile and not (folder / "Binaries").exists() else []}
    set_aside(folder, work, outside, saved, journal)

    def note(before, after):
        write_whole(work / "uproject.new", after)
        write_whole(work / "uproject", before)
    try:        # nothing has changed yet, and an open file stops the rename
        os.rename(folder / PLUGIN, work / "old")
    except OSError as error:
        remove_tree(work)
        remove_empty([], folder, ["Saved"])
        if error.winerror == OTHER_DRIVE:
            raise Refusal("other_drive", f"The folders Plugins and Saved in {folder} lie on different drives, because one of them is "
                          "a link. An update keeps the previous version in Saved until it is done, and cannot move it there. "
                          "Nothing was changed. Put both on one drive, or run `pw uninstall` and then `pw install`.") from None
        raise Refusal("in_use", f"A program holds a file in {folder / PLUGIN}, or a terminal stands in that folder. Close "
                      f"it and try again. Nothing was changed. ({error.strerror})") from None
    try:
        write(temp, folder, project, manifest, missing, plan, compile, hold, note)
        where = keep(folder, {n: work / "old" / n[len(inside):] if n.startswith(inside) else work / "files" / n for n in kept})
        gone = [n for n in outside if n not in manifest["files"] and n not in hold and (n in old["files"] or n in kept)]
        for name in gone:
            unlink(folder / name)
        old_example, stuck = example_folder(old), []
        if old_example and not example_folder(manifest):
            remove_generated(stuck, folder, [n for n in installed_plugins(folder, old) if n == old_example])
        remove_empty([], folder, [n for n in old["folders"] if n != "Plugins" and not (n + "/").startswith(inside)])
        if not compile:         # nothing is built any more, so the old build goes too
            remove_own_build(stuck, folder, own_build(folder, project, manifest))
        if stuck:
            raise OSError(f"{stuck[0]} cannot be removed")
        manifest["folders"] = [n for n in manifest["folders"] if (folder / n).is_dir()]
        manifest["outputs"] = [n for n in manifest["outputs"] if (folder / n).is_dir()]
        manifest["state"] = "complete"      # the last step: until here the previous version can still come back
        write_manifest(folder, manifest)
        finish(folder)
    except BaseException as error:
        undo_update(folder, project, error, (read_manifest(folder) or {}).get("state") == "complete")
        raise
    return where


def undo_update(folder, project, error, done):
    """Restore, and note on the error how that went. After a stop in the last moment there is nothing to undo."""
    error.finished = done
    error.saved = {}
    error.left = restore(folder, project, error.saved)


# The commands -------------------------------------------------------------------------------------

class Problems:
    """Collects refusals, so that one run names every problem."""

    def __init__(self, answer):
        self.answer, self.found = answer, []

    def check(self, function, *values):
        try:
            return function(*values)
        except Refusal as refusal:
            self.found.append(refusal)

    def add(self, reason, message):
        self.found.append(Refusal(reason, message))

    def refused(self):
        return {**self.answer, **self.found[0].row(), "problems": [p.row() for p in self.found]}


def installed_in():
    """The project whose installed command line was typed, or None."""
    return TYPED.parents[2] if TYPED.name == "CLI" and (TYPED.parent / "install.json").is_file() else None


def named_project(args):
    """What --project says, else the project of the installed command line, else the current folder."""
    home = installed_in()
    if args.project or not home:
        return args.project or "."
    if next(Path().glob("*.uproject"), None) and not os.path.samefile(".", home):
        raise Refusal("other_project", f"This command line belongs to the project in {home}, and you are in another one, "
                      f"{Path.cwd()}. Nothing was changed. Name the project that you mean with --project.")
    return str(home)


def not_ours_text(target, then):
    """Why a plugin folder without a usable record is left alone."""
    if linked(target):
        return (f"{target} is a link to {os.path.realpath(target)}, so nothing was changed. Run this for the project that holds "
                "that folder. To take PawnWire out of this project, delete the link and the PawnWire entry in the .uproject.")
    return (f"{target} holds no install.json of this installer, or one that names files behind a link or outside the project. "
            f"Nothing was changed. {then}")


def locked(args, answer, body, say):
    """Find the project, keep other runs out, and answer a refusal from anywhere inside."""
    if os.name != "nt":
        raise OSError("requires_windows")
    problems = Problems({"status": "refused", "action": args.cmd, **answer})
    if body not in (uninstall_from, rebuild_in):
        problems.check(check_bundle)
    project = problems.check(lambda: find_project(named_project(args)))
    if problems.found:
        return problems.refused()
    try:
        with one_at_a_time(project):
            problems.answer["project"] = str(project)
            recover(project.parent, project, args.dry_run, say, problems.answer)
            return body(project, args, problems, say)
    except Refusal as refusal:
        problems.found.append(refusal)
        return problems.refused()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return {**problems.answer, "status": "failed", **explained(error, project.parent, args.cmd), "left": [], "log": None}


def install(args, say=lambda line: None):
    """The answer as a dictionary: status is planned, installed, refused or failed."""
    return locked(args, {"modules": args.modules}, install_into, say)


def update(args, say=lambda line: None):
    """Status is planned, updated, rebuilt, refused or failed."""
    # The installed command line has no plugin beside it: it can only build the one that is in the project.
    return locked(args, {"modules": args.modules}, rebuild_in if installed_in() else update_in, say)


def uninstall(args, say=lambda line: None):
    """Status is planned, removed, refused or failed."""
    return locked(args, {}, uninstall_from, say)


def bundle_version():
    return json.loads((ROOT / "PawnWire/PawnWire.uplugin").read_text(encoding="utf-8-sig"))["VersionName"]


def read_project(project, change=None):
    """(the file's text, the text without this install's entry, the engine it names)."""
    try:
        text, _ = read_text(project)
        base = without_change(project, text, change)
        return text, base, str(_JSON.decode(base).get("EngineAssociation") or "")
    except BROKEN as error:
        raise Refusal("no_project", f"Cannot read {project}: {error}") from None


def planned_entry(project, text, previous, source, optional):
    """(the project file's text as this version wants it, the change to record). `previous` is the change of the install before."""
    if source and previous and entry_change(project, text, optional) is None:
        return text, previous           # already as it should be
    base = without_change(project, text, previous)
    change = entry_change(project, base, optional) if source else None
    return (replace(base, change) if change else base), change


def without_change(project, text, change):
    try:
        return put_back(text, change) if change else text
    except BROKEN as error:
        raise Refusal("no_project", f"Cannot read {project}: {error}") from None


def entry_change(project, text, optional):
    try:
        found = plugin_entry(text, optional)
    except BROKEN as error:
        raise Refusal("no_project", f"Cannot read {project}: {error}") from None
    return found and {"file": project.name, **found}


def check_writable(project):
    if not os.access(project, os.W_OK):
        raise Refusal("project_read_only", f"{project} is read-only. Check it out in your source control and try again.")


def check_machine(project, args, problems, source, copied, association, editor, copies=0):
    """What the machine must have: a closed editor, an engine, a compiler, space and Python. Returns the engine."""
    folder, engine = project.parent, None
    if copied and (folder / "Source").exists():
        problems.add("blueprint_only", "--build-elsewhere is only for a project without C++ of its own: Unreal would "
                     "still have to compile that code in the project's folder.")
    if editor:
        problems.check(check_editor, project)
    if source:
        if not copied:
            problems.check(check_batch_path, project, "the project")
        engine = problems.answer["engine"] = problems.check(find_engine, project, association, args.engine)
        if engine:
            problems.check(check_batch_path, engine["path"], "the engine")
            problems.answer["compiler"] = find_compiler(engine["path"])
            problems.check(check_compiler, problems.answer["compiler"])
    problems.check(check_space, folder, (SPACE if source else 10 << 20) + copies)   # `copies`: what an update saves
    if copied and (place := problems.check(plain_folder)):
        problems.check(check_space, place, SPACE)
    problems.check(check_python)
    if copied:
        problems.answer["warnings"] = [
            'PawnWire is built in a temporary folder and copied. Its .uproject entry has no "Optional", which copied files '
            "need. Whoever opens the project without Plugins/PawnWire is asked about a missing plugin."]
    elif source and not str(folder).isascii():
        problems.answer["warnings"] = [
            f"The path {folder} has letters outside A-Z. Unreal's compiler may not be able to build there. If the build "
            "fails, everything is taken back." + ("" if (folder / "Source").exists() else
                                                  " --build-elsewhere builds in a temporary folder instead.")]
    if engine and engine["version"] != engine["tested"]:
        problems.answer.setdefault("warnings", []).append(
            f"Unreal Engine {engine['version']} is an untested patch. PawnWire was tested with {engine['tested']}. "
            "Verify Play and recording in your project.")
    return engine


def manifest_for(problems, engine, modules, choice, skills, change, files, example, copied):
    return {"format": 1, "state": "writing", "version": problems.answer["version"], "modules": modules,
            "engine": engine and engine["version"], "written": datetime.now(timezone.utc).isoformat(),
            "skills": skills, "skills_choice": choice, "example": example, "copied": copied, "uproject": change,
            "files": files}


def planned_command(engine, project, copied, compiler=None):
    if not engine:
        return None
    return build_command(engine["path"], "<temporary folder>/PawnWireBuild.uproject" if copied else project, compiler)


def build_log(temp):
    return Path(tempfile.gettempdir(), f"pawnwire-build-{temp.name[-8:]}.log")


def failed(answer, error, log, **more):
    saved = getattr(error, "saved", {})
    if saved.get("files") or saved.get("uproject"):
        more["saved"] = saved
    left, said = getattr(error, "left", []), explained(error, Path(answer["project"]).parent, answer["action"])
    if left:
        said["next"] = (f"Close the programs that use {', '.join(left[:5])}. If a file is read-only, make it writable. Then run "
                        f"`pw {answer['action']}` again: it first " +
                        ("takes away what is left." if answer["action"] == "install" else "puts the previous version back."))
    return {**answer, "status": "failed", **said, "left": left, "log": str(log) if log.exists() else None, **more}


def adapter_version(plugin):
    """The number that an adapter is compiled with, or None for a header without one."""
    try:
        header = (plugin / "Source/PawnWire/Public/PawnWireAdapter.h").read_bytes()
    except OSError:
        return None
    found = re.search(rb"(?m)^[ \t]*#define[ \t]+PAWNWIRE_ADAPTER_VERSION[ \t]+(\d+)", header)
    return found and int(found[1])


def blame_adapters(answer, adapters):
    """A compile error in a plugin that uses PawnWire is not the project's own: it has to fit this version."""
    if answer["reason"] == "project_build_failed":
        message = os.path.normcase(answer["message"])
        if broken := [a for a in adapters if os.path.normcase(a) + os.sep in message]:
            answer["reason"] = "adapter_build_failed"
            answer["message"] = (f"{', '.join(broken)} uses PawnWire and does not build against this version. Change it to "
                                 'fit, or set "Enabled": false for it in the .uproject, and try again. ' + answer["message"]
                                 .partition(" and try again: ")[2])
    return answer


def install_into(project, args, problems, say):
    folder, answer = project.parent, problems.answer
    answer["version"] = bundle_version()
    source = args.modules != "reader"
    copied = source and args.build_elsewhere
    skills, why = problems.check(skill_folders, folder, args.skills, args.modules) or ([], "")
    answer["skills"] = {"folders": skills, "why": why}
    answer["example"] = args.example
    before = len(problems.found)
    earlier = problems.check(unfinished, folder, project)       # of a run that was killed: cleared before this one writes
    known = len(problems.found) == before
    answer["clears_unfinished_install"] = bool(earlier)
    try:
        _, base, association = read_project(project, earlier and earlier["uproject"])
        change = entry_change(project, base, not copied) if source else None
    except Refusal as refusal:
        problems.found.append(refusal)
        return problems.refused()
    answer["uproject"] = change and {k: change[k] for k in ("removed", "added")}
    if change:
        problems.check(check_writable, project)
    ours = [*earlier["folders"], *earlier["files"]] if earlier else ()
    if known:
        problems.check(check_folder, folder, skills, ours)
    if args.example:
        problems.check(check_example, folder, args.example, args.modules, ours)
    engine = check_machine(project, args, problems, source, copied, association, source)
    if problems.found and not args.dry_run:
        return problems.refused()

    temp = Path(tempfile.mkdtemp(prefix="pawnwire-install-"))
    try:
        files = stage(temp / "tree", args.modules, skills, args.example if source else None)
        command = planned_command(engine, project, copied, answer.get("compiler"))
        if args.example and args.modules in ("both", "bridge") and example_files(args.example):    # a case needs live tools
            answer["case"] = case_command(args.example)
        if args.dry_run:
            answer.update(files=[*files, MANIFEST, LOCAL], build=command)
            return problems.refused() if problems.found else {**answer, "status": "planned"}
        manifest = manifest_for(problems, engine, args.modules, args.skills, skills, change, files, args.example, copied)
        log = build_log(temp)
        if earlier:
            say("An earlier install stopped halfway. Clearing it away first.")
            if left := take_back(folder, project, earlier):
                problems.add("unfinished_install", "An earlier install stopped halfway, and these files cannot be "
                             f"removed: {', '.join(left[:5])}. Close the programs that use them and try again.")
                return problems.refused()
        for warning in answer.get("warnings", ()):
            say("Warning: " + warning)
        compile = None
        if command:
            say("Building PawnWire with your project. This usually takes 2 to 5 minutes.")
            compile = builder(folder, project, engine["path"], association, manifest, log, say, answer["compiler"])
        plan = lambda text: planned_entry(project, text, None, source, not copied)
        adapters = needing_pawnwire(folder, project)
        try:
            apply(temp / "tree", folder, project, manifest, plan, compile)
        except (OSError, BuildFailed, Refusal, subprocess.SubprocessError) as error:
            return blame_adapters(failed(answer, error, log, undone=not getattr(error, "left", [])), adapters)
        log.unlink(missing_ok=True)
        # Unreal is closed now, so an adapter costs one build and no restart. Recorder and reader give an agent no live game.
        if args.modules in ("both", "bridge") and not (args.example or adapters or
                                                       any((folder / ".pawnwire/adapters").glob("*.json"))):
            answer["next"] = ASK_ADAPTER.format(guide=f"{(skills or [CLI + '/skills'])[0]}/pawnwire-adapter/SKILL.md")
        return {**answer, "status": "installed", "files": len(files) + 2, "command": COMMAND}
    finally:
        shutil.rmtree(temp, ignore_errors=True)


def installed(folder, project):
    """The record of a complete install, or the reason there is nothing to update."""
    manifest = read_manifest(folder)
    target = folder / PLUGIN
    if not manifest:
        if unfinished(folder, project):
            raise Refusal("unfinished_install", "An install stopped before it wrote any file. Run `pw install`.")
        if os.path.lexists(target):
            raise Refusal("folder_not_ours", not_ours_text(target, "Move it away, then run `pw install`."))
        raise Refusal("not_installed", f"PawnWire is not installed in {folder}: there is no {target}. To install it, "
                      "run `pw install`.")
    if manifest["state"] != "complete":
        command, what = ("uninstall", "removal") if manifest.get("removing") else ("install", "install")
        raise Refusal("unfinished_install", f"An earlier {what} stopped halfway. Run `pw {command}` first.")
    return manifest


def update_in(project, args, problems, say):
    folder, answer = project.parent, problems.answer
    old = installed(folder, project)
    before = old.get("modules", "both")
    modules = args.modules or before
    source, was_source = modules != "reader", before != "reader"
    example = old.get("example") if source else None
    copied = source and bool(args.build_elsewhere or old.get("copied"))
    answer.update(modules=modules, version=bundle_version(), previous={"version": old.get("version"), "modules": before})
    answer["example"] = example

    # The guides stay where they are. The reader has none, and coming back from it chooses again.
    choice = old.get("skills_choice", "auto")
    if not source:
        skills, why = [], "the reader has only `clip`, so the guides are removed"
    elif was_source:
        skills, why = old.get("skills", []), "as before"
    else:
        skills, why = problems.check(skill_folders, folder, choice, modules) or ([], "")
    answer["skills"] = {"folders": skills, "why": why}

    previous = old.get("uproject")
    text, base, association = read_project(project, previous)
    plan = lambda text: planned_entry(project, text, previous, source, not copied)
    new_text, change = plan(text)
    new_text = None if new_text == text else new_text
    answer["uproject"] = None if new_text is None else (
        {k: change[k] for k in ("removed", "added")} if change else
        {"removed": previous["added"], "added": previous["removed"]})
    if new_text is not None:
        problems.check(check_writable, project)
    if was_source and not source:
        problems.check(check_needing, folder, project, [example_folder(old)])
    problems.check(check_folder, folder, skills, [PLUGIN, *old["folders"]])
    if example:
        problems.check(check_example, folder, example, modules, [*old["folders"], *old["files"]])
    engine = check_machine(project, args, problems, source, copied, association, source or was_source,
                           size_of(folder, built_folders(folder, project)))
    if problems.found and not args.dry_run:
        return problems.refused()

    temp = Path(tempfile.mkdtemp(prefix="pawnwire-update-"))
    try:
        files = stage(temp / "tree", modules, skills, example)
        # A guide or example folder that the user has linked since: what is behind the link is not written to.
        behind = [n for n in files if not n.startswith(PLUGIN + "/") and behind_link(folder, n)]
        files = {name: mark for name, mark in files.items() if name not in behind}
        answer["skipped"] = sorted({next(str(p) for p in reversed(PurePosixPath(n).parents) if str(p).lower() not in LINKABLE
                                         and linked(folder / p)) for n in behind})
        changed = not_ours(folder, old)
        theirs = example_files(example) if example else {}
        inside = f"{example_folder(old)}/"
        # A changed example is the user's adapter now. Everything else is replaced, and their version is saved first.
        hold = [n for n in changed if example and (n in theirs or n.startswith(inside))]
        # An example that goes, goes with everything in its folder. A file of the user's in a guide folder can stay.
        dropped = f"{example_folder(old)}/" if example_folder(old) and not example else PLUGIN + "/"
        kept = [n for n in changed if n not in hold and
                (n.startswith((PLUGIN + "/", dropped)) or n in old["files"] or n in files)]
        answer["kept"] = {"files": kept, "in": None}
        answer["unchanged"] = hold
        needing = needing_pawnwire(folder, project, [example_folder(old)]) if source else []
        # The project's build takes its adapters along. --build-elsewhere does not, and the game refuses one by name when
        # it was built for another version of the header.
        stale = copied and adapter_version(folder / PLUGIN) != adapter_version(temp / "tree" / PLUGIN)
        answer["adapters"] = [n for n in needing if (folder / n / "Source").is_dir()] if stale else []
        answer["copied"] = copied
        command = planned_command(engine, project, copied, answer.get("compiler"))
        if args.dry_run:
            if was_source and not source:
                answer["build_folders"] = build_folders(folder, project, old)
                answer.update(stays_text(folder, project, old, own_build(folder, project, old)))
            answer.update(files=[*files, MANIFEST, LOCAL], build=command,
                          removed=[n for n in old["files"] if n not in files and n not in hold])
            return problems.refused() if problems.found else {**answer, "status": "planned"}
        manifest = manifest_for(problems, engine, modules, choice, skills, change, files, example, copied)
        log = build_log(temp)
        for warning in answer.get("warnings", ()):
            say("Warning: " + warning)
        compile = None
        if command:
            say("Building the new version with your project. This usually takes 2 to 5 minutes.")
            compile = builder(folder, project, engine["path"], association, manifest, log, say, answer["compiler"])
        try:
            answer["kept"]["in"] = apply_update(temp / "tree", folder, project, old, manifest, plan, compile, hold, kept)
        except (OSError, BuildFailed, Refusal, subprocess.SubprocessError) as error:
            if isinstance(error, Refusal) and not hasattr(error, "left"):       # before anything was changed
                raise
            return blame_adapters(failed(answer, error, log, restored=not getattr(error, "left", [])), needing)
        log.unlink(missing_ok=True)
        return {**answer, "status": "updated", "files": len(files) + 2, "command": COMMAND}
    finally:
        shutil.rmtree(temp, ignore_errors=True)


def editor_outputs(modules):
    base = f"{PLUGIN}/Binaries/Win64"
    return [f"{base}/UnrealEditor.modules", *(f"{base}/UnrealEditor-{m}.dll" for m in MODULES[modules])]


def invalidate_retarget(folder, outputs, version):
    """After journaling, require new outputs when the previous engine is different or unknown."""
    try:
        if json.loads((folder / LOCAL).read_text(encoding="utf-8"))["engine"] == version:
            return
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        pass
    # The copied build also takes its inputs from this tree. Never follow a
    # linked directory or clear unrelated binaries in either build mode.
    for name in outputs:
        if through_link(folder, name):
            raise BuildFailed(f"Cannot refresh linked PawnWire output: {name}")
        (folder / name).unlink(missing_ok=True)


def rebuild_in(project, args, problems, say):
    """`update` from the installed command line: it builds the source that is in the project, as after a Git clone."""
    folder, answer = project.parent, problems.answer
    old = installed(folder, project)
    modules, copied = old.get("modules", "both"), bool(old.get("copied"))
    answer.update(modules=modules, version=old.get("version"), rebuild=True)
    if modules == "reader" or (args.modules or modules) != modules or (args.build_elsewhere and not copied):
        raise Refusal("not_a_bundle", "This is the command line installed in the project. It can only build what is "
                      "installed again. Another module choice or a new version needs the release wheel or a "
                      "checkout: run pw update from there.")
    outputs = editor_outputs(modules)
    for name in outputs:
        if through_link(folder, name):
            raise Refusal("folder_not_ours", f"Cannot rebuild through a link at {name} or its parent. "
                          "Use a project copy with local PawnWire binaries.")
    binaries = [n for n in [f"{PLUGIN}/Binaries", *built_folders(folder, project)] if (folder / n).is_dir()]
    association = read_project(project)[2]
    engine = check_machine(project, args, problems, True, copied, association, True, size_of(folder, binaries))
    if problems.found and not args.dry_run:
        return problems.refused()
    command = planned_command(engine, project, copied, answer.get("compiler"))
    if args.dry_run:
        answer.update(build=command)
        return problems.refused() if problems.found else {**answer, "status": "planned"}
    plugins = [PLUGIN, *own_plugins(folder, project)]
    absent = [n for n in (f"{p}{o}" for p in ("", *(f"{p}/" for p in plugins)) for o in ("Binaries", "Intermediate"))
              if not (folder / n).exists()]           # what a failed build leaves behind that was not there before
    manifest = {**old, "engine": engine["version"], "written": datetime.now(timezone.utc).isoformat(),
                "outputs": sorted({*old.get("outputs", ()), *new_outputs(folder, not copied)})}
    work, log = folder / WORK, build_log(Path(tempfile.gettempdir(), uuid.uuid4().hex))
    needing = needing_pawnwire(folder, project)
    if work.exists():
        remove_tree(work)
    for warning in answer.get("warnings", ()):
        say("Warning: " + warning)
    say("Building PawnWire from the files in this project. This usually takes 2 to 5 minutes.")
    try:
        local = (folder / LOCAL).is_file()
        set_aside(folder, work, [LOCAL] if local else [], binaries,
                  {"in_place": True, "written": manifest["written"], "new": [] if local else [LOCAL], "folders": [],
                   "saved": binaries, "adapters": [], "absent": absent})
        invalidate_retarget(folder, outputs, engine["version"])
        builder(folder, project, engine["path"], association, manifest, log, say, answer["compiler"])()
        manifest["outputs"] = [n for n in manifest["outputs"] if (folder / n).is_dir()]
        write_local(folder, manifest)
        finish(folder)
    except BaseException as error:
        undo_update(folder, project, error, finished(folder, {"in_place": True, "written": manifest["written"]}))
        if not isinstance(error, (OSError, BuildFailed, subprocess.SubprocessError)):
            raise
        return blame_adapters(failed(answer, error, log, restored=not error.left), needing)
    log.unlink(missing_ok=True)
    return {**answer, "status": "rebuilt", "command": COMMAND}


def recordings():
    """Where clips and session files are, and how large. Nothing here touches them."""
    store = Path(os.environ.get("LOCALAPPDATA", ""), "PawnWire")
    size = 0
    for path in store.rglob("*") if store.is_dir() else ():
        with contextlib.suppress(OSError):
            size += path.stat().st_size if path.is_file() else 0
    return {"folder": str(store), "bytes": size}


def check_free(folder, names):
    """A folder that a program holds cannot be renamed. Find that out before anything is removed."""
    for name in names:
        path = folder / name
        if not path.is_dir():
            continue
        try:
            os.rename(path, part(path))
        except OSError as error:
            raise Refusal("in_use", f"A program holds a file in {path}, or a terminal stands in that folder. Close it and "
                          f"try again. Nothing was changed. ({error.strerror})") from None
        for tries in range(RENAME_TRIES):
            try:
                os.rename(part(path), path)
                break
            except OSError as error:            # a virus scanner looks at what has just moved, and lets go
                if tries == RENAME_TRIES - 1:
                    raise Refusal("in_use", f"{path} is now named {part(path).name}, and a program holds it so that it "
                                  f"cannot be renamed back. Close that program, rename the folder to {path.name} and try "
                                  f"again. Nothing was removed. ({error.strerror})") from None
                time.sleep(.25)


def stays_text(folder, project, manifest, own):
    """What stays of the build folders in the project, and why. `own` are those that go."""
    theirs = [p.relative_to(folder).as_posix() for p in foreign(folder)] if "Binaries" in own else []
    stays = ["Binaries"] if theirs else [n for n in manifest.get("outputs", ()) if n not in own and (folder / n).exists()]
    if not stays:
        return {}
    if theirs:
        because = f"Unreal's editor build did not make these files: {', '.join(theirs[:5])}{' and more' if theirs[5:] else ''}"
    elif (folder / "Source").exists():
        because = "the project has C++ of its own"
    else:
        because = "these plugins have built files too: " + ", ".join(
            built_by_others(folder, project, installed_plugins(folder, manifest)))
    return {"build_files_kept": {"folders": stays, "because": because}}


def build_folders(folder, project, manifest):
    """The build folders that go with the plugin, for the plan."""
    plugins = [f"{p}/{n}" for p in (PLUGIN, example_folder(manifest)) if p for n in ("Binaries", "Intermediate")]
    names = [*plugins, *own_build(folder, project, manifest)]
    return [n for n in names if (folder / n).is_dir() and not any(n.startswith(other + "/") for other in names)]


def uninstall_from(project, args, problems, say):
    folder, answer = project.parent, problems.answer
    manifest = read_manifest(folder)
    if not manifest:
        manifest = unfinished(folder, project)          # an empty folder that a killed install left
        if not manifest:
            if os.path.lexists(folder / PLUGIN):
                raise Refusal("folder_not_ours", not_ours_text(folder / PLUGIN, "Remove it by hand if it is your own copy."))
            listed = any(isinstance(p, dict) and str(p.get("Name")).lower() == "pawnwire"
                         for p in project_data(project).get("Plugins") or ())
            raise Refusal("not_installed", f"PawnWire is not installed in {folder}: there is no {folder / PLUGIN}." +
                          (f" The .uproject still lists PawnWire. Delete that entry from {project.name} by hand."
                           if listed else ""))
    elif manifest["state"] != "complete":
        check_no_build(project)
    answer.update(version=manifest.get("version"), modules=manifest.get("modules"),
                  unfinished=manifest.get("state") != "complete")
    example = example_folder(manifest)
    problems.check(check_needing, folder, project, [example])
    if manifest.get("modules") != "reader":
        problems.check(check_editor, project)
    answer["build_folders"] = build_folders(folder, project, manifest)
    if manifest["uproject"]:
        text, base, _ = read_project(project, manifest["uproject"])
        if base != text:
            problems.check(check_writable, project)
    changed = not_ours(folder, manifest)
    answer["kept"] = {"files": changed, "in": None}
    answer["remove"] = [n for n in manifest["files"] if n not in changed and (folder / n).is_file()]
    answer["recordings"] = recordings()
    if problems.found:
        return problems.refused()
    own = own_build(folder, project, manifest)
    if args.dry_run:
        return {**answer, "status": "planned", **stays_text(folder, project, manifest, own)}
    check_free(folder, [PLUGIN, *filter(None, [example])])
    if "state" in manifest:
        manifest.update(state="writing", removing=True)     # the live commands see that it is not whole
        write_manifest(folder, manifest)
    answer["kept"]["in"] = keep(folder, {n: folder / n for n in changed}, move=True)
    left = take_back(folder, project, manifest)
    answer.update(stays_text(folder, project, manifest, own))
    if left:
        return {**answer, "status": "failed", "reason": "remove_failed", "left": left, "log": None,
                "message": "Some files could not be removed.",
                "next": "Close the programs that use them and run `pw uninstall` again. It goes on from there."}
    return {**answer, "status": "removed"}


NOT_DONE = {"install": "Not installed", "update": "Not updated", "uninstall": "Not removed"}


def text(answer):
    """The answer for a person."""
    lines = []
    status = answer["status"]
    if "project" in answer:
        version = f" {answer['version']}" if answer.get("version") else ""
        modules = f", modules: {answer['modules']}" if answer.get("modules") else ""
        lines.append(f"PawnWire{version}{modules}, project: {answer['project']}")
    if previous := answer.get("previous"):
        lines.append(f"Replaces version {previous['version']}, modules: {previous['modules']}.")
    if engine := answer.get("engine"):
        note = f". PawnWire was tested with {engine['tested']}"
        lines.append(f"Engine: {engine['version']} in {engine['path']} (from {engine['found']}){note}")
    if found := answer.get("compiler"):
        lines.append(f"Compiler: MSVC {', '.join(found['msvc']) or 'missing'}. Windows SDK: {', '.join(found['windows_sdk']) or 'missing'}")
        for version, reason in found.get("msvc_exclusions", {}).items():
            lines.append(f"MSVC {version} is {reason}.")
    if "skills" in answer:
        skills = answer["skills"]
        lines.append(f"Agent guides: {', '.join(skills['folders']) or 'not copied'} ({skills['why']})")
    if example := answer.get("example"):
        needs = " It needs an input asset named IA_Jump in the project." if example == "minimal" else ""
        lines.append(f"Example {example}: {EXAMPLES[example][1]}.{needs}")
    if status in ("planned", "refused"):      # a real run has said it before the build
        lines += ["Warning: " + warning for warning in answer.get("warnings", ())]
    listed = isinstance(answer.get("files"), list)
    if change := answer.get("uproject"):
        if listed:
            lines += ["", "Change to the .uproject:"]
            for sign, piece in (("-", change["removed"]), ("+", change["added"])):
                lines += [f"  {sign} {line}" for line in textwrap.dedent(piece.lstrip(",\r\n")).split("\n") if line.strip()]
    elif listed:
        lines.append("The .uproject does not change.")
    if listed:
        lines += ["", f"Files to write ({len(answer['files'])}):", *("  " + name for name in answer["files"]), ""]
    for key, title in (("removed", "Files of the old version that go"), ("remove", "Files to remove")):
        if answer.get(key) and status in ("planned", "refused"):
            lines += [f"{title} ({len(answer[key])}):", *("  " + name for name in answer[key]), ""]
    if answer.get("build_folders") and status in ("planned", "refused"):
        lines += ["What Unreal's build made in these folders goes too: " + ", ".join(answer["build_folders"]) + "."]
    kept = answer.get("kept")
    if kept and kept["files"] and "restored" not in answer:
        where = f"saved in {kept['in']}" if kept["in"] else f"to be saved in {KEPT} first"
        lines += [f"Files you changed or added, {where}:", *("  " + name for name in kept["files"])]
    lines += saved_text(answer.get("saved", {}))
    if answer.get("skipped") and status in ("planned", "updated"):
        lines.append(f"These are links, so nothing is written there: {', '.join(answer['skipped'])}. What they lead to may "
                     "fit another version of PawnWire.")
    if answer.get("unchanged") and status in ("planned", "updated"):
        lines += ["Your changed example files stay as they are:", *("  " + name for name in answer["unchanged"])]
    if answer.get("adapters") and status in ("planned", "updated"):
        lines.append(f"The version of PawnWire's adapter header changed, and this build did not include these: "
                     f"{', '.join(answer['adapters'])}. Build them where Unreal can compile them. Until then the game "
                     "refuses them by name.")
    if kept_build := answer.get("build_files_kept"):
        lines.append(f"The project's {', '.join(kept_build['folders'])} stay, because {kept_build['because']}.")
    if stays := answer.get("recordings"):
        lines.append(f"Recordings and session files stay in {stays['folder']} ({stays['bytes'] / 1e6:.1f} MB). Clips are "
                     "not encrypted. Nothing there was deleted.")
    if (case := answer.get("case")) and status in ("planned", "installed"):
        lines.append(("Its case needs Unreal started with -PawnWire -PawnWireDrive -PawnWireSetup. Open " if case["setup"]
                      else "To run its case, set Tools > PawnWire > Live access to Play and control, open ") +
                     f"{case['map']}, start Play, then: {case['command']}")
    if status == "planned":
        if answer.get("clears_unfinished_install"):
            lines.append("An earlier install stopped halfway. The install clears it away first.")
        lines.append("Dry run: nothing was written." + (" The build then adds Binaries and Intermediate." if answer.get("build") else ""))
    elif status in ("installed", "updated"):
        lines += [f"{status.title()}: {answer['files']} files in {PLUGIN}" + (" and the guides' folder." if answer["skills"]["folders"] else "."),
                  f"Run it from the project's folder: {answer['command']} " + ("clip --help" if answer["modules"] == "reader" else "--help")]
        if answer["modules"] in ("both", "bridge"):
            lines.append("Live access is off. Turn it on in Unreal: Tools > PawnWire > Live access.")
        lines.append("To replace it, run `pw update` from a newer release wheel or checkout. To remove it, run `pw uninstall`" +
                     (" from the wheel or checkout too." if answer["modules"] == "reader" else "."))
        if "next" in answer:
            lines += ["", answer["next"]]
    elif status == "rebuilt":
        lines += ["Built PawnWire from the files that are in this project. None of them changed.",
                  f"Run it from the project's folder: {answer['command']} --help"]
    elif status == "removed":
        lines.append("Removed." + (" It was an unfinished install or removal." if answer["unfinished"] else ""))
    elif status == "refused":
        lines += [f"{NOT_DONE[answer['action']]} ({p['reason']}): {p['message']}" for p in answer["problems"]]
    else:
        lines.append(f"{NOT_DONE[answer['action']]} ({answer['reason']}): {answer['message']}")
        if answer["left"]:
            lines.append(("Could not put back: " if "restored" in answer else "Could not take away: ") + ", ".join(answer["left"]))
        elif "restored" in answer:
            lines.append("The files are as they were before." if answer.get("rebuild") else "The previous version is back.")
        elif "undone" in answer:
            lines.append("Everything this run wrote was taken away again.")
        lines.append(answer["next"])
        if answer.get("log"):
            lines.append(f"Full build output: {answer['log']}")
    return "\n".join(lines)


def from_a_copy(args, home):
    """Uninstall deletes the installed command line, so a copy outside the project does the work."""
    with tempfile.TemporaryDirectory(prefix="pawnwire-uninstall-", ignore_cleanup_errors=True) as temp:
        shutil.copytree(ROOT / "cli", Path(temp, "cli"), ignore=shutil.ignore_patterns("__pycache__"))
        command = [sys.executable, str(Path(temp, "cli/pw.py")), "uninstall", "--project", home,
                   *(["--dry-run"] if args.dry_run else []), *(["--json"] if args.json else [])]
        return subprocess.run(command).returncode


def run(args):
    sys.stdout.reconfigure(errors="backslashreplace")      # a path may hold letters this console cannot show
    sys.stderr.reconfigure(errors="backslashreplace")
    say = (lambda line: None) if args.json else (lambda line: print(line, file=sys.stderr, flush=True))
    try:
        if args.cmd == "uninstall" and installed_in():
            home = named_project(args)
            sys.stdout.flush()
            return from_a_copy(args, home)
        answer = {"install": install, "update": update, "uninstall": uninstall}[args.cmd](args, say)
    except Refusal as refusal:
        answer = {"status": "refused", "action": args.cmd, **refusal.row(), "problems": [refusal.row()]}
    except KeyboardInterrupt as stopped:
        left = getattr(stopped, "left", [])
        after = {"install": "Everything this run wrote was taken away again.", "update": "The previous version is back.",
                 "uninstall": "Run `pw uninstall` again to finish."}[args.cmd]
        if getattr(stopped, "finished", False):
            after = "The update is complete."
        print(" ".join(["Stopped. " + (f"Could not undo: {', '.join(left)}. Run the same command again: it goes on from there."
                                       if left else after), *saved_text(getattr(stopped, "saved", {}))]), file=sys.stderr)
        return 130
    print(json.dumps(answer) if args.json else text(answer))
    return 0 if answer["status"] in ("planned", "installed", "updated", "rebuilt", "removed") else 1
