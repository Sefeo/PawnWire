# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""The release rehearsal without Unreal: its judges, and every step against the real installer.

The wheel is zipped from this checkout, the engine only pretends to compile, and a written log stands in for a
headless editor start. The installer, its answers, pw.cmd and the shell script are the real ones.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch
import zipfile

from cli import installer
from tests.test_install import FAKE_BUILD, WINDOWS, make_engine, temporary, write
from tools import compare_releases, rehearsal, rehearsal_checks as checks

ROOT = Path(__file__).resolve().parents[1]
# A compile fault that is planted in a source file stops the made-up build as it stops the real one. A Shipping build
# names PawnWire's descriptor in its receipt when an adapter refers to it without the limit to the editor.
BUILD = '''import json, sys
from pathlib import Path
project = Path(next(a for a in sys.argv if a.startswith("-Project="))[9:])
for source in project.parent.glob("Plugins/*/Source/**/*.cpp"):
    if b"PW_REHEARSAL_PLANTED_FAULT" in source.read_bytes():
        print(f"{source}(1): error C1189: #error:  PW_REHEARSAL_PLANTED_FAULT")
        sys.exit(6)
if "-TargetType=Editor" in sys.argv:
    print("Using Visual Studio 14.50.35732 toolchain (path) and Windows SDK")
if "Shipping" in sys.argv:
    # The rehearsal may pin a different eligible compiler on the runner.
    version = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("-CompilerVersion=")), "14.50.35732")
    print(f"Using Visual Studio {version} toolchain (path) and Windows SDK", file=sys.stderr)
    dependencies = [{"Path": f"$(ProjectDir)/{project.name}", "Type": "UFS"}]
    for plugin in project.parent.glob("Plugins/*/*.uplugin"):
        for reference in json.loads(plugin.read_text(encoding="utf-8")).get("Plugins", []):
            if reference["Name"] == "PawnWire" and plugin.stem != "PawnWire" and "TargetAllowList" not in reference:
                dependencies.append({"Path": "$(ProjectDir)/Plugins/PawnWire/PawnWire.uplugin", "Type": "UFS"})
    out = project.parent / "Binaries/Win64"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{project.stem}-Win64-Shipping.target").write_text(json.dumps(
        {"Configuration": "Shipping", "BuildProducts": [], "RuntimeDependencies": dependencies, "BuildPlugins": []}))
    sys.exit(0)
'''


# What a cook leaves behind: a receipt, a staged game and its manifests. The game is a copy of cmd.exe, which stays
# open as a game would. With plant.txt in the engine, the receipt names PawnWire's descriptor.
COOK = '''import json, os, shutil, sys
from pathlib import Path
project = Path(next(a for a in sys.argv if a.startswith("-project="))[9:])
root, name, engine = project.parent, project.stem, Path(__file__).parent
(engine / "cook-arguments.txt").write_text(" ".join(sys.argv[1:]), encoding="utf-8")
stock = (engine / "stock.txt").exists()
if stock:
    print("Running UnrealBuildTool.dll -Mode=ValidatePlatforms -OutputSDKs")
elif not (engine / "silent.txt").exists():
    version = "14.51.36246" if (engine / "wrong-compiler.txt").exists() else "14.50.35732"
    print(f"Using Visual Studio {version} toolchain (path) and Windows SDK")
paths = [f"$(ProjectDir)/{project.name}"]
if (engine / "plant.txt").exists():
    paths.append("$(ProjectDir)/Plugins/PawnWire/PawnWire.uplugin")
stage = root / "Saved/StagedBuilds/Windows"
binary = "UnrealGame" if stock else name
target = "Engine" if stock else name
receipt = (engine if stock else root) / "Binaries/Win64"
destination = stage / target / "Binaries/Win64"
for folder in (receipt, destination, stage / name):
    folder.mkdir(parents=True, exist_ok=True)
(receipt / f"{binary}-Win64-Shipping.target").write_text(json.dumps(
    {"Configuration": "Shipping", "RuntimeDependencies": [{"Path": p, "Type": "UFS"} for p in paths]}))
exe = f"{binary}-Win64-Shipping.exe"
shutil.copyfile(Path(os.environ["SystemRoot"], "System32/cmd.exe"), destination / exe)
if stock:
    shutil.copyfile(project, stage / name / project.name)
    (receipt / exe).write_bytes(b"different")
for kind in ("UFSFiles", "NonUFSFiles"):
    (stage / f"Manifest_{kind}_Win64.txt").write_text("Game/Content/A.uasset\\t1\\n")
'''


def script(name, *arguments):
    """(exit code, output) of a script in tools/, run by Windows PowerShell."""
    done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                           str(ROOT / "tools" / name), *map(str, arguments)], capture_output=True, timeout=300)
    return done.returncode, (done.stdout + done.stderr).decode("utf-8", "replace")


