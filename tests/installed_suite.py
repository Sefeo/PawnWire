# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""External observer for disposable, installed Workshop suites. No checkout on the worker path.

    python -m tests.installed_suite ENGINE HOST CASES OUT FAULT

FAULT is 0, 1 or mixed for the earlier two or three case suites. `four` runs tests/fixtures/SuiteFour and `total` runs
tests/fixtures/SuiteTotal with a total limit of TOTAL seconds, a sixth argument. Both need the Workshop of
tests/stage_double_use.py.
"""
import ctypes
from ctypes import wintypes
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))    # suite_night runs this file with -I.
from tests import report_block    # noqa: E402


def digest(path):
    with path.open("rb") as stream:
        result = hashlib.sha256()
        while chunk := stream.read(1048576):
            result.update(chunk)
        return result.hexdigest()


class Processes:
    """Every process which the suite worker starts, directly or not, and which of them outlive it."""

    class Entry(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD),
                    ("heap", ctypes.c_size_t), ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
                    ("parent", wintypes.DWORD), ("priority", wintypes.LONG), ("flags", wintypes.DWORD),
                    ("name", wintypes.WCHAR * 260)]

    def __init__(self):
        self.seen, self.done, self.thread = {}, threading.Event(), None

    @classmethod
    def now(cls):
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        for name in ("Process32FirstW", "Process32NextW"):
            getattr(kernel, name).argtypes = wintypes.HANDLE, ctypes.POINTER(cls.Entry)
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.CreateToolhelp32Snapshot(2, 0)
        entry = cls.Entry(size=ctypes.sizeof(cls.Entry))
        found = {}
        more = kernel.Process32FirstW(handle, ctypes.byref(entry))
        while more:
            found[entry.pid] = (entry.parent, entry.name)
            more = kernel.Process32NextW(handle, ctypes.byref(entry))
        kernel.CloseHandle(handle)
        return found

    def watch(self, root):
        def loop():
            mine = {root}
            while not self.done.is_set():
                for pid, (parent, name) in self.now().items():
                    if parent in mine and pid not in mine:
                        mine.add(pid)
                        self.seen[pid] = name
                self.done.wait(.3)
        self.thread = threading.Thread(target=loop, daemon=True)
        self.thread.start()

    def alive(self):
        self.done.set()
        self.thread.join()
        running = self.now()
        kept = {pid: name for pid, name in self.seen.items() if pid in running and running[pid][1] == name}
        # The cache server's own helper, its crash handler, is part of the server.
        server = {pid for pid, name in kept.items() if name.lower() == "zenserver.exe"}
        return sorted(name for pid, name in kept.items() if running[pid][0] not in server)


def cache_server():
    return any(name.lower() == "zenserver.exe" for _, name in Processes.now().values())


def second_user(engine):
    """Stand in for another editor: when the suite has started the cache server, attach one more user to it."""
    assert not cache_server(), "a cache server is running. Close what uses it, so that the suite starts its own"
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"],
                               creationflags=subprocess.CREATE_NO_WINDOW)
    attached = []

    def attach():
        end = time.monotonic()+180
        while time.monotonic() < end:
            if cache_server():
                time.sleep(3)    # It answers a moment after it starts.
                attached.append(subprocess.run(
                    [str(engine/"Engine/Binaries/Win64/zen.exe"), "attach", "--owner-pid", str(process.pid)],
                    capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW).returncode)
                return
            time.sleep(.3)
    threading.Thread(target=attach, daemon=True).start()
    return process, attached


def check_four(data, code, tests, report, out, text):
    """A pass with an allowed error, a timeout, a gameplay failure and a pass: all four run."""
    assert code == data["exit"] == 2 and data["closed"] and int((report/"complete").read_text()) == 2
    want = [("pass", "passed"), ("error", "plan_timeout"), ("failure", "assertion_failed"), ("pass", "passed")]
    got = [(r["outcome"], r["reason"]) for r in data["cases"]]
    assert got == want, got
    assert all(r["stopped"] is True and r["cleanup"] is True for r in data["cases"]), data["cases"]
    assert (tests.get("tests"), tests.get("failures"), tests.get("errors")) == ("4", "1", "1")
    assert [(c.get("name"), [e.tag for e in c if e.tag != "system-out"]) for c in tests] == [
        (r["name"], [] if r["outcome"] == "pass" else [r["outcome"]]) for r in data["cases"]]
    journal = [json.loads(line) for line in (report/"journal.jsonl").read_text(encoding="utf8").splitlines()]
    assert journal == data["cases"]
    receipts = [json.loads((report/r["receipt"]).read_bytes()) for r in data["cases"]]
    assert len({r["world"] for r in receipts}) == 4
    assert receipts[0]["verdict"] == "PASS" and receipts[0]["clean_pass"] is True
    assert receipts[2]["bindings"]["result2.uses"] == 1
    assert text.count("PW14 double=0") == 4 and text.count("PW14 optional table is missing") >= 1


def check_total(data, code, report, text):
    """The total limit falls in the waits after a delivered inputs step: Unreal closes and nothing is complete."""
    assert code == data["exit"] == 2 and data["closed"] and not (report/"complete").exists()
    case, suite = data["cases"]
    assert (case["outcome"], case["reason"]) == ("error", "suite_timeout"), case
    assert case["cleanup"] is True and case["stopped"] is True, case
    assert (suite["name"], suite["reason"]) == ("[suite]", "suite_timeout")
    assert text.count("PW14 T down") == text.count("PW14 T up") == 1
    assert "Log file closed" in text    # The editor left by itself, so its log has its last line.


def snapshot(root, cases):
    inputs = [root/"WireTest.uproject"]
    for folder in (root/"Content", root/"Config", root/"Plugins", root/"Saved/SaveGames", cases):
        for path in folder.rglob("*"):
            if path.is_file() and not {"Intermediate", "__pycache__"}.intersection(path.parts):
                inputs.append(path)
    return {str(path): digest(path) for path in inputs}


def run(engine, root, cases, out, fault, total=""):
    project = root/"WireTest.uproject"
    assert project.is_file() and (root/"Plugins/Workshop").is_dir() and fault in ("0", "1", "mixed", "four", "total")
    assert (fault == "total") == bool(total)
    kind = fault if fault in ("four", "total") else ""
    mixed = fault == "mixed"
    fault = "1" if mixed else "0" if kind else fault
    cli = root/"Plugins/PawnWire/CLI/cli/pw.py"
    assert cli.is_file() and (root/"Plugins/PawnWire/install.json").is_file()
    out.mkdir()
    before = snapshot(root, cases)
    config = root/"Config/DefaultEngine.ini"
    ini = config.read_text(encoding="utf-8-sig")
    (out/"before.json").write_text(json.dumps(before, indent=2))
    args = [sys.executable, "-E", "-B", str(cli), "suite", str(cases), "--project", str(project),
            "--map", "/Game/ThirdPerson/Lvl_ThirdPerson", "--engine", str(engine), "--output", str(out/"report")]
    if total:
        args += ["--total-timeout", total]
    # The installed script imports its siblings directly. Ignore PYTHONPATH but keep its own directory.
    env = dict(os.environ, LOCALAPPDATA=str(out/"store"), WORKSHOP_DOUBLE_USE=fault,
               PAWNWIRE_OUTPUT_DIR=str(out/"private"))
    started = datetime.now().astimezone().isoformat()
    cache_before = [name for _, name in Processes.now().values() if name.lower().startswith("zenserver")]
    watched = Processes()
    other = second_user(engine) if kind == "four" else None
    begin = time.monotonic()
    with report_block.watched(project), (out/"worker.log").open("xb") as stream:
        env["UE-CmdLineArgs"] = os.environ["UE-CmdLineArgs"]
        process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                                   cwd=out, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
        watched.watch(process.pid)
        try:
            code = process.wait(360)
        except subprocess.TimeoutExpired:
            # The editor goes with the worker.
            running = Processes.now()
            for pid, name in list(watched.seen.items()):
                if name.lower().startswith("unrealeditor") and running.get(pid, (0, ""))[1] == name:
                    report_block.end_reporter(pid)
            process.kill()
            process.wait(15)
            raise
    # A child which the closed job takes with it needs a moment to be gone. A cache server without users leaves too.
    time.sleep(8 if other else 2)
    left = watched.alive()
    print("exit", code, "elapsed", round(time.monotonic()-begin, 2), started)
    names = sorted(set(watched.seen.values()))
    print("started", len(watched.seen), "processes", names, "still running", left, "cache server before", cache_before)
    (out/"processes.json").write_text(json.dumps(dict(started=names, left=left, cache_before=cache_before)))
    if other:
        # The suite started the cache server. It must still run for its other user.
        stand_in, attached = other
        try:
            print("second user attached", attached)
            assert attached == [0] and [name.lower() for name in left] == ["zenserver.exe"], (attached, left)
        finally:
            stand_in.kill()
            stand_in.wait(15)
    # Only the shared cache server, which asks to leave the job, may outlive the suite.
    assert all(name.lower().startswith("zenserver") for name in left), left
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
    text = (out/"editor.log").read_text(errors="replace")
    if kind:
        if kind == "four":
            check_four(data, code, tests, report, out, text)
        else:
            check_total(data, code, report, text)
        unchanged(changes, config, ini, True)
        print("PASS", kind)
        return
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
    assert text.count("PW14 double="+fault) == 2+mixed and text.count("PW14 use entry") == 1
    worlds = text.split("PW14 double="+fault)[1:]
    if mixed:
        assert "PW14 " not in worlds[1]
    assert worlds[-1].count("PW14 T down") == worlds[-1].count("PW14 T up") == 1
    assert "PW14 use kind=crate uses="+str(1+int(fault)) in text
    print("startup messages", text.count("LogAutomationTest: Error: Condition failed"))
    unchanged(changes, config, ini, mixed or root.parent.name in ("57", "58"))


def unchanged(changes, config, ini, may_initialize):
    if changes == [str(config)] and may_initialize:
        # A cold Third Person template can initialize Android File Server once.
        section = "[/Script/AndroidFileServerEditor.AndroidFileServerRuntimeSettings]"
        base, sep, extra = config.read_text(encoding="utf-8-sig").partition(section)
        assert sep and section not in ini and base.rstrip() == ini.rstrip()
        assert "[" not in extra and "SecurityToken=" in extra
        print("first-launch Android File Server section only")
    else:
        assert not changes


if __name__ == "__main__":
    run(*(Path(a).resolve() for a in sys.argv[1:5]), *sys.argv[5:7])
