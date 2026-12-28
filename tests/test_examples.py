# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""The examples stay whole: each case loads and names facts and fields that its adapter really declares."""
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from cli import scenarios

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
GENRES = ("minimal", "car", "combat", "strategy", "groups")
POWERSHELL = shutil.which("powershell.exe")

# What New-Example.ps1 takes from an engine, in a few empty files.
ENGINE = {
    "TP_ThirdPersonBP": ("High/LevelPrototyping", "High/Characters", "High/Input", "Standard/Variant_Combat"),
    "TP_TopDownBP": ("Standard/Cursor", "Standard/Variant_Strategy"),
    "TP_VehicleAdvBP": ("Standard/Vehicles",),
}


def text(literal):
    """The value of one C++ string argument, which may be split over several lines."""
    return "".join(re.findall(r'"((?:[^"\\]|\\.)*)"', literal))


def names_of(schema):
    """The names in a schema such as name:string,value:number."""
    return [f.split(":")[0] for f in schema.split(",") if f]


# One C++ string literal.
LITERAL = r'TEXT\(("(?:[^"\\]|\\.)*")\)'


def declared(folder):
    """Each capability's meaning, field names and argument names, from the C++ and JSON of one example."""
    found = {}
    for source in folder.glob("Wire*/Source/**/*.cpp"):
        code = source.read_text(encoding="utf-8")
        rows = {variable: [name, "", ""] for variable, name in re.findall(r'(\w+)\.Name=TEXT\("([\w.]+)"\)', code)}
        for variable, row in rows.items():
            for index, key in ((1, "Meaning"), (2, "Fields")):
                match = re.search(rf"\b{variable}\.{key}=TEXT\((.*?)\);", code, re.S)
                row[index] = text(match[1]) if match else ""
        # A helper that builds a fact: auto X=Fact(TEXT(name), TEXT(meaning), TEXT(fields), ...)
        for match in re.finditer(rf"auto (\w+)=Fact\(\s*{LITERAL},\s*{LITERAL},\s*{LITERAL}", code):
            rows[match[1]] = [text(match[2]), text(match[3]), text(match[4])]
        for variable, (name, meaning, fields) in rows.items():
            args = re.search(rf"\b{variable}\.Args=TEXT\((.*?)\);", code, re.S)
            found[name] = meaning, names_of(fields), names_of(text(args[1])) if args else []
    for binding in folder.glob("adapters/*.json"):
        row = json.loads(binding.read_text(encoding="utf-8"))
        found[row["name"]] = row["meaning"], ["value"] if row["kind"] == "fact" else [], []
    return found


def unlimited(descriptor):
    """The plugin references of one .uplugin that reach further than editor builds."""
    return [row["Name"] for row in json.loads(descriptor)["Plugins"] if row.get("TargetAllowList") != ["Editor"]]


