# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Third Person with Workshop and LabWorkshop, no launch grant."""
import json
import os
from pathlib import Path
import re
import tempfile
import time
from types import SimpleNamespace

from cli import clips, lab_setup, pw
from tests.coverage_live import finished
from tests.record import rec, wait

from tests import live
from tests.lab_live import fixture, state, toggle, key, batch, value_probe, counts

FACT = "workshop.inventory"
OBSERVER = "test.lab_meshes"
CANARY = "lab_guard_canary_43"


def guards(**fields):
    return [[FACT, name, value] for name, value in fields.items()]


def box(slot):
    return dict(type="trial.box", args=dict(slot=slot))


def prepare(s, *objects):
    args = dict(lab_setup=1, project=s["project"], map=re.sub(r"^UEDPIE_\d+_", "", s["map"]),
                revision=s["lab_types"]["revision"], before=guards(count=2, clear=True, originals=True),
                ready=guards(count=2), create=list(objects))
    if objects:
        args["after"] = guards(count=2, clear=True, originals=True)
    return dict(cmd="setup", operation="prepare", args=args)


def fault(call, mode):
    live.command(call, "until", "grounded=true")
    if not state(call)["capabilities"]["lab"]:
        toggle(call, True)
    fixture(call, "access_ownership")
    s = state(call)
    before = fixture(call, "access_lab_counts")
    step = prepare(s, box({"provider": 7, "deadline": 8, "after": 0, "double": 6, "access": 10}[mode]))
    expected = "cleanup_unconfirmed"
    if mode == "provider":
        expected = "lab_registry_changed"
    if mode == "after":
        step["args"]["after"] = guards(count=3)
    if mode == "double":
        step["args"]["ready"] = guards(count=3)
        expected = "lab_mismatch"
    result = batch(call, step, dict(cmd="wait", seconds=.02), expected=expected, expected_world=s["world"])
    print(mode, result, flush=True)
    assert not result["cleanup"] and result["fix"] and "first_input" not in result
    assert result["lab_failure_phase"] == dict(provider="create", deadline="dispose", access="dispose",
                                                after="after", double="ready")[mode]
    assert result["lab_cleanup_error"] == dict(provider="lab_registry_changed", deadline="cleanup_timeout",
                                                access="access_changed",
                                                after="lab_mismatch", double="release_failed")[mode]
    if expected == "cleanup_unconfirmed":
        assert "step" not in result
    else:
        assert result["step"] == 1
    obj, = result["lab_objects"]
    counts = fixture(call, "access_lab_counts")
    assert counts["calls"] == before["calls"] + (mode != "provider")
    assert obj["allocated"] and obj["init_started"] and obj["release_called"] == (mode != "provider")
    assert obj["gone"] == (mode in ("after", "double"))
    if mode == "provider":
        assert counts["ready"] == before["ready"]
        types = state(call)["lab_types"]
        assert types["revision"] != s["lab_types"]["revision"] and "trial.box" in types
    assert call("collect", id=result["id"]) == result
    batch(call, prepare(state(call)), expected="fresh_play_required", expected_world=s["world"])
    toggle(call, False)


def arm_close(call, world):
    live.command(call, "until", "grounded=true")
    if not state(call)["capabilities"]["lab"]:
        toggle(call, True)
    fixture(call, "access_ownership")
    s = state(call)
    assert s["world"] == world and not s.get("multiplayer_pie")
    ident = live.token()
    live.check(call("submit", id=ident, test="batch", expected_world=world,
                    target=s["target"], adapter_revision=s["adapter_revision"], timeout=10,
                    steps=[prepare(s, box(0)), dict(key("W"), ticks=300)]), "running")
    deadline = time.monotonic() + 3
    while not fixture(call, "access_input_state")["held"]:
        assert time.monotonic() < deadline
    live.check(call("collect", id=ident), "running")
    print("managed W held before close", world, ident, flush=True)
    return ident


