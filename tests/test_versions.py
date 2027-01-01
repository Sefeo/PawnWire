# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Parts of PawnWire that do not fit together: each gets its own answer, and nothing is sent."""
from concurrent.futures import ThreadPoolExecutor
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4
import zlib

from cli import clips, installer, peers, pw, scenarios

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "PawnWire/Source"
# Declarations an adapter compiles in, by header version. A new hash needs a new version: another layout
# with an old number would let a stale adapter through. A comment or an inline body changes nothing here.
HEADERS = {1: "2878eb9ed9826061"}


def text(path):
    return (SOURCE / path).read_text(encoding="utf8")


def declarations():
    code = ""
    for path in ("PawnWire/Public/PawnWireAdapter.h", "PawnWireBridge/Public/PawnWireFixture.h"):
        code += re.sub(r"^inline .*?(?:^\}| \})$", "", re.sub(r"//.*", "", text(path)), flags=re.M | re.S)
    return "".join(code.replace(re.search(r"PAWNWIRE_ADAPTER_VERSION \d+", code)[0], "").split())


class Numbers(unittest.TestCase):
    def test_lab_registration_has_an_independent_contract(self):
        source = text("PawnWireBridge/Public/PawnWireLab.h")
        # Header prerequisites do not change the compiled registration contract.
        source = re.sub(r'^#include "UObject/WeakObjectPtr\.h"$|^class (?:AActor|UWorld);$', "", source, flags=re.M)
        version = int(re.search(r"#define PAWNWIRE_LAB_VERSION (\d+)", source)[1])
        code = "".join(re.sub(r"//.*|#define PAWNWIRE_LAB_VERSION [0-9]+", "", source).split())
        self.assertEqual({1: "c958ca21f1094cd5"}.get(version), hashlib.sha256(code.encode()).hexdigest()[:16])

    def test_both_sides_agree(self):
        self.assertIn(f"constexpr int32 Protocol = {pw.PROTOCOL};", text("PawnWire/Public/WireVersions.h"))
        versions = text("PawnWire/Public/WireVersions.h")
        self.assertEqual(clips.SUPPORTED_SCHEMAS, (1, 2, 3, 4, 5))
        self.assertIn(f"constexpr int32 NormalClipSchema = {clips.NORMAL_SCHEMA};", versions)
        self.assertIn(f"constexpr int32 RecoveredClipSchema = {clips.SCHEMA};", versions)
        self.assertIn('SetNumberField(TEXT("schema"), NormalClipSchema);', text("PawnWireRecorder/Private/WireClip.cpp"))
        self.assertIn("Schema!=RecoveredClipSchema", text("PawnWireRecorder/Private/WireRecorder.cpp"))

    def test_a_changed_adapter_header_needs_a_new_version(self):
        version = int(re.search(r"#define PAWNWIRE_ADAPTER_VERSION (\d+)", text("PawnWire/Public/PawnWireAdapter.h"))[1])
        found = hashlib.sha256(declarations().encode()).hexdigest()[:16]
        self.assertEqual(HEADERS.get(version), found, "the adapter header changed: raise PAWNWIRE_ADAPTER_VERSION")


