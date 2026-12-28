# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""List every file that is missing, added or different between two folders or two wheels.

    py -3 tools/compare_releases.py OLD NEW [--expect FROM=TO ...]

--expect names a change that is meant to be there, such as a new version number. A file or a path that differs only by
such changes is listed apart. Exit codes: 0 nothing else differs, 1 something does, 2 the comparison could not run.
"""
import argparse
import difflib
from pathlib import Path
import sys
import zipfile


def read(source):
    """{path: bytes} of a wheel or of a folder. A checkout's .git and Python's caches are no part of a release."""
    source = Path(source)
    if source.is_dir():
        found = {}
        for path in sorted(source.rglob("*")):
            name = path.relative_to(source).as_posix()
            if path.is_file() and not {".git", "__pycache__"} & set(name.split("/")):
                found[name] = path.read_bytes()
        return found
    with zipfile.ZipFile(source) as archive:
        return {name: archive.read(name) for name in archive.namelist() if not name.endswith("/")}


def replaced(data, expect):
    for old, new in expect:
        data = data.replace(old.encode(), new.encode())
    return data


def lines(old, new, name):
    """The differing lines of a text file, or a word on why there are none."""
    if b"\0" in old + new:
        return ["    binary file"]
    if old.replace(b"\r\n", b"\n") == new.replace(b"\r\n", b"\n"):
        return ["    only the line ends differ"]
    a, b = (data.decode("utf-8", "replace").splitlines() for data in (old, new))
    return ["    " + line for line in list(difflib.unified_diff(a, b, name, name, lineterm="", n=0))[2:]]


def compare(old, new, expect=()):
    """{missing, added, different: [(name, lines)], expected: [name]} of two {path: bytes}."""
    moved = {replaced(name.encode(), expect).decode(): name for name in old}
    result = {"missing": [], "added": sorted(set(new) - set(moved)), "different": [], "expected": []}
    for wanted, name in sorted(moved.items()):
        if wanted not in new:
            result["missing"].append(name)
        elif old[name] == new[wanted]:
            if name != wanted:
                result["expected"].append(f"{name} -> {wanted}")
        elif replaced(old[name], expect) == new[wanted]:
            result["expected"].append(wanted)
        else:
            result["different"].append((wanted, lines(replaced(old[name], expect), new[wanted], wanted)))
    # A wheel's RECORD holds the hashes of the other files, so it changes with every one of them.
    if expect and not result["missing"] and not result["added"]:
        record = [row for row in result["different"] if row[0].endswith(".dist-info/RECORD")]
        if record and len(result["different"]) == len(record) and result["expected"]:
            result["different"] = []
            result["expected"] += [f"{name} (the hashes of the files above)" for name, _ in record]
    return result


def report(result):
    out = [f"missing: {name}" for name in result["missing"]] + [f"added: {name}" for name in result["added"]]
    for name, detail in result["different"]:
        out += [f"different: {name}", *detail]
    out += [f"expected: {name}" for name in result["expected"]]
    counts = {key: len(value) for key, value in result.items()}
    out.append(f"{counts['missing']} missing, {counts['added']} added, {counts['different']} different, "
               f"{counts['expected']} expected")
    return "\n".join(out)


def differs(result):
    return bool(result["missing"] or result["added"] or result["different"])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("old")
    parser.add_argument("new")
    parser.add_argument("--expect", action="append", default=[], metavar="FROM=TO")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(errors="backslashreplace")
    expect = [item.split("=", 1) for item in args.expect]
    if any(len(pair) != 2 or not pair[0] for pair in expect):
        parser.error("--expect takes FROM=TO")
    try:
        old, new = read(args.old), read(args.new)
        if not old or not new:
            raise OSError("one side holds no file")
    except (OSError, zipfile.BadZipFile) as error:
        print(f"Cannot compare: {error}", file=sys.stderr)
        return 2
    result = compare(old, new, expect)
    print(report(result))
    return int(differs(result))


if __name__ == "__main__":
    sys.exit(main())
