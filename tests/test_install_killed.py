# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Installs whose process is killed, and the next run. The process and the kill are real, the engine is made up.

These kills come during the copy. They start from one staged tree, because staging starts PowerShell and is covered in
test_install_runs. test_install_killed_build has the kills during the build, with the whole command line.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from cli import installer
from tests.test_install import ROOT, WINDOWS, make_engine, make_project, snapshot, temporary, write

# Stops at one point of the copy, says so and waits to be killed. Arguments: which write, before or after it, the CLI's own.
HELD = '''import os, sys, time
from pathlib import Path
from cli import installer, pw
from tests.test_install_killed import use_staged
number, when, flag = int(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
use_staged(Path(sys.argv[4]))
real, count = os.replace, [0]
def held(source, target):
    count[0] += 1
    if count[0] == number and when == "before":
        data = Path(source).read_bytes()
        Path(source).write_bytes(data[:len(data) // 2])     # as if the disk was still writing
    if count[0] == number + (when == "after"):
        flag.write_text("x")
        time.sleep(60)
    real(source, target)
installer.os.replace = held
sys.argv = ["pw", *sys.argv[5:]]
sys.exit(pw.main())
'''


def use_staged(tree):
    """Skip what starts another program, and copy the staged tree."""
    files = {p.relative_to(tree).as_posix(): installer.digest(p.read_bytes()) for p in installer.own_files(tree)}
    installer.stage = lambda temp, modules, skills, example=None: shutil.copytree(tree, temp) and files
    installer.running = lambda name: []
    installer.check_python = lambda: None


class Killed:
    """What both modules share."""

    @classmethod
    def setUpClass(cls):
        cls.root = temporary(cls)
        cls.engine = make_engine(cls.root / "UE")
        cls.staged = cls.root / "staged"
        installer.stage(cls.staged, "both", [".claude/skills"])
        temp = cls.root / "temp"        # a killed install leaves its staging folder and build log there
        temp.mkdir()
        cls.env = {**os.environ, "UE_SDKS_ROOT": "x", "TEMP": str(temp), "TMP": str(temp)}

    def project(self, name):
        folder = self.root / name
        make_project(folder)
        write(folder / "CLAUDE.md", "x")
        write(folder / ".claude/skills/own/SKILL.md", "mine")
        return folder

    def command(self, folder, *options, name="install"):
        return [name, "--project", str(folder), "--engine", str(self.engine), "--json", *options]

    def run_cli(self, folder, *options):
        done = subprocess.run([sys.executable, str(ROOT / "cli/pw.py"), *self.command(folder, *options)], capture_output=True,
                              text=True, timeout=120, env=self.env)
        self.assertTrue(done.stdout, done.stderr)
        return json.loads(done.stdout)

    def kill(self, folder, *program, flag, name="install"):
        """Start the command, wait until it reaches `flag`, and end it the way a closed terminal does: no cleanup."""
        child = subprocess.Popen([sys.executable, *map(str, program), *self.command(folder, name=name)], cwd=ROOT,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=self.env)
        limit = time.monotonic() + 60
        while not flag.exists() and child.poll() is None and time.monotonic() < limit:
            time.sleep(.05)
        reached = flag.exists() and child.poll() is None
        subprocess.run(["taskkill", "/PID", str(child.pid), "/T", "/F"], capture_output=True)
        child.wait(30)
        self.assertTrue(reached, "it ended before it was killed")
        flag.unlink()

    def run_staged(self, folder, *options, name="install", tree=None):
        code = "import sys; from pathlib import Path; from cli import pw; from tests.test_install_killed import use_staged; " \
               "use_staged(Path(sys.argv.pop(1))); sys.exit(pw.main())"
        command = [sys.executable, "-c", code, str(tree or self.staged), *self.command(folder, *options, name=name)]
        done = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=120, env=self.env)
        self.assertTrue(done.stdout, done.stderr)
        return json.loads(done.stdout)

    def recovers(self, folder, before, run):
        """A dry run changes nothing, and the next install works and leaves no trace of the killed one."""
        now = snapshot(folder)
        plan = run(folder, "--dry-run")
        self.assertEqual((plan["status"], plan["clears_unfinished_install"]), ("planned", True), plan)
        self.assertEqual(snapshot(folder), now)
        done = run(folder)
        self.assertEqual(done["status"], "installed", done)
        after = snapshot(folder)
        self.assertEqual({n for n in after if n.endswith(installer.PART)}, set())
        self.assertEqual({n for n in before if after.get(n) != before[n]}, {next(folder.glob("*.uproject")).name})
        manifest = installer.read_manifest(folder)
        self.assertEqual(manifest["state"], "complete")
        self.assertEqual(json.loads(next(folder.glob("*.uproject")).read_text(encoding="utf-8"))["Plugins"][-1], installer.ENTRY)
        # Its record is good enough to take all of it away again.
        self.assertEqual(installer.take_back(folder, next(folder.glob("*.uproject")), manifest), [])
        self.assertEqual(snapshot(folder), before)


@unittest.skipUnless(WINDOWS, "needs Windows")
class KilledCopyTest(Killed, unittest.TestCase):
    def test_killed_during_the_copy(self):
        """Before the manifest is in place, in the middle of a file, among the guides, and around the .uproject."""
        files = len(installer.own_files(self.staged)) + 2       # with the two records, which are written first
        points = {"first": (1, "before"), "second": (2, "before"), "guides": (files - 5, "after"), "uproject": (files + 1, "before"),
                  "listed": (files + 1, "after")}

        def one(name):
            number, when = points[name]
            folder, flag = self.project(name), self.root / f"{name}.flag"
            before = snapshot(folder)
            self.kill(folder, "-c", HELD, number, when, flag, self.staged, flag=flag)
            self.assertNotEqual(snapshot(folder), before)
            json.loads(next(folder.glob("*.uproject")).read_text(encoding="utf-8"))     # never half a project file
            if name == "first":     # nothing says yet who made the Plugins folder, so it stays, empty
                before["Plugins"] = None
            self.recovers(folder, before, self.run_staged)
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(one, points))

    def test_a_build_that_outlives_its_installer(self):
        folder = self.project("orphan")
        project = next(folder.glob("*.uproject"))
        (folder / installer.PLUGIN).mkdir(parents=True)
        installer.write_manifest(folder, {"format": 1, "state": "writing", "files": {}, "folders": ["Plugins", installer.PLUGIN], "uproject": None})
        line = f'dotnet "UnrealBuildTool.dll" -TargetType=Editor "-Project={project}"'
        with patch.object(installer, "running", lambda name: [(41, 1, line)]), self.assertRaises(installer.Refusal) as caught:
            installer.unfinished(folder, project)
        self.assertEqual(caught.exception.reason, "install_running")


if __name__ == "__main__":
    unittest.main()
