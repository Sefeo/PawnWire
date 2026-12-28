# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Compare strictly aligned two-client trials. Both views and both pawns must match."""
import csv
from collections import defaultdict
import json
import math
from pathlib import Path
import re
import sys

from cli.clips import load
from tests.rendered_cost import distribution


def check_trajectory(baseline, rows, mode):
    """Columns 6 through 23 are two pawn locations and two six-axis camera poses."""
    if len(rows) != len(baseline):
        raise ValueError("different frame counts")
    for column in (6,9,13,15,18,22):
        if len({r[column] for r in rows}) < 20:
            raise ValueError(f"stationary workload in {mode}")
    for frame, (expected, actual) in enumerate(zip(baseline,rows)):
        if expected[6:24] != actual[6:24]:
            raise ValueError(f"diverged {mode} pawn or camera trace at frame {frame}")


def span_summary(baseline, rows):
    """Only game-thread columns are additive. Background jobs can overlap frames."""
    if any(len(r) != 31 or r[30] not in (0, 1) or min(r[24:30]) < 0
           for group in (baseline, rows) for r in group):
        raise ValueError("invalid span or GC flag")
    totals = [sum(r[24:28]) for r in rows]
    deltas = [total - sum(off[24:28]) for total, off in zip(totals, baseline)]
    clean = [delta for delta, off, row in zip(deltas, baseline, rows) if not off[30] and not row[30]]
    spans = {label: distribution([r[i] for r in rows]) for i, label in
             enumerate(("world", "sampling", "reports", "save", "worker", "serialization"), 24)}
    spans["game_total"] = distribution(totals)
    spans["paired_game_delta"] = distribution(deltas)
    spans["paired_delta_without_gc"] = distribution(clean) if clean else None
    return dict(spans_ms=spans, gc_frames=sum(int(r[30]) for r in rows),
                non_gc_pairs=len(clean), worker_elapsed_ms=round(sum(r[28]+r[29] for r in rows), 5))


def evidence(folder, mode, minutes):
    clips = []
    for directory in (folder / "PawnWire/Clips").glob("*"):
        meta = load(directory / "manifest.json")
        if set(meta["network"]) != {"@s", "@c1", "@c2"} or meta["mode"] != ("Lite" if mode=="Lite" else "Full"):
            raise ValueError("unexpected topology or capture mode")
        views = defaultdict(list)
        ticks = defaultdict(list)
        for block in meta["blocks"]:
            for row in load(directory / block["file"], block["crc"])["rows"]:
                if block["track"] == "peers":
                    views[row["source"], row["action"]].append(row["t"])
                if block["track"] == "adapters" and row["event"] == "snapshot":
                    data = row["data"]
                    if data["name"] != "test.phase":
                        continue
                    if data["status"] != "ok" or data.get("truncated") or ("through_tick" in data) != (mode == "Dense"):
                        raise ValueError("wrong report cadence or missing value")
                    ticks[data["peer"]].append((row["tick"], data.get("through_tick",row["tick"])))
        expected = {(source, owner) for source in ("@s", "@c1", "@c2") for owner in ("@c1", "@c2")}
        if set(views) != expected or set(ticks) != (set() if mode == "Lite" else {"@c1", "@c2"}):
            raise ValueError("incomplete observations")
        if mode=="Dense" and any(b+1!=c for seat in ticks.values() for (_,b),(c,_) in zip(seat,seat[1:])):
            raise ValueError("gap in dense report")
        if meta["gaps"]:
            raise ValueError(f"reported gaps in {mode}")
        clips.append(dict(pre_s=meta["save"], drops=meta["drops"],
                          max_gap_s=max(max(b-a for a,b in zip([0]+times,times+[meta["save"]])) for times in views.values()),
                          reports=sum(b-a+1 for seat in ticks.values() for a,b in seat)))
    if len(clips) != (0 if mode=="Off" else minutes):
        raise ValueError(f"wrong clip count for {mode}")
    return clips


def compare(root, hz, minutes, repeat=None):
    report = {}
    runs = [(mode, root / mode) for mode in ("Off", "Lite", "Sparse", "Dense")]
    if repeat is not None:
        runs.append(("OffRepeat", repeat / "Off"))
    for label, folder in runs:
        mode = "Off" if label == "OffRepeat" else label
        log = (folder / "run.log").read_text(encoding="utf-8",errors="replace")
        match = re.search(r"PW_PEER_TRIAL frames=(\d+) peak=(\d+) queue=(\d+) calls=(\d+)", log)
        if not match or "Result={Success} Name={RecorderPeers}" not in log or "LLM enabled" not in log:
            raise ValueError("missing benchmark evidence")
        count, peak, queue, calls = map(int,match.groups())
        pause=re.search(r"PW_PEER_TRIAL .* suspended=(\d+)",log)
        suspended=int(pause[1]) if pause else None
        with (folder / "frames.csv").open() as file:
            rows = [list(map(float,r)) for r in list(csv.reader(file))[1:]]
        if (count != minutes*60*hz or count!=len(rows) or not peak or
                any(len(r) not in (24,31) or r[0]!=i or r[1]<=0 or not all(map(math.isfinite,r)) for i,r in enumerate(rows))):
            raise ValueError("invalid frames or memory counter")
        if label=="Off":
            baseline=rows
        check_trajectory(baseline,rows,label)
        if (mode in ("Off","Lite") and calls) or (mode in ("Sparse","Dense") and not calls):
            raise ValueError(f"unexpected {mode} report reads")
        if mode!="Off" and not queue:
            raise ValueError(f"no writer reservation in {mode}")
        clips=evidence(folder,mode,minutes)
        wall=[r[3] for r in rows]
        delta=[r[1]-a[1] for a,r in zip(baseline,rows)]
        # Include delayed completion notifications as well as the request frame.
        saves = range(45*hz, count, 60*hz) if mode != "Off" else ()
        report[label]=dict(frames=count, suspended_ticks=suspended, hz=round(1000*count/sum(wall),3),
                          game_ms=distribution([r[1] for r in rows]), wait_ms=distribution([r[2] for r in rows]),
                          wall_ms=distribution(wall), hitches=sum(t>2000/hz for t in wall),
                          delta_ms=distribution(delta), llm_peak_bytes=peak, below_64_MiB=peak<=64*1024**2,
                          queue_reservation_bytes=queue, calls=calls, clips=clips,
                          save_deltas_ms=[round(delta[i],5) for i in saves],
                          save_window_max_wall_ms=[round(max(wall[i:i+2*hz]),5) for i in saves])
        if all(len(r)==31 for r in rows):
            budget = re.search(r"PW_PEER_TRIAL .* budget=(\d+)", log)
            if not budget or not 20*1024**2 <= int(budget[1]) <= 64*1024**2:
                raise ValueError("missing or excessive capture budget")
            report[label].update(span_summary(baseline, rows), admission_peak_bytes=int(budget[1]))
        elif any(len(r)!=24 for group in (baseline, rows) for r in group):
            raise ValueError("mixed frame formats")
    return report


if __name__ == "__main__":
    root=Path(sys.argv[1])
    repeat = Path(sys.argv[4]) if len(sys.argv)>4 else None
    result=compare(root,int(sys.argv[2]),int(sys.argv[3]),repeat)
    (root/"results.json").write_text(json.dumps(result,indent=2))
    for name, arm in result.items():
        print(name, {k:v for k,v in arm.items() if k!="clips"})