def make_templates(engine):
    for name in ("TP_Blank", "TP_BlankBP"):
        folder = engine / "Templates" / name
        if name == "TP_Blank":
            (folder / "Source").mkdir(parents=True, exist_ok=True)
        write(folder / "Config/DefaultEngine.ini", "[x]\n")
        write(folder / "Config/DefaultGame.ini", "[y]\n")
        write(folder / f"{name}.uproject", '{\n\t"FileVersion": 3,\n\t"EngineAssociation": ""\n}\n')
    write(engine / "Templates/TP_Blank/Source/TP_Blank/TP_Blank.cpp", "// game\n")
    write(engine / "Engine/Binaries/Win64/UnrealEditor.modules", '{"BuildId": "1", "Modules": {}}')


def make_adapter(examples, name, limited=True):
    reference = {"Name": "PawnWire", "Enabled": True, **({"TargetAllowList": ["Editor"]} if limited else {})}
    write(examples / f"one/{name}/{name}.uplugin", json.dumps(
        {"Plugins": [reference], "Modules": [{"Name": name, "Type": "Runtime", "TargetAllowList": ["Editor"]}]}))


def make_source(folder):
    """A copy of this checkout's product and examples, whose combat adapter is limited to the editor."""
    for name in [*rehearsal.product(ROOT), "pyproject.toml"]:
        write(folder / name, (ROOT / name).read_bytes())
    path = folder / "examples/combat/WireCombat/WireCombat.uplugin"
    descriptor = json.loads(path.read_text(encoding="utf-8"))
    for reference in descriptor["Plugins"]:
        reference["TargetAllowList"] = ["Editor"]
    write(path, json.dumps(descriptor))
    return folder


