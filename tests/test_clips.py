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
