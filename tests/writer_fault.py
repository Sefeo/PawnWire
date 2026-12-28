# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Verify isolated native failure runs without granting their private clips."""
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

from cli.clips import Clip, execute, load
from cli.pw import parse


def verify(root, phase):
    sample = Path(__file__).parent / "fixtures/Clips/0123456789abcdef"
    version = load(Path("PawnWire/PawnWire.uplugin"))["VersionName"]
    for path in sample.iterdir():
        assert path.read_bytes() == (root / sample.name / path.name).read_bytes()
    modes = []
    tails = []
    for folder in root.iterdir():
        if folder.name == sample.name:
            continue
        info = load(folder / "manifest.json")
        assert info["plugin"] == version and info["id"] == folder.name
        assert {p.name for p in folder.iterdir()} == {"manifest.json", *(b["file"] for b in info["blocks"])}
        rows = [row for b in info["blocks"] for row in load(folder / b["file"], b["crc"])["rows"]]
        if phase == "pressure":
            assert info["mode"] == "Lite" and not info["drops"]
            assert any(r["seq"] == info["marker_seq"] and r["event"] == "save" for r in rows)
            assert not any(r.get("action") in ("Z", "V") for r in rows)
            modes.append("Lite")
            continue
        pressure = [row["data"]["ordinal"] for row in rows if row["event"] == "pressure"]
        if pressure:
            assert pressure == list(range(300))
            assert info["gaps"] == {"actors":20, "objects":1}
            assert info["drops"] == sum(info["gaps"].values())
            assert any(row["event"] == "bookmark" for row in rows)
            assert any(row["seq"] == info["marker_seq"] and row["event"] == "stop" for row in rows)
            modes.append("pressure")
            continue
        assert not info["drops"]
        modes.append(info["mode"])
        if info["tail_requested"] and info["tail_actual"] < 3:
            assert 0 < info["tail_actual"] < 2
            assert abs(info["duration"]-info["save"]-info["tail_actual"]) < .0001
            assert all(0 <= row["t"] <= info["duration"] for row in rows)
            assert any(r["seq"] == info["marker_seq"] and r["event"] == "save" for r in rows)
            tails.append((info["mode"],info["tail_actual"]))
        elif info["mode"] == "Lite":
            assert "secret-probe" not in str(rows) and "drive-probe" not in str(rows)
            assert "PawnWireProbe" not in str(rows)
            # One for the secret word and one for the drive path.
            assert sum(row.get("data", {}).get("message") == "[redacted]" for row in rows) == 2
            assert info["tail_actual"] == info["tail_requested"] == 3
            assert [row["key"] for row in rows if row.get("event") == "down" and "key" in row] == ["Q", "X"]
            assert any(row["seq"] == info["marker_seq"] and row["event"] == "save" for row in rows)
            # Exercise the production reader on a copy with a synthetic grant.
            with TemporaryDirectory(dir=root.parent) as temp:
                copy = shutil.copytree(folder, Path(temp) / folder.name)
                policy = copy / "shared.json"
                policy.write_text(json.dumps(dict(revision="test", note="", exclude="keys")))
                clip = Clip(copy.parent, copy.name)
                assert "mouse" not in clip.show()
                assert "keys" not in clip.show()["tracks"]
                for operation in ("read", "summarize"):
                    cursor = []
                    while True:
                        page = execute(parse(["clip", operation, copy.name, *cursor]), copy.parent)
                        assert all("key" not in row and row.get("track") != "keys" for row in page["rows"])
                        if not page.get("next"):
                            break
                        cursor = ["--cursor",page["next"]]
                policy.unlink()
                try:
                    Clip(copy.parent, copy.name)
                except ValueError as error:
                    assert "private" in str(error)
                else:
                    raise AssertionError("withdrawal did not close access")
        else:
            assert any(row["event"] == "bookmark" for row in rows)
    if phase == "pressure":
        assert len(modes) == 8, modes
        print("pressure and recovery PASS", root)
        return
    expected = ["Lite","Manual","pressure"] * (1 if phase=="block" else 2)
    if phase=="quota":
        expected += ["Lite","Lite","Full","Manual"]
        assert sorted(mode for mode,_ in tails) == ["Full","Lite","Lite"]
        a,b=sorted(t for mode,t in tails if mode=="Lite")
        assert .3 <= b-a < .75
        print("early tails",tails)
    assert sorted(modes)==sorted(expected),modes
    print(phase, "failure and recovery PASS", root)


if __name__ == "__main__":
    verify(Path(sys.argv[2]), sys.argv[1])