def make_wheel(source, target, changes=()):
    """The product and examples of `source`, laid out as the wheel is."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in rehearsal.product(source):
            data = (source / name).read_bytes()
            archive.writestr(f"pawnwire/{name}", dict(changes).get(name, lambda d: d)(data))
        archive.writestr("pawnwire-1.dist-info/RECORD", "")
    return target


class EngineDiscoveryTest(unittest.TestCase):
    def test_only_use_automatic_discovery_for_the_requested_build(self):
        root = temporary(self)
        engine = make_engine(root / "target", (5, 8, 4))
        trial = rehearsal.Rehearsal(root / "trial")
        trial.state = {"engine": str(engine)}
        self.assertEqual(trial.association(), "5.8")
        with patch.object(installer, "registered_engine", return_value=(engine, "registry")) as resolve:
            self.assertEqual(trial.blueprint_engine_args(), [])
            resolve.assert_called_once_with("5.8")
            for other in (root / "another", None):
                resolve.return_value = (other, None)
                self.assertEqual(trial.blueprint_engine_args(), ["--engine", str(engine)])


class Offline(rehearsal.Rehearsal):
    open_editors, free = [], 100

    def unreal_running(self):
        return self.open_editors

    def free_gb(self, path):
        return self.free

    def run(self, argv, cwd, env, limit, label):
        return super().run(argv, cwd, {**env, "UE_SDKS_ROOT": "x"}, limit, label)

    def wheel_command(self, wheel):
        unpacked = self.root.parent / ("unpacked-" + rehearsal.sha(wheel)[:12])
        if not unpacked.exists():
            with zipfile.ZipFile(wheel) as archive:
                archive.extractall(unpacked)
        return [sys.executable, str(unpacked / "pawnwire/cli/pw.py")]

    def start_headless(self, project, flags, log):
        lines = ["LogInit: Engine is initialized. Leaving FEngineLoop::Init()"]
        stamp = project / installer.PLUGIN / "profile.json"
        if stamp.is_file():
            profile = rehearsal.load(stamp)["profile"]
            wanted = next((f.split("=")[1] for f in flags if f.startswith("-PawnWireMode=")), profile)
            if wanted != profile:
                lines.append(f"LogTemp: Error: PawnWire: incompatible mode {wanted} for {profile}, features disabled")
            else:
                lines.append(f"LogTemp: Display: PawnWire: installed={profile} mode={profile} recorder="
                             f"{int(profile != 'Bridge')} bridge={int(profile != 'Recorder')} history=0 keys=0")
        log.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return 0


def call(*argv, make=Offline):
    """(exit code, what it printed)"""
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        out.reconfigure = lambda **_: None
        code = rehearsal.main([str(a) for a in argv], make=make)
    return code, out.getvalue()


@unittest.skipUnless(WINDOWS, "needs Windows")
class RehearsalFixture(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.root = temporary(cls)
        cls.engine = make_engine(cls.root / "UE")
        write(cls.engine / "Engine/fake.py", BUILD + FAKE_BUILD)
        make_templates(cls.engine)
        cls.source = make_source(cls.root / "checkout")
        cls.wheel = make_wheel(cls.source, cls.root / "new/pawnwire-1.0.0-py3-none-any.whl")
        cls.earlier = make_wheel(cls.source, cls.root / "old/pawnwire-1.0.0-py3-none-any.whl",
                                 {"skills/pawnwire/SKILL.md": lambda d: d + b"\nOlder text.\n",
                                  "cli/clips.py": lambda d: d + b"\n# older\n"})
        make_adapter(cls.root / "adapters", "WireOne")
        cls.destination = cls.root / "run"
        Offline.examples = cls.root / "adapters"
        cls.addClassCleanup(delattr, Offline, "examples")


class StepsTest(RehearsalFixture):
    """Share one complete run across the checks that inspect its outputs."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.code, cls.output = call("run", "--destination", cls.destination, "--wheel", cls.wheel, "--earlier", cls.earlier,
                                    "--engine", cls.engine)

    def test_every_step_passes(self):
        self.assertEqual(self.code, 0, self.output)
        code, listed = call("list", "--destination", self.destination)
        self.assertEqual(code, 0, listed)
        self.assertEqual(len(re.findall(r" passed ", listed)), len(rehearsal.STEPS), listed)

    def test_the_project_was_recorded_before_the_first_install(self):
        for key in ("cpp", "bp"):
            before = rehearsal.load(self.destination / f"{key}-before-install.json")
            self.assertFalse([n for n in before if "PawnWire" in n or n.startswith((".claude", "Plugins", "Binaries"))])
        self.assertIn("Intermediate/", (self.destination / "cpp-uninstall-written-by-unreal.txt").read_text())

    def test_what_goes_out_is_what_was_rehearsed(self):
        args = ["inputs", "--rehearsal", self.destination, "--engine", self.engine, "--source", self.source]
        self.assertEqual(call(*args, "--wheel", self.wheel)[0], 0, call(*args, "--wheel", self.wheel)[1])
        other = self.root / "other/pawnwire-1.0.0-py3-none-any.whl"
        rehearsal.changed_wheel(self.wheel, other, "pawnwire/skills/pawnwire/SKILL.md", lambda d: d[:-1] + b"!")
        code, said = call(*args, "--wheel", other)
        self.assertEqual(code, 1, said)
        self.assertIn("wheel: changed: skills/pawnwire/SKILL.md", said)
        self.assertIn("install record: differs from the wheel: .claude/skills/pawnwire/SKILL.md", said)
        prebuilt = self.root / "prebuilt-copy"
        shutil.copytree(self.destination / "Prebuilt", prebuilt)
        dll = prebuilt / "Binaries/Win64/UnrealEditor-PawnWire.dll"
        dll.write_text("y")
        code, said = call(*args, "--wheel", self.wheel, "--prebuilt", prebuilt)
        self.assertEqual(code, 1, said)
        self.assertIn("prebuilt: changed: Binaries/Win64/UnrealEditor-PawnWire.dll", said)
        source = make_source(self.root / "later")
        write(source / "cli/clips.py", (ROOT / "cli/clips.py").read_bytes() + b"# later\n")
        write(source / "cli/new.py", "x")
        args[-1] = source
        code, said = call(*args, "--wheel", self.wheel)
        self.assertIn("checkout: changed: cli/clips.py", said)
        self.assertIn("checkout: new: cli/new.py", said)

    def test_the_powershell_scripts_pass_their_arguments_and_exit_codes(self):
        folder = self.root / "by powershell"
        code, said = script("Test-Distribution.ps1", "-Destination", folder, "-Wheel", self.wheel, "-EngineRoot", self.engine,
                            "-Step", "cpp-install,cpp-update")
        self.assertEqual(code, 3, said)
        self.assertEqual({n: s["status"] for n, s in rehearsal.load(folder / "state.json")["steps"].items()},
                         {"cpp-install": "open", "cpp-update": "open"}, said)
        code, said = script("Test-RehearsalInputs.ps1", "-Rehearsal", self.destination, "-EngineRoot", self.engine,
                            "-Wheel", self.wheel, "-Source", self.source)
        self.assertEqual(code, 0, said)
        self.assertIn("PASS Both: the wheel", said)
        code, said = script("Test-RehearsalInputs.ps1", "-Rehearsal", self.destination, "-EngineRoot", self.engine,
                            "-Wheel", self.earlier, "-Source", self.source)
        self.assertEqual(code, 1, said)

    def test_the_wheel_must_stay_the_same_file(self):
        code, said = call("run", "--destination", self.destination, "--wheel", self.earlier, "bp-install")
        self.assertEqual(code, 2, said)
        self.assertIn("another --wheel", said)


