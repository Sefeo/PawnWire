# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Kills a disposable test editor at five chosen points, and later compares what was recovered with its own witness.

tools/Test-Interruption.ps1 starts it. Each phase is one process, held at its point by tests/native/Recorder/KillTrial.h.
All phases share one store, which tools/Test-ClipPanel.ps1 -KilledStore then opens in a new editor and passes back to
`verify`. Nothing in the store is repaired in between, and no recovery code reads the witness.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid

from cli.clips import linked
from tests import report_block
from tests.recovery_trial import check_child, require

ROOT = Path(__file__).resolve().parents[1]
SEED = "0123456789abcdef"
# What each phase leaves: the kind of each recording, and which manifest lies beside it.
PHASES = {"Unsaved": {}, "DuringTail": {"f9": None}, "PauseBeforePublish": {"save": "manifest.json.part"},
          "PauseAfterPublish": {"save": "manifest.json"}, "Record": {"manual": None, "history": None}}
SENT = ("SendData", "UploadState", "datarouter")
GROUPED = {"diagnostics", "objects", "contacts"}    # The writer joins or leaves out some of these rows.


def inventory(folder):
    found = {}
    for path in sorted(folder.rglob("*")):
        require(not linked(path), f"link in the store {path}")
        if path.is_file():
            found[path.relative_to(folder).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return found


def witness(text):
    """Complete lines only: the process may have been killed while it wrote the last one.

    Each row also keeps how many cuts came before it. A block is cut before the next one gets a row, so that is its block.
    """
    result = dict(rows={}, cuts=[], beats=0, expect={}, marks=set(), saved=0)
    for line in text[:text.rfind("\n") + 1].splitlines():
        key, *rest = line.split()
        if key == "row":
            require(int(rest[0]) not in result["rows"], f"row {rest[0]} twice")
            result["rows"][int(rest[0])] = (int(rest[1]), rest[2], len(result["cuts"]))
        elif key == "cut":
            result["cuts"].append(float(rest[0]))
        elif key == "beat":
            result["beats"] = int(rest[0])
        elif key == "expect":
            result["expect"][rest[0]] = (rest[1], int(rest[2]), float(rest[3]), float(rest[4]))    # Through in us, end and start clock.
        elif key == "failed":
            raise RuntimeError(line)
        else:
            result["marks"].add(key)
            if key == "ready":
                result["saved"] = len(result["cuts"])      # F9 without a tail has just cut its last block.
    return result


def leased(journal):
    """Whether a living process still owns this journal. It lets others read, never write."""
    try:
        with journal.open("r+b"):
            return False
    except PermissionError:
        return True


def sent(places, since):
    """Crash reporter logs written since then which speak of an upload."""
    return [path for place in places if place.is_dir() for path in place.rglob("*.log")
            if path.stat().st_mtime >= since and any(word in path.read_text("utf-8", errors="replace") for word in SENT)]


def command(exe, project, phase, log):
    args = [str(exe), str(project), "-DisablePlugins=AIAssistant,ModelContextProtocol,AllToolsets", "-nullrhi", "-nocef",
            "-unattended", "-nosound", "-nosplash", "-NoLiveCoding", "-NoSourceControl", "-NoP4", "-forcelogflush",
            "-PawnWireMode=Recorder", "-PawnWireHistory=Lite", "-PawnWireTestHost", "-PawnWireKill=" + phase,
            "-abslog=" + str(log), *report_block.FLAGS]
    if phase == "Record":
        return args + ["-ExecCmds=t.MaxFPS 60,Automation RunTests PawnWire.TestHost.RecorderPeers",
                       "-TestExit=Automation Test Queue Empty"]
    return args + ["-game", "-PawnWireRecorderSmoke", "-ExecCmds=t.MaxFPS 60"]


def left(phase, clips, new, seen, log):
    """Checks what lies on the disk while the process is held, and names each recording."""
    wanted = PHASES[phase]
    require(len(new) == len(wanted), f"{phase}: recordings {new}")
    if phase in ("Unsaved", "DuringTail", "Record"):
        require(set(seen["expect"]) == set(wanted), f"{phase}: witness expects {seen['expect']}")
        kinds = {kind: clip for kind, (clip, *_) in seen["expect"].items()}
    else:
        kinds = {"save": new[0]}
        require(f"PW_KILL hold {phase} {new[0]}" in log, f"{phase}: held for another recording")
    require(sorted(kinds.values()) == sorted(new), f"{phase}: {kinds} for {new}")
    for kind, clip in kinds.items():
        names = {path.name for path in (clips / clip).iterdir()}
        require("journal.bin" in names and "shared.json" not in names, f"{phase}: {clip} holds {names}")
        require({n for n in names if n.startswith("manifest")} == ({wanted[kind]} if wanted[kind] else set()),
                f"{phase}: {clip} holds {names}")
        require(leased(clips / clip / "journal.bin"), f"{phase}: nobody holds {clip}")
    return kinds


def kill(engine, host, store, phase):
    clips, log, notes = store / "PawnWire/Clips", store / (phase + ".log"), store / f"witness-{phase}.txt"
    require(not log.exists() and not notes.exists(), f"{phase} has already run in {store}")
    project, exe = host / "WireTest.uproject", Path(engine).resolve() / "Engine/Binaries/Win64/UnrealEditor.exe"
    reporters = [Path(os.environ["LOCALAPPDATA"]) / "CrashReportClient", store / "CrashReportClient"]
    crashes = host / "Saved/Crashes"
    before, crashed = inventory(clips), set(crashes.iterdir()) if crashes.is_dir() else set()
    env = dict(os.environ, LOCALAPPDATA=str(store), UE_SKIP_UBT_SDK_SETUP="1")
    for key, sub in (("UE-LocalDataCachePath", "DerivedDataCache"), ("UE-ZenDataPath", "Zen/Data")):
        cache = Path(os.environ["LOCALAPPDATA"]) / "UnrealEngine/Common" / sub
        if cache.is_dir():
            env.setdefault(key, str(cache))
    since = time.time()
    child = subprocess.Popen(command(exe, project, phase, log), env=env, stdin=subprocess.DEVNULL,
                             creationflags=subprocess.CREATE_NO_WINDOW)
    check_child(child, exe)
    # Each phase ends by killing this process, which must not be reported. A failure here leaves it running.
    report_block.end_reporter(child.pid, starting=True)

    def look():
        said = log.read_text("utf-8-sig", errors="replace") if log.exists() else ""
        return said, witness(notes.read_text("utf-8") if notes.exists() else "")

    held = {"Unsaved": "ready", "Record": "held"}.get(phase)
    try:
        until = time.monotonic() + 150
        while True:
            said, seen = look()
            if held in seen["marks"] if held else f"PW_KILL hold {phase} " in said:
                break
            require(child.poll() is None, f"{phase}: the process ended early, see {log}")
            require(time.monotonic() < until, f"{phase}: not held within 150 s, see {log}")
            time.sleep(.05)
        report_block.require_blocked(said, log)
        if phase == "Unsaved":
            report_block.wait_blocked(child.pid)    # The other launchers' proof must agree with that line.
        beats = seen["beats"]
        time.sleep(1)
        said, seen = look()
        # Only the phase whose game thread is held stands still. In the others the writer is held, or nothing is.
        require((seen["beats"] == beats) == (phase == "DuringTail"), f"{phase}: ticks {beats} then {seen['beats']}")
        after = inventory_held(clips, before)
        new = sorted({name.split("/")[0] for name in after} - {name.split("/")[0] for name in before})
        kinds = left(phase, clips, new, seen, said)
        require(child.poll() is None and "PW_KILL nobody came" not in said, f"{phase}: too late")
    finally:
        if child.poll() is None:
            check_child(child, exe)
            child.kill()
            child.wait(timeout=15)
    after = inventory(clips)
    require({k: v for k, v in after.items() if k in before} == before, f"{phase}: an earlier recording changed")
    require(not any(leased(clips / clip / "journal.bin") for clip in new), f"{phase}: a lease outlived its process")
    require(not any(name.endswith("shared.json") and name not in before for name in after), f"{phase}: new grant")
    require(not sent(reporters, since), f"{phase}: the crash reporter speaks of an upload: {sent(reporters, since)}")
    require((set(crashes.iterdir()) if crashes.is_dir() else set()) == crashed, f"{phase}: new crash folder")
    return dict(kinds=kinds, expect=seen["expect"], files={k: v for k, v in after.items() if k not in before})


def inventory_held(clips, before):
    """Names only: a held file can still be growing."""
    return {**before, **{path.relative_to(clips).as_posix(): "" for path in clips.rglob("*") if path.is_file()}}


def tear(store, record):
    """The same finished save without the end of its journal, in a store of its own. It may then only be recovered."""
    clip = record["kinds"]["save"]
    target = store / "Torn/PawnWire/Clips" / clip
    shutil.copytree(store / "PawnWire/Clips" / clip, target)
    journal = target / "journal.bin"
    os.truncate(journal, journal.stat().st_size - 1)


def start(host):
    host = Path(host).absolute()
    require(host == host.resolve() and host.parent == Path.home() / "Documents/Codex/PW160", "wrong host")
    plugin = host / "Plugins/PawnWire"
    stamp = json.loads((plugin / "profile.json").read_text("utf-8-sig"))
    marker = plugin / "Source/PawnWireRecorder/Private/TestHost.marker"
    require(stamp.get("testHost") is True and stamp["profile"] == "Recorder"
            and marker.read_text("utf-8-sig").strip() == "Disposable test host", "needs a disposable Recorder build")
    return host


def run(engine, host, phases, store=None):
    host = start(host)
    require(phases and set(phases) <= set(PHASES), f"phases are {', '.join(PHASES)}")
    if store:
        store = Path(store).absolute()
        require(store == store.resolve() and store.parent == host and store.name.startswith("Interrupt-"), "wrong store")
    else:
        store = host / ("Interrupt-" + uuid.uuid4().hex)
        clips = store / "PawnWire/Clips"
        clips.mkdir(parents=True)
        shutil.copytree(ROOT / "tests/fixtures/Clips" / SEED, clips / SEED)
    for path in (store, store / "PawnWire/Clips"):
        require(path.is_dir() and not linked(path), f"unsafe path {path}")
    print("Store", store, flush=True)
    record = store / "trial.json"
    done = json.loads(record.read_text()) if record.exists() else {}
    for phase in phases:
        done[phase] = kill(engine, host, store, phase)
        if phase == "PauseBeforePublish":
            tear(store, done[phase])
        record.write_text(json.dumps(done, indent=2))
        print("PASS", phase, *(f"{kind}={clip}" for kind, clip in done[phase]["kinds"].items()), flush=True)


def span(kind, seen, retained, where):
    """The first and last block which the recording must hold, by the cuts before them. F9 starts inside a block: None."""
    if kind == "save":
        require(seen["saved"], f"{where}: no cut before the save was ready")
        return None, seen["saved"] - 1
    _, _, end, start = seen["expect"][kind]
    last = [n for n, cut in enumerate(seen["cuts"]) if abs(cut - end) <= 3e-6]
    require(last, f"{where}: no cut at the verified end {end}")
    if kind == "f9":
        return None, last[-1]
    start += retained
    before = [n for n, cut in enumerate(seen["cuts"]) if cut <= start + 3e-6]
    # History starts with a block. A recording starts just after the cut which makes room for it.
    require(before and (kind == "manual" or start - seen["cuts"][before[-1]] <= 3e-6), f"{where}: no cut at the start {start}")
    return before[-1] + 1, last[-1]


def compare(kind, rows, seen, gaps, where, blocks):
    """Every recovered row was witnessed for this recording, and every witnessed row of its blocks is there or counted."""
    other = 1 if kind == "manual" else 2    # ECaptureView: 0 both, 1 rolling, 2 manual.
    mine = {seq: track for seq, (view, track, _) in seen["rows"].items() if view != other}
    got = {row["seq"]: track for track, row in rows}
    require(got and len(got) == len(rows), f"{where}: {len(rows)} rows, {len(got)} IDs")
    strange = {seq: track for seq, track in got.items() if mine.get(seq) != track}
    require(not strange, f"{where}: rows nobody witnessed {dict(list(strange.items())[:5])}")
    start, end = blocks
    first = min(got)
    missing = [track for seq, track in mine.items() if seq not in got and track not in GROUPED and seen["rows"][seq][2] <= end
               and (seq > first if start is None else seen["rows"][seq][2] >= start)]
    unsaid = {track: missing.count(track) for track in missing if missing.count(track) > gaps.get(track, 0)}
    require(not unsaid, f"{where}: witnessed rows are missing {unsaid}")
    return {seq for seq in got if seen["rows"][seq][0]}


def verify(store, log, readers):
    """After the panel editor: what it chose, what lies on the disk now, and what both Readers make of it."""
    from cli.clips import load, read_block
    store = Path(store).resolve(strict=True)
    done = json.loads((store / "trial.json").read_text())
    require(set(done) == set(PHASES), f"phases run: {sorted(done)}")
    lines = [line.split("PW_KILLED ", 1)[1].split() for line in
             Path(log).read_text("utf-8-sig", errors="replace").splitlines() if "PW_KILLED " in line]
    found = {line[0]: set(line[2].split(",")) for line in lines if line[1] == "found"}
    chosen = {(line[0], line[2]): dict(word.split("=") for word in line[3:]) for line in lines if line[1] == "check"}
    want = {clip: (phase, kind) for phase, record in done.items() for kind, clip in record["kinds"].items()}
    torn = done["PauseBeforePublish"]["kinds"]["save"]
    require(found == {"Killed": set(want), "Torn": {torn}}, f"found {found}")
    clips = store / "PawnWire/Clips"
    require({p.name for p in clips.iterdir()} == {SEED, *want}, "a recording appeared or went")
    seed = ROOT / "tests/fixtures/Clips" / SEED
    require(inventory(clips / SEED) == inventory(seed), "the existing clip changed")

    def decode(folder):
        require({p.name for p in folder.iterdir()} == {"blocks.bin", "manifest.json"}, f"files of {folder}")
        meta = load(folder / "manifest.json")
        origin = round(meta.get("recovery", {}).get("retained_from_s", 0) * 1e6)
        return meta, [(block["track"], row) for block in meta["blocks"] for row in read_block(folder, block, origin)["rows"]]

    looked = 0
    for clip, (phase, kind) in want.items():
        where = f"{phase} {kind} {clip}"
        meta, rows = decode(clips / clip)
        seen = witness((store / f"witness-{phase}.txt").read_text("utf-8"))
        blocks = span(kind, seen, meta.get("recovery", {}).get("retained_from_s", 0), where)
        own = compare(kind, rows, seen, meta["gaps"], where, blocks)
        choice = chosen["Killed", clip]
        if kind == "save":
            require(meta["schema"] == 4 and choice["action"] == "finish", f"{where}: {choice}")
            # Byte for byte the manifest which the killed process had written.
            kept = done[phase]["files"][f"{clip}/{PHASES[phase]['save']}"]
            require(inventory(clips / clip)["manifest.json"] == kept, f"{where}: another manifest")
        else:
            through = done[phase]["expect"][kind][1]
            info = meta["recovery"]
            require(meta["schema"] == 5 and choice["action"] == "recover" and info["source"] == kind, f"{where}: {choice}")
            require(abs(int(choice["through"]) - through) <= 2, f"{where}: {choice} instead of {through}")
            end = round((info["retained_from_s"] + info["verified_through_s"]) * 1e6)
            require(abs(end - through) <= 2, f"{where}: ends at {end} instead of {through}")
            require(info["missing_end"] is True and info["termination"] == "unknown", where)
            require(kind != "f9" or info["press"] == "verified", f"{where}: press {info.get('press')}")
            require(phase != "Record" or own, f"{where}: no row of its own view")
        found = read(readers, store, clip, meta, where)
        looked += found if meta["schema"] == 5 else 0
        print("PASS", where, len(rows), "rows", flush=True)
    require(looked or not readers, "no recovered clip named a row to look up")
    meta, _ = decode(store / "Torn/PawnWire/Clips" / torn)
    require(meta["schema"] == 5 and chosen["Torn", torn]["action"] == "recover", "a torn final frame counted as a finished save")
    print("PASS torn final frame", flush=True)


def read(readers, store, clip, meta, where):
    """Denied before sharing, readable after it, without the left out track, and denied again.

    Returns how many rows named by `clip show` were looked up.
    """
    grant = store / "PawnWire/Clips" / clip / "shared.json"
    env = dict(os.environ, LOCALAPPDATA=str(store))

    def ask(reader, *words, good=True):
        done = subprocess.run([sys.executable, "-B", str(reader), "clip", *words, "--json"], env=env, timeout=60,
                              capture_output=True, encoding="utf-8", errors="replace")
        require((done.returncode == 0) == good, f"{where}: {reader} {words} {(done.stdout + done.stderr)[:300]}")
        return json.loads(done.stdout) if good else done.stdout + done.stderr

    replies, looked = [], 0
    for reader in readers:
        require("private" in ask(reader, "show", clip, good=False), f"{where}: readable before sharing")
        try:
            grant.write_text(json.dumps(dict(note="", revision="1", exclude="")))
            shown = ask(reader, "show", clip)
            require((shown.get("ended_early") == "interrupted") == (meta["schema"] == 5), f"{where}: {shown}")
            for row in shown.get("rows", [])[:2]:
                require(ask(reader, "inspect", clip, "--event", row["id"])["rows"], f"{where}: {row['id']}")
                looked += 1
            grant.write_text(json.dumps(dict(note="", revision="2", exclude="motion")))
            ask(reader, "read", clip, "--tracks", "motion", good=False)
        finally:
            grant.unlink(missing_ok=True)
        require("private" in ask(reader, "show", clip, good=False), f"{where}: readable after withdrawal")
        # Each Reader names its own command in follow-ups.
        replies.append({k: v for k, v in shown.items() if k not in ("follow_up", "next_command")})
    require(all(reply == replies[0] for reply in replies), f"{where}: the Readers differ")
    return looked


if __name__ == "__main__":
    if sys.argv[1] == "--verify":
        verify(sys.argv[2], sys.argv[3], sys.argv[4:])
    else:
        run(sys.argv[1], sys.argv[2], sys.argv[3].split(","), *sys.argv[4:])
