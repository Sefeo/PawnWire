# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Validate the real PIE recorder and offline handoff without desktop input."""
from pathlib import Path
import os
import time

from cli import pw, clips
from tests.live import check


def rec(call, name):
    return check(call("recorder_test", command=name), "ok")


def wait(call):
    for _ in range(150):
        status = rec(call, "status")
        if not status["pending"]:
            return status
        time.sleep(.05)
    raise AssertionError(status)


def capture(call, full):
    rec(call, "keys")
    rec(call, "full" if full else "lite")
    rec(call, "record")
    rec(call, "bookmark")
    rec(call, "noise")
    rec(call, "suppression")
    check(call("fixture", command="probe"), "ok")
    time.sleep(.55)
    check(call("fixture", command="launch"), "ok")
    time.sleep(.55)
    check(call("fixture", command="remove"), "ok")
    if full:
        check(call("fixture", command="fx"), "ok")
        time.sleep(.35)
        check(call("fixture", command="montage"), "ok")
        check(call("fixture", command="activate"), "ok")
        check(call("fixture", command="interrupt"), "ok")
        time.sleep(.15)


def end_capture(call):
    rec(call, "bookmark")
    manual = rec(call, "record")["id"]
    wait(call)
    rec(call, "tail")
    first = rec(call, "save")["id"]
    rec(call, "tail")
    last = rec(call, "save")["id"]
    done = wait(call)
    assert len({manual, first, last}) == 3, done
    root = Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Clips"
    for key in [manual, first, last]:
        manifest = clips.load(root / key / "manifest.json")
        assert manifest["id"] == key and not manifest["drops"], manifest["counts"]
        assert manifest["saved_utc"].endswith("Z")
        assert manifest["tail_requested"] == (3 if key == first else 0)
        assert manifest["tail_actual"] == manifest["tail_requested"]
        if key == manual:
            assert manifest["mode"] == "Manual" and manifest["capture_detail"] == "Full"
        else:
            assert manifest["capture_detail"] == manifest["mode"] in ("Lite", "Full")
        if key == first:
            assert 2.95 <= manifest["duration"] - manifest["save"] <= 3.01
        assert not (root / key / "shared.json").exists()
    rec(call, "share")
    try:
        clip = clips.Clip(root, last)
        print("clip", last, clip.show())
        assert not clip.decoded
        def track(name):
            return [r for _, r in clip.rows(pw.parse(["clip","read",last,"--tracks",name]))]
        keys = track("keys")
        assert {"Zero","F","LeftMouseButton","RightMouseButton","SpaceBar","MouseX"} <= {r.get("key") for r in keys}, keys
        if call("describe")["drive"]:
            assert any(r.get("source")=="driver" for r in keys), keys
        assert not {"X","Z"} & {r.get("key") for r in keys}, keys
        assert {"reset","resume"} <= {r["event"] for r in keys}
        for op in ("coverage","summarize"):
            report = clips.execute(pw.parse(["clip",op,last]),root)
            assert clips.fits(report) and report["rows"]
        target = next(r["data"]["object"] for r in track("actors") if r["event"]=="spawn_owned")
        assert clips.execute(pw.parse(["clip","object",last,target]),root)["rows"]
        assert any(r["event"]=="camera_candidate" for r in track("aim"))
        assert any(r["data"]["field"]=="volume" for r in track("environment"))
        assert any(r["data"]["field"]=="movement" and r["event"]=="change" for r in track("state"))
        actors = track("actors")
        motion = clips.execute(pw.parse(["clip","motion",last,"--component","RecordedMover"]),root)
        print("child travel",motion)
        assert clips.fits(motion) and len(motion["rows"]) == 1, motion
        segment = motion["rows"][0]
        assert abs(segment["cm"]-600)<2 and segment["actor_peak_cm_s"]==0 and segment["peak_cm_s"]>=3900, segment
        assert not any(r["event"]=="travel" for r in clip.show()["rows"])
        assert any(r["event"]=="travel" and r["data"]["object"]==target for r in actors), actors
        assert any(r["event"] in ("spawn_forward","spawn_aim") and "PawnWireTestAnchor" in r["data"]["object"] for r in actors), actors
        assert not any("PlayerCameraManager" in r["data"]["object"] for r in actors)
        assert not any(r["data"]["field"] in ("CreationMethod","PlayerCameraManager","LastSpectatorStateSynchTime") for r in track("state"))
        assert any("physics_volume_water=" in r["data"]["value"] for r in track("environment"))
        assert "mouse" in clip.show() and not any(r["event"]=="axis" for r in clip.show()["rows"])
        assert {"spawn_owned","lifecycle","destroy"} <= {r["event"] for r in actors}, actors
        assert any(r["data"].get("physics") and r["data"]["parent"]=="None" for r in actors), actors
        assert any(r["data"]["object"]=="PWWorldFX" for r in track("fx"))
        if clip.info["mode"]=="Full":
            assert any(r.get("data",{}).get("sequences") for r in track("anim"))
        print("probes PASS", clip.info["mode"], clip.info["sample_p95_us"], clip.info["sample_peak_us"])
        def read(*args):
            page = clip.read(pw.parse(["clip", "read", last, *args]))
            assert clips.fits(page) and len(page["rows"]) <= 15
            return page["rows"]
        logs = read("--tracks", "diagnostics")
        assert any(r.get("count") == 200 for r in logs), logs
        assert "token=private" not in str(logs)
        assert any(r["event"].lower()=="ensure" for r in logs), logs
        assert read("--tracks", "objects", "--at", "save")
        assert read("--tracks", "motion", "--from", "0s", "--to", "1s")
        assert sum(r["event"].lower()=="blueprint" for r in logs) == 1, logs
        contacts = read("--tracks", "contacts")
        if contacts:
            samples = read("--at", "e" + str(contacts[0]["seq"]), "--tracks", "objects")
            assert samples and samples[0]["data"]["related"] == contacts[0]["seq"]
        if clip.info["mode"] == "Full":
            anim = {r["event"].lower() for r in read("--tracks", "anim")}
            fx = {r["event"].lower() for r in read("--tracks", "fx")}
            assert {"montage_start", "montage_interrupted"} <= anim, anim
            assert {"activated", "deactivated"} <= fx, fx
        assert read("--tracks", "actions")
        if call("describe")["drive"]:
            # The Third Person fixture presses Jump through the viewport.
            # A reset event alone does not prove an action was observed.
            actions = track("actions")
            assert any(r.get("action") == "IA_Jump" and r["event"] == "value" and
                       any(r["value"]) for r in actions), actions[:6]
        assert read("--tracks", "input")
        assert len(clip.blocks) > 1
    finally:
        rec(call, "withdraw")
    try:
        clips.Clip(root, last)
    except ValueError:
        print("offline privacy PASS")
    else:
        raise AssertionError("withdrawal failed")
    rec(call, "off")
    # Explicit manual recording must also work with rolling history disabled.
    short = rec(call, "record")["id"]
    rec(call, "bookmark")
    check(call("fixture", command="probe"), "ok")
    time.sleep(.7)
    check(call("fixture", command="remove"), "ok")
    rec(call, "record")
    wait(call)
    assert rec(call, "status")["show_command"] == f"./pw.cmd clip show {short}"
    off = clips.load(root / short / "manifest.json")
    assert off["mode"] == "Manual" and off["events"]["bookmark"] == 1
    assert off["capture_detail"] == "Full" and off["counts"]["motion"] > 0
    rec(call, "share")
    try:
        child = clips.execute(pw.parse(["clip","motion",short,"--component","RecordedMover"]), root)
        assert len(child["rows"]) == 1 and abs(child["rows"][0]["cm"]-600)<2, child
    finally:
        rec(call, "withdraw")
    print("manual with history off PASS")