def verify_close(pid, world, ident, receipt, folder):
    trace = folder / ("lab-close-" + ident + ".json")
    with trace.open("x", encoding="utf8") as out:
        json.dump(dict(pid=pid, world=world, id=ident, held=True, receipt=receipt), out)
    print("post-exit trace", trace, flush=True)
    assert receipt["id"] == ident and receipt["world"] == world
    assert receipt["status"] in ("world_ended", "shutdown"), receipt
    assert receipt["lab_failure_phase"] == "body" and receipt["lab_cleanup_error"] == receipt["status"]
    assert receipt["cleanup"] is False and receipt["fix"]
    item, = receipt["lab_objects"]
    assert item["allocated"] and not item["release_called"] and not item["gone"]
    setup, key_row = receipt["rows"]
    assert setup["operation"] == "prepare" and setup["status"] == "ok"
    assert key_row["key"] == "W" and key_row["viewport_down"] and key_row["viewport_up"]
    assert key_row["press_tick"] == receipt["first_input"]["tick"] <= key_row["release_tick"]
    print("PASS managed close", receipt["status"], key_row["press_tick"], key_row["release_tick"])


def interrupt(pid, mode):
    revoke = mode == "revoke"
    with live.session(pid) as call:
        live.command(call, "until", "grounded=true")
        if not state(call)["capabilities"]["lab"]:
            toggle(call, True)
        fixture(call, "access_ownership")
        s = state(call)
        ident = live.token()
        live.check(call("submit", id=ident, test="batch", expected_world=s["world"],
                        target=s["target"], adapter_revision=s["adapter_revision"], timeout=6,
                        steps=[prepare(s, box(0)), dict(key("W"), ticks=120)]), "running")
        deadline = time.monotonic() + 3
        while not fixture(call, "access_input_state")["held"]:
            assert time.monotonic() < deadline
        if mode in ("travel", "script", "possession"):
            fixture(call, {"travel": "access_travel", "script": "script_error", "possession": "destroy"}[mode])
            result = finished(call, ident)
            print(mode, result, flush=True)
            assert result["lab_failure_phase"] == "body"
            obj, = result["lab_objects"]
            if mode == "travel":
                from tests.access_checks import until
                until("new world", lambda: (now := call("describe")).get("world") not in (None, s["world"])
                      and now["status"] == "ok")
                assert result["status"] == "world_ended" and not result["cleanup"] and not obj["release_called"]
            elif mode == "possession":
                assert result["status"] == result["lab_cleanup_error"] == "target_changed"
                assert not result["cleanup"] and not obj["gone"] and not obj["release_called"]
                row = result["rows"][1]
                assert row["viewport_up"] and row["status"] == "target_changed"
                assert state(call)["subject"]["kind"] == "none"
                fixture(call, "access_respawn")
                from tests.access_checks import until
                until("respawn", lambda: state(call)["subject"]["kind"] == "character")
                batch(call, prepare(state(call)), expected="fresh_play_required", expected_world=s["world"])
            else:
                assert result["status"] == "script_error" and result["cleanup"] and obj["gone"]
            assert not fixture(call, "access_input_state")["held"]
            toggle(call, False)
            return
        if mode == "shutdown":
            fixture(call, "access_lab_shutdown")
            result = live.check(finished(call, ident), "shutdown")
            assert result["lab_failure_phase"] == "body" and result["lab_cleanup_error"] == "shutdown"
            assert not result["cleanup"] and not result["lab_objects"][0]["release_called"]
            assert result["rows"][1]["viewport_up"] and not fixture(call, "access_input_state")["held"]
            assert call("collect", id=ident) == result
            toggle(call, False)
            return
        if mode == "private":
            try:
                fixture(call, "private_console")
                result = live.check(finished(call, ident), "private_input")
            finally:
                fixture(call, "private_off")
            print(mode, result, flush=True)
            assert not result["cleanup"] and result["lab_failure_phase"] == "body"
            assert result["lab_cleanup_error"] == "private_input" and not result["lab_objects"][0]["release_called"]
            assert not fixture(call, "access_input_state")["held"]
            toggle(call, False)
            return
        if revoke:
            toggle(call, False)
    with live.session(pid) as call:
        result = live.check(finished(call, ident), "lab_disabled" if revoke else "disconnected")
        assert result["lab_failure_phase"] == "body"
        assert not fixture(call, "access_input_state")["held"]
        row, = result["lab_objects"]
        assert result["cleanup"] == row["gone"] == row["released"] == (not revoke), result
        print("interrupted", result["status"], row, flush=True)
        if not revoke:
            toggle(call, False)


