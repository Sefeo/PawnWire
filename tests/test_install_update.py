# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""`pw update` and `pw uninstall` without Unreal: what is replaced, removed, kept, refused and put back.

The made-up engine of test_install stands for Unreal. Each kind of staged tree is made once and copied, because
staging starts PowerShell. A "new version" is that tree with one changed, one new and one missing file.
"""
import contextlib
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import threading
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

from cli import installer, pw
from tests.test_install import BASH, ENTRY, WINDOWS, make_engine, make_project, snapshot, temporary, write

STAGE = installer.stage
PLUGIN, CLI = installer.PLUGIN, installer.CLI
GUIDE = ".claude/skills/pawnwire/SKILL.md"
CASE_FILES = {"minimal": "jump.pw.json", "car": "drive.pw.json", "combat": "hit.pw.json", "strategy": "select.pw.json"}
ADAPTER = '{"Modules": [{"Name": "Mine"}], "Plugins": [{"Name": "PawnWire", "Enabled": true}]}'


def uproject(folder):
    return next(folder.glob("*.uproject"))


def entry(folder):
    return json.loads(uproject(folder).read_text(encoding="utf-8"))["Plugins"][-1]


def built(folder):
    """What the fake build stamped into the project's editor receipt."""
    return json.loads((folder / "Binaries/Win64/OneEditor.target").read_text(encoding="utf-8"))["Stamp"]


def plugin(folder, name="Mine", descriptor=ADAPTER, built=True):
    """A plugin of the project's own, as an adapter is."""
    write(folder / f"Plugins/{name}/{name}.uplugin", descriptor)
    write(folder / f"Plugins/{name}/Source/{name}/{name}.cpp", "mine")
    if built:
        write(folder / f"Plugins/{name}/Binaries/Win64/UnrealEditor-{name}.dll", "old build")


