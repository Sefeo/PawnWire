# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Two fresh worlds on the disposable PlayTwice host. No external telemetry."""
from pathlib import Path
from contextlib import ExitStack
import json
import sys
import time
import uuid
from cli import clips, pw
from tests.live import session, begin, held, released, check
from tests.pie import fixture, wait_for_world


def error_case(call, folder, label, steps, allow=None, off=0):
    """A correct action with one check, beside whatever the steps log. off makes the check expect a wrong value."""
    before = call("adapter", name="test.hold", mode="read", args={})["fields"]
    doc = dict(version=1, steps=[*steps, "bind probe test.hold"],
               checks=[["probe.generation", "==", before["generation"] + off]])
    if allow is not None:
        doc["allow_errors"] = allow
    path = folder/(label+".pw.json")
    path.write_text(json.dumps(doc))
    result = pw.execute(call, pw.parse(["case", str(path), "--allow-setup",
                                        "--output", str(folder/(label+".json"))]))
    found = result.get("diagnostics", {})
    print(label, result["verdict"], result.get("verdict_reason"),
          [(e["category"], e["message"][:48], e["count"]) for e in found.get("errors", [])][:3])
    assert result["checks"][0]["verdict"] == ("FAIL" if off else "PASS") and result["cleanup"], result
    return result, found


