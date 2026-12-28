# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Rehearse a release: install its wheel into new projects, in steps that can be run one at a time.

    py -3 tools/rehearsal.py run --destination NEW --wheel W --earlier E --engine UE [STEP ...]
    py -3 tools/rehearsal.py run --destination NEW STEP ...      later calls keep the first call's files
    py -3 tools/rehearsal.py list --destination NEW              which steps passed, failed or did not run
    py -3 tools/rehearsal.py pw --destination NEW cpp -- doctor  the installed command, with the rehearsal's clip store
    py -3 tools/rehearsal.py editor --destination NEW cpp -- -PawnWire -PawnWireDrive

With no STEP, `run` takes every step of the list that has not passed. Exit codes: 0 passed, 1 a step failed,
3 a step is open, which means it did not run and nothing about it is known. 2 is a mistake in the call.
The other commands (inputs, project, shipping) are what Test-RehearsalInputs.ps1 and Test-Shipping.ps1 judge with.
"""
import argparse
import base64
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cli import installer                       # noqa: E402
from tools import rehearsal_checks as checks    # noqa: E402

PASSED, FAILED, OPEN = 0, 1, 3
MIN_FREE_GB = 15
CLIP = "0123456789abcdef"
EXAMPLE = "combat"
MARK = b"PawnWire rehearsal: a line the user added"
BROKEN = "pawnwire/PawnWire/Source/PawnWire/Private/PawnWireModule.cpp"
FAULT = b"\n#error PW_REHEARSAL_PLANTED_FAULT\n"
NO_MCP = ("AIAssistant", "AllToolsets", "ModelContextProtocol")
LIVE_FLAGS = ("-PawnWire", "-PawnWireDrive", "-PawnWireScreenshots")
# name: (the step that has to have passed, the project it works in). The order is the order of a whole run.
STEPS = {"cpp-install": (None, "cpp"), "cpp-update": ("cpp-install", "cpp"), "cpp-shipping": ("cpp-update", "cpp"),
         "prebuilt": ("cpp-update", "prebuilt"), "cpp-bridge": ("cpp-update", "cpp"),
         "cpp-broken-update": ("cpp-bridge", "cpp"), "cpp-uninstall": ("cpp-broken-update", "cpp"),
         "bp-install": (None, "bp"), "bp-recorder": ("bp-install", "bp"), "bp-uninstall": ("bp-recorder", "bp"),
         "bp-reader": ("bp-uninstall", "bp"), "bp-reader-uninstall": ("bp-reader", "bp")}
EXTRA = {"shipping-adapters": (None, "shipping")}    # the Shipping build before the freeze, asked for by name
FOLDERS = {"cpp": "Cpp game", "bp": "BP game", "shipping": "Shipping game", "prebuilt": "Prebuilt game"}
GUIDES = {"cpp": ".claude/skills/pawnwire/SKILL.md", "bp": ".agents/skills/pawnwire/SKILL.md"}
KEPT = (installer.KEPT,)


class Failed(Exception):
    pass


class Open(Exception):
    pass


def need(problems):
    if problems:
        raise Failed("\n".join(problems))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def members(wheel):
    """The wheel's own files, without the package folder's name."""
    with zipfile.ZipFile(wheel) as archive:
        return {n.removeprefix("pawnwire/"): archive.read(n) for n in archive.namelist()
                if n.startswith("pawnwire/") and not n.endswith("/")}


def digests(files):
    return {name: installer.digest(data) for name, data in files.items()}


def changed_wheel(wheel, target, name, change):
    """A copy of the wheel with one file changed and its RECORD to match. The wheel itself stays as it is."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(wheel) as old, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as new:
        record = next(n for n in old.namelist() if n.endswith(".dist-info/RECORD"))
        rows = []
        if name not in old.namelist():
            raise Failed(f"the wheel has no {name}")
        for item in old.namelist():
            if item == record:
                continue
            data = old.read(item)
            if item == name:
                data = change(data)
            new.writestr(item, data)
            mark = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
            rows.append(f"{item},sha256={mark},{len(data)}")
        new.writestr(record, "\n".join([*rows, f"{record},,"]) + "\n")
    return target


def answered(text):
    """The last line that is a JSON object."""
    for line in reversed(text.splitlines()):
        try:
            found = json.loads(line)
        except ValueError:
            continue
        if isinstance(found, dict):
            return found
    return None


def find_uv():
    return shutil.which("uv") or next((str(p) for p in Path(os.environ.get("LOCALAPPDATA", "."), "Microsoft/WinGet/Packages")
                                       .glob("astral-sh.uv*/uv.exe")), None)


def find_bash():
    """Git for Windows' bash. Another bash on PATH may be WSL's, which sees other paths."""
    return next((str(root / "bin/bash.exe") for root in Path(shutil.which("git") or ".").parents
                 if (root / "bin/bash.exe").is_file() and (root / "usr/bin/sh.exe").is_file()), None)


