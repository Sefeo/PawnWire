# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from cli import owned


@unittest.skipUnless(os.name == "nt", "Windows job objects")
class OwnedProcess(unittest.TestCase):
    def run_child(self, source):
        return owned.child([sys.executable, "-B", "-c", source], dict(os.environ), os.getcwd())

    def test_exit_code(self):
        with self.run_child("raise SystemExit(7)") as (_, wait):
            self.assertEqual(wait(5), 7)

    def test_nested_job(self):
        source = """from cli import owned
import os, sys
with owned.child([sys.executable, '-B', '-c', 'raise SystemExit(9)'], dict(os.environ), os.getcwd()) as (_, wait):
    assert wait(5) == 9
"""
        with self.run_child(source) as (_, wait):
            self.assertEqual(wait(10), 0)

    def test_exception_reaps_child(self):
        import _winapi as win
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            with self.run_child("import time; time.sleep(120)") as (pid, wait):
                handle = win.OpenProcess(0x100000, False, pid)
                self.addCleanup(win.CloseHandle, handle)
                self.assertIsNone(wait())
                raise RuntimeError("interrupted")
        self.assertEqual(win.WaitForSingleObject(handle, 0), win.WAIT_OBJECT_0)

    def test_parent_loss_inside_job_leaves_sentinel(self):
        import _winapi as win
        with tempfile.TemporaryDirectory() as folder:
            child = Path(folder)/"child"
            ready = Path(folder)/"ready"
            source = f"""from cli import owned
import os, sys, time
from pathlib import Path
with owned.child([sys.executable, '-B', '-c', 'import time; time.sleep(30)'], dict(os.environ), os.getcwd()) as (pid, wait):
    Path({str(child)!r}).write_text(str(pid))
    end = time.monotonic()+10
    while not Path({str(ready)!r}).exists() and time.monotonic()<end:
        time.sleep(.02)
    os._exit(7)
"""
            with self.run_child("import time; time.sleep(30)") as (_, sentinel), self.run_child(source) as (_, parent):
                end = time.monotonic()+8
                while not (child.exists() and child.stat().st_size) and time.monotonic()<end:
                    time.sleep(.02)
                handle = win.OpenProcess(0x100000, False, int(child.read_text()))
                self.addCleanup(win.CloseHandle, handle)
                self.assertEqual(win.WaitForSingleObject(handle, 0), win.WAIT_TIMEOUT)
                ready.touch()
                self.assertEqual(parent(5), 7)
                self.assertEqual(win.WaitForSingleObject(handle, 5000), win.WAIT_OBJECT_0)
                self.assertIsNone(sentinel())

    def test_only_explicit_breakaway_survives(self):
        import _winapi as win
        with tempfile.TemporaryDirectory() as folder:
            ready = Path(folder) / "pids"
            done = Path(folder) / "done"
            helper = f"""from pathlib import Path
import time
end = time.monotonic() + 15
while not Path({str(done)!r}).exists() and time.monotonic() < end:
    time.sleep(.02)
"""
            source = f"""import sys, subprocess
from pathlib import Path
children = [subprocess.Popen([sys.executable, '-c', {helper!r}], creationflags=flags)
            for flags in (0, subprocess.CREATE_BREAKAWAY_FROM_JOB)]
Path({str(ready)!r}).write_text(' '.join(str(p.pid) for p in children))
"""
            try:
                with self.run_child(source) as (_, wait):
                    self.assertEqual(wait(10), 0)
                    ordinary, shared = [win.OpenProcess(0x100000, False, int(pid))
                                        for pid in ready.read_text().split()]
                    self.addCleanup(win.CloseHandle, ordinary)
                    self.addCleanup(win.CloseHandle, shared)
                self.assertEqual(win.WaitForSingleObject(ordinary, 5000), win.WAIT_OBJECT_0)
                self.assertEqual(win.WaitForSingleObject(shared, 0), win.WAIT_TIMEOUT)
            finally:
                done.touch()
            self.assertEqual(win.WaitForSingleObject(shared, 5000), win.WAIT_OBJECT_0)

    def test_refused_assignment_never_runs_child(self):
        real = owned.api

        def bind(kernel, name, *args):
            if name == "AssignProcessToJobObject":
                return lambda *_: False
            return real(kernel, name, *args)

        with tempfile.TemporaryDirectory() as folder, patch.object(owned, "api", bind):
            flag = Path(folder) / "ran"
            with self.assertRaises(OSError), self.run_child(f"open({str(flag)!r}, 'x').close()"):
                self.fail("uncontained child")
            self.assertFalse(flag.exists())
