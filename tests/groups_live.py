# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Does a new item of the game show up in an adapter that did not change?

The test project holds the groups example's game and one or more adapters, each under its own name prefix.
Record the adapters' files, add the README's tool, resource and object kind to the game, rebuild, start the
editor again, then run the check:

  py -3 -m tests.groups_live record HASHES PREFIX=ADAPTER_FOLDER [...]
  py -3 -m tests.groups_live check HASHES PID PREFIX [...] [--fail PREFIX ...]

It knows the adapters only by their prefix. It exits 0 when every PREFIX passes every check and every
--fail prefix, an adapter in the old shape, fails at least one.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from cli import pw
from tests.live import session

# The three rows that the README of the example adds, and what they lead to on screen.
RESOURCE, AMOUNT, TOOL, KIND, EVENT = "charge", 60, "magnet", "coil", "pulled"
ENTITY = KIND + "-3"                          # The third object that Play spawns.
SETUP = ("Three", "T", "T", "T", "E")         # The third tool, the third object hovered, then selected.
ROOT = Path(__file__).resolve().parents[1]


def digest(folder):
    """One hash of an adapter's own files. Build output does not count."""
    folder = Path(folder)
    files = sorted(path for path in folder.rglob("*") if path.is_file()
                   and path.relative_to(folder).parts[0] not in ("Binaries", "Intermediate"))
    assert files, f"no adapter files under {folder}"
    total = hashlib.sha256()
    for path in files:
        total.update(path.relative_to(folder).as_posix().encode())
        total.update(hashlib.sha256(path.read_bytes()).digest())
    return total.hexdigest()


def holds(value, wanted):
    """Whether any value anywhere in a reply equals wanted. A longer text that contains it does not count."""
    if isinstance(value, dict):
        return any(holds(item, wanted) for item in value.values())
    if isinstance(value, list):
        return any(holds(item, wanted) for item in value)
    return value == wanted


def run(call, *words):
    return pw.execute(call, pw.parse(list(words)))


def named(rows, prefix):
    return [row for row in rows if row["name"].startswith(prefix + ".")]


def text_argument(row):
    """The argument name of a fact that takes exactly one text."""
    parts = [part for part in row.get("args", "").split(",") if part]
    if row["kind"] == "fact" and len(parts) == 1 and parts[0].endswith(":string"):
        return parts[0].split(":")[0]
    return None


def by_value(call, facts, value):
    """The replies of the facts that read this one item by its name or ID."""
    replies = []
    for row in facts:
        argument = text_argument(row)
        if argument:
            reply = run(call, "adapter", "read", row["name"], f"{argument}={value}")
            if reply["status"] == "ok":
                replies.append(reply.get("fields", {}))
    return replies


def reading(call, prefix, adapters, reports, owner):
    """What the lists and facts of one adapter say about the new items, before anything spends them."""
    facts = [row for row in named(adapters, prefix) if row["kind"] == "fact"]
    lists = [run(call, "inspect", owner, "--report", row["name"]) for row in named(reports, prefix)]
    now = [run(call, "adapter", "read", row["name"]) for row in facts if not row.get("args")]
    return {
        "new resource in a list": holds(lists, RESOURCE),
        "new resource by name": any(holds(fields, AMOUNT) for fields in by_value(call, facts, RESOURCE)),
        "new tool as the player's": any(holds(reply.get("fields", {}), TOOL) for reply in now),
        "new object in a list": holds(lists, ENTITY),
        "new object by ID": any(holds(fields, KIND) for fields in by_value(call, facts, ENTITY)),
    }


def heard(call, prefix, adapters):
    """Whether an event of one adapter reports a use of the new tool."""
    for row in named(adapters, prefix):
        # Each wait needs a decision of its own, so every event name tried gets one use.
        if row["kind"] == "event" and holds(run(call, "plan", f"key F; adapter wait {row['name']}"), EVENT):
            return True
    return False


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    modes = parser.add_subparsers(dest="mode", required=True)
    record = modes.add_parser("record")
    record.add_argument("hashes", type=Path)
    record.add_argument("adapters", nargs="+", help="PREFIX=ADAPTER_FOLDER")
    live = modes.add_parser("check")
    live.add_argument("hashes", type=Path)
    live.add_argument("pid", type=int)
    live.add_argument("prefixes", nargs="+")
    live.add_argument("--fail", nargs="+", default=[])
    args = parser.parse_args(arguments)

    if args.mode == "record":
        rows = {prefix: dict(folder=folder, sha256=digest(folder))
                for prefix, folder in (item.split("=", 1) for item in args.adapters)}
        args.hashes.write_text(json.dumps(rows, indent=1), encoding="utf-8")
        print(json.dumps(rows, indent=1))
        return 0

    saved = json.loads(args.hashes.read_text(encoding="utf-8"))
    good = True
    # A new Play, so that the new object is the third one and every resource is full.
    subprocess.run([sys.executable, str(ROOT / "cli" / "pw.py"), "--pid", str(args.pid), "play", "restart", "--any"],
                   check=True, capture_output=True, timeout=180)
    with session(args.pid) as call:
        for key in SETUP:
            pressed = run(call, "key", key)
            assert pressed["status"] in ("completed", "delivered"), pressed
        catalog = run(call, "adapters")
        reports = call("describe").get("report_descriptors", [])
        owners = run(call, "nearby", "--class", "Workshop", "--cm", "100000")
        owner = owners["actors"][0]["handle"]
        prefixes = args.prefixes + args.fail
        # Every reading comes first, so that no adapter sees what another one's use has spent.
        readings = {prefix: reading(call, prefix, catalog["adapters"], reports, owner) for prefix in prefixes}
        for prefix in prefixes:
            results = readings[prefix]
            results["event of the new kind"] = heard(call, prefix, catalog["adapters"])
            same = digest(saved[prefix]["folder"]) == saved[prefix]["sha256"]
            results["adapter files unchanged"] = same
            passed = all(results.values())
            expected = prefix not in args.fail
            # The old shape has to fail on the new items, not because its files changed.
            good = good and passed == expected and same
            print(f"{prefix}: {'PASS' if passed else 'FAIL'} (expected {'PASS' if expected else 'FAIL'})")
            for name, value in results.items():
                print(f"  {'ok  ' if value else 'MISS'} {name}")
    print("GROUPS PASS" if good else "GROUPS FAIL")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
