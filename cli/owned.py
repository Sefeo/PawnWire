# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Own an unattended Windows process tree from before its first instruction."""
from contextlib import contextmanager
import ctypes as c
from ctypes import wintypes as w
import subprocess


class Limits(c.Structure):
    _fields_ = [("process_time", c.c_int64), ("job_time", c.c_int64), ("flags", w.DWORD),
                ("minimum", c.c_size_t), ("maximum", c.c_size_t), ("count", w.DWORD),
                ("affinity", c.c_size_t), ("priority", w.DWORD), ("scheduling", w.DWORD)]


class Extended(c.Structure):
    _fields_ = [("basic", Limits), ("io", c.c_uint64 * 6), ("memory", c.c_size_t * 4)]


def api(kernel, name, result, *args):
    fn = getattr(kernel, name)
    fn.argtypes, fn.restype = args, result
    return fn


@contextmanager
def child(argv, env, cwd):
    import _winapi as win
    kernel = c.WinDLL("kernel32", use_last_error=True)
    create = api(kernel, "CreateJobObjectW", w.HANDLE, w.LPVOID, w.LPCWSTR)
    configure = api(kernel, "SetInformationJobObject", w.BOOL, w.HANDLE, c.c_int, w.LPVOID, w.DWORD)
    assign = api(kernel, "AssignProcessToJobObject", w.BOOL, w.HANDLE, w.HANDLE)
    resume = api(kernel, "ResumeThread", w.DWORD, w.HANDLE)
    job = create(None, None)
    if not job:
        raise c.WinError(c.get_last_error())
    process = None
    try:
        limits = Extended()
        # Keep ordinary descendants in the job. Shared helpers can explicitly
        # request CREATE_BREAKAWAY_FROM_JOB so another editor can keep using them.
        limits.basic.flags = 0x2000 | 0x800  # KILL_ON_JOB_CLOSE | BREAKAWAY_OK
        if not configure(job, 9, c.byref(limits), c.sizeof(limits)):
            raise c.WinError(c.get_last_error())
        start = subprocess.STARTUPINFO()
        start.dwFlags = subprocess.STARTF_USESHOWWINDOW
        start.wShowWindow = subprocess.SW_HIDE
        process, thread, pid, _ = win.CreateProcess(
            str(argv[0]), subprocess.list2cmdline(argv), None, None, False,
            subprocess.CREATE_NO_WINDOW | 4, env, str(cwd), start)  # CREATE_SUSPENDED
        try:
            if not assign(job, process) or resume(thread) != 1:
                raise c.WinError(c.get_last_error())
        except BaseException:
            win.TerminateProcess(process, 2)
            raise
        finally:
            win.CloseHandle(thread)

        def wait(seconds=0):
            status = win.WaitForSingleObject(process, max(0, int(seconds * 1000)))
            if status == win.WAIT_OBJECT_0:
                return win.GetExitCodeProcess(process)
            if status != win.WAIT_TIMEOUT:
                raise OSError("unexpected child wait result")
            return None

        yield pid, wait
    finally:
        win.CloseHandle(job)
        if process is not None:
            try:
                if win.WaitForSingleObject(process, 10000) != win.WAIT_OBJECT_0:
                    raise TimeoutError("child exit unconfirmed")
            finally:
                win.CloseHandle(process)