def recording(call):
    fixture(call, "access_ownership")
    s = state(call)
    previous = rec(call, "status")["summary"].split()[0].lower()
    assert previous in ("off", "lite", "full")
    try:
        rec(call, "full")
        time.sleep(.1)
        step = prepare(s, dict(type="workshop.crate", args={}))
        step["args"]["ready"] = guards(count=3, health=100) + [[OBSERVER, "guard", CANARY]]
        result = batch(call, step, dict(cmd="wait", seconds=.05), expected_world=s["world"])
        assert result["cleanup"]
        observed = live.check(call("adapter", mode="read", name=FACT, args={}), "ok")
        assert observed["fields"]["count"] == 2
        ident = rec(call, "save")["id"]
        wait(call)
        rec(call, "share")
        try:
            clip = clips.Clip(Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Clips", ident)

            def track(name):
                args = pw.parse(["clip", "read", ident, "--tracks", name])
                return [r for _, r in clip.rows(args)]

            markers = json.dumps(track("markers"))
            adapters = track("adapters")
            assert CANARY not in json.dumps([result, adapters, markers])
            assert OBSERVER not in json.dumps([adapters, markers])
            samples = [row["data"] for row in adapters if row["data"].get("name") == FACT]
            print(markers, samples, flush=True)
            assert "prepare" in markers and "dispose" in markers
            assert all(word not in markers for word in (FACT, "workshop.crate", '"args"', '"ticket"', '"target"'))
            assert len(samples) == 1 and samples[0]["fields"] == observed["fields"]
        finally:
            rec(call, "withdraw")
    finally:
        rec(call, previous)


def guard_only(call):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)
        setup = prepare(state(call))["args"]
        del setup["revision"]
        (path / "guard.json").write_text(json.dumps(setup))
        (path / "count.pw.json").write_text(json.dumps(dict(
            version=1, steps=["wait .02", "bind seen " + FACT], checks=[["seen.count", "==", 2]])))
        result = live.command(call, "case", str(path / "count.pw.json"), "--lab-setup", str(path / "guard.json"),
                              "--allow-setup", "--output", str(path / "out.json"), expected="completed")
        assert result["clean_pass"] and result["lab_objects"] == [], result
        print("guard-only clean pass")


def observed_cases(call, folder, root):
    # Exercise a failing assertion on one of two identical gameplay runs.
    # Count meshes independently of both the slot record and Workshop inventory.
    def observe():
        return live.check(call("adapter", name=OBSERVER, mode="read", args={}), "ok")["fields"]

    baseline = observe()
    assert baseline["originals"] and not baseline["live"]
    doc = json.loads((root / "crate.pw.json").read_text())
    doc["steps"].append("bind audit " + OBSERVER)
    control = doc["variants"]["control"]
    case = folder / "observed.pw.json"
    for n in (1, 2):
        control["checks"][1][2] = 99 if n == 1 else 100
        case.write_text(json.dumps(doc))
        report = live.command(call, "case", str(case), "--variant", "control",
                              "--lab-setup", str(root / "crate.setup.json"), "--allow-setup",
                              "--output", str(folder / f"observed{n}.json"),
                              expected="assertion_failed" if n == 1 else "completed")
        saved = json.loads(Path(report["receipt"]).read_text())
        assert saved["cleanup"] and saved["verdict"] == ("FAIL" if n == 1 else "PASS")
        if n == 1:
            assert saved["first_failure"] == "seen.health"
        during, after = saved["rows"][-1]["fields"], observe()
        assert during["originals"] and during["live"] and during["meshes"] == baseline["meshes"] + 1
        assert after["originals"] and not after["live"] and after["meshes"] == baseline["meshes"]
        assert during["instances"] == after["instances"] == baseline["instances"] + n
        print(saved["verdict"], "mesh counts", baseline["meshes"], during["meshes"], after["meshes"],
              "distinct extras", after["instances"])