@unittest.skipUnless(WINDOWS, "needs Windows")
class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.trees, cls.lock, cls.shared = {}, threading.Lock(), temporary(cls)

    def setUp(self):
        self.root = temporary(self)
        self.engine = make_engine(self.root / "UE")
        self.new, self.said = False, []
        store = self.root / "local"
        write(store / "PawnWire/Clips/1/manifest.json", "x" * 2_000_000)
        real = installer.bundle_version
        for name, value in (("running", lambda name: []), ("check_python", lambda: None), ("stage", self.staged),
                            ("bundle_version", lambda: "9.9" if self.new else real()),
                            # The log of a failed build stays for the user, and here goes with the test.
                            ("build_log", lambda temp: self.root / f"pawnwire-build-{temp.name[-8:]}.log"),
                            ("compiler_versions", lambda: [(14, 50, 35732)]), ("sdk_versions", lambda: [(10, 0, 26100)])):
            self.patch(name, value)
        # The launchers start the real Python through `py`. Windows' Python manager looks for it under LOCALAPPDATA, and
        # downloads one when it finds none, so those runs get the real folder back.
        self.real = os.environ.get("LOCALAPPDATA", "")
        # Restoring the entire environment drops unrelated empty Git variables on Windows.
        if "LOCALAPPDATA" in os.environ:
            self.addCleanup(os.environ.__setitem__, "LOCALAPPDATA", self.real)
        else:
            self.addCleanup(os.environ.pop, "LOCALAPPDATA", None)
        os.environ["LOCALAPPDATA"] = str(store)

    def patch(self, name, value):
        patcher = patch.object(installer, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def staged(self, temp, modules, skills, example=None):
        key = (modules, tuple(skills), example)
        with self.lock:
            if key not in self.trees:
                place = self.shared / str(len(self.trees))
                self.trees[key] = place, STAGE(place, modules, skills, example)
        place, files = self.trees[key]
        shutil.copytree(place, temp)
        files = dict(files)
        if self.new:
            changed = {CLI + "/pw": "#!/bin/sh\n# 9.9\n", CLI + "/added.txt": "new in 9.9"}
            if modules != "reader":
                changed[PLUGIN + "/Source/PawnWire/PawnWire.Build.cs"] = "// 9.9"
            if example == "car":
                changed["Plugins/WireCar/WireCar.uplugin"] = '{"Version": 2, "Plugins": [{"Name": "PawnWire"}]}'
            for name, content in changed.items():
                files[name] = hashlib.sha256(write(temp / name, content).read_bytes()).hexdigest()
            for name in [n for n in files if n.endswith("references/clips.md")]:
                del files[name]
                (temp / name).unlink()
        return files

    def project(self, name="Гра One", guides=True):
        folder = self.root / name
        make_project(folder)
        if guides:
            write(folder / "CLAUDE.md", "x")
        return folder

    def command(self, command, folder, **options):
        args = dict(cmd=command, project=str(folder), modules=None if command == "update" else "both", skills="auto",
                    engine=str(self.engine), dry_run=False, json=True, example=None, build_elsewhere=False)
        answer = getattr(installer, command)(Namespace(**{**args, **options}), self.said.append)
        self.assertTrue(installer.text(answer))
        return answer

    def done(self, command, folder, status, **options):
        answer = self.command(command, folder, **options)
        self.assertEqual(answer["status"], status, answer)
        return answer

    def refused(self, reason, command, folder, **options):
        """A refusal writes nothing and says why, in both forms of the answer."""
        before = snapshot(folder)
        answer = self.command(command, folder, **options)
        self.assertEqual((answer["status"], answer.get("reason")), ("refused", reason), answer)
        self.assertIn(f"({reason}): ", installer.text(answer))
        self.assertEqual(snapshot(folder), before)
        return answer["message"]

    def manifest(self, folder):
        return json.loads((folder / installer.MANIFEST).read_text(encoding="utf-8"))

    def files(self, folder, under):
        return {p.relative_to(folder).as_posix(): p.read_text(encoding="utf-8") for p in (folder / under).rglob("*") if p.is_file()}


class UpdateTest(Case):
    def test_it_replaces_what_the_install_listed_and_keeps_what_the_user_changed(self):
        folder = self.project()
        before = snapshot(folder)
        self.done("install", folder, "installed")
        listed = uproject(folder).read_bytes()
        write(folder / GUIDE, "my own words")
        write(folder / CLI / "cli/pw.py", "my own command line")
        write(folder / PLUGIN / "Source/notes.txt", "my notes")
        write(folder / ".claude/skills/pawnwire/mine.md", "my guide")
        self.new = True
        now = snapshot(folder)
        plan = self.done("update", folder, "planned", dry_run=True)
        self.assertEqual(snapshot(folder), now)
        self.assertEqual(plan["uproject"], None)
        self.assertEqual(plan["kept"]["files"], sorted([GUIDE, CLI + "/cli/pw.py", PLUGIN + "/Source/notes.txt"]))
        self.assertIn(".claude/skills/pawnwire/references/clips.md", plan["removed"])
        self.assertIn("to be saved in PawnWireKept first", installer.text(plan))
        self.assertIn("The .uproject does not change.", installer.text(plan))

        done = self.done("update", folder, "updated")
        self.assertNotIn("next", done)    # the adapter question belongs to a first install
        self.assertEqual((done["previous"]["modules"], done["modules"], done["version"]), ("both", "both", "9.9"))
        record = self.manifest(folder)
        self.assertEqual((record["state"], record["version"], record["modules"], record["skills"]),
                         ("complete", "9.9", "both", [".claude/skills"]))
        for name, digest in record["files"].items():
            self.assertEqual(installer.digest((folder / name).read_bytes()), digest, name)
        self.assertEqual((folder / CLI / "added.txt").read_text(), "new in 9.9")
        self.assertFalse((folder / ".claude/skills/pawnwire/references/clips.md").exists())
        self.assertFalse((folder / PLUGIN / "Source/notes.txt").exists(), "the old folder is gone")
        self.assertEqual((folder / ".claude/skills/pawnwire/mine.md").read_text(), "my guide", "not in the way, so it stays")
        self.assertEqual(uproject(folder).read_bytes(), listed)
        self.assertFalse((folder / "Saved").exists())
        kept = folder / done["kept"]["in"]
        self.assertEqual(self.files(kept, "."), {GUIDE: "my own words", CLI + "/cli/pw.py": "my own command line",
                                                 PLUGIN + "/Source/notes.txt": "my notes"})
        self.assertIn(done["kept"]["in"], installer.text(done))
        self.assertIn("Updated: ", installer.text(done))

        gone = self.done("uninstall", folder, "removed")
        self.assertEqual(gone["kept"]["files"], [".claude/skills/pawnwire/mine.md"])
        shutil.rmtree(folder / "PawnWireKept")
        self.assertEqual(snapshot(folder), before)

    def test_it_replaces_the_versions_before_the_first_release(self):
        folder = self.project()
        self.done("install", folder, "installed")
        record = self.manifest(folder)
        del record["files"][PLUGIN + "/LICENSE"]          # which 0.6.0-dev did not have
        (folder / PLUGIN / "LICENSE").unlink()
        (folder / installer.MANIFEST).write_text(json.dumps({**record, "version": "0.6.0-dev"}), encoding="utf-8")
        answer = self.done("update", folder, "updated")
        self.assertEqual(answer["previous"]["version"], "0.6.0-dev")
        self.assertIn("Replaces version 0.6.0-dev", installer.text(answer))
        self.assertEqual(self.manifest(folder)["version"], installer.bundle_version())
        self.assertTrue((folder / PLUGIN / "LICENSE").is_file())

    def test_the_modules_change_and_come_back(self):
        folder = self.project()
        before = snapshot(folder)
        original = uproject(folder).read_bytes()
        self.done("install", folder, "installed", modules="recorder")
        sources = lambda: sorted(p.name for p in (folder / PLUGIN / "Source").iterdir())
        self.assertNotIn("next", self.done("update", folder, "updated", modules="both"))    # nor to new modules
        self.assertEqual(sources(), ["PawnWire", "PawnWireBridge", "PawnWireRecorder"])
        self.done("update", folder, "updated", modules="bridge")
        self.assertEqual(sources(), ["PawnWire", "PawnWireBridge"])
        self.assertEqual(self.done("update", folder, "updated")["modules"], "bridge", "kept without --modules")

        reader = self.done("update", folder, "updated", modules="reader")
        self.assertIn("removed", reader["skills"]["why"])
        self.assertEqual(uproject(folder).read_bytes(), original)
        for name in (PLUGIN + "/Source", PLUGIN + "/Binaries", "Binaries", "Intermediate", ".claude"):
            self.assertFalse((folder / name).exists(), name)
        self.assertEqual(sorted(self.manifest(folder)["files"]), sorted(PLUGIN + n for n in ("/CLI/cli/drafts.py", "/CLI/cli/input_rules.py", "/CLI/cli/pw.py", "/CLI/pw", "/CLI/pw.cmd", "/.gitignore", "/LICENSE")))
        self.assertIn("from the wheel or checkout too", installer.text(reader))

        back = self.done("update", folder, "updated", modules="both")
        self.assertEqual(back["skills"]["folders"], [".claude/skills"], "the choice made at the install")
        self.assertEqual(entry(folder), ENTRY)
        self.assertEqual(json.loads((folder / installer.LOCAL).read_text(encoding="utf-8"))["outputs"], list(installer.OUTPUTS))
        self.done("uninstall", folder, "removed")
        self.assertEqual(snapshot(folder), before)

    def test_no_guides_stays_no_guides(self):
        folder = self.project()
        self.done("install", folder, "installed", modules="reader", skills="none")
        self.assertEqual(self.done("update", folder, "updated", modules="both")["skills"]["folders"], [])

    def broken(self, name):
        """An installed Blueprint project with an adapter, ready for a build of the new version."""
        folder = self.project(name)
        plugin(folder)
        self.done("install", folder, "installed")
        write(folder / "stamp.txt", "new build")
        self.new = True
        return folder

    def as_before(self, folder, before):
        # The project's Intermediate is Unreal's cache and stays as the build left it. The adapter's own cache goes,
        # because it may hold files compiled against the new headers.
        cache = ("Intermediate/", "Plugins/Mine/Intermediate/Build")
        after = {n: digest for n, digest in snapshot(folder).items() if not n.startswith(cache)}
        wanted = {n: digest for n, digest in before.items() if not n.startswith(cache)}
        self.assertEqual({n: (wanted.get(n, "none"), after.get(n, "none")) for n in {*after, *wanted}
                          if wanted.get(n, "none") != after.get(n, "none")}, {})

    def test_a_failed_build_puts_the_previous_version_back(self):
        for name, broken, reason in (("ours", "Plugins\\PawnWire\\Source\\A.cpp", "build_failed"),
                                     ("theirs", "Plugins\\Mine\\Source\\Mine\\Mine.cpp", "adapter_build_failed"),
                                     ("own", "Source\\Game.cpp", "project_build_failed")):
            with self.subTest(name=name):
                folder = self.broken(name)
                write(folder / "break.txt", broken)
                before = snapshot(folder)
                failed = self.done("update", folder, "failed")
                self.assertEqual((failed["reason"], failed["restored"], failed["left"]), (reason, True, []), failed)
                self.assertIn("The previous version is back.", installer.text(failed))
                self.assertIn("Not updated (", installer.text(failed))
                if name == "theirs":
                    self.assertIn("Plugins/Mine uses PawnWire and does not build", failed["message"])
                Path(failed["log"]).unlink()
                self.as_before(folder, before)
                self.assertFalse((folder / "Plugins/Mine/Intermediate/Build").exists(), "it may hold the new headers")
                self.assertEqual(built(folder), "x")
                self.assertEqual((folder / "Plugins/Mine/Binaries/Win64/UnrealEditor-Mine.dll").read_text(), "x")

    def test_a_failed_update_comes_back_when_a_build_folder_is_a_link(self):
        """Its build folder is on another drive, say. The previous version comes back, and what is behind the link stays."""
        import _winapi
        for name, needs in (("project", True), ("project that needs nothing", False), ("adapter", True)):
            with self.subTest(name=name):
                folder, elsewhere = self.project(name), self.root / (name + " elsewhere")
                write(elsewhere / "Build/theirs.obj", "theirs")
                place = folder / "Intermediate"
                if name == "adapter":
                    plugin(folder)
                    place = folder / "Plugins/Mine/Intermediate"
                else:
                    write(folder / "Source/Game/Game.Build.cs", 'Names.Add("PawnWire");' if needs else "x")
                shutil.rmtree(place, ignore_errors=True)
                _winapi.CreateJunction(str(elsewhere), str(place))
                self.new = False
                self.done("install", folder, "installed")
                before = self.manifest(folder)
                write(folder / "break.txt", "Plugins\\PawnWire\\Source\\A.cpp")
                self.new = True
                failed = self.done("update", folder, "failed")
                self.assertEqual((failed["restored"], failed["left"]), (True, []), failed)
                Path(failed["log"]).unlink()
                self.assertEqual(self.manifest(folder), before)
                self.assertFalse((folder / installer.WORK).exists())
                (folder / "break.txt").unlink()
                self.done("update", folder, "updated")
                self.assertEqual((elsewhere / "Build/theirs.obj").read_text(), "theirs")

    def test_a_failed_update_from_the_reader_takes_the_entry_out_again(self):
        folder = self.project()
        self.done("install", folder, "installed", modules="reader")
        before = snapshot(folder)
        write(folder / "break.txt", "Plugins\\PawnWire\\A.cpp")
        failed = self.done("update", folder, "failed", modules="both")
        self.assertEqual((failed["reason"], failed["restored"], failed["left"]), ("build_failed", True, []), failed)
        Path(failed["log"]).unlink()
        self.assertEqual({n: d for n, d in snapshot(folder).items() if not n.startswith("Intermediate") and n != "break.txt"}, before)

    def test_it_builds_again_when_the_build_is_missing(self):
        """Same version, same modules: the live commands send people here when Unreal cannot load the plugin."""
        folder = self.project()
        self.done("install", folder, "installed")
        for missing in (PLUGIN + "/Binaries/Win64/UnrealEditor.modules", "Binaries/Win64/OneEditor.target"):
            with self.subTest(missing=missing):
                (folder / missing).unlink()
                self.done("update", folder, "updated")
                self.assertTrue((folder / missing).is_file())
                self.assertEqual(self.manifest(folder)["state"], "complete")

    def test_it_does_not_read_as_complete_until_it_is(self):
        folder = self.broken("late")
        states, keep = [], installer.keep

        def fail_late(folder, files, move=False):
            states.append(self.manifest(folder)["state"])
            raise OSError("disk full")
        before = snapshot(folder)
        with patch.object(installer, "keep", fail_late):
            failed = self.done("update", folder, "failed")
        self.assertEqual((states, failed["restored"]), (["writing"], True), failed)
        self.as_before(folder, before)

    def test_a_stop_and_a_disk_error_put_it_back_too(self):
        folder = self.broken("stop")
        write(folder / GUIDE, "my own words")
        before = snapshot(folder)
        with patch.object(installer, "check_build", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt) as stop:
            self.command("update", folder, modules="recorder")
        self.assertEqual(stop.exception.left, [])
        self.as_before(folder, before)
        write_whole = installer.write_whole
        full = lambda path, data: (_ for _ in ()).throw(OSError("disk full")) if path.name == "added.txt" else write_whole(path, data)
        with patch.object(installer, "write_whole", full):
            failed = self.done("update", folder, "failed")
        self.assertEqual((failed["reason"], failed["restored"]), ("write_failed", True), failed)
        self.as_before(folder, before)
        # A scanner holds the guide only while it is replaced. Its half-written copy goes too.
        real, held = os.replace, [folder / GUIDE]

        def replace(source, target):
            if target in held:
                held.remove(target)
                raise PermissionError(13, "in use", str(source), 32, str(target))
            real(source, target)
        with patch.object(os, "replace", replace):
            self.assertTrue(self.done("update", folder, "failed")["restored"])
        self.as_before(folder, before)

    def test_an_update_that_stopped_halfway_is_undone_first(self):
        folder = self.broken("killed")
        write(folder / "break.txt", "Plugins\\PawnWire\\A.cpp")
        before = snapshot(folder)
        with patch.object(installer, "restore", lambda *_: []):        # as if nothing ran after the failure
            Path(self.done("update", folder, "failed")["log"]).unlink()
        self.assertTrue((folder / installer.WORK / "old").is_dir())
        for command in ("update", "uninstall", "install"):
            self.assertIn("puts the previous version back", self.refused("unfinished_install", command, folder, dry_run=True))
        with patch.object(installer, "running", lambda name: [(7, 1, None)]):
            self.refused("editor_open", "update", folder)
        line = f'dotnet "UnrealBuildTool.dll" "-Project={next(folder.glob("*.uproject"))}"'
        with patch.object(installer, "running_builds", lambda: [(41, 1, line)]):
            self.refused("install_running", "update", folder)
        (folder / "break.txt").unlink()
        before.pop("break.txt")
        answer = self.command("install", folder)        # any command puts it back before it looks
        self.assertEqual(answer["reason"], "already_installed", answer)
        self.assertIn("Putting the previous version back.", " ".join(self.said))
        self.as_before(folder, before)


class ChangedMeanwhileTest(Case):
    """Files that Unreal, source control or the user changes while an update runs, or after it was killed."""

    def failing(self, command, folder, meanwhile=lambda: None, **options):
        def fail(*_):
            meanwhile()
            raise installer.BuildFailed("no")
        with patch.object(installer, "build", fail):
            return self.done(command, folder, "failed", **options)

    def edit(self, folder, change):
        data = json.loads(uproject(folder).read_text(encoding="utf-8"))
        change(data["Plugins"])
        uproject(folder).write_text(json.dumps(data, indent=1), encoding="utf-8")

    def names(self, folder):
        return [p["Name"] for p in json.loads(uproject(folder).read_text(encoding="utf-8"))["Plugins"]]

    def test_read_only_files_are_replaced_and_put_back(self):
        """Perforce and Git LFS leave files read-only."""
        folder = self.project()
        self.done("install", folder, "installed")
        for path in [*installer.own_files(folder / PLUGIN), folder / GUIDE]:
            path.chmod(stat.S_IREAD)
        words, self.new = (folder / GUIDE).read_bytes(), True
        failed = self.failing("update", folder)
        self.assertEqual((failed["restored"], failed["left"]), (True, []), failed)
        self.assertEqual((folder / GUIDE).read_bytes(), words)
        self.assertFalse(os.access(folder / GUIDE, os.W_OK), "as source control left it")
        self.done("update", folder, "updated")
        (folder / GUIDE).chmod(stat.S_IREAD)
        self.done("uninstall", folder, "removed")

    def test_an_edit_of_the_project_file_survives(self):
        more = lambda folder: self.edit(folder, lambda plugins: plugins.append({"Name": "Mine2", "Enabled": True}))
        first = self.project("first")
        self.failing("install", first, lambda: more(first))
        self.assertEqual(self.names(first), ["Other", "Mine2"])

        folder, real = self.project("reader"), self.staged
        self.done("install", folder, "installed", modules="reader")
        failed = self.failing("update", folder, lambda: more(folder), modules="both")
        self.assertEqual((self.names(folder), failed["restored"]), (["Other", "Mine2"], True), failed)

        # The file gets shorter between the check and the write.
        def stage(*args):
            uproject(folder).write_text(json.dumps(json.loads(uproject(folder).read_text(encoding="utf-8"))), encoding="utf-8")
            return real(*args)
        with patch.object(installer, "stage", stage):
            self.done("update", folder, "updated", modules="both")
        self.assertEqual((self.names(folder), entry(folder)), (["Other", "Mine2", "PawnWire"], ENTRY))
        more(folder)
        self.done("uninstall", folder, "removed")
        self.assertEqual(self.names(folder), ["Other", "Mine2", "Mine2"])

    def test_an_edited_entry_stays_and_the_old_file_is_saved(self):
        folder = self.project()
        self.done("install", folder, "installed", modules="reader")
        old = uproject(folder).read_bytes()
        failed = self.failing("update", folder, lambda: self.edit(folder, lambda plugins: plugins[-1].update(Enabled=False)), modules="both")
        self.assertEqual((entry(folder)["Enabled"], failed["restored"]), (False, True), failed)
        self.assertEqual((folder / failed["saved"]["uproject"]).read_bytes(), old)
        self.assertIn(failed["saved"]["uproject"], installer.text(failed))
        self.assertFalse((folder / "Saved").exists())

    def test_what_changed_after_a_killed_update_is_saved_before_the_old_version_returns(self):
        folder = self.project()
        self.done("install", folder, "installed")
        before, self.new = (folder / CLI / "cli/pw.py").read_bytes(), True
        with patch.object(installer, "restore", lambda *_: []):
            self.failing("update", folder)
        mine = {GUIDE: "my guide", PLUGIN + "/Source/notes.txt": "my notes", CLI + "/cli/pw.py": "my command line"}
        for name, words in mine.items():
            write(folder / name, words)
        plan = self.done("update", folder, "updated")
        self.assertEqual(plan["saved"]["files"], sorted(mine))
        self.assertEqual(self.files(folder / plan["saved"]["in"], "."), mine)
        self.assertIn(plan["saved"]["in"], installer.text(plan))
        self.assertEqual((folder / CLI / "cli/pw.py").read_bytes(), before)
        self.assertEqual(plan["kept"]["files"], [], "nothing else was changed")

    def leave_work(self, path, real=installer.remove_tree):
        """The virus scanner holds the finished rebuild's work folder too. The one of the run before can go."""
        if not (path / "journal.json").is_file() or "in_place" not in (path / "journal.json").read_text(encoding="utf-8"):
            real(path)

    def test_a_file_in_use_is_named_with_the_next_step(self):
        folder, held = self.project(), []
        self.done("install", folder, "installed")
        write(folder / GUIDE, "my own words")
        failed = self.failing("update", folder, lambda: held.append(open(folder / GUIDE, "rb")))
        self.assertEqual((failed["restored"], failed["left"]), (False, [GUIDE]), failed)
        self.assertIn(GUIDE, failed["next"])
        self.assertIn("Then run `pw update` again: it first puts the previous version back.", installer.text(failed))
        refused = self.command("uninstall", folder)
        self.assertEqual((refused["reason"], GUIDE in refused["message"]), ("unfinished_install", True), refused)
        held[0].close()
        done = self.done("uninstall", folder, "removed")
        self.assertEqual((folder / done["kept"]["in"] / GUIDE).read_text(), "my own words")

    def test_an_error_of_windows_has_a_reason_and_a_next_step(self):
        folder, real = self.project(), os.replace
        write(folder / "Plugins/Null/Null.uplugin", '{"Plugins": null}')
        self.done("install", folder, "installed")
        write(folder / GUIDE, "my own words")

        def replace(source, target, code=5):
            if "PawnWireKept" in str(target):
                raise OSError(13, "Access is denied", str(source), code, str(target))
            real(source, target)
        for error, reason in ((5, "write_failed"), (112, "no_space")):
            with patch.object(os, "replace", lambda source, target: replace(source, target, error)):
                failed = self.done("uninstall", folder, "failed")
            self.assertEqual(failed["reason"], reason)
            self.assertIn("run `pw uninstall` again", failed["next"])
            self.assertIn(failed["next"], installer.text(failed))
            self.assertIn(GUIDE, failed["message"])
        with patch.object(os, "replace", lambda source, target: replace(source, target, installer.OTHER_DRIVE)):
            done = self.done("uninstall", folder, "removed")
        self.assertEqual((folder / done["kept"]["in"] / GUIDE).read_text(), "my own words")

    def test_a_linked_folder_on_another_drive_is_named(self):
        folder, real = self.project(), os.rename
        self.done("install", folder, "installed")

        def rename(source, target):
            if Path(target).name == "old":
                raise OSError(18, "different disk drive", str(source), installer.OTHER_DRIVE, str(target))
            real(source, target)
        with patch.object(os, "rename", rename):
            self.assertIn("different drives", self.refused("other_drive", "update", folder))
        self.done("update", folder, "updated")

    def test_a_complete_update_is_not_undone(self):
        """The virus scanner holds the journal of an update that is complete, or Ctrl+C comes just then."""
        folder, real = self.project(), Path.unlink
        self.done("install", folder, "installed")
        self.new = True
        self.patch("RENAME_TRIES", 2)

        def unlink(error):
            def stop(path, *args, **options):
                if path.name == "journal.json":
                    raise error
                return real(path, *args, **options)
            return patch.object(Path, "unlink", stop)
        with unlink(KeyboardInterrupt()), self.assertRaises(KeyboardInterrupt) as stop:
            self.command("update", folder)
        self.assertEqual((stop.exception.finished, stop.exception.left), (True, []))
        self.assertEqual((self.manifest(folder)["version"], self.manifest(folder)["state"]), ("9.9", "complete"))
        with unlink(PermissionError(13, "in use")), patch.object(installer, "remove_tree", lambda path: None):
            self.done("update", folder, "updated")
        self.assertTrue((folder / installer.WORK / "journal.json").is_file())
        self.done("update", folder, "planned", dry_run=True)
        with patch.object(installer, "installed_in", lambda: folder), patch.object(installer, "remove_tree", self.leave_work):
            self.done("update", folder, "rebuilt")
            self.done("update", folder, "planned", dry_run=True)
        self.done("uninstall", folder, "removed")
        self.assertFalse((folder / "Saved").exists())


class BuildFilesTest(Case):
    """Only what the editor's build made goes from a Binaries folder. Unreal keeps no list, so its names decide."""

    def test_which_files_a_build_made(self):
        folder = self.project("Game", guides=False)
        uproject(folder).rename(folder / "Game.uproject")
        place = folder / "Binaries/Win64"
        editor = '{"TargetType": "Editor"}'
        made = {"UnrealEditor-Game.dll": "x", "UnrealEditor-Game.pdb": "x", "UnrealEditor-Game-0001.dll": "x", "UnrealEditor-Game.patch_0.exe": "x",
                "UnrealEditor-Game-Win64-DebugGame.dll": "x", "UnrealEditor-Second.dll": "x", "UnrealEditor.uclasses": "{}",
                "UnrealEditor.modules": '{"Modules": {"Second": "UnrealEditor-Second.dll"}}', "UnrealEditor-Win64-DebugGame.modules": "[]",
                "UnrealEditor.target": editor, "GameEditor.target": editor}
        theirs = {"steam_api64.dll": "x", "UnrealEditor-Theirs.dll": "x", "UnrealEditor-Game.txt": "x", "Game.exe": "x",
                  "Game.target": '{"TargetType": "Game"}', "notes.target": "x", "Deep/UnrealEditor-Game.dll": "x"}
        for name, words in {**made, **theirs}.items():
            write(place / name, words)
        write(folder / "Binaries/ThirdParty/steam.dll", "x")
        names = [p.name for p in installer.build_files(folder)]
        self.assertEqual(sorted(names), sorted(made))
        self.assertGreater(names.index("UnrealEditor.modules"), names.index("UnrealEditor-Second.dll"), "a second run needs its names")
        self.assertEqual({p.relative_to(folder / "Binaries").as_posix() for p in installer.foreign(folder)},
                         {"ThirdParty/steam.dll", *("Win64/" + name for name in theirs)})

    def test_files_of_the_user_stay_when_the_build_goes(self):
        mine = {"Binaries/ThirdParty/steam.dll": "steam", "Binaries/Win64/mine.dll": "mine"}
        for name, command, options, status in (("uninstall", "uninstall", {}, "removed"), ("reader", "update", {"modules": "reader"}, "updated")):
            with self.subTest(name=name):
                folder = self.project(name)
                self.done("install", folder, "installed")
                for path, words in {**mine, PLUGIN + "/Binaries/Win64/notes.txt": "notes"}.items():
                    write(folder / path, words)
                plan = self.done(command, folder, "planned", dry_run=True, **options)
                self.assertEqual(plan["build_folders"], [PLUGIN + "/Binaries", PLUGIN + "/Intermediate", "Binaries", "Intermediate/Build", "Intermediate/Source"])
                self.assertIn(", ".join(plan["build_folders"]), installer.text(plan))
                self.assertIn("did not make these files: Binaries/ThirdParty/steam.dll, Binaries/Win64/mine.dll", installer.text(plan))
                done = self.done(command, folder, status, **options)
                self.assertEqual(self.files(folder, "Binaries"), mine)
                self.assertEqual(self.files(folder / done["kept"]["in"], "."), {PLUGIN + "/Binaries/Win64/notes.txt": "notes"})
                self.assertFalse((folder / "Intermediate").exists())

        folder = self.project("failed install")

        def fail(*_):
            for path, words in {**mine, "Binaries/Win64/UnrealEditor.modules": "{}"}.items():
                write(folder / path, words)
            raise installer.BuildFailed("no")
        with patch.object(installer, "build", fail):
            self.assertTrue(self.done("install", folder, "failed")["undone"])
        self.assertEqual(self.files(folder, "Binaries"), mine)

    def test_files_of_the_user_during_a_failed_update(self):
        folder = self.project()
        plugin(folder)
        write(folder / "Plugins/Mine/Binaries/steam.dll", "old")
        write(folder / "Plugins/Mine/Binaries/Win64/UnrealEditor-Mine.dll", "x")
        self.done("install", folder, "installed")
        write(folder / "stamp.txt", "new")
        real = installer.build

        def fail(*args):
            real(*args)
            for path in ("Plugins/Mine/Binaries/steam.dll", "Plugins/Mine/Binaries/added.dll", "Binaries/added.dll"):
                write(folder / path, "mine")
            raise installer.BuildFailed("no")
        with patch.object(installer, "build", fail):
            failed = self.done("update", folder, "failed")
        self.assertEqual((failed["restored"], failed["saved"]["files"]), (True, ["Plugins/Mine/Binaries/steam.dll"]), failed)
        self.assertEqual(self.files(folder, "Plugins/Mine/Binaries"), {
            "Plugins/Mine/Binaries/steam.dll": "old", "Plugins/Mine/Binaries/added.dll": "mine",
            "Plugins/Mine/Binaries/Win64/UnrealEditor-Mine.dll": "x"})
        self.assertEqual((built(folder), (folder / "Binaries/added.dll").read_text()), ("x", "mine"))
        self.assertEqual((folder / failed["saved"]["in"] / "Plugins/Mine/Binaries/steam.dll").read_text(), "mine")


class StopTest(Case):
    def stopped(self, command, folder, **options):
        """Ctrl+C on the command line: exit code 130 and one line that says where things stand."""
        args = dict(cmd=command, project=str(folder), modules=None if command == "update" else "both", skills="auto",
                    engine=str(self.engine), dry_run=False, json=True, example=None, build_elsewhere=False)
        said = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", write_through=True)
        with contextlib.redirect_stderr(said):
            self.assertEqual(installer.run(Namespace(**{**args, **options})), 130)
        return said.buffer.getvalue().decode("utf-8").strip()

    def test_ctrl_c_says_what_is_left(self):
        folder = self.project()
        before = snapshot(folder)
        with patch.object(installer, "check_build", side_effect=KeyboardInterrupt):
            self.assertEqual(self.stopped("install", folder), "Stopped. Everything this run wrote was taken away again.")
        self.assertEqual({n for n in snapshot(folder) if not n.startswith(("Binaries", "Intermediate"))}, set(before))
        self.done("install", folder, "installed")
        with patch.object(installer, "check_build", side_effect=KeyboardInterrupt):
            self.assertEqual(self.stopped("update", folder), "Stopped. The previous version is back.")
        with patch.object(installer, "take_back", side_effect=KeyboardInterrupt):
            self.assertEqual(self.stopped("uninstall", folder), "Stopped. Run `pw uninstall` again to finish.")
        self.done("uninstall", folder, "removed")

    def test_a_build_that_never_ends_is_stopped(self):
        folder = self.project()
        self.done("install", folder, "installed")
        write(folder / "slow.txt", "x")
        self.patch("BUILD_LIMIT_S", 5)
        failed = self.done("update", folder, "failed")
        self.assertEqual((failed["reason"], failed["restored"]), ("build_failed", True), failed)
        self.assertIn("The build did not end within", failed["message"])
        Path(failed["log"]).unlink()


class LauncherTest(Case):
    """The installed pw.cmd and pw, run for real. They are inside the folder that the removal deletes."""

    def launch(self, folder, shell, *words):
        if shell == "script":       # another batch file that calls pw.cmd
            write(folder.parent / "caller.cmd", f'@echo off\r\ncall {CLI.replace("/", chr(92))}\\pw.cmd %*\r\n'
                  "echo goes on %errorlevel%\r\n")
        command = {"script": ["cmd", "/d", "/c", "..\\caller.cmd"],
                   "cmd": ["cmd", "/d", "/c", CLI.replace("/", "\\") + "\\pw.cmd"],
                   "powershell": ["powershell", "-NoProfile", "-Command", f"& ./{CLI}/pw.cmd @args; exit $LASTEXITCODE"],
                   "bash": [BASH, "-c", f'./{CLI}/pw "$@"', "bash"]}[shell]
        if shell == "powershell":      # -Command takes its words as text
            command = [*command[:-1], f"& ./{CLI}/pw.cmd {' '.join(words)}; exit $LASTEXITCODE"]
            words = ()
        done = subprocess.run([*command, *words], cwd=folder, capture_output=True, timeout=120,
                              env={**os.environ, "LOCALAPPDATA": self.real, "PYTHON_MANAGER_AUTOMATIC_INSTALL": "false"})
        return done.returncode, done.stdout.decode("utf-8", "replace"), done.stderr.decode("utf-8", "replace")

    def without_editors(self, folder):
        """The installed copy lists the real programs, and an editor of another project can be open on this machine."""
        source = folder / CLI / "cli/installer.py"
        source.write_bytes(source.read_bytes() + b"\nrunning = lambda name: []\n")
        record = self.manifest(folder)
        record["files"][CLI + "/cli/installer.py"] = installer.digest((source).read_bytes())
        installer.write_json(folder / installer.MANIFEST, record)

    def test_the_removal_runs_from_a_copy_outside_the_project(self):
        """Python would get through without one today. A module imported after the removal started would not."""
        folder, ran = self.project(), []

        def inspect(command):
            script = Path(command[1])
            ran.append((script.is_file(), script.is_relative_to(folder), command[2:]))
            return subprocess.CompletedProcess(command, 7)
        args = Namespace(cmd="uninstall", project=None, dry_run=True, json=True)
        with patch.object(installer, "installed_in", lambda: folder), patch.object(installer, "ROOT", installer.ROOT), \
                patch.object(installer.subprocess, "run", inspect), \
                patch.object(installer.sys, "stdout", io.TextIOWrapper(io.BytesIO())), \
                patch.object(installer.sys, "stderr", io.TextIOWrapper(io.BytesIO())):
            self.assertEqual(installer.run(args), 7)
        self.assertEqual(ran, [(True, False, ["uninstall", "--project", str(folder), "--dry-run", "--json"])])

    def test_the_installed_command_keeps_to_its_own_project(self):
        import _winapi
        one, two, three = (self.project(name) for name in ("One", "Two", "Three"))
        self.done("install", one, "installed")
        self.without_editors(one)
        _winapi.CreateJunction(str(one / PLUGIN), str(write(two / "Plugins/x", "x").parent / "PawnWire"))
        _winapi.CreateJunction(str(one / "Plugins"), str(three / "Plugins"))

        def typed(home, here):
            done = subprocess.run([sys.executable, str(home / CLI / "cli/pw.py"), "uninstall", "--dry-run", "--json"], cwd=here,
                                  capture_output=True, encoding="utf-8", timeout=60)
            return json.loads(done.stdout)
        refused = typed(one, two)
        self.assertEqual(refused["reason"], "other_project", refused)
        self.assertIn("--project", refused["message"])
        self.assertIn("is a link to", typed(two, two)["message"])
        for home, here in ((one, one), (one, self.root), (three, three)):       # a linked Plugins folder is the project's own
            answer = typed(home, here)
            self.assertEqual((answer["status"], answer.get("project")), ("planned", str(uproject(home))), answer)

    def test_the_installed_command_removes_itself(self):
        for shell in ("cmd", "powershell", "script", *(["bash"] if BASH else [])):
            with self.subTest(shell=shell):
                folder = self.project(f"Гра {shell}")
                before = snapshot(folder)
                self.done("install", folder, "installed")
                self.without_editors(folder)
                engine = f"'{self.engine}'" if shell == "powershell" else str(self.engine)
                code, out, err = self.launch(folder, shell, "update", "--engine", engine, "--dry-run", "--json")
                answer = json.loads(out.splitlines()[0])
                self.assertEqual((code, answer["status"], answer["rebuild"]), (0, "planned", True), out + err)
                code, out, err = self.launch(folder, shell, "uninstall", "--dry-run", "--json")
                self.assertEqual((code, json.loads(out.splitlines()[0])["status"], err), (0, "planned", ""), out + err)
                code, out, err = self.launch(folder, shell, "uninstall", "--json")
                self.assertEqual((code, err), (0, ""), out + err)
                first, *rest = out.splitlines()
                self.assertEqual(json.loads(first)["status"], "removed", out)
                self.assertEqual(rest, ["goes on 0"] if shell == "script" else [], "a script that called it goes on")
                self.assertEqual(snapshot(folder), before)


class UninstallTest(Case):
    def test_the_build_goes_although_unreal_had_started_there(self):
        """A start alone leaves a cache in Intermediate/Build, so that folder is not the sign of an earlier build."""
        folder = self.project()
        write(folder / "Intermediate/Build/XmlConfigCache.bin", "written at a start")
        before = snapshot(folder)
        self.done("install", folder, "installed")
        self.done("uninstall", folder, "removed")
        self.assertEqual(snapshot(folder), before)

    def test_it_removes_what_was_installed_and_says_what_stays(self):
        folder = self.project()
        before = snapshot(folder)
        self.done("install", folder, "installed")
        write(folder / GUIDE, "my own words")
        write(folder / PLUGIN / "notes.txt", "mine")
        now = snapshot(folder)
        plan = self.done("uninstall", folder, "planned", dry_run=True)
        self.assertEqual(snapshot(folder), now)
        self.assertEqual(plan["kept"]["files"], [GUIDE, PLUGIN + "/notes.txt"])
        self.assertIn(CLI + "/pw.cmd", plan["remove"])
        for words in ("Files to remove", "Clips are not encrypted", "(2.0 MB)", "Nothing there was deleted", "Dry run"):
            self.assertIn(words, installer.text(plan))
        self.assertEqual(plan["recordings"]["bytes"], 2_000_000)

        gone = self.done("uninstall", folder, "removed")
        self.assertFalse(gone["unfinished"])
        kept = folder / gone["kept"]["in"]
        self.assertEqual(self.files(kept, "."), {GUIDE: "my own words", PLUGIN + "/notes.txt": "mine"})
        self.assertEqual((self.root / "local/PawnWire/Clips/1/manifest.json").stat().st_size, 2_000_000)
        shutil.rmtree(folder / "PawnWireKept")
        self.assertEqual(snapshot(folder), before)
        self.assertIn("pw install", self.refused("not_installed", "uninstall", folder))

    def test_a_removal_that_could_not_finish_is_finished_later(self):
        folder = self.project()
        before = snapshot(folder)
        self.done("install", folder, "installed")
        real = installer.unlink

        def held(path):
            if path.name == "pw.py":
                raise PermissionError(path)
            real(path)
        with patch.object(installer, "unlink", held):
            failed = self.done("uninstall", folder, "failed")
        self.assertEqual((failed["reason"], failed["left"]), ("remove_failed", [CLI + "/cli/pw.py"]), failed)
        self.assertIn("Could not take away", installer.text(failed))
        record = self.manifest(folder)
        self.assertEqual((record["state"], record["removing"]), ("writing", True), "the live commands must not call it whole")
        self.assertIn("pw uninstall", self.refused("unfinished_install", "update", folder))
        self.assertTrue(self.done("uninstall", folder, "removed")["unfinished"])
        self.assertEqual(snapshot(folder), before)

    def test_it_also_removes_an_unfinished_install(self):
        folder = self.project()
        before = snapshot(folder)
        (folder / PLUGIN).mkdir(parents=True)
        self.assertIn("pw install", self.refused("unfinished_install", "update", folder))
        self.done("uninstall", folder, "removed")
        before["Plugins"] = None        # nothing says who made it
        self.assertEqual(snapshot(folder), before)

    def test_plugins_that_need_it_are_named_first(self):
        folder = self.project()
        self.done("install", folder, "installed")
        plugin(folder)
        plugin(folder, "Odd", '{"Plugins": [{"Name": "PawnWire"},]')        # Python cannot read it
        plugin(folder, "Free", '{"Modules": []}')
        plugin(folder, "Off", ADAPTER)
        project = uproject(folder)
        data = json.loads(project.read_text(encoding="utf-8"))
        data["Plugins"].append({"Name": "Off", "Enabled": False})
        write(project, json.dumps(data))
        write(folder / "Source/Game/Game.Build.cs", 'PrivateDependencyModuleNames.Add("PawnWire");')
        for command, options in (("uninstall", {}), ("update", {"modules": "reader"})):
            message = self.refused("plugins_need_pawnwire", command, folder, **options)
            self.assertIn("Plugins/Mine, Plugins/Odd, Source/Game/Game.Build.cs.", message)
        self.assertEqual(self.done("update", folder, "updated")["adapters"], [], "the project's build takes them along")

    def test_another_plugin_keeps_the_projects_build(self):
        for name, built, stays in (("source only", False, False), ("built", True, True)):
            with self.subTest(name=name):
                folder = self.project(name, guides=False)
                self.done("install", folder, "installed", modules="recorder")
                plugin(folder, "Free", '{"Modules": []}', built)
                gone = self.done("uninstall", folder, "removed")
                self.assertEqual((folder / "Binaries/Win64/OneEditor.target").exists(), stays)
                self.assertEqual((folder / "Intermediate/Build/Win64/Shared.pch").exists(), stays)
                if stays:
                    self.assertEqual(gone["build_files_kept"]["folders"], list(installer.OUTPUTS))
                    self.assertIn("Free", gone["build_files_kept"]["because"])
                    self.assertIn("stay, because these plugins have built files too: Free.", installer.text(gone))
                    self.assertTrue((folder / "Plugins/Free/Binaries/Win64/UnrealEditor-Free.dll").is_file())
                else:
                    self.assertNotIn("build_files_kept", gone)

    def test_a_failed_install_beside_another_plugin(self):
        """Its own files are taken back. The project's build goes only when no other plugin has built anything."""
        for name, earlier, project_built, stays in (("its build is there", True, True, True),
                                                    ("copied in built", True, False, True), ("source only", False, False, True)):
            with self.subTest(name=name):
                folder = self.project(name, guides=False)
                plugin(folder, built=earlier)
                if project_built:
                    write(folder / "Binaries/Win64/OneEditor.target", "theirs")
                write(folder / "break.txt", "Plugins\\PawnWire\\A.cpp")
                write(folder / "stamp.txt", "theirs")       # the fake build writes its outputs even when it fails
                before = snapshot(folder)
                failed = self.done("install", folder, "failed", modules="recorder")
                Path(failed["log"]).unlink()
                after = snapshot(folder)
                # The build rewrites the receipt, as Unreal would. Only the last line below is about it.
                same = [n for n in before if not n.startswith("Plugins/Mine/") and n != "Binaries/Win64/OneEditor.target"]
                self.assertEqual({n: after.get(n) for n in same}, {n: before[n] for n in same})
                self.assertNotIn(PLUGIN, after)
                # The fake build compiled the other plugin too, so it now has files that may need the project's.
                self.assertEqual("Binaries/Win64/OneEditor.target" in after, stays)

    def test_a_reader_is_removed_without_looking_for_an_editor(self):
        folder = self.project()
        before = snapshot(folder)
        self.done("install", folder, "installed", modules="reader")
        with patch.object(installer, "running", lambda name: [(7, 1, None)]):
            self.done("uninstall", folder, "removed")
        self.assertEqual(snapshot(folder), before)


class RefusalTest(Case):
    def test_a_path_that_the_build_script_would_change(self):
        for name in ("100%", "a%OS%b", "a^b", "wow!"):
            with self.subTest(name=name):
                folder = self.project(name)
                for dry_run in (True, False):
                    self.assertIn("Rename or move the folder", self.refused("path_characters", "install", folder, dry_run=dry_run))
        self.assertEqual(self.done("install", folder, "installed", build_elsewhere=True)["warnings"][0][:8], "PawnWire")
        self.done("install", self.project("reader 100%"), "installed", modules="reader")
        self.refused("path_characters", "install", self.project("One"), engine=str(make_engine(self.root / "UE^5")))

    def test_update_and_uninstall_refuse_and_write_nothing(self):
        def nothing(folder):
            pass

        def theirs(folder):
            write(folder / "Plugins/PawnWire/notes.txt", "mine")

        def listed(folder):
            project = next(folder.glob("*.uproject"))
            write(project, '{"Plugins": [{"Name": "PawnWire", "Enabled": true}]}')

        for reason, prepare in (("not_installed", nothing), ("folder_not_ours", theirs)):
            for command in ("update", "uninstall"):
                with self.subTest(reason=reason, command=command):
                    folder = self.project(f"{reason} {command}")
                    prepare(folder)
                    self.refused(reason, command, folder)
        folder = self.project("listed")
        listed(folder)
        self.assertIn("still lists PawnWire", self.refused("not_installed", "uninstall", folder))
        empty = self.root / "empty"
        empty.mkdir()
        for command in ("update", "uninstall"):
            self.refused("no_project", command, empty)

    def test_what_stops_an_installed_one(self):
        folder = self.project()
        self.done("install", folder, "installed")
        project = uproject(folder)
        message = self.refused("already_installed", "install", folder, modules="recorder")
        for command in ("`pw update`", "`pw update --modules both`", "`pw uninstall`", "modules: both"):
            self.assertIn(command, message)

        running = patch.object(installer, "running", lambda name: [(7, 1, None)])
        for command in ("update", "uninstall"):
            with self.subTest(command=command):
                with running:
                    self.refused("editor_open", command, folder)
                with installer.one_at_a_time(project):
                    self.refused("install_running", command, folder)
                with open(folder / PLUGIN / "PawnWire.uplugin"):
                    self.assertIn("Nothing was changed", self.refused("in_use", command, folder))
        self.assertFalse((folder / "Saved").exists())

        old = make_engine(self.root / "old", (5, 6, 1))
        self.refused("engine_version", "update", folder, engine=str(old))
        with patch.object(installer.shutil, "disk_usage", lambda path: Namespace(free=1 << 20)):
            self.refused("no_space", "update", folder)
        with patch.object(installer, "compiler_versions", lambda: []):
            self.refused("no_compiler", "update", folder)
        with patch.object(installer, "ROOT", self.root):
            self.refused("not_a_bundle", "update", folder)
        write(folder / "Source/Game.cpp", "x")
        self.refused("blueprint_only", "update", folder, build_elsewhere=True)
        shutil.rmtree(folder / "Source")
        with patch.object(installer.tempfile, "gettempdir", lambda: str(self.root / "Ж")), \
                patch.dict(os.environ, {"PUBLIC": "", "ProgramData": ""}), \
                patch.object(installer, "one_at_a_time", lambda project: contextlib.nullcontext()):
            self.refused("no_plain_folder", "update", folder, build_elsewhere=True)

        project.chmod(0o444)
        self.addCleanup(project.chmod, 0o666)
        self.refused("project_read_only", "uninstall", folder)
        self.refused("project_read_only", "update", folder, modules="reader")
        self.done("update", folder, "updated")        # the entry is right, so the file is not written

    def test_a_guide_folder_of_the_users_is_not_taken(self):
        folder = self.project()
        self.done("install", folder, "installed", modules="reader")
        write(folder / GUIDE, "mine")
        self.refused("folder_not_ours", "update", folder, modules="both")


class LeftoverTest(Case):
    def test_an_unfinished_install_that_cannot_be_cleared(self):
        folder = self.project()
        held = write(folder / PLUGIN / "a.txt", "half")
        installer.write_manifest(folder, {"format": 1, "state": "writing", "folders": ["Plugins", PLUGIN], "uproject": None,
                                          "files": {PLUGIN + "/a.txt": installer.digest((held).read_bytes())}})
        plan = self.done("install", folder, "planned", dry_run=True)
        self.assertIn("The install clears it away first.", installer.text(plan))
        with open(held, "rb"):
            refused = self.command("install", folder)
        self.assertEqual((refused["status"], refused["reason"]), ("refused", "unfinished_install"), refused)
        self.assertIn(f"these files cannot be removed: {PLUGIN}/a.txt", refused["message"])
        self.done("install", folder, "installed")


class ExampleTest(Case):
    def test_a_recorder_has_no_live_commands_to_run_the_case_with(self):
        done = self.done("install", self.project(), "installed", modules="recorder", example="car")
        self.assertNotIn("case", done)

    def test_each_example_is_copied_listed_and_removed(self):
        for name, (source, destination) in installer.EXAMPLES.items():
            with self.subTest(name=name):
                folder = self.project(name, guides=False)
                write(folder / ".pawnwire/adapters/own.json", '{"version": 1, "name": "game.own"}')
                before = snapshot(folder)
                files = installer.example_files(name)
                self.assertTrue(files)
                plan = self.done("install", folder, "planned", example=name, dry_run=True)
                self.assertLessEqual(set(files), set(plan["files"]))
                self.assertEqual(snapshot(folder), before)
                done = self.done("install", folder, "installed", example=name)
                record = self.manifest(folder)
                for path, origin in files.items():
                    self.assertEqual(record["files"][path], installer.digest((origin).read_bytes()))
                    self.assertEqual((folder / path).read_bytes(), origin.read_bytes())
                self.assertIn(f"Example {name}: {destination}.", installer.text(done))
                case = f".pawnwire/cases/{CASE_FILES[name]}"        # an adapter alone shows nothing
                self.assertIn(case, files)
                setup = " --allow-setup" if name == "combat" else ""
                self.assertEqual(done["case"]["command"], f"./Plugins/PawnWire/CLI/pw case {case}{setup}")
                for words in (done["case"]["command"], done["case"]["map"]):
                    self.assertIn(words, installer.text(done))
                self.assertEqual("-PawnWireSetup" in installer.text(done), name == "combat")
                self.assertEqual("IA_Jump" in installer.text(done), name == "minimal")
                gone = self.done("uninstall", folder, "removed")        # its own adapter plugin does not refuse
                self.assertEqual(gone["kept"]["files"], [])
                self.assertEqual(snapshot(folder), before)

    def test_an_update_keeps_the_users_adapter_and_a_reader_takes_the_example_away(self):
        folder = self.project()
        before = snapshot(folder)
        self.done("install", folder, "installed", example="car")
        own = "Plugins/WireCar/Source/WireCar/Private/WireCar.cpp"
        write(folder / own, "my own adapter")
        write(folder / "Plugins/WireCar/Source/WireCar/Private/More.cpp", "more of mine")
        write(folder / ".pawnwire/cases/drive.pw.json", "my own case")
        self.new = True
        done = self.done("update", folder, "updated")
        self.assertEqual((done["example"], (folder / own).read_text()), ("car", "my own adapter"))
        self.assertLessEqual({own, ".pawnwire/cases/drive.pw.json"}, set(done["unchanged"]))
        self.assertIn("stay as they are", installer.text(done))
        self.assertIn('"Version": 2', (folder / "Plugins/WireCar/WireCar.uplugin").read_text())

        reader = self.done("update", folder, "updated", modules="reader")
        self.assertIsNone(reader["example"])
        self.assertFalse((folder / "Plugins/WireCar/WireCar.uplugin").exists())
        self.assertFalse((folder / "Plugins/WireCar").exists())
        kept = folder / reader["kept"]["in"]
        self.assertEqual(self.files(kept, "."), {own: "my own adapter", ".pawnwire/cases/drive.pw.json": "my own case",
                                                 "Plugins/WireCar/Source/WireCar/Private/More.cpp": "more of mine"})
        self.done("uninstall", folder, "removed")
        shutil.rmtree(folder / "PawnWireKept")
        self.assertEqual(snapshot(folder), before)

    def test_a_dry_run_says_what_happens_to_the_build_folders(self):
        """An example is a plugin with built files, and it goes too. Another plugin's files keep the project's build."""
        for command, options, status in (("uninstall", {}, "removed"), ("update", {"modules": "reader"}, "updated")):
            for other in (False, True):
                with self.subTest(command=command, other=other):
                    folder = self.project(f"{command} {other}")
                    self.done("install", folder, "installed", example="car")
                    if other:
                        plugin(folder, "Free", '{"Modules": []}')
                    plan = self.done(command, folder, "planned", dry_run=True, **options)
                    real = self.done(command, folder, status, **options)
                    self.assertEqual("build_files_kept" in plan, other, plan)
                    self.assertEqual((folder / "Binaries").exists(), other)
                    if other:
                        self.assertTrue(plan["build_files_kept"]["because"].endswith(": Free"), plan)
                        if command == "uninstall":    # An update says it only in its plan.
                            self.assertEqual(plan["build_files_kept"], real["build_files_kept"])

    def test_an_example_never_writes_over_anything(self):
        def car(folder):
            write(folder / "Plugins/WireCar/notes.txt", "mine")

        def elsewhere(folder):
            write(folder / "Plugins/Games/WireCar/WireCar.uplugin", "{}")

        def file(folder):
            write(folder / ".pawnwire/adapters/jump.json", "mine")

        def name(folder):
            write(folder / ".pawnwire/adapters/broken.json", "{")
            write(folder / ".pawnwire/adapters/mine.json", '{"version": 1, "name": "demo.jump"}')

        def nothing(folder):
            pass

        def case(folder):
            write(folder / ".pawnwire/cases/drive.pw.json", "mine")

        for reason, prepare, options in (("folder_not_ours", car, {"example": "car"}),
                                         ("folder_not_ours", elsewhere, {"example": "car"}),
                                         ("folder_not_ours", file, {"example": "minimal"}),
                                         ("folder_not_ours", case, {"example": "car"}),
                                         ("adapter_name_taken", name, {"example": "minimal"}),
                                         ("example_needs_plugin", nothing, {"example": "car", "modules": "reader"})):
            with self.subTest(prepare=prepare.__name__):
                folder = self.project(prepare.__name__)
                prepare(folder)
                self.refused(reason, "install", folder, **options)
        with patch.object(installer, "example_files", lambda name: {}):
            self.refused("not_a_bundle", "install", self.project("gone"), example="car")


class LiveCommandsTest(Case):
    """The live commands read an install's files to say why they find no session. They must accept a whole one."""

    def verdict(self, folder):
        with patch.object(pw, "plugin_root", lambda: folder / PLUGIN):
            found = pw.not_loadable()
            return str(found).split(":")[0] if found else "recorder_only" if pw.recorder_only() else "whole"

    def test_what_install_update_and_uninstall_leave(self):
        folder = self.project(guides=False)
        self.done("install", folder, "installed", modules="recorder")
        self.assertEqual(self.verdict(folder), "recorder_only")
        self.done("update", folder, "updated", modules="both")
        self.assertEqual(self.verdict(folder), "whole")
        for missing in (PLUGIN + "/Binaries/Win64/UnrealEditor.modules", "Binaries/Win64/OneEditor.target"):
            with self.subTest(missing=missing):
                (folder / missing).unlink()
                self.assertEqual(self.verdict(folder), "plugin_not_built")
                self.done("update", folder, "updated")
                self.assertEqual(self.verdict(folder), "whole")
        real = installer.unlink

        def held(path):
            if path.name == "pw.py":
                raise PermissionError(path)
            real(path)
        with patch.object(installer, "unlink", held):
            self.done("uninstall", folder, "failed")
        self.assertEqual(self.verdict(folder), "install_incomplete")

    def test_the_copied_build_needs_no_receipt(self):
        folder = self.project("Мої ігри", guides=False)
        self.done("install", folder, "installed", build_elsewhere=True)
        self.assertFalse((folder / "Binaries").exists())
        self.assertEqual(self.verdict(folder), "whole")


class ElsewhereTest(Case):
    def test_adapters_are_named_only_when_the_build_left_them_out(self):
        header = PLUGIN + "/Source/PawnWire/Public/PawnWireAdapter.h"
        staged, number = self.staged, []

        def with_number(temp, modules, skills, example=None):
            files = staged(temp, modules, skills, example)
            if number:
                content = f"#define PAWNWIRE_ADAPTER_VERSION {number[0]}\n"
                files[header] = hashlib.sha256(write(temp / header, content).read_bytes()).hexdigest()
            return files
        self.patch("stage", with_number)
        for elsewhere in (True, False):
            with self.subTest(elsewhere=elsewhere):
                number.clear()
                folder = self.project(f"Ігри {elsewhere}", guides=False)
                plugin(folder)
                self.done("install", folder, "installed", build_elsewhere=elsewhere)
                self.assertEqual(self.done("update", folder, "updated")["adapters"], [], "the same header")
                number.append(2)
                updated = self.done("update", folder, "updated")
                self.assertEqual(updated["adapters"], ["Plugins/Mine"] if elsewhere else [])
                self.assertEqual("did not include these: Plugins/Mine" in installer.text(updated), elsewhere)
                self.assertEqual(self.done("update", folder, "updated")["adapters"], [], "the number is the same again")


    def test_the_copied_build(self):
        folder = self.project("Мої ігри", guides=False)
        before = snapshot(folder)
        plan = self.done("install", folder, "planned", build_elsewhere=True, dry_run=True)
        self.assertIn("-Project=<temporary folder>/PawnWireBuild.uproject", plan["build"])
        done = self.done("install", folder, "installed", build_elsewhere=True, example="car")
        self.assertIn('no "Optional"', done["warnings"][0])
        without = {k: v for k, v in ENTRY.items() if k != "Optional"}
        self.assertEqual(entry(folder), without)
        self.assertTrue((folder / PLUGIN / "Binaries/Win64/UnrealEditor.modules").is_file())
        self.assertTrue((folder / "Plugins/WireCar/Binaries/Win64/UnrealEditor-WireCar.dll").is_file())
        for name in (*installer.OUTPUTS, PLUGIN + "/Intermediate"):
            self.assertFalse((folder / name).exists(), "nothing is built in this folder: " + name)
        self.assertTrue(self.manifest(folder)["copied"])

        updated = self.done("update", folder, "updated")        # without the option: the same way again
        self.assertEqual((entry(folder), updated["uproject"]), (without, None))
        self.assertFalse((folder / "Intermediate").exists())
        self.done("uninstall", folder, "removed")
        self.assertEqual(snapshot(folder), before)

    def test_an_update_can_change_to_it(self):
        folder = self.project()
        self.done("install", folder, "installed")
        done = self.done("update", folder, "updated", build_elsewhere=True)
        self.assertNotIn("Optional", entry(folder))
        self.assertIsNotNone(done["uproject"])


if __name__ == "__main__":
    unittest.main()