def error_rows(call, folder, warm):
    """Stage C: the error text, what a case may excuse and what it may not."""
    category = "LogPawnWireFault"
    table = [dict(category=category, contains="missing optional table")]
    logs = lambda name: "setup call test." + name

    result, found = error_case(call, folder, "unrelated", [logs("error_table")])
    assert (result["verdict"], result["verdict_reason"]) == ("INCONCLUSIVE", "unscoped_error"), result
    [entry] = found["errors"]
    assert entry["category"] == category and "missing optional table DT_Loot" in entry["message"], entry
    assert entry["count"] == 1 and "allowed" not in entry and "seen_before" not in entry, entry

    result, found = error_case(call, folder, "allowed", [logs("error_table")], table)
    assert result["verdict"] == "PASS" and not found["unscoped_error"], result
    assert [e["matches"] for e in found["allowed"]] == [1] and found["errors"][0]["allowed"], found

    result, found = error_case(call, folder, "allowed_and_other",
                               [logs("error_table"), logs("error_other")], table)
    assert result["verdict_reason"] == "unscoped_error", result
    assert sorted(e.get("allowed", False) for e in found["errors"]) == [False, True], found

    # An unlisted error must not turn a gameplay failure into an inconclusive run.
    result, found = error_case(call, folder, "failed_beside_error",
                               [logs("error_table"), logs("error_other")], table, off=1)
    assert (result["verdict"], result["verdict_reason"]) == ("FAIL", "assertion_failed"), result
    assert found["unscoped_error"] and [e["matches"] for e in found["allowed"]] == [1], found

    # An entry that matches nothing is reported with zero and excuses nothing.
    result, found = error_case(call, folder, "other_category", [logs("error_table")],
                               [dict(category="LogTemp", contains="missing optional table")])
    assert result["verdict_reason"] == "unscoped_error" and found["allowed"][0]["matches"] == 0, found

    result, found = error_case(call, folder, "allowed_ensure", [logs("ensure_fault")],
                               [dict(category="LogOutputDevice", contains="PawnWire expected ensure fault")])
    assert result["verdict"] == "INCONCLUSIVE" and found["ensure"] and found["unscoped_error"], result

    result, found = error_case(call, folder, "allowed_script", [logs("script_error")],
                               [dict(category="LogScript", contains="PawnWire expected script fault")])
    assert (result["verdict"], result["verdict_reason"]) == ("FAIL", "script_error"), result
    script = found["script"]
    assert script["class"] and script["function"] == "ReceiveBeginPlay", script
    assert script["message"] == "PawnWire expected script fault", script

    if warm:    # Its stack is logged as errors, which would fail the Generic run's automation test.
        result, found = error_case(call, folder, "ensure_as_error", [logs("error_ensure")],
                                   [dict(category="LogOutputDevice", contains="ensure logged as an error")])
        assert result["verdict"] == "INCONCLUSIVE" and found["ensure"] and "overflow" not in found, result
        [entry] = found["errors"]
        assert entry["ensure"] and entry["count"] == 1 and "allowed" not in entry, entry
        assert entry["message"].startswith("Ensure condition failed") and "<path>" in entry["message"], entry
        assert "ensure logged as an error" in entry["message"] and found["allowed"][0]["matches"] == 0, found

    # The action that is tested causes the error: a second run says so and still cannot pass.
    for attempt, seen in (("action_first", False), ("action_again", True)):
        result, found = error_case(call, folder, attempt, [logs("error_key"), "key P"])
        assert (result["verdict"], result["verdict_reason"]) == ("INCONCLUSIVE", "unscoped_error"), result
        [entry] = found["errors"]
        assert "the action failed" in entry["message"] and entry.get("seen_before", False) == seen, entry

    result, found = error_case(call, folder, "private", [logs("error_private")])
    assert result["verdict"] == "INCONCLUSIVE", result
    messages = sorted(e["message"] for e in found["errors"])
    assert messages == ["PawnWire expected: cannot open <path>\\missing.ini for reading",
                        "[redacted]", "[redacted]"], messages
    text = json.dumps(result)
    assert not any(word in text for word in ("hunter2", "example.com", "Jane", "Brien")), text

    result, found = error_case(call, folder, "many", [logs("error_many")],
                               [dict(category=category, contains="PawnWire expected: distinct")])
    assert result["verdict"] == "INCONCLUSIVE" and found["overflow"] and found["unscoped_error"], result
    assert len(found["errors"]) == 8 and found["allowed"][0]["matches"] == 20, found

    result, found = error_case(call, folder, "thread", [logs("error_thread")],
                               [dict(category=category, contains="worker thread error")])
    assert result["verdict_reason"] == "unscoped_error" and found["unscoped_error"], result
    assert found["allowed"][0]["matches"] == 10000, found["allowed"]
    assert sum(e["count"] for e in found["errors"]) + found.get("dropped", 0) == 10100, found
    print("thread dropped", found.get("dropped", 0))

    # Worker threads alone, with nothing allowed. A busy lock drops a line and counts it.
    result, found = error_case(call, folder, "threads_only", [logs("error_threads")])
    assert (result["verdict"], result["verdict_reason"]) == ("INCONCLUSIVE", "unscoped_error"), result
    assert sum(e["count"] for e in found["errors"]) + found.get("dropped", 0) == 20000, found
    print("threads only dropped", found.get("dropped", 0),
          "" if found.get("dropped") else "- the busy lock path is NOT VERIFIED")

    # A bad entry refuses the plan before its key press.
    presses = call("adapter", name="test.hold", mode="read", args={})["fields"]["presses"]
    state = call("describe")
    refused = call("submit", test="batch", id=uuid.uuid4().hex, target=state["target"], timeout=2,
                   steps=[dict(cmd="key", test="key", key="Q", hold_s=.05)],
                   allow_errors=[dict(category=category, contains="short")])
    assert refused["status"] == "invalid_allow_errors", refused
    time.sleep(.15)
    assert call("adapter", name="test.hold", mode="read", args={})["fields"]["presses"] == presses

    log = call("errors")
    check(log, "ok")
    begun = [e for e in log["errors"] if "error as Play began" in e["message"]]
    assert begun and begun[0]["count"] == 1, log
    assert any("the action failed" in e["message"] and e["count"] == 2 for e in log["errors"]), log
    assert not any(word in json.dumps(log) for word in ("hunter2", "example.com", "Jane")), log
    assert len(log["errors"]) <= 32, log
    print("errors since Play", len(log["errors"]), "evicted", log["evicted"], "dropped", log["dropped"])

    # Outside any run: a full list forgets the oldest errors, not the newest.
    for _ in range(2):
        fixture(call, "error_many")
    full = call("errors")
    messages = [e["message"] for e in full["errors"]]
    assert len(messages) == 32 and full["evicted"] > log["evicted"], full
    assert not any("error as Play began" in m for m in messages), messages
    assert any(m.startswith("PawnWire expected: distinct 19") for m in messages), messages
    print("full history", len(messages), "evicted", full["evicted"])


