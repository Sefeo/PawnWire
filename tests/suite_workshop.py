# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Exercise the suite lifecycle in a disposable built host before installed qualification."""
import json
import os
from pathlib import Path
import sys

from cli import pw, suite
from tests import report_block


def run(engine, project, source, root):
    assert project.name == "WireTest.uproject" and (project.parent/"Saved/DoubleUse.off").is_file()
    assert os.environ["WORKSHOP_DOUBLE_USE"] in ("0", "1")
    cases = root / "cases"
    cases.mkdir(parents=True)
    (cases/"a-use.pw.json").write_bytes(source.read_bytes())
    mixed = os.environ.get("WORKSHOP_MIXED") == "1"
    if mixed:
        dirty = json.loads(source.read_bytes())
        dirty["start"]["facts"][1][2] = 1
        dirty["checks"] = [["result2.uses", "==", 0]]
        (cases/"aa-mismatch.pw.json").write_text(json.dumps(dirty))
    control = dict(version=1, steps=["key T --ticks 3", "bind player workshop.player", "bind item workshop.selection"],
                   checks=[["player.uses", "==", 0], ["item.hovered_kind", "==", "crate"]])
    (cases/"b-control.pw.json").write_text(json.dumps(control))
    args = pw.parse(["suite", str(cases), "--project", str(project), "--map", "/Game/ThirdPerson/Lvl_ThirdPerson",
                     "--output", str(root/"report"), "--engine", str(engine)])
    rows = []
    args.output.mkdir()
    prepared = suite.discover(pw, args, rows)
    print("prepared", rows, flush=True)
    with report_block.watched(project):
        suite.launch(pw, args, prepared, engine/"Engine/Binaries/Win64/UnrealEditor.exe")
    code = suite.publish(args.output, rows, "", True)
    print(code, rows)
    assert code == (2 if mixed else int(os.environ["WORKSHOP_DOUBLE_USE"]))
    assert rows[-1]["outcome"] == "pass"
    if mixed:
        assert rows[1]["reason"] == "wrong_start"
        assert rows[0]["outcome"] == "failure"


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
