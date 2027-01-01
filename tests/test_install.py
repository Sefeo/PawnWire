# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""The installer's parts without Unreal: the .uproject edit, the engine and compiler choice, the guides, pw.cmd.

Whole installs are in test_install_runs, the wheel in test_install_wheel.
"""
import base64
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cli import installer, scenarios

ROOT = Path(__file__).resolve().parents[1]
WINDOWS = os.name == "nt"
# Git for Windows' own folder holds both. `git` can be in its cmd, bin or ucrt64/bin, by the shell that runs the tests.
BASH = next((str(root / "bin/bash.exe") for root in Path(shutil.which("git") or ".").parents
             if (root / "bin/bash.exe").is_file() and (root / "usr/bin/sh.exe").is_file()), None)
ENTRY = {"Name": "PawnWire", "Enabled": True, "Optional": True, "SupportedTargetPlatforms": ["Win64"], "TargetAllowList": ["Editor"]}
SHELLS = (False, True) if BASH else (False,)      # pw.cmd, and the script for Git Bash
UPROJECT = '{\r\n\t"FileVersion": 3,\r\n\t"EngineAssociation": "%s",\r\n\t"Plugins": [\r\n\t\t{\r\n\t\t\t"Name": "Other",\r\n\t\t\t"Enabled": true\r\n\t\t}\r\n\t]\r\n}\r\n'
# Epic's own script also turns on delayed expansion and hands its arguments on with nested calls.
BUILD_BAT = """@echo off\r
setlocal enabledelayedexpansion\r
call :One %%*\r
exit /b %%errorlevel%%\r
:One\r
call :Two %%*\r
exit /b %%errorlevel%%\r
:Two\r
"%s" "%%~dp0..\\..\\fake.py" %%*\r
exit /b %%errorlevel%%\r
"""
FAKE_BUILD = '''import json, os, sys, time
from pathlib import Path
sys.stdout.reconfigure(encoding="utf-8")  # Emit compiler diagnostics even on Windows runners using cp1252.
project = Path(next(a for a in sys.argv if a.startswith("-Project="))[9:])
plugin = project.parent / "Plugins/PawnWire"
if (project.parent / "toolchain.txt").exists():
    print("Using Visual Studio 2026 14.51.36246 toolchain (path) and Windows 10.0.26100 SDK (path).")
if (project.parent / "other build.txt").exists():
    print("Build.bat is already running, waiting for existing script to terminate...")
print("[1/2] Compile [x64] WireRecorder.cpp", flush=True)
(plugin / "Intermediate").mkdir(exist_ok=True)      # a build in place finds the last build's folders
(plugin / "Intermediate/half.obj").write_text("x")
stamp = (project.parent / "stamp.txt").read_text() if (project.parent / "stamp.txt").exists() else "x"
outputs = ["Intermediate/Build/Win64/Shared.pch", "Intermediate/Source/One.Target.cs", "Binaries/Win64/OneEditor.target",
           f"Binaries/Win64/UnrealEditor-{project.stem}.dll"]
for other in (project.parent / "Plugins").glob("*/*.uplugin"):     # the editor target builds every plugin of the project
    if other.parent != plugin:
        outputs += [f"Plugins/{other.parent.name}/{n}" for n in (f"Binaries/Win64/UnrealEditor-{other.stem}.dll", "Intermediate/Build/Other.obj")]
for name in outputs:
    (project.parent / name).parent.mkdir(parents=True, exist_ok=True)
    # The editor receipt as far as the live commands read it: without it they say the plugin is not built.
    receipt = {"TargetType": "Editor", "Configuration": "Development", "BuildPlugins": ["PawnWire"], "Stamp": stamp}
    (project.parent / name).write_text(json.dumps(receipt) if name.endswith(".target") else stamp)
if (project.parent / "slow.txt").exists():
    (project.parent / "building.txt").write_text("x")
    time.sleep(60)
if (project.parent / "break.txt").exists():
    print(f"{project.parent}\\\\{(project.parent / 'break.txt').read_text()}(12): error C2143: syntax error: missing ';'")
    sys.exit(6)
names = [p.name for p in (plugin / "Source").iterdir()]
(plugin / "Binaries/Win64").mkdir(parents=True, exist_ok=True)
for name in names:
    (plugin / f"Binaries/Win64/UnrealEditor-{name}.dll").write_text("x")
(plugin / "Binaries/Win64/UnrealEditor.modules").write_text(json.dumps({"BuildId": "1", "Modules": {n: f"UnrealEditor-{n}.dll" for n in names}}))
'''


def temporary(test):
    temp = tempfile.TemporaryDirectory(prefix="pw install проба ", ignore_cleanup_errors=True)
    add = test.addClassCleanup if isinstance(test, type) else test.addCleanup
    add(temp.cleanup)
    return Path(temp.name)


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
    return path


def make_project(folder, association="", name="Игра One"):
    write(folder / "Config/DefaultEngine.ini", "[x]\n")
    return write(folder / f"{name}.uproject", UPROJECT % association)


def make_engine(folder, version=(5, 9, 0)):
    write(folder / "Engine/Build/Build.version", json.dumps(dict(zip(("MajorVersion", "MinorVersion", "PatchVersion"), version))))
    write(folder / "Engine/fake.py", FAKE_BUILD)
    write(folder / "Engine/Build/BatchFiles/Build.bat", BUILD_BAT % sys.executable)
    return folder


def snapshot(folder):
    """Every file with its hash, and every folder."""
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None
            for p in folder.rglob("*")}


class DescriptorTest(unittest.TestCase):
    def edit(self, text):
        change = installer.plugin_entry(text)
        after = installer.replace(text, change)
        self.assertEqual(after[:change["at"]] + change["removed"] + after[change["at"] + len(change["added"]):], text, "can be undone")
        before, now = json.loads(text), json.loads(after)
        self.assertEqual(now["Plugins"][-1], ENTRY)
        self.assertEqual({k: v for k, v in now.items() if k != "Plugins"}, {k: v for k, v in before.items() if k != "Plugins"})
        self.assertIsNone(installer.plugin_entry(after), "a second run has nothing to add")
        return after

    def test_a_usual_file_keeps_its_style(self):
        text = UPROJECT % "5.9"
        after = self.edit(text)
        added = '\t\t},\r\n\t\t{\r\n\t\t\t"Name": "PawnWire",\r\n\t\t\t"Enabled": true,\r\n\t\t\t"Optional": true,\r\n\t\t\t"SupportedTargetPlatforms": [\r\n\t\t\t\t"Win64"\r\n\t\t\t],\r\n\t\t\t"TargetAllowList": [\r\n\t\t\t\t"Editor"\r\n\t\t\t]\r\n\t\t}\r\n\t]\r\n}\r\n'
        self.assertEqual(after, text.replace("\t\t}\r\n\t]\r\n}\r\n", added))

    def test_the_entry_repeats_the_plugins_own_platforms(self):
        plugin = json.loads((ROOT / "PawnWire/PawnWire.uplugin").read_text(encoding="utf-8"))
        self.assertEqual(ENTRY["SupportedTargetPlatforms"], plugin["SupportedTargetPlatforms"])
        self.assertNotIn("MarketplaceURL", plugin)

    def test_other_shapes(self):
        for text in ('{\n  "FileVersion": 3,\n  "Plugins": []\n}', '{\n  "FileVersion": 3,\n  "Plugins": [\n  ]\n}',
                     '{\n    "FileVersion": 3\n}\n', '{"FileVersion":3,"Plugins":[{"Name":"A","Enabled":true}]}',
                     '{"FileVersion":3}', "{}", '{\n\t"Plugins": [ {"Name": "A, ]}"} ],\n\t"Category": "Гра"\n}'):
            with self.subTest(text=text):
                self.edit(text)
        self.assertIn('\n  "Plugins": [\n    {\n      "Name"', self.edit('{\n  "FileVersion": 3\n}'))

    def test_an_existing_entry_is_changed_alone(self):
        text = '{\n\t"Plugins": [\n\t\t{\n\t\t\t"Name": "PawnWire",\n\t\t\t"Enabled": false,\n\t\t\t"Keep": 1\n\t\t},\n\t\t{ "Name":  "Z" }\n\t]\n}'
        change = installer.plugin_entry(text)
        after = installer.replace(text, change)
        self.assertEqual(json.loads(after)["Plugins"][0], {**ENTRY, "Keep": 1})
        self.assertTrue(after.endswith('\t\t},\n\t\t{ "Name":  "Z" }\n\t]\n}'))
        self.assertIn('"Enabled": false', change["removed"])

    def test_the_entry_comes_out_again_after_the_file_was_edited(self):
        for text in (UPROJECT % "5.9", '{"FileVersion":3}', '{"Plugins":[{"Name":"PawnWire","Enabled":false}],"Z":1}'):
            change = installer.plugin_entry(text)
            after = installer.replace(text, change)
            self.assertEqual(installer.put_back(after, change), text)
            wanted = {"Plugins": [], **json.loads(text)}
            for edited in (" \n" + after, json.dumps(json.loads(after), indent=3)):
                self.assertEqual({"Plugins": [], **json.loads(installer.put_back(edited, change))}, wanted)
            more = json.loads(after)
            more["Plugins"].append({"Name": "New"})
            self.assertEqual(json.loads(installer.put_back(json.dumps(more), change))["Plugins"], wanted["Plugins"] + [{"Name": "New"}])
            self.assertEqual(installer.put_back(text.replace("PawnWire", "Q"), change), text.replace("PawnWire", "Q"))

    def test_only_the_change_itself_is_undone(self):
        before = UPROJECT % "5.9"
        after = installer.replace(before, installer.plugin_entry(before))
        undone = lambda now: installer.undone(now, before, after)
        self.assertEqual((undone(after), undone(before)), (before, before))
        more = after.replace('"Name": "Other"', '"Name": "Others"')
        self.assertEqual(undone(more), before.replace('"Name": "Other"', '"Name": "Others"'))
        self.assertIsNone(undone(after.replace('"Optional": true', '"Optional": false')))
        self.assertIsNone(undone("{"))
        # The other way round: a change to `reader` took the entry out.
        self.assertEqual(json.loads(installer.undone(more.replace("s", "S"), after, before) or "{}"), {})
        self.assertEqual(json.loads(installer.undone(before.replace("Other", "Others"), after, before))["Plugins"][-1], ENTRY)

    def test_the_project_file_is_compared_once_more_before_it_is_replaced(self):
        project, real = write(temporary(self) / "a.uproject", "one"), Path.write_bytes

        def save(times):
            left = [times]

            def write_bytes(path, data):
                real(path, data)
                if left[0] and path.name.endswith(installer.PART):
                    left[0] -= 1
                    real(project, project.read_bytes() + b" theirs")
            return patch.object(Path, "write_bytes", write_bytes)
        with save(1):
            installer.edit_project(project, lambda text: text + " ours")
        self.assertEqual(project.read_bytes(), b"one theirs ours")
        with save(9), self.assertRaisesRegex(OSError, "changed by another program"):
            installer.edit_project(project, lambda text: text + " ours")
        self.assertEqual([p.name for p in project.parent.iterdir()], ["a.uproject"])

    def test_every_encoding_survives(self):
        folder = temporary(self)
        for name, data in (("plain", "{}".encode()), ("mark", b"\xef\xbb\xbf{}"), ("wide", "\ufeff{\"Category\": \"Гра\"}".encode("utf-16-le"))):
            path = write(folder / name, data)
            text, encode = installer.read_text(path)
            self.assertEqual(text[0], "{")
            self.assertEqual(encode(text), data)

    def test_a_broken_file_is_not_touched(self):
        for text in ("", "{", '{"Plugins": {}}', '{"Plugins": [}'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                installer.plugin_entry(text)


@unittest.skipUnless(WINDOWS, "needs Windows")
class EngineTest(unittest.TestCase):
    def reason(self, reason, function, *args):
        with self.assertRaises(installer.Refusal) as caught:
            function(*args)
        self.assertEqual(caught.exception.reason, reason, caught.exception.message)
        return caught.exception.message

    def test_which_engine(self):
        root = temporary(self)
        good, patched, old = make_engine(root / "UE 5.9"), make_engine(root / "patched", (5, 9, 3)), make_engine(root / "old", (5, 6, 1))
        project = root / "Games/A/A.uproject"
        inside = good / "Games/B/B.uproject"
        with patch.object(installer, "registered_engine", lambda name: (good, "registry") if name in ("5.9", "{ID}") else (None, None)):
            for association, given, path, version in (("5.9", None, good, "5.9.0"), ("{ID}", None, good, "5.9.0"),
                    ("", str(patched), patched, "5.9.3"), ("", str(good / "Engine"), good, "5.9.0")):
                found = installer.find_engine(project, association, given)
                self.assertEqual((found["path"], found["version"], found["tested"]), (str(path), version, "5.9.0"))
            self.assertEqual(installer.find_engine(inside, "")["path"], str(good))
            self.assertIn("--engine", self.reason("no_engine", installer.find_engine, project, ""))
            self.reason("no_engine", installer.find_engine, project, "{GONE}")
            self.reason("no_engine", installer.find_engine, project, "", str(root / "Games"))
            self.assertIn("5.6.1", self.reason("engine_version", installer.find_engine, project, "", str(old)))
            self.reason("engine_version", installer.find_engine, project, "5.6")
            self.reason("engine_version", installer.find_engine, project, "5.8", str(good))

    def test_matching_minor_and_project_identity(self):
        root = temporary(self)
        project = root / "Games/A.uproject"
        older = make_engine(root / "labelled 5.9", (5, 8, 3))
        newer = make_engine(root / "labelled 5.8")
        find = installer.find_engine
        with patch.object(installer, "registered_engine", return_value=(older, "registry")):
            self.assertEqual(find(project, "5.8")["tested"], "5.8.4")
            self.assertEqual(find(project, "{id}", older / "Engine")["version"], "5.8.3")
            self.reason("engine_version", find, project, "{id}", newer)
            self.reason("engine_version", find, project, "5.9")
            self.reason("engine_version", find, older / "Game/Game.uproject", "", newer)
        with patch.object(installer, "registered_engine", return_value=(None, None)):
            self.assertIn("could not verify", find(project, "{id}", older)["found"])
            self.assertEqual(find(project, "5.9", newer)["tested"], "5.9.0")
            for hint, wrong in (("5.8", newer), ("5.9", older)):
                message = self.reason("engine_version", find, project, hint, wrong)
                self.assertIn(hint, message)
                self.assertIn(find(project, "", wrong)["version"], message)
            for hint in ("5.6", "5.10", "6.0"):
                self.reason("engine_version", find, project, hint, newer)

    def test_every_registered_and_explicit_minor_pair(self):
        root = temporary(self)
        project = root / "Game/Play.uproject"
        expected = {"5.7": "5.7.4", "5.8": "5.8.4", "5.9": "5.9.0"}
        # The labels disagree with the builds on purpose.
        engines = {f"5.{minor}": make_engine(root / f"UE_5.{label}", (5, minor, 2))
                   for minor, label in ((7, 9), (8, 7), (9, 8))}
        for hint, tested in expected.items():
            for actual, path in engines.items():
                with self.subTest(hint=hint, actual=actual), \
                        patch.object(installer, "registered_engine", return_value=(path, "registry")):
                    for explicit in (None, path):
                        if hint == actual:
                            result = installer.find_engine(project, hint, explicit)
                            self.assertEqual((result["path"], result["tested"], result["version"]),
                                             (str(path), tested, actual + ".2"))
                        else:
                            message = self.reason("engine_version", installer.find_engine, project, hint, explicit)
                            self.assertIn(hint, message)
                            self.assertIn(actual + ".2", message)

    def test_invalid_launcher_entries_do_not_hide_custom_registration(self):
        root = temporary(self)
        path = root / "Epic/UnrealEngineLauncher/LauncherInstalled.dat"
        for rows in (None, [None, {"AppName": "UE_custom", "InstallLocation": None}]):
            write(path, json.dumps({"InstallationList": rows}))
            with patch.dict(installer.os.environ, {"ProgramData": str(root)}), \
                    patch.object(installer, "registry", side_effect=[None, str(root)]):
                self.assertEqual(installer.registered_engine("custom"), (root, "registered build"))

    def test_module_names_alone_do_not_prove_the_expected_dlls_exist(self):
        root = temporary(self)
        binaries = root / installer.PLUGIN / "Binaries/Win64"
        modules = {m: f"UnrealEditor-{m}.dll" for m in installer.MODULES["bridge"]}
        receipt = binaries / "UnrealEditor.modules"
        write(receipt, json.dumps({"Modules": modules}))
        write(binaries / modules["PawnWire"], "core")
        with self.assertRaisesRegex(installer.BuildFailed, "PawnWireBridge"):
            installer.check_build(root, "bridge")
        write(binaries / modules["PawnWireBridge"], "bridge")
        installer.check_build(root, "bridge")
        write(binaries / modules["PawnWireBridge"], "")
        with self.assertRaisesRegex(installer.BuildFailed, "PawnWireBridge"):
            installer.check_build(root, "bridge")
        write(binaries / modules["PawnWireBridge"], "bridge")
        modules["PawnWireBridge"] = modules["PawnWire"]
        write(receipt, json.dumps({"Modules": modules}))
        with self.assertRaisesRegex(installer.BuildFailed, "PawnWireBridge"):
            installer.check_build(root, "bridge")

    def test_invalid_build_metadata(self):
        root = temporary(self)
        engine = make_engine(root / "UE")
        for value in (None, True, 9.1, -1, "9"):
            write(engine / "Engine/Build/Build.version", json.dumps(
                dict(MajorVersion=5, MinorVersion=value, PatchVersion=0)))
            self.reason("no_engine", installer.find_engine, root / "A.uproject", "", engine)

    @patch.object(installer, "sdk_versions", return_value=[(10, 0, 26100)])
    @patch.object(installer, "compiler_versions")
    def test_older_sdk_cannot_admit_1451(self, versions, sdk):
        engine = make_engine(temporary(self) / "UE")
        write(engine / "Engine/Config/Windows/Windows_SDK.json", json.dumps({
            "MinVersion": "10.0.22621.0", "MaxVersion": "10.9.99999.0", "MinimumVisualCppVersion": "14.38.33130",
            "BannedVisualCppVersions": [], "PreferredVisualCppVersions": ["14.44.35214-14.44.99999"]}))
        versions.return_value = [(14, 51, 36246)]
        found = installer.find_compiler(engine)
        self.assertFalse(found["ok"])
        self.assertIn("PawnWire", found["msvc_exclusions"]["14.51.36246"])
        self.assertIn("PawnWire", self.reason("no_compiler", installer.check_compiler, found))
        versions.return_value.append((14, 50, 35732))
        self.assertEqual(installer.find_compiler(engine)["msvc"], ["14.50.35732"])
        with patch.dict(os.environ, UE_SDKS_ROOT=""):
            self.assertEqual(installer.compiler_pin(installer.find_compiler(engine)), "14.50.35732")
            versions.return_value.extend([(14, 44, 35217), (14, 44, 35214)])
            self.assertEqual(installer.compiler_pin(installer.find_compiler(engine)), "14.44.35217")

    def test_the_compiler_is_judged_by_the_engines_own_limits(self):
        engine = make_engine(temporary(self) / "engine")
        write(engine / "Engine/Config/Windows/Windows_SDK.json", json.dumps({
            "MinVersion": "10.0.22621.0", "MaxVersion": "10.9.99999.0", "MinimumVisualCppVersion": "14.38.33130",
            "BannedVisualCppVersions": ["14.50.0-14.50.35722"], "PreferredVisualCppVersions": ["14.50.35717-14.50.99999"]}))
        new, banned, old, kit = (14, 50, 35732), (14, 50, 35717), (14, 30, 1), (10, 0, 26100)
        for msvc, sdk, ok in (([banned, new], [kit], True), ([banned], [kit], False), ([old], [kit], False),
                              ([], [kit], False), ([new], [(10, 0, 19041)], False), ([new], [], False)):
            with self.subTest(msvc=msvc, sdk=sdk), patch.object(installer, "compiler_versions", lambda: msvc), \
                    patch.object(installer, "sdk_versions", lambda: sdk):
                found = installer.find_compiler(engine)
                self.assertEqual(found["ok"], ok)
                if banned in msvc:
                    self.assertEqual(found["msvc_exclusions"]["14.50.35717"], "excluded by Unreal")
                if old in msvc:
                    self.assertIn("minimum", found["msvc_exclusions"]["14.30.1"])
                if not ok:
                    self.reason("no_compiler", installer.check_compiler, found)

    def test_logged_toolchain_uses_version_not_directory_or_display_preference(self):
        root = temporary(self)
        engine = make_engine(root / "UE")
        write(engine / "Engine/Config/Windows/Windows_SDK.json", json.dumps({
            "MinVersion": "10.0.22621.0", "MaxVersion": "10.9.99999.0", "MinimumVisualCppVersion": "14.38.33130",
            "BannedVisualCppVersions": ["14.50.0-14.50.35722"], "PreferredVisualCppVersions": []}))
        project = root / "Example.uproject"
        compiler = {"msvc": ["14.50.35732", "14.44.35214"], "msvc_rejected": ["14.51.36246"]}
        with patch.dict(os.environ, UE_SDKS_ROOT=""):
            command = installer.build_command(engine, project, compiler)
            self.assertIn("-CompilerVersion=14.50.35732", command)
            for copied in (False, True):
                planned = installer.planned_command({"path": engine}, project, copied, compiler)
                self.assertEqual(planned[-1], command[-1])
        with patch.dict(os.environ, UE_SDKS_ROOT="studio"):
            self.assertEqual(installer.build_command(engine, project, compiler), installer.build_command(engine, project))
        for version in ("14.50.35732", "14.50.35717", "14.44.35214", None):
            line = f"Using Visual Studio {version} toolchain (MSVC/14.50.35717) and Windows 10.0.26100.0 SDK (path)."
            write(engine / "Engine/fake.py", f"print({line!r})" if version else "print('Up to date')")
            said = []
            if version in ("14.50.35717", "14.44.35214"):
                with self.assertRaisesRegex(installer.BuildFailed, version):
                    installer.build(command, root / "log", said.append)
            else:
                selected = installer.build(command, root / "log", said.append)
                self.assertEqual(selected, [version] if version else [])
                self.assertEqual(any("unverified" in line for line in said), version is None)

    def test_the_editor_that_has_this_project_open(self):
        project = Path(r"C:\My Games\Гра\One.uproject")
        for line, mine in ((r'"E:\UE\UnrealEditor.exe" "C:\My Games\Гра\One.uproject"', True),
                           (r'UnrealEditor.exe "c:/my games/Гра/ONE.uproject" -game', True),
                           ("UnrealEditor.exe One.uproject", True), (None, True), ("UnrealEditor.exe", False),
                           (r'UnrealEditor.exe C:\Other\One.uproject', False)):
            with self.subTest(line=line), patch.object(installer, "running", lambda name: [(7, 1, line)]):
                if mine:
                    self.reason("editor_open", installer.check_editor, project)
                else:
                    installer.check_editor(project)

    def test_whose_code_failed(self):
        project = r"C:\My Games\Гра\One.uproject"
        mine, theirs = (rf"C:\My Games\Гра\{p}(3): error C2065: 'x'" for p in (r"Plugins\PawnWire\Source\A.cpp", r"Source\One\B.cpp"))
        for lines, reason in (([mine], "build_failed"), ([theirs], "project_build_failed"), ([mine, theirs], "build_failed"),
                              ([], "build_failed"), (["ERROR: Unable to find plugin 'X'"], "build_failed")):
            with self.subTest(lines=lines):
                error = installer.build_error(lines, 6, project)
                self.assertEqual(error.reason, reason)
                self.assertTrue(all(line in str(error) for line in lines) and str(error))

    def test_a_folder_the_compiler_cannot_open(self):
        """Only this error, on a path with such letters. The first line is what MSVC printed for a real Cyrillic folder."""
        pch = "c1xx: fatal error C1083: Cannot open compiler intermediate file: '%s/Intermediate/Build/SharedPCH.h.pch': No such file or directory"
        garbled = "E:/PWInstall/" + "".join(chr(0xff00 + b) if b > 127 else chr(b) for b in "Мої Ігри".encode()) + "/Cpp"
        cyrillic, header = r"E:\PWInstall\Мої Ігри\Cpp\One.uproject", r"%s\Source\One.cpp(3): fatal error C1083: Cannot open include file: 'No.h': No such file"
        for line, project, reason in ((pch % garbled, cyrillic, "path_not_ascii"),
                                      (pch % "E:/PWInstall/My Games/Cpp", r"E:\PWInstall\My Games\Cpp\One.uproject", "build_failed"),
                                      (pch % "C:/Program Files/Other", cyrillic, "build_failed"),
                                      (header % r"E:\PWInstall\Мої Ігри\Cpp", cyrillic, "project_build_failed"),
                                      (r"E:\PWInstall\Мої Ігри\Cpp\Source\One.cpp(3): error C2065: 'x'", cyrillic, "project_build_failed"),
                                      ("LINK : fatal error LNK1104: cannot open file 'x.lib'", cyrillic, "build_failed")):
            with self.subTest(line=line):
                error = installer.build_error([line], 6, project)
                self.assertEqual(error.reason, reason)
                self.assertEqual("could not build in this folder: " + r"E:\PWInstall\Мої Ігри\Cpp" in str(error), reason == "path_not_ascii")

    def test_a_silent_wait_is_explained_once(self):
        root = temporary(self)
        script = write(root / "wait.py", "import time; print('Running UnrealBuildTool', flush=True); time.sleep(1.5); print('[1/1] Link', flush=True)")
        for others, waits in (([(99, 1, "x")], 1), ([], 0)):
            said = []
            with patch.object(installer, "SILENCE_S", .3), patch.object(installer, "running_builds", lambda: others):
                installer.build([sys.executable, str(script), "-Project=x"], root / "log", said.append)
            self.assertEqual(len([line for line in said if "Waiting" in line and "99" in line]), waits, said)
            self.assertIn("  [1/1] Link", said)

    def test_a_path_reaches_the_build_as_it_is(self):
        """In a project folder named R&D, cmd.exe took `D` as a command."""
        root, engine = temporary(self), make_engine(temporary(self) / "R&D")
        write(engine / "Engine/fake.py", "import sys; open('args.txt', 'w', encoding='utf-8').write('|'.join(sys.argv[1:]))")
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(root)
        for name in ("R&D", "a&md,PWNED&b", "a[b](c)'d`$(e)", "a;b=c~#@{}+", "Гра & Ko"):
            with self.subTest(name=name):
                command = installer.build_command(engine, rf"C:\{name}\One.uproject")
                installer.build(command, "log", lambda line: None)
                self.assertEqual((root / "args.txt").read_text(encoding="utf-8"), "|".join(command[1:]))
                self.assertEqual(sorted(os.listdir(root)), ["args.txt", "log"])

    def test_the_launcher_is_checked_in_any_folder(self):
        for code, name in enumerate(("R&D 100%OS%", "R&D^!")):
            folder = temporary(self) / name
            write(folder / "pw.cmd", f"@exit /b {code}\r\n")
            with patch.object(installer, "ROOT", folder):
                self.reason("python_missing", installer.check_python) if code else installer.check_python()

    def test_where_the_guides_go(self):
        for files, folders in (((), []), ((".claude/x",), [".claude/skills"]), (("CLAUDE.md",), [".claude/skills"]),
                               (("AGENTS.md",), [".agents/skills"]), ((".codex/x",), [".agents/skills"]),
                               ((".github/copilot-instructions.md",), [".agents/skills"]), ((".github/workflows/x.yml",), []),
                               (("CLAUDE.md", ".github/copilot-instructions.md"), [".claude/skills"]),
                               (("CLAUDE.md", "AGENTS.md"), [".claude/skills", ".agents/skills"]), ((".cursor/x",), [])):
            with self.subTest(files=files):
                folder = temporary(self)
                for name in files:
                    write(folder / name, "x")
                self.assertEqual(installer.skill_folders(folder, "auto", "both")[0], folders)
        self.assertEqual(installer.skill_folders(folder, "none", "both")[0], [])
        self.assertEqual(installer.skill_folders(folder, "AI\\skills", "both")[0], ["AI/skills"])
        for outside in ("..", ".", "C:\\"):
            self.reason("skills_path", installer.skill_folders, folder, outside, "both")


class SkillTest(unittest.TestCase):
    """The copied guides: their links, their one command, and the first command as a reader would run it."""

    @classmethod
    def setUpClass(cls):
        cls.project = temporary(cls) / "Гра One"
        for name in installer.SKILLS:
            for path in installer.own_files(ROOT / "skills" / name):
                write(cls.project / ".claude/skills" / path.relative_to(ROOT / "skills"), installer.installed_skill(path.read_bytes()))
        cls.guides = sorted((cls.project / ".claude/skills").rglob("*.md"))

    def test_every_link_leads_to_a_file_and_heading_in_the_copy(self):
        slug = lambda line: re.sub(r"[^\w\- ]", "", line.strip("# \n").lower()).replace(" ", "-")
        count = 0
        for guide in self.guides:
            for target in re.findall(r"\]\((?!https?:)([^)\s]+)\)", guide.read_text(encoding="utf-8")):
                name, _, heading = target.partition("#")
                path = (guide.parent / name if name else guide).resolve()
                with self.subTest(guide=guide.name, target=target):
                    self.assertTrue(path.is_file() and path.is_relative_to((self.project / ".claude/skills").resolve()))
                    if heading:
                        headings = [slug(line) for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("#")]
                        self.assertIn(heading, headings)
                count += 1
        self.assertGreater(count, 30)

    def test_the_source_uses_one_command_form(self):
        for path in installer.own_files(ROOT / "skills"):
            text = path.read_text(encoding="utf-8")
            with self.subTest(path=path.name):
                self.assertNotIn("pw.py", text)
                self.assertEqual(text.count("pw.cmd"), text.count(installer.SKILL_COMMAND))
                self.assertNotRegex(text, r"[\\/.]\./pw\.cmd")

    def test_a_copy_names_only_the_installed_command(self):
        for guide in self.guides:
            text = guide.read_text(encoding="utf-8")
            self.assertNotIn("pw.cmd", text)
            self.assertEqual(len(re.findall(r"(?<![\w.-])pw(?![\w-])", text)), text.count("./Plugins/PawnWire/CLI/pw"))

    def test_the_case_example_is_valid(self):
        text = (ROOT / "skills/pawnwire/references/cases.md").read_text(encoding="utf-8")
        case = json.loads(re.search(r"```json\n(.*?)```", text, re.S)[1])
        self.assertEqual(scenarios.expand(case, "main")[0][2], "key Q")
        self.assertEqual(scenarios.expand(case, "empty")[1], [["end", "==", "$start"]])

    @unittest.skipUnless(WINDOWS, "needs Windows")
    def test_the_first_complete_command_runs_from_the_project_folder(self):
        cli = self.project / installer.CLI
        shutil.copytree(ROOT / "cli", cli / "cli", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copyfile(ROOT / "pw.cmd", cli / "pw.cmd")
        write(cli / "pw", (ROOT / "install/pw.sh").read_text(encoding="utf-8"))
        text = (self.project / ".claude/skills/pawnwire/SKILL.md").read_text(encoding="utf-8")
        # A capital word such as PID is for the reader to fill in from a live session.
        command = next(c for c in re.findall(r"`(\./Plugins[^\s`]+ [^`\n]+)`", text) if not re.search(r"\b[A-Z]{2,}\b", c.partition(" ")[2]))
        self.assertIn("plan --validate", command)
        shells = [["powershell", "-NoProfile", "-Command", command], *([[BASH, "-c", command]] if BASH else [])]
        for shell in shells:
            done = subprocess.run(shell, cwd=self.project, capture_output=True, text=True, timeout=60)
            self.assertTrue(done.stdout.startswith('{"status": "ok"'), (shell[0], done.stdout, done.stderr))


@unittest.skipUnless(WINDOWS, "needs Windows")
class LauncherTest(unittest.TestCase):
    """pw.cmd with different programs on PATH. The stand-ins are compiled once with Windows' own C# compiler."""

    @classmethod
    def setUpClass(cls):
        cls.root = temporary(cls)
        compiler = Path(os.environ["SystemRoot"], "Microsoft.NET/Framework64/v4.0.30319/csc.exe")
        if not compiler.is_file():
            raise unittest.SkipTest("needs csc.exe of the .NET Framework")
        source = write(cls.root / "stand_in.cs", r'''using System;
using System.IO;
class P {
    static int Main(string[] a) {
        string name = Path.GetFileNameWithoutExtension(Environment.GetCommandLineArgs()[0]);
        bool probe = a[name == "py" ? 1 : 0] == "-c";
        int code = int.Parse(Environment.GetEnvironmentVariable(probe ? "PW_PROBE_" + name : "PW_PAYLOAD"));
        File.AppendAllText(Environment.GetEnvironmentVariable("PW_TRACE"),
            name + "\t" + (probe ? "probe" : "payload") + "\t" + code + "\t" + String.Join("\t", a) + "\n");
        Console.WriteLine("out " + name);
        Console.Error.WriteLine("err " + name);
        return code;
    }
}''')
        done = subprocess.run([str(compiler), "-nologo", f"-out:{cls.root / 'stand_in.exe'}", str(source)], capture_output=True)
        if done.returncode:
            raise AssertionError(done.stdout)

    def run_with(self, *folders, code=0, shell=False, plan="do IA_Fire --until 'actor(A):Health < 50'",
                 python_probe=None, payload=None):
        """(exit code, stdout, stderr) of pw.cmd, or of the script for Git Bash, with only these folders on PATH."""
        command = [str(ROOT / "pw.cmd")]
        if shell:
            write(self.root / "a b/pw", (ROOT / "install/pw.sh").read_text(encoding="utf-8"))
            if not (self.root / "a b/cli").exists():
                shutil.copytree(ROOT / "cli", self.root / "a b/cli", ignore=shutil.ignore_patterns("__pycache__"))
            folders = [Path(BASH).parents[1] / "usr/bin", *folders]
            command = [str(Path(BASH).parents[1] / "usr/bin/sh.exe"), str(self.root / "a b/pw")]
        trace = write(self.root / "calls.txt", "")
        env = {**os.environ, "PATH": ";".join(map(str, [Path(os.environ["SystemRoot"], "System32"), *folders])),
               "PW_TRACE": str(trace), "PW_PROBE_py": str(code),
               "PW_PROBE_python": str(code if python_probe is None else python_probe),
               "PW_PAYLOAD": str(code if payload is None else payload)}
        done = subprocess.run([*command, "plan", "--validate", plan],
                              env=env, capture_output=True, text=True, timeout=120)
        self.calls = [line.split("\t") for line in trace.read_text(encoding="utf-8").splitlines()]
        return done.returncode, done.stdout, done.stderr

    def fake(self, name):
        folder = self.root / f"has {name}"
        folder.mkdir(exist_ok=True)
        shutil.copyfile(self.root / "stand_in.exe", folder / f"{name}.exe")
        return folder

    def test_nothing_there(self):
        for shell in SHELLS:
            code, _, errors = self.run_with(shell=shell)
            self.assertEqual(code, 127 if shell else 9009)
            answer = json.loads(errors)
            self.assertEqual((answer["status"], answer["reason"]), ("refused", "python_missing"))
            self.assertIn("uv", answer["message"])
            self.assertEqual(self.calls, [])

    def test_only_discovery_can_fall_through(self):
        folders = [self.fake(name) for name in ("py", "python", "uv")]
        for shell in SHELLS:
            for py, python, selected in ((103, 0, "python"), (0, 0, "py"), (103, 9009, "uv")):
                for status in (2, 0, 1, 3):
                    with self.subTest(shell=shell, selected=selected, status=status):
                        result = self.run_with(*folders, shell=shell, code=py, python_probe=python,
                                               payload=status, plan="two words")
                        expected = [["py", "probe", str(py)]]
                        if py:
                            expected.append(["python", "probe", str(python)])
                        expected.append([selected, "payload", str(status)])
                        self.assertEqual([call[:3] for call in self.calls], expected)
                        self.assertEqual(self.calls[-1][-3:], ["plan", "--validate", "two words"])
                        self.assertEqual(result, (status, f"out {selected}\n", f"err {selected}\n"))

    def test_a_stand_in_does_not_count_as_python(self):
        """The Microsoft Store's python.exe, and a py.exe that has no Python 3 to start."""
        for shell in SHELLS:
            for name, code in (("python", 9009), ("py", 103), ("py", -1610612730)):
                self.assertIn("python_missing", self.run_with(self.fake(name), code=code, shell=shell)[2])
                self.assertEqual([call[1] for call in self.calls], ["probe"])

    def test_a_real_python_behind_the_stand_ins(self):
        if sys.prefix != sys.base_prefix or Path(sys.executable).name.lower() != "python.exe":
            self.skipTest("needs a python.exe outside a virtual environment")
        code, output, errors = self.run_with(self.fake("py"), self.fake("python"), Path(sys.executable).parent, code=9009)
        self.assertEqual((code, json.loads(output)["status"]), (0, "ok"), errors)

    def test_the_commands_own_exit_code_is_kept(self):
        launcher = shutil.which("py")
        if not launcher:
            self.skipTest("needs the py launcher")
        for shell in SHELLS:
            self.assertEqual(self.run_with(Path(launcher).parent, shell=shell, plan="nonsense x")[0], 2)