@unittest.skipUnless(os.name == "nt", "Windows client")
class Handshake(unittest.TestCase):
    """The real command line against a real pipe that notices every client."""

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.sessions = self.root / "PawnWire/Sessions"
        self.sessions.mkdir(parents=True)
        self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.k.CreateNamedPipeW.restype = wintypes.HANDLE
        self.pipe = None

    def session(self, pid=42, **fields):
        name = uuid4().hex      # another run of these tests can be going on
        self.pipe = wintypes.HANDLE(self.k.CreateNamedPipeW(r"\\.\pipe\PawnWire-" + name, 3, 1, 1, 4096, 4096, 0, None))
        self.assertNotEqual(self.pipe.value, wintypes.HANDLE(-1).value)
        self.addCleanup(self.k.CloseHandle, self.pipe)
        (self.sessions / f"{pid}.json").write_text(json.dumps(dict(pid=pid, id=name, ticket="b" * 32, **fields)))
        return self.pipe

    def reached(self, pipe=None):
        """Whether a client ever opened the pipe. Windows answers 536 while nobody has."""
        self.assertFalse(self.k.ConnectNamedPipe(pipe or self.pipe, None))
        return ctypes.get_last_error() != 536      # ERROR_PIPE_LISTENING

    def cli(self, *words, pw_path=ROOT / "cli/pw.py", code=2):
        done = subprocess.run([sys.executable, str(pw_path), *words], capture_output=True, text=True, encoding="utf8",
                              timeout=60, env=dict(os.environ, LOCALAPPDATA=str(self.root)), cwd=self.root)
        self.assertEqual(done.returncode, code, done)
        self.assertNotIn("Traceback", done.stderr)
        return json.loads((done.stdout or done.stderr).splitlines()[0])

    def installed(self, profile):
        plugin = self.root / "Game/Plugins/PawnWire"
        shutil.copytree(ROOT / "cli", plugin / "CLI/cli", ignore=shutil.ignore_patterns("__pycache__"))
        (plugin.parents[1] / "Game.uproject").write_text("{}")
        (plugin / "CLI/pw.cmd").write_text("@rem\n")
        (plugin / "PawnWire.uplugin").write_text('{"VersionName":"7.7.7"}')
        (plugin / "profile.json").write_text(json.dumps(dict(profile=profile)))
        return plugin

    def complete(self, plugin, optional=True):
        """A finished install in a project without C++, with its entry in the .uproject."""
        (plugin / "install.json").write_text(json.dumps(dict(state="complete")))
        (plugin / "Binaries/Win64").mkdir(parents=True, exist_ok=True)
        (plugin / "Binaries/Win64/UnrealEditor.modules").write_text("{}")
        entry = dict(Name="PawnWire", Enabled=True, **dict(Optional=True) if optional else {})
        (plugin.parents[1] / "Game.uproject").write_text(json.dumps(dict(Plugins=[entry])))

    def receipt(self, name, kind="Editor", built=("PawnWire",), configuration="Development"):
        path = self.root / f"Game/Binaries/Win64/{name}.target"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(TargetName=name, TargetType=kind, Configuration=configuration,
                                        BuildPlugins=list(built))))
        return path

    def test_an_installed_cli_keeps_to_its_own_project(self):
        plugin = self.installed("Both")
        self.complete(plugin)
        self.receipt("GameEditor")
        path = plugin / "CLI/cli/pw.py"
        number = dict(protocol=pw.PROTOCOL)
        others = [self.session(41, plugin=(self.root / "Other/Plugins/PawnWire").as_posix(), **number),
                  self.session(42, **number)]       # A plugin that does not say which it is.
        found = self.cli("key", "W", "--json", pw_path=path)
        self.assertTrue(found["error"].startswith("no_session: live access is off for this project."), found)
        self.assertIn("PID 41, 42", found["error"])
        self.assertIn("--pid", found["error"])
        self.assertEqual(found["delivery"], "not_sent")
        self.assertEqual([self.reached(pipe) for pipe in others], [False, False])
        # Healthy twins: its own session, however the folder is spelled; a named PID; and a checkout's CLI.
        own = self.session(43, plugin=plugin.as_posix().upper(), **number)
        self.assertEqual(self.cli("describe", pw_path=path)["error"], "response_timeout")
        self.assertTrue(self.reached(own))
        self.assertEqual([self.reached(pipe) for pipe in others], [False, False])
        self.assertEqual(self.cli("--pid", "41", "describe", pw_path=path)["error"], "response_timeout")
        self.assertTrue(self.reached(others[0]))
        self.session(44, plugin=plugin.as_posix(), **number)
        self.assertEqual(self.cli("describe", pw_path=path)["error"], "select --pid from 43, 44")
        self.assertEqual(self.cli("describe")["error"].split(" from ")[0], "select --pid")

    def test_a_live_session_beats_what_the_files_suggest(self):
        plugin = self.installed("Both")
        self.complete(plugin)
        (plugin / "Binaries/Win64/UnrealEditor.modules").unlink()
        path = plugin / "CLI/cli/pw.py"
        self.assertTrue(self.cli("describe", pw_path=path)["error"].startswith("plugin_not_built:"))
        self.session(protocol=pw.PROTOCOL, plugin=plugin.as_posix())
        self.assertEqual(self.cli("describe", pw_path=path)["error"], "response_timeout")
        self.assertTrue(self.reached())

    def test_the_receipt_unreal_reads(self):
        plugin = self.installed("Both")
        self.complete(plugin)
        refused = lambda: str(pw.not_loadable() or "")
        with patch.object(pw, "plugin_root", return_value=plugin):
            self.assertIn("no editor build receipt", refused())
            game = self.receipt("Game", kind="Game")       # A packaged game's receipt, which the editor never reads.
            self.assertIn("no editor build receipt", refused())
            debug = self.receipt("GameEditor-Win64-DebugGame", configuration="DebugGame")
            self.assertIn("no editor build receipt", refused())
            editor = self.receipt("GameEditor", built=("Paper2D",))
            self.assertIn("does not list it", refused())
            for built in (("Paper2D", "pawnwire"), ()):     # Listed, or a receipt that restricts nothing.
                self.receipt("GameEditor", built=built)
                self.assertEqual(refused(), "", built)
            for path in (game, debug, editor):
                path.unlink()
            (self.root / "Game/Source").mkdir()     # Unreal rebuilds a C++ project that it opens, but without the plugin.
            self.assertIn("leaves PawnWire out", refused())
            debug = self.receipt("GameEditor-Win64-DebugGame", configuration="DebugGame")
            self.assertEqual(refused(), "")                 # A DebugGame editor was built, and reads its own receipt.
            debug.unlink()
            self.receipt("GameEditor", built=("Paper2D",))  # but not one whose last build left the plugin out.
            self.assertIn("does not list it", refused())
            self.complete(plugin, optional=False)           # An entry that is not optional loads with no receipt.
            (self.root / "Game/Source").rmdir()
            (self.root / "Game/Binaries/Win64/GameEditor.target").unlink()
            self.assertEqual(refused(), "")

    def test_recovered_and_normal_readers(self):
        from tests.test_clips import recovered
        key = "c" * 16
        folder = self.root / "PawnWire/Clips" / key
        manifest = folder / "manifest.json"
        staged = self.root / "standalone"
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                        str(ROOT / "install/Stage-Reader.ps1"), "-Destination", str(staged)],
                       capture_output=True, check=True, timeout=30)
        for path in (ROOT / "cli/pw.py", staged / "cli/pw.py"):
            m = recovered(folder, origin=0, source="manual")
            def show():
                return self.cli("clip", "show", key, "--json", pw_path=path, code=0)
            self.assertTrue(show()["recovery"]["missing_end"])
            m.pop("recovery")
            m.update(schema=4, save=m["duration"], ended_early="index_limit")
            manifest.write_text(json.dumps(m))
            self.assertEqual(show()["ended_early"], "index_limit")
            del m["ended_early"]
            manifest.write_text(json.dumps(m))
            self.assertNotIn("ended_early", show())

    def test_the_readers_clip_command(self):
        def reader(folder):
            done = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                   str(ROOT / "install/Stage-Reader.ps1"), "-Destination", str(folder)],
                                  capture_output=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertFalse((folder / "cli/clips.py").exists())    # One file, under the name pw.py.
            return folder / "cli/pw.py"

        key = "a" * 16
        clip = self.root / "PawnWire/Clips" / key
        clip.mkdir(parents=True)
        (clip / "shared.json").write_text('{"note":"","exclude":""}')
        (clip / "manifest.json").write_text(json.dumps(dict(
            id=key, schema=1, blocks=[], counts=dict(peers=1), drops=0, saved_utc="2026-12-25T10:00:00Z",
            map="M", duration=1, save=1, mode="Full", events={}, network={"@s": dict(transport="local")})))
        plugin = self.root / "Game/Plugins/PawnWire"
        plugin.mkdir(parents=True)
        (plugin.parents[1] / "Game.uproject").write_text("{}")
        (plugin / "install.json").write_text(json.dumps(dict(state="complete")))
        second = "b" * 16
        pawn = clip.with_name(second)
        pawn.mkdir()
        shutil.copyfile(clip / "shared.json", pawn / "shared.json")
        raw = json.dumps(dict(possession=2, body_kind="pawn", rows=[
            dict(seq=1, t=.1, sim=.1, event="sample", pos=[1, 2, 3], velocity=[1, 0, 0])])).encode()
        (pawn / "00000.json").write_bytes(raw)
        block = {"file": "00000.json", "crc": f"{zlib.crc32(raw):08x}", "track": "motion",
                 "from": 0, "to": 1, "n": 1, "first": 1, "last": 1}
        (pawn / "manifest.json").write_text(json.dumps(dict(
            id=second, schema=2, blocks=[block], counts=dict(motion=1), drops=0, motion_samples=1,
            saved_utc="2026-12-25T10:00:00Z", map="M", duration=1, save=1, mode="Full", events={})))
        for folder, command in ((plugin / "CLI", "./Plugins/PawnWire/CLI/pw"), (self.root / "Reader", "./pw.cmd")):
            found = self.cli("clip", "show", key, "--multiplayer", "--json", pw_path=reader(folder), code=0)
            self.assertEqual(found["next_command"], f"{command} clip read {key} --tracks peers")
            page = self.cli("clip", "read", second, "--tracks", "motion", "--json",
                            pw_path=folder / "cli/pw.py", code=0)
            row, = page["rows"]
            self.assertEqual((row["possession"], row["body_kind"], row["pos"]), (2, "pawn", [1, 2, 3]))

    def test_nothing_open(self):
        self.assertTrue(self.cli("doctor")["error"].startswith("no_session: live access is off"))

    def test_other_or_missing_number(self):
        for fields, said in ((dict(protocol=pw.PROTOCOL + 1, version="9.0.0"), f"has protocol {pw.PROTOCOL + 1}"),
                             (dict(protocol="0.5"), "sends no protocol number"), (dict(protocol=True), "no protocol number"),
                             ({}, "sends no protocol number")):
            with self.subTest(fields=fields):
                self.session(**fields)
                tries = (("doctor",), ("key", "W", "--json"), ("play", "status"))
                with ThreadPoolExecutor() as pool:      # Three interpreters at once, to save time.
                    answers = list(pool.map(lambda words: self.cli(*words), tries))
                for words, found in zip(tries, answers):
                    self.assertTrue(found["error"].startswith("version_mismatch: this CLI has protocol"), found)
                    self.assertIn(said, found["error"])
                    self.assertTrue(found["error"].endswith("Nothing was sent."), found)
                    self.assertEqual(found["cli"]["protocol"], pw.PROTOCOL)
                    self.assertEqual(found["plugin"]["version"], fields.get("version", "unknown"))
                    self.assertTrue(found["fix"].startswith("Update"), found)
                    if words[0] == "key":
                        self.assertEqual(found["delivery"], "not_sent")
                self.assertFalse(self.reached())
                self.k.CloseHandle(self.pipe)

    def test_a_client_would_be_noticed(self):
        self.session(protocol=pw.PROTOCOL)
        self.assertEqual(self.cli("--pid", "42", "describe")["error"], "response_timeout")
        self.assertTrue(self.reached())
        self.assertEqual(self.cli("--pid", "42", "doctor", "--local", code=0)["protocol"], pw.PROTOCOL)

    def test_the_fix_names_a_cli_that_exists(self):
        plugin = self.installed("Both")
        self.session(protocol=pw.PROTOCOL + 1, version="9.0.0", plugin=plugin.as_posix())
        self.assertEqual(self.cli("read")["fix"], f"Use that project's own CLI: & '{plugin / 'CLI/pw.cmd'}'")
        own = self.cli("read", pw_path=plugin / "CLI/cli/pw.py")
        self.assertIn("Unreal still runs the plugin from before", own["fix"])
        self.assertEqual(own["cli"]["version"], "7.7.7")

    def test_an_install_unreal_cannot_load(self):
        plugin = self.installed("Both")
        game, path = self.root / "Game", plugin / "CLI/cli/pw.py"
        record = lambda state: (plugin / "install.json").write_text(json.dumps(dict(state=state)))
        said = lambda: self.cli("doctor", pw_path=path)
        update = "Close Unreal and build it again, from the project's folder: ./Plugins/PawnWire/CLI/pw update"
        record("writing")
        self.assertTrue(said()["error"].startswith("install_incomplete:"), said())
        record("complete")
        found = said()
        self.assertTrue(found["error"].startswith("plugin_not_built:"), found)
        self.assertIn("UnrealEditor.modules", found["error"])
        self.assertEqual(found["fix"], update)
        (plugin / "Binaries/Win64").mkdir(parents=True)
        self.complete(plugin)
        found = said()      # No Source folder and no receipt: a Blueprint project that Unreal leaves it out of.
        self.assertIn("build receipt", found["error"])
        self.assertEqual(found["fix"], update)
        # Healthy twins, both with the editor closed: a receipt, or a DebugGame editor's receipt beside C++ of its own.
        receipt = self.receipt("GameEditor")
        self.assertTrue(said()["error"].startswith("no_session:"), said())
        receipt.unlink()
        (game / "Source").mkdir()       # C++ with no receipt: Unreal rebuilds it at the next start, without the plugin.
        self.assertIn("leaves PawnWire out", said()["error"])
        self.receipt("GameEditor-Win64-DebugGame", configuration="DebugGame")
        self.assertTrue(said()["error"].startswith("no_session:"), said())

    def test_a_start_that_built_the_project_asks_for_one_more(self):
        plugin = self.installed("Both")
        self.complete(plugin)
        (plugin / "Binaries/Win64").mkdir(parents=True, exist_ok=True)
        (plugin / "Binaries/Win64/UnrealEditor.modules").write_text("{}")
        receipt = self.receipt("GameEditor")
        log = next((self.root / "Game").glob("*.uproject")).stem + ".log"
        log = self.root / "Game/Saved/Logs" / log
        log.parent.mkdir(parents=True)
        started = time.mktime((2026, 12, 25, 13, 0, 0, 0, 0, -1))

        def said(built, line=""):
            log.write_text("\ufeffLog file open, 12/25/26 13:00:00\nLogInit: started\n" + line, encoding="utf-8")
            os.utime(log, (started + 100, started + 100))
            os.utime(receipt, (started + built, started + built))
            with patch.object(pw, "plugin_root", return_value=plugin):
                return str(pw.not_loadable() or "")

        self.assertIn("restart_needed", said(30))
        self.assertEqual(said(30, "LogTemp: Display: PawnWire: installed=Both mode=Both\n"), "")
        self.assertEqual(said(-30), "")     # The start after: the receipt was there when Unreal read it.
        self.assertEqual(said(300), "")     # Built after that Unreal was closed, as by pw update.
        log.unlink()
        with patch.object(pw, "plugin_root", return_value=plugin):
            self.assertIsNone(pw.not_loadable())

    def test_the_clip_command_is_one_powershell_starts(self):
        plugin = self.installed("Both")
        own = lambda folder: subprocess.run([sys.executable, "-B", "-c", "from cli import clips; print(clips.own_command())"],
                                            capture_output=True, text=True, encoding="utf8", check=True,
                                            cwd=folder, timeout=60).stdout.strip()
        self.assertEqual(own(plugin / "CLI"), "./Plugins/PawnWire/CLI/pw")
        self.assertEqual(own(ROOT), "./pw.cmd")

    def test_copy_command_works_from_every_folder(self):
        """The rows that Unreal's own test PawnWire.TestHost.CopyCommand checks, run in PowerShell with the real pw.cmd."""
        text = (ROOT / "tests/native/Recorder/CopyCommand.inl").read_text(encoding="utf-8")
        rows = [[json.loads(f'"{part}"') for part in re.findall(r'TEXT\("(.*?)"\)', line)]
                for line in text.splitlines() if line.startswith("    {TEXT(")]
        self.assertEqual({len(row) for row in rows}, {3})
        self.assertGreaterEqual(len(rows), 14)
        for number, (project, cli, command) in enumerate(rows):
            with self.subTest(cli):
                inside = cli.startswith(project)
                self.assertEqual(clips.command_for(Path(cli), Path(project) if inside else None), command)
                # The same names below a folder of this test instead of the drive.
                drive = self.root / f"copy{number}"
                program = drive / cli[3:]
                (program.parent / "cli").mkdir(parents=True)
                shutil.copy(ROOT / "pw.cmd", program.with_suffix(".cmd"))
                shutil.copy(ROOT / "install/pw.sh", program)
                (program.parent / "cli/pw.py").write_text("import sys; print('ran', *sys.argv[1:])", encoding="utf-8")
                (drive / project[3:]).mkdir(parents=True, exist_ok=True)
                typed = command.replace("E:/", clips.quoted(drive.as_posix())[1:-1] + "/")
                done = subprocess.run([installer.system("WindowsPowerShell/v1.0/powershell.exe"), "-NoProfile", "-Command",
                                       typed + " clip show 0123456789abcdef --multiplayer"],
                                      cwd=drive / project[3:], capture_output=True, timeout=60)
                self.assertEqual(done.stdout.decode("utf-8", "replace").strip(), "ran clip show 0123456789abcdef --multiplayer",
                                 done.stderr)

    def test_no_folder_name_ends_the_quotes_of_a_command(self):
        for name in ("it's here", "a\u2019; echo INJECTED; \u2019b", "a\u2018b", "a\u201ab\u201bc", "a $(1+1) `b"):
            with self.subTest(name):
                done = subprocess.run([installer.system("WindowsPowerShell/v1.0/powershell.exe"), "-NoProfile", "-Command",
                                       "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Write-Output " + clips.quoted(name)],
                                      capture_output=True, timeout=60)
                self.assertEqual(done.stdout.decode("utf-8").strip(), name)

    def test_only_the_recorder(self):
        path = self.installed("Recorder") / "CLI/cli/pw.py"
        for words in (("describe",), ("--pid", "42", "key", "W", "--json")):
            found = self.cli(*words, pw_path=path)
            self.assertTrue(found["error"].startswith("recorder_only:"), found)
            self.assertNotIn("Tools >", found["error"])
            self.assertEqual(found["fix"], "For live commands, run from the release wheel or a checkout: "
                             "pw update --project FOLDER --modules both")
        # Another project's session is not this project's.
        self.session(protocol=pw.PROTOCOL)
        self.assertTrue(self.cli("describe", pw_path=path)["error"].startswith("recorder_only:"))
        self.assertFalse(self.reached())
        self.assertEqual(self.cli("clip", "list", "--json", pw_path=path, code=0)["status"], "ok")


