# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Shared case verdict policy. Preserve the engine status and individual checks."""


# Batch evidence is a snapshot. A later describe cannot fill in missing dispatches.
BATCH_EVIDENCE = ("inherited_modified", "first_input", "input_unknown", "last_intervention",
                  "after_input", "history_unknown")


def batch_gap(result, state):
    """Only new single-player hosts promise the compact execution record."""
    if result.get("truncated") or result.get("partial"):
        return "incomplete_steps"
    if result.get("input_unknown"):
        return "missing_evidence"
    if "lab" not in state.get("capabilities", {}) and not any(
            key in result for key in ("inherited_modified", "after_input", "first_input", "last_intervention")):
        return None
    if type(result.get("inherited_modified")) is not bool:
        return "missing_evidence"
    for key, label in (("first_input", "cmd"), ("last_intervention", "operation")):
        if key not in result:
            continue
        mark = result[key]
        if (not isinstance(mark, dict) or type(mark.get("step")) is not int
                or not 1 <= mark["step"] <= len(result["rows"])
                or type(mark.get("tick")) is not int or not mark.get(label)):
            return "missing_evidence"
        row = result["rows"][mark["step"] - 1]
        if row.get("skipped") or row.get(label) != mark[label]:
            return "missing_evidence"
        if key == "last_intervention":
            if (row["cmd"] != "setup" or row["operation"] in ("save", "inspect")
                    or row.get("tick") != mark["tick"]):
                return "missing_evidence"
        elif row["cmd"] not in ("key", "inputs", "stroke", "mouse", "do", "traverse", "motion", "click"):
            return "missing_evidence"
        elif row["cmd"] == "key" and row.get("press_tick", mark["tick"]) != mark["tick"]:
            return "missing_evidence"
    first, last = result.get("first_input"), result.get("last_intervention")
    if (last or result["inherited_modified"]) and (result.get("modified") is not True or not result.get("setup")):
        return "missing_evidence"
    for row in result["rows"]:
        # A later intervention can dirty a clean batch, but a marked observation
        # cannot belong to a clean final snapshot. Check inline and collected rows alike.
        if ((row.get("modified") or row.get("setup")) and result.get("modified") is not True
                or row.get("history_unknown") and not result.get("history_unknown")):
            return "contradictory_evidence"
        if row.get("skipped"):
            continue
        if row.get("cmd") == "setup":
            if not row.get("operation") or type(row.get("tick")) is not int or not row.get("status"):
                return "missing_evidence"
            if row["operation"] not in ("save", "inspect") and (not last or last["step"] < row["step"]):
                return "missing_evidence"
        pointer = row.get("pointer")
        delivered = (row.get("status") == "delivered" or row.get("viewport_down") or row.get("axis_events")
                     or "press_tick" in row or "action_tick" in row
                     or isinstance(pointer, dict) and "down_handled" in pointer)
        if delivered and (not first or first["step"] > row["step"]):
            return "missing_evidence"
    if first and last and (first["step"] - last["step"]) * (first["tick"] - last["tick"]) < 0:
        return "missing_evidence"
    if result.get("after_input") is not bool(first and last and first["step"] < last["step"]):
        return "missing_evidence"
    return None


def finalize(result, outcomes, *, verify, modified=False, gap=None):
    status = result["status"]
    diagnostics = result.get("diagnostics")
    modified = bool(modified or result.get("modified") or result.get("setup")
                    or result.get("inherited_modified") or result.get("last_intervention"))
    result["modified"] = modified
    failed = next((name for name, value in outcomes if value == "FAIL"), None)
    missing = next((name for name, value in outcomes if value != "PASS"), None)
    reason = None
    if result.get("cleanup") is False or result.get("input_released") is False or result.get("release_unavailable"):
        verdict, reason = "INCONCLUSIVE", "cleanup_failed"
    elif status == "condition_failed" and failed is not None:
        verdict, reason = "FAIL", "condition_failed"
        result["first_failure"] = failed
    elif status != "completed":
        verdict, reason = "INCONCLUSIVE", status
    elif verify and isinstance(diagnostics, dict) and diagnostics.get("script_error"):
        verdict, reason = "FAIL", "script_error"
    elif gap and not (gap == "contradictory_evidence" and failed is not None):
        verdict, reason = "INCONCLUSIVE", gap
    elif not verify:
        verdict = "OBSERVED"
    elif failed is not None:
        verdict, reason = "FAIL", "assertion_failed"
        result["first_failure"] = failed
    elif missing is not None or not outcomes:
        verdict, reason = "INCONCLUSIVE", "missing_evidence"
    elif (not isinstance(diagnostics, dict) or diagnostics.get("unscoped_error") is not False
          or diagnostics.get("ensure") is not False or diagnostics.get("script_error") != ""):
        verdict = "INCONCLUSIVE"
        reason = "unscoped_error" if diagnostics else "diagnostics_unavailable"
    else:
        verdict = "PASS"
    result.update(verdict=verdict, clean_pass=verdict == "PASS" and not modified and not result.get("history_unknown"))
    if reason:
        result["verdict_reason"] = reason
    return result