class Rehearsal:
    examples = ROOT / "examples"      # whose adapters the Shipping build takes

    def __init__(self, destination):
        self.root = Path(destination).resolve()
        self.state = load(self.root / "state.json") if (self.root / "state.json").is_file() else None
        self.step = "setup"
        self.commands = 0

    # What talks to the machine. The offline tests replace these.

    def unreal_running(self):
        listed = subprocess.run([installer.system("tasklist.exe"), "/fo", "csv", "/nh"], capture_output=True, timeout=60)
        return [row.split('","')[1] for row in listed.stdout.decode("utf-8", "replace").splitlines()
                if row.lower().startswith('"unrealeditor')]

    def free_gb(self, path):
        return shutil.disk_usage(path).free / 2**30

    def run(self, argv, cwd, env, limit, label):
        """One program with a time limit. Its whole output is kept in logs/."""
        self.commands += 1
        log = self.root / "logs" / f"{self.step}-{self.commands:02}-{label}.log"
        errors = log.with_suffix(".errors.log")
        log.parent.mkdir(exist_ok=True)
        # Into files, not pipes: a program that Unreal leaves running, such as Zen, would hold a pipe open.
        with open(log, "wb") as out, open(errors, "wb") as err, \
                subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=err) as child:
            try:
                child.wait(limit)
            except BaseException as stopped:
                subprocess.run([installer.system("taskkill.exe"), "/PID", str(child.pid), "/T", "/F"], capture_output=True)
                child.wait()
                if isinstance(stopped, subprocess.TimeoutExpired):
                    raise Failed(f"{label} did not end within {limit} s and was stopped") from None
                raise
        return child.returncode, log.read_text(encoding="utf-8", errors="replace")

    def wheel_command(self, wheel):
        uv = find_uv()
        if not uv:
            raise Open("uv is not installed")
        return [uv, "tool", "run", "--from", str(wheel), "pw"]

    def editor_path(self):
        return str(Path(self.state["engine"], "Engine/Binaries/Win64/UnrealEditor.exe"))

    def start_headless(self, project, flags, log):
        argv = [self.editor_path(), str(next(project.glob("*.uproject"))), "-game", "-nullrhi", "-nosound", "-unattended",
                "-nosplash", "-NoLiveCoding", "-NoP4", "-seconds=6", f"-abslog={log}", *flags]
        return self.run(argv, project, self.store_env(), 120, "launch")[0]

    # Environments

    def store(self):
        return self.root / "Local/PawnWire"

    def store_env(self):
        """For a program that reads or writes clips: a LOCALAPPDATA of the rehearsal's own."""
        env = dict(os.environ)
        real = Path(env.get("LOCALAPPDATA", ""))
        # Unreal would otherwise start with empty caches, and Zen would be asked to move.
        for name, place in (("UE-LocalDataCachePath", "DerivedDataCache"), ("UE-ZenDataPath", "Zen/Data")):
            if (real / "UnrealEngine/Common" / place).is_dir():
                env.setdefault(name, str(real / "UnrealEngine/Common" / place))
        env.setdefault("UV_CACHE_DIR", str(real / "uv/cache"))
        env["LOCALAPPDATA"] = str(self.root / "Local")
        return env

    def command_env(self):
        """For `pw`. The py launcher would install a new Python below a changed LOCALAPPDATA, so this Python is named."""
        env = self.store_env()
        windows = os.path.normcase(os.environ.get("SystemRoot", "C:\\Windows"))
        keep = [p for p in env.get("PATH", "").split(os.pathsep)
                if os.path.normcase(p).startswith(windows) or not os.path.lexists(os.path.join(p, "py.exe"))]
        env["PATH"] = os.pathsep.join([str(Path(sys.executable).parent), *keep])
        env["UV_PYTHON"] = sys.executable
        return env

    # State

    def project(self, key):
        return self.root / FOLDERS[key]

    def write_state(self):
        save(self.root / "state.json", self.state)

    def configure(self, wheel=None, earlier=None, engine=None):
        """The first call makes the destination. Later calls may repeat its values, never change them."""
        given = {"wheel": wheel, "earlier": earlier, "engine": engine}
        given = {k: str(Path(v).resolve()) for k, v in given.items() if v}
        if self.state is None:
            if "wheel" not in given or "engine" not in given:
                raise ValueError("the first run of a destination needs --wheel and --engine")
            if self.root.exists() and any(self.root.iterdir()):
                raise ValueError(f"{self.root} is not a new folder")
            self.state = {"steps": {}, "projects": {}}
        for key, value in given.items():
            if self.state.get(key, value) != value:
                raise ValueError(f"this destination was started with another --{key}: {self.state[key]}")
            if key not in self.state:
                if key != "engine":
                    if not Path(value).is_file():
                        raise ValueError(f"--{key}: no file {value}")
                    self.state[key + "_sha256"] = sha(value)
                self.state[key] = value
        if not Path(self.state["engine"], "Templates/TP_Blank").is_dir():
            raise ValueError(f"no Unreal Engine with its templates in {self.state['engine']}")
        if self.state.get("earlier_sha256") == self.state["wheel_sha256"]:
            raise ValueError("--earlier is the same file as --wheel, so an update would prove nothing")
        self.root.mkdir(parents=True, exist_ok=True)
        if not self.store().exists():
            shutil.copytree(ROOT / "tests/fixtures/Clips" / CLIP, self.store() / "Clips" / CLIP)
        self.write_state()

    # A step

    def preflight(self):
        if running := self.unreal_running():
            raise Open(f"an Unreal is open that this step did not start (process {', '.join(running)}). Close it first.")
        for place in {os.environ.get("SystemDrive", "C:") + os.sep, self.root.anchor, Path(self.state["engine"]).anchor}:
            if (free := self.free_gb(place)) < MIN_FREE_GB:
                raise Open(f"{place} has {free:.1f} GB free, and the rehearsal stops below {MIN_FREE_GB} GB")
        for key in ("wheel", "earlier"):
            if key in self.state and sha(self.state[key]) != self.state[key + "_sha256"]:
                raise Failed(f"the {key} wheel changed since the first run")

    def between(self, key):
        """What changed while no step ran came from live checks, from Unreal or from the user. It is theirs now."""
        known = self.state["projects"].get(key)
        if not known or "end" not in known:
            return []
        now = checks.snapshot(self.project(key))
        record = self.record(key) or {}
        theirs = []
        for name in checks.differences(known["end"], now):
            example = installer.EXAMPLES.get(record.get("example"), ("", installer.PLUGIN))[1]
            own = (name in record.get("files", {}) or name.startswith((installer.PLUGIN, example, *KEPT)) or
                   name.endswith(".uproject") or "/skills/pawnwire" in name)
            if not own and not checks.is_build(name):
                theirs.append(name)
                if name in now:
                    known["baseline"][name] = now[name]
                else:
                    known["baseline"].pop(name, None)
        uproject = [n for n in checks.differences(known["end"], now) if n.endswith(".uproject")]
        return ([f"changed between the steps: {', '.join(theirs[:20])}"] if theirs else []) + \
               ([f"the .uproject changed between the steps: {uproject[0]}"] if uproject else [])

    def take(self, name):
        """Run one step and note its result. Returns PASSED, FAILED or OPEN."""
        self.step, self.commands, self.notes = name, 0, []
        needs, key = {**STEPS, **EXTRA}[name]
        began = time.monotonic()
        before = self.state["steps"].get(name, {})
        status, problems = "passed", ""
        print(f"{datetime.now():%H:%M:%S} {name}", flush=True)
        try:
            if before.get("status") == "passed":
                print(f"  open: {name} passed already at {before['at']}. Use a new destination to run it again.")
                return OPEN
            if needs and self.state["steps"].get(needs, {}).get("status") != "passed":
                raise Open(f"it needs {needs}, which is {self.state['steps'].get(needs, {}).get('status', 'not run')}")
            self.preflight()
            self.notes += self.between(key)
            clips = checks.snapshot(self.store())
            try:
                getattr(self, "step_" + name.replace("-", "_"))()
            finally:
                if (self.project(key)).is_dir() and key in self.state["projects"]:
                    self.state["projects"][key]["end"] = checks.snapshot(self.project(key))
                need(checks.clips(clips, checks.snapshot(self.store())))
        except Open as reason:
            status, problems = "open", str(reason)
        except (Failed, OSError, ValueError, KeyError, subprocess.SubprocessError, zipfile.BadZipFile) as error:
            status, problems = "failed", str(error) if isinstance(error, Failed) else f"{type(error).__name__}: {error}"
        # A step that could not start keeps what an earlier try found.
        if status != "open" or before.get("status") != "failed":
            self.state["steps"][name] = {"status": status, "at": f"{datetime.now():%Y-%m-%d %H:%M:%S}",
                                         "seconds": round(time.monotonic() - began), "problems": problems, "notes": self.notes}
        self.write_state()
        for line in [*self.notes, *problems.splitlines()]:
            print("  " + line)
        print(f"  {status} in {time.monotonic() - began:.0f} s", flush=True)
        return {"passed": PASSED, "failed": FAILED, "open": OPEN}[status]

    def listing(self):
        """Every step with its result, and the code for the whole rehearsal."""
        rows, code = [], PASSED
        for name in [*STEPS, *(n for n in EXTRA if n in self.state["steps"])]:
            done = self.state["steps"].get(name)
            status = done["status"] if done else "not run"
            why = done["problems"].splitlines()[0][:160] if done and done["problems"] else ""
            took = f"{done['seconds']} s" if done else ""
            rows.append(f"{name:22}{status:9}{took:>7}  {why}".rstrip())
            if status == "failed":
                code = FAILED
            elif status != "passed" and code != FAILED:
                code = OPEN
        return "\n".join(rows), code

    # Parts of steps

    def new_project(self, key, template, user_file=None):
        source = Path(self.state["engine"], "Templates", template)
        folder = self.project(key)
        if folder.exists():
            raise Failed(f"{folder} is there from an earlier try. Use a new destination.")
        (folder / "Content").mkdir(parents=True)
        if (source / "Source").is_dir():
            shutil.copytree(source / "Source", folder / "Source")
        (folder / "Config").mkdir()
        for ini in (source / "Config").glob("Default*.ini"):
            shutil.copyfile(ini, folder / "Config" / ini.name)
        descriptor = load(source / f"{template}.uproject")
        descriptor["Plugins"] = descriptor.get("Plugins", []) + [{"Name": n, "Enabled": False} for n in NO_MCP]
        save(folder / f"{template}.uproject", descriptor)
        if user_file:
            (folder / user_file).write_text("# The user's own notes\n", encoding="utf-8")
        before = checks.snapshot(folder)
        save(self.root / f"{key}-before-install.json", before)
        self.state["projects"][key] = {"before": before, "baseline": dict(before),
                                       "uproject": (folder / f"{template}.uproject").read_text(encoding="utf-8")}
        self.write_state()
        return folder

    def user_edits(self, key):
        """What a user does while PawnWire is installed. All of it has to survive."""
        folder, known = self.project(key), self.state["projects"][key]
        ini = folder / "Config/DefaultGame.ini"
        ini.write_bytes((ini.read_bytes() if ini.is_file() else b"") + b"\n; " + MARK + b"\n")
        (folder / "Content/MyNotes.txt").write_bytes(MARK + b"\n")
        for name in ("Config/DefaultGame.ini", "Content/MyNotes.txt"):
            known["baseline"][name] = sha(folder / name)
        guide = folder / GUIDES[key]
        guide.write_bytes(guide.read_bytes() + b"\n" + MARK + b"\n")
        return guide.read_bytes()

    def guide_kept(self, key, mine):
        kept = (self.project(key) / installer.KEPT).rglob("SKILL.md")
        need([] if any(p.read_bytes() == mine for p in kept) else ["the user's edited guide was not saved in PawnWireKept"])

    def pw(self, wheel, key, *words, status, env=None, limit=1800, **wanted):
        """One installer command of the wheel, and its answer judged."""
        folder = self.project(key)
        argv = [*self.wheel_command(wheel), *words, "--project", ".", "--json"]
        code, out = self.run(argv, folder, env or dict(os.environ), limit, words[0])
        said = answered(out)
        need(checks.answer(code, said, status, **wanted))
        return said

    def installed_pw(self, key, shell, *words, limit=600):
        """The command that the install left in the project, as a person types it in that shell."""
        line = f"./{installer.CLI}/pw " + " ".join(words)
        if shell == "bash":
            if not (bash := find_bash()):
                raise Open("there is no Git Bash here")
            argv = [bash, "-c", line]
        else:
            argv = [shutil.which("powershell") or "powershell", "-NoProfile", "-NonInteractive", "-Command",
                    f"& {line}; exit $LASTEXITCODE"]
        return self.run(argv, self.project(key), self.command_env(), limit, "-".join(words[:2]).strip("-"))

    def record(self, key):
        path = self.project(key) / installer.MANIFEST
        return load(path) if path.is_file() else None

    def installed_files(self, key):
        folder, record = self.project(key), self.record(key) or {}
        names = [*record.get("files", {}), installer.PLUGIN + "/PawnWire.uplugin"]
        return {n: (folder / n).read_bytes() for n in names if (folder / n).is_file()}

    def check_installed(self, key, wheel, modules, example=None):
        folder, known, record = self.project(key), self.state["projects"][key], self.record(key)
        now = checks.snapshot(folder)
        uproject = next(folder.glob("*.uproject")).read_text(encoding="utf-8")
        need(checks.install(self.installed_files(key), record, members(wheel), modules, example) +
             checks.user_files(known["baseline"], now, True, (record or {}).get("files", {}), KEPT,
                               known.get("editor_dirs", ())) +
             checks.project_entry(known["uproject"], uproject, modules != "reader"))

    def launch(self, key, expected, *flags, profile=None, name=None):
        log = self.root / "logs" / f"{self.step}-{name or expected}-editor.log"
        log.parent.mkdir(exist_ok=True)
        log.unlink(missing_ok=True)
        folder = self.project(key)
        before = checks.content_tree(folder)
        code = self.start_headless(folder, flags, log)
        need([f"the headless editor ended with code {code}, see {log}"] if code or not log.is_file() else [])
        need([f"{log.name}: {p}" for p in checks.log(log.read_text(encoding="utf-8", errors="replace"), expected, profile)])
        created = checks.collection_dirs(before, checks.content_tree(folder))
        if created and key in self.state["projects"]:
            known = self.state["projects"][key]
            known["editor_dirs"] = sorted(created.union(known.get("editor_dirs", ())))
            self.notes.append(f"Unreal created {len(created)} collection directories, listed in editor_dirs")

    def build_shipping(self, key):
        folder = self.project(key)
        project = next(folder.glob("*.uproject"))
        receipt = folder / "Binaries/Win64" / f"{project.stem}-Win64-Shipping.target"
        receipt.unlink(missing_ok=True)     # ours: the next one must be from this build
        command = [str(Path(self.state["engine"], "Engine/Build/BatchFiles/Build.bat")), project.stem, "Win64", "Shipping",
                   f"-Project={project}", "-WaitMutex", "-NoHotReloadFromIDE", "-MaxParallelActions=4"]
        code, _ = self.run(installer.batch(command), folder, dict(os.environ), 1800, "shipping")
        need([f"the Shipping build failed with code {code}, see logs/"] if code or not receipt.is_file() else [])
        # A later build writes over the receipt, so each one is kept.
        shutil.copyfile(receipt, self.root / "logs" / f"{self.step}-{self.commands:02}-receipt.target")
        return load(receipt)

    def verified(self, **more):
        path = self.root / "verified.json"
        save(path, {**(load(path) if path.is_file() else {}), **more})

    def removed(self, key, said):
        """After an uninstall: the project is as before, apart from what Unreal and builds wrote."""
        folder, known = self.project(key), self.state["projects"][key]
        need([] if Path(said.get("recordings", {}).get("folder", "")) == self.store() else
             [f"uninstall looked at another clip store: {said.get('recordings')}"])
        bad, written = checks.uninstalled(known["baseline"], checks.snapshot(folder), KEPT,
                                          known.get("editor_dirs", ()))
        listed = self.root / f"{self.step}-written-by-unreal.txt"
        listed.write_text("\n".join(written) + "\n", encoding="utf-8")
        groups = {}
        for name in written:
            top = "/".join(name.split("/")[:2])
            groups[top] = groups.get(top, 0) + 1
        self.notes.append(f"written by Unreal or a build, all named in {listed}: " +
                          (", ".join(f"{top} ({n})" for top, n in sorted(groups.items())) or "nothing"))
        need(bad)

    # The steps of the C++ project

    def step_cpp_install(self):
        if "earlier" not in self.state:
            raise Open("there is no earlier wheel: give --earlier")
        self.new_project("cpp", "TP_Blank", "CLAUDE.md")
        self.pw(self.state["earlier"], "cpp", "install", "--modules", "both", "--example", EXAMPLE, "--engine",
                self.state["engine"], status="installed", modules="both", example=EXAMPLE)
        self.check_installed("cpp", self.state["earlier"], "both", EXAMPLE)
        self.launch("cpp", "Both")

    def step_cpp_update(self):
        mine = self.user_edits("cpp")
        self.pw(self.state["wheel"], "cpp", "update", "--engine", self.state["engine"], status="updated",
                env=self.command_env(), modules="both", previous="both")
        self.check_installed("cpp", self.state["wheel"], "both", EXAMPLE)
        self.guide_kept("cpp", mine)
        old, new = digests(members(self.state["earlier"])), digests(members(self.state["wheel"]))
        self.notes.append(f"the two wheels differ in {len(checks.same_files(old, new, 'wheel'))} files")
        self.launch("cpp", "Both")
        modules = load(self.project("cpp") / installer.PLUGIN / "Binaries/Win64/UnrealEditor.modules")
        self.verified(wheel={"name": Path(self.state["wheel"]).name, "sha256": self.state["wheel_sha256"]},
                      engine=modules["BuildId"], record=self.record("cpp"), members=new)

    def step_cpp_shipping(self):
        receipt = self.build_shipping("cpp")
        need(checks.shipping(receipt, checks.forbidden(self.project("cpp"))))

    def step_prebuilt(self):
        prebuilt = self.root / "Prebuilt"
        if not prebuilt.exists():
            code, _ = self.run([shutil.which("powershell") or "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                                "-File", str(ROOT / "install/Stage-Prebuilt.ps1"), "-Plugin",
                                str(self.project("cpp") / installer.PLUGIN), "-Destination", str(prebuilt), "-EngineRoot",
                                self.state["engine"]], self.root, dict(os.environ), 300, "stage-prebuilt")
            need([f"Stage-Prebuilt.ps1 failed with code {code}"] if code else [])
        folder = self.new_project("prebuilt", "TP_BlankBP")
        shutil.copytree(prebuilt, folder / installer.PLUGIN)
        self.launch("prebuilt", "Both")
        self.verified(prebuilt={p.relative_to(prebuilt).as_posix(): sha(p) for p in sorted(prebuilt.rglob("*")) if p.is_file()})

    def step_cpp_bridge(self):
        self.pw(self.state["wheel"], "cpp", "update", "--modules", "bridge", "--engine", self.state["engine"],
                status="updated", env=self.command_env(), modules="bridge", previous="both")
        self.check_installed("cpp", self.state["wheel"], "bridge", EXAMPLE)
        self.launch("cpp", "Bridge")
        self.launch("cpp", "disabled", "-PawnWireMode=Both", *LIVE_FLAGS, profile="Bridge")

    def step_cpp_broken_update(self):
        broken = changed_wheel(self.state["wheel"], self.root / "broken-never-install" / Path(self.state["wheel"]).name,
                               BROKEN, lambda data: data + FAULT)
        folder = self.project("cpp")
        keep = lambda snapshot: {n: v for n, v in snapshot.items()
                                 if not {"Intermediate", "Saved", "DerivedDataCache", "__pycache__"} & set(n.split("/"))}
        before = keep(checks.snapshot(folder))
        said = self.pw(broken, "cpp", "update", "--engine", self.state["engine"], status="failed", env=self.command_env(),
                       reason="build_failed", restored=True, left=[])
        need([] if "PW_REHEARSAL_PLANTED_FAULT" in said.get("message", "") else
             [f"the update failed for another reason than the planted one: {said.get('message')}"])
        need([f"not as before the failed update: {n}" for n in checks.differences(before, keep(checks.snapshot(folder)))])
        self.check_installed("cpp", self.state["wheel"], "bridge", EXAMPLE)
        self.launch("cpp", "Bridge")

    def step_cpp_uninstall(self):
        code, out = self.installed_pw("cpp", "powershell", "uninstall", "--json")
        said = answered(out)
        need(checks.answer(code, said, "removed"))
        self.removed("cpp", said)
        self.launch("cpp", "removed")

    # The steps of the Blueprint project

    def step_bp_install(self):
        self.new_project("bp", "TP_BlankBP", "AGENTS.md")
        self.pw(self.state["wheel"], "bp", "install", "--modules", "both", "--engine", self.state["engine"],
                status="installed", modules="both")
        self.check_installed("bp", self.state["wheel"], "both")
        self.launch("bp", "Both")

    def step_bp_recorder(self):
        mine = self.user_edits("bp")
        self.pw(self.state["wheel"], "bp", "update", "--modules", "recorder", "--engine", self.state["engine"],
                status="updated", env=self.command_env(), modules="recorder", previous="both")
        self.check_installed("bp", self.state["wheel"], "recorder")
        self.guide_kept("bp", mine)
        self.launch("bp", "Recorder")
        self.launch("bp", "Recorder", *LIVE_FLAGS, name="Recorder-live-flags")
        self.launch("bp", "disabled", "-PawnWireMode=Both", *LIVE_FLAGS, profile="Recorder")

    def step_bp_uninstall(self):
        code, out = self.installed_pw("bp", "bash", "uninstall", "--json")
        said = answered(out)
        need(checks.answer(code, said, "removed"))
        self.removed("bp", said)
        self.launch("bp", "removed")

    def step_bp_reader(self):
        self.pw(self.state["wheel"], "bp", "install", "--modules", "reader", status="installed", modules="reader")
        self.check_installed("bp", self.state["wheel"], "reader")
        code, out = self.installed_pw("bp", "powershell", "clip", "list", "--json")
        need([] if code == 0 and CLIP in out else [f"the reader does not list the saved clip (exit code {code})"])
        code, _ = self.installed_pw("bp", "powershell", "clip", "show", CLIP)
        need([] if code == 0 else [f"the reader does not open the saved clip (exit code {code})"])
        code, _ = self.installed_pw("bp", "powershell", "doctor")
        need([] if code == 2 else [f"the reader knows a live command: `pw doctor` ended with code {code}"])
        self.launch("bp", "removed")

    def step_bp_reader_uninstall(self):
        said = self.pw(self.state["wheel"], "bp", "uninstall", status="removed", env=self.command_env(), limit=600)
        self.removed("bp", said)

    # The Shipping build before the freeze

    def step_shipping_adapters(self):
        folder = self.new_project("shipping", "TP_Blank")
        self.pw(self.state["wheel"], "shipping", "install", "--modules", "both", "--skills", "none", "--engine",
                self.state["engine"], status="installed", modules="both")
        # The adapters come after the install, so that its editor build does not compile them.
        for descriptor in sorted(self.examples.glob("*/*/*.uplugin")):
            shutil.copytree(descriptor.parent, folder / "Plugins" / descriptor.parent.name,
                            ignore=shutil.ignore_patterns("Binaries", "Intermediate"))
        for data in sorted(self.examples.glob("*/adapters/*.json")):
            (folder / ".pawnwire/adapters").mkdir(parents=True, exist_ok=True)
            shutil.copyfile(data, folder / ".pawnwire/adapters" / data.name)
        found = checks.adapters(folder)
        self.notes.append("adapters in the build: " + ", ".join(sorted(found)))
        healthy = checks.shipping(self.build_shipping("shipping"), checks.forbidden(folder))
        planted = next((path for _, (path, d) in sorted(found.items())
                        if [r["Name"] for r in d.get("Plugins", [])] == ["PawnWire"]), None)
        need([] if planted else ["no adapter refers to PawnWire alone, so no fault can be planted"])
        kept = planted.read_bytes()
        descriptor = load(planted)
        descriptor["Plugins"][0].pop("TargetAllowList", None)
        save(planted, descriptor)
        try:
            receipt = self.build_shipping("shipping")
        finally:
            planted.write_bytes(kept)
        seen = [r["Path"] for r in receipt.get("RuntimeDependencies", []) if r["Path"].endswith("/PawnWire.uplugin")]
        self.notes.append(f"planted fault, {planted.stem} without the limit: " +
                          (f"the receipt names {seen[0]}" if seen else "PawnWire.uplugin is NOT in the receipt"))
        need(healthy + ([] if seen else ["the planted fault was not found, so gap 29 was read wrongly"]) +
             (checks.unlimited(folder) if healthy else []))


