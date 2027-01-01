# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zlib

from cli import pw, clips


class Offline(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.key = "deadbeef12345678"
        self.folder = self.root / self.key
        self.folder.mkdir()
        self.policy = self.folder / "shared.json"
        self.policy.write_text('{"revision":"a","note":"bug","exclude":""}')
        self.meta = dict(schema=1, id=self.key, map="Gate", drops=0, duration=4, save=4,
                         counts={"contacts":200,"diagnostics":1}, events={"warning":1},
                         mode="Lite", blocks=[], marker_seq=205)
        for i in range(2):
            self.block("contacts", 2*i, [dict(t=2*i+j*.02, seq=100*i+j+1, event="hit")
                                        for j in range(100)])
        self.block("diagnostics", 2, [dict(t=3, seq=201, event="warning",
                    data={"message":"\n\"🙂"*1000})])
        self.block("objects", 2, [dict(t=3.92, seq=202, event="save",
                    data=dict(related=203, object="Gate", bOpen=False)),
                dict(t=4, seq=206, event="save", data=dict(related=205, object="Gate", bOpen=True))])
        (self.folder / "manifest.json").write_text(json.dumps(self.meta))

    def test_input_transitions_follow_exclusions(self):
        self.meta.update(viewport_keys=True, input_transitions=["keys"], counts={"keys":1}, blocks=[])
        self.block("keys", 0, [dict(t=1, seq=1, event="reset", source="focus")])
        (self.folder / "manifest.json").write_text(json.dumps(self.meta))
        def keys():
            return next(r for r in self.query("coverage")["rows"] if r["track"] == "keys")
        self.assertIn("focus", keys()["partial"])
        self.policy.write_text('{"revision":"b","note":"","exclude":"keys"}')
        self.assertEqual(keys(), {"track":"keys", "status":"excluded"})

    def test_fixture_respects_peer_exclusion(self):
        self.block("markers", 2, [dict(t=3, seq=207, event="fixture", data={"@s": "private-seat"})])
        (self.folder / "manifest.json").write_text(json.dumps(self.meta))
        self.assertIn("private-seat", str(self.query("read", "--tracks", "markers")))
        self.policy.write_text('{"revision":"b","note":"","exclude":"peers"}')
        result = str(self.query("read", "--tracks", "markers"))
        self.assertIn("fixture", result)
        self.assertNotIn("private-seat", result)

    def test_custom_coverage_contract(self):
        policy = {k: "off" for k in clips.TRACKS}
        policy.update(markers="on", diagnostics="on", environment="basic", peers="unavailable")
        self.meta.update(schema=3, mode="Custom", capture_detail="Custom", capture_policy=policy,
                         counts={"diagnostics": 1}, blocks=[], viewport_keys=False, motion_samples=0)
        self.block("diagnostics", 0, [dict(t=1, seq=1, event="warning")])
        manifest = self.folder / "manifest.json"
        manifest.write_text(json.dumps(self.meta))
        rows = {r["track"]: r for r in self.query("coverage")["rows"]}
        self.assertEqual(rows.keys(), clips.TRACKS)
        self.assertEqual(rows["contacts"], dict(track="contacts", status="disabled", reason="custom"))
        self.assertEqual(rows["environment"]["overlaps"], "disabled (custom)")
        self.assertEqual(rows["peers"]["status"], "unavailable")
        self.assertEqual(self.read("--tracks", "contacts")["status"], "unavailable")
        mixed = self.read("--tracks", "contacts,diagnostics")
        self.assertEqual(mixed["unavailable"], {"contacts": "disabled (custom)"})
        self.assertEqual(len(mixed["rows"]), 1)
        self.meta["action_name_conflicts"] = dict.fromkeys(("actions","peer_input"),dict(names=["IA_Shared"],more=False))
        manifest.write_text(json.dumps(self.meta))
        for op in ("show","coverage","read","summarize"):
            self.assertNotIn("action_name_conflicts", self.query(op))
        self.assertIn("contacts", self.query("show")["disabled"])
        self.policy.write_text('{"revision":"b","note":"","exclude":"contacts"}')
        self.assertNotIn("contacts", self.query("show")["disabled"])
        self.assertEqual(next(r for r in self.query("coverage")["rows"] if r["track"]=="contacts"),
                         {"track":"contacts", "status":"excluded"})
        policy["diagnostics"] = "off"
        manifest.write_text(json.dumps(self.meta))
        with self.assertRaisesRegex(ValueError, "contradicts"):
            self.query("show")
        del policy["contacts"]
        manifest.write_text(json.dumps(self.meta))
        with self.assertRaisesRegex(ValueError, "policy"):
            self.query("coverage")

    def test_custom_rejects_detail_contradictions(self):
        policy = dict.fromkeys(clips.TRACKS, "off")
        policy.update(markers="on", adapters="events", environment="basic", aim="edge")
        self.meta.update(schema=3, mode="Custom", capture_detail="Custom", capture_policy=policy,
                         viewport_keys=False, motion_samples=0, blocks=[], counts={})
        manifest = self.folder / "manifest.json"
        for track, extra in (("adapters", dict(event="probe")),
                             ("aim", dict(source="follow")),
                             ("environment", dict(data={"field": "overlaps"}))):
            self.meta["counts"][track] = 1
            self.block(track, 0, [dict({"t": 1, "seq": 1, "event": "sample"}, **extra)])
            manifest.write_text(json.dumps(self.meta))
            with self.subTest(track=track), self.assertRaisesRegex(ValueError, "invalid Custom payload"):
                self.read("--tracks", track)
        self.meta["highlights"] = [dict(track="markers", key="hidden", s=1)]
        manifest.write_text(json.dumps(self.meta))
        with self.assertRaisesRegex(ValueError, "contradicts"):
            self.query("show")

    def test_custom_mixed_omissions_preserve_pagination(self):
        policy = dict.fromkeys(clips.TRACKS, "off")
        policy.update(markers="on", diagnostics="on")
        self.meta.update(schema=3, mode="Manual", capture_detail="Custom", capture_policy=policy,
                         counts={"diagnostics":1}, blocks=[], viewport_keys=False, motion_samples=0)
        self.block("diagnostics", 0, [dict(t=1, seq=1, event="warning", data={"message":"s"*1450})])
        (self.folder / "manifest.json").write_text(json.dumps(self.meta))
        rows = self.pages(",".join(sorted(clips.TRACKS)))
        self.assertTrue(rows)
        self.assertEqual(json.loads("".join(row["fragment"] for row in rows))["seq"],1)
        self.assertEqual(self.read("--object","Door")["status"],"unavailable")
        self.meta.update(duration=-1)
        (self.folder / "manifest.json").write_text(json.dumps(self.meta))
        with self.assertRaisesRegex(ValueError, "timing"):
            self.query("coverage")

    def test_every_tick_ranges(self):
        rows = [dict(seq=i+1, t=i*.2, tick=start, event="snapshot", data=dict(
            name="test.pulse", world="w", peer="standalone", generation=1, status="ok",
            quality="exploratory", through_tick=end, fields={"pulse":value}))
            for i,(start,end,value) in enumerate([(403,410,False),(411,411,True),(412,420,False),(422,422,True)])]
        self.meta.update(counts={"adapters":4}, blocks=[], mode="Full")
        self.block("adapters",0,rows)
        (self.folder / "manifest.json").write_text(json.dumps(self.meta))
        result = self.query("summarize","--tracks","adapters")["rows"]
        self.assertEqual(result[1]["through_tick"],411)
        self.assertEqual(result[1]["before"],{"pulse":False})
        self.assertEqual(result[2]["before"],{"pulse":True})
        self.assertTrue(result[3]["discontinuity"])
        self.assertNotIn("before",result[3])
        coverage, = self.query("coverage","--sources")["rows"]
        self.assertEqual((coverage["observed_ticks"],coverage["ranges"]),(19,2))

    def test_snapshot_without_fields_breaks_comparison(self):
        rows = [dict(seq=i, t=i*.2, event="snapshot", data=dict(
            name="demo.resources", world="w", peer="@c1", generation=1, status="ok",
            quality="exploratory", fields={"count":i})) for i in range(1,4)]
        del rows[1]["data"]["fields"]
        self.meta.update(counts={"adapters":3}, blocks=[], mode="Full")
        self.block("adapters",0,rows)
        (self.folder / "manifest.json").write_text(json.dumps(self.meta))
        points = self.query("summarize","--tracks","adapters")["rows"]
        self.assertEqual(len(points),3)
        self.assertNotIn("fields",points[1])
        self.assertNotIn("before",points[2])

    def test_action_conflict_visibility(self):
        notice = dict(names=["IA_Shared"],more=False)
        conflicts = dict(actions=notice,peer_input=notice)
        for command in ("show","coverage","read","summarize"):
            self.assertNotIn("action_name_conflicts",self.query(command))
        self.meta.update(action_name_conflicts=conflicts)
        (self.folder / "manifest.json").write_text(json.dumps(self.meta))
        for command in ("show","coverage","read","summarize"):
            result = self.query(command)
            self.assertEqual(result["action_name_conflicts"],conflicts)
            self.assertEqual(result["drops"],0)
        row = next(r for r in self.query("coverage")["rows"] if r["track"]=="actions")
        self.assertEqual(row["action_name_conflicts"],notice)
        for op in ("read","summarize"):
            self.assertEqual(self.query(op,"--tracks","peer_input")["action_name_conflicts"],dict(peer_input=notice))
            self.assertNotIn("action_name_conflicts",self.query(op,"--tracks","markers"))
        self.policy.write_text('{"revision":"b","note":"","exclude":"actions"}')
        self.assertEqual(self.query("show")["action_name_conflicts"],dict(peer_input=notice))
        self.policy.write_text('{"revision":"c","note":"","exclude":"actions,peer_input"}')
        for command in ("show","coverage","read","summarize"):
            self.assertNotIn("action_name_conflicts",self.query(command))

    def test_long_action_conflicts_stay_bounded(self):
        notice = dict(names=[str(i)+"\u9580"*63 for i in range(8)],more=False)
        self.meta.update(action_name_conflicts=dict(actions=notice,peer_input=notice))
        (self.folder / "manifest.json").write_text(json.dumps(self.meta))
        for command in ("show","coverage","read","summarize"):
            result = self.query(command)
            self.assertTrue(result["action_name_conflicts"]["actions"]["more"])
            if command=="read":
                self.assertTrue(result["rows"])

    def test_shared_snapshots(self):
        def sample(i, value, peer="@c1", generation=1, status="ok", truncated=False):
            return dict(seq=i, t=i*.2, event="snapshot", data=dict(
                name="demo.resources", world="w", peer=peer, generation=generation,
                status=status, truncated=truncated, quality="exploratory",
                fields={"new_kind":[value]} if status=="ok" else {}))
        rows = [sample(1,0), sample(2,9,"@c2"), sample(3,65), sample(4,0),
                sample(5,1,generation=2), sample(6,2,truncated=True),
                sample(7,3), sample(8,0,status="ambiguous"), sample(9,4)]
        self.meta.update(counts={"adapters":len(rows)}, blocks=[], mode="Full")
        self.block("adapters",0,rows)
        (self.folder / "manifest.json").write_text(json.dumps(self.meta))
        summary = self.query("summarize","--tracks","adapters","--limit","4")["rows"]
        self.assertEqual(summary[2]["before"], {"new_kind":[0]})
        self.assertEqual(summary[3]["before"], {"new_kind":[65]})
        trimmed = self.query("summarize","--tracks","adapters","--from",".8")["rows"]
        self.assertEqual(len(trimmed),6)
        self.assertFalse(any("before" in point for point in trimmed))
        sources = self.query("coverage","--sources")["rows"]
        self.assertEqual([(s["snapshots"],s["unavailable"],s["truncated"]) for s in sources],
                         [(8,1,1),(1,0,0)])
        self.policy.write_text('{"revision":"b","note":"","exclude":"adapters"}')
        with self.assertRaisesRegex(ValueError,"unavailable"):
            self.query("coverage","--sources")
        self.assertFalse(self.query("summarize")["rows"])

    def test_multiplayer_handoff(self):
        args = pw.parse(["clip", "show", self.key, "--multiplayer"])
        with self.assertRaisesRegex(ValueError, "no multiplayer metadata"):
            clips.execute(args, self.root)
        self.meta["counts"].update(peers=12, keys=3, adapters=2)
        self.meta["network"] = {"@s": dict(transport="local", seat="@c1", WorldId="world1"),
                                "@c2": dict(seat="@c2", WorldId="world2", NetPktLag=60)}
        (self.folder / "manifest.json").write_text(json.dumps(self.meta))
        report = clips.execute(args, self.root)
        self.assertEqual(report["server"], "listen")
        self.assertEqual(report["network"]["@s"]["seat"], "@c1")
        self.assertEqual(report["network"]["@c2"]["NetPktLag"], 60)
        self.assertTrue(clips.fits(report))
        self.policy.write_text('{"revision":"b","note":"","exclude":"peers,keys"}')
        report = clips.execute(args, self.root)
        self.assertNotIn("network", report)
        self.assertNotIn("server", report)
        self.assertEqual(report["next_command"], f"./pw.cmd clip read {self.key} --tracks adapters")
        self.assertTrue(clips.Clip(self.root, self.key).show()["multiplayer"])

    def test_manual_detail_preserves_legacy_coverage(self):
        self.meta.update(mode="Manual", viewport_keys=False, presentation="nearby_world_and_tracked")
        self.meta["counts"]["visuals"] = 1
        for expected in ("disabled", "observed"):
            (self.folder / "manifest.json").write_text(json.dumps(self.meta))
            clip = clips.Clip(self.root, self.key)
            status = {r["track"]: r["status"] for r in clip.coverage()["rows"]}
            self.assertEqual(status["visuals"], expected)
            self.assertEqual(status["keys"], "disabled")
            self.meta["capture_detail"] = "Full"

    def test_motion_is_opt_in_paged_and_obeys_sharing(self):
        def query(*args):
            return clips.execute(pw.parse(["clip", "motion", self.key, *args]), self.root)
        self.assertEqual(query()["status"], "no_rows")
        data = dict(object="Owner", component="MovingChild", point="bounds", cm=600, peak_cm_s=4000,
                    actor_peak_cm_s=0, near_cm=160, from_sim=12, to_sim=12.15, end="rest")
        self.block("actors", 2, [dict(t=2.2, seq=i+400, event="travel", source="derived",
                                     data=data, **{"from": 1.95}) for i in range(20)])
        self.meta["blocks"][-1]["travel_from"] = 1.95
        (self.folder / "manifest.json").write_text(json.dumps(self.meta))
        args = ["--component", "MovingChild", "--to", "1.98"]
        first = query(*args)
        self.assertTrue(clips.fits(first))
        self.assertEqual(first["rows"][0]["ms"], 150)
        self.assertTrue(first["rows"][0]["partial"])
        second = query(*args, "--cursor", first["next"])
        self.assertEqual(second["rows"][0]["seq"], first["rows"][-1]["seq"]+1)
        self.assertEqual(query("--min-speed", "5000")["rows"], [])
        self.assertEqual(query("--object", "Missing")["rows"], [])
        self.assertEqual(clips.execute(pw.parse(["clip", "summarize", self.key, "--tracks", "actors"]), self.root)["rows"], [])
        self.policy.write_text('{"revision":"b","note":"","exclude":"actors"}')
        with self.assertRaises(ValueError):
            query()

    def test_impact_uses_callback_ids_and_simulation_clock(self):
        for i, (track, event, source, sim) in enumerate([
                ("keys", "down", "viewport", 1), ("anim", "montage_start", "callback", 1.01),
                ("contacts", "block", "actor_hit", 1.1), ("fx", "activated", "callback", 1.117),
                ("fx", "activated", "callback", 1.283), ("fx", "bound", "first_observed", 1.12)]):
            self.block(track, 0, [dict(seq=i+301, event=event, source=source, sim=sim, t=1 + i*.001)])
        manifest = self.folder / "manifest.json"
        manifest.write_text(json.dumps(self.meta))
        def measure(fx):
            args = pw.parse(["clip", "impact", self.key, "e301", "e302", "e303", fx])
            return clips.execute(args, self.root)
        self.assertEqual(measure("e304")["timing"], "within")
        self.assertEqual(measure("e305")["timing"], "outside")
        self.assertEqual(measure("e305")["elapsed_ms"], 183)
        with self.assertRaises(ValueError):
            measure("e306")
        manifest.write_text(json.dumps(dict(self.meta, drops=1)))
        self.assertEqual(measure("e304")["timing"], "unknown")
        self.policy.write_text('{"exclude":"fx"}')
        with self.assertRaises(ValueError):
            measure("e304")

    def test_saved_times_and_pagination(self):
        legacy = clips.Clip(self.root, self.key)
        self.assertAlmostEqual(legacy.saved.timestamp(), (self.folder / "manifest.json").stat().st_mtime, places=5)
        self.policy.unlink()
        for i in range(16):
            key = f"{i:016x}"
            folder = self.root / key
            folder.mkdir()
            (folder / "shared.json").write_text('{"note":"","exclude":""}')
            (folder / "manifest.json").write_text(json.dumps(dict(
                self.meta, id=key, saved_utc=f"2026-01-01T00:00:{i:02d}.000Z")))
        first = clips.execute(pw.parse(["clip", "list"]), self.root)
        second = clips.execute(pw.parse(["clip", "list", "--cursor", first["next"]]), self.root)
        rows = first["rows"] + second["rows"]
        self.assertEqual([r["id"] for r in rows], [f"{i:016x}" for i in reversed(range(16))])
        self.assertEqual(rows[0]["saved"], clips.Clip(self.root, rows[0]["id"]).show()["saved"])
        self.assertTrue(clips.fits(first))

    def test_a_report_that_is_not_approved_fails_the_every_tick_check(self):
        from tests import smoke
        def rows(name, pulse):
            return [dict(t=0, seq=1, track="adapters", event="snapshot", tick=tick, data=dict(
                name=name, status="ok", through_tick=last, fields=dict(pulse=pulse(tick))))
                for tick, last in ((0, 0), (1, 4), (5, 6), (7, 19), (20, 20), (21, 24), (25, 26), (27, 39), (40, 40), (41, 44), (45, 46))]
        good = rows("test.pulse", lambda tick: tick % 20 in (0, 5, 6))
        folder = self.root / "PawnWire/Clips" / self.key
        for extra, fails in ((), False), (rows("test.unapproved", lambda tick: False), True):
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / "00000.json"
            path.write_text(json.dumps(dict(rows=[*good, *extra])))
            info = dict(drops=0, mode="Full", blocks=[dict(file=path.name, track="adapters", crc=f"{zlib.crc32(path.read_bytes()):08x}")])
            (folder / "manifest.json").write_text(json.dumps(info))
            with patch.dict(os.environ, LOCALAPPDATA=str(self.root)), redirect_stdout(io.StringIO()):
                if fails:
                    with self.assertRaisesRegex(AssertionError, "test.unapproved"):
                        smoke.verify_ticks(self.key)
                else:
                    smoke.verify_ticks(self.key)

    def block(self, track, start, rows, **metadata):
        path = self.folder / f"{len(self.meta['blocks']):05d}.json"
        raw = json.dumps({"rows": rows, **metadata}).encode()
        path.write_bytes(raw)
        self.meta["blocks"].append(dict(file=path.name, crc=f"{zlib.crc32(raw):08x}", track=track,
            to=start+2, n=len(rows), first=rows[0]["seq"], last=rows[-1]["seq"], **{"from":start}))

    def packed(self, payload, track, start, rows=1, key=None, seq=1):
        """One format 4 record, put together byte by byte, so that writer and Reader cannot share a mistake.
        The zlib stream holds one uncompressed deflate block."""
        stream = (b"\x78\x01\x01" + len(payload).to_bytes(2, "little") + (len(payload) ^ 0xffff).to_bytes(2, "little")
                  + payload + zlib.adler32(payload).to_bytes(4, "big"))
        first, last = start * 1000000, (start + 2) * 1000000
        head = (b"PWB1" + len(stream).to_bytes(4, "little") + len(payload).to_bytes(4, "little")
                + zlib.crc32(stream).to_bytes(4, "little") + track.encode() + bytes(16 - len(track))
                + first.to_bytes(8, "little") + last.to_bytes(8, "little") + rows.to_bytes(4, "little"))
        folder = self.root / (key or self.key)
        data = folder / "blocks.bin"
        offset = data.stat().st_size if data.exists() else 0
        with data.open("ab") as output:
            output.write(head + stream)
        return dict(offset=offset, stored=len(stream), size=len(payload), crc=f"{zlib.crc32(stream):08x}",
                    track=track, to=start + 2, n=rows, first=seq, last=seq, **{"from": start})

    def format4(self, key, blocks, **extra):
        folder = self.root / key
        folder.mkdir(exist_ok=True)
        (folder / "shared.json").write_text('{"revision":"a","note":"","exclude":""}')
        length = (folder / "blocks.bin").stat().st_size if (folder / "blocks.bin").exists() else 0
        meta = dict(self.meta, schema=4, id=key, blocks=blocks, data_bytes=length,
                    counts={"diagnostics": 1, "keys": 1}, **extra)
        (folder / "manifest.json").write_text(json.dumps(meta))
        return meta

    def two_records(self, key):
        folder = self.root / key
        folder.mkdir(exist_ok=True)
        return [self.packed(b'{"rows":[{"t":1,"seq":1,"event":"warning","source":"process_log"}]}',
                            "diagnostics", 0, key=key),
                self.packed(b'{"rows":[{"t":3,"seq":2,"event":"down","source":"viewport","key":"E"}]}',
                            "keys", 2, key=key, seq=2)]

    def test_format4_written_by_hand(self):
        key = "4444444444444444"
        self.format4(key, self.two_records(key), viewport_keys=True)
        def run(*args):
            return clips.execute(pw.parse(["clip", *args]), self.root)
        rows = run("read", key, "--tracks", "diagnostics,keys")["rows"]
        self.assertEqual([(r["track"], r["t"], r["event"]) for r in rows],
                         [("diagnostics", 1, "warning"), ("keys", 3, "down")])
        self.assertEqual(run("show", key)["drops"], 0)
        # Without its file name a block is still found by its number.
        self.assertEqual(clips.Clip(self.root, key).event("e2")["key"], "E")

    def test_format4_refuses_what_does_not_add_up(self):
        healthy, key = "4444444444444444", "5555555555555555"
        self.format4(healthy, self.two_records(healthy))
        data = self.root / key / "blocks.bin"

        def refused(change, said, **extra):
            data.unlink(missing_ok=True)
            blocks = self.two_records(key)
            meta = self.format4(key, blocks, **extra)
            change(meta, meta["blocks"][0])
            (self.root / key / "manifest.json").write_text(json.dumps(meta))
            with self.assertRaisesRegex(ValueError, said):
                clips.execute(pw.parse(["clip", "read", key, "--tracks", "diagnostics,keys,markers"]), self.root)
            self.assertEqual(len(clips.execute(pw.parse(["clip", "read", healthy, "--tracks", "diagnostics,keys"]),
                                               self.root)["rows"]), 2)

        def flip(meta, block, at=60):
            raw = bytearray(data.read_bytes())
            raw[at] ^= 1
            data.write_bytes(bytes(raw))

        refused(flip, "damaged clip block")
        refused(lambda m, b: flip(m, b, 0), "damaged clip block")                    # The marker.
        refused(lambda m, b: flip(m, b, 36), "damaged clip block")                   # The header's time.
        refused(lambda m, b: b.update(size=b["size"] + 1), "damaged clip block")
        refused(lambda m, b: b.update(track="markers"), "damaged clip block")
        refused(lambda m, b: b.update(size=9 * 1024**2), "invalid clip block index")  # A size bomb.
        refused(lambda m, b: b.update(offset=1), "invalid clip block index")
        refused(lambda m, b: m["blocks"][1].update(offset=0), "invalid clip block index")    # Overlapping.
        refused(lambda m, b: b.update(stored=True), "invalid clip block index")
        refused(lambda m, b: b.update(file="00000.json"), "invalid clip block index")
        refused(lambda m, b: m.update(data_bytes=m["data_bytes"] + 1), "invalid clip block index")
        refused(lambda m, b: data.write_bytes(data.read_bytes()[:-1]), "does not have the length")
        refused(lambda m, b: data.write_bytes(data.read_bytes() + b"x"), "does not have the length")
        refused(lambda m, b: data.unlink(), "does not have the length")

        # A stream which unpacks to more than it states stops there.
        data.unlink(missing_ok=True)
        payload = b'{"rows":[' + b" " * 30000 + b"]}"
        block = self.packed(payload, "keys", 0, rows=0, key=key)
        raw = bytearray(data.read_bytes())
        raw[8:12] = (10).to_bytes(4, "little")
        data.write_bytes(bytes(raw))
        block["size"] = 10
        self.format4(key, [block])
        with self.assertRaisesRegex(ValueError, "damaged clip block"):
            clips.execute(pw.parse(["clip", "read", key, "--tracks", "keys"]), self.root)

    def test_format4_withdrawn_between_pages(self):
        key = "6666666666666666"
        (self.root / key).mkdir()
        rows = [dict(t=1, seq=i, event="warning", source="process_log") for i in range(1, 21)]
        block = dict(self.packed(json.dumps({"rows": rows}).encode(), "diagnostics", 0, rows=20, key=key), last=20)
        self.format4(key, [block])
        def read(*args):
            return clips.execute(pw.parse(["clip", "read", key, "--tracks", "diagnostics", *args]), self.root)
        cursor = read()["next"]
        self.assertEqual(len(read("--cursor", cursor)["rows"]), 5)
        (self.root / key / "shared.json").unlink()
        with self.assertRaisesRegex(ValueError, "private"):
            read("--cursor", cursor)

    def test_format4_never_reads_an_excluded_block(self):
        key = "4444444444444444"
        self.format4(key, self.two_records(key), viewport_keys=True)
        folder = self.root / key
        raw = bytearray((folder / "blocks.bin").read_bytes())
        raw[-3] ^= 1    # Damage the keys block, which the grant leaves out.
        (folder / "blocks.bin").write_bytes(bytes(raw))
        (folder / "shared.json").write_text('{"revision":"b","note":"","exclude":"keys"}')
        def read(*args):
            return clips.execute(pw.parse(["clip", "read", key, *args]), self.root)
        self.assertEqual([r["event"] for r in read("--tracks", "diagnostics")["rows"]], ["warning"])
        with self.assertRaisesRegex(ValueError, "unavailable"):
            read("--tracks", "keys")
        (folder / "shared.json").write_text('{"revision":"c","note":"","exclude":""}')
        with self.assertRaisesRegex(ValueError, "damaged clip block"):
            read("--tracks", "keys")

    def test_a_recording_which_stopped_early_says_why(self):
        self.meta.update(gaps={"contacts": 3}, drops=3, ended_early="store_full",
                         loss_windows={"contacts": dict(reason="recording_limit", first=3, last=4)})
        (self.folder / "manifest.json").write_text(json.dumps(self.meta))
        self.assertEqual(self.query("show")["ended_early"], "store_full")
        coverage = self.query("coverage")
        self.assertEqual(coverage["ended_early"], "store_full")
        self.assertEqual(next(r for r in coverage["rows"] if r["track"] == "contacts")["loss_reason"], "recording_limit")
        for unknown in (None, "private text"):
            self.meta["ended_early"] = unknown
            (self.folder / "manifest.json").write_text(json.dumps(self.meta))
            self.assertNotIn("ended_early", self.query("show"))
            self.assertNotIn("ended_early", self.query("coverage"))

    def test_a_row_without_its_position_reads(self):
        self.meta.update(blocks=[], counts={"motion": 3})
        self.block("motion", 0, [dict(t=.05, seq=1, event="sample", pos=[0]*3, velocity=[0]*3),
                                 dict(t=.1, seq=2, event="sample", velocity=[0]*3, invalid=["pos"]),
                                 dict(t=.15, seq=3, event="sample", pos=[5000, 0, 0], invalid=["velocity"])])
        (self.folder / "manifest.json").write_text(json.dumps(self.meta))
        self.assertEqual(len(self.read("--tracks", "motion")["rows"]), 3)
        # Neither neighbour of the bad rows says how far the body moved, so no hint comes from them.
        self.assertNotIn("teleport", str(self.query("summarize", "--tracks", "motion")))

    def read(self, *args):
        return clips.execute(pw.parse(["clip", "read", self.key, *args]), self.root)

    def pages(self, track):
        result = []
        cursor = []
        for _ in range(200):
            page = self.read("--tracks", track, *cursor)
            self.assertTrue(clips.fits(page))
            self.assertTrue(0 < len(page["rows"]) <= 15)
            result.extend(page["rows"])
            if not page.get("next"):
                return result
            cursor = ["--cursor", page["next"]]
        self.fail("cursor did not advance")

    def query(self, op, *args):
        result = clips.execute(pw.parse(["clip",op,self.key,*args]), self.root)
        self.assertTrue(clips.fits(result))
        return result

    def test_possession_boundaries_and_missing_velocity(self):
        self.meta.update(schema=2, viewport_keys=False, motion_samples=4, counts={"motion":4, "actions":1}, blocks=[])
        def sample(i, x, **extra):
            return dict(t=i/20, sim=i/20, seq=i, event="sample", pos=[x,0,0], **extra)
        self.block("motion", 0, [sample(1,0,grounded=True,velocity=[0]*3)],
                   possession=1, body_kind="character")
        self.block("motion", .1, [sample(2,1000,velocity=[0]*3), sample(3,2000,velocity=[0]*3),
                   sample(4,3000,velocity_unavailable="missing_or_invalid_source")],
                   possession=2, body_kind="pawn")
        self.block("actions", .1, [dict(t=.2, seq=5, event="reset")],
                   possession=2, body_kind="pawn", held={"IA_Move":[0,1,0]})
        (self.folder / "manifest.json").write_text(json.dumps(self.meta))
        rows = self.read("--tracks", "motion,actions")["rows"]
        self.assertEqual([r["possession"] for r in rows if r["event"]=="sample"], [1,2,2,2])
        self.assertEqual(next(r for r in rows if r["event"]=="baseline")["body_kind"], "pawn")
        self.assertNotIn("grounded", next(r for r in rows if r.get("seq")==2))
        events = self.query("summarize","--tracks","motion,actions")["rows"]
        self.assertEqual([r["id"] for r in events if r["event"]=="teleport_candidate"], ["e3"])
        coverage = self.query("coverage")["rows"]
        self.assertEqual(next(r for r in coverage if r["track"]=="motion")["scope"], "possessed_pawn_camera")

    def test_motion_hints_restart_after_known_loss(self):
        self.meta.update(schema=2, viewport_keys=False, motion_samples=13, counts={"motion":13, "actions":1},
                         blocks=[])
        self.block("actions", 0, [dict(t=0, seq=1, event="value", action="IA_Move", value=[0,1,0])],
                   possession=1, body_kind="character")
        self.block("motion", 0, [dict(t=i/10, seq=i+2, event="sample", grounded=True, velocity=[0]*3,
                                      pos=[1000*min(i, 2),0,0]) for i in range(13)],
                   possession=1, body_kind="character")

        def hints():
            (self.folder / "manifest.json").write_text(json.dumps(self.meta))
            return [r["id"] for r in self.query("summarize")["rows"] if r["event"].endswith("_candidate")]

        for schema in (1, 2):
            self.meta.update(schema=schema, drops=1, gaps={"motion":1})
            self.meta.pop("loss_windows", None)
            self.assertEqual(hints(), [])
            self.meta["loss_windows"] = {"motion":dict(first=.04, last=.06, reason="frame_limit")}
            self.assertEqual(hints(), ["e4", "e12"])
            self.meta["loss_windows"]["motion"].update(first=.45, last=.55)
            self.assertEqual(hints(), ["e3", "e4"])
            self.meta["loss_windows"]["motion"].update(first=.6, last=.5)
            self.assertEqual(hints(), [])
            self.meta.update(drops=0, gaps={})
            self.assertEqual(hints(), ["e3", "e4", "e12"])

        # The same rule on format 4.
        blocks = [dict(self.packed((self.folder / entry["file"]).read_bytes(), entry["track"], 0, rows=entry["n"]),
                       first=entry["first"], last=entry["last"]) for entry in self.meta["blocks"]]
        self.meta.update(pawns=True, drops=1, gaps={"motion":1},
                         loss_windows={"motion":dict(first=.04, last=.06, reason="frame_limit")})
        meta = self.format4(self.key, blocks)
        meta["counts"] = self.meta["counts"]
        (self.folder / "manifest.json").write_text(json.dumps(meta))
        self.assertEqual([r["id"] for r in self.query("summarize")["rows"] if r["event"].endswith("_candidate")],
                         ["e4", "e12"])

        self.meta.update(schema=1,duration=20,save=20,drops=2,gaps={"motion":2},blocks=[],counts={"motion":6})
        for i,center in enumerate((1,10,19)):
            self.block("motion", center-1, [dict(t=center-.05+j*.1, seq=2*i+j+1, event="sample",
                        grounded=True, velocity=[0]*3, pos=[2000*j,0,0]) for j in range(2)])
        window = dict(first=1,last=19,reason="frame_limit")
        self.meta["loss_windows"] = {"motion":window}
        self.assertEqual(hints(),[])
        window["ranges"] = [[1,1],[19,19]]
        self.assertEqual(hints(),["e4"])
        for invalid in ([],[[1,1]],[[1,2],[1,19]],[[1,1],[20,19]],[[True,1],[19,19]]):
            window["ranges"] = invalid
            self.assertEqual(hints(),[])

    def test_unpossessed_boundary_is_not_motion(self):
        self.meta.update(schema=2, viewport_keys=False, motion_samples=0, counts={"motion":1}, blocks=[])
        self.block("motion", 0, [dict(t=.05, seq=1, event="unpossessed")], possession=2, body_kind="none")
        (self.folder / "manifest.json").write_text(json.dumps(self.meta))
        row = next(r for r in self.query("coverage")["rows"] if r["track"]=="motion")
        self.assertEqual((row["status"], row["count"], row["reason"]), ("unobserved", 0, "no_pawn_sampled"))

    def test_missing_action_identity_and_hidden_pad_baseline(self):
        self.meta.update(schema=2, viewport_keys=True, motion_samples=0, counts={"actions":1,"keys":1}, blocks=[])
        self.block("actions", 0, [dict(t=.1, seq=1, event="reset")], held={"IA_Move":[0,1,0]})
        self.block("keys", 0, [dict(t=.2, seq=2, event="axis", key="Gamepad_RightX", value=0)],
                   possession=1, body_kind="pawn", axes={"Gamepad_RightX":.5})
        (self.folder / "manifest.json").write_text(json.dumps(self.meta))
        with self.assertRaisesRegex(ValueError, "missing clip possession"):
            self.read("--tracks", "actions")
        rows = self.read("--tracks", "keys")["rows"]
        self.assertEqual(rows[0]["axes"], {"Gamepad_RightX":.5})
        self.policy.write_text('{"revision":"b","note":"","exclude":"keys"}')
        with self.assertRaisesRegex(ValueError, "track unavailable"):
            self.read("--tracks", "keys")

    def test_key_exclusion_and_baseline(self):
        self.meta["blocks"] = []
        self.meta.update(viewport_keys=True,counts={"keys":2})
        self.block("keys",0,[dict(t=.1,seq=1,event="down",key="F",source="viewport"),
                             dict(t=.3,seq=2,event="up",key="F",source="viewport")])
        path = self.folder / "00000.json"
        raw = json.dumps(dict(json.loads(path.read_bytes()), held={"LeftShift":True})).encode()
        path.write_bytes(raw)
        self.meta["blocks"][0]["crc"] = f"{zlib.crc32(raw):08x}"
        (self.folder / "manifest.json").write_text(json.dumps(self.meta))
        self.assertTrue(self.read("--tracks","keys")["rows"][0]["held"]["LeftShift"])
        self.assertEqual(self.query("summarize")["rows"][0]["key"],"F")
        self.policy.write_text('{"revision":"d","note":"","exclude":"keys"}')
        self.assertEqual(self.read()["rows"],[])
        self.assertEqual(self.query("summarize")["rows"],[])
        with self.assertRaises(ValueError):
            self.query("inspect","--event","e1")

    def test_mouse_milestones(self):
        self.meta["blocks"] = []
        self.meta.update(viewport_keys=True, counts={"keys":5}, highlights=[dict(track="keys",event="axis",s=0)])
        self.block("keys",0,[dict(t=i*.05,seq=i,event=event,key=key,source="viewport")
            for i,(event,key) in enumerate([("axis","MouseX"),("down","MouseScrollUp"),
                ("down","MouseScrollUp"),("down","MouseScrollDown"),("down","Q")])])
        (self.folder / "manifest.json").write_text(json.dumps(self.meta))
        report=self.query("show")
        self.assertEqual(report["mouse"],dict(axes=1,up=2,down=1))
        self.assertEqual([x["key"] for x in report["rows"]],["Q"])
        self.assertEqual([x.get("count") for x in self.query("summarize")["rows"]],[2,1,None])
        self.policy.write_text('{"revision":"c","note":"","exclude":"keys"}')
        self.assertNotIn("mouse",self.query("show"))

    def test_coverage_scope(self):
        def coverage():
            return {r["track"]:r for r in self.query("coverage")["rows"]}
        self.assertEqual(coverage()["keys"]["status"],"unsupported")
        self.meta.update(viewport_keys=False, gaps={"actors":2})
        (self.folder / "manifest.json").write_text(json.dumps(self.meta))
        self.policy.write_text('{"revision":"c","note":"","exclude":"diagnostics"}')
        rows = coverage()
        self.assertEqual(rows["keys"]["status"],"disabled")
        self.assertEqual(rows["actors"]["lost"],2)
        self.assertNotIn("loss_reason", rows["actors"])
        window = dict(first=0.01, last=0.02, reason="block_bytes")
        self.meta["loss_windows"] = {"actors": window, "diagnostics": window}
        (self.folder / "manifest.json").write_text(json.dumps(self.meta))
        rows = coverage()
        self.assertEqual(rows["actors"]["loss_reason"], "block_bytes")
        self.assertEqual(rows["actors"]["last_loss_s"], 0.02)
        window.update(first=0, last=0, reason="window_boundary")
        (self.folder / "manifest.json").write_text(json.dumps(self.meta))
        self.assertEqual(coverage()["actors"]["loss_reason"], "window_boundary")
        self.assertEqual(rows["diagnostics"],{"track":"diagnostics","status":"excluded"})
        self.assertEqual(rows["gas"]["status"],"unobserved")

    def test_coverage_explains_missing_movement(self):
        def motion(sims, exclude="", **meta):
            """The coverage row of a clip with these simulation times on its markers."""
            self.meta.update(dict(viewport_keys=False, mode="Manual", capture_detail="Full", counts={"markers":2},
                                  gaps={}, blocks=[]), **meta)
            for i, sim in enumerate(sims):
                self.block("markers", 2*i, [dict(t=2*i, sim=sim, seq=i+1, event="record")])
            (self.folder / "manifest.json").write_text(json.dumps(self.meta))
            self.policy.write_text(json.dumps(dict(revision=str(sims)+exclude, note="", exclude=exclude)))
            return {r["track"]:r for r in self.query("coverage")["rows"]}["motion"]

        absent, still = "no_walking_character_sampled", "game_time_stood_still"
        self.assertEqual(motion([3.5, 7.5])["reason"], absent)
        self.assertEqual(motion([3.5, 7.5], mode="Lite", capture_detail="Lite")["reason"], absent)
        # Paused throughout: a Character may have stood there. Paused for a part: time moved, so it would show.
        self.assertEqual(motion([3.5, 3.5])["reason"], still)
        self.assertEqual(motion([3.5, 3.5, 5])["reason"], absent)
        # Too little to see whether time moved, so only the wording that is true in both cases.
        for sims, exclude in (([3.5], ""), ([], ""), ([3.5, 3.5], "markers")):
            self.assertEqual(motion(sims, exclude)["reason"], absent, (sims, exclude))
        # A Character for all of the clip or a part of it, lost rows, a match, a private track: no reason.
        for name, case in dict(character=dict(counts={"markers":2,"motion":88}),
                               lost=dict(gaps={"motion":3}, drops=3),
                               match=dict(network={"@s":{"seat":""}}, drops=0)).items():
            self.assertNotIn("reason", motion([3.5, 7.5], **case), name)
        del self.meta["network"]
        self.assertNotIn("reason", motion([3.5, 7.5], counts={"markers":2,"peers":104}))
        self.assertEqual(motion([3.5, 7.5], "motion"), dict(track="motion", status="excluded"))

    def test_a_named_reset_ends_only_its_action(self):
        self.meta.update(schema=2, viewport_keys=False, motion_samples=13, counts={"motion": 13, "actions": 3})
        self.block("motion", 0, [dict(t=i/10, seq=i+10, event="sample", grounded=True, velocity=[0]*3,
                                      pos=[0]*3) for i in range(13)], possession=1, body_kind="character")

        def hints(*rows):
            self.meta["blocks"] = [b for b in self.meta["blocks"] if b["track"] != "actions"]
            self.block("actions", 0, [dict(t=0, seq=1, event="value", action="IA_Move", value=[0, 1, 0]), *rows],
                       possession=1, body_kind="character")
            (self.folder / "manifest.json").write_text(json.dumps(self.meta))
            return [r["event"] for r in self.query("summarize")["rows"] if r["event"] == "stuck_candidate"]

        note = dict(t=0, seq=2, event="mapping_changed")
        self.assertEqual(hints(note), ["stuck_candidate"])
        self.assertEqual(hints(dict(t=0, seq=3, event="reset", action="IA_Jump", value=[0]*3)), ["stuck_candidate"])
        self.assertEqual(hints(dict(t=0, seq=3, event="reset", action="IA_Move", value=[0]*3)), [])
        self.assertEqual(hints(note, dict(t=0, seq=3, event="reset")), [])

    def test_summary_candidates(self):
        self.meta["blocks"] = []
        self.block("actions",0,[dict(t=0,seq=1,event="value",action="IA_Move",value=[0,1,0])])
        self.block("motion",0,[dict(t=i/10,seq=i+2,event="sample",pos=[1000 if i>=10 else 0,0,0],
                                      velocity=[0,0,0],grounded=True) for i in range(13)])
        self.block("anim",0,[dict(t=t,seq=i+20,event="montage_start",data={"sequences":str(i%4)})
                              for i,t in enumerate([0,.2,.2,.4,1,1.2,1.2,1.4])])
        (self.folder / "manifest.json").write_text(json.dumps(self.meta))
        res = self.query("summarize","--limit","1")
        more = self.query("summarize","--limit","1","--cursor",res["next"])
        self.assertEqual(res["rows"][0]["event"],"stuck_candidate")
        self.assertEqual(more["rows"][0]["event"],"teleport_candidate")
        self.assertEqual(self.query("summarize")["rows"][-1]["event"],"repeated_sequence_candidate")
        self.policy.write_text('{"revision":"b","note":"","exclude":"anim,motion"}')
        self.assertEqual(self.query("summarize")["rows"],[])
        with self.assertRaises(ValueError):
            self.query("summarize","--limit","1","--cursor",res["next"])

    def shared_cli(self):
        """The clip where the CLI itself looks, for calls which go through a real entry point."""
        shutil.copytree(self.folder, self.root / "PawnWire/Clips" / self.key)
        env = patch.dict(os.environ, LOCALAPPDATA=str(self.root), PAWNWIRE_OUTPUT_DIR=str(self.root / "out"))
        env.start()
        self.addCleanup(env.stop)

    def cli(self, options, *argv):
        """One command line as a user types it. With global options, `pw.py` takes `pw.main`, as it does
        for `py cli/pw.py --pid N clip ...`; without them it hands `clip` straight to `clips.main`."""
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            if options:
                with patch.object(sys, "argv", ["pw.py", *options, "clip", *argv, "--json"]):
                    pw.main()
            else:
                clips.main(["clip", *argv, "--json"])
        return json.loads((out.getvalue() or err.getvalue()).strip().splitlines()[-1])

    def cli_pages(self, turns, *argv):
        """Every page of one query. `turns` holds the global options of each call, taken round."""
        rows, cursor = [], []
        for number in range(200):
            page = self.cli(turns[number % len(turns)], *argv, *cursor)
            self.assertNotIn("error", page)
            rows += page["rows"]
            if not page.get("next"):
                return rows
            cursor = ["--cursor", page["next"]]
        self.fail("cursor did not advance")

    def test_paging_with_global_options(self):
        self.meta["blocks"] = []
        self.block("actions",0,[dict(t=0,seq=1,event="value",action="IA_Move",value=[0,1,0])])
        self.block("motion",0,[dict(t=i/10,seq=i+2,event="sample",pos=[1000 if i>=10 else 0,0,0],
                                      velocity=[0,0,0],grounded=True) for i in range(13)])
        self.block("anim",0,[dict(t=t,seq=i+20,event="montage_start",data={"sequences":str(i%4)})
                              for i,t in enumerate([0,.2,.2,.4,1,1.2,1.2,1.4])])
        (self.folder / "manifest.json").write_text(json.dumps(self.meta))
        self.shared_cli()
        pid = ["--pid", "1"]
        for argv in (("read", self.key, "--tracks", "motion", "--limit", "2"),
                     ("summarize", self.key, "--limit", "1")):
            whole = self.cli_pages([[]], *argv)
            self.assertGreater(len(whole), 2, argv)
            for turns in ([pid], [[], pid], [pid, []], [["--world", "w1"], ["--round", "r2"], ["--profile"], []]):
                with self.subTest(argv=argv, turns=turns):
                    self.assertEqual(self.cli_pages(turns, *argv), whole)

    def test_cursor_still_belongs_to_its_query(self):
        self.shared_cli()
        pid = ["--pid", "1"]
        query = ["read", self.key, "--tracks", "contacts", "--limit", "3"]
        cursor = ["--cursor", self.cli(pid, *query)["next"]]
        self.assertNotIn("error", self.cli([], *query, *cursor))
        for other in (["read", self.key, "--tracks", "objects", "--limit", "3"],
                      ["read", self.key, "--tracks", "contacts", "--limit", "4"],
                      [*query, "--from", "1"], [*query, "--to", "3"],
                      ["summarize", *query[1:]]):
            for options in ([], pid):
                with self.subTest(other=other, options=options):
                    self.assertIn("cursor", self.cli(options, *other, *cursor).get("error", ""))
        policy = self.root / "PawnWire/Clips" / self.key / "shared.json"
        for changed in ('{"revision":"b","note":"bug","exclude":""}',
                        '{"revision":"a","note":"bug","exclude":"diagnostics"}'):
            policy.write_text(changed)
            for options in ([], pid):
                with self.subTest(policy=changed, options=options):
                    self.assertIn("cursor", self.cli(options, *query, *cursor).get("error", ""))

    def test_aliases(self):
        self.assertEqual(self.query("object","Gate")["rows"][0]["data"]["object"],"Gate")
        self.assertEqual(self.query("inspect","--event","e91")["rows"][0]["seq"],91)
        self.policy.write_text('{"revision":"b","note":"","exclude":"objects"}')
        self.assertEqual(self.query("object","Gate")["rows"],[])

    def test_page_boundaries(self):
        self.assertEqual([r["seq"] for r in self.pages("contacts")], list(range(1,201)))

    def test_large_field(self):
        parts = self.pages("diagnostics")
        self.assertEqual(json.loads("".join(p["fragment"] for p in parts))["data"]["message"], "\n\"🙂"*1000)

    def test_selective_decode(self):
        clip = clips.Clip(self.root, self.key)
        clip.show()
        self.assertEqual(clip.decoded,0)
        result = clip.read(pw.parse(["clip","read",self.key,"--from","1.96s","--to","2.02s","--tracks","contacts"]))
        self.assertEqual(clip.decoded,2)
        self.assertEqual([r["seq"] for r in result["rows"]],[99,100,101,102])

    def test_marker_identity(self):
        result = self.read("--at","save","--object","Gate","--fields","bOpen")
        self.assertEqual([r["data"] for r in result["rows"]], [{"bOpen":True}])
        self.assertEqual(self.read("--at","e91","--object","Gate")["status"], "NOT_CAPTURED")

    def test_withdraw_between_pages_then_reshare(self):
        cursor = self.read("--tracks", "contacts")["next"]
        self.policy.unlink()
        with self.assertRaises(ValueError):
            self.read("--tracks", "contacts", "--cursor", cursor)
        for op in ("show", "coverage", "summarize"):
            with self.subTest(operation=op), self.assertRaises(ValueError):
                self.query(op)
        self.policy.write_text(json.dumps(dict(revision="new", note="", exclude="diagnostics")))
        with self.assertRaisesRegex(ValueError, "cursor"):
            self.read("--tracks", "contacts", "--cursor", cursor)
        self.assertEqual(len(self.pages("contacts")), 200)
        for op in ("show", "coverage", "summarize"):
            self.assertNotIn("warning", str(self.query(op)))

    def test_revoke_and_filter(self):
        cursor = self.read("--tracks","contacts")["next"]
        self.policy.write_text('{"revision":"b","note":"","exclude":"diagnostics"}')
        with self.assertRaises(ValueError):
            self.read("--tracks","contacts","--cursor",cursor)
        with self.assertRaises(ValueError):
            self.read("--tracks","diagnostics")
        self.assertNotIn("warning", str(clips.Clip(self.root,self.key).show()))
        self.policy.unlink()
        with self.assertRaises(ValueError):
            self.read()
        with self.assertRaises(ValueError):
            clips.Clip(self.root, "../anything")

    def test_filtered_loss_and_hidden_damage(self):
        self.policy.write_text('{"revision":"b","note":"","exclude":" Diagnostics , KEYS "}')
        (self.folder / "00002.json").write_text("broken")
        manifest = self.folder / "manifest.json"
        def outputs(hidden):
            manifest.write_text(json.dumps(dict(self.meta, drops=hidden+2,
                gaps={"diagnostics":hidden, "contacts":2})))
            os.utime(manifest, (1700000000, 1700000000))    # A clip without a saved stamp takes the file's time.
            clip = clips.Clip(self.root, self.key)
            return [clip.show(), clip.coverage(), self.read("--tracks", "contacts"),
                    self.query("summarize")]
        first = outputs(3)
        self.assertEqual(first, outputs(77))
        for item in first:
            self.assertEqual(item["drops"], 2)
            self.assertEqual(item["drop_scope"], "visible_tracks")
        with self.assertRaisesRegex(ValueError, "event unavailable"):
            self.read("--around", "e201")
        manifest.write_text(json.dumps(dict(self.meta, drops=7)))
        self.assertIsNone(self.read()["drops"])

    def test_upper_bound_loss_says_at_most(self):
        manifest = self.folder / "manifest.json"
        def outputs(marked, read=True):
            window = dict(first=.5, last=1.5, reason="block_rows", **({"at_most":True} if marked else {}))
            manifest.write_text(json.dumps(dict(self.meta, drops=2, gaps={"contacts":2},
                                                loss_windows={"contacts":window})))
            clip = clips.Clip(self.root, self.key)
            return [clip.show(), clip.coverage(), self.query("summarize")] + (
                [self.read("--tracks", "contacts")] if read else [])
        for item in outputs(False):
            self.assertNotIn("at_most", json.dumps(item))
        marked = outputs(True)
        for item in marked:
            self.assertEqual((item["drops"], item["drops_at_most"]), (2, True))
        row = next(r for r in marked[1]["rows"] if r["track"] == "contacts")
        self.assertEqual((row["lost"], row["lost_at_most"]), (2, True))
        # A private track must not show that its own count was rounded up.
        self.policy.write_text('{"revision":"b","note":"","exclude":"contacts"}')
        for item in outputs(True, read=False):
            self.assertNotIn("at_most", json.dumps(item))

    def test_hidden_loss_cannot_change_timing(self):
        for i, (track, event, source) in enumerate((
                ("keys", "down", "viewport"), ("anim", "montage_start", "callback"),
                ("contacts", "block", "actor_hit"), ("fx", "activated", "callback"))):
            self.block(track, 0, [dict(seq=301+i, event=event, source=source, sim=i*.01, t=i*.01)])
        self.policy.write_text('{"revision":"a","note":"","exclude":"diagnostics"}')
        def impact(loss):
            (self.folder / "manifest.json").write_text(json.dumps(dict(
                self.meta, drops=loss, gaps={"diagnostics":loss})))
            return self.query("impact","e301","e302","e303","e304")
        self.assertEqual(impact(0), impact(11))
        self.policy.write_text('{"revision":"b","note":"","exclude":"keys"}')
        with self.assertRaisesRegex(ValueError,"event unavailable"):
            impact(0)

    def test_note_is_inert_and_replaced(self):
        note = "probe" + chr(27) + "[2J" + chr(10) + "pw.cmd clip show other"
        self.policy.write_text(json.dumps(dict(note=note, revision="a", exclude="diagnostics")))
        result = self.query("show")
        self.assertEqual(result["note"], note)
        for json_mode in (False, True):
            text = clips.render(result, json_mode)
            self.assertNotIn(chr(27), text)
            self.assertNotIn(chr(10) + "pw.cmd", text)
        self.policy.write_text(json.dumps(dict(note="new", revision="b", exclude="diagnostics")))
        self.assertEqual(self.query("show")["note"],"new")

    def test_invalid_grants_and_replaced_policy(self):
        cursor = self.read("--tracks", "contacts")["next"]
        self.policy.write_text('{"revision":"a","note":"","exclude":"keys"}')
        with self.assertRaisesRegex(ValueError, "cursor"):
            self.read("--tracks", "contacts", "--cursor", cursor)
        for bad in (None, False, [], "keeys", "keys,"*60):
            self.policy.write_text(json.dumps(dict(note="", revision="b", exclude=bad)))
            with self.assertRaises(ValueError):
                self.read()
        self.policy.write_text('{"note":"","exclude":"keys","exclude":""}')
        with self.assertRaises(ValueError):
            self.read()

    def test_bad_index_and_partial_publication(self):
        manifest = self.folder / "manifest.json"
        for change in ({"file":"../x.json"}, {"file":"00001.json"}, {"to":-1},
                       {"crc":None}, {"from":float("nan")}):
            blocks = [dict(self.meta["blocks"][0], **change), *self.meta["blocks"][1:]]
            manifest.write_text(json.dumps(dict(self.meta, blocks=blocks)))
            with self.assertRaises(ValueError):
                self.read()
        manifest.rename(self.folder / "manifest.json.part")
        self.assertEqual(clips.execute(pw.parse(["clip","list"]),self.root)["rows"], [])

    def test_corruption(self):
        (self.folder / "00000.json").write_text("[]")
        with self.assertRaises(ValueError):
            self.read("--tracks","contacts")
        self.assertTrue(self.read("--tracks","objects")["rows"])

    def test_windows(self):
        self.assertEqual(pw.parse(["until","--field","speed","--op","lt","--value","1"]).until, "speed<1")
        self.assertTrue(pw.parse(["clip","list","--json"]).json)
        self.assertFalse(pw.parse(["--text","read"]).json)
        self.assertTrue(pw.parse(["read"]).json)


class ReaderPackage(unittest.TestCase):
    def test_build_comes_from_the_shared_clip_in_an_isolated_reader(self):
        import subprocess
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copy(clips.__file__, root)
            key = "0123456789abcdef"
            folder = root / "PawnWire/Clips" / key
            shutil.copytree(Path(__file__).parent / "fixtures/Clips" / key, folder)
            manifest = folder / "manifest.json"
            data = json.loads(manifest.read_text(encoding="utf-8"))
            command = [sys.executable, "-I", str(root / "clips.py"), "clip", "show", key, "--build", "--json"]

            def show():
                return subprocess.run(command, cwd=root, env=dict(os.environ, LOCALAPPDATA=tmp),
                                      capture_output=True, text=True, timeout=15)

            for minor in ("5.8.4", "5.9.0"):
                data.update(project="Fixture", world="Test", engine=minor + "-123+++Synthetic",
                            build="Development", revision="abc", plugin="fixture", sample_p95_us=1, sample_peak_us=2)
                manifest.write_text(json.dumps(data), encoding="utf-8")
                result = show()
                self.assertEqual(result.returncode, 0, result.stderr)
                shown = json.loads(result.stdout)
                for field in ("id", "engine", "build", "map"):
                    self.assertEqual(shown[field], data[field])
            (folder / "shared.json").unlink()
            denied = show()
            self.assertNotEqual(denied.returncode, 0)
            self.assertIn("private", denied.stderr)

    def test_isolated_reader(self):
        import os
        import shutil
        import subprocess
        import sys
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copy(clips.__file__, root)
            shutil.copytree(Path(__file__).parent / "fixtures/Clips", root / "PawnWire/Clips")
            shutil.copy(pw.__file__, root)

            def read(entry="clips.py"):
                return subprocess.run([sys.executable, "-E", "-s", str(root / entry), "clip",
                                       "read", "0123456789abcdef", "--tracks", "contacts", "--json"],
                                      cwd=root, capture_output=True, text=True,
                                      env=dict(os.environ, LOCALAPPDATA=tmp))
            result = read()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["rows"][0]["event"], "hit")
            self.assertEqual(read("pw.py").stdout, result.stdout)
            policy = root / "PawnWire/Clips/0123456789abcdef/shared.json"
            policy.write_text(json.dumps(dict(note="", revision="b", exclude="contacts")))
            for entry in ("clips.py","pw.py"):
                denied = read(entry)
                self.assertNotEqual(denied.returncode, 0)
                self.assertIn("track unavailable", denied.stderr)
            policy.unlink()
            self.assertIn("private", read().stderr)