class OneVersion(unittest.TestCase):
    def test_every_place_reads_the_number_of_the_plugin(self):
        number = json.loads((ROOT / "PawnWire/PawnWire.uplugin").read_text(encoding="utf-8"))["VersionName"]
        self.assertRegex(number, r"^\d+\.\d+\.\d+(-rc\.\d+)?$")
        self.assertEqual((pw.cli_version(), installer.bundle_version()), (number, number))
        again = [p.relative_to(ROOT).as_posix() for name in ("PawnWire", "cli", "install") for p in (ROOT / name).rglob("*")
                 if p.suffix in (".cpp", ".h", ".inl", ".cs", ".py", ".ps1", ".sh", ".txt") and number in p.read_text(encoding="utf-8-sig")]
        self.assertEqual(again, [])


class Help(unittest.TestCase):
    def test_the_frozen_commands_work_but_are_not_in_the_main_help(self):
        shown = pw._parser().format_help()
        for name in ("explore", "experiment"):
            self.assertNotRegex(shown, rf"(?m)^    {name}\b|\b{name},")
            args = pw._parser().parse_args([name, "--watch", "w", "--hold", "J", "--undo", "Z",
                                            *(["--trial", "key A"] if name == "experiment" else [])])
            self.assertEqual(args.cmd, name)
        self.assertNotIn("SUPPRESS", shown)
        for name in ("gesture", "clip", "describe", "nearby", "until", "uninstall"):
            self.assertRegex(shown, rf"\b{name}\b(,|$)")