class ExamplesTest(unittest.TestCase):
    def test_each_example_is_complete(self):
        script = (EXAMPLES / "New-Example.ps1").read_text(encoding="utf-8")
        for genre in GENRES:
            with self.subTest(genre):
                self.assertRegex(script, rf"(?m)^    {genre} +=")
                self.assertEqual(len(list((EXAMPLES / genre).glob("*.pw.json"))), 1)
                self.assertTrue(declared(EXAMPLES / genre))

    def test_a_case_reads_only_what_its_adapter_declares(self):
        for genre in GENRES:
            facts = declared(EXAMPLES / genre)
            for path in (EXAMPLES / genre).glob("*.pw.json"):
                with self.subTest(path.name):
                    case = scenarios.load_case(path)
                    bound = {}
                    for step in case["steps"]:
                        words = step.split()
                        used = next((w for w in words if w.lstrip("@") in facts), None)
                        if used:
                            _, fields, args = facts[used.lstrip("@")]
                            if words[0] == "bind":
                                bound[words[1]] = fields
                            # A bind passes arguments; a wait or expect compares fields.
                            allowed = args if words[0] == "bind" else fields
                            for word in words[words.index(used) + 1:]:
                                name = word.split("=")[0]
                                self.assertTrue("=" not in word or name in ("within", "timeout_ms") or name in allowed, step)
                    self.assertTrue(any(name in " ".join(case["steps"]) for name in facts), "the case ignores its adapter")
                    for field, _, expected in case["checks"]:
                        for name in (field, expected[1:] if str(expected).startswith("$") else ""):
                            label, _, key = str(name).partition(".")
                            if label in bound:
                                self.assertIn(key, bound[label])

    def test_the_core_would_accept_each_capability(self):
        """It refuses a longer meaning or more fields at start, with one line in the log."""
        for genre in GENRES:
            for name, (meaning, fields, args) in declared(EXAMPLES / genre).items():
                with self.subTest(name):
                    self.assertTrue(0 < len(meaning) <= 256, len(meaning))
                    self.assertLessEqual(len(fields), 8)
                    self.assertLessEqual(len(args), 8)

    def test_an_adapter_stays_short(self):
        for plugin in EXAMPLES.glob("*/Wire*"):
            with self.subTest(plugin.name):
                code = [*plugin.glob("Source/**/*.cpp"), *plugin.glob("Source/**/*.h")]
                self.assertTrue(code)
                limit = 160 if plugin.parent.name == "groups" else 100    # groups registers nine names
                self.assertLess(sum(len(f.read_text(encoding="utf-8").splitlines()) - 1 for f in code), limit)    # without its license line

    def test_the_groups_adapter_registers_the_six_groups(self):
        source = (EXAMPLES / "groups/WireWorkshop/Source/WireWorkshop/Private/WireWorkshop.cpp").read_text(encoding="utf-8")
        reports = set(re.findall(r'(?:AddList|AddReport)\(TEXT\("([\w.]+)"\)', source))
        names = set(declared(EXAMPLES / "groups")) | reports
        self.assertEqual(names, {"workshop." + name for name in
                                 ("player", "resources", "resource", "selection", "entities", "entity", "nearest", "event", "diagnostics")})
        args = {name: entry[2] for name, entry in declared(EXAMPLES / "groups").items()}
        self.assertEqual((args["workshop.resource"], args["workshop.entity"]), (["name"], ["id"]))
        self.assertEqual(args["workshop.player"], [])

    def test_the_groups_adapter_names_no_item_of_the_game(self):
        """A new tool, resource or object then needs no adapter change."""
        game = (EXAMPLES / "groups/Workshop/Source/Workshop/Private/Workshop.cpp").read_text(encoding="utf-8")
        items = {name for row in re.findall(r"^        \{TEXT\(.*\},$", game, re.M) for name in re.findall(r'TEXT\("(\w+)"\)', row)}
        self.assertLessEqual({"press", "torch", "steam", "oil", "crate", "drone"}, items)
        for source in (EXAMPLES / "groups/WireWorkshop").glob("Source/**/*.cpp"):
            code = source.read_text(encoding="utf-8").lower()
            self.assertEqual([item for item in items if re.search(rf"\b{item.lower()}\b", code)], [])

    def test_a_printed_command_has_no_json_argument(self):
        """Windows PowerShell 5.1 drops the double quotes inside '{"NAME": ...}', and the command is then refused."""
        def broken(page):
            return re.findall(r"""\S+ '[^'`\n]*[{\[]\"[^'\n]*'""", page)
        for path in (ROOT / "skills").rglob("*.md"):
            with self.subTest(path.name):
                self.assertEqual(broken(path.read_text(encoding="utf-8")), [])
        self.assertTrue(broken("""`adapter verify A --args '{"A":{"cell":2}}'`"""))
        self.assertEqual(broken("`adapter read A cell=2` or `plan 'aim Gate; shot'`"), [])

    def test_an_adapter_enables_its_plugins_for_the_editor_only(self):
        """A reference without the limit puts PawnWire.uplugin back into a packaged game."""
        found = {path.name: path.read_text(encoding="utf-8") for path in EXAMPLES.glob("*/Wire*/*.uplugin")}
        self.assertEqual(len(found), 4)
        for name in ("groups.md", "providers.md"):    # the two templates that an agent copies
            page = (ROOT / "skills/pawnwire-adapter/references" / name).read_text(encoding="utf-8")
            blocks = [block for block in re.findall(r"```json\n(.*?)```", page, re.S) if '"Plugins"' in block]
            self.assertEqual(len(blocks), 1, name)
            found[name] = blocks[0]
        for name, text_of in found.items():
            with self.subTest(name):
                self.assertEqual(unlimited(text_of), [])
        planted = '{"Plugins":[{"Name":"PawnWire","Enabled":true},{"Name":"Game","Enabled":true,"TargetAllowList":["Editor"]}]}'
        self.assertEqual(unlimited(planted), ["PawnWire"])

    def test_the_readme_names_every_case(self):
        readme = (EXAMPLES / "README.md").read_text(encoding="utf-8")
        for path in EXAMPLES.rglob("*.pw.json"):
            name = path.relative_to(EXAMPLES).as_posix()
            with self.subTest(name):
                self.assertIn(name, readme)