def recovered(folder, *, origin=571.61, custom=False, source="history", press=None, stop=False, gap=None, duplicate=False):
    """A retained 28.39 s run. Build generation-clock bytes independently of projection."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "shared.json").write_text('{"revision":"1","exclude":"","note":""}')
    end = 28.39
    r = dict(source=source, retained_from_s=origin, verified_through_s=end, missing_end=True,
             missing_duration_s=None, termination="unknown", rejected=[],
             evidence=dict(recent=[], changes=[]))
    m = dict(schema=5, id=folder.name, project="WireTest", world="PIE", map="Door", engine="5.7",
             revision="rev", plugin="test", build="Development", recovered_utc="2027-01-01T12:00:00Z",
             captured_utc="2027-01-01T10:00:00Z", sample_p95_us=None, sample_peak_us=None,
             duration=end, save=None, viewport_keys=True, motion_samples=0, counts={}, events={},
             drops=0, gaps={}, loss_windows={}, blocks=[], ended_early="interrupted", recovery=r,
             mode="Manual" if source == "manual" else "Custom" if custom else "Lite",
             capture_detail="Custom" if custom else "Full" if source == "manual" else "Lite")
    if custom:
        policy = dict.fromkeys(clips.TRACKS, "on")
        policy.update({k: v[-1] for k, v in clips.DETAILS.items()})
        m["capture_policy"] = policy
    if source == "f9":
        r["press"] = press
        if press == "verified":
            m.update(save=26.39, marker_seq=6, tail_requested=3, tail_actual=2)
    else:
        r["checkpoint_ends_us"] = [25_390_000, 26_390_000, 26_390_000, 28_390_000]
    data = bytearray()

    def block(track, rows, **extra):
        raw = json.dumps(dict(rows=rows, **extra)).encode()
        encoded = zlib.compress(raw)
        crc = zlib.crc32(encoded)
        b = dict(track=track, n=len(rows), offset=len(data), stored=len(encoded), size=len(raw),
                 crc=f"{crc:08x}", first=rows[0]["seq"], last=rows[-1]["seq"], to=end, **{"from": 0})
        if track == "actors":
            b["travel_from"] = 25.39
        m["blocks"].append(b)
        m["counts"][track] = sum(row.get("count", 1) for row in rows)
        data.extend(clips.RECORD.pack(b"PWB1", len(encoded), len(raw), crc, track.encode(),
                                      round(origin * 1e6), round(origin * 1e6) + 28_390_000, len(rows)))
        data.extend(encoded)

    def row(seq, t, event, **kw):
        return dict(seq=seq, tick=seq, sim=42, t=round(origin+t, 6), event=event, source="recorder", **kw)

    if gap is not None:
        block("keys", [row(1, .1, "down", key="MouseScrollUp"), row(2, .2, "down", key="MouseScrollUp")])
        block("adapters", [row(i, t, "snapshot", data=dict(name="test", peer="local", world="w",
              generation=1, status="ok", fields=dict(value=i), through_tick=i)) for i,t in ((12,.1),(13,.2))])
        m["network"] = {"@c1": {"seat": "peer"}}
        block("peers", [dict(row(14, .125, "sample", action="pawn", pos=[1, 2, 3]), source="@c1")])
        if gap:
            m.update(gaps={"adapters": 1}, drops=1,
                     loss_windows={"adapters": dict(first=.15, last=.15, reason="track_limit")})
    else:
        block("keys", [dict(row(1, .1, "down", key="E"), source="viewport"),
                       dict(row(2, .2, "up", key="E"), source="viewport")], held={"W": True})
    block("actors", [row(3, 26.39, "travel", data=dict(object="Door", peak_cm_s=1, nested=598, end="save"),
                         **{"from": round(origin+25.39, 6)})])
    block("diagnostics", [row(4, 25.39, "warning", count=2, last=round(origin+26.39, 6),
                              data=dict(message="private"*400))])
    block("markers", [row(5, 26, "save" if source == "f9" else "bookmark"),
                      row(6, 26.39, "stop" if stop else "save" if source == "f9" else "bookmark")])
    block("objects", [row(6 if duplicate else 7, 26.39, "save", data=dict(related=6, object="Gate"))])
    block("actions", [row(8, 27, "value", action="Move", value=[1, 0, 0])])
    block("anim", [dict(row(9, 27.1, "montage_start"), source="callback")])
    block("contacts", [dict(row(10, 27.2, "block"), source="actor_hit")])
    block("fx", [dict(row(11, 27.3, "activated"), source="callback")])
    m["data_bytes"] = len(data)
    (folder / "blocks.bin").write_bytes(data)
    (folder / "manifest.json").write_text(json.dumps(m))
    return m


def incident(folder, tracks, recent=(), changes=(), end=24, baseline=None, **meta):
    """A manual recording which stopped at `end`: one block per track, and references by sequence number."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "shared.json").write_text('{"revision":"1","exclude":"","note":""}')
    data, blocks, where = bytearray(), [], {}
    for track, rows in tracks.items():
        rows = [dict(dict(tick=row["seq"], sim=row["t"], source="test"), **row) for row in rows]
        raw = json.dumps(dict(rows=rows, **(baseline or {}).get(track, {}))).encode()
        encoded = zlib.compress(raw)
        crc = zlib.crc32(encoded)
        where.update({row["seq"]: dict(seq=row["seq"], s=row["t"], track=track, event=row["event"].lower(),
                                       block=len(blocks)) for row in rows})
        blocks.append(dict(track=track, n=len(rows), offset=len(data), stored=len(encoded), size=len(raw),
                           crc=f"{crc:08x}", first=rows[0]["seq"], last=rows[-1]["seq"], to=end, **{"from": 0}))
        data += clips.RECORD.pack(b"PWB1", len(encoded), len(raw), crc, track.encode(), 0, end * 1_000_000, len(rows))
        data += encoded
    m = dict(schema=5, id=folder.name, project="WireTest", world="PIE", map="Door", engine="5.7", revision="rev",
             plugin="test", build="Development", recovered_utc="2027-01-01T12:00:00Z",
             captured_utc="2027-01-01T10:00:00Z", sample_p95_us=None, sample_peak_us=None, duration=end, save=None,
             viewport_keys=True, motion_samples=0, events={}, drops=0, gaps={}, loss_windows={}, blocks=blocks,
             counts={track: sum(row.get("count", 1) for row in rows) for track, rows in tracks.items()},
             ended_early="interrupted", mode="Manual", capture_detail="Full", data_bytes=len(data), recovery=dict(
                 source="manual", retained_from_s=0, verified_through_s=end, missing_end=True, missing_duration_s=None,
                 termination="unknown", rejected=[dict(state="damaged", reason="checksum")],
                 checkpoint_ends_us=[(end - 2) * 1_000_000, end * 1_000_000],
                 evidence=dict(recent=[where[n] for n in recent], changes=[[where[a], where[b]] for a, b in changes])))
    m.update(meta)
    (folder / "blocks.bin").write_bytes(data)
    (folder / "manifest.json").write_text(json.dumps(m))
    return m


