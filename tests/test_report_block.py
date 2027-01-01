# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
from pathlib import Path
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from tests import report_block

ROOT = Path(__file__).resolve().parents[1]


def source(name):
    return (ROOT / name).read_text("utf-8-sig")

FLAGS = ("$ReportBlock", "report_block.FLAGS", "report_block.watched(", "report_block.run(")
PROOF = ("Assert-ReportBlock $log", "Wait-ReportBlock $", "Watch-ReportBlock $", "report_block.require_blocked(",
         "report_block.wait_blocked(", "report_block.watched(", "report_block.run(")
# Everything in tools/ and tests/ that names the editor's program and starts it, or something which does.
LAUNCHERS = {
    "tests/art_faults_live.py", "tests/exit_trial.py", "tests/installed_suite.py", "tests/interruption_trial.py", "tests/long_run.py",
    "tests/lyra_live.py", "tests/recorder_blocks.py", "tests/recorder_pawns.py", "tests/recovery_trial.py",
    "tests/suite_parent_loss.py", "tests/suite_trial.py", "tests/suite_workshop.py", "tools/Measure-Baseline.ps1",
    "tools/Measure-PeerTrial.ps1", "tools/Measure-Rendered.ps1", "tools/Show-InterruptedPanel.ps1",
    "tools/Start-TestHost.ps1", "tools/Test-ClipPanel.ps1", "tools/Test-PIE.ps1",
    "tools/Test-Profiles.ps1", "tools/Test-Recorder.ps1", "tools/Test-Shipping.ps1", "tools/Test-Writer.ps1",
    "tools/rehearsal.py"}
# These only look for a running editor.
OTHERS = {"tests/art_cost.py", "tests/warm.py"}
STARTS = re.compile(r"UnrealEditor(-Cmd)?\.exe|RunUAT\.bat|\"suite\", str\(cases\)|suite\.launch\(")


def unprotected(text):
    return [kind for kind, words in (("flags", FLAGS), ("proof", PROOF)) if not any(word in text for word in words)]


