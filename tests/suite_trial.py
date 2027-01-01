# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Dedicated launch trial, invoked by tests.warm in an isolated disposable host."""
import ctypes
import os
from pathlib import Path
import time
import uuid

from cli import owned, play, pw
from tests import report_block


def verify(engine, project):
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    mutex = owned.api(k, "CreateMutexW", ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
    handle = mutex(None, True, "PawnWireTestEditor")
    if not handle or ctypes.get_last_error() == 183:
        raise RuntimeError("test editor lock unavailable")
    try:
        launch(Path(engine).resolve(), Path(project).resolve())
    finally:
        owned.api(k, "ReleaseMutex", ctypes.c_int, ctypes.c_void_p)(handle)
        owned.api(k, "CloseHandle", ctypes.c_int, ctypes.c_void_p)(handle)


def launch(engine, root):
    project = root / "WireTest.uproject"
    assert project.is_file() and (root / "Saved/DoubleUse.off").is_file()
    package = "/Game/ThirdPerson/Lvl_ThirdPerson"
    exe = engine / "Engine/Binaries/Win64/UnrealEditor.exe"
    argv = [exe, project, package, "-RenderOffscreen", "-unattended", "-NoLiveCoding", "-nosound",
            "-NoP4", "-NoSplash", "-PawnWire", "-PawnWireDrive", "-PawnWireSuite", *report_block.FLAGS]
    owner = uuid.uuid4().hex
    sessions = Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Sessions"
    begin = time.monotonic()
    with owned.child(argv, dict(os.environ, PAWNWIRE_SUITE_OWNER=owner), root) as (pid, wait):
        print("PID", pid, flush=True)
        try:
            report_block.wait_blocked(pid)
        except RuntimeError:
            report_block.end_reporter(pid)      # The editor is killed on the way out.
            raise
        while wait(.1) is None and time.monotonic() - begin < 150:
            try:
                _, name, ticket = pw.select(sessions, pid)
                break
            except pw.WireError as e:
                if not str(e).startswith("no_session"):
                    raise
        else:
            raise RuntimeError(("startup", wait()))
        with pw.connect(name) as pipe:
            def call(op, **kw):
                return pw.request(pipe, ticket, op, suite_owner=owner, **kw)
            assert pw.request(pipe, ticket, "suite_close", suite_owner="0"*32)["status"] == "denied"
            info = call("suite_status")
            print("ready", time.monotonic()-begin, info, flush=True)
            assert info["idle"] and Path(info["project_file"]).samefile(project)
            assert info["package"] == package and info["package"] != "/Game/Other/Lvl_ThirdPerson"
            editor = play.Editor(lambda: pw.connect(name), lambda p, op, **kw:
                                 pw.request(p, ticket, op, suite_owner=owner, **kw), pw.WireError)
            editor.pipe = pipe
            worlds = set()
            for i in range(2):
                result = play._start(editor, True, 60)
                print("play", result, flush=True)
                assert result["status"] == "ok" and result["world"] not in worlds
                worlds.add(result["world"])
                status = call("suite_status")
                print(status, flush=True)
                assert status["play_package"] == package and not status["idle"]
                assert call("suite_close")["status"] == "busy"
                assert play._stop(editor, False, 30)["status"] == "ok"
            assert call("suite_close")["status"] == "closing"
        result = wait(30)
        print("exit", result, "elapsed", time.monotonic()-begin)
        assert result == 0 and not (sessions / f"{pid}.json").exists()
