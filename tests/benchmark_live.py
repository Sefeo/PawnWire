# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Use only with a disposable Test-PIE -Benchmark PID."""
import sys
import time
import subprocess
from tests.live import session, check, command

def verify(pid, seconds=180):
    with session(pid) as call:
        state = check(call("describe"), "ok")
        world = state["world"]
        assert state["benchmark_remaining_s"] > seconds
        check(call("finish_benchmark"), "denied")
        check(call("submit", expected_world="stale"), "session_changed")
        assert command(call, "visuals", expected="ok")["observation"] == "no_observation"
        command(call, "plan", "wait .15", expected="completed")
        assert command(call, "visuals", expected="ok")["observation"] != "no_observation"
    cli = [sys.executable, "-m", "cli.pw", "--pid", str(pid)]
    try:
        stale = subprocess.run(cli + ["--world", "stale", "session", "show"], capture_output=True)
        assert stale.returncode and b"session_changed" in stale.stdout + stale.stderr, stale
        subprocess.run(cli + ["--world", world, "session", "show"], check=True)
        time.sleep(seconds)
        with session(pid) as call:
            after = check(call("describe", expected_world=world), "ok")
            assert after["target"] == state["target"]
            print("Same world and target after", seconds, "seconds", flush=True)
    finally:
        subprocess.run(cli + ["--world", world, "session", "finish"], check=True)

if __name__ == "__main__":
    verify(int(sys.argv[1]))
