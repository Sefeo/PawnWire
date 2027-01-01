# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Disposable UE 5.7 editor boundary trial. The parent never watches the journal."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import tempfile
import uuid
import zipfile

from cli.clips import linked
from tests import report_block


def require(test, message):
    if not test:
        raise RuntimeError(message)


def clock():
    # WindowsPlatformTime::Seconds uses QPC with this offset in 5.7.
    return time.perf_counter() + 16777216


def check_child(child, exe):
    name = ctypes.create_unicode_buffer(32768)
    size = ctypes.c_ulong(len(name))
    require(ctypes.windll.kernel32.QueryFullProcessImageNameW(
        ctypes.c_void_p(int(child._handle)), 0, name, ctypes.byref(size))
        and Path(name.value) == exe, "unexpected child image")


def launch(engine, host):
    host = Path(host).absolute()
    require(host == host.resolve() == Path.home() / "Documents/Codex/PW160/57-Recorder", "wrong host")
    project = host / "WireTest.uproject"
    plugin = host / "Plugins/PawnWire"
    profile = json.loads((plugin / "profile.json").read_text("utf-8-sig"))
    marker = plugin / "Source/PawnWireRecorder/Private/TestHost.marker"
    require(profile.get("testHost") is True and profile["profile"] == "Recorder"
            and marker.read_text("utf-8-sig").strip() == "Disposable test host"
            and json.loads(project.read_text("utf-8-sig"))["EngineAssociation"] == "5.7", "not Recorder 5.7")
    exe = Path(engine).resolve() / "Engine/Binaries/Win64/UnrealEditor.exe"
    token = uuid.uuid4().hex
    store = host / ("Boundary-" + token)
    clips = store / "PawnWire/Clips"
    store.mkdir()
    clips.mkdir(parents=True)
    evidence = host.parent / ("witness-" + token)
    evidence.mkdir()
    print(evidence, flush=True)
    env = dict(os.environ, LOCALAPPDATA=str(store), UE_SKIP_UBT_SDK_SETUP="1")
    for key, sub in (("UE-LocalDataCachePath", "DerivedDataCache"), ("UE-ZenDataPath", "Zen/Data")):
        cache = Path(os.environ["LOCALAPPDATA"]) / "UnrealEngine/Common" / sub
        if cache.is_dir():
            env.setdefault(key, str(cache))
    args = [str(exe), str(project), "-DisablePlugins=AIAssistant,ModelContextProtocol,AllToolsets",
            "-nullrhi", "-nocef", "-unattended", "-nosound", "-nosplash", "-NoLiveCoding",
            "-NoSourceControl", "-NoP4", "-PawnWireTestHost", "-PawnWireMode=Recorder",
            "-PawnWireHistory=Lite", "-PawnWireRecoveryTrial", "-PawnWireRun=" + token,
            "-ExecCmds=t.MaxFPS 60,Automation RunTests PawnWire.TestHost.RecorderPeers",
            "-TestExit=Automation Test Queue Empty", "-abslog=" + str(evidence / "editor.log"), *report_block.FLAGS]
    for path in (project, marker, exe, store, clips, evidence):
        require(path.resolve(strict=True) == path and not linked(path), f"unsafe path {path}")
    require(not any(clips.iterdir()) and Path(env["LOCALAPPDATA"]) == store, "invalid isolation")
    info = dict(args=args, store=str(store), started=clock())
    log = evidence / "run.json"
    log.write_text(json.dumps(info, indent=2))
    child = subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    check_child(child, exe)
    info["pid"] = child.pid
    game, worker = bytearray(), bytearray()
    # Before anything is timed: this trial ends by killing the editor, which must not be reported.
    # Outside the try, so that a failure here leaves the editor running and does not kill it.
    report_block.end_reporter(child.pid, starting=True)
    try:
        until = info["started"] + 90
        while child.poll() is None and clock() < until:
            for name, buf in (("producer", game), ("writer", worker)):
                path = clips / (name + ".txt")
                if path.exists():
                    with path.open("rb") as stream:
                        stream.seek(len(buf))
                        buf.extend(stream.read())
            if b"\n" in game and "ready" not in info:
                require(game.startswith(f"ready {token}\n".encode()), "wrong PIE store/token")
                info["ready"] = clock()
                until = info["ready"] + 120
            require(b"rejected plant" not in game, "plant rejected")
            if "plant" not in info and b"\nplant " in game:
                row, sep, _ = game.split(b"\nplant ", 1)[1].partition(b"\n")
                if sep:
                    info["observed"] = clock()
                    info["plant"] = float(row.split()[0])
                    require(0 <= info["observed"] - info["plant"] < .5, "clock mismatch or missed plant")
                    deadline = info["plant"] + .5
            if "plant" in info and clock() >= deadline:
                break
            time.sleep(.001 if "plant" in info else .004)
        else:
            raise RuntimeError("child exited or missed admission deadline")
    finally:
        if child.poll() is None:
            check_child(child, exe)
            info["kill"] = clock()
            child.kill()
            child.wait(timeout=15)
            info["exit"] = clock()
        log.write_text(json.dumps(info, indent=2))
        (evidence / "producer.txt").write_bytes(game)
        (evidence / "writer.txt").write_bytes(worker)
    report_block.require_blocked((evidence / "editor.log").read_text("utf-8-sig", errors="replace"),
                                 evidence / "editor.log")
    # Preserve only the small trial inputs outside the disposable project.
    archive(evidence, clips)
    return evidence