class ResumeTest(RehearsalFixture):
    def test_frozen_resume(self):
        engine = self.root / "frozen-engine"
        shutil.copytree(self.engine, engine)
        templates = engine / "Templates"
        write(templates / "TP_Blank/TP_Blank.uproject", '{"Modules":[{"Name":"TP_Blank"}]}')
        write(templates / "TP_Blank/Source/TP_Blank/TP_Blank.Build.cs", "// rules")
        write(engine / "Engine/Config/Windows/Windows_SDK.json", "{}")
        write(engine / "Engine/Binaries/Win64/UnrealEditor.exe", "fixture")
        for plugin in ("ChaosVehiclesPlugin", "GameplayAbilities", "CommonUI"):
            write(engine / f"Engine/Plugins/{plugin}.uplugin", "{}")
        for name in ("TP_ThirdPersonBP", "TP_TopDownBP", "TP_VehicleAdvBP"):
            write(templates / name / f"{name}.uproject", "{}")
            write(templates / name / "Config/DefaultEngine.ini", "[x]")
        for level in ("TP_ThirdPersonBP/Content/ThirdPerson/Lvl_ThirdPerson.umap",
                      "TP_VehicleAdvBP/Content/VehicleTemplate/Maps/Lvl_VehicleBasic.umap",
                      "TemplateResources/Standard/Variant_Combat/Content/Lvl_Combat.umap",
                      "TemplateResources/Standard/Variant_Strategy/Content/LVL_Strategy.umap"):
            write(templates / level, "level")
        run = self.root / "frozen"
        args = ["--destination", run]
        freeze = ["freeze", *args, "--engine", engine, "--wheel", self.wheel, "--source", self.source, "--earlier"]
        with patch.object(installer, "registered_engine", return_value=(engine, None)), \
                patch.object(installer, "find_compiler", return_value={"ok": True}), \
                patch.object(Offline, "blueprint_engine_args", return_value=["--engine", str(engine)]), \
                patch.dict(os.environ, {"UE_SDKS_ROOT": "x"}):
            self.assertIn("same file", call(*freeze, self.wheel)[1])
            (templates / level).unlink()
            self.assertIn("LVL_Strategy", call(*freeze, self.earlier)[1])
            self.assertFalse(run.exists())
            write(templates / level, "level")
            code, said = call(*freeze, self.earlier)
            self.assertEqual(code, 0, said)
            with Offline(run).exclusive_run():
                self.assertIn("run.lock", call("run", *args)[1])
            self.assertIn("another --engine", call("run", *args, "--engine", self.engine)[1])
            self.assertIn("another --wheel", call("run", *args, "--wheel", self.earlier)[1])
            code, said = call("run", *args, "cpp-install")
            self.assertEqual(code, 0, said)
            self.assertIn("cpp-update", call("list", *args)[1])
            for path in (next((run / "logs").glob("*editor.log")), run / "cpp-before-install.json",
                         next((run / "Cpp game").glob("*.uproject")), engine / "Engine/Build/Build.version",
                         next((run / "Local/PawnWire").rglob("*.json")), run / "state.json", self.wheel):
                original = path.read_bytes()
                try:
                    path.unlink()
                    self.assertEqual(call("run", *args, "cpp-update")[0], 2, path)
                finally:
                    path.write_bytes(original)
            broken = self.root / "interrupted"
            shutil.copytree(run, broken)
            partial = broken / "Cpp game/Content/partial.txt"

            def interrupt():
                write(partial, "interrupted")
                raise KeyboardInterrupt

            with patch.object(Offline, "step_cpp_update", side_effect=interrupt):
                with self.assertRaises(KeyboardInterrupt):
                    call("run", "--destination", broken, "cpp-update")
            self.assertTrue(partial.exists())
            with patch.object(Offline, "pw") as installer_call:
                self.assertIn("unfinished mutation", call("run", "--destination", broken)[1])
                installer_call.assert_not_called()
            code, said = call("run", *args, "cpp-update")
            self.assertEqual(code, 0, said)
            self.assertIn("finish cpp-shipping", call("run", *args, "cpp-bridge")[1])
            code, said = call("run", *args, *list(rehearsal.STEPS)[2:])
            self.assertEqual(code, 0, said)
            self.assertEqual(call("run", *args)[0], rehearsal.OPEN)
            code, said = call("run", *args, "shipping-adapters")
            self.assertEqual(code, 0, said)
            self.assertEqual(call("list", *args)[0], 0)
            state = rehearsal.load(run / "state.json")
            self.assertEqual([a["step"] for a in state["attempts"] if a["status"] == "passed"],
                             [*rehearsal.STEPS, *rehearsal.EXTRA])
            next((run / "Prebuilt").rglob("*.dll")).unlink()
            self.assertIn("evidence changed", call("run", *args)[1])


