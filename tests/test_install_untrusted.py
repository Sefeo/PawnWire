# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""A project that came from someone else: its install records, its links and the programs in its folder. No Unreal."""
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from cli import installer
from tests.test_install import WINDOWS, snapshot, temporary, write
from tests import test_install_update as shared
from tests.test_install_update import ADAPTER, CLI, GUIDE, PLUGIN, uproject


class Untrusted(shared.Case):
    """Records and links in a project that came from someone else. Nothing outside the project may change."""
    def setUp(self):
        super().setUp()
        self.outside = self.root / "outside"
        write(self.outside / "mine.txt", "mine")
        for name in ("Binaries/mine.dll", "Intermediate/Build/mine.obj", "pawnwire/mine.md"):
            write(self.outside / name, "mine")
        self.mine = snapshot(self.outside)

    def link(self, place, target=None):
        import _winapi
        _winapi.CreateJunction(str(target or self.outside), str(place))

    def installed(self, name="One", **options):
        folder = self.project(name)
        self.done("install", folder, "installed", **options)
        return folder

    def record(self, folder, **changes):
        found = {**self.manifest(folder), **changes}
        (folder / installer.MANIFEST).write_text(json.dumps(found), encoding="utf-8")

    def untouched(self):
        self.assertEqual(snapshot(self.outside), self.mine)

    def test_installed_rebuild_refuses_linked_outputs_before_backup(self):
        for part in ("Binaries", "Binaries/Win64", "Binaries/Win64/UnrealEditor.modules"):
            with self.subTest(part=part):
                folder = self.installed(part.split("/")[-1])
                place = folder / PLUGIN / part
                if place.is_dir():
                    shutil.rmtree(place)
                else:
                    place.unlink()
                self.link(place)
                with patch.object(installer, "installed_in", return_value=folder), \
                        patch.object(installer, "set_aside") as backup, patch.object(installer, "build") as build:
                    for dry in (True, False):
                        self.refused("folder_not_ours", "update", folder, dry_run=dry)
                    backup.assert_not_called()
                    build.assert_not_called()
                self.assertTrue(installer.linked(place))
                self.untouched()

    def test_an_unfinished_update_undoes_only_what_an_update_writes(self):
        folder = self.installed()
        whole = {"in_place": True, "new": [], "folders": [], "saved": [], "adapters": [], "absent": []}
        away = str(self.outside)
        for change in ({"new": ["../outside/mine.txt"]}, {"new": ["..\\outside\\mine.txt"]}, {"new": [away + "\\mine.txt"]},
                       {"new": ["One.uproject"]}, {"absent": ["../outside"]}, {"absent": [away]}, {"absent": ["Content"]},
                       {"absent": ["."]}, {"saved": ["../outside/Binaries"]}, {"adapters": ["../outside"]},
                       {"folders": ["../outside"]}, {"new": [7]}, {"new": None}, {"absent": "Binaries"}):
            with self.subTest(change):
                write(folder / installer.WORK / "journal.json", json.dumps({**whole, **change}))
                for command in ("install", "update", "uninstall"):
                    self.assertIn("did not write it", self.refused("unfinished_install", command, folder))
                self.untouched()
        write(folder / installer.WORK / "journal.json", "{")
        self.refused("unfinished_install", "uninstall", folder)

    def test_an_unfinished_update_does_not_go_through_a_link(self):
        folder = self.installed()
        self.link(folder / "link")
        write(folder / ".git/config", "[core]")
        whole = {"in_place": True, "new": [], "folders": [], "saved": [], "adapters": [], "absent": []}
        for change, copy in (({"absent": ["link/Binaries"]}, None), ({"saved": ["link/Binaries"]}, None), ({"adapters": ["link"]}, None),
                             ({"new": ["link/pawnwire/mine.md"]}, None), ({"folders": ["link/pawnwire"]}, None),
                             ({}, "link/new.cmd"), ({}, ".git/config")):
            with self.subTest(change or copy):
                write(folder / installer.WORK / "journal.json", json.dumps({**whole, **change}))
                if copy:
                    write(folder / installer.WORK / "files" / copy, "theirs")
                self.assertIn("did not write it", self.refused("unfinished_install", "uninstall", folder))
                self.untouched()
                shutil.rmtree(folder / installer.WORK)
        # Below a folder that is ours, the user can have made the link since. It is left alone, and the rest goes on.
        self.link(folder / CLI / "link")
        write(folder / installer.WORK / "journal.json", json.dumps({**whole, "new": [CLI + "/link/mine.txt", CLI + "/pw"]}))
        self.done("uninstall", folder, "removed")
        self.untouched()

    def test_a_record_names_only_what_an_install_writes(self):
        folder = self.installed()
        mark = installer.digest(b"mine")
        write(folder / "Source/One.cpp", "mine")
        self.link(folder / "link")
        good = self.manifest(folder)
        files = lambda name: {"files": {**good["files"], name: mark}}
        for change in (files("../outside/mine.txt"), files("..\\outside\\mine.txt"), files(str(self.outside / "mine.txt")),
                       files("Source/One.cpp"), files("Plugins/PawnWire/../../Source/One.cpp"),
                       files("Plugins/PawnWire/..\\..\\Source\\One.cpp"), files("Plugins/PawnWire/..\\..\\link\\mine.txt"),
                       files("link/pawnwire/mine.md"), {"folders": [*good["folders"], "link/pawnwire"]}, {"skills": ["link"]},
                       {"folders": [*good["folders"], "../outside"]}, {"folders": ["..\\outside\\pawnwire"]},
                       {"skills": ["../outside"]}, {"skills": [str(self.outside)]}, {"example": "other"}, {"example": ["car"]},
                       {"modules": "all"}, {"modules": []}, {"files": []}, {"uproject": "x"}, {"uproject": {"at": "x"}}):
            with self.subTest(change if "files" not in change else list(change["files"])[-1:]):
                self.record(folder, **{**good, **change})
                for command in ("update", "uninstall"):
                    self.refused("folder_not_ours", command, folder)
                self.untouched()

    def test_only_build_folders_count_as_build_output(self):
        folder = self.installed()
        write(folder / installer.LOCAL, json.dumps({"outputs": ["Content", "../outside", "Binaries", 7]}))
        write(folder / "Content/Map.umap", "mine")
        self.done("uninstall", folder, "removed")
        self.assertTrue((folder / "Content/Map.umap").is_file())
        self.assertFalse((folder / "Binaries").exists())
        self.untouched()
        for number, broken in enumerate(("{", "[]", '{"outputs": 7}', '{"outputs": [[]]}')):
            folder = self.installed(f"Broken{number}")
            write(folder / installer.LOCAL, broken)
            self.done("uninstall", folder, "removed")       # the build stays then, and nothing else
            self.assertFalse((folder / PLUGIN).exists())

    def test_a_link_goes_and_what_is_behind_it_stays(self):
        for name in ("CLI/notes", "CLI/cli/__pycache__", "Intermediate"):
            with self.subTest(name):
                folder = self.installed("Link" + str(len(name)))
                place = folder / PLUGIN / name
                if place.exists():
                    shutil.rmtree(place)
                self.link(place)
                self.done("uninstall", folder, "removed")
                self.untouched()
                self.assertFalse((folder / PLUGIN).exists())

    def test_a_linked_guide_or_plugin_folder_is_left_alone(self):
        folder = self.installed()
        guides = (folder / GUIDE).parent
        shutil.copytree(guides, self.outside, dirs_exist_ok=True)
        write(self.outside / "SKILL.md", "my own words")
        before = snapshot(self.outside)
        shutil.rmtree(guides)
        self.link(guides)
        self.new = True
        plan = self.done("update", folder, "planned", dry_run=True)
        self.assertNotIn(GUIDE, plan["files"])
        for _ in range(2):      # its record is good enough for the next one
            done = self.done("update", folder, "updated")
            self.assertEqual((done["skipped"], snapshot(self.outside)), ([".claude/skills/pawnwire"], before))
            self.assertIn("nothing is written there: .claude/skills/pawnwire.", installer.text(done))
        self.assertTrue((folder / ".claude/skills/pawnwire-adapter/SKILL.md").is_file())
        self.done("uninstall", folder, "removed")
        self.assertEqual(snapshot(self.outside), before)

        folder = self.installed("Two")
        away = self.root / "away"
        shutil.move(folder / PLUGIN, away)
        before = snapshot(away)
        self.link(folder / PLUGIN, away)
        self.assertIn("is a link to", self.command("uninstall", folder)["message"])
        self.assertEqual(snapshot(away), before)

    def test_linked_plugins_and_agent_folders_are_followed(self):
        """Developers link these two on purpose. An update that stopped is undone there as well."""
        folder = self.project("One", guides=False)
        write(self.outside / "claude/skills/own/SKILL.md", "mine")
        write(self.outside / "plugins/Own/Own.uplugin", "{}")
        self.mine = snapshot(self.outside)
        self.link(folder / ".claude", self.outside / "claude")
        self.link(folder / "Plugins", self.outside / "plugins")
        self.done("install", folder, "installed")
        self.new = True
        with patch.object(installer, "restore", lambda *_: []), patch.object(installer, "check_build", side_effect=OSError):
            self.done("update", folder, "failed")
        self.done("update", folder, "updated")
        self.assertEqual((folder / CLI / "added.txt").read_text(), "new in 9.9")
        self.done("uninstall", folder, "removed")
        self.assertEqual({n: d for n, d in snapshot(self.outside).items() if not n.startswith(("plugins/Own/Binaries", "plugins/Own/Intermediate"))}, self.mine)
        self.assertTrue(installer.linked(folder / "Plugins"))

    def test_guides_and_examples_do_not_go_behind_another_link(self):
        folder = self.project("One")
        self.link(folder / "docs")
        self.refused("skills_path", "install", folder, skills="docs/agents")
        self.link(folder / ".pawnwire")
        self.refused("folder_not_ours", "install", folder, example="minimal")

    def test_plugins_outside_the_project_are_not_saved_or_put_back(self):
        folder = self.project("One")
        write(self.outside / "Far/Far.uplugin", ADAPTER)
        write(self.outside / "Far/Binaries/Win64/Far.dll", "theirs")
        for number, place in enumerate(("../outside", str(self.outside))):
            data = json.loads(uproject(folder).read_text(encoding="utf-8"))
            uproject(folder).write_text(json.dumps({**data, "AdditionalPluginDirectories": [place]}), encoding="utf-8")
            if not number:
                self.done("install", folder, "installed")
            before = snapshot(self.outside)
            self.new = not number
            self.done("update", folder, "updated")
            self.assertEqual(snapshot(self.outside), before)
            self.assertFalse((folder / "Saved").exists())


class Programs(unittest.TestCase):
    @unittest.skipUnless(WINDOWS, "needs Windows")
    def test_a_program_in_the_current_folder_is_not_started(self):
        place = temporary(self)
        for name in ("powershell.exe", "taskkill.exe"):
            shutil.copy2(Path(os.environ["SystemRoot"], "System32/whoami.exe"), place / name)
        # Windows leaves the current folder out when this is set, as some terminals do.
        env = {k: v for k, v in os.environ.items() if k.lower() != "nodefaultcurrentdirectoryinexepath"}
        code = (f"import sys; sys.path.insert(0, {str(installer.ROOT)!r}); from cli import installer; "
                "print(installer.powershell('-Command', '6*7').stdout.decode())")
        done = subprocess.run([sys.executable, "-c", code], cwd=place, env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.stdout.strip(), "42", done)
        self.assertTrue(Path(installer.system("taskkill.exe")).is_file())