@unittest.skipUnless(WINDOWS, "needs Windows")
class ArgumentsTest(unittest.TestCase):
    """What is typed arrives in pw.py, through the launcher of the repository and through the installed ones.

    A word without a space reaches a .cmd file unquoted from PowerShell and Git Bash, and cmd.exe then reads & | ^ < >
    for itself. Only the quotes of cmd.exe and the installed `pw` of Git Bash keep those.
    """
    EVERYWHERE = ["actor(Door):Open", "Play(1)", "(", ")", "50%", "hi!", "!x!", "*", "x > 1", "a & b", "key E; wait 1"]
    SIGNS = ["a&b", "a|b", "a^b", "x>1", ""]

    @classmethod
    def setUpClass(cls):
        echo = ("import json, os, sys\nprint(json.dumps([os.environ.get('PYTHON_MANAGER_AUTOMATIC_INSTALL'), sys.argv[1:]]))\n"
                "sys.exit(int(sys.argv[2]) if sys.argv[1] == 'status' else 3 if 'fail' in sys.argv else 0)\n")
        place = tempfile.TemporaryDirectory(prefix="pwargs-", ignore_cleanup_errors=True)     # no space, for Git Bash
        cls.addClassCleanup(place.cleanup)
        cls.checkout, cls.project = Path(place.name), temporary(cls)
        cli = cls.project / installer.CLI
        script = lambda name: (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
        write(cls.checkout / "pw.cmd", (ROOT / "pw.cmd").read_bytes())
        write(cli / "pw", script("install/pw.sh"))
        write(cli / "pw.cmd", installer.installed_batch(script("pw.cmd")).replace(b"\n", b"\r\n"))
        for folder in (cls.checkout, cli):
            write(folder / "cli/pw.py", echo)

    def launch(self, shell, installed, words, path=None):
        folder = self.project if installed else self.checkout
        launcher = f"./{installer.CLI}/pw" if installed else "./pw.cmd"
        if shell == "cmd":
            quoted = " ".join(f'"{word}"' for word in words)
            command = "cmd /d /c " + launcher.replace("/", "\\") + (".cmd " if installed else " ") + quoted
        elif shell == "powershell":
            quoted = " ".join("'" + word.replace("'", "''") + "'" for word in words)
            line = f"& {launcher} {quoted}; exit $LASTEXITCODE"
            command = ["powershell", "-NoProfile", "-EncodedCommand", base64.b64encode(line.encode("utf-16-le")).decode()]
        else:       # through a file, because bash started by a Windows program rereads its command line
            write(folder / "typed.sh", f"{launcher} {shlex.join(words)}\n")
            command = [BASH, "typed.sh"]
        env = {k: v for k, v in os.environ.items() if k != "PYTHON_MANAGER_AUTOMATIC_INSTALL"}
        if path:
            env["PATH"] = path
        done = subprocess.run(command, cwd=folder, env=env, capture_output=True, timeout=120)
        try:
            return done.returncode, json.loads(done.stdout)
        except ValueError:
            return done.returncode, (done.stdout + done.stderr).decode("utf-8", "replace")

    def test_every_word_arrives_as_typed(self):
        quoted = 'expect n=\\"a b\\"'        # how a quote is written inside quotes for cmd.exe
        for shell, installed, words, got in (
                ("cmd", False, [*self.EVERYWHERE, *self.SIGNS, quoted], 'expect n="a b"'),
                ("cmd", True, [*self.EVERYWHERE, *self.SIGNS, quoted], 'expect n="a b"'),
                ("powershell", False, self.EVERYWHERE, None),
                ("powershell", True, self.EVERYWHERE, None),
                ("bash", False, self.EVERYWHERE, None),
                ("bash", True, [*self.EVERYWHERE, *self.SIGNS, "%PATH%", "/Game/Maps/X", "/Engine/X", "/Script/X",
                                'expect n="a b"'], None)):
            if shell == "bash" and not BASH:
                continue
            with self.subTest(shell=shell, installed=installed):
                arrived = [*words[:-1], got] if got else words
                self.assertEqual(self.launch(shell, installed, ["state", *words]), (0, ["false", ["state", *arrived]]))

    def test_the_launcher_keeps_the_exit_code(self):
        for shell in ("cmd", "powershell", *(["bash"] if BASH else [])):
            for installed in (False, True):
                for code in range(4):
                    with self.subTest(shell=shell, installed=installed, code=code):
                        words = ["status", str(code)]
                        self.assertEqual(self.launch(shell, installed, words), (code, ["false", words]))
        python = Path(sys.executable)
        if python.name.lower() == "python.exe" and sys.prefix == sys.base_prefix:       # the lines without `py`
            path = f"{Path(os.environ['SystemRoot'], 'System32')};{python.parent}"
            for code, words in ((0, ["state"]), (3, ["fail"])):
                self.assertEqual(self.launch("cmd", True, words, path), (code, ["false", words]))


if __name__ == "__main__":
    unittest.main()
