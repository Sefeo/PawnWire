# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""A test editor sends nothing to Epic, and is never killed while its crash reporter watches it.

Unreal reports a crashed or killed unattended editor by default, whatever -NoCrashReports says. The flags turn that off
for one launch only. The test host logs what took effect, and a run counts only when the line below is in its log.
"""
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess

TOOL = Path(__file__).resolve().parents[1] / "tools/ReportBlock.ps1"
FLAGS = [
    "-ini:EditorSettings:[/Script/UnrealEd.CrashReportsPrivacySettings]:bSendUnattendedBugReports=False",
    "-ini:EditorSettings:[/Script/UnrealEd.AnalyticsPrivacySettings]:bSendUsageData=False",
]
LINE = "PW_REPORTS reports=false usage=false reporter_reports=false reporter_usage=false"


def require_blocked(text, where):
    found = [line[line.index("PW_REPORTS "):].rstrip() for line in text.splitlines() if "PW_REPORTS " in line]
    if found != [LINE]:
        raise RuntimeError(f"reports to Epic are not proven off: {found or 'no PW_REPORTS line'} in {where}")


def shell(text):
    quoted = str(TOOL).replace("'", "''")
    return ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
            f"$ErrorActionPreference='Stop'; . '{quoted}'; {text}"]


def wait_blocked(pid):
    """For an editor which does not log that line. Returns once the crash reporter's own copy says false twice."""
    done = subprocess.run(shell(f"Wait-ReportBlock (Get-Process -Id {int(pid)})"), stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, errors="replace", timeout=300)
    if done.returncode:
        raise RuntimeError(" ".join(done.stderr.split())[:600])


@contextmanager
def watched(project):
    """For an editor which another program starts, such as a suite. Unreal takes the flags from the environment.

    Gives a function which returns once the editor is proven to send nothing. Leaving the block calls it too.
    """
    name = "UE-CmdLineArgs"
    before = os.environ.get(name)
    quoted = str(project).replace("'", "''")
    watch = subprocess.Popen(shell(f"Watch-ReportBlock '{quoted}'"), stdin=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def prove():
        if watch.wait(300):
            raise RuntimeError(f"reports to Epic are not proven off for {project}")

    os.environ[name] = " ".join(FLAGS)
    try:
        yield prove
        prove()
    finally:
        if before is None:
            del os.environ[name]
        else:
            os.environ[name] = before
        if watch.poll() is None:
            watch.kill()
        watch.wait(30)


def run(command, env, timeout, before_exit=None):
    """Starts a test editor, proves that it sends nothing and returns its exit code."""
    editor = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL)
    wait_blocked(editor.pid)
    try:
        if before_exit:
            before_exit(editor)
        return editor.wait(timeout)
    except BaseException:
        if editor.poll() is not None:
            raise
        end_reporter(editor.pid)
        editor.kill()
        editor.wait(30)
        raise


def end_reporter(pid, starting=False):
    """Ends the reporter which watches this editor, so that killing the editor cannot send anything.

    The reporter starts a second copy of itself outside the editor's process tree, so it is found by its command line.
    A trial which times its kill calls this just after the launch, with starting=True to wait until it has appeared.
    """
    watching = ("@(Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'CrashReportClient*' -and "
                f"$_.CommandLine -match '-MONITOR={int(pid)}(\\s|$)' }})")
    script = (f"$ErrorActionPreference='Stop'; $until=(Get-Date).AddSeconds(30); $quiet=0; $seen=${not starting}; "
              # Gone for two looks in a row: the second copy may start after the first one has ended.
              f"while ($quiet -lt 2) {{ $found={watching}; if ($found.Count) {{ $quiet=0; $seen=$true; "
              "$found | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue } } "
              "elseif ($seen) { $quiet++ }; if ((Get-Date) -gt $until) { exit 1 }; Start-Sleep -Milliseconds 700 }")
    if subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                      stdin=subprocess.DEVNULL, capture_output=True, timeout=60).returncode:
        raise RuntimeError(f"could not end the crash reporter of editor {pid}. The editor was not killed.")