def cases(call, audit=False):
    root = Path(__file__).resolve().parents[1] / "examples/lab"
    with tempfile.TemporaryDirectory() as folder:
        def check_case(variant, status="completed"):
            path = Path(folder) / (variant + status + ".json")
            report = live.command(call, "case", str(root / "crate.pw.json"), "--variant", variant,
                                  "--lab-setup", str(root / "crate.setup.json"), "--allow-setup",
                                  "--output", str(path), expected=status)
            result = json.loads(path.read_text())
            assert result["verdict"] == report["verdict"] and not report["clean_pass"]
            return result

        if audit:
            observed_cases(call, Path(folder), root)
        for variant, health, steam in (("control", 100, 100), ("main", 75, 90)):
            result = check_case(variant)
            assert result["verdict"] == "PASS", result
            data = result["rows"][-1]["fields"]
            print(variant, data)
            assert data["selected"] and data["originals"] and (data["health"], data["steam"]) == (health, steam)
            assert result["modified"] and result["cleanup"] and result["lab_objects"][0]["gone"]
            assert result["lab_start_tick"] < result["lab_input_check_tick"] < result["lab_cleanup_tick"]
            after = live.check(call("adapter", mode="read", name=FACT, args={}), "ok")["fields"]
            assert after["count"] == 2 and after["clear"] and after["originals"] and after["steam"] == steam
        refused = check_case("main", "lab_mismatch")
        assert refused["verdict"] == "INCONCLUSIVE" and "first_input" not in refused
        assert not refused["lab_objects"][0]["allocated"]


def repeat(call):
    """Second fresh start on Both, also the compact Bridge-only workload."""
    live.command(call, "until", "grounded=true")
    if not state(call)["capabilities"]["lab"]:
        toggle(call, True)
    fixture(call, "access_ownership")
    s = state(call)
    toggle(call, False)
    before = fixture(call, "access_lab_counts")
    batch(call, prepare(s, box(0)), key("W"), expected="setup_disabled", expected_world=s["world"])
    assert not state(call).get("modified") and fixture(call, "access_lab_counts") == before
    print("fresh start, raw denial, legacy grant", s["capabilities"]["legacy_setup"], s["world"])
    toggle(call, True)
    try:
        guard_only(call)
        request = dict(test="batch", target=s["target"], expected_world=s["world"],
                       adapter_revision=s["adapter_revision"], timeout=3, steps=[prepare(s, box(0)), key("W")])
        for field, status in (("target", "stale_target"), ("expected_world", "session_changed")):
            live.check(call("submit", id=live.token(), **dict(request, **{field: live.token()})), status)
        assert fixture(call, "access_lab_counts") == before and not state(call).get("modified")
        cases(call, audit=True)
        partial = batch(call, prepare(s, box(0), box(5)), key("W"), expected="initialization_failed",
                        expected_world=s["world"])
        assert partial["cleanup"] and "first_input" not in partial
        assert all(obj["gone"] and obj["released"] for obj in partial["lab_objects"])
        assert fixture(call, "access_lab_counts")["order"].endswith("50")
    finally:
        toggle(call, False)