@unittest.skipUnless(POWERSHELL, "needs Windows PowerShell")
class ScriptTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.templates = self.root / "engine/Templates"
        for template, packs in ENGINE.items():
            base = self.templates / template
            (base / "Config").mkdir(parents=True)
            (base / f"{template}.uproject").write_text('{"Plugins":[{"Name":"ControlRig","Enabled":true}]}')
            (base / "Config/DefaultEngine.ini").write_text("[Maps]\nGameDefaultMap=/Game/Old\n")
            for folder in (base / "Content", *(self.pack(p) / "Content" for p in packs)):
                folder.mkdir(parents=True)
                (folder / f"{template}.uasset").touch()

    def pack(self, name):
        return self.templates / "TemplateResources" / name

    def make(self, name="project", genres=GENRES):
        """The new project's folder, the exit code and everything the script said, without its line breaks."""
        target = self.root / name
        command = (f"& '{EXAMPLES / 'New-Example.ps1'}' -EngineRoot '{self.root / 'engine'}' "
                   f"-Destination '{target}' -Genre {','.join(genres)} -NoBuild")
        done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
                              capture_output=True, text=True, errors="replace", timeout=60)
        return target, done.returncode, re.sub(r"\s+", "", done.stdout + done.stderr)

    def test_a_complete_engine_gives_every_example(self):
        for kind in ("__ExternalActors__", "__ExternalObjects__"):
            (self.pack("Standard/Variant_Combat") / kind).mkdir()
            (self.pack("Standard/Variant_Combat") / kind / "door.uasset").touch()
        target, code, said = self.make()
        self.assertEqual(code, 0, said)
        for path in ("Content/Characters", "Content/Vehicles", "Content/Cursor", "Content/Variant_Combat",
                     "Content/Variant_Strategy", "Content/__ExternalActors__/Variant_Combat/door.uasset",
                     "Plugins/WireCar/WireCar.uplugin", "Plugins/PawnWire/PawnWire.uplugin",
                     "Plugins/Workshop/Workshop.uplugin", "Plugins/WireWorkshop/WireWorkshop.uplugin",
                     ".pawnwire/adapters/jump.json"):
            self.assertTrue((target / path).exists(), path)
        # Strategy has no external actors here. That stops nothing, but it is said.
        self.assertIn("Variant_Strategy/__ExternalActors__doesnotexist", said)
        self.assertNotIn("Variant_Combat/__ExternalActors__doesnotexist", said)

    def test_a_missing_part_is_named_before_anything_is_copied(self):
        shutil.rmtree(self.pack("High/Characters"))
        (self.pack("Standard/Variant_Combat") / "Content/TP_ThirdPersonBP.uasset").unlink()
        target, code, said = self.make(genres=("combat",))
        self.assertNotEqual(code, 0)
        self.assertIn("High/Characters/Content", said)
        self.assertIn("Variant_Combat/Content", said)
        self.assertNotIn("High/Input", said)
        self.assertFalse(target.exists())
        # The car uses neither.
        self.assertEqual(self.make("other", ("car",))[1], 0)

    def test_a_missing_template_is_named(self):
        shutil.rmtree(self.templates / "TP_VehicleAdvBP")
        target, code, said = self.make(genres=("minimal", "car"))
        self.assertNotEqual(code, 0)
        self.assertIn("TP_VehicleAdvBP.uproject", said)
        self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
