# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""The speed check alone: sixteen state paths on every tick for ten seconds, under .05 ms at p95.

Run in the shared test editor on the Third Person level. A run that misses is a result to record and
explain, not one to repeat until it passes.
"""
import sys

from tests.coverage_live import SIXTEEN, counts, fixture
from tests.live import check, command, session


def verify(pid):
    with session(pid) as call:
        check(call("describe"), "ok")
        try:
            fixture(call, "coverage_state")
            command(call, "until", "speed<1", "--timeout", "4s")
            result = command(
                call, "plan", f"sample {' '.join(SIXTEEN)}; wait 4; wait 4; wait 2; finish_series",
                "--delta", "off", "--no-save", "--timeout", "30", "--profile", expected="completed")
            timing, series = result["timing"]["state_tick_ms"], result["rows"][-1]
            print(f"16 paths: {timing['ticks']} ticks, p50 {timing['p50']:.4f} ms, p95 {timing['p95']:.4f} ms, "
                  f"max {timing['max']:.4f} ms, {series['count']} samples, dropped {series.get('dropped')}, "
                  f"rows built at the end in {result['timing']['state_series_ms']:.2f} ms")
            assert timing["ticks"] >= 300 and timing["p95"] < .05, timing
            # A wait reads its path every tick too, and builds no rows when it ends.
            one = command(call, "plan", 'until "pawn#exists=false" --timeout 1s', "--delta", "off",
                          "--no-save", "--timeout", "10", "--profile", expected="timeout")
            wait = one["timing"]["state_tick_ms"]
            assert "state_series_ms" not in one["timing"] and wait["ticks"] > 30, one["timing"]
            print(f"one until: {wait['ticks']} ticks, p95 {wait['p95']:.4f} ms, max {wait['max']:.4f} ms, "
                  "no rows built PASS")
            assert counts(call)[1] == 0, counts(call)
            print("no getter ran PASS")
        finally:
            check(call("finish_benchmark", expected_world=check(call("describe"), "ok")["world"]), "ok")


if __name__ == "__main__":
    verify(int(sys.argv[1]))
