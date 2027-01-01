# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Read the panel's private recovery fixtures with the staged Reader."""
import json
from pathlib import Path
import sys


def check(store):
    store = store.resolve(strict=True)
    assert store.name.startswith("PWPanelCheck-")
    sys.path.insert(0, str(store / "Reader" / "cli"))
    import pw as clips

    for state in ("verified", "unverified", "before_press", "post_play"):
        root = store / "Reopen" / state / "PawnWire" / "Clips"
        folder, = root.iterdir()
        assert folder.resolve().is_relative_to(store) and not clips.linked(folder)
        key = folder.name
        assert {f.name for f in folder.iterdir()} == {"manifest.json", "blocks.bin"}
        try:
            clips.Clip(root, key)
        except ValueError as ex:
            assert "private" in str(ex)
        else:
            raise AssertionError("unexpected grant")
        for hidden in (True, False):
            grant = folder / "shared.json"
            with grant.open("x") as f:
                json.dump(dict(note="", revision="1", exclude="markers" if hidden else ""), f)
            try:
                show = clips.Clip(root, key).show()
                if hidden:
                    assert show["save"] is None and "press" not in show["recovery"]
                    assert not {"marker_seq", "tail_requested", "tail_actual"} & show.keys()
                    assert json.dumps(state) not in json.dumps(show).replace('"integrity": "verified"', "")
                else:
                    assert show["recovery"]["press"] == state
                    assert (show["save"] is not None) == (state == "verified")
            finally:
                grant.unlink()
        print("Checked private F9 recovery", state)

    import argparse
    parser = argparse.ArgumentParser()
    clips.parser(parser.add_subparsers(dest="cmd", required=True))

    def history(case):
        root = store / "Reopen" / case / "PawnWire" / "Clips"
        folder, = root.iterdir()
        assert folder.resolve().is_relative_to(store) and not clips.linked(folder)
        assert {p.name for p in folder.iterdir()} == {"blocks.bin", "manifest.json"}
        meta = json.loads((folder / "manifest.json").read_bytes())
        grant = folder / "shared.json"
        with grant.open("x") as stream:
            json.dump(dict(note="", revision="1", exclude=""), stream)
        try:
            clip = clips.Clip(root, folder.name)
            if case != "twin":
                info = meta["recovery"]
                assert info["source"] == "history" and meta["save"] is None
                assert info["retained_from_s"] == (22 if case == "middle" else 6)
                assert bool(info["rejected"]) == (case in ("newest", "middle"))
                assert info.get("missing_start", False) == (case == "middle")
                for block in meta["blocks"]:
                    payload = clips.read_block(folder, block, clip.origin)
                    for row in payload["rows"]:
                        assert min(row["t"], row.get("from", row["t"])) >= info["retained_from_s"]
                        assert row["event"] != "manual_only"
                    clip.payload(block)
            rows, cursor, seen = [], [], set()
            while True:
                args = parser.parse_args(["clip", "read", folder.name, "--limit", "6", *cursor])
                args.json = True
                page = clips.execute(args, root)
                assert clips.fits(page)
                rows.extend(page["rows"])
                if "next" not in page:
                    break
                assert page["rows"] and page["next"] not in seen
                seen.add(page["next"])
                cursor = ["--cursor", page["next"]]
            print("History", case, meta["duration"], len(rows), "rows", len(seen)+1, "pages")
            return meta, rows, (folder / "blocks.bin").read_bytes()
        finally:
            grant.unlink()

    keysoff, = (store / "Reopen" / "keysoff" / "PawnWire" / "Clips").iterdir()
    profile = json.loads((keysoff / "manifest.json").read_bytes())
    assert profile["capture_policy"]["keys"] == profile["capture_policy"]["contacts"] == "off"
    assert profile["viewport_keys"] is False and profile["counts"] == {"markers": 1}
    assert [b["track"] for b in profile["blocks"]] == ["markers"]

    disk, rows, data = history("disk")
    twin, rolling, _ = history("twin")
    assert disk["duration"] == twin["duration"] == 30 and rows == rolling and rows
    assert disk["gaps"] == twin["gaps"] == {"actors": 2, "diagnostics": 1}
    assert disk["counts"] == twin["counts"] and disk["counts"]["markers"] == 150
    assert disk["action_name_conflicts"] == twin["action_name_conflicts"]
    assert disk["input_transitions"] == ["keys"]
    assert history("spare")[2] == data
    assert history("newest")[0]["duration"] == 28
    assert history("middle")[0]["duration"] == 14

    # The Reader takes every recovered clip which the trials left, whatever its times.
    found = 0
    for manifest in sorted(store.glob("Reopen/*/PawnWire/Clips/*/manifest.json")):
        folder = manifest.parent
        try:
            schema = json.loads(manifest.read_bytes()).get("schema")
        except ValueError:
            continue    # Planted by a trial which wants it refused.
        if schema != 5 or (folder / "journal.bin").exists():
            continue
        assert folder.resolve().is_relative_to(store) and not clips.linked(folder)
        grant = folder / "shared.json"
        with grant.open("x") as f:
            json.dump(dict(note="", revision="1", exclude=""), f)
        try:
            clip = clips.Clip(folder.parent, folder.name)
            show = clip.show()
            assert clips.fits(show) and show["missing_end"]
            if manifest.parts[-5] == "manualprefix":
                assert show["duration"] == show["recovery"]["verified_through_s"] == 2.2
                assert [(row["id"], row["s"]) for row in show["rows"]] == [("e1", .1), ("e2", 1.8)]
                found += 100
            found += 1
        finally:
            grant.unlink()
    assert found > 110
    print("Checked the Reader on", found - 100, "recovered clips")

    # The same log and the same presses. Only what the door recorded tells the two games apart.
    replies = {}
    for case in ("door_opens", "door_stays"):
        root = store / "Reopen" / case / "PawnWire" / "Clips"
        folder, = root.iterdir()
        assert folder.resolve().is_relative_to(store) and not clips.linked(folder)
        for hidden in ("", "adapters", "contacts", "diagnostics,keys,markers"):
            grant = folder / "shared.json"
            with grant.open("x") as f:
                json.dump(dict(note="", revision="1", exclude=hidden), f)
            try:
                clip = clips.Clip(root, folder.name)
                show = clip.show()
                assert clips.fits(show) and show["missing_end"] and "unconfirmed_changes" not in show
                rows = clip.last_evidence()["rows"]
                assert not {row["track"] for row in rows} & set(hidden.split(","))
                for row in rows:
                    assert clip.event(row["id"])["track"] == row["track"]
                replies[case, hidden] = rows
            finally:
                grant.unlink()
        changed = [row["changed"] for row in replies[case, ""] if "changed" in row]
        assert dict(value=[[0, 0, 0], [1, 0, 0]]) in changed
        assert (dict(locked=[True, False]) in changed) == (case == "door_opens")
        assert any(row.get("event") == "blueprint" for row in replies[case, ""])
        # Of five rows two are changes, one is the error and two are newer than the press.
        assert all(len(rows) <= 5 for rows in replies.values())
        assert any(row.get("key") == "E" for row in replies[case, "adapters"])
        assert not any(row["track"] == "objects" for row in replies[case, "contacts"] if "since" in row)
        print("Checked last evidence", case)
    assert replies["door_opens", "adapters"] == replies["door_stays", "adapters"]


if __name__ == "__main__":
    check(Path(sys.argv[1]))
