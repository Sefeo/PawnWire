# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""The terminal picture quotes the staged cast in docs/validation.md. It must not show an older run.

If this fails after changing the saved cast: py -3 tools/pictures/build.py
"""
import re
import subprocess
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PICTURE = "docs/assets/terminal.svg"
ENTRY = "## A staged cast interruption"
BUILD = ROOT / "tools/pictures/build.py"
SVG = "{http://www.w3.org/2000/svg}"


def quoted(page):
    """The command and the reply lines of the PawnWire part of ENTRY."""
    lines = page.splitlines()
    start = lines.index("### PawnWire", lines.index(ENTRY))
    end = next(i for i in range(start + 1, len(lines)) if lines[i].startswith("#"))
    fences = [i for i in range(start, end) if lines[i].startswith("```")]
    if len(fences) != 4:
        raise ValueError("expected one command block and one reply block")
    return lines[fences[0] + 1:fences[1]] + lines[fences[2] + 1:fences[3]]


def differences(page, picture):
    """What the picture's words and title say that the entry does not, and the reverse."""
    root = ET.fromstring(picture)
    shown, source, found = root.find(SVG + "desc").text.split("\n"), quoted(page), []
    # The effect's setup is the only thing the picture may leave out, one mark for each run of such lines.
    expected = []
    for line in source:
        line = "  \u2026" if line.startswith("  fx ") else line
        if not (line == "  \u2026" and expected[-1] == line):
            expected.append(line)
    if shown != expected:
        found.append(f"words: the picture shows {shown}, the entry gives {expected}")
    times = dict(reversed([(m[2], int(m[1])) for m in (re.match(r" +(\d+)ms (\w+)", line) for line in source) if m]))
    expected = [times["montage_interrupted"] - times["montage_start"], times["activated"]]
    title = [int(n) for n in re.findall(r"\d+", root.find(SVG + "title").text)]
    if title != expected:
        found.append(f"title: the picture says {title} ms, the entry gives {expected}")
    return found


class TerminalPicture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = (ROOT / "docs/validation.md").read_text(encoding="utf-8")
        cls.picture = (ROOT / PICTURE).read_text(encoding="utf-8")

    def test_picture_shows_the_entry(self):
        self.assertEqual([], differences(self.page, self.picture))

    def test_any_changed_number_is_found(self):
        def bumps(text, start, end):
            for m in re.finditer(r"\d", text[start:end]):
                at = start + m.start()
                yield text[max(0, at - 20):at + 1], text[:at] + str((int(m[0]) + 1) % 10) + text[at + 1:]

        start = 0
        for line in quoted(self.page):
            start = self.page.index(line, start if start else self.page.index(ENTRY))
            if not line.startswith("  fx "):
                for place, page in bumps(self.page, start, start + len(line)):
                    with self.subTest(file="docs/validation.md", at=place):
                        self.assertTrue(differences(page, self.picture))
        for place, picture in bumps(self.picture, self.picture.index("<title>"), self.picture.index("</desc>")):
            with self.subTest(file=PICTURE, at=place):
                self.assertTrue(differences(self.page, picture))

    @unittest.skipUnless(BUILD.is_file(), "the drawing code is not part of this copy")
    def test_committed_drawings_match_the_drawing_code(self):
        """The words above are only the description. This compares the drawn letters too."""
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import build; "
                "bad = [n for n, d in build.drawings().items() if (build.ASSETS / n).read_text(encoding='utf-8') != d]; "
                "sys.exit(f'redraw with py -3 tools/pictures/build.py: {bad}' if bad else 0)")
        done = subprocess.run([sys.executable, "-B", "-c", code, str(BUILD.parent)], capture_output=True, text=True, errors="replace", timeout=60)
        self.assertEqual(0, done.returncode, done.stderr)


if __name__ == "__main__":
    unittest.main()