def remapped(call):
    """New input mappings during a managed key hold. The Lab run keeps going and releases the key."""
    live.command(call, "until", "grounded=true")
    if not state(call)["capabilities"]["lab"]:
        toggle(call, True)
    try:
        fixture(call, "access_ownership")
        s = state(call)
        ident = live.token()
        live.check(call("submit", id=ident, test="batch", expected_world=s["world"],
                        target=s["target"], adapter_revision=s["adapter_revision"], timeout=10,
                        # At 48 fps a 240-tick hold consumes the default 5 s child deadline.
                        steps=[prepare(s, box(0)), dict(key("W"), ticks=240, timeout=10)]), "running")
        deadline = time.monotonic() + 3
        while not fixture(call, "access_input_state")["held"]:
            assert time.monotonic() < deadline
        fixture(call, "mapping_extra")
        try:
            result = live.check(finished(call, ident), "completed")
        finally:
            fixture(call, "mapping_restore")
        row = result["rows"][1]
        assert result["mapping_changed"] and result["cleanup"], result
        assert row["viewport_down"] and row["viewport_up"] and row["release_tick"] - row["press_tick"] >= 240, row
        assert not fixture(call, "access_input_state")["held"]
        print("Lab run through new mappings PASS", row["press_tick"], row["release_tick"])
    finally:
        toggle(call, False)


