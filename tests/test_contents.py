# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""An install holds only the product, and the product needs nothing from the rest of the repository.

install/product.txt is the one list of what an install contains. The installer and the Python wheel use it too.
Everything else is for people who develop PawnWire. Planted faults run on temporary trees; no Unreal.
"""
import hashlib
import re
import shutil
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHELL = shutil.which("powershell")
PRODUCT = tuple((ROOT / "install/product.txt").read_text(encoding="utf-8").split())

# A path into a folder that no install has, or that folder's name alone in quotes.
OUTSIDE = re.compile(r"""(?<![\w-])(?:tools|tests|docs|examples)[/\\]+[\w./\\-]*"""
                     r"""|(?<=["'])(?:tools|tests|docs|examples)(?=["'])""")

# The one exception: --example copies an example out of the wheel or checkout that the installer runs from. An install holds
# none, so the wheel holds them beside the product (test_install_wheel) and only the installer may name them.
BUNDLE_ONLY = ("cli/installer.py", "examples")


def files(folder):
    """Every file of a folder, or the file itself, without Python's cache."""
    paths = [folder] if folder.is_file() else folder.rglob("*")
    return [p for p in paths if p.is_file() and p.suffix != ".pyc" and "__pycache__" not in p.parts]


def outside_paths(root):
    """(product file, path it names) for every mention of a folder outside the product."""
    found = []
    for entry in PRODUCT:
        for path in files(root / entry):
            data = path.read_bytes()
            if b"\0" in data:
                continue    # a picture
            for match in OUTSIDE.finditer(data.decode("utf-8", "replace")):
                named = match[0].replace("\\", "/").rstrip("./")
                if (path.relative_to(root).as_posix(), named.split("/")[0]) != BUNDLE_ONLY:
                    found.append((path.relative_to(root).as_posix(), named))
    return sorted(found)


def only_for_tests(folder, root=ROOT):
    """Files of a folder that belong to the tests: fixtures, the test host marker, Python tests."""
    fixtures = {p.name.lower() for p in files(root / "tests/native")} | {"testhost.marker"}
    found = []
    for path in files(folder):
        name = path.relative_to(folder)
        if path.name.lower() in fixtures or re.match(r"test_.*\.py$", path.name) or "tests" in name.parts[:-1]:
            found.append(name.as_posix())
    return sorted(found)


def not_from_product(staged, root=ROOT):
    """Files of a staged plugin that PawnWire/ does not hold. Staging writes profile.json itself."""
    names = (p.relative_to(staged).as_posix() for p in files(staged))
    return sorted(n for n in names if n != "profile.json" and not (root / "PawnWire" / n).is_file())


def write(root, name, text="x\n"):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def temporary(cls_or_test):
    temp = tempfile.TemporaryDirectory(prefix="pw contents проба ", ignore_cleanup_errors=True)
    add = cls_or_test.addClassCleanup if isinstance(cls_or_test, type) else cls_or_test.addCleanup
    add(temp.cleanup)
    return Path(temp.name)


class LicenseTest(unittest.TestCase):
    def test_the_license_is_the_whole_unchanged_text(self):
        data = (ROOT / "LICENSE").read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(hashlib.sha256(data).hexdigest(), "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30")

    def test_every_source_file_names_its_license(self):
        line = "Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0"
        kinds = {".cpp", ".h", ".inl", ".cs", ".py", ".ps1", ".sh", ".cmd"}
        sources = [p for name in (*PRODUCT, "tools", "tests", "examples") for p in files(ROOT / name) if p.suffix in kinds]
        self.assertGreater(len(sources), 200)
        # The first line, or the second after `#!` or `@echo off`.
        without = [p.relative_to(ROOT).as_posix() for p in sources
                   if not any(row.endswith(line) for row in p.read_text(encoding="utf-8-sig").splitlines()[:2])]
        self.assertEqual(without, [])


class ProductTest(unittest.TestCase):
    def test_every_product_entry_exists(self):
        for entry in PRODUCT:
            self.assertTrue(files(ROOT / entry), entry)

    def test_the_product_names_no_outside_path(self):
        self.assertEqual(outside_paths(ROOT), [])

    def test_the_product_holds_no_test_file(self):
        for entry in PRODUCT:
            self.assertEqual(only_for_tests(ROOT / entry), [], entry)


class PlantedTest(unittest.TestCase):
    def test_a_skill_that_names_a_tool(self):
        root = temporary(self)
        write(root, "skills/demo/SKILL.md", "See [the other](../other/SKILL.md). Press Tools > PawnWire.\n")
        write(root, "cli/run.py", "parser.add_argument('--docs')\n")
        self.assertEqual(outside_paths(root), [])
        write(root, "skills/demo/SKILL.md", "Run `.\\tools\\Test-PIE.ps1`, then read\n[it](../../tests/README.md).\n")
        write(root, "cli/run.py", "native = ROOT / 'tests' / 'native'\n")
        self.assertEqual(outside_paths(root), [("cli/run.py", "tests"),
                                               ("skills/demo/SKILL.md", "tests/README.md"),
                                               ("skills/demo/SKILL.md", "tools/Test-PIE.ps1")])

    def test_only_the_installer_may_name_the_examples(self):
        root = temporary(self)
        write(root, "cli/installer.py", "EXAMPLES = ROOT / 'examples' / 'car'\nGUIDE = ROOT / 'docs'\n")
        write(root, "cli/other.py", "EXAMPLES = ROOT / 'examples'\n")
        self.assertEqual(outside_paths(root), [("cli/installer.py", "docs"), ("cli/other.py", "examples")])

    def test_a_test_file_inside_the_plugin(self):
        root = temporary(self)
        write(root, "tests/native/Bridge/TestHost.cpp")
        private = "PawnWire/Source/PawnWireBridge/Private"
        write(root, private + "/WireFixtures.cpp")     # the product's fixture registry
        self.assertEqual(only_for_tests(root / "PawnWire", root), [])
        for name in ("TestHost.cpp", "TestHost.marker", "test_bridge.py"):
            write(root, f"{private}/{name}")
        write(root, "PawnWire/tests/notes.txt")
        planted = ["Source/PawnWireBridge/Private/" + n for n in ("TestHost.cpp", "TestHost.marker", "test_bridge.py")]
        self.assertEqual(only_for_tests(root / "PawnWire", root), planted + ["tests/notes.txt"])


@unittest.skipUnless(SHELL, "needs Windows PowerShell")
class StagingTest(unittest.TestCase):
    """The real staging scripts. Starting PowerShell is the slow part, so they run side by side."""

    PROFILES = ("Both", "Recorder", "Bridge")

    @staticmethod
    def run_script(script, *args):
        return subprocess.run([SHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
                               *map(str, args)], capture_output=True, text=True, errors="replace", timeout=120)

    @classmethod
    def setUpClass(cls):
        cls.base = temporary(cls)
        stage = ROOT / "install/Stage-Profile.ps1"
        jobs = {p: (stage, "-Destination", cls.base / p, "-Profile", p) for p in cls.PROFILES}
        jobs["host"] = (stage, "-Destination", cls.base / "host", "-TestHost")
        with ThreadPoolExecutor(4) as pool:
            for name, done in zip(jobs, pool.map(lambda job: cls.run_script(*job), jobs.values())):
                if done.returncode:
                    raise AssertionError(f"staging {name}: {done.stdout}{done.stderr}")

    def ok(self, script, *args):
        done = self.run_script(script, *args)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def refused(self, message, script, *args):
        done = self.run_script(script, *args)
        self.assertNotEqual(done.returncode, 0, done.stdout)
        self.assertIn(message, " ".join(done.stderr.split()))

    def test_a_plain_copy_of_each_profile_is_only_product(self):
        for profile in self.PROFILES:
            with self.subTest(profile=profile):
                self.assertTrue(files(self.base / profile / "Source"))
                self.assertEqual(only_for_tests(self.base / profile), [])
                self.assertEqual(not_from_product(self.base / profile), [])

    def test_a_fixture_in_a_staged_plugin_is_found(self):
        planted = temporary(self) / "plugin"
        shutil.copytree(self.base / "Both", planted)
        fixture = "Source/PawnWireBridge/Private/MatchFixture.inl"
        shutil.copyfile(ROOT / "tests/native/Bridge/MatchFixture.inl", planted / fixture)
        self.assertEqual(only_for_tests(planted), [fixture])
        self.assertEqual(not_from_product(planted), [fixture])

    def test_the_fixtures_reach_a_test_host_only(self):
        host = temporary(self) / "plugin"
        shutil.copytree(self.base / "host", host)
        self.assertEqual(only_for_tests(host), [], "staging alone adds no fixture")
        self.ok(ROOT / "tools/Add-TestFixtures.ps1", "-Plugin", host)
        expected = ["Source/PawnWire/Private/TestHost.marker"]
        for feature in ("Bridge", "Recorder"):
            names = [p.name for p in files(ROOT / "tests/native" / feature)]
            expected += [f"Source/PawnWire{feature}/Private/{n}"
                         for n in names + ["TestRecorder.inl", "TestHost.marker"]]
        self.assertEqual(only_for_tests(host), sorted(expected))
        self.refused("test host only", ROOT / "tools/Add-TestFixtures.ps1", "-Plugin", self.base / "Both")

    def test_staging_keeps_its_refusals_and_copies_resources(self):
        root = temporary(self)
        shutil.copytree(ROOT / "install", root / "install")
        write(root, "PawnWire/PawnWire.uplugin", (ROOT / "PawnWire/PawnWire.uplugin").read_text(encoding="utf-8"))
        for module in ("PawnWire", "PawnWireRecorder", "PawnWireBridge"):
            write(root, f"PawnWire/Source/{module}/{module}.cpp")
        write(root, "PawnWire/Resources/Icon128.png", "icon\n")
        stage, prebuilt = root / "install/Stage-Profile.ps1", root / "install/Stage-Prebuilt.ps1"
        host = root / "host"
        self.ok(stage, "-Destination", host, "-TestHost")
        self.ok(stage, "-Destination", host, "-TestHost")     # an update of the same profile
        self.assertEqual(sorted(p.name for p in (host / "Resources").iterdir()), ["Icon128.png"])
        self.refused("fresh plugin destination", stage, "-Destination", host)
        self.refused("fresh host for each profile", stage, "-Destination", host, "-TestHost", "-Profile", "Bridge")
        # An invented build of that copy: the module map and the DLL names are all that is read.
        modules = ("PawnWire", "PawnWireRecorder", "PawnWireBridge")
        write(host, "Binaries/Win64/UnrealEditor.modules", '{"BuildId":"1","Modules":{%s}}'
              % ",".join(f'"{m}":"UnrealEditor-{m}.dll"' for m in modules))
        for module in modules:
            write(host, f"Binaries/Win64/UnrealEditor-{module}.dll")
        self.refused("cannot be mixed", prebuilt, "-Plugin", host, "-Destination", root / "shipped")
        self.ok(prebuilt, "-Plugin", host, "-Destination", root / "prebuilt", "-TestHost")
        self.assertTrue((root / "prebuilt/Resources/Icon128.png").is_file())


if __name__ == "__main__":
    unittest.main()
