# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""`pw update` from the installed copy, a project that went through Git, and the smaller guards of update and uninstall."""
import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from cli import installer
from tests.test_install import ENTRY, make_engine, snapshot, write
from tests.test_install_update import CLI, GUIDE, PLUGIN, Case, built, entry, plugin


def without_builds(folder):
    """No Binaries and no Intermediate anywhere, as after a Git clone."""
    for path in [p for p in folder.rglob("*") if p.name in ("Binaries", "Intermediate")]:
        shutil.rmtree(path, ignore_errors=True)


def line_ends(folder, names, end):
    """Give these files the other line end, as Git can. Return how many changed."""
    changed = 0
    for name in names:
        data = (folder / name).read_bytes()
        turned = data.replace(b"\r\n", b"\n").replace(b"\n", end)
        (folder / name).write_bytes(turned)
        changed += turned != data
    return changed


def sources(folder, without=("Binaries", "Intermediate")):
    return {n: d for n, d in snapshot(folder).items() if not set(n.split("/")) & set(without)}


class RebuildTest(Case):
    def installed(self, folder, **options):
        self.done("install", folder, "installed", **options)
        return self.manifest(folder)

    def here(self, folder):
        """The command line that the project holds."""
        return patch.object(installer, "installed_in", lambda: folder)

    def rebuild(self, folder, status, **options):
        with self.here(folder):
            return self.done("update", folder, status, **options)

    def test_retarget_cannot_reuse_old_dlls_after_empty_success(self):
        target = make_engine(self.root / "older", (5, 8, 4))
        for copied in (False, True):
            with self.subTest(copied=copied):
                folder = self.project(f"retarget {copied}")
                self.installed(folder, build_elsewhere=copied)
                project = next(folder.glob("*.uproject"))
                descriptor = json.loads(project.read_text(encoding="utf-8-sig"))
                write(project, json.dumps({**descriptor, "EngineAssociation": "5.8"}))
                write(folder / PLUGIN / "Binaries/Win64/Keep.dll", "mine")
                before = snapshot(folder)
                with patch.object(installer, "build", return_value="14.50.35732") as build:
                    failed = self.rebuild(folder, "failed", engine=str(target))
                build.assert_called_once()
                self.assertEqual((failed["reason"], failed["restored"], failed["left"]), ("build_failed", True, []))
                self.assertEqual(snapshot(folder), before)
                self.rebuild(folder, "rebuilt", engine=str(target))
                self.assertEqual((folder / PLUGIN / "Binaries/Win64/Keep.dll").read_text(), "mine")

    def test_only_a_known_matching_engine_can_keep_incremental_outputs(self):
        folder = self.project()
        self.installed(folder)
        with patch.object(installer, "build", return_value="14.50.35732"):
            self.rebuild(folder, "rebuilt")
            (folder / installer.LOCAL).unlink()
            before = snapshot(folder)
            failed = self.rebuild(folder, "failed")
            self.assertTrue(failed["restored"])
            self.assertEqual(snapshot(folder), before)

    def test_teammate_retargets_after_clone(self):
        folder = self.project()
        self.installed(folder)
        without_builds(folder)
        (folder / installer.LOCAL).unlink()
        project = next(folder.glob("*.uproject"))
        descriptor = json.loads(project.read_text(encoding="utf-8-sig"))
        descriptor["EngineAssociation"] = "5.8"
        write(project, json.dumps(descriptor))
        before = snapshot(folder)
        target = make_engine(self.root / "older", (5, 8, 4))
        with self.here(folder):
            self.refused("engine_version", "update", folder)
        self.assertEqual(snapshot(folder), before)
        done = self.rebuild(folder, "rebuilt", engine=str(target))
        self.assertEqual(done["engine"]["version"], "5.8.4")
        self.assertNotIn("engine", self.manifest(folder))
        local = json.loads((folder / installer.LOCAL).read_text(encoding="utf-8"))
        self.assertEqual(local["engine"], "5.8.4")
        self.assertEqual(project.read_bytes(), json.dumps(descriptor).encode())

    def test_it_builds_what_is_there_after_a_clone(self):
        folder = self.project()
        before = snapshot(folder)
        record = self.installed(folder)
        without_builds(folder)
        self.assertTrue(line_ends(folder, record["files"], b"\n"))
        write(folder / PLUGIN / "mine.txt", "my notes")
        write(folder / GUIDE, "my own words")
        write(folder / "stamp.txt", "y")
        kept = sources(folder)
        plan = self.rebuild(folder, "planned", dry_run=True)
        self.assertTrue(plan["build"])
        self.assertIn("Dry run: nothing was written.", installer.text(plan))
        self.assertEqual(sources(folder, ()), kept)

        done = self.rebuild(folder, "rebuilt")
        self.assertNotIn("next", done)
        self.assertIn("None of them changed.", installer.text(done))
        self.assertEqual(built(folder), "y")
        self.assertTrue((folder / PLUGIN / "Binaries/Win64/UnrealEditor.modules").is_file())
        now = sources(folder)
        self.assertEqual([n for n in {*now, *kept} if now.get(n, "none") != kept.get(n, "none") and n != installer.LOCAL], [])
        self.assertEqual((self.manifest(folder)["files"], self.manifest(folder)["state"]), (record["files"], "complete"))
        self.assertFalse((folder / installer.WORK).exists())

        gone = self.done("uninstall", folder, "removed")        # the build of the rebuild goes with the rest
        self.assertEqual(gone["kept"]["files"], sorted([GUIDE, PLUGIN + "/mine.txt"]))
        shutil.rmtree(folder / "PawnWireKept")
        (folder / "stamp.txt").unlink()
        self.assertEqual(snapshot(folder), before)

    def test_a_build_folder_that_the_rebuild_made_goes_with_the_uninstall(self):
        folder = self.project()
        write(folder / "Binaries/Win64/old.txt", "there before")      # so the install records no build folder of its own
        self.installed(folder)
        without_builds(folder)
        self.rebuild(folder, "rebuilt")
        self.done("uninstall", folder, "removed")
        self.assertFalse((folder / "Binaries").exists())

    def test_a_teammates_rebuild_changes_nothing_that_git_sees(self):
        folder = self.project()
        ignored = "Binaries/\nIntermediate/\nSaved/\n*.txt\n"
        write(folder / ".gitignore", ignored)
        self.installed(folder)
        git = lambda *args, at=folder: subprocess.run(["git", "-c", "core.autocrlf=false", "-c", "user.email=test@example.invalid", "-c",
                                                       "user.name=test", *args], cwd=at, capture_output=True, text=True, check=True).stdout
        git("init")
        git("add", ".")
        git("commit", "-m", "with PawnWire")
        self.assertNotIn(installer.LOCAL, git("ls-files"))
        for name, before in (("clean", ()), ("built", ("Binaries",))):
            with self.subTest(name):
                clone = self.root / name
                git("clone", str(folder), str(clone), at=self.root)
                for place in before:
                    write(clone / place / "Win64/theirs.txt", "there before")
                self.rebuild(clone, "rebuilt")
                self.assertEqual(git("status", "--porcelain", at=clone), "")
                self.rebuild(clone, "rebuilt")
                self.done("uninstall", clone, "removed")
                self.assertEqual((clone / "Binaries").exists(), bool(before), "only what this computer's build made goes")
                self.assertFalse((clone / PLUGIN).exists())

    def test_git_sees_no_build_files_after_an_install_or_an_update(self):
        folder = self.project()
        own = "/Binaries/\n/Intermediate/\nSaved/\n"       # the project's own file, for its own build
        write(folder / ".gitignore", own)
        git = lambda *args: subprocess.run(["git", "-c", "core.autocrlf=false", "-c", "user.email=test@example.invalid", "-c",
                                            "user.name=test", *args], cwd=folder, capture_output=True, text=True, check=True).stdout
        git("init")
        git("add", ".")
        git("commit", "-m", "before PawnWire")
        seen = lambda: [line for line in git("status", "--porcelain", "--untracked-files=all").splitlines()
                        if any(name in line for name in ("Binaries", "Intermediate", "__pycache__"))]
        self.installed(folder)
        write(folder / CLI / "cli/__pycache__/pw.pyc", "what running the command line leaves")
        self.assertEqual(seen(), [])
        self.assertEqual((folder / ".gitignore").read_text(), own)

        # An install from before this had one line in the plugin's file.
        old = "/install.local.json\n"
        write(folder / PLUGIN / ".gitignore", old)
        record = self.manifest(folder)
        record["files"][PLUGIN + "/.gitignore"] = installer.digest(old.encode())
        write(folder / installer.MANIFEST, json.dumps(record))
        self.assertNotEqual(seen(), [])
        self.new = True
        done = self.done("update", folder, "updated")
        self.assertFalse((done.get("kept") or {}).get("files"), "an unchanged old file is not the user's own")
        write(folder / CLI / "cli/__pycache__/pw.pyc", "and again")
        self.assertEqual(seen(), [])
        self.assertEqual((folder / ".gitignore").read_text(), own)

    def test_a_record_from_before_still_says_what_the_build_made(self):
        folder = self.project()
        self.installed(folder)
        local = json.loads((folder / installer.LOCAL).read_text(encoding="utf-8"))
        self.assertIn("Binaries", local["outputs"])
        (folder / installer.LOCAL).unlink()
        (folder / installer.MANIFEST).write_text(json.dumps({**self.manifest(folder), **local}), encoding="utf-8")
        self.done("uninstall", folder, "removed")
        self.assertFalse((folder / "Binaries").exists())

    def test_a_failed_build_leaves_the_files_as_they_were(self):
        for name, broken, reason, cloned in (
                ("built", "Plugins\\PawnWire\\Source\\A.cpp", "build_failed", False),
                ("cloned", "Plugins\\PawnWire\\Source\\A.cpp", "build_failed", True),
                ("theirs", "Plugins\\Mine\\Source\\Mine\\Mine.cpp", "adapter_build_failed", False)):
            with self.subTest(name=name):
                folder = self.project(name)
                plugin(folder)
                self.installed(folder)
                if cloned:
                    without_builds(folder)
                write(folder / "stamp.txt", "y")
                write(folder / "break.txt", broken)
                ignored = () if cloned else ("Intermediate",)      # a cache that was there stays as the build left it
                before = sources(folder, ignored)
                failed = self.rebuild(folder, "failed")
                self.assertEqual((failed["reason"], failed["restored"], failed["left"]), (reason, True, []), failed)
                self.assertIn("The files are as they were before.", installer.text(failed))
                Path(failed["log"]).unlink()
                self.assertEqual(sources(folder, ignored), before)

    def test_a_stopped_build_is_undone_at_once_or_by_the_next_run(self):
        folder = self.project()
        self.installed(folder)
        write(folder / "stamp.txt", "y")
        with patch.object(installer, "check_build", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt) as stop:
            self.rebuild(folder, "rebuilt")
        self.assertEqual((stop.exception.left, built(folder)), ([], "x"))

        with patch.object(installer, "check_build", side_effect=OSError), patch.object(installer, "restore", lambda *a: []):
            Path(self.rebuild(folder, "failed")["log"]).unlink()        # as if the process had been killed
        self.assertEqual(built(folder), "y")
        with self.here(folder):
            self.assertIn("stopped halfway", self.refused("unfinished_install", "update", folder, dry_run=True))
        write(folder / "break.txt", "Plugins\\PawnWire\\A.cpp")
        Path(self.rebuild(folder, "failed")["log"]).unlink()
        self.assertIn("An update stopped halfway. Putting the previous version back.", self.said)
        self.assertEqual((built(folder), self.manifest(folder)["state"]), ("x", "complete"))
        self.assertFalse((folder / installer.WORK).exists())

    def test_only_what_is_installed_can_be_built(self):
        folder = self.project()
        self.installed(folder)
        with self.here(folder):
            for options in ({"modules": "bridge"}, {"modules": "reader"}, {"build_elsewhere": True}):
                self.assertIn("release wheel or a checkout", self.refused("not_a_bundle", "update", folder, **options))
        self.rebuild(folder, "planned", modules="both", dry_run=True)

    def test_a_copied_build_is_built_the_same_way(self):
        folder = self.project("Мої ігри", guides=False)
        self.installed(folder, build_elsewhere=True)
        without_builds(folder)
        self.rebuild(folder, "rebuilt")
        self.assertEqual(entry(folder), {k: v for k, v in ENTRY.items() if k != "Optional"})
        self.assertTrue((folder / PLUGIN / "Binaries/Win64/UnrealEditor.modules").is_file())
        self.assertFalse((folder / "Binaries").exists())


