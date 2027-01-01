# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""One checkout holds the test editor. These use real processes, but no Unreal."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests import warm

POWERSHELL = shutil.which("powershell.exe")


class ManagedCloseTest(unittest.TestCase):
    def test_needs_owned_close(self):
        for words in ([], ["--close", "--take"]):
            with mock.patch.object(sys, "argv", ["warm", "--lab-close", *words]), \
                    mock.patch.object(sys, "stderr"), self.assertRaises(SystemExit) as stopped:
                warm.main()
            self.assertEqual(stopped.exception.code, 2)

    def test_keep_armed_connection_until_collection_and_verify_after_exit(self):
        from tests import lab_setup_live
        initial = dict(world="old", benchmark_remaining_s=20)
        for lost in (False, True):
            with (mock.patch.object(warm, "connect") as connect,
                  mock.patch.object(warm.ctypes, "windll", create=True) as native,
                  mock.patch.object(lab_setup_live, "arm_close", return_value="id") as arm,
                  mock.patch.object(lab_setup_live, "verify_close") as verify):
                windows = native.kernel32
                windows.WaitForSingleObject.return_value = 0
                call = connect.return_value.__enter__.return_value
                receipt = dict(status="world_ended")
                call.side_effect = [initial, initial, dict(status="ok"), OSError() if lost else receipt]
                if lost:
                    with self.assertRaises(OSError):
                        warm.close(1, lab=True)
                    verify.assert_not_called()
                else:
                    verify.side_effect = lambda *_: windows.WaitForSingleObject.assert_called_once()
                    warm.close(1, lab=True)
                    verify.assert_called_once_with(1, "old", "id", receipt, warm.FOLDER)
                windows.CloseHandle.assert_called_once()
                arm.assert_called_once_with(call, "old")
                self.assertEqual(connect.call_count, 2)
                self.assertEqual(call.call_args_list[-2:], [
                    mock.call("finish_benchmark", expected_world="old"), mock.call("collect", id="id", block=True)])


class PrivateFolderTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.real = self.root / "real"
        for place in ("DerivedDataCache", "Zen/Data"):
            (self.real / "UnrealEngine/Common" / place).mkdir(parents=True)
        for patch in (mock.patch.object(warm, "FOLDER", self.root),
                      mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.real)})):
            patch.start()
            self.addCleanup(patch.stop)
        for key in (warm.PRIVATE, "UE-LocalDataCachePath", "UE-ZenDataPath"):
            os.environ.pop(key, None)
        self.note = self.root / "private.json"

    def args(self, **changes):
        return mock.Mock(**dict(dict(open=False, private=False, take=False, project=str(self.root)), **changes))

    def write(self, pid=7):
        self.note.write_text(json.dumps(dict(pid=pid, local=str(self.root / "own"))), encoding="utf8")

    def test_open_gives_the_launcher_a_folder_of_its_own(self):
        words = ["--open", "--private", "--project", str(self.root)]
        with mock.patch.object(warm, "editors", return_value=[]), \
                mock.patch.object(subprocess, "run", return_value=mock.Mock(returncode=3)) as run:
            self.assertEqual(warm.elsewhere(self.args(open=True, private=True), words), 3)
        run.assert_called_once()
        command, env = run.call_args.args[0], run.call_args.kwargs["env"]
        self.assertEqual(command, [sys.executable, "-B", "-m", "tests.warm", *words])
        local = Path(env["LOCALAPPDATA"])
        self.assertEqual(local.parent, self.root / "Saved/PawnWire/Warm")
        self.assertTrue((local / "PawnWire/Clips").is_dir())
        self.assertEqual(env[warm.PRIVATE], str(local))
        self.assertEqual(Path(env["UE-LocalDataCachePath"]), self.real / "UnrealEngine/Common/DerivedDataCache")
        self.assertEqual(Path(env["UE-ZenDataPath"]), self.real / "UnrealEngine/Common/Zen/Data")
        # The new process works there and starts no other.
        with mock.patch.dict(os.environ, env), mock.patch.object(warm, "again") as again:
            self.assertIsNone(warm.elsewhere(self.args(open=True, private=True), words))
            again.assert_not_called()

    def test_a_later_command_finds_the_folder(self):
        self.write()
        with mock.patch.object(warm, "editors", return_value=[7]), mock.patch.object(warm, "again", return_value=0) as again:
            self.assertEqual(warm.elsewhere(self.args(), ["surface_live"]), 0)
            again.assert_called_once_with(["surface_live"], self.root / "own")
            again.reset_mock()
            with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.root / "own")}):
                self.assertIsNone(warm.elsewhere(self.args(), ["surface_live"]))
            again.assert_not_called()

    def test_a_closed_editor_leaves_no_stale_note(self):
        self.write()
        with mock.patch.object(warm, "editors", return_value=[8]), mock.patch.object(warm, "again") as again:
            self.assertIsNone(warm.elsewhere(self.args(), ["surface_live"]))
            again.assert_not_called()
        self.assertFalse(self.note.exists())

    def test_an_open_editor_is_closed_through_its_own_folder(self):
        for private in (False, True):
            self.write()
            with self.subTest(private=private), mock.patch.object(warm, "editors", return_value=[7]), \
                    mock.patch.object(warm, "again", return_value=0) as again:
                warm.elsewhere(self.args(open=True, private=private, take=True), ["--open"])
                self.assertEqual(again.call_args_list[0], mock.call(["--close", "--take"], self.root / "own"))
                self.assertEqual(again.call_count, 1 + private)
                self.assertFalse(self.note.exists())
            self.write()
            with self.subTest("failed close", private=private), mock.patch.object(warm, "editors", return_value=[7]), \
                    mock.patch.object(warm, "again", return_value=1) as again:
                self.assertEqual(warm.elsewhere(self.args(open=True, private=private), ["--open"]), 1)
                again.assert_called_once()
                self.assertTrue(self.note.exists())

    def test_private_needs_open(self):
        with mock.patch.object(sys, "argv", ["warm", "--private"]), mock.patch.object(sys, "stderr"), \
                self.assertRaises(SystemExit) as stopped:
            warm.main()
        self.assertEqual(stopped.exception.code, 2)