class CookTest(RehearsalFixture):
    def test_the_cook_script(self):
        write(self.engine / "Engine/uat.py", COOK)
        write(self.engine / "Engine/Build/BatchFiles/RunUAT.bat",
              f'@echo off\r\n"{sys.executable}" "%~dp0..\\..\\uat.py" %*\r\nexit /b %errorlevel%\r\n')
        folder = self.root / "cooked"
        code, said = call("run", "--destination", folder, "--wheel", self.wheel, "--earlier", self.earlier, "--engine",
                          self.engine, "cpp-install", "bp-install")
        self.assertEqual(code, 0, said)
        # A project without an adapter gets one in the copy, and the editor is then built once more.
        project, cook = folder / "BP game", self.root / "cook-bp"
        code, said = script("Test-Shipping.ps1", "-EngineRoot", self.engine, "-Project", project, "-Destination", cook,
                            "-CompilerVersion", "14.50.35732")
        self.assertEqual(code, 0, said)
        self.assertIn("PASS Shipping cook", said)
        self.assertIn("Shipping MSVC 14.50.35732", said)
        self.assertIn("Editor adapter MSVC 14.50.35732", said)
        code, said = script("Test-Shipping.ps1", "-EngineRoot", self.engine, "-Project", project,
                            "-Destination", self.root / "not-a-control", "-UnscopedControl")
        self.assertNotEqual(code, 0, said)
        self.assertIn("requires an unscoped", said)
        self.assertTrue((cook / "Plugins/WireCombat/Binaries/Win64/UnrealEditor-WireCombat.dll").is_file())
        self.assertIn("-ubtargs=-CompilerVersion=14.50.35732",
                      (self.engine / "Engine/cook-arguments.txt").read_text(encoding="utf-8"))
        path = next(project.glob("*.uproject"))
        original = path.read_bytes()
        descriptor = rehearsal.load(path)
        next(p for p in descriptor["Plugins"] if p["Name"] == "WireCombat").pop("TargetAllowList")
        try:
            rehearsal.save(path, descriptor)
            refused = self.root / "unrestricted"
            code, said = script("Test-Shipping.ps1", "-EngineRoot", self.engine, "-Project", project,
                                "-Destination", refused)
            self.assertNotEqual(code, 0, said)
            self.assertIn("explicit editor-only", said)
            self.assertFalse(refused.exists())
        finally:
            path.write_bytes(original)
        silent = self.engine / "Engine/silent.txt"
        write(silent, "x")
        try:
            code, said = script("Test-Shipping.ps1", "-EngineRoot", self.engine, "-Project", project,
                                "-Destination", self.root / "cook-silent", "-CompilerVersion", "14.50.35732")
            self.assertNotEqual(code, 0, said)
            self.assertIn("No Shipping toolchain reported", said)
        finally:
            silent.unlink()
        stock = self.engine / "Engine/stock.txt"
        write(stock, "x")
        try:
            code, said = script("Test-Shipping.ps1", "-EngineRoot", self.engine, "-Project", project,
                                "-Destination", self.root / "cook-stock")
            self.assertNotEqual(code, 0, said)
            self.assertIn("staged game differs", said)
        finally:
            stock.unlink()
        wrong = self.engine / "Engine/wrong-compiler.txt"
        write(wrong, "x")
        try:
            code, said = script("Test-Shipping.ps1", "-EngineRoot", self.engine, "-Project", project,
                                "-Destination", self.root / "cook-wrong", "-CompilerVersion", "14.50.35732")
            self.assertNotEqual(code, 0, said)
            self.assertIn("Unexpected Shipping toolchain 14.51.36246", said)
        finally:
            wrong.unlink()
        self.assertTrue((cook / "Plugins/WireCombat/WireCombat.uplugin").is_file())
        self.assertNotIn("-skipbuildeditor", (self.engine / "Engine/cook-arguments.txt").read_text(encoding="utf-8"))
        self.assertEqual((cook / "TP_BlankBP.uproject").read_bytes(), (project / "TP_BlankBP.uproject").read_bytes())
        self.assertFalse((project / "Plugins/WireCombat").exists())
        # A project that has one is cooked as it is. The planted receipt stops the script.
        write(self.engine / "Engine/plant.txt", "x")
        self.addCleanup((self.engine / "Engine/plant.txt").unlink)
        code, said = script("Test-Shipping.ps1", "-EngineRoot", self.engine, "-Project", folder / "Cpp game",
                            "-Destination", self.root / "cook-cpp")
        self.assertNotEqual(code, 0, said)
        self.assertIn("receipt RuntimeDependencies: $(ProjectDir)/Plugins/PawnWire/PawnWire.uplugin", said)
        self.assertIn("-skipbuildeditor", (self.engine / "Engine/cook-arguments.txt").read_text(encoding="utf-8"))
        # A project whose installed files were changed is not cooked at all.
        write(folder / "Cpp game/Plugins/PawnWire/LICENSE", "other")
        code, said = script("Test-Shipping.ps1", "-EngineRoot", self.engine, "-Project", folder / "Cpp game",
                            "-Destination", self.root / "cook-changed")
        self.assertNotEqual(code, 0, said)
        self.assertIn("not as the installer left it", said)
        self.assertFalse((self.root / "cook-changed").exists())


