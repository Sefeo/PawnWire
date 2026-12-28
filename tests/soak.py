# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Long running check for an unattended -PawnWireTestHost -PawnWireHistory=Full game."""
import sys
import time
from tests.live import session, check


def test(pid, seconds):
    def rec(cmd):
        with session(pid) as call:
            return check(call("recorder_test", command=cmd), "ok")

    try:
        start = time.monotonic()
        print(rec("record"))
        for offset, action in [(1, "bookmark"), (seconds / 2, "save"), (seconds / 2 + .2, "save"),
                               (seconds - 1, "bookmark"), (seconds, "record")]:
            time.sleep(max(0, start + offset - time.monotonic()))
            print(rec(action))
        for _ in range(100):
            result = rec("status")
            if result["pending"] == 0:
                assert result["message"].startswith("Saved"), result
                return
            time.sleep(.1)
        raise TimeoutError(result)
    finally:
        with session(pid) as call:
            call("exit_test_host")


if __name__ == "__main__":
    test(int(sys.argv[1]), float(sys.argv[2]))