class Messages(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def clip(self, key, **manifest):
        (self.root / key).mkdir()
        (self.root / key / "shared.json").write_text('{"note":"","exclude":""}')
        (self.root / key / "manifest.json").write_text(json.dumps(dict(
            dict(id=key, blocks=[], counts={}, drops=0, saved_utc="2026-12-25T10:00:00Z", map="M", duration=1, save=1,
                 mode="Full", events={}), **manifest)))
        return pw.parse(["clip", "show", key])

    def test_clip_format(self):
        good = self.clip("a" * 16, schema=2)
        self.assertEqual(clips.execute(good, self.root)["map"], "M")
        for key, fields, said in (("b" * 16, dict(schema=6), "has format 6, but this CLI reads formats 1 to 5"),
                                  ("c" * 16, {}, "has format null"), ("d" * 16, dict(schema=True), "has format true")):
            with self.assertRaisesRegex(ValueError, "clip_format: this clip " + said):
                clips.execute(self.clip(key, **fields), self.root)
        with self.assertRaisesRegex(ValueError, "clip ID mismatch"):
            clips.execute(self.clip("e" * 16, schema=clips.SCHEMA, id="f" * 16), self.root)
        found = clips.execute(pw.parse(["clip", "list"]), self.root)
        self.assertEqual([row["id"] for row in found["rows"]], ["a" * 16])
        self.assertEqual(sorted(found["unknown_format"]), ["b" * 16, "c" * 16, "d" * 16])

    def test_a_file_that_is_no_case(self):
        call = Mock(side_effect=AssertionError("nothing may be asked of Unreal"))
        for name, body in (("sketch", '{"proposal":"pawnwire/0","steps":[]}'), ("list", "[]")):
            path = self.root / (name + ".pw.json")
            path.write_text(body)
            with self.assertRaisesRegex(ValueError, f"not_a_case: {name}.pw.json has no \"version\""):
                pw.execute(call, pw.parse(["case", str(path)]))
            with self.assertRaisesRegex(ValueError, f"not_a_receipt: {name}.pw.json"):
                scenarios.plot([path], self.root / "out.txt")

    def test_case_host_mismatch(self):
        state = dict(status="ok", project="Game", map="UEDPIE_0_Lvl_A", target="t", actions=[],
                     capabilities=dict(scenario=True, batch=True))
        path = self.root / "x.pw.json"
        for fields, said in ((dict(map="Lvl_B"), "the case wants map 'Lvl_B', but Unreal has 'Lvl_A'."),
                             (dict(project="Other", map="Lvl_A"), "the case wants project 'Other', but Unreal has 'Game'."),
                             (dict(project="Other", map="/Game/Lvl_A"), "'Game'; the case wants map '/Game/Lvl_A', but")):
            path.write_text(json.dumps(dict(version=1, name="x", steps=["wait .1"], checks=[], **fields)))
            with self.assertRaises(ValueError) as caught:
                pw.execute(Mock(return_value=state), pw.parse(["case", str(path)]))
            self.assertTrue(str(caught.exception).startswith("case_host_mismatch: "), caught.exception)
            self.assertIn(said, str(caught.exception))

    def test_no_input_actions(self):
        state = dict(status="ok", target="p", actions=[], capabilities=dict(timed_input=True, batch=True))
        for words in (["do", "IA_Move", "--value=0,1"], ["do", "@demo.jump"], ["jump"], ["jump", "--ticks", "3"],
                      ["traverse", "t1", "--use", "IA_Use"], ["plan", "do IA_Move --value=0,1; wait .1"]):
            call = Mock(return_value=state)
            found = pw.execute(call, pw.parse(words))
            self.assertEqual(found["status"], "no_input_actions", words)
            self.assertIn("key KEY", found["reason"])
            self.assertEqual({c.args[0] for c in call.call_args_list}, {"describe"})
        with self.assertRaisesRegex(ValueError, "no_input_actions: @c1"):
            peers.lane(dict(seat="@c1", actions=[]), "do IA_Move --value=0,1 --ticks 3")
        self.assertIn("Use key and mouse", scenarios.doctor(state, [])["advice"][0])

    def test_a_refused_adapter_says_what_to_do(self):
        state = dict(status="ok", actions=[{}])
        self.assertEqual(scenarios.doctor(state, [])["advice"], [])
        found = scenarios.doctor(dict(state, adapter_errors=["x.json: invalid_binding"]), [])
        self.assertEqual(found["status"], "requirements_missing")
        self.assertEqual(found["advice"], ["An adapter was refused: see adapter_errors. Rebuild the project or remove "
                                           "that adapter. Single-player cases do not run until then."])


if __name__ == "__main__":
    unittest.main()
