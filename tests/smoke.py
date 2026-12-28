# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Independently verify a synthetic blocker in a private test clip after UE exits."""
import os
from pathlib import Path
import sys
from cli import clips

# The capture reports of the test host. An ordinary report is never written into a clip.
CAPTURED = {"test.phase", "test.pulse", "test.resources", "test.seat", "test.stress"}


def snapshots(folder, info, name):
    return [row["data"] for block in info["blocks"] if block["track"]=="adapters"
            for row in clips.load(folder / block["file"], block["crc"])["rows"]
            if row["event"]=="snapshot" and row["data"]["name"]==name]


def verify_ticks(key):
    """Check the test host's deterministic pulse against every retained tick."""
    folder = Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Clips" / key
    info = clips.load(folder / "manifest.json")
    assert not info["drops"]
    spans = {}
    for block in info["blocks"]:
        if block["track"] != "adapters":
            continue
        for row in clips.load(folder / block["file"], block["crc"])["rows"]:
            data = row["data"]
            if "through_tick" not in data:
                continue
            assert data["status"] == "ok" and not data.get("truncated")
            name = data["name"]
            assert name in CAPTURED, name
            start, last = row["tick"], data["through_tick"]
            first, previous, count = spans.get(name, (start, start-1, 0))
            assert start == previous+1 and start <= last, (name, previous, start, last)
            if name == "test.pulse":
                assert all(data["fields"]["pulse"] == (tick%20 in (0,5,6))
                           for tick in range(start,last+1))
            spans[name] = first, last, count+1
    first, last, count = spans["test.pulse"]
    assert last-first > 40 and count < (last-first)/2
    assert all((a,b)==(first,last) for a,b,_ in spans.values())
    print(info["mode"], "tick coverage PASS", spans)


def verify(key):
    base = Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Clips" / key
    assert not (base / "shared.json").exists()
    meta = clips.load(base / "manifest.json")
    assert 29.9 < meta["duration"] <= 30.01 and not meta["drops"]
    hits, observations = [], []
    for block in meta["blocks"]:
        payload = clips.load(base / block["file"], block["crc"])
        for row in payload["rows"]:
            assert 0 <= row["t"] <= meta["duration"]
            if row.get("data", {}).get("object") != "PWBlocker":
                continue
            if block["track"] == "contacts":
                hits.append(row)
            else:
                observations.append(row)
    assert len(hits) == 1 and hits[0]["count"] == 500, hits
    incident, saved = observations
    assert incident["data"]["related"] == hits[0]["seq"] and incident["data"]["bOpen"]
    assert saved["data"]["related"] == meta["marker_seq"] and not saved["data"]["bOpen"]
    assert saved["t"] > incident["t"] + 4
    print(meta["project"], "offline snapshot PASS", key, "duration", meta["duration"],
          "sample p95 us", meta["sample_p95_us"], "peak us", meta["sample_peak_us"])


if __name__ == "__main__":
    if sys.argv[1] == "--store":
        os.environ["LOCALAPPDATA"] = sys.argv[2]
        del sys.argv[1:3]
    if sys.argv[1] == "--ticks":
        assert len(sys.argv) >= 3
        for clip_id in sys.argv[2:]:
            verify_ticks(clip_id)
        sys.exit(0)
    if "--multiplayer" in sys.argv:
        assert sys.argv[1] != sys.argv[2]
        for key, mode in zip(sys.argv[1:3], ("Lite", "Manual")):
            folder = Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Clips" / key
            assert not (folder / "shared.json").exists()
            info = clips.load(folder / "manifest.json")
            assert info["mode"] == mode and not info["drops"]
            assert set(info["network"]) == {"@s", "@c1", "@c2"}
            assert info["counts"]["peers"] > 0
            for block in info["blocks"]:
                clips.load(folder / block["file"], block["crc"])
            samples = snapshots(folder, info, "test.seat")
            if mode=="Lite":
                assert not samples
            else:
                assert {s["peer"] for s in samples} == {"@c1","@c2"}, samples
                assert len({s["world"] for s in samples}) == 2
                assert all(s["status"]=="ok" and s["baseline"] for s in samples)
                for peer in ("@c1", "@c2"):
                    runs = [row for block in info["blocks"] if block["track"]=="adapters"
                            for row in clips.load(folder / block["file"], block["crc"])["rows"]
                            if row["data"].get("peer")==peer and row["data"].get("name")=="test.seat"]
                    assert runs[-1]["data"]["through_tick"] - runs[0]["tick"] > 20
                    assert all(a["data"]["through_tick"]+1 == b["tick"] for a,b in zip(runs,runs[1:]))
            print(mode, "multiplayer PASS", info["counts"]["peers"], "peer samples")
        sys.exit(0)
    verify(sys.argv[1])
    if len(sys.argv)>2:
        folder = Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Clips" / sys.argv[2]
        assert not (folder / "shared.json").exists()
        info = clips.load(folder / "manifest.json")
        assert info["mode"] == "Manual" and info["duration"] >= 1 and not info["drops"]
        samples = snapshots(folder, info, "test.resources")
        assert [s["fields"]["open"] for s in samples] == [False,True,False], samples
        assert [s["baseline"] for s in samples] == [True,False,False]
        print("Manual save, resource reversal and withdrawal PASS")