def archive(evidence, clips):
    with zipfile.ZipFile(evidence / "inputs.zip", "x", zipfile.ZIP_DEFLATED) as out:
        for path in clips.glob("*/*"):
            require(path.is_file() and path.resolve() == path and not linked(path), "unexpected trial file")
            out.write(path, path.relative_to(clips))
    (evidence / "inputs.sha256").write_text(hashlib.sha256((evidence / "inputs.zip").read_bytes()).hexdigest())


def sweep(clip, journal, data, seals):
    from tests.seal_probe import replay
    # Exercise every byte offset on the two small real fixtures. A valid earlier
    # seal must survive even when a subsequent header or payload is torn.
    lines = journal.splitlines(keepends=True)
    require(len(lines) == len(seals), "unexpected frame count")
    for i, seal in enumerate(seals):
        start = seals[i-1].end if i else 0
        for cut in range(start, seal.end):
            require(len(replay(clip, journal, data[:cut])) == i, f"data cut {cut}")
        for cut in range(sum(map(len, lines[:i])), sum(map(len, lines[:i+1]))):
            require(len(replay(clip, journal[:cut], data)) == i, f"frame cut {cut}")
        for pos in (start, start+51, seal.end-1):
            copy = bytearray(data)
            copy[pos] ^= 1
            require(len(replay(clip, journal, copy)) == i, f"damaged record {pos}")