def verify(pid, only=None):
    if only:
        mode, = only
        if mode in ("disconnect", "revoke", "private", "travel", "script", "shutdown", "possession"):
            return interrupt(pid, mode)
        with live.session(pid) as call:
            if mode == "repeat":
                return repeat(call)
            if mode == "remap":
                return remapped(call)
            if mode == "inputs":
                live.command(call, "until", "grounded=true")
                if not state(call)["capabilities"]["lab"]:
                    toggle(call, True)
                try:
                    fixture(call, "access_ownership")
                    s = state(call)
                    controls = [dict(key="K", start=2, ticks=3)]
                    setup = prepare(s, box(0))
                    step = dict(cmd="inputs", test="inputs", ticks=7, controls=controls)
                    schedule = batch(call, setup, step, expected_world=s["world"])
                    delivered = schedule["rows"][1]
                    assert delivered["press_tick"] == delivered["scheduled_tick"] + 2, delivered
                    assert delivered["release_tick"] == delivered["press_tick"] + 3, delivered
                    assert delivered["cleanup"] and schedule["cleanup"] and schedule["lab_objects"][0]["gone"]
                    commands = [SimpleNamespace(cmd="setup", scenario=setup), SimpleNamespace(**step)]
                    assert lab_setup.evidence_gap(schedule, s, commands, schedule["id"]) is None, schedule
                    print("managed inputs", delivered)
                    return
                finally:
                    toggle(call, False)
            if mode != "record":
                return fault(call, mode)
            live.command(call, "until", "grounded=true")
            if not state(call)["capabilities"]["lab"]:
                toggle(call, True)
            try:
                return recording(call)
            finally:
                toggle(call, False)
    with live.session(pid) as call:
        live.command(call, "until", "grounded=true")
        assert not state(call)["capabilities"]["legacy_setup"]
        value_probe(call)
        try:
            fixture(call, "access_ownership")
            s = state(call)
            print(s["map"], s["lab_types"], flush=True)
            assert s["capabilities"]["prepare"] and "workshop.crate" in s["lab_types"]
            guard_only(call)

            def run(step, *body, expected="completed"):
                result = batch(call, step, *body, expected=expected, expected_world=s["world"])
                print(expected, result.get("lab_objects"), result.get("cleanup"), flush=True)
                return result

            before = fixture(call, "access_lab_counts")
            for phase in ("before", "ready", "after"):
                repeated = prepare(s, box(0))
                repeated["args"][phase].extend(guards(count=3))
                run(repeated, key("K"), expected="invalid_lab_guard")
            assert before == fixture(call, "access_lab_counts")
            malformed = prepare(s)
            malformed["args"]["before"] = guards(steam=99.99)
            run(malformed, key("K"), expected="invalid_lab_guard")
            for extra in (dict(optional=True), dict(test="key")):
                run(dict(prepare(s), **extra), key("K"), expected="invalid_batch")
            run(prepare(s), prepare(s), expected="invalid_prepare")
            # Only a guarded program may name expected errors.
            batch(call, prepare(s), key("K"), expected="invalid_prepare", expected_world=s["world"],
                  allow_errors=[dict(category="LogTemp", contains="optional table is missing")])
            wrong = prepare(s, box(0))
            wrong["args"]["before"] = guards(count=3)
            denied = run(wrong, key("K"), expected="lab_mismatch")
            assert denied["lab_failure_phase"] == "before"
            assert not denied["lab_objects"][0]["allocated"] and "first_input" not in denied
            counts(call)
            for slots, code in [([0, 0], "spawn_refused"), ([0, 2], "lab_actor_lost"),
                                ([3], "lab_actor_lost"), ([4], "lab_actor_lost"), ([5], "initialization_failed")]:
                before = fixture(call, "access_lab_counts")
                result = run(prepare(s, *map(box, slots)), key("K"), expected=code)
                assert result["lab_failure_phase"] == "create"
                after = fixture(call, "access_lab_counts")
                assert after["calls"] - before["calls"] == (1 if slots == [0, 0] else len(slots))
                assert after["nulls"] - before["nulls"] == int(slots[-1] in (2, 3, 4))
                assert result["cleanup"] and "first_input" not in result
                for i, row in enumerate(result["lab_objects"]):
                    allocated = not (slots == [0, 0] and i == 1)
                    assert row["allocated"] == row["released"] == row["gone"] == row["release_called"] == allocated
                counts(call)

            pair = run(prepare(s, box(0), box(1)))
            assert pair["cleanup"] and all(row["gone"] for row in pair["lab_objects"])
            assert fixture(call, "access_lab_counts")["order"].endswith("10")
            for version in (True, "1"):
                forged = prepare(s)
                forged["args"]["lab_setup"] = version
                run(forged, key("K"), expected="invalid_prepare")
            bad = prepare(s, box(0))
            bad["args"]["ready"] = guards(count=3)
            missed = run(bad, key("K"), expected="lab_mismatch")
            assert missed["lab_failure_phase"] == "ready"
            recheck = run(prepare(s, box(9)), key("K"), expected="lab_not_ready")
            assert recheck["lab_failure_phase"] == "input_check" and "first_input" not in recheck
            assert recheck["cleanup"] and recheck["lab_objects"][0]["gone"]
            assert missed["cleanup"] and missed["lab_objects"][0]["gone"]
            counts(call)
            timed = live.check(call("submit", id=live.token(), test="batch", expected_world=s["world"],
                                    target=s["target"], adapter_revision=s["adapter_revision"], timeout=.5,
                                    steps=[prepare(s, box(0)), dict(cmd="wait", seconds=2), key("K")]), "running")
            expired = live.check(finished(call, timed["id"]), "plan_timeout")
            assert expired["lab_failure_phase"] == "body"
            assert expired["cleanup"] and expired["lab_objects"][0]["gone"]
            counts(call)
            ident = live.token()
            submit = dict(id=ident, test="batch", expected_world=s["world"], target=s["target"],
                          timeout=6, adapter_revision=s["adapter_revision"],
                          steps=[prepare(s, box(0)), dict(key("W"), ticks=120)])
            live.check(call("submit", **submit), "running")
            live.check(call("submit", **submit), "running")
            conflict = dict(submit, steps=[submit["steps"][0], dict(key("w"), ticks=120)])
            live.check(call("submit", **conflict), "id_conflict")
            deadline = time.monotonic() + 3
            while not fixture(call, "access_input_state")["held"]:
                assert time.monotonic() < deadline
            live.check(call("control", id=ident, command="cancel"), "running")
            stop = live.check(finished(call, ident), "cancelled")
            assert stop["cleanup"] and stop["lab_objects"][0]["gone"] and stop["rows"][1]["viewport_up"]
            assert not fixture(call, "access_input_state")["held"]
            assert call("collect", id=ident) == stop
            print("duplicate, conflict, held cancel, release and collect passed")
            cases(call)
            counts(call)
            failed = run(prepare(s, box(6)), expected="cleanup_unconfirmed")
            assert failed["lab_failure_phase"] == "dispose" and "step" not in failed
            assert failed["cleanup"] is False and not failed["lab_objects"][0]["released"]
            run(prepare(s), expected="fresh_play_required")
        finally:
            if state(call)["capabilities"]["lab"]:
                toggle(call, False)
