# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Planted faults must stop tools/Export-Public.ps1. Invented trees only; no Unreal.

Starting PowerShell is the slow part, so every export runs once in setUpClass, side by
side, and most faults share one tree. Each test then reads its own lines of the output.

This file is exported too, so planted values are joined at run time: written out
whole, the scan of the real repository would report them.
"""
import hashlib
import shutil
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools/Export-Public.ps1"
PATTERNS = ROOT / "tools/export-patterns.txt"
SHELL = shutil.which("powershell")

PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
CLEAN = {
    "README.md": "# Invented tool\nAsk someone@example.com.\n",
    "cli/run.py": 'print("C:\\\\Users\\\\Jane Doe\\\\missing.ini")\n',
    "skills/demo/SKILL.md": "# Demo skill\nRead the state.\n",
    "Demo/Demo.uplugin": '{"CreatedByURL": "https://example.com"}\n',
    "docs/guide.md": "# Guide\n",
    "docs/unlisted-notes.md": "Notes nobody listed.\n",
}
ALLOW = ["README.md", "cli/", "skills/demo/SKILL.md", "Demo/Demo.uplugin", "docs/guide.md"]
OWN = ["tools/Export-Public.ps1", "tools/export-allow.txt", "tools/export-patterns.txt",
       "tests/test_export.py"]
ADDRESS = "maker" + "@" + "quarry-studio.net"
FOLDERS = ["C:" + "\\Users\\" + "maker\\game",
           "C:" + "/Users/" + "maker/game",
           '"C:' + "\\\\Users\\\\" + 'maker\\\\game"',
           "/ho" + "me/maker/game",
           "cd /c" + "/Users/" + "maker/game",
           "cd /mnt/c" + "/Users/" + "maker/game",
           "C:%5C" + "Users%5Cmaker",
           "C%3A/" + "Users/maker",
           "\\\\box\\C$\\Us" + "ers\\maker",
           "cd \\Us" + "ers\\maker"]
# Line numbers 1 to 4 and 9 must be found; 5 to 8 are ordinary text for these rules.
SPLIT = ["Secret Quarry", "secret-quarry", "secret_quarry_director", "Quiet Mill",
         "quiet mill", "secret quarrying all day", "the secret, quarry", "see quarry_7 here", "quarry_7"]


class Tree:
    """One invented source tree, with its own destination and word list."""

    def __init__(self, base):
        base.mkdir()
        self.base = base
        self.source = base / "source tree дерево"
        self.out = base / "public copy копія"
        self.unchecked = self.out.with_name(self.out.name + ".unchecked")
        self.names = base / "names.local.txt"
        self.names.write_text("# invented names\nSecretQuarry\n", encoding="utf-8")
        for name, text in CLEAN.items():
            self.write(name, text)
        self.allow = list(ALLOW)

    def write(self, name, data):
        path = self.source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))

    def run(self, *args, names=True):
        allow = self.base / "allow.txt"
        allow.write_text("\n".join(self.allow) + "\n", encoding="utf-8")
        private = self.names if names else self.base / "absent.local.txt"
        return subprocess.run(
            [SHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT), *map(str, args),
             "-Allow", str(allow), "-Patterns", str(PATTERNS), "-PrivateNames", str(private)],
            capture_output=True, encoding="utf-8", errors="replace", timeout=120)

    def export(self, names=True, out=None):
        return self.run("-Source", self.source, "-Destination", out or self.out, names=names)

    def copied(self):
        return sorted(p.relative_to(self.out).as_posix() for p in self.out.rglob("*") if p.is_file())


def clean(tree):
    for name in OWN:
        tree.write(name, (ROOT / name).read_bytes())
    tree.allow += OWN
    for name in ("docs/data.json", "spare/one.json", "spare/deep/two.json"):
        tree.write(name, "{}\n")
    # This file spells the invented private names, so use a rule that matches nothing.
    tree.names.write_text("(?!)\n", encoding="utf-8")
    return tree.export(), tree.run("-Scan", tree.out)


def faults(tree):
    # The last rule uses escapes that the split-name rewrite has to leave whole.
    tree.names.write_text("SecretQuarry\n(?-i)QuietMill\n^quarry_[0-9]+$\n\\x51uartz\\p{Lu}it\n", encoding="utf-8")
    tree.write("skills/demo/SKILL.md", "# Demo\nOpen the SecretQuarryDirector actor.\n")
    tree.write("cli/secretquarry.py", "pass\n")
    tree.write("cli/secret-quarry.py", "pass\n")
    tree.write("cli/run.py", "\n".join(FOLDERS + ["[run](codex:" + "//threads/1)"]) + "\n")
    tree.write("cli/split.py", "\r\n".join(SPLIT) + "\r\n")
    tree.write("Demo/Demo.uplugin", '{"CreatedByURL": "mailto:%s"}\n' % ADDRESS)
    tree.write("cli/shot.png", PNG)
    for name in ("docs/legacy/old.md", "docs/release-execution.md",
                 "docs/plans/example.md", "docs/reviews/example.md",
                 "docs/releases/README.md", "docs/releases/1.0.0-rc.1/closeout.md",
                 ".claude/skills/internal/SKILL.md", ".codex-attachments/note.md",
                 "docs/lab-mode-proposal.md", "docs/lab-validation.md", "docs/lab-review.md"):
        tree.write(name, "Private.\n")
        tree.allow.append(name)
    first = tree.export()
    (tree.source / "cli/shot.png").unlink()
    return first, tree.export()


def folders(tree):
    tree.write("cli/.claude/settings.json", "{}\n")
    for name in ("docs/release-execution.md", "docs/legacy/old.md", "cli/notes.md", "cli/names.local.txt"):
        tree.write(name, "SecretQuarry\n")
    tree.write("docs/data.json", "{}\n")
    tree.allow = ["cli/", "docs/"]
    return tree.export()


def unnamed(tree):
    return tree.export(names=False)


ICON = "Demo/Resources/Icon128.png"


def pin(tree, name, data):
    tree.write(name, data)
    tree.allow.append(f"{name} sha256={hashlib.sha256(data).hexdigest()}")


def named_picture(tree):
    pin(tree, ICON, PNG)
    pin(tree, "cli/logo.PNG", PNG + b"inside a listed folder")
    export = tree.export()
    return export, tree.run("-Scan", tree.out)


def changed_picture(tree):
    pin(tree, ICON, PNG)
    tree.write(ICON, PNG + b"\x00redrawn")
    return tree.export()


def unlisted_picture(tree):
    pin(tree, ICON, PNG)
    tree.write("cli/shot.png", PNG)                    # inside a listed folder, no line of its own
    tree.write("docs/drawing.png", PNG)                # named, but without a hash
    tree.allow.append("docs/drawing.png")
    return tree.export()


def bad_pin(tree):
    tree.allow += ["cli/run.py sha256=" + "0" * 64, "docs/drawing.png sha256=12ab"]
    return tree.export()


def empty_names(tree):
    tree.names.write_text("# nothing yet\n", encoding="utf-8")
    return tree.export()


def unnamed_fault(tree):
    tree.write("cli/shot.png", PNG)
    return tree.export(names=False)


def destinations(tree):
    inside = tree.export(out=tree.source / "public")
    tree.out.mkdir()
    return inside, tree.export()


def missing(tree):
    tree.allow.append("docs/renamed-away.md")
    return tree.export()


def unlisted(tree):
    for name in ("docs/new-plan.md", "cli/notes.md", "cli/settings.local.json", "extra/data.json"):
        tree.write(name, "{}\n")
    return tree.run("-Scan", tree.source)


def checkout(tree):
    if not shutil.which("git"):
        return None

    def git(*args):
        return subprocess.run(["git", "-C", str(tree.source), "-c", "user.email=test@example.invalid",
                               "-c", "user.name=test", "-c", "commit.gpgsign=false", *args],
                              check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q")
    git("add", "-A")
    git("commit", "-qm", "base")
    tree.write("cli/untracked.py", "name = 'SecretQuarry'\n")
    tree.write("docs/unlisted-notes.md", "Changed, but not listed.\n")
    committed = tree.export()
    tree.write("cli/run.py", "pass\n")  # not staged
    tree.write("docs/guide.md", "# Changed\n")
    git("add", "docs/guide.md")  # staged
    return committed, git("rev-parse", "HEAD"), tree.export(out=tree.base / "second")


SCENARIOS = (clean, faults, folders, unnamed, empty_names, unnamed_fault, destinations,
             missing, unlisted, checkout, named_picture, changed_picture, unlisted_picture, bad_pin)


@unittest.skipUnless(SHELL, "needs Windows PowerShell")
class ExportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="pw export проба ", ignore_cleanup_errors=True)
        cls.addClassCleanup(temp.cleanup)
        trees = {s.__name__: Tree(Path(temp.name) / s.__name__) for s in SCENARIOS}
        with ThreadPoolExecutor(6) as pool:
            jobs = {s.__name__: pool.submit(s, trees[s.__name__]) for s in SCENARIOS}
            cls.ran = {name: (trees[name], job.result()) for name, job in jobs.items()}

    def assert_exit(self, result, code, *parts):
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        for part in parts:
            self.assertIn(part, result.stdout)

    def assert_found(self, *lines):
        self.assert_exit(self.ran["faults"][1][0], 1, *lines)

    def test_clean_tree_passes_and_copies_only_the_list(self):
        tree, (export, scan) = self.ran["clean"]
        self.assert_exit(export, 0, "PASS: no findings.", "left: docs/unlisted-notes.md")
        listed = ["README.md", "cli/run.py", "skills/demo/SKILL.md", "Demo/Demo.uplugin", "docs/guide.md"]
        self.assertEqual(tree.copied(), sorted(listed + OWN))
        self.assertFalse(tree.unchecked.exists())
        self.assert_exit(scan, 0, "PASS: no findings.")

    def test_every_left_out_file_is_reported(self):
        output = self.ran["clean"][1][0].stdout
        self.assertIn("does not cover: 4", output)
        for line in ("left: docs/data.json", "left: docs/unlisted-notes.md", "left: spare/ (2 files)"):
            self.assertIn(line, output)

    def test_private_name_in_a_skill(self):
        self.assert_found("skills/demo/SKILL.md:2: private-name: SecretQuarryDirector")

    def test_private_name_in_a_file_name(self):
        self.assert_found("cli/secretquarry.py: private-name", "cli/secret-quarry.py: private-name")

    def test_split_private_names_keep_case_and_anchors(self):
        output = self.ran["faults"][1][0].stdout
        for number in (1, 2, 3, 4, 9):
            self.assertIn(f"cli/split.py:{number}: private-name", output)
        for number in (5, 6, 7, 8):
            self.assertNotIn(f"cli/split.py:{number}: ", output)

    def test_user_folders(self):
        output = self.ran["faults"][1][0].stdout
        for number, line in enumerate(FOLDERS, 1):
            with self.subTest(line=line):
                self.assertIn(f"cli/run.py:{number}: user-folder", output)

    def test_codex_link(self):
        self.assert_found(f"cli/run.py:{len(FOLDERS) + 1}: codex-link")

    def test_email_in_a_uplugin(self):
        self.assert_found("Demo/Demo.uplugin:1: email: " + ADDRESS)

    def test_png(self):
        self.assert_found("cli/shot.png: image", "cli/shot.png: binary")

    def test_a_named_picture_is_exported(self):
        tree, (export, scan) = self.ran["named_picture"]
        self.assert_exit(export, 0, "PASS: no findings.")
        self.assertIn(ICON, tree.copied())
        self.assertIn("cli/logo.PNG", tree.copied())
        self.assert_exit(scan, 0, "PASS: no findings.")

    def test_a_changed_picture_stops_the_export(self):
        tree, result = self.ran["changed_picture"]
        self.assert_exit(result, 1, f"{ICON}: image: changed picture", "FAIL: 1 findings in 1 files.")
        self.assertFalse(tree.out.exists())

    def test_an_unlisted_picture_stops_the_export(self):
        tree, result = self.ran["unlisted_picture"]
        self.assert_exit(result, 1, "cli/shot.png: image", "cli/shot.png: binary",
                         "docs/drawing.png: image", "docs/drawing.png: binary")
        self.assertNotIn(ICON + ":", result.stdout)
        self.assertFalse(tree.out.exists())

    def test_a_hash_is_only_for_a_picture(self):
        self.assert_exit(self.ran["bad_pin"][1], 3, "sha256= takes a picture file and 64 hex digits: cli/run.py",
                         "64 hex digits: docs/drawing.png")

    def test_file_in_docs_legacy(self):
        self.assert_found("docs/legacy/old.md: private-document")

    def test_release_plan(self):
        self.assert_found("docs/release-execution.md: private-document")

    def test_private_plans_and_reviews_even_if_listed(self):
        for folder in ("plans", "reviews"):
            self.assert_found(f"docs/{folder}/example.md: private-document")

    def test_private_release_records_even_if_listed(self):
        self.assert_found("docs/releases/README.md: private-document",
                          "docs/releases/1.0.0-rc.1/closeout.md: private-document")

    def test_private_agent_files_even_if_listed(self):
        self.assert_found(".claude/skills/internal/SKILL.md: private-document",
                          ".codex-attachments/note.md: private-document")

    def test_private_lab_documents_even_if_listed(self):
        for name in ("lab-mode-proposal", "lab-validation", "lab-review"):
            self.assert_found(f"docs/{name}.md: private-document")

    def test_a_refused_export_keeps_no_real_name(self):
        tree, (first, again) = self.ran["faults"]
        self.assert_exit(first, 1, "Do not publish")
        self.assertFalse(tree.out.exists())
        self.assert_exit(again, 3, "already exists")
        self.assertTrue((tree.unchecked / "cli/shot.png").exists())

    def test_a_folder_entry_leaves_documents_and_local_files(self):
        tree, result = self.ran["folders"]
        self.assert_exit(result, 0)
        self.assertEqual(tree.copied(), ["cli/run.py", "docs/data.json"])

    def test_missing_private_names_is_never_a_pass(self):
        tree, result = self.ran["unnamed"]
        self.assert_exit(result, 2, "NOT A CLEAN RESULT", "Private names: NOT CHECKED", "Do not publish")
        self.assertNotIn("PASS", result.stdout)
        self.assertFalse(tree.out.exists())
        self.assertTrue(tree.unchecked.is_dir())

    def test_private_list_without_rules_is_never_a_pass(self):
        self.assert_exit(self.ran["empty_names"][1], 2, "Private names: NOT CHECKED")

    def test_general_faults_still_fail_without_private_names(self):
        self.assert_exit(self.ran["unnamed_fault"][1], 1, "cli/shot.png: image", "Private names: NOT CHECKED")

    def test_refuses_a_destination_inside_the_source_or_already_there(self):
        tree, (inside, there) = self.ran["destinations"]
        self.assert_exit(inside, 3, "outside the repository")
        self.assertFalse((tree.source / "public").exists())
        self.assert_exit(there, 3, "already exists")
        self.assertFalse(tree.unchecked.exists())

    def test_a_listed_file_that_is_missing_stops_the_export(self):
        tree, result = self.ran["missing"]
        self.assert_exit(result, 3, "not a tracked file: docs/renamed-away.md")
        self.assertFalse(tree.unchecked.exists())

    def test_scan_reports_what_the_list_does_not_cover(self):
        result = self.ran["unlisted"][1]
        self.assert_exit(result, 1, "docs/new-plan.md: not-listed", "cli/notes.md: not-listed",
                         "cli/settings.local.json: not-listed", "extra/data.json: not-listed")
        self.assertNotIn("cli/run.py: not-listed", result.stdout)
        self.assertNotIn("docs/guide.md: not-listed", result.stdout)

    def test_a_git_checkout_exports_only_committed_content(self):
        tree, ran = self.ran["checkout"]
        if ran is None:
            self.skipTest("needs Git")
        committed, head, dirty = ran
        self.assert_exit(committed, 0, "PASS: no findings.", "Exported commit: " + head)
        self.assertFalse((tree.out / "cli/untracked.py").exists())
        self.assert_exit(dirty, 3, "not committed: cli/run.py", "not committed: docs/guide.md")
        self.assertFalse((tree.base / "second.unchecked").exists())


class AllowListTest(unittest.TestCase):
    def test_every_entry_exists_and_none_is_a_private_document(self):
        lines = (ROOT / "tools/export-allow.txt").read_text(encoding="utf-8").splitlines()
        entries = [line.strip() for line in lines if line.strip() and not line.startswith("#")]
        for line in entries:
            entry, _, digest = line.partition(" sha256=")
            path = ROOT / entry
            self.assertTrue(path.is_dir() if entry.endswith("/") else path.is_file(), entry)
            if digest:
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest.lower(), entry)
            self.assertFalse(entry.startswith(("docs/legacy/", "docs/plans/", "docs/reviews/", "docs/releases/")), entry)
            self.assertFalse(entry.startswith((".claude/", ".codex/", ".codex-attachments/", ".agents/")), entry)
            self.assertNotIn(entry, ("docs/", "docs/release-execution.md"))


if __name__ == "__main__":
    unittest.main()