class MapChangeTest(unittest.TestCase):
    def test_mover_requires_the_selected_map(self):
        level = "/MoverExamples/Maps/L_CharacterMovementBasics"
        with mock.patch.object(warm, "connect") as connect, mock.patch.object(time, "sleep"):
            call = connect.return_value.__enter__.return_value
            for name in ("Wrong", "L_CharacterMovementBasics"):
                call.side_effect = [{"status": "stopped"}, {"status": "ok"}, {"status": "playing"},
                                    dict(status="ok", world="new", pawn="Hero", map="UEDPIE_0_" + name)]
                if name == "Wrong":
                    with self.assertRaisesRegex(RuntimeError, "wrong PIE level"):
                        warm.local_start(7, "old", level)
                else:
                    warm.local_start(7, "old", level)
                call.assert_any_call("fixture", command="access_warm_mover")

    def test_local_failure_is_visible_and_only_reads_retry(self):
        with mock.patch.object(warm, "connect") as connect, mock.patch.object(time, "sleep"):
            call = connect.return_value.__enter__.return_value
            call.side_effect = [{"status": "stopped"}, {"status": "ok"}, {"status": "load_failed"},
                                OSError(), {"status": "stopped"}, {"status": "ok"}, {"status": "playing"},
                                dict(status="ok", world="new", pawn="Hero")]
            with self.assertRaisesRegex(RuntimeError, "load_failed"):
                warm.local_start(7, None, "/Game/Variant_Combat/Lvl_Combat")
            warm.local_start(7, None)
            call.side_effect = [{"status": "stopped"}, OSError("lost reply")]
            with self.assertRaisesRegex(OSError, "lost reply"):
                warm.local_start(7, None)

    def test_local_reset_rejects_unknown_level_stale_world_and_refused_stop(self):
        with mock.patch.object(warm, "local_pid", 7), mock.patch.object(warm, "connect") as connect, \
                mock.patch.object(warm, "local_start") as restart:
            with self.assertRaises(ValueError):
                warm.reset(7, "old", "/Game/Other")
            connect.assert_not_called()
            call = connect.return_value.__enter__.return_value
            call.side_effect = [{"status": "playing"}, {"world": "new"}]
            with self.assertRaisesRegex(RuntimeError, "world changed"):
                warm.reset(7, "old")
            call.side_effect = [{"status": "playing"}, {"world": "old"}, {"status": "denied"}]
            with self.assertRaisesRegex(RuntimeError, "denied"):
                warm.reset(7, "old")
            restart.assert_not_called()

    def test_local_stop_keeps_pipe_for_collection_before_start(self):
        with mock.patch.object(warm, "local_pid", 7), mock.patch.object(warm, "connect") as connect, \
                mock.patch.object(warm, "local_start") as restart:
            pipe = connect.return_value
            call = pipe.__enter__.return_value
            call.side_effect = [{"world": "old"}, {"status": "ok"}, {"status": "world_ended"}]
            restart.side_effect = lambda *_: pipe.__exit__.assert_called_once()
            with warm.session(7) as send:
                send("fixture", command="done")
                self.assertEqual(send("collect")["status"], "world_ended")
                restart.assert_not_called()
            self.assertEqual(call.call_args_list[1], mock.call("fixture", command="access_warm_stop"))
            restart.assert_called_once_with(7, "old")

    def test_local_ready_requires_new_pawn_and_expected_map(self):
        with mock.patch.object(warm, "connect") as connect, mock.patch.object(time, "sleep"):
            call = connect.return_value.__enter__.return_value
            for level in ("UEDPIE_0_Lvl_ThirdPerson", "Wrong"):
                row = dict(status="ok", world="new", pawn="Hero", map=level)
                call.side_effect = [{"status": "pending"}, {"status": "stopped"}, {"status": "ok"},
                                    {"status": "playing"}, dict(row, world="old"),
                                    {"status": "playing"}, dict(row, pawn=None), {"status": "playing"}, row]
                if level == "Wrong":
                    with self.assertRaisesRegex(RuntimeError, "wrong PIE level"):
                        warm.local_start(7, "old", "/Game/ThirdPerson/Lvl_ThirdPerson")
                else:
                    warm.local_start(7, "old", "/Game/ThirdPerson/Lvl_ThirdPerson")
                    self.assertEqual(call.call_count, 9)

    def test_scene_requires_matching_readback_only_when_scripting_absent(self):
        level = "/Game/Map"
        missing = RuntimeError("Toolset 'editor_toolset.toolsets.python_scripting.PythonScriptingTools' not found")
        with mock.patch("tests.art_recheck_live.Stock") as factory:
            stock = factory.return_value
            stock.tool.side_effect = [missing, None, level]
            self.assertIs(warm.stop(level), stock)
            scene = "editor_toolset.toolsets.scene.SceneTools"
            stock.tool.assert_has_calls([mock.call(scene, "load_level", level_path=level),
                                         mock.call(scene, "get_current_level")])
            stock.tool.side_effect = [missing, None, "/Game/Old"]
            with self.assertRaisesRegex(SystemExit, "level not loaded"):
                warm.stop(level)
            stock.begin_play.assert_called_once()
            stock.tool.side_effect = RuntimeError("access denied")
            with self.assertRaisesRegex(RuntimeError, "access denied"):
                warm.stop(level)
            self.assertEqual(stock.tool.call_count, 7)


