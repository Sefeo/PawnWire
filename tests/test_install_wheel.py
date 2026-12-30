# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""The wheel holds the product and nothing else, and it installs without a checkout. Needs uv.

The first build on a machine downloads hatchling into uv's cache.
"""
import configparser
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor

from cli import installer
from tests.test_contents import PRODUCT, ROOT, files, only_for_tests
from tests.test_install import make_engine, make_project, snapshot, temporary, write

UV = shutil.which("uv") or next((str(p) for p in Path(os.environ.get("LOCALAPPDATA", "."), "Microsoft/WinGet/Packages")
                                 .glob("astral-sh.uv*/uv.exe")), None)


# What --example copies. The wheel holds it beside the product, and a plain install holds only the product.
EXAMPLES = (*(f"examples/{name}/{source}" for name, (source, _) in installer.EXAMPLES.items()),
            "examples/minimal/jump.pw.json", "examples/car/drive.pw.json", "examples/combat/hit.pw.json",
            "examples/strategy/select.pw.json")


def wheel_sources(root):
    for entry in (*PRODUCT, *EXAMPLES):
        for path in files(root / entry):
            # Unreal BuildPlugin writes this ignored template into a used checkout.
            if path.relative_to(root).as_posix() != "PawnWire/Config/FilterPlugin.ini":
                yield path


def problems(wheel, root=ROOT):
    """What is wrong with a wheel's file list, compared with the product and example files of `root`."""
    with zipfile.ZipFile(wheel) as archive:
        names = [n for n in archive.namelist() if not n.endswith("/")]
    inside = {n.removeprefix("pawnwire/") for n in names if n.startswith("pawnwire/")}
    wanted = {p.relative_to(root).as_posix() for p in wheel_sources(root)}
    outside = {n for n in names if not n.startswith("pawnwire/") and not re.match(r"pawnwire-[^/]+\.dist-info/", n)}
    return sorted([f"missing: {n}" for n in wanted - inside] + [f"not product: {n}" for n in inside - wanted | outside])


def build(root, out):
    done = subprocess.run([UV, "build", "--wheel", "--out-dir", str(out), str(root)], capture_output=True, text=True,
                          errors="replace", timeout=300)
    if done.returncode:
        raise AssertionError(done.stdout + done.stderr)
    return next(out.glob("*.whl"))


def copy_product(root):
    for path in (*wheel_sources(ROOT), ROOT / "pyproject.toml"):
        write(root / path.relative_to(ROOT), path.read_bytes())
    return root


