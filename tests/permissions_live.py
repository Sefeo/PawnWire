# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Exercise host decisions without CLI capability preflight on a disposable session."""
import os
from pathlib import Path
import sys
import time

from tests.live import check, session, token
from tests.pie import wait_for_world


def verify(pid, flags, mode, root):
    drive, setup, pixels = bool(flags & 1), flags & 3 == 3, bool(flags & 4)
    state = wait_for_world(pid, None)
    with session(pid) as call:
        def batch(steps, expected):
            key = token()
            result = call("submit", test="batch", target=state["target"], id=key, steps=steps, timeout=5)
            if expected != "completed":
                check(result, expected)
                check(call("collect", id=key), "unknown_run")
                return
            for _ in range(150):
                if result["status"] != "running":
                    return check(result, expected)
                time.sleep(.04)
                result = call("collect", id=key)
            raise TimeoutError(result)

        try:
            caps = state["capabilities"]
            assert (state["drive"], caps["setup"], state["pixels"], caps["batch_shot"],
                    caps["frame_capture"]) == (drive, setup, pixels, pixels, pixels)
            assert state["recorder"] == state["history"] == (mode == "Both")
            before = set(root.glob("*.png"))
            direct = call("shot", width=160)
            check(direct, "ok" if pixels else "capture_disabled")
            if pixels:
                assert Path(direct["path"]).read_bytes().startswith(b"\x89PNG")
            batch([dict(cmd="setup", operation="inspect", args={})],
                  "completed" if setup else "setup_disabled" if drive else "read_only")
            batch([dict(cmd="key", test="key", key="J", ticks=2)],
                  "completed" if drive else "read_only")
            batch([dict(cmd="wait", seconds=.03), dict(cmd="shot", width=160)],
                  "read_only" if not drive else "completed" if pixels else "capture_disabled")
            images = set(root.glob("*.png")) - before
            assert len(images) == int(pixels) + int(pixels and drive), images
            print("host PASS", mode, flags, "new PNGs", len(images))
        finally:
            check(call("exit_test_host"), "closing")


if __name__ == "__main__":
    os.environ["LOCALAPPDATA"] = sys.argv[4]
    verify(int(sys.argv[1]), int(sys.argv[2]), sys.argv[3], Path(sys.argv[5]))