def verify(evidence, clips=None):
    from cli.clips import load, read_block
    from tests.seal_probe import replay

    info = json.loads((evidence / "run.json").read_text())
    clips = clips or Path(info["store"]) / "PawnWire/Clips"
    delay = info["kill"] - info["plant"]
    require(.5 <= delay <= .55 and info["exit"] - info["kill"] <= 15, f"missed deadline {delay}")
    phases = []
    for line in (evidence / "producer.txt").read_text().splitlines():
        key, *fields = line.split()
        if key == "ready":
            continue
        if key == "begin":
            phase, clip, start = fields
            require(int(phase) == len(phases), "phase order")
            phases.append(dict(clip=clip, start=float(start), ids=[], seals=[], extra=[], live=[], samples=[]))
        trial = phases[-1]
        if key == "ids":
            trial["ids"].extend(map(int, fields))
        if key == "seal":
            ordinal, cut, cost, queue, memory = fields
            require(int(ordinal) == len(trial["seals"]) + 1, "seal order")
            trial["samples"].append((int(queue), int(memory)))
            trial["seals"].append((float(cut), float(cost), len(trial["ids"])))
        elif key in ("live", "extra"):
            trial[key].append(tuple(map(float, fields)))
            if key == "live":
                trial["samples"].append(tuple(map(int, fields[1:])))
        elif key not in ("begin", "ids"):
            trial[key] = fields
    require(len(phases) == 9, "missing phase")
    worker = [line.split() for line in (evidence / "writer.txt").read_text().splitlines()]
    require(all(row[0] in ("work", "ack") for row in worker), "journal write or loss failure")
    require(not list(clips.glob("*/shared.json")), "unexpected share")
    summary = []
    for phase, trial in enumerate(phases):
        clip = trial["clip"]
        folder = clips / clip
        interrupted = phase == 8
        path = folder / ("blocks.bin.part" if interrupted else "blocks.bin")
        data = path.read_bytes()
        journal = (folder / "probe.part").read_bytes()
        seals = replay(clip, journal, data)
        cuts = trial["seals"]
        work = [r for r in worker if r[1] == clip and r[0] == "work"]
        acks = [r for r in worker if r[1] == clip and r[0] == "ack"]
        require(len(cuts) >= len(seals) >= len(acks) > 0, f"acknowledged prefix missing {phase}")
        if phase in (0, 8):
            sweep(clip, journal, data, seals)
        require(len(trial["extra"]) == {2: 4, 8: 1}.get(phase, 0)
                and all(age >= .25 for _, age in trial["extra"]), f"trigger count {phase}")
        require((seals[-1].gap is not None) == (phase in (0, 8)), f"gap {phase}")
        latencies, ages, rows = [], [], []
        for i, seal in enumerate(seals):
            cut, _, end = cuts[i]
            require(abs(cut - trial["start"] - seal.time) < 1e-5, "clock mismatch")
            current = [r for block in seal.blocks.values() for r in block["rows"]]
            expected = trial["ids"][cuts[i-1][2] if i else 0:end]
            require(sorted(expected) == sorted(r["seq"] for r in current), f"admission mismatch {phase}/{i}")
            rows.extend(current)
            if i < len(acks):
                ack = acks[i]
                require(int(ack[2]) == int(work[i][2]) == i+1 and int(ack[4]) == seal.end, "bad acknowledgment")
                require(cut <= float(work[i][3]) <= float(ack[3]), "write ordering")
                ages.append(float(work[i][3]) - cut)
                latencies.append(float(ack[3]) - cut)
                if phase != 7 and i+1 < len(cuts):
                    require(float(ack[3]) < cuts[i+1][0], "writer fell behind")
        if not interrupted:
            require(len(data) == seals[-1].end and len(rows) == len(trial["ids"]), "Stop extent")
            require(len(acks) == len(cuts) and trial["done"] == [clip], "incomplete Stop")
            meta = load(folder / "manifest.json")
            require(meta["schema"] == 4 and meta["id"] == clip and meta["gaps"] ==
                    ({"diagnostics": 1} if phase == 0 else {}), "bad clean twin")
            blocks = [read_block(folder, b) for b in meta["blocks"]]
            require(blocks == [b for seal in seals for b in seal.blocks.values()], "manifest mismatch")
            if phase == 0:
                copy = clips / trial["invisible"][0]
                require((copy / "blocks.bin").read_bytes() == data and not (copy / "manifest.json").exists(),
                        "manifestless control")
                require(abs(meta["loss_windows"]["diagnostics"]["first"] - seals[-1].gap) < .00001, "gap time")
        else:
            require(not (folder / "manifest.json").exists() and any(
                r["seq"] == int(trial["plant"][1]) and r["event"] == "blueprint"
                and "PW160" in r["data"]["message"] for r in rows), "missing planted exception")
        if phase in (1, 2):
            kind = "warning" if phase == 1 else "error"
            require(sum(r["event"] == kind for r in rows) == 7, f"lost {kind}")
        if phase in (5, 6):
            saved = clips / trial["save"][0]
            f9 = load(saved / "manifest.json")
            history = [read_block(saved, b) for b in f9["blocks"]]
            marker, = [r for seal in seals for r in seal.blocks.get("markers", {}).get("rows", [])
                       if r["event"] == "save"]
            shared = {r["seq"]: r for b in history for r in b["rows"]}
            require(f9["schema"] == 4 and f9["mode"] == "Lite" and f9["marker_seq"] == marker["seq"]
                    and shared[marker["seq"]]["event"] == "save" and f9["gaps"] == {"diagnostics": 1}
                    and not any(b["track"] == "adapters" for b in f9["blocks"]), "F9 view mismatch")
            press, = [r for r in rows if r.get("action") == "IA_Trial" and r["seq"] < marker["seq"]]
            require(shared[press["seq"]]["value"] == press["value"] and any(
                b.get("held", {}).get("IA_Trial") == press["value"] for b in history), "F9 held state")
            for seal in seals:
                reports = seal.blocks["adapters"]["rows"]
                require(reports[0]["data"].get("baseline") and all(
                    r["data"]["name"] == "test.cadence" for r in reports), "dense report baseline")
        if phase == 7:
            require(max(latencies) >= 1.4 and max(ages) > .25 and
                    sum(cuts[0][0] < t < float(acks[0][3]) for t, _, _ in trial["live"]) > 10, "stall")
        if not interrupted:
            actions = [r["value"] for r in rows if r.get("action") == "IA_Trial"]
            require(actions == [[1, 0, 0], [0, 0, 0]], f"action {phase}")
            for seal in seals[1:]:
                require(seal.blocks["actions"]["held"]["IA_Trial"] == actions[0], f"held {phase}")
        n = sum(len(s.blocks) for s in seals)
        committed = cuts[len(seals)-1][2]
        queued = cuts[-1][2]
        summary.append(dict(phase=phase, clip=clip, seconds=seals[-1].time, rows=len(rows), records=n,
                            projected_minutes=200*seals[-1].time/n, data=len(data), journal=len(journal),
                            seal_us=max(c[1] for c in cuts), peak_bytes=max(m for _, m in trial["samples"]),
                            queue=max(q for q, _ in trial["samples"]), queue_ms=max(ages)*1000,
                            commit_ms=max(latencies)*1000, acknowledged=len(acks), verified=len(seals),
                            queued_missing=trial["ids"][committed:queued], open_missing=trial["ids"][queued:],
                            uncommitted_bytes=len(data)-seals[-1].end,
                            last_live_delta=trial["live"][-1][0]-cuts[len(seals)-1][0] if interrupted else None))
    (evidence / "summary.json").write_text(json.dumps(summary, indent=2))
    print(f"PASS {len(phases)} phases, admission to kill {delay:.6f}s")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--verify":
        folder = Path(sys.argv[2])
        source = folder / "inputs.zip"
        require(hashlib.sha256(source.read_bytes()).hexdigest() == (folder / "inputs.sha256").read_text(),
                "evidence changed")
        with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(source) as saved:
            saved.extractall(tmp)
            verify(folder, Path(tmp))
    else:
        verify(launch(*sys.argv[1:]))
