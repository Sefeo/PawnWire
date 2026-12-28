# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Installs whose process is killed while Unreal builds, and the next run. See test_install_killed for the shared parts."""
import shutil
import unittest
from unittest.mock import patch

from cli import installer
from tests import test_install_killed as killed
from tests.test_install import ROOT, WINDOWS, snapshot, write

# The update with a staged tree of its own, so that the new version differs from the installed one.
UPDATE = ("import sys; from pathlib import Path; from cli import pw; from tests.test_install_killed import use_staged; "
          "use_staged(Path(sys.argv.pop(1))); sys.exit(pw.main())")


@unittest.skipUnless(WINDOWS, "needs Windows")
class KilledBuildTest(killed.Killed, unittest.TestCase):
    def test_killed_during_the_build(self):
        folder = self.project("build")
        before = snapshot(folder)
        write(folder / "slow.txt", "x")
        self.kill(folder, ROOT / "cli/pw.py", flag=folder / "building.txt")
        (folder / "slow.txt").unlink()
        self.assertEqual(installer.read_manifest(folder)["state"], "writing")
        self.assertTrue((folder / ".claude/skills/pawnwire/SKILL.md").is_file())
        self.recovers(folder, before, self.run_cli)

    def test_what_someone_changed_since_stays_and_the_advice_works(self):
        folder = self.project("changed")
        before = snapshot(folder)
        write(folder / "slow.txt", "x")
        self.kill(folder, ROOT / "cli/pw.py", flag=folder / "building.txt")
        (folder / "slow.txt").unlink()
        changed, added = folder / ".claude/skills/pawnwire/SKILL.md", folder / installer.PLUGIN / "notes.txt"
        write(changed, "my own words")
        write(added, "mine")
        now = snapshot(folder)
        refused = self.run_cli(folder)
        self.assertEqual(refused["reason"], "unfinished_install")
        self.assertEqual(len(refused["problems"]), 1, refused)
        for path in (changed, added):
            self.assertIn(path.relative_to(folder).as_posix(), refused["message"])
        self.assertEqual(snapshot(folder), now)
        for path in (changed, added):       # the printed advice: move them out of the project
            shutil.move(path, self.root / ("kept " + path.name))
        self.recovers(folder, before, self.run_staged)

    def test_killed_during_an_update(self):
        folder, newer = self.project("update"), self.root / "newer"
        write(folder / "Plugins/Mine/Mine.uplugin", '{"Plugins": [{"Name": "PawnWire", "Enabled": true}]}')
        write(folder / "Plugins/Mine/Source/Mine.cpp", "mine")
        self.assertEqual(self.run_staged(folder)["status"], "installed")
        installed = snapshot(folder)
        shutil.copytree(self.staged, newer)
        write(newer / installer.PLUGIN / "Source/PawnWire/PawnWire.Build.cs", "// newer")
        write(newer / installer.CLI / "added.txt", "new")
        write(folder / "stamp.txt", "newer")        # what the new build writes into Binaries
        write(folder / "slow.txt", "x")

        def killed_update():
            self.kill(folder, "-c", UPDATE, newer, flag=folder / "building.txt", name="update")
            self.assertTrue((folder / installer.WORK / "old").is_dir())
            self.assertEqual((folder / installer.CLI / "added.txt").read_text(), "new")

        killed_update()
        (folder / "slow.txt").unlink()
        halfway = snapshot(folder)
        refused = self.run_staged(folder, "--dry-run", name="update", tree=newer)
        self.assertEqual(refused["reason"], "unfinished_install", refused)
        self.assertEqual(snapshot(folder), halfway)

        # A program holds one of the new files: nothing is lost, and the same command finishes the restore.
        with open(folder / installer.CLI / "added.txt", "rb"):
            refused = self.run_staged(folder, name="update", tree=newer)
        self.assertEqual(refused["reason"], "unfinished_install", refused)
        self.assertIn("cannot be put back", refused["message"])
        with patch.object(installer, "running", lambda name: []):
            installer.recover(folder, next(folder.glob("*.uproject")), False, lambda line: None, {})
        cache = ("Intermediate/", "Plugins/Mine/Intermediate/", "stamp.txt")
        same = lambda files: {n: digest for n, digest in files.items() if not n.startswith(cache)}
        self.assertEqual(same(snapshot(folder)), same(installed))

        write(folder / "slow.txt", "x")
        killed_update()
        (folder / "slow.txt").unlink()
        done = self.run_staged(folder, name="update", tree=newer)
        self.assertEqual(done["status"], "updated", done)
        self.assertFalse((folder / "Saved").exists())
        self.assertEqual((folder / "Plugins/Mine/Binaries/Win64/UnrealEditor-Mine.dll").read_text(), "newer")
        record = installer.read_manifest(folder)
        self.assertEqual({n for n, digest in record["files"].items() if installer.digest((folder / n).read_bytes()) != digest}, set())


if __name__ == "__main__":
    unittest.main()