# Judging for the PowerShell scripts ---------------------------------------------------------------

def product(source):
    """{name: digest} of what the wheel is built from, in a checkout."""
    listed = json.loads(re.search(r"^only-include = (\[.*\])$", (source / "pyproject.toml").read_text(encoding="utf-8"), re.M)[1])
    found = {}
    for entry in listed:
        path = source / entry
        for file in [path] if path.is_file() else installer.own_files(path):
            found[file.relative_to(source).as_posix()] = installer.digest(file.read_bytes())
    return found


def inputs(rehearsal, engine, wheel, prebuilt, source, project=None):
    """Is what goes out the same as what was rehearsed? Returns (problems, one line on what was compared)."""
    known = load(rehearsal / "verified.json")
    missing = [k for k in ("wheel", "engine", "record", "members", "prebuilt") if not known.get(k)]
    if missing:
        return [f"the rehearsal did not record {', '.join(missing)}: run cpp-update and prebuilt first"], ""
    bad = []
    build = load(engine / "Engine/Binaries/Win64/UnrealEditor.modules").get("BuildId")
    stamp = load(prebuilt / "profile.json")
    if stamp.get("testHost"):
        bad.append("the prebuilt plugin is a fixture build")
    if unknown := set(stamp.get("modules", [])) - set(installer.MODULES["both"]):
        bad.append(f"unknown modules: {', '.join(unknown)}")
    if not build or {build} != {known["engine"], load(prebuilt / "Binaries/Win64/UnrealEditor.modules").get("BuildId")}:
        bad.append("the engine build ID changed")
    found = {p.relative_to(prebuilt).as_posix(): sha(p) for p in prebuilt.rglob("*") if p.is_file()}
    bad += checks.same_files(known["prebuilt"], found, "prebuilt")
    files = members(wheel)
    if sha(wheel) != known["wheel"]["sha256"]:
        bad.append(f"this is not the rehearsed wheel, {known['wheel']['name']}")
    bad += checks.same_files(known["members"], digests(files), "wheel")
    bad += checks.same_files(known["members"], product(source), "checkout")
    bad += [f"install record: {p}" for p in checks.record_matches(known["record"], files)]
    if project:
        record = load(project / installer.MANIFEST)
        bad += [f"installed project: {key} is {record.get(key)!r}, rehearsed {known['record'].get(key)!r}"
                for key in ("version", "modules", "example", "files") if record.get(key) != known["record"].get(key)]
        bad += [f"installed project: {p}" for p in unchanged(project)]
    return bad, (f"{stamp.get('profile')}: the wheel, {len(known['members'])} of its files in the checkout (CLI and skills "
                 f"among them), {len(known['record']['files'])} files of the install record, {len(found)} prebuilt files, "
                 f"engine {build}" + (", and the installed project" if project else ""))