def live_faults(call, folder):
    warm = call("describe").get("benchmark_remaining_s", -1) > 0
    def evidence():
        return call("adapter",name="test.hold",mode="read",args={})["fields"]

    for fault,expected in (("script_trace","PASS"),("script_error","FAIL"),("ensure_fault","INCONCLUSIVE"),
                           ("replace","INCONCLUSIVE"),("remap","PASS")):
        before=evidence()
        steps=["setup call test."+fault,"bind probe test.hold"]
        if fault in ("replace","remap"):
            steps.extend(["key Q --ticks 90","key Q"])
        path=folder/(fault+".pw.json")
        path.write_text(json.dumps(dict(version=1,steps=steps,
            checks=[["probe.generation","==",before["generation"]]])))
        result=pw.execute(call,pw.parse(["case",str(path),"--allow-setup",
                                         "--output",str(folder/(fault+".json"))]))
        print(fault,result["verdict"],result.get("verdict_reason"),result.get("diagnostics"))
        # Even the harmless trace is injected by a setup command in a modified world.
        assert result["verdict"]==expected and not result["clean_pass"], result
        assert result["checks"][0]["verdict"]=="PASS" and result["cleanup"],result
        if fault=="script_trace":
            assert not result["diagnostics"]["script_error"], result
        elif fault=="script_error":
            assert result["diagnostics"]["script_error"]=="NonFatalError"
        elif fault=="ensure_fault":
            assert result["diagnostics"]["ensure"] and result["verdict_reason"]=="unscoped_error"
        else:
            # A new adapter ends the run. New mappings do not, so both presses arrive.
            assert result["status"]==("adapter_changed" if fault=="replace" else "completed"), result
            time.sleep(.15)
            after=evidence()
            assert not after["down"],after
            assert after["changed"] and after["presses"]==after["releases"]==(1 if fault=="replace" else 2),after
            assert after["generation"]==before["generation"]+int(fault=="replace")

    error_rows(call, folder, warm)

    original=call("describe")
    params=held(call,original)
    fixture(call,"destroy")
    interrupted=released(call,params,"target_changed")
    fixture(call,"respawn")
    deadline=time.monotonic()+5
    while True:
        fresh=call("describe")
        if fresh.get("grounded") and fresh.get("actions"):
            break
        if time.monotonic()>=deadline:
            raise AssertionError(fresh)
        time.sleep(.05)
    assert fresh["world"]==original["world"] and fresh["target"]!=original["target"] and fresh["modified"]
    check(begin(call,fresh,target=original["target"])[1],"stale_target")
    check(begin(call,fresh,action=params["action"])[1],"stale_or_missing_action")
    replay=check(call("submit",**params),"target_changed")
    assert all(replay[k]==interrupted[k] for k in ("id","press_tick","release_tick"))
    print("same-world respawn rejected stale input and returned the original receipt")


def run(pid, cases, folder):
    previous = None
    failures = []
    for path, variant in cases:
        state = wait_for_world(pid, previous)
        with ExitStack() as connections:
            call = connections.enter_context(session(pid))
            try:
                time.sleep(.65)
                args = pw.parse(["case", path, "--variant", variant, "--allow-setup",
                                 "--output", str(folder / (Path(path).stem + "-" + variant + ".json"))])
                args.frames = variant == "frames"
                r = pw.execute(call, args)
                if path.endswith("/panel.pw.json") and variant=="main" and r["status"]=="completed":
                    assert r["verdict"]=="PASS" and not r["clean_pass"], r
                    case = dict(version=1, steps=["track WireGesturePanel","shape --mark A",
                        "stroke 1,0,4 --hold LeftMouseButton","shape --compare A --check world_change>30"])
                    fault = folder / "blocked.pw.json"
                    fault.write_text(json.dumps(case))
                    bad = pw.execute(call, pw.parse(["case",str(fault),
                                     "--output",str(folder / "blocked.json")]))
                    assert bad["verdict"]=="FAIL" and bad["first_failure"]=="world_change>30", bad
                if path.endswith("/projectile.pw.json") and variant=="main":
                    assert r["verdict"]=="PASS" and not r["clean_pass"] and r["modified"], r
                    connections.close()
                    call = connections.enter_context(session(pid))
                    rebound = call("describe")
                    assert rebound["modified"] and rebound["world"]==r["world"]
                    live_faults(call, folder)
                if args.frames and r["status"]=="completed":
                    receipt = clips.load(Path(r["receipt"]))
                    assert Path(receipt["sheet"]).is_file(), receipt.get("sheet_error")
                    print(receipt["sheet"])
                print(variant, r["status"], r.get("step"), r.get("missing"),
                      [c for c in r.get("checks", []) if c["verdict"]!="PASS"][:3])
                if r["status"] != "completed":
                    failures.append(variant)
            except Exception as exc:
                import traceback
                traceback.print_exc()
                failures.append(str(exc))
            finally:
                fixture(call, "done")
        previous = state
    if failures:
        raise AssertionError(failures)


def verify(pid):
    """The generic cases, for an editor opened with the fault flags."""
    run(pid, [("examples/cases/projectile.pw.json","main"),("examples/cases/panel.pw.json","main")],
        Path("Saved/PawnWire/Cases")/f"warm-{pid}-{time.time_ns()}")


if __name__=="__main__":
    pid, root, a, b = sys.argv[1:]
    run(int(pid), [s.split("#") for s in (a,b)], Path(root))