class ReportBlock(unittest.TestCase):
    def test_every_launcher_is_known_and_protected(self):
        found = {path.relative_to(ROOT).as_posix() for folder, kind in (("tools", "*.ps1"), ("tools", "*.py"), ("tests", "*.py"))
                 for path in (ROOT / folder).glob(kind)
                 if not path.name.startswith("test_") and STARTS.search(path.read_text("utf-8-sig"))}
        self.assertEqual(found, LAUNCHERS | OTHERS, "a new file which starts an editor needs the report block")
        for name in sorted(LAUNCHERS):
            text = source(name)
            self.assertEqual(unprotected(text), [], name)
            self.assertEqual(unprotected(re.sub("|".join(map(re.escape, FLAGS + PROOF)), "", text)), ["flags", "proof"])

    @unittest.skipUnless(os.name == "nt", "Windows PowerShell")
    def test_the_reporters_own_copy(self):
        def saved(reports="false", usage="false"):
            return "".join(f"<{name}>{value}</{name}>\n" for name, value in
                           (("SendUnattendedBugReports", reports), ("SendUsageData", usage)) if value is not None)
        cases = [saved(), saved("true"), saved(usage="true"), saved("True"), saved(None), saved(usage=None), saved(""),
                 saved() + saved("true"), "", None, saved()]
        with tempfile.TemporaryDirectory() as folder:
            for number, text in enumerate(cases, 1):
                if text is not None:
                    Path(folder, f"UECrashContext-{number}.xml").write_text(text)
            os.utime(Path(folder, f"UECrashContext-{len(cases)}.xml"), (time.time() - 3600,) * 2)
            done = subprocess.run(report_block.shell(
                f"1..{len(cases)} | ForEach-Object {{ \"$_=$(Get-ReportProblem $_ (Get-Date).AddMinutes(-5) '{folder}')\" }}"),
                capture_output=True, text=True, timeout=60)
        said = [line.split("=", 1)[1] for line in done.stdout.splitlines()]
        self.assertEqual(len(said), len(cases), done.stderr)
        self.assertEqual(said[0], "")
        for number, problem in enumerate(said[1:], 2):
            self.assertTrue(problem, f"case {number} passed")
        self.assertIn("there is no", said[9])
        self.assertIn("earlier editor", said[10])

    @unittest.skipUnless(os.name == "nt", "Windows PowerShell")
    def test_waiting_ends_only_with_a_proof(self):
        # A stand-in process: its settings count once a module it loads is there.
        with tempfile.TemporaryDirectory() as folder, \
                subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]) as child:
            try:
                path = Path(folder, f"UECrashContext-{child.pid}.xml")
                def wait(ready, seconds=3):
                    return subprocess.run(report_block.shell(
                        f"Wait-ReportBlock (Get-Process -Id {child.pid}) {seconds} '{folder}' '{ready}'"),
                        capture_output=True, text=True, timeout=60)
                good = "<SendUnattendedBugReports>false</SendUnattendedBugReports><SendUsageData>false</SendUsageData>"
                path.write_text(good)
                self.assertEqual(wait("^ntdll").returncode, 0)
                early = wait("^UnrealEditor-NullDrv")
                self.assertTrue(early.returncode and "get far enough" in " ".join(early.stderr.split()), early.stderr)
                path.write_text(good.replace("false", "true"))
                allowed = wait("^ntdll")
                self.assertTrue(allowed.returncode and "not proven off" in " ".join(allowed.stderr.split()), allowed.stderr)
                self.assertIsNone(child.poll(), "it must not be killed")
            finally:
                child.kill()

    @unittest.skipUnless(os.name == "nt", "Windows PowerShell")
    def test_an_editor_of_another_program_is_found(self):
        # A Python under the editor's name, in a folder of its own. It loads a system library under the module's name.
        good = "<SendUnattendedBugReports>false</SendUnattendedBugReports><SendUsageData>false</SendUsageData>"
        code = "import ctypes, sys, time; sys.argv[2] and ctypes.WinDLL(sys.argv[2]); time.sleep(float(sys.argv[3]))"
        children, watches = [], []
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            exe, module = home / "UnrealEditor-Cmd.exe", home / "UnrealEditor-NullDrv.dll"
            shutil.copy(Path(sys.base_prefix, "python.exe"), exe)
            for library in Path(sys.base_prefix).glob("*.dll"):
                shutil.copy(library, home)
            shutil.copy(Path(os.environ["SystemRoot"], "System32/version.dll"), module)
            # The one without the module leaves by itself, or the watch would wait for minutes.
            cases = (("proven", module, 60, good, 0), ("allowed", module, 60, good.replace("false", "true", 1), 1),
                     ("early", "", 12, good, 1))
            try:
                for name, loads, seconds, text, _ in cases:
                    temp = home / name
                    temp.mkdir()
                    project = temp / "Game.uproject"
                    child = subprocess.Popen([exe, "-c", code, str(project), str(loads), str(seconds)],
                                             env=dict(os.environ, PYTHONHOME=sys.base_prefix))
                    children.append(child)
                    (temp / f"UECrashContext-{child.pid}.xml").write_text(text)
                    watches.append(subprocess.Popen(report_block.shell(f"Watch-ReportBlock '{project.as_posix()}' 30"),
                                                    env=dict(os.environ, TEMP=str(temp), TMP=str(temp)),
                                                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True))
                for (name, _, _, _, code), watch, child in zip(cases, watches, children):
                    said = " ".join(watch.communicate(timeout=60)[1].split())
                    self.assertEqual(watch.returncode, code, f"{name}: {said}")
                    self.assertTrue(not code or "not proven off for editor" in said, f"{name}: {said}")
                    if name != "early":
                        self.assertIsNone(child.poll(), "it must not be stopped")
            finally:
                for process in children + watches:
                    if process.poll() is None:
                        process.kill()
                    process.wait(15)
                    if process.stderr:
                        process.stderr.close()

    def test_a_watched_program_gets_the_flags(self):
        name = "UE-CmdLineArgs"
        for code in (0, 1):
            with patch.dict(os.environ), patch.object(report_block.subprocess, "Popen") as popen:
                os.environ.pop(name, None)
                popen.return_value.wait.return_value = code
                popen.return_value.poll.return_value = code
                block = report_block.watched("C:/Game.uproject")
                with block if not code else self.assertRaisesRegex(RuntimeError, "not proven off"):
                    if code:
                        with block:
                            pass
                    else:
                        self.assertEqual(os.environ[name].split(), report_block.FLAGS)
                self.assertNotIn(name, os.environ)

    def test_only_the_exact_line_counts(self):
        report_block.require_blocked("[time] LogTemp: Display: " + report_block.LINE + "\n", "log")
        for text in ("", report_block.LINE.replace("reporter_reports=false", "reporter_reports=true"),
                     report_block.LINE.replace("usage=false", "usage=unset", 1),
                     report_block.LINE + "\n" + report_block.LINE):
            with self.assertRaises(RuntimeError):
                report_block.require_blocked(text, "log")

    def test_both_shells_pass_the_same_flags(self):
        script = source("tools/ReportBlock.ps1")
        self.assertEqual(re.findall(r"^    '(-ini:.*)'$", script, re.M), report_block.FLAGS)
        self.assertIn(f"$ReportLine = '{report_block.LINE}'", script)

    def test_trial_launchers_pass_and_check(self):
        for name in ("tests/exit_trial.py", "tests/recovery_trial.py", "tests/interruption_trial.py"):
            text = source(name)
            self.assertIn("*report_block.FLAGS", text, name)
            self.assertIn("report_block.require_blocked", text, name)
        for name in ("tools/Test-ClipPanel.ps1", "tools/Show-InterruptedPanel.ps1"):
            text = source(name)
            self.assertIn("$ReportBlock\n", text.replace("\r\n", "\n"), name)
            self.assertIn("Assert-ReportBlock $log", text, name)
        self.assertIn("$ReportBlock\n", source("tools/Start-TestHost.ps1").replace("\r\n", "\n"))

    def test_kills_follow_the_reporter(self):
        exit_trial = source("tests/exit_trial.py")
        self.assertLess(exit_trial.index("end_reporter(child.pid)"), exit_trial.index("child.kill()"))
        for name in ("tests/recovery_trial.py", "tests/interruption_trial.py"):
            text = source(name)
            self.assertEqual(text.count("child.kill()"), 1, name)
            self.assertLess(text.index("end_reporter(child.pid, starting=True)"), text.index("child.kill()"), name)
        suite = source("tests/installed_suite.py")
        self.assertLess(suite.index("report_block.end_reporter(pid)"), suite.index("process.kill()"))


if __name__ == "__main__":
    unittest.main()