class PartialRunTest(RehearsalFixture):
    def test_a_missing_step_and_a_missing_earlier_wheel_are_open(self):
        folder = self.root / "open"
        code, said = call("run", "--destination", folder, "--wheel", self.wheel, "--engine", self.engine, "cpp-install")
        self.assertEqual(code, 3, said)
        self.assertIn("there is no earlier wheel", said)
        code, said = call("run", "--destination", folder, "cpp-update")
        self.assertEqual(code, 3, said)
        self.assertIn("it needs cpp-install, which is open", said)
        self.assertEqual(call("list", "--destination", folder)[0], 3)

    def test_an_open_editor_and_little_space_stop_a_step(self):
        for name, value, words in (("open_editors", ["77"], "process 77"), ("free", 14, "14.0 GB free")):
            stopped = type("Stopped", (Offline,), {name: value})
            folder = self.root / f"stopped-{name}"
            code, said = call("run", "--destination", folder, "--wheel", self.wheel, "--engine", self.engine,
                              "bp-install", make=stopped)
            self.assertEqual(code, 3, said)
            self.assertIn(words, said)
            self.assertFalse((folder / "BP game").exists())

    def test_an_adapter_without_the_limit_fails_the_shipping_build(self):
        for limited, expected in ((True, 0), (False, 1)):
            examples = self.root / f"limited-{limited}"
            make_adapter(examples, "WireOne")
            make_adapter(examples, "WireTwo", limited)
            build = type("Build", (Offline,), {"examples": examples})
            code, said = call("run", "--destination", self.root / f"shipping-{limited}", "--wheel", self.wheel, "--engine",
                              self.engine, "shipping-adapters", make=build)
            self.assertEqual(code, expected, said)
            self.assertIn("planted fault, WireOne without the limit: the receipt names", said)
            self.assertEqual("WireTwo: its reference to PawnWire has no TargetAllowList" in said, not limited, said)
        receipts = sorted((self.root / "shipping-True/logs").glob("shipping-adapters-*-receipt.target"))
        self.assertEqual(["PawnWire.uplugin" in r.read_text() for r in receipts], [False, True], "both receipts are kept")
        kept = self.root / "shipping-True/Shipping game/Plugins/WireOne/WireOne.uplugin"
        self.assertIn("TargetAllowList", kept.read_text(), "the planted fault is taken back")


# Small saved inputs for each judge: a healthy one that passes beside a planted fault that is found.

def receipt(*paths, plugins=()):
    """The form of a real UnrealBuildTool receipt."""
    return {"Configuration": "Shipping", "BuildPlugins": list(plugins),
            "BuildProducts": [{"Path": "$(ProjectDir)/Binaries/Win64/Game-Win64-Shipping.exe", "Type": "Executable"}],
            "RuntimeDependencies": [{"Path": p, "Type": "UFS"} for p in ("$(ProjectDir)/Game.uproject", *paths)]}