class Recovery(unittest.TestCase):
    query = Offline.query

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.key = "abcdef0123456789"
        self.folder = self.root / self.key

    def write(self, m):
        (self.folder / "manifest.json").write_text(json.dumps(m))

    def grant(self, tracks):
        (self.folder / "shared.json").write_text(json.dumps(dict(note="", exclude=tracks, revision="2")))

    def pages(self, op, *options):
        seen = set()
        cursor = []
        while True:
            page = self.query(op, *options, *cursor)
            self.assertTrue(page["missing_end"])
            for mode in (True, False):
                self.assertIn("interrupted", clips.render(page, mode))
            yield from page["rows"]
            if "next" not in page:
                break
            self.assertTrue(page["rows"])
            self.assertNotIn(page["next"], seen)
            seen.add(page["next"])
            cursor = ["--cursor", page["next"]]

    def test_public_clock(self):
        for custom in (True, False):
            for origin in (571.61, 0):
                with self.subTest(custom=custom, origin=origin):
                    m = recovered(self.folder, origin=origin, custom=custom)
                    show = self.query("show", "--build")
                    self.assertIsNone(show["sample_p95_us"])
                    self.assertIsNone(show["sample_peak_us"])
                    self.assertIsNone(show["save"])
                    self.assertNotIn("saved", show)
                    self.assertEqual(show["duration"], 28.39)
                    self.assertEqual(show["recovery"]["checkpoint_intervals"], 2)
                    self.assertEqual(show["recovery"]["recent_max_checkpoint_span_s"], 2)
                    for flag in ("--around", "--at"):
                        with self.assertRaisesRegex(ValueError, "anchor unavailable"):
                            self.query("read", flag, "save")
                    rows = list(self.pages("read", "--limit", "1"))
                    self.assertEqual(rows[0]["t"], 0)
                    self.assertEqual(rows[0]["held"], {"W": True})
                    fragments = [row["fragment"] for row in rows if "fragment" in row]
                    self.assertEqual(json.loads("".join(fragments))["last"], 26.39)
                    item = self.query("inspect", "--event", "e3")["rows"][0]
                    self.assertEqual((item["t"], item["from"], item["sim"], item["tick"], item["data"]["nested"]),
                                     (26.39, 25.39, 42, 3, 598))
                    self.assertEqual(next(self.pages("motion"))["t"], 25.39)
                    self.assertEqual(next(self.pages("object", "Door"))["t"], 26.39)
                    self.assertIn(26.39, [row["t"] for row in self.pages("summarize", "--limit", "1")])
                    self.assertEqual(list(self.pages("coverage", "--sources")), [])
                    tracks = {row["track"]: row for row in self.pages("coverage")}
                    self.assertEqual(tracks["diagnostics"]["last_observed_s"], 26.39)
                    self.assertEqual(tracks["markers"]["last_event"], "e6")
                    self.assertEqual(list(self.pages("read", "--from", "29", "--to", "30")), [])
                    self.assertTrue(self.query("impact", "e8", "e9", "e10", "e11")["missing_end"])
                    m["recovery"]["retained_from_s"] = origin + .01
                    self.write(m)
                    with self.assertRaisesRegex(ValueError, "damaged"):
                        self.query("show")

    def test_states_and_spacing(self):
        damaged = dict(state="damaged", reason="checksum")
        unknown = dict(state="uncommitted", reason="no_checkpoint")
        for rejected in ([], [damaged], [unknown], [damaged, unknown]):
            m = recovered(self.folder, origin=0, source="manual", stop=True)
            m["recovery"].update(rejected=rejected, checkpoint_ends_us=[28_390_000])
            m.update(drops=2, gaps=dict(keys=2), loss_windows=dict(keys=dict(
                reason="track_limit", first=1, last=4, ranges=[[1, 2], [3, 4]], at_most=True)))
            self.write(m)
            overview = self.query("show")
            self.assertEqual(overview["finalization"], "interrupted")
            self.assertEqual(overview["recovery"]["rejected"], rejected)
            self.assertIsNone(overview["recovery"]["recent_max_checkpoint_span_s"])
            self.assertEqual(overview["recovery"]["checkpoint_intervals"], 0)
            keys = next(r for r in self.pages("coverage") if r["track"] == "keys")
            self.assertEqual(keys["gap_intervals_s"], [[1, 2], [3, 4]])
            self.assertTrue(keys["lost_at_most"])
            self.assertEqual(clips.execute(pw.parse(["clip", "list"]), self.root)["rows"][0]["ended_early"], "interrupted")

    def test_reject_inconsistent_claims(self):
        for update in (dict(missing_end=False), dict(missing_duration_s=0), dict(termination="crash"),
                       dict(source="unknown"), dict(verified_through_s=29), dict(retained_from_s=-1),
                       dict(retained_from_s=1e15), dict(retained_from_s=.0000001),
                       dict(checkpoint_ends_us=[True]), dict(checkpoint_ends_us=[3, 2, 28_390_000]),
                       dict(rejected=[dict(state="damaged", reason="private")]),
                       dict(rejected=[dict(state="verified", reason="checksum")]),
                       dict(rejected=[dict(state="damaged", reason="checksum", track="keys")]),
                       dict(rejected=[dict(state="damaged", reason="checksum")]*5)):
            m = recovered(self.folder)
            m["recovery"].update(update)
            self.write(m)
            with self.subTest(update=update), self.assertRaises(ValueError):
                self.query("show")
        for update in (dict(schema=4), dict(ended_early="memory"), dict(save=0), dict(marker_seq=0),
                       dict(blocks=[], data_bytes=0), dict(duration=5), dict(recovery=None),
                       dict(drops=1, gaps={"keys": 1}), dict(recovered_utc="invalid")):
            m = recovered(self.folder)
            m.update(update)
            self.write(m)
            with self.subTest(update=update), self.assertRaises(ValueError):
                self.query("show")

    def test_press_proof_and_restricted_grant(self):
        for state in ("post_play", "before_press", "unverified", "verified"):
            m = recovered(self.folder, origin=0, source="f9", press=state)
            show = self.query("show")
            self.assertEqual(show["recovery"]["press"], state)
            self.assertNotIn("checkpoint_intervals", show["recovery"])
            if state != "verified":
                self.assertIsNone(show["save"])
                with self.assertRaisesRegex(ValueError, "unavailable"):
                    self.query("read", "--at", "save")
                continue
            self.assertEqual(show["save"], 26.39)
            self.assertEqual([r["seq"] for r in self.query("read", "--at", "save")["rows"]], [6, 7])
            m["marker_seq"] = 5
            self.write(m)
            with self.assertRaises(ValueError):
                self.query("show")
            m["marker_seq"] = 6
            self.write(m)
            self.grant("markers,diagnostics")
            data = self.folder / "blocks.bin"
            with data.open("r+b") as stream:
                stream.seek(m["blocks"][2]["offset"])
                stream.write(b"BAD!")
            with patch.object(clips, "read_block", wraps=clips.read_block) as spy:
                visible = self.query("show")
                self.assertIsNone(visible["save"])
                self.assertNotIn("press", visible["recovery"])
                self.assertNotIn("tail_actual", visible)
                self.assertEqual(list(self.pages("object", "Gate")), [])
                self.assertNotIn("markers", str(list(self.pages("coverage"))))
                self.assertNotIn("save", str(list(self.pages("motion"))))
                self.assertFalse(any(call.args[1]["track"] in ("diagnostics", "markers") for call in spy.call_args_list))
            self.grant("")
            with self.assertRaisesRegex(ValueError, "damaged"):
                list(self.pages("coverage"))


    def test_delayed_diagnostic_and_coverage_cursor(self):
        m = recovered(self.folder)
        b = m["blocks"][2]
        b["from"] = 26
        with (self.folder / "blocks.bin").open("r+b") as stream:
            stream.seek(b["offset"] + 32)
            stream.write((597_610_000).to_bytes(8, "little"))
        self.write(m)
        before = self.query("read", "--tracks", "diagnostics", "--from", "25.3", "--to", "25.4", "--fields", "seq")
        self.assertEqual(before["rows"][0]["seq"], 4)
        self.assertEqual(self.query("inspect", "--event", "e4", "--fields", "seq")["rows"][0]["t"], 25.39)
        with patch.object(clips, "read_block", wraps=clips.read_block) as spy:
            page = self.query("coverage")
            self.assertEqual({c.args[1]["track"] for c in spy.call_args_list},
                             {r["track"] for r in page["rows"] if r.get("count")})
        self.grant("diagnostics")
        with self.assertRaisesRegex(ValueError, "cursor"):
            self.query("coverage", "--cursor", page["next"])
        self.assertNotIn("checkpoint_intervals", self.query("show")["recovery"])
        self.assertNotIn("rejected", self.query("show")["recovery"])

    def test_store_inspector_recovery_envelope(self):
        import subprocess
        m = recovered(self.folder)
        def inspect():
            script = Path(__file__).resolve().parents[1] / "tools/Inspect-ClipStore.ps1"
            done = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                   str(script), "-Root", str(self.root)], timeout=20, capture_output=True, check=True)
            return done.stdout
        self.assertIn(b"indexed (recovered)", inspect())
        m = self.door()
        self.assertIn(b"indexed (recovered)", inspect())
        for broken in (None, dict(recent=[]), dict(recent=[{}] * 65, changes=[])):
            self.write(dict(m, recovery=dict(m["recovery"], evidence=broken)))
            self.assertIn(b"invalid manifest", inspect())
        m["recovery"]["missing_end"] = False
        self.write(m)
        self.assertIn(b"invalid manifest", inspect())
        # Recovery's own files belong to an unfinished recording only while its journal is there.
        m["recovery"]["missing_end"] = True
        self.write(m)
        stage = "recover-" + "a" * 32
        (self.folder / (stage + ".bin")).write_bytes(b"x")
        self.assertIn(b"unrecognized", inspect())
        (self.folder / "journal.bin").write_bytes(b"x")
        (self.folder / (stage + "-639344145055120000.json")).write_bytes(b"x")
        self.assertIn(b"interrupted or in use", inspect())
        (self.folder / "other.bin").write_bytes(b"x")
        self.assertIn(b"unrecognized", inspect())

    def test_intervening_gap_preserves_observations(self):
        for gap in (True, False):
            recovered(self.folder, custom=True, gap=gap)
            events = list(self.pages("summarize"))
            wheel = [r["count"] for r in events if r.get("event") == "wheel_burst"]
            self.assertEqual(wheel, [1, 1] if gap else [2])
            views, = [r["views"] for r in events if "views" in r]
            self.assertEqual(views["@c1"]["pawn"], [1, 2, 3])
            snapshots = [r for r in events if r.get("event") == "snapshot"]
            self.assertEqual(len(snapshots), 2)
            self.assertEqual("before" in snapshots[-1], not gap)
            source, = self.pages("coverage", "--sources")
            self.assertEqual(source["ranges"], 2 if gap else 1)

    def door(self, opened=True, **extra):
        """The same log in both variants. Only the recorded door differs."""
        def fact(seq, t, locked, **kw):
            return dict(seq=seq, t=t, event="fact", data=dict(name="door", peer="standalone", world="w", pawn="Hero",
                        schema="locked:bool", version=1, fields=dict(locked=locked, uses=2, **kw)))
        tracks = {"keys": [dict(seq=401, t=22.81, event="down", key="E")],
                  "adapters": [fact(399, 22.8, True), fact(406, 22.86, not opened, **({} if opened else dict(jammed=True)))],
                  "contacts": [dict(seq=417, t=23.4, event="block", data=dict(object="DoorA"))],
                  "diagnostics": [dict(seq=420, t=23.5, event="warning", count=3, last=23.9, scope="shared/unknown",
                                       data=dict(category="Log", message="PRIVATE TEXT"))]}
        return incident(self.folder, tracks, (401, 406, 417, 420), [(399, 406)], **extra)

    def chosen(self):
        """The selection before the reply's limit shortens it, in the order in which it is shown."""
        rows = clips.Clip(self.root, self.key).last_evidence()["rows"]
        return sorted(rows, key=lambda row: (row["s"], int(row["id"][1:])))

    def test_same_log_different_game(self):
        shown = {}
        for opened in (True, False):
            self.door(opened)
            show = self.query("show")
            self.assertEqual(show["evidence"], "selected, age_s is before the verified end")
            rows = self.chosen()
            self.assertEqual([row["id"] for row in rows], ["e401", "e406", "e417", "e420"])
            key, change, contact, log = rows
            self.assertIn(change, show["rows"])
            self.assertEqual(key, dict(id="e401", track="keys", s=22.81, age_s=1.19, event="down", key="E"))
            self.assertEqual((change["since"], change["since_s"], change["of"], change["age_s"]), ("e399", 22.8, "door", 1.14))
            self.assertEqual((contact["of"], contact["age_s"]), ("DoorA", .6))
            self.assertEqual((log["scope"], log["count"], log["s"], log["last_s"], log["age_s"]),
                             ("shared/unknown", 3, 23.5, 23.9, .1))
            self.assertNotIn("PRIVATE", compact_reply := json.dumps(show))
            self.assertNotIn("crash", compact_reply.lower())
            self.assertIsNone(show["recovery"]["missing_duration_s"])
            for row in rows:
                self.assertEqual(self.query("inspect", "--event", row["id"])["rows"][0]["seq"], int(row["id"][1:]))
            self.assertNotIn("rows", self.query("show", "--build"))
            shown[opened] = rows
        self.assertEqual(shown[True][1]["changed"], dict(locked=[True, False]))
        self.assertEqual(shown[False][1]["changed"], dict(jammed=[None, True]))
        self.assertEqual([r for r in shown[True] if r["track"] != "adapters"],
                         [r for r in shown[False] if r["track"] != "adapters"])
        # The same rows in a recording which ended normally make no claim of an interruption.
        m = self.door()
        del m["recovery"], m["ended_early"]
        m.update(schema=4, save=24)
        self.write(m)
        show = self.query("show")
        self.assertFalse({"evidence", "ended_early", "missing_end", "recovery"} & show.keys())
        self.assertNotIn("age_s", str(show))

    def test_evidence_obeys_the_grant_before_it_reads(self):
        m = self.door()
        full = self.chosen()
        for hidden in ("diagnostics", "keys", "adapters", "contacts"):
            self.grant(hidden)
            # A hidden block which cannot be read must not matter.
            data = bytearray((self.folder / "blocks.bin").read_bytes())
            block = next(b for b in m["blocks"] if b["track"] == hidden)
            clean = bytes(data)
            data[block["offset"] + clips.RECORD.size] ^= 255
            (self.folder / "blocks.bin").write_bytes(data)
            with patch.object(clips, "read_block", wraps=clips.read_block) as spy:
                show = self.query("show")
            self.assertNotIn(hidden, {call.args[1]["track"] for call in spy.call_args_list})
            self.assertEqual(self.chosen(), [row for row in full if row["track"] != hidden])
            self.assertTrue(show["rows"])
            self.assertNotIn(hidden, json.dumps(show))
            (self.folder / "blocks.bin").write_bytes(clean)
        self.grant("keys,adapters,contacts,diagnostics")
        show = self.query("show")
        self.assertEqual((show["rows"], show["evidence"]), ([], "none visible"))

    def test_five_examples_keep_a_place_for_an_older_fault(self):
        def rows(track, first):
            return [dict(seq=first + i, t=10 + first / 10 + i / 100, event=kind) for i, kind in enumerate(("one", "two"))]
        tracks = {"diagnostics": [dict(seq=3, t=2, event="blueprint", data=dict(scope="world", object="Lamp")),
                                  dict(seq=90, t=21, event="warning", scope="shared/unknown")],
                  "markers": [dict(seq=5, t=3, event="bookmark")],
                  **{track: rows(track, n) for track, n in (("anim", 10), ("fx", 20), ("gas", 30), ("actors", 40))}}
        recent = (3, 5, 10, 11, 20, 21, 30, 31, 40, 41, 90)
        incident(self.folder, tracks, recent)
        ids = lambda: [row["id"] for row in self.chosen()]
        self.assertEqual(ids(), ["e3", "e31", "e40", "e41", "e90"])
        self.assertEqual(self.chosen()[0]["scope"], "world")
        self.assertIn("e3", [row["id"] for row in self.query("show")["rows"]])
        self.grant("diagnostics")
        self.assertEqual(ids(), ["e21", "e30", "e31", "e40", "e41"])
        # Five newer examples which are not shared take no place from the older ones.
        self.grant("diagnostics,gas,actors,fx")
        self.assertEqual(ids(), ["e5", "e10", "e11"])

    def test_snapshots_need_the_track_which_caused_them(self):
        def gate(seq, t, event, opened, related):
            return dict(seq=seq, t=t, event=event, data=dict(object="Gate", uid=1, lifetime=2, bOpen=opened,
                        pos=[t, 0, 0], related=related, **{"class": "Gate_C"}))
        tracks = {"markers": [dict(seq=7, t=5, event="bookmark"), dict(seq=9, t=6, event="bookmark")],
                  "contacts": [dict(seq=1, t=1, event="block"), dict(seq=3, t=2, event="block")],
                  "objects": [gate(2, 1, "incident", False, 1), gate(4, 2, "incident", True, 3),
                              gate(8, 5, "bookmark", True, 7), gate(10, 6, "bookmark", False, 9)]}
        incident(self.folder, tracks, (3, 4, 9, 10), [(2, 4), (8, 10)])
        for hidden, ids, since in (("", ["e3", "e4", "e9", "e10"], "e8"), ("markers", ["e3", "e4"], "e2"),
                                   ("contacts", ["e9", "e10"], "e8"), ("contacts,markers", [], None),
                                   ("objects", ["e3", "e9"], None)):
            self.grant(hidden)
            rows = self.chosen()
            self.assertEqual([row["id"] for row in rows], ids, hidden)
            self.assertEqual([row["since"] for row in rows if "since" in row], [since] if since else [])
            if since:
                self.assertEqual(next(row for row in rows if "since" in row)["changed"],
                                 dict(bOpen=[True, False] if since == "e8" else [False, True]))

    def test_changes_are_compared_again(self):
        def snapshot(seq, t, value, tick, through, **kw):
            return dict(seq=seq, t=t, tick=tick, event="snapshot", data=dict(dict(name="s", peer="@c1", world="w",
                        generation=1, status="ok", through_tick=through, fields=dict(hp=value)), **kw))
        good = [snapshot(1, 10, 5, 100, 109), snapshot(2, 11, 4, 110, 110)]
        def show(rows, **meta):
            incident(self.folder, {"adapters": rows}, (), [(1, 2)], **meta)
            return self.query("show")
        row, = show(good)["rows"]
        self.assertEqual((row["changed"], row["peer"], row["world"]), (dict(hp=[5, 4]), "@c1", "w"))
        gap = dict(drops=1, gaps=dict(adapters=1), loss_windows=dict(adapters=dict(first=10.5, last=10.5, reason="track_limit")))
        for rows, meta in ((good, gap), ([good[0], snapshot(2, 11, 4, 112, 112)], {}),
                           ([good[0], snapshot(2, 11, 5, 110, 110)], {}),
                           *(([good[0], snapshot(2, 11, 4, 110, 110, **wrong)], {}) for wrong in (
                               dict(peer="@s"), dict(world="v"), dict(generation=2), dict(status="missing"),
                               dict(truncated=True), dict(clipped=True), dict(name="other")))):
            reply = show(rows, **meta)
            self.assertEqual((reply["rows"], reply["unconfirmed_changes"]), ([], 1))
        late = dict(drops=1, gaps=dict(adapters=1), loss_windows=dict(adapters=dict(first=12, last=12, reason="track_limit")))
        self.assertEqual(len(show(good, **late)["rows"]), 1)
        # An action's value belongs to one possession, and true is not 1.
        press = [dict(seq=1, t=1, event="value", action="Use", value=[0, 0, 0]),
                 dict(seq=2, t=2, event="value", action="Use", value=[1, 0, 0])]
        incident(self.folder, {"actions": press}, (), [(1, 2)], baseline=dict(actions=dict(possession=1, body_kind="pawn")))
        self.assertEqual(self.query("show")["rows"][0]["changed"], dict(value=[[0, 0, 0], [1, 0, 0]]))

    def test_false_references_are_refused(self):
        def change(**update):
            m = self.door()
            ref = m["recovery"]["evidence"]["recent"][0]
            ref.update(update)
            return m
        for update in (dict(seq=402), dict(s=22.82), dict(track="input"), dict(event="up"), dict(event="axis"),
                       dict(block=9), dict(block=-1), dict(block=1), dict(block=True), dict(s=25), dict(event="x" * 65),
                       dict(text="private")):
            self.write(change(**update))
            with self.subTest(update=update), self.assertRaises(ValueError):
                self.query("show")
        for edit in (lambda e: e.pop("changes"), lambda e: e.update(more=1), lambda e: e["recent"].reverse(),
                     lambda e: e["recent"].append(e["recent"][-1]), lambda e: e["changes"].append(e["changes"][0]),
                     lambda e: e["changes"][0].reverse(), lambda e: e["changes"][0].pop(),
                     lambda e: e["changes"][0].__setitem__(0, e["recent"][0]), lambda e: e.update(recent=None)):
            m = self.door()
            edit(m["recovery"]["evidence"])
            self.write(m)
            with self.assertRaises(ValueError):
                self.query("show")

    def crowded(self, name="M", note="", network=True):
        """A recovered clip whose overview has as much to say as the format allows."""
        fact = lambda seq, t, locked: dict(seq=seq, t=t, event="fact", data=dict(name="Door_" + "x" * 60, peer="standalone",
                                           world="w", fields={"a" * 48: "b" * 40 + str(locked), "c" * 40: locked}))
        press = lambda seq, t, value: dict(seq=seq, t=t, event="value", action="IA_" + "y" * 60, value=[value, 0, 0])
        tracks = {track: [dict(seq=10 * n + i, t=10 + n / 2 + i / 10, event=f"kind_{i}_" + "k" * 50) for i in (1, 2)]
                  for n, track in enumerate(sorted(clips.TRACKS - {"adapters", "actions", "diagnostics"}), 10)}
        tracks.update(adapters=[fact(701, 21, True), fact(702, 22, False)], actions=[press(711, 21, 0), press(712, 22, 1)],
                      diagnostics=[dict(seq=3, t=1.5, event="blueprint", count=40, last=9.25, scope="shared/unknown",
                                        data=dict(object="BP_" + "z" * 60, message="PRIVATE"))])
        recent = sorted(row["seq"] for track, rows in tracks.items() if track not in ("adapters", "actions") for row in rows)
        views = {alias: dict(seat=alias, transport="dedicated", status="ok", WorldId="w" * 12, PIEInstance=n,
                             NetPktLag=60, NetPktLoss=5, NetPktIncomingLagMin=30, NetPktIncomingLagMax=90)
                 for n, alias in enumerate(["@s", *(f"@c{i}" for i in range(1, 9))])} if network else None
        return incident(self.folder, tracks, recent, [(701, 702), (711, 712)], map=name, drops=99,
                        gaps=dict(keys=99), loss_windows=dict(keys=dict(first=1, last=2, reason="track_limit", at_most=True)),
                        action_name_conflicts=dict(actions=dict(names=["n" * 60 + str(i) for i in range(8)], more=True)),
                        **(dict(network=views) if network else {})), (self.folder / "shared.json").write_text(
                            json.dumps(dict(revision="1", exclude="", note=note)))

    def test_an_overview_shows_at_most_five_rows(self):
        self.crowded(network=False)
        rows = clips.Clip(self.root, self.key).last_evidence()["rows"]
        self.assertEqual((len(rows), rows[0]["id"], rows[1]["id"], rows[-1]["id"]), (5, "e3", "e702", "e712"))

    def test_build_escaped_text_always_gets_shorter(self):
        m, _ = self.crowded(network=False)
        for field in ("project", "world", "engine", "revision", "plugin", "build"):
            m[field] = "\U0001f680" * 64
        m["recovery"].update(rejected=[dict(state="damaged", reason="compression")] * 4,
                             rejected_truncated=True)
        self.write(m)
        shorten = clips.Clip.shorten
        sizes = []

        def checked(clip, result, build, multiplayer):
            before = len(clips.compact(result))
            shorten(clip, result, build, multiplayer)
            sizes.append(len(clips.compact(result)))
            self.assertLess(sizes[-1], before)

        # Halving can also remove exactly three ASCII bytes and add three dots.
        checked(clips.Clip(self.root, self.key), {"map": "\U0001f680abcd"}, True, False)
        with patch.object(clips.Clip, "shorten", checked):
            show = self.query("show", "--build")
        self.assertTrue(sizes)
        self.assertTrue(clips.fits(show, 1024))
        self.assertTrue(show["missing_end"])
        self.assertEqual(show["recovery"]["verified_through_s"], 24)

    def test_a_shortened_overview_keeps_the_warning(self):
        seen = set()
        for size, letter in ((4, "M"), (600, "M"), (1000, "M"), (400, "\u0428")):
            for note, network in (("", False), ("n" * 2000, True)):
                m, _ = self.crowded(letter * size, note, network)
                m["recovery"].update(rejected=[dict(state="damaged", reason="compression")] * 4, rejected_truncated=True)
                self.write(m)
                for hidden in ("", "diagnostics", "markers,keys,adapters", "peers,actions,diagnostics"):
                    grant = dict(revision="1", exclude=hidden, note=note)
                    (self.folder / "shared.json").write_text(json.dumps(grant))
                    for options in ([], ["--build"], *([["--multiplayer"]] if network and "peers" not in hidden else [])):
                        with self.subTest(size=size, letter=letter, note=len(note), hidden=hidden, options=options):
                            show = self.query("show", *options)
                            self.assertTrue(clips.fits(show, 1024 if "--build" in options and not network else 2048))
                            self.assertEqual((show["ended_early"], show["missing_end"]), ("interrupted", True))
                            self.assertEqual(show["recovery"]["verified_through_s"], 24)
                            self.assertIsNone(show["recovery"]["missing_duration_s"])
                            self.assertNotIn("PRIVATE", json.dumps(show))
                            self.assertFalse([t for t in hidden.split(",") if t and f'"{t}"' in json.dumps(show)])
                            if options == ["--build"]:
                                continue
                            rows = show["rows"]
                            self.assertTrue(1 <= len(rows) <= 5)
                            if "diagnostics" not in hidden:
                                self.assertEqual(rows[0]["id"], "e3")
                            seen.add(len(rows))
                            if size == 4 and not note and "shortened" not in show:
                                continue
                            self.assertTrue(show["shortened"])
                            command = show["follow_up"]
                            self.assertTrue(command.startswith(clips.own_command() + " clip read " + self.key + " --from "))
                            start = command.split(" --from ")[1]
                            found = {row["seq"] for row in self.pages("read", "--from", start, "--fields", "seq")}
                            whole = clips.Clip(self.root, self.key).last_evidence()["rows"]
                            self.assertLessEqual({int(row["id"][1:]) for row in whole}, found)
        self.assertIn(5, seen)
        self.assertGreater(len(seen), 1)

    def test_the_follow_up_runs_as_printed(self):
        import subprocess
        store = self.root / "PawnWire/Clips"
        self.folder = store / self.key
        self.crowded("M" * 200, "n" * 2000)
        self.grant("diagnostics")
        show = clips.Clip(store, self.key).show()
        done = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", show["follow_up"]],
                              cwd=Path(__file__).resolve().parents[1], env=dict(os.environ, LOCALAPPDATA=str(self.root)),
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("interrupted", done.stdout)
        self.assertIn(" seq=701 ", done.stdout)

    def test_only_a_recovered_overview_has_the_larger_limit(self):
        m, _ = self.crowded("M" * 200, "n" * 300, network=False)
        self.assertGreater(len(clips.render(self.query("show"), True)), 1100)
        self.assertTrue(clips.fits(self.query("show", "--build"), 1024))
        del m["recovery"], m["ended_early"]
        m.update(schema=4, save=24)
        self.write(m)
        self.assertTrue(clips.fits(self.query("show"), 1024))
        self.assertNotIn("follow_up", self.query("show"))

    def test_ambiguous_visible_event(self):
        recovered(self.folder, duplicate=True)
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            self.query("inspect", "--event", "e6")
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            self.query("show")
        self.grant("objects")
        self.assertEqual(self.query("inspect", "--event", "e6")["rows"][0]["track"], "markers")
        recovered(self.folder, origin=0, source="f9", press="verified", duplicate=True)
        with self.assertRaisesRegex(ValueError, "anchor"):
            self.query("read", "--at", "save")