@unittest.skipUnless(UV, "needs uv")
class WheelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = temporary(cls)
        planted = copy_product(cls.root / "planted")
        write(planted / "tools/Build.ps1", "x")
        write(planted / "PawnWire/Source/PawnWire/Private/TestHost.marker", "x")
        config = (planted / "pyproject.toml").read_text(encoding="utf-8").replace('"cli", ', '"cli", "tools", ').replace('"skills", ', "")
        write(planted / "pyproject.toml", config)
        with ThreadPoolExecutor(2) as pool:
            cls.wheel, cls.planted = pool.map(build, (ROOT, planted), (cls.root / "dist", cls.root / "bad"))

    def test_the_wheel_is_the_product(self):
        self.assertEqual(problems(self.wheel), [])

    def test_generated_plugin_filter_is_local_only(self):
        source = copy_product(self.root / "used")
        name = "PawnWire/Config/FilterPlugin.ini"
        write(source / name, "[FilterPlugin]")
        self.assertEqual(problems(self.wheel, source), [])
        extra = shutil.copy(self.wheel, self.root / "extra.whl")
        with zipfile.ZipFile(extra, "a") as archive:
            archive.writestr("pawnwire/" + name, "[FilterPlugin]")
        self.assertEqual(problems(extra, source), ["not product: " + name])

    def test_a_development_file_and_a_missing_product_file_are_found(self):
        found = problems(self.planted)
        self.assertIn("not product: tools/Build.ps1", found)
        self.assertIn("missing: skills/pawnwire/SKILL.md", found)
        self.assertEqual(len(found), 1 + len(files(ROOT / "skills")) + 1)       # and the marker, which ROOT does not have
        with zipfile.ZipFile(self.planted) as archive:
            archive.extractall(self.root / "unpacked")
        self.assertEqual(only_for_tests(self.root / "unpacked/pawnwire/PawnWire"), ["Source/PawnWire/Private/TestHost.marker"])

    def test_the_configuration_names_the_product_list(self):
        config = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        listed = json.loads(re.search(r"^only-include = (\[.*\])$", config, re.M)[1])
        self.assertEqual(listed, [*(entry.rstrip("/") for entry in PRODUCT), *EXAMPLES])
        self.assertRegex(config, r"(?m)^dependencies = \[\]")

    def test_names_version_and_line_ends(self):
        with zipfile.ZipFile(self.wheel) as archive:
            info = next(n for n in archive.namelist() if n.endswith("entry_points.txt"))
            scripts = configparser.ConfigParser()
            scripts.read_string(archive.read(info).decode())
            self.assertEqual(dict(scripts["console_scripts"]), {"pw": "pawnwire.cli.pw:main", "pawnwire": "pawnwire.cli.pw:main"})
            for path in archive.namelist():
                if path.startswith("pawnwire/") and not path.endswith((".png", ".cmd")):
                    self.assertNotIn(b"\r\n", archive.read(path), f"CRLF in wheel member {path}")
            launcher = archive.read("pawnwire/pw.cmd")
            self.assertEqual(launcher.count(b"\n"), launcher.count(b"\r\n"), "cmd.exe can lose a label without CRLF")
        name = json.loads((ROOT / "PawnWire/PawnWire.uplugin").read_text(encoding="utf-8"))["VersionName"]
        # Python writes a candidate in its own way: 1.0.0-rc.1 becomes 1.0.0rc1.
        self.assertEqual(self.wheel.name, f"pawnwire-{name.replace('-rc.', 'rc')}-py3-none-any.whl")

    def test_inputs_help_from_the_wheel(self):
        done = subprocess.run([UV, "tool", "run", "--from", str(self.wheel), "pw", "inputs", "--help"],
                              cwd=self.root, capture_output=True, text=True, timeout=300)
        self.assertEqual(done.returncode, 0, done.stderr)
        help_text = " ".join(done.stdout.split())
        for value in ("@6+20", "6 through 25", "Gamepad_RightTriggerAxis", "Digital triggers"):
            self.assertIn(value, help_text)

    def test_a_dry_run_from_the_wheel_alone(self):
        engine = make_engine(self.root / "UE")
        def one(modules):
            folder = self.root / f"Проєкт {modules}"
            make_project(folder)
            write(folder / "CLAUDE.md", "x")
            before = snapshot(folder)
            # UE_SDKS_ROOT leaves the compiler to Unreal, so this passes on a machine without one.
            done = subprocess.run([UV, "tool", "run", "--from", str(self.wheel), "pw", "install", "--project", ".", "--engine", str(engine),
                                   "--modules", modules, "--dry-run", "--json"], cwd=folder, capture_output=True, text=True, timeout=300,
                                  env={**os.environ, "UE_SDKS_ROOT": "x"})
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            answer = json.loads(done.stdout)
            self.assertEqual(answer["status"], "planned")
            self.assertIn("Plugins/PawnWire/CLI/cli/pw.py", answer["files"])
            if modules != "reader":
                for name in ("multiplayer.md", "multiplayer-cases.md"):
                    self.assertIn(f"Plugins/PawnWire/CLI/skills/pawnwire/references/{name}", answer["files"])
            self.assertEqual("Plugins/PawnWire/PawnWire.uplugin" in answer["files"], modules != "reader")
            self.assertEqual(snapshot(folder), before)
            self.assertFalse([n for n in answer["files"] if "WireCar" in n], "a plain install holds no example")
        def example():
            folder = self.root / "example"
            make_project(folder)
            done = subprocess.run([UV, "tool", "run", "--from", str(self.wheel), "pw", "install", "--project", ".", "--engine",
                                   str(engine), "--example", "car", "--dry-run", "--json"], cwd=folder, capture_output=True,
                                  text=True, timeout=300, env={**os.environ, "UE_SDKS_ROOT": "x"})
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertIn("Plugins/WireCar/WireCar.uplugin", json.loads(done.stdout)["files"])
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(one, ("both", "bridge", "recorder", "reader")))
        example()


if __name__ == "__main__":
    unittest.main()
