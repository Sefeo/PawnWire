# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Whole installs without Unreal: what is written, refused and taken back.

They use a made-up engine folder whose Build.bat only pretends to compile. The real build is a live check.
"""
import contextlib
import io
import json
from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import shutil
import subprocess
import unittest
from unittest.mock import patch

from cli import installer
from tests.test_install import ENTRY, WINDOWS, make_engine, make_project, snapshot, temporary, write

CHECK_PYTHON = installer.check_python       # the runs replace it, and one refusal needs the real one


@unittest.skipUnless(WINDOWS, "needs Windows")
class InstallTest(unittest.TestCase):
    """Whole runs. Each starts PowerShell for staging, so the slow ones run side by side."""

    def setUp(self):
        self.root = temporary(self)
        self.engine = make_engine(self.root / "UE")
        for name, value in (("running", lambda name: []), ("check_python", lambda: None),
                            ("compiler_versions", lambda: [(14, 50, 35732)]), ("sdk_versions", lambda: [(10, 0, 26100)])):
            patcher = patch.object(installer, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def install(self, folder, **options):
        args = dict(project=str(folder), modules="both", skills="auto", engine=str(self.engine), dry_run=False, json=True,
                    cmd="install", example=None, build_elsewhere=False)
        return installer.install(Namespace(**{**args, **options}))

    def test_a_dry_run_lists_exactly_what_an_install_writes(self):
        def one(modules):
            folder = self.root / f"Мої ігри [{modules}]"
            project = make_project(folder)
            write(folder / ".claude/settings.json", "{}")
            before = snapshot(folder)
            plan = self.install(folder, modules=modules, dry_run=True)
            self.assertEqual(plan["status"], "planned", plan)
            self.assertEqual(snapshot(folder), before)
            self.assertEqual("Мої ігри" in "".join(plan.get("warnings", ())), modules != "reader")
            self.assertEqual("Warning: " in installer.text(plan), modules != "reader")
            done = self.install(folder, modules=modules)
            self.assertEqual(done["status"], "installed", done)
            # The question about an adapter closes a first install where an agent can read a live game, and only there.
            self.assertNotIn("next", plan)
            self.assertEqual("next" in done, modules in ("both", "bridge"), done)
            if "next" in done:
                guide = ".claude/skills/pawnwire-adapter/SKILL.md"
                self.assertIn(f'"After an install" in {guide} says.', done["next"])
                self.assertIn("\n## After an install\n", (folder / guide).read_text(encoding="utf-8"))
                self.assertTrue(installer.text(done).endswith("\n\n" + done["next"]))
            else:
                self.assertNotIn("adapter", installer.text(done))
            after = snapshot(folder)
            written = {n for n, digest in after.items() if digest and n not in before}
            built = {n for n in written if re.match("(Plugins/PawnWire/)?(Binaries|Intermediate)/", n)}
            self.assertEqual(written - built, set(plan["files"]))
            manifest = json.loads((folder / installer.MANIFEST).read_text(encoding="utf-8"))
            self.assertEqual(manifest["state"], "complete")
            self.assertEqual({*manifest["files"], installer.MANIFEST, installer.LOCAL}, set(plan["files"]))
            self.assertEqual(manifest["files"], {n: installer.digest((folder / n).read_bytes()) for n in manifest["files"]})
            changed = {n for n in before if after[n] != before[n]}
            if modules == "reader":
                self.assertEqual((changed, built, manifest["uproject"]), (set(), set(), None))
                self.assertEqual(sorted(manifest["files"]), sorted([installer.PLUGIN + n for n in ("/CLI/cli/drafts.py", "/CLI/cli/input_rules.py", "/CLI/cli/pw.py", "/CLI/pw", "/CLI/pw.cmd", "/.gitignore", "/LICENSE")]))
            else:
                self.assertEqual(changed, {project.name})
                self.assertEqual(json.loads(project.read_text(encoding="utf-8"))["Plugins"][-1], ENTRY)
                self.assertIn(".claude/skills/pawnwire/SKILL.md", written)
                sources = {n.split("/")[3] for n in manifest["files"] if n.startswith("Plugins/PawnWire/Source/")}
                self.assertEqual(sources, set(installer.MODULES[modules]))
            again = self.install(folder, modules=modules)
            self.assertEqual((again["status"], again["reason"]), ("refused", "already_installed"))
            self.assertEqual(snapshot(folder), after)
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(one, installer.MODULES))

    def staged_once(self):
        """Give later installs a copy of one staged tree. Staging itself is covered above, and starting PowerShell is slow."""
        tree = self.root / "[staged]"
        files = installer.stage(tree, "both", [".agents/skills"])
        patcher = patch.object(installer, "stage", lambda temp, modules, skills, example=None: shutil.copytree(tree, temp) and files)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_adapter_question_is_for_a_project_that_has_none(self):
        self.staged_once()
        needs = '{"Plugins": [{"Name": "PawnWire", "Enabled": true}]}'
        cases = [  # name, what the project holds, options, asked
            ("cases only", {".pawnwire/cases/a.pw.json": "{}"}, {}, True),
            ("an adapter file", {".pawnwire/adapters/a.json": "{}"}, {}, False),
            ("another plugin", {"Plugins/Other/Other.uplugin": "{}"}, {}, True),
            ("a companion plugin", {"Plugins/Mine/Mine.uplugin": needs}, {}, False),
            ("its own code", {"Source/Game/Game.Build.cs": 'PrivateDependencyModuleNames.Add("PawnWire");'}, {}, False),
            ("an example", {}, {"example": "minimal"}, False),
            ("no guides", {}, {"skills": "none"}, True)]

        def one(case):
            name, files, options, asked = case
            folder = self.root / name
            make_project(folder)
            for path, data in files.items():
                write(folder / path, data)
            done = self.install(folder, **options)
            self.assertEqual((done["status"], "next" in done), ("installed", asked), (name, done))
            if name == "no guides":    # the installed tool keeps its own copy of the guides
                guide = installer.CLI + "/skills/pawnwire-adapter/SKILL.md"
                self.assertIn(guide, done["next"])
                self.assertTrue((folder / guide).is_file())
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(one, cases))

    def test_candidate_engine_is_checked_before_staging(self):
        folder = self.root / "candidate"
        project = make_project(folder, "5.8")
        original = project.read_bytes()
        before = snapshot(folder)
        target = make_engine(self.root / "target", (5, 8, 3))
        for dry in (True, False):
            with patch.object(installer, "build") as build:
                refused = self.install(folder, dry_run=dry)
                self.assertEqual(refused["reason"], "engine_version", refused)
                build.assert_not_called()
                self.assertEqual(before, snapshot(folder))
            result = self.install(folder, engine=str(target), dry_run=dry)
            self.assertEqual(result["status"], "planned" if dry else "installed", result)
            if not dry:
                self.assertEqual(result["compiler"]["selected_msvc"], [])
            self.assertEqual(result["engine"]["tested"], "5.8.4")
            self.assertIn("5.8.4", installer.text(result))
            self.assertIn("5.8.3", installer.text(result))
            self.assertTrue(any("untested patch" in w for w in result["warnings"]))
            if dry:
                self.assertIn("untested patch", installer.text(result))
            if dry:
                self.assertEqual(before, snapshot(folder))
                self.assertEqual(original, project.read_bytes())
        self.assertEqual(json.loads(project.read_text(encoding="utf-8-sig"))["EngineAssociation"], "5.8")

    def test_excluded_compiler_rolls_back_a_successful_build(self):
        folder = self.root / "excluded"
        make_project(folder)
        write(folder / "toolchain.txt", "x")
        before = snapshot(folder)
        failed = self.install(folder)
        self.assertEqual((failed["reason"], failed["undone"]), ("build_failed", True), failed)
        self.assertIn("14.51", failed["message"])
        Path(failed["log"]).unlink()
        self.assertEqual(snapshot(folder), before)

    def test_a_failed_build_takes_everything_back(self):
        folder = self.root / "broken"
        make_project(folder)
        write(folder / "break.txt", "Plugins\\PawnWire\\Source\\WireRecorder.cpp")
        write(folder / "AGENTS.md", "x")
        before = snapshot(folder)
        failed = self.install(folder)
        self.assertEqual((failed["status"], failed["reason"], failed["undone"]), ("failed", "build_failed", True), failed)
        self.assertNotIn("adapter", failed["next"])    # a failure's next step is the repair
        self.assertIn("error C2143", failed["message"])
        self.assertIn("error C2143", Path(failed["log"]).read_text())
        Path(failed["log"]).unlink()
        self.assertEqual(snapshot(folder), before)

    def test_a_build_that_makes_no_plugin_and_a_stop_by_the_user(self):
        self.staged_once()

        def pretend(command, log, say):
            if "stopped" in str(command):
                raise KeyboardInterrupt

        def one(name):
            folder = self.root / name
            make_project(folder)
            before = snapshot(folder)
            if name == "stopped":
                with self.assertRaises(KeyboardInterrupt) as stopped:
                    self.install(folder)
                self.assertEqual(stopped.exception.left, [])
            else:
                failed = self.install(folder)
                self.assertEqual((failed["reason"], failed["undone"]), ("build_failed", True), failed)
            self.assertEqual(snapshot(folder), before)
        with patch.object(installer, "build", pretend), ThreadPoolExecutor(2) as pool:
            list(pool.map(one, ("empty build", "stopped")))

    def test_each_refusal_writes_nothing(self):
        def theirs(folder):
            write(folder / "Plugins/PawnWire/notes.txt", "mine")

        def second(folder):
            write(folder / "Plugins/Tools/PW/PawnWire.uplugin", "{}")

        def guide(folder):
            write(folder / "CLAUDE.md", "x")
            write(folder / ".claude/skills/pawnwire/SKILL.md", "mine")

        def installed(folder):
            write(folder / installer.MANIFEST, '{"state": "complete", "format": 1, "files": {}, "folders": []}')

        def outside(folder):
            write(folder / installer.MANIFEST, '{"state": "writing", "format": 1, "files": {"../x": "1"}, "folders": []}')

        def two(folder):
            write(folder / "Two.uproject", "{}")

        def broken(folder):
            write(next(folder.glob("*.uproject")), "{")

        def read_only(folder):
            next(folder.glob("*.uproject")).chmod(0o444)

        nothing = lambda folder: None
        gone = subprocess.CompletedProcess([], 9009)
        disk = Namespace(free=1 << 20)
        old = make_engine(self.root / "old", (5, 6, 1))
        cases = [("folder_not_ours", theirs, {}, ()), ("folder_not_ours", second, {}, ()), ("folder_not_ours", guide, {}, ()),
                 ("already_installed", installed, {}, ()), ("folder_not_ours", outside, {}, ()), ("no_project", two, {}, ()), ("no_project", broken, {}, ()),
                 ("project_read_only", read_only, {}, ()), ("skills_path", nothing, {"skills": ".."}, ()),
                 ("engine_version", nothing, {"engine": str(old)}, ()), ("no_engine", nothing, {"engine": None}, ()),
                 ("editor_open", nothing, {}, (patch.object(installer, "running", lambda name: [(7, 1, None)]),)),
                 ("no_compiler", nothing, {}, (patch.object(installer, "compiler_versions", lambda: []),)),
                 ("no_space", nothing, {}, (patch.object(installer.shutil, "disk_usage", lambda path: disk),)),
                 ("python_missing", nothing, {}, (patch.object(installer, "check_python", CHECK_PYTHON),
                                                  patch.object(installer.subprocess, "run", lambda *a, **k: gone))),
                 ("not_a_bundle", nothing, {}, (patch.object(installer, "ROOT", self.root),))]
        for number, (reason, prepare, options, patches) in enumerate(cases):
            with self.subTest(reason=reason, prepare=prepare.__name__), contextlib.ExitStack() as stack:
                folder = self.root / f"case{number}"
                make_project(folder)
                prepare(folder)
                for each in patches:
                    stack.enter_context(each)
                before = snapshot(folder)
                answer = self.install(folder, **options)
                self.assertEqual((answer["status"], answer["reason"]), ("refused", reason), answer)
                self.assertTrue(answer["message"])
                self.assertIn(reason, installer.text(answer))
                self.assertEqual(snapshot(folder), before)
        empty = self.root / "empty"
        empty.mkdir()
        self.assertEqual(self.install(empty)["reason"], "no_project")
        self.assertEqual(self.install(self.root / "missing")["reason"], "no_project")

    def test_an_error_in_the_projects_own_code_is_not_blamed_on_pawnwire(self):
        folder = self.root / "their error"
        make_project(folder)
        write(folder / "break.txt", "Source\\Game\\Player.cpp")
        write(folder / "other build.txt", "x")
        before, said = snapshot(folder), []
        failed = installer.install(Namespace(project=str(folder), modules="recorder", skills="auto", engine=str(self.engine),
                                             dry_run=False, cmd="install", example=None, build_elsewhere=False), said.append)
        self.assertEqual((failed["reason"], failed["undone"]), ("project_build_failed", True), failed)
        self.assertIn("project's own code", failed["message"])
        self.assertEqual(len([line for line in said if "another Unreal build is running" in line]), 1, said)
        Path(failed["log"]).unlink()
        self.assertEqual(snapshot(folder), before)

    def test_what_a_build_adds_to_the_project_itself(self):
        """It goes when nothing was built before. A C++ project needs its own to open, and older output is not ours."""
        for name, own, stays in (("plain", None, False), ("code", "Source/One/One.cpp", True), ("built", "Binaries/Win64/Old.dll", True)):
            with self.subTest(name=name):
                folder = self.root / name
                make_project(folder)
                write(folder / "break.txt", "Plugins\\PawnWire\\A.cpp")
                if own:
                    write(folder / own, "mine")
                before = snapshot(folder)
                failed = self.install(folder, modules="recorder")
                self.assertEqual((failed["reason"], failed["undone"]), ("build_failed", True), failed)
                Path(failed["log"]).unlink()
                after = snapshot(folder)
                self.assertEqual({n: after.get(n) for n in before}, before)
                self.assertEqual("Binaries/Win64/OneEditor.target" in after, stays)
                self.assertEqual("Intermediate/Build/Win64/Shared.pch" in after, name == "code")

    def test_two_installs_at_once(self):
        folder = self.root / "twice"
        project = make_project(folder)
        with installer.one_at_a_time(project):
            self.assertEqual(self.install(folder)["reason"], "install_running")
        self.assertEqual(self.install(folder, dry_run=True)["status"], "planned")

    def test_all_problems_come_at_once(self):
        folder = self.root / "many"
        make_project(folder)
        write(folder / "Plugins/PawnWire/x", "x")
        with patch.object(installer, "compiler_versions", lambda: []):
            answer = self.install(folder, dry_run=True)
        self.assertEqual([p["reason"] for p in answer["problems"]], ["folder_not_ours", "no_compiler"])
        self.assertIn(installer.CLI + "/pw.cmd", answer["files"], "a dry run still lists the files")

    def test_the_command_line(self):
        folder = self.root / "text"
        make_project(folder)
        args = Namespace(project=str(folder), modules="reader", skills="auto", engine=None, dry_run=True, json=False,
                         cmd="install", example=None, build_elsewhere=False)
        for as_json, first in ((False, "PawnWire "), (True, "{")):
            args.json = as_json
            out = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")     # a console without Cyrillic letters
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.TextIOWrapper(io.BytesIO())):
                self.assertEqual(installer.run(args), 0)
                out.flush()
                self.assertTrue(out.buffer.getvalue().decode("cp1252").startswith(first))


if __name__ == "__main__":
    unittest.main()