class GitTest(Case):
    def test_other_line_ends_are_not_the_users_changes(self):
        for name, end in (("lf", b"\n"), ("crlf", b"\r\n")):
            with self.subTest(name=name):
                folder = self.project(name)
                before = snapshot(folder)
                self.done("install", folder, "installed", example="car")
                self.assertTrue(line_ends(folder, self.manifest(folder)["files"], end))
                plan = self.done("update", folder, "planned", dry_run=True)
                self.assertEqual((plan["kept"]["files"], plan["unchanged"]), ([], []))
                write(folder / GUIDE, (folder / GUIDE).read_bytes() + b"my line" + end)        # a change still counts
                self.assertEqual(self.done("uninstall", folder, "removed")["kept"]["files"], [GUIDE])
                shutil.rmtree(folder / "PawnWireKept")
                self.assertEqual(snapshot(folder), before)


class GuardTest(Case):
    def installed(self):
        folder = self.project()
        self.done("install", folder, "installed")
        return folder

    def test_the_space_for_what_an_update_copies_is_asked_for(self):
        folder = self.installed()
        write(folder / "Binaries/Win64/big.bin", "x" * 3_000_000)
        usage = shutil.disk_usage(folder)
        with patch.object(installer.shutil, "disk_usage", lambda path: usage._replace(free=installer.SPACE + 1_000_000)):
            self.assertIn("MB free", self.refused("no_space", "update", folder))
            with patch.object(installer, "installed_in", lambda: folder):
                self.assertIn("MB free", self.refused("no_space", "update", folder))

    def test_a_copy_that_fails_leaves_nothing_behind(self):
        folder, copytree = self.installed(), shutil.copytree

        def full(source, target, *args, **options):
            if Path(target).is_relative_to(folder / installer.WORK):
                Path(target).mkdir(parents=True)
                raise OSError("disk full")
            return copytree(source, target, *args, **options)
        before = snapshot(folder)
        with patch.object(installer.shutil, "copytree", full):
            for here in (None, folder):
                with self.subTest(installed=bool(here)), patch.object(installer, "installed_in", lambda: here):
                    failed = self.done("update", folder, "failed")
                    self.assertEqual((failed["reason"], failed["restored"], failed["left"]), ("write_failed", True, []))
                    self.assertEqual(snapshot(folder), before)

    def test_a_folder_that_is_held_when_it_is_renamed_back(self):
        rename = os.rename

        def holds(times):
            left = [times]

            def function(source, target):
                if Path(source).name.endswith(installer.PART) and left[0]:
                    left[0] -= 1
                    raise PermissionError(13, "Access is denied")
                rename(source, target)
            return function
        folder = self.installed()
        with patch.object(installer.time, "sleep", lambda seconds: None):
            with patch.object(installer.os, "rename", holds(1000)):
                answer = self.command("uninstall", folder)
            self.assertEqual((answer["status"], answer["reason"]), ("refused", "in_use"), answer)
            moved = installer.part(folder / PLUGIN)
            for words in (str(folder / PLUGIN), moved.name, "rename the folder to PawnWire", "Nothing was removed."):
                self.assertIn(words, answer["message"])
            self.assertTrue((moved / "install.json").is_file())
            rename(moved, folder / PLUGIN)
            with patch.object(installer.os, "rename", holds(3)):        # a virus scanner lets go again
                self.done("uninstall", folder, "removed")
        self.assertFalse((folder / CLI).exists())


if __name__ == "__main__":
    unittest.main()
