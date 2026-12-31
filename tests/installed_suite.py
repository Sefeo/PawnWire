# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""External observer for disposable, installed Workshop suites. No checkout on the worker path."""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET


def digest(path):
    with path.open("rb") as stream:
        result = hashlib.sha256()
        while chunk := stream.read(1048576):
            result.update(chunk)
        return result.hexdigest()


def snapshot(root, cases):
    inputs = [root/"WireTest.uproject"]
    for folder in (root/"Content", root/"Config", root/"Plugins", root/"Saved/SaveGames", cases):
        for path in folder.rglob("*"):
            if path.is_file() and not {"Intermediate", "__pycache__"}.intersection(path.parts):
                inputs.append(path)
    return {str(path): digest(path) for path in inputs}


def run(engine, root, cases, out, fault):
    project = root/"WireTest.uproject"
    assert project.is_file() and (root/"Plugins/Workshop").is_dir() and fault in ("0", "1", "mixed")
    mixed = fault == "mixed"
    fault = "1" if mixed else fault
    cli = root/"Plugins/PawnWire/CLI/cli/pw.py"
    assert cli.is_file() and (root/"Plugins/PawnWire/install.json").is_file()
    out.mkdir()
    before = snapshot(root, cases)
    config = root/"Config/DefaultEngine.ini"
    ini = config.read_text(encoding="utf-8-sig")
    (out/"before.json").write_text(json.dumps(before, indent=2))
    args = [sys.executable, "-E", "-B", str(cli), "suite", str(cases), "--project", str(project),
            "--map", "/Game/ThirdPerson/Lvl_ThirdPerson", "--engine", str(engine), "--output", str(out/"report")]
    # The installed script imports its siblings directly. Ignore PYTHONPATH but keep its own directory.
    env = dict(os.environ, LOCALAPPDATA=str(out/"store"), WORKSHOP_DOUBLE_USE=fault,
               PAWNWIRE_OUTPUT_DIR=str(out/"private"))
    started = datetime.now().astimezone().isoformat()
    begin = time.monotonic()
    with (out/"worker.log").open("xb") as stream:
        process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                                   cwd=out, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            code = process.wait(360)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(15)
            raise
    print("exit", code, "elapsed", round(time.monotonic()-begin, 2), started)
    print((out/"worker.log").read_text(errors="replace")[-400:])
    log = root/"Saved/Logs/WireTest.log"
    if log.is_file():
        shutil.copyfile(log, out/"editor.log")
    after = snapshot(root, cases)
    changes = [p for p in set(before) | set(after) if before.get(p) != after.get(p)]
    print("changed inputs", changes[:5])
    report = out/"report"
    data = json.loads((report/"suite.json").read_bytes())
    tests = ET.parse(report/"junit.xml").getroot()
    expected = 2 if mixed else int(fault)
    assert code == data["exit"] == expected and data["closed"] and int((report/"complete").read_text()) == code
    assert tests.get("tests") == str(2+mixed) and tests.get("failures") == fault and tests.get("errors") == str(int(mixed))
    assert [c.get("name") for c in tests] == [r["name"] for r in data["cases"]]
    receipts = [json.loads((report/r["receipt"]).read_bytes()) for r in data["cases"]]
    assert len({r["world"] for r in receipts}) == 2+mixed
    assert receipts[0]["bindings"]["result2.uses"] == 1 + int(fault)
    assert receipts[-1]["bindings"]["player.uses"] == 0
    if mixed:
        assert receipts[1]["status"] == "wrong_start" and not receipts[1].get("first_input")
        assert receipts[1]["guard_index"] == 2 and receipts[1]["guard_phase"] == "before"
    text = (out/"editor.log").read_text(errors="replace")
    assert text.count("PW14 double="+fault) == 2+mixed and text.count("PW14 use entry") == 1
    worlds = text.split("PW14 double="+fault)[1:]
    if mixed:
        assert "PW14 " not in worlds[1]
    assert worlds[-1].count("PW14 T down") == worlds[-1].count("PW14 T up") == 1
    assert "PW14 use kind=crate uses="+str(1+int(fault)) in text
    print("startup messages", text.count("LogAutomationTest: Error: Condition failed"))
    if changes == [str(config)] and (mixed or root.parent.name in ("57", "58")):
        # A cold Third Person template can initialize Android File Server once.
        section = "[/Script/AndroidFileServerEditor.AndroidFileServerRuntimeSettings]"
        base, sep, extra = config.read_text(encoding="utf-8-sig").partition(section)
        assert sep and section not in ini and base.rstrip() == ini.rstrip()
        assert "[" not in extra and "SecurityToken=" in extra
        print("first-launch Android File Server section only")
    else:
        assert not changes


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:5]), sys.argv[5])