class MatchSelectionTest(unittest.TestCase):
    def test_refuse_before_editor_access(self):
        from tests import match_live
        self.assertEqual(match_live.selected([]), match_live.CHECKS)
        self.assertEqual(match_live.selected(["new_mapping"]), [match_live.new_mapping])
        for suffix in ("", "typo", "new_mapping,typo", "new_mapping,"):
            args = ["warm", "--open", "--engine", "UE", "--project", "host", "pie", "match_live:" + suffix]
            with self.subTest(suffix=suffix), mock.patch.object(sys, "argv", args), mock.patch.object(sys, "stderr"), \
                    mock.patch.object(warm.live, "session"), mock.patch.object(warm, "launch") as launch, \
                    mock.patch.object(match_live, "command") as command:
                with self.assertRaises(SystemExit) as error:
                    warm.main()
                self.assertEqual(error.exception.code, 2)
                launch.assert_not_called()
                with self.assertRaisesRegex(ValueError, "Unknown match_live"):
                    match_live.verify(0, suffix.split(","))
                command.assert_not_called()


@unittest.skipUnless(POWERSHELL, "needs Windows")
class EditorOwnerTest(unittest.TestCase):
    def stand_in(self, *flags):
        """A process with an editor's flags on its command line."""
        command = f'"{sys.executable}" -c "import time; time.sleep(60)" ' + " ".join(flags)
        process = subprocess.Popen(command)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def test_only_the_checkout_that_opened_it_may_use_an_editor(self):
        own = self.stand_in(f'-PawnWireCheckout="{str(warm.ROOT).upper()}"')
        warm.check_owner([own.pid])
        other = self.stand_in('-PawnWireCheckout="C:\\Документи\\other tree"')
        with self.assertRaisesRegex(SystemExit, "Документи.other tree"):
            warm.check_owner([own.pid, other.pid])
        with self.assertRaisesRegex(SystemExit, "unknown checkout"):
            warm.check_owner([self.stand_in().pid])
        other.kill()
        other.wait()
        self.assertIsNone(warm.owner(other.pid))

    def test_another_checkouts_editor_is_never_closed_without_take(self):
        with mock.patch.object(warm, "editors", return_value=[7]), \
                mock.patch.object(warm, "owner", return_value="C:\\other"), \
                mock.patch.object(warm, "close", side_effect=InterruptedError) as close:
            for act in (lambda: warm.launch("engine", "project", True), lambda: warm.editor(0)):
                with self.assertRaisesRegex(SystemExit, "--take"):
                    act()
            close.assert_not_called()
            with self.assertRaises(InterruptedError):    # It got as far as closing it.
                warm.launch("engine", "project", True, take=True)

    def test_no_setup_requires_a_new_launch(self):
        with mock.patch.object(sys, "argv", ["warm", "--no-setup"]), mock.patch.object(sys, "stderr"), \
                self.assertRaises(SystemExit) as stopped:
            warm.main()
        self.assertEqual(stopped.exception.code, 2)
        with tempfile.TemporaryDirectory() as work, mock.patch.object(warm, "FOLDER", Path(work)), \
                mock.patch.object(warm, "editors", return_value=[]), mock.patch.object(warm, "detached") as launch:
            for flag in (False, True):
                with mock.patch.object(Path, "read_text", return_value="Ready PID=123"):
                    self.assertEqual(warm.launch("engine", "host", True, no_setup=flag), 123)
                argv = launch.call_args.args[0]
                self.assertEqual("-NoSetup" in argv, flag)
                self.assertEqual(argv[argv.index("-PythonExe") + 1], sys.executable)

    def test_isolated_worker_keeps_the_interpreter_and_caches(self):
        from tools.rehearsal import Rehearsal
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            local = root / "original"
            for place in ("DerivedDataCache", "Zen/Data"):
                (local / "UnrealEngine/Common" / place).mkdir(parents=True)
            launcher = root / "manager"
            launcher.mkdir()
            (launcher / "py.exe").touch()
            with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(local), "PATH": str(launcher)}):
                before = dict(os.environ)
                env = Rehearsal(root).command_env()
                self.assertEqual(dict(os.environ), before)
                self.assertEqual(env["LOCALAPPDATA"], str(root / "Local"))
                self.assertEqual(env["UV_PYTHON"], sys.executable)
                self.assertNotIn(str(launcher), env["PATH"].split(os.pathsep))
                for name, place in (("UE-LocalDataCachePath", "DerivedDataCache"), ("UE-ZenDataPath", "Zen/Data")):
                    self.assertEqual(env[name], before.get(name.upper(), str(local / "UnrealEngine/Common" / place)))

    def test_readiness_uses_pinned_python_without_a_launcher(self):
        from tools.rehearsal import Rehearsal
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            for folder in ("tools", "cli", "Local"):
                (root / folder).mkdir()
            shutil.copy(warm.ROOT / "tools/Test-PIE.ps1", root / "tools")
            shutil.copy(warm.ROOT / "tools/Get-EngineAssociation.ps1", root / "tools")
            (root / "tools/ReportBlock.ps1").write_text("function Wait-ReportBlock { 'asked about the reports' }")
            (root / "Engine/Build").mkdir(parents=True)
            (root / "Engine/Build/Build.version").write_text('{"MajorVersion":5,"MinorVersion":8,"PatchVersion":4}')
            (root / "WireTest.uproject").write_text('{"EngineAssociation":"5.8"}')
            (root / "pw.cmd").write_text("@echo unexpected>launcher-called.txt\nexit /b 1\n")
            (root / "cli/pw.py").write_text("""import json, os, sys
with open('calls.txt', 'a') as out:
    print(json.dumps([sys.executable, os.environ['LOCALAPPDATA'], sys.argv[3]]), file=out)
print(json.dumps(dict(readiness='ready', pid=123, benchmark_remaining_s=60)))
""")
            env = Rehearsal(root).command_env()
            script = """
function Start-Process { [pscustomobject]@{ Id=123; HasExited=$false } }
& ./tools/Test-PIE.ps1 -EngineRoot . -HostRoot . -Benchmark -PythonExe $env:UV_PYTHON
"""
            run = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                                 cwd=root, env=env, capture_output=True, timeout=30)
            self.assertIn(b"Ready PID=123", run.stdout, run.stderr)
            self.assertIn(b"asked about the reports", run.stdout.split(b"Ready PID")[0])
            self.assertFalse((root / "launcher-called.txt").exists())
            calls = [json.loads(line) for line in (root / "calls.txt").read_text().splitlines()]
            self.assertEqual({c[2] for c in calls}, {"describe", "doctor"})
            for exe, local, _ in calls:
                self.assertEqual((exe, local), (sys.executable, str(root / "Local")))

    def test_take_cannot_run_tests_in_the_other_editor(self):
        for extra in (["surface_live"], ["--close", "surface_live"], ["--close", "--map", "A/B"]):
            with mock.patch.object(sys, "argv", ["warm", "--take", *extra]), \
                    mock.patch.object(sys, "stderr"), self.assertRaises(SystemExit) as stopped:
                warm.main()
            self.assertEqual(stopped.exception.code, 2)

    def test_a_second_launcher_stops_and_a_dead_one_blocks_nothing(self):
        def start():
            """It needs no engine: past the mutex it fails at the missing project."""
            run = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                  str(warm.ROOT / "tools/Start-WarmHost.ps1"), "-EngineRoot", "none",
                                  "-HostRoot", str(Path(work, "none")), "-WaitSeconds", "1"],
                                 capture_output=True, text=True, errors="replace", timeout=60)
            return " ".join((run.stdout + run.stderr).split())

        with tempfile.TemporaryDirectory() as work:
            ready = Path(work, "ready")
            holder = subprocess.Popen(
                [POWERSHELL, "-NoProfile", "-Command",
                 "$m = New-Object Threading.Mutex($false, 'PawnWireTestEditor'); $null = $m.WaitOne(); "
                 f"New-Item '{ready}' | Out-Null; Start-Sleep 60"])
            try:
                deadline = time.monotonic() + 30
                while not ready.exists() and time.monotonic() < deadline:
                    time.sleep(.1)
                self.assertTrue(ready.exists(), "another test editor holds the machine, or the holder did not start")
                self.assertIn("Another test editor", start())
            finally:
                holder.kill()
                holder.wait()
            self.assertIn("WireTest.uproject", start())


if __name__ == "__main__":
    unittest.main()