def unchanged(project):
    """The installed files are still what the install record says."""
    record = load(project / installer.MANIFEST)
    bad = [] if record.get("state") == "complete" else ["the install is not complete"]
    return bad + [f"changed since the install: {n}" for n, mark in record.get("files", {}).items()
                  if not (project / n).is_file() or installer.digest((project / n).read_bytes()) != mark]


def cooked(project, receipt, stage=None):
    staged = manifests = None
    if stage:
        staged = [p.relative_to(stage).as_posix() for p in stage.rglob("*") if p.is_file()]
        manifests = {p.name: p.read_text(encoding="utf-8-sig", errors="replace")
                     for folder in (project, stage) for p in folder.glob("Manifest*.txt")}
    return checks.shipping(load(receipt), checks.forbidden(project), staged, manifests)


def verdict(problems, passed):
    for problem in problems:
        print(problem)
    print(f"FAIL {len(problems)} problems" if problems else f"PASS {passed}")
    return FAILED if problems else PASSED


def parser():
    top = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = top.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="run steps", epilog="Steps: " + ", ".join([*STEPS, *EXTRA]))
    run.add_argument("steps", nargs="*", metavar="STEP")
    for name in ("wheel", "earlier", "engine"):
        run.add_argument("--" + name)
    listed = sub.add_parser("list", help="show every step's result")
    helper = sub.add_parser("pw", help="the installed command of a rehearsal project, with the rehearsal's clip store")
    editor = sub.add_parser("editor", help="open a rehearsal project in Unreal with the rehearsal's clip store")
    for p in (run, listed, helper, editor):
        p.add_argument("--destination", required=True)
    for p in (helper, editor):
        p.add_argument("project", choices=tuple(FOLDERS))
        p.add_argument("words", nargs=argparse.REMAINDER)
    check = sub.add_parser("inputs", help="compare what goes out with what was rehearsed")
    for name in ("rehearsal", "engine", "wheel"):
        check.add_argument("--" + name, required=True, type=Path)
    check.add_argument("--prebuilt", type=Path)
    check.add_argument("--source", type=Path, default=ROOT)
    check.add_argument("--project", type=Path)
    installed = sub.add_parser("project", help="check a project's install record and name its adapters")
    installed.add_argument("--project", required=True, type=Path)
    ship = sub.add_parser("shipping", help="judge a Shipping receipt, and staged files and manifests after a cook")
    for name in ("project", "receipt"):
        ship.add_argument("--" + name, required=True, type=Path)
    ship.add_argument("--stage", type=Path)
    return top


