# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Warm host. Use ensure_live:delegate for UE 5.8 and newer. Compare two actual ensures with history and the Recorder."""
import os
from pathlib import Path
import time

from cli import clips, pw
from tests.live import session
from tests.record import rec, wait
from tests.scenario_live import error_case


def verify(pid, only=None):
    if only not in (None, ["delegate"]):
        raise ValueError("expected ensure_live or ensure_live:delegate")
    source = "process_delegate" if only else "process_counter"
    folder = Path("Saved/PawnWire/Cases") / f"ensure-{pid}-{time.time_ns()}"
    folder.mkdir(parents=True)
    with session(pid) as call:
        rec(call, "full")
        try:
            result, found = error_case(call, folder, "two", ["setup call test.ensure_fault"] * 2,
                                       [dict(category="LogOutputDevice", contains="expected ensure fault")])
            assert result["verdict"] == "INCONCLUSIVE" and found["ensure"] and found["unscoped_error"], result
            assert found["allowed"][0]["matches"] == 0, found
            [row] = found["errors"]
            assert row["ensure"] and row["count"] == 2 and "<path>" in row["message"], row
            assert "expected ensure fault" in row["message"] and "allowed" not in row, row
            result, found = error_case(call, folder, "echo", ["setup call test.error_ensure_echo"])
            if only:
                # Delegate engines flag an isolated synthetic echo as an unscoped
                # error, but no delegate fired, so it must not add a third incident.
                assert result["verdict"] == "INCONCLUSIVE" and found["unscoped_error"] and not found["ensure"], result
                assert len(found["errors"]) == 1 and found["errors"][0]["ensure"], found
            else:
                assert result["verdict"] == "PASS" and not found["ensure"] and not found.get("errors"), result
                result, found = error_case(call, folder, "category", ["setup call test.error_ensure_category"])
                assert result["verdict"] == "INCONCLUSIVE" and found["unscoped_error"] and not found["ensure"], found
                [other] = found["errors"]
                assert other["category"] == "EnsureFailed" and other["message"] == "PawnWire expected: independent error", other
                assert not other.get("ensure") and other["count"] == 1, other
                result, found = error_case(call, folder, "late", ["setup call test.error_after_ensure"])
                assert result["verdict"] == "INCONCLUSIVE" and found["unscoped_error"] and not found["ensure"], found
                assert sorted(e["message"] for e in found["errors"]) == [
                    "PawnWire expected: unrelated later error", "PawnWire expected: unrelated worker"], found
            result, found = error_case(call, folder, "healthy", [])
            assert result["verdict"] == "PASS" and not found["ensure"] and not found.get("errors"), result
            rows = call("errors")["errors"]
            if not only:
                assert [r["message"] for r in rows if r["category"] == "EnsureFailed"] == [other["message"]], rows
            history = [r for r in rows if r.get("ensure")]
            if only:
                # This deliberately shortened heading lacks the source location
                # used to match echoes. It remains a separate log-only entry.
                assert len(history) == 2, history
                [echo] = [r for r in history if r["message"] == "Ensure condition failed: false"]
                assert echo["count"] == 1, echo
                history.remove(echo)
            assert len(history) == 1 and history[0]["count"] == 2, history
            assert "expected ensure fault" in history[0]["message"], history
            key = rec(call, "save")["id"]
            assert wait(call)["id"] == key
            rec(call, "share")
            try:
                clip = clips.Clip(Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Clips", key)
                args = pw.parse(["clip", "read", key, "--tracks", "diagnostics"])
                events = [r for _, r in clip.rows(args) if r["event"].lower() == "ensure"]
                assert sum(r.get("count", 1) for r in events) == 2, events
                assert all(r["scope"] == "shared/unknown" and r["source"] == source for r in events)
                print("two real incidents in case, history and recording, healthy recovery")
            finally:
                rec(call, "withdraw")
        finally:
            rec(call, "off")