class JudgeTest(unittest.TestCase):
    def test_manual_commands_cannot_modify_a_frozen_rehearsal(self):
        folder = temporary(self)
        rehearsal.save(folder / "state.json", {"freeze": "pinned"})
        with patch.object(subprocess, "Popen") as launch:
            for command in ("editor", "pw"):
                code, said = call(command, "--destination", folder, "cpp", "--", "uninstall")
                self.assertEqual(code, 2)
                self.assertIn("separate verified copy", said)
            launch.assert_not_called()

    def test_project_disables_only_present_stock_tools(self):
        root = temporary(self)
        engine = make_engine(root / "UE", (5, 8, 4))
        write(engine / "Templates/T/T.uproject", '{"Plugins":[{"Name":"AllToolsets","Enabled":true}]}')
        write(engine / "Engine/Plugins/Experimental/ModelContextProtocol.uplugin", "{}")
        runner = rehearsal.Rehearsal(root)
        runner.state = {"engine": str(engine), "projects": {}}
        folder = runner.new_project("cpp", "T")
        project = json.loads((folder / "T.uproject").read_text(encoding="utf-8"))
        self.assertEqual(project["EngineAssociation"], "5.8")
        plugins = project["Plugins"]
        self.assertEqual(plugins, [{"Name": "ModelContextProtocol", "Enabled": False}])

    def test_blueprint_template_omits_only_empty_modules_before_install(self):
        root = temporary(self)
        engine = make_engine(root / "UE", (5, 8, 4))
        runner = rehearsal.Rehearsal(root)
        runner.state = {"engine": str(engine), "projects": {}}
        template = engine / "Templates/TP_BlankBP/TP_BlankBP.uproject"
        for key, modules in (("bp", []), ("prebuilt", [{"Name": "Game"}])):
            write(template, json.dumps({"Modules": modules}))
            folder = runner.new_project(key, "TP_BlankBP")
            original = json.loads(runner.state["projects"][key]["uproject"])
            self.assertEqual(original, rehearsal.load(folder / template.name))
            self.assertEqual(original.get("Modules"), modules or None)
            self.assertEqual(rehearsal.load(template)["Modules"], modules)

    def test_only_observed_collection_directories_are_editor_outputs(self):
        project = temporary(self)
        (project / "Content").mkdir()
        before = checks.snapshot(project)
        old = checks.content_tree(project)
        (project / "Content/Collections").mkdir()
        (project / "Content/Developers/Player/Collections").mkdir(parents=True)
        with patch("getpass.getuser", return_value="Player"):
            observed = checks.collection_dirs(old, checks.content_tree(project))
        now = checks.snapshot(project)
        self.assertEqual(len(observed), 4)
        self.assertEqual(len(checks.user_files(before, now, True, {})), 4)
        self.assertEqual(checks.user_files(before, now, True, {}, editor_dirs=observed), [])
        self.assertEqual(checks.uninstalled(before, now, editor_dirs=observed), ([], sorted(observed)))
        for name, value in [("Content/Collections", "file"), ("Content/Collections/note", "file"),
                            ("Content/Developers/Other", None)]:
            changed = {**now, name: value}
            with patch("getpass.getuser", return_value="Player"), self.assertRaises(ValueError):
                checks.collection_dirs(old, changed)
            self.assertTrue(checks.user_files(before, changed, True, {}, editor_dirs=observed))
            self.assertTrue(checks.uninstalled(before, changed, editor_dirs=observed)[0])
        with patch.object(installer, "linked", side_effect=lambda p: p.name == "Developers"):
            with self.assertRaisesRegex(ValueError, "linked content"):
                checks.content_tree(project)

    def names(self):
        folder = temporary(self) / "Plugins"
        make_adapter(folder / "..", "unused")
        write(folder / "WireTwo/WireTwo.uplugin", json.dumps({"Plugins": [{"Name": "PawnWire", "Enabled": True}],
                                                              "Modules": [{"Name": "WireTwoModule"}]}))
        write(folder / "Game/Game.uplugin", json.dumps({"Modules": [{"Name": "Game"}]}))
        return checks.forbidden(folder.parent)

    def test_a_receipt(self):
        names = self.names()
        healthy = receipt("$(ProjectDir)/Plugins/Game/Game.uplugin", plugins=["Game"])
        self.assertEqual(checks.shipping(healthy, names), [])
        for path in ("$(ProjectDir)/Plugins/PawnWire/PawnWire.uplugin", "$(ProjectDir)/Plugins/WireTwo/WireTwo.uplugin"):
            self.assertEqual(checks.shipping(receipt(path), names), [f"receipt RuntimeDependencies: {path}"])
        self.assertEqual(checks.shipping(receipt(plugins=["WireTwo"]), names), [])     # only a name, nothing of it is built
        self.assertEqual(checks.shipping(receipt(plugins=["WireTwo", "PawnWire"]), names), ["receipt BuildPlugins: PawnWire"])
        self.assertTrue(checks.shipping({**healthy, "Configuration": "Development"}, names))

    def test_staged_files_and_manifests(self):
        names, manifests = self.names(), {"Manifest_UFSFiles_Win64.txt": "Game/Content/A.uasset\t1\n",
                                          "Manifest_NonUFSFiles_Win64.txt": "Game.exe\t1\n"}
        self.assertEqual(checks.shipping(receipt(), names, ["Game.exe"], manifests), [])
        self.assertIn("staged: Plugins/pawnwire/x", checks.shipping(receipt(), names, ["Plugins/pawnwire/x"], manifests))
        self.assertTrue(checks.shipping(receipt(), names, ["a"], {**manifests, "Manifest_UFSFiles_Win64.txt": "WireTwoModule\n"}))
        self.assertIn("there is no Manifest_NonUFSFiles manifest",
                      checks.shipping(receipt(), names, ["a"], {"Manifest_UFSFiles_Win64.txt": ""}))
        self.assertTrue(checks.shipping(receipt(), names, [], manifests))

    def test_the_users_files_after_an_uninstall(self):
        before = {"Game.uproject": "1", "Config": None, "Config/A.ini": "2"}
        built = {**before, "Intermediate": None, "Intermediate/x.bin": "3", "PawnWireKept": None, "PawnWireKept/SKILL.md": "4"}
        self.assertEqual(checks.uninstalled(before, built, ["PawnWireKept"]), ([], ["Intermediate", "Intermediate/x.bin"]))
        for now, found in (({**built, "Config/A.ini": "9"}, "the user's file is changed: Config/A.ini"),
                           ({k: v for k, v in built.items() if k != "Config/A.ini"}, "the user's file is gone: Config/A.ini"),
                           ({**built, "Plugins/PawnWire/x": "5"}, "left in the project: Plugins/PawnWire/x")):
            self.assertEqual(checks.uninstalled(before, now, ["PawnWireKept"])[0], [found])

    def test_the_users_files_while_installed(self):
        before = {"Game.uproject": "1", "Config": None, "Config/A.ini": "2"}
        record = ["Plugins/PawnWire/a"]
        now = {**before, "Game.uproject": "9", "Plugins": None, "Plugins/PawnWire": None, "Plugins/PawnWire/a": "3",
               installer.MANIFEST: "4", "Binaries": None}
        self.assertEqual(checks.user_files(before, now, True, record), [])
        self.assertEqual(checks.user_files(before, {**now, "Config/A.ini": "9"}, True, record),
                         ["the user's file changed: Config/A.ini"])
        self.assertEqual(checks.user_files(before, {**now, "Config/B.ini": "9"}, True, record),
                         ["written but not in the install record: Config/B.ini"])

    def test_the_project_entry(self):
        was = json.dumps({"FileVersion": 3, "Plugins": [{"Name": "Other", "Enabled": True}]})
        now = lambda entry: json.dumps({"FileVersion": 3, "Plugins": [{"Name": "Other", "Enabled": True}, entry]})
        self.assertEqual(checks.project_entry(was, now(installer.ENTRY), True), [])
        self.assertTrue(checks.project_entry(was, now({"Name": "PawnWire", "Enabled": True}), True))
        self.assertTrue(checks.project_entry(was, was, True))
        self.assertTrue(checks.project_entry(was, now(installer.ENTRY), False))

    def test_saved_clips(self):
        before = {"Clips": None, "Clips/a/1.json": "1", "Clips/a/shared.json": "2"}
        self.assertEqual(checks.clips(before, {**before, "Clips/b/1.json": "3"}), [])
        self.assertEqual(checks.clips(before, {"Clips": None, "Clips/a/1.json": "1"}), ["lost in the clip store: Clips/a/shared.json"])
        self.assertEqual(checks.clips(before, {**before, "Clips/a/1.json": "9"}), ["changed in the clip store: Clips/a/1.json"])

    def test_the_editors_log(self):
        ready = "Engine is initialized\n"
        line = ready + "PawnWire: installed=Bridge mode=Bridge recorder=0 bridge=1 history=0 keys=0\n"
        self.assertEqual(checks.log(line, "Bridge", None), [])
        self.assertEqual(checks.log(ready, "removed", None), [])
        self.assertEqual(checks.log(ready + "PawnWire: incompatible mode Both for Bridge, features disabled", "disabled",
                                    "Bridge"), [])
        for text, expected in ((line, "Both"), (line + "PawnWire: local session ready", "Bridge"), (ready, "disabled"),
                               (line, "removed"), (line.replace(ready, ""), "Bridge"),
                               (line + "LogPluginManager: Mounting Engine plugin ModelContextProtocol", "Bridge")):
            self.assertTrue(checks.log(text, expected, "Bridge"), (text, expected))


