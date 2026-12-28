# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""One checkout holds the test editor. These use real processes, but no Unreal."""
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
                self.assertEqual("-NoSetup" in launch.call_args.args[0], flag)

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
