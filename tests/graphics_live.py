# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Check rendering after early Play. Use tests.warm --open --visible with a disposable host."""
import hashlib
import tempfile
import time
from pathlib import Path

from cli.sheet import png_info
from tests.aim_live import windows
from tests.live import command, session


def verify(pid):
    # Start the watch no earlier than warm readiness. Leave the original crash window
    # (device loss reported 5-9 s after Play) undisturbed. Only then turn the camera.
    begin = time.monotonic()
    with session(pid) as call:
        world = call("describe")["world"]
        assert windows(pid) and world
    frames = []
    for seconds in (12, 15):
        time.sleep(max(0, begin + seconds - time.monotonic()))
        # The server retires idle connections. Reconnect to the same PID and verify the world.
        with session(pid) as call, tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / f"{seconds}.png"
            command(call, "shot", "--width", "320", "--output", str(path), expected="ok")
            assert png_info(path)["width"] == 320
            frame = hashlib.sha256(path.read_bytes()).hexdigest()
            state = call("read", fields="camera")
            assert call("describe")["world"] == world and windows(pid)
            frames.append((frame, state["look"]))
            print(pid, world, round(time.monotonic() - begin, 2), frame, state["look"], flush=True)
            if seconds == 12:
                command(call, "mouse", "90", "0", expected="delivered")
    assert frames[0][0] != frames[1][0] and frames[0][1] != frames[1][1], frames