class CompareTest(unittest.TestCase):
    def wheel(self, name, version, text="print(1)\n", extra=()):
        path = self.root / name
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("pawnwire/cli/pw.py", text)
            archive.writestr("pawnwire/PawnWire/PawnWire.uplugin", f'{{"VersionName": "{version}"}}\n')
            archive.writestr(f"pawnwire-{version.replace('-rc.', 'rc')}.dist-info/METADATA", f"Version: {version.replace('-rc.', 'rc')}\n")
            archive.writestr(f"pawnwire-{version.replace('-rc.', 'rc')}.dist-info/RECORD", version + text)
            for entry in extra:
                archive.writestr(entry, "x")
        return path

    def setUp(self):
        self.root = temporary(self)
        self.old = self.wheel("old.whl", "1.0.0-rc.1")

    def run_it(self, new, *expect):
        out = io.StringIO()
        out.reconfigure = lambda **_: None
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = compare_releases.main([str(self.old), str(new), *(a for e in expect for a in ("--expect", e))])
        return code, out.getvalue()

    EXPECT = ("1.0.0-rc.1=1.0.0", "1.0.0rc1=1.0.0")

    def test_only_the_version_changed(self):
        new = self.wheel("new.whl", "1.0.0")
        code, said = self.run_it(new, *self.EXPECT)
        self.assertEqual(code, 0, said)
        self.assertIn("0 missing, 0 added, 0 different", said)
        self.assertEqual(self.run_it(new)[0], 1, "without --expect the version is a difference")
        self.assertEqual(self.run_it(self.old)[0], 0)

    def test_one_changed_byte_and_a_missing_or_added_file(self):
        code, said = self.run_it(self.wheel("byte.whl", "1.0.0", "print(2)\n"), *self.EXPECT)
        self.assertEqual(code, 1, said)
        self.assertIn("different: pawnwire/cli/pw.py", said)
        self.assertIn("-print(1)", said)
        self.assertIn("+print(2)", said)
        code, said = self.run_it(self.wheel("more.whl", "1.0.0-rc.1", extra=["pawnwire/extra.py"]))
        self.assertEqual((code, "added: pawnwire/extra.py" in said), (1, True), said)

    def test_two_trees(self):
        for side, files in (("a", {"x.txt": "1\n2\n", "gone": "g", "p.png": "\0a"}), ("b", {"x.txt": "1\n3\n", "p.png": "\0b"})):
            for name, text in {**files, ".git/HEAD": side}.items():
                write(self.root / side / name, text)
        self.old = self.root / "a"
        code, said = self.run_it(self.root / "b")
        self.assertEqual(code, 1)
        for line in ("missing: gone", "different: x.txt", "-2", "+3", "binary file"):
            self.assertIn(line, said)
        self.assertNotIn(".git", said)
        self.assertEqual(self.run_it(self.root / "nothing")[0], 2)


if __name__ == "__main__":
    unittest.main()