def main(argv=None, make=Rehearsal):
    args = parser().parse_args(argv)
    sys.stdout.reconfigure(errors="backslashreplace")
    try:
        if args.command == "inputs":
            bad, what = inputs(args.rehearsal, args.engine, args.wheel, args.prebuilt or args.rehearsal / "Prebuilt",
                               args.source, args.project)
            return verdict(bad, what)
        if args.command == "project":
            bad = unchanged(args.project)
            for name in sorted(checks.adapters(args.project)):
                print(f"adapter {name}")
            return verdict(bad, "the installed files are as recorded")
        if args.command == "shipping":
            return verdict(cooked(args.project, args.receipt, args.stage), "no PawnWire or adapter in the packaged game")
        rehearsal = make(args.destination)
        if args.command == "run":
            if unknown := [s for s in args.steps if s not in {**STEPS, **EXTRA}]:
                raise ValueError(f"no step {', '.join(unknown)}. Steps: {', '.join([*STEPS, *EXTRA])}")
            rehearsal.configure(args.wheel, args.earlier, args.engine)
            names = args.steps or [n for n in STEPS if rehearsal.state["steps"].get(n, {}).get("status") != "passed"]
            codes = [rehearsal.take(name) for name in names]
            print("\n" + rehearsal.listing()[0])
            return FAILED if FAILED in codes else OPEN if OPEN in codes else PASSED
        if rehearsal.state is None:
            raise ValueError(f"no rehearsal in {rehearsal.root}")
        if args.command == "list":
            rows, code = rehearsal.listing()
            print(rows)
            return code
        words = args.words[1:] if args.words[:1] == ["--"] else args.words
        folder = rehearsal.project(args.project)
        if args.command == "editor":
            child = subprocess.Popen([rehearsal.editor_path(), str(next(folder.glob("*.uproject"))), *words],
                                     env=rehearsal.store_env())
            print(f"UnrealEditor process {child.pid}, clip store {rehearsal.store()}. Close it before the next step.")
            return PASSED
        script = folder / installer.CLI / "cli/pw.py"
        if not script.is_file():
            raise ValueError(f"PawnWire is not installed in {folder}")
        return subprocess.run([sys.executable, str(script), *words], cwd=folder, env=rehearsal.command_env()).returncode
    except (ValueError, OSError, KeyError, zipfile.BadZipFile) as error:
        print(f"Cannot run: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
