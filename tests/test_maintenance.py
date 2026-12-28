# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from cli import maintenance as m, pw

ROOT = Path(__file__).resolve().parents[1]


class Maintenance(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / ".pawnwire"
        self.cases = self.folder / "cases"
        self.cases.mkdir(parents=True)
        self.row = dict(name="demo.power", status="ok", kind="fact", version=1,
                        fields="x:number,y:number", query=True, watch=True, meaning="Power")
        self.catalog = dict(status="ok", adapters=[self.row])

    def impact(self, *args):
        opts = pw.parse(["adapter","impact","--root",str(self.root),*args])
        return pw.execute(Mock(side_effect=AssertionError), opts)

    def test_live_docs_are_project_scoped_and_read_only(self):
        descriptor = self.root / "Demo.uproject"
        descriptor.write_text("{}")
        location = dict(status="ok", project="Demo", project_file=str(descriptor))
        args = pw.parse(["--pid", "42", "--world", "abc", "adapters", "--docs"])
        def read():
            call = Mock(side_effect=[location, self.catalog])
            data = pw.execute(call, args)
            self.assertEqual([c.kwargs["expected_world"] for c in call.call_args_list], ["abc", "abc"])
            return data
        self.assertEqual(read()["schema"]["status"], "missing")
        self.assertEqual(list(self.folder.iterdir()), [self.cases])
        guide = self.folder / "gameplay.md"
        guide.write_text("How to use a tool", encoding="utf8")
        (self.folder / "adapter.md").write_text(pw.adapter_reference(self.catalog), encoding="utf8")
        data = read()
        self.assertEqual(data["schema"]["status"], "current")
        self.assertNotIn("guide", data)
        text = pw.render_result(42, data, args)
        self.assertIn("demo.power", text)
        self.assertNotIn("How to use a tool", text)
        self.assertEqual(len(data["schema"]["text"].splitlines()), 3)
        self.row["subject"] = True
        self.assertEqual(read()["schema"]["status"], "drift")
        (self.folder / "adapter.md").write_bytes(b"x"*65537)
        self.assertEqual(read()["schema"]["status"], "too_large")
        location["project"] = "Other"
        with self.assertRaisesRegex(ValueError, "descriptor"):
            read()

    def test_docs_no_working_directory_fallback(self):
        args = pw.parse(["adapters", "--docs"])
        with self.assertRaisesRegex(pw.WireError, "updated"):
            pw.execute(Mock(return_value=dict(status="unknown_op")), args)
        self.assertEqual(pw.execute(Mock(return_value=dict(status="denied")), args)["status"], "denied")

    def test_authored_guide_is_separate_from_schema(self):
        guide = self.folder / "gameplay.md"
        guide.write_text("Original instructions")
        call = Mock(return_value=self.catalog)
        cwd = Path.cwd()
        self.addCleanup(os.chdir, cwd)
        os.chdir(self.root)
        pw.execute(call, pw.parse(["adapters", "--reference"]))
        self.assertEqual(guide.read_text(), "Original instructions")
        pw.execute(call, pw.parse(["adapters", "--snapshot", "schema.json"]))
        guide.write_text("Revised instructions")
        for flags in ([], ["--baseline", "schema.json"]):
            self.assertEqual(pw.execute(call, pw.parse(["adapters", "--check", *flags]))["status"], "ok")
        (self.folder / "maintenance.json").write_text(json.dumps(dict(version=1, sources=[
            dict(paths=[".pawnwire/**"], capabilities=["demo.power"])])))
        self.assertEqual(self.impact("--changed", ".pawnwire/gameplay.md")["capabilities"], [])
        self.row["meaning"] = "Changed"
        self.assertEqual(pw.execute(call, pw.parse(["adapters", "--check"]))["status"], "adapter_drift")
        self.assertEqual(guide.read_text(), "Revised instructions")

    def test_compare(self):
        path = str(self.root / "baseline.json")
        call = Mock(return_value=self.catalog)
        snap = pw.parse(["adapters","--snapshot",path])
        check = pw.parse(["adapters","--check","--baseline",path])
        self.assertEqual(pw.execute(call,snap)["count"],1)
        with self.assertRaises(FileExistsError):
            pw.execute(call,snap)
        self.row.update(handle="volatile", fields="y:number,x:number")
        self.assertEqual(pw.execute(call,check)["status"],"ok")
        self.row.update(watch=False, query=False, binding="pawn//New", meaning="New power")
        changes = pw.execute(call,check)["changes"]
        self.assertEqual({r["field"] for r in changes},{"query","watch","binding","meaning"})
        self.row.update(name="demo.new", status="no_world")
        self.assertEqual({r["change"] for r in pw.execute(call,check)["changes"]},
                         {"removed","added","availability"})

    def test_compare_recording_and_multiplayer_flags(self):
        call = Mock(return_value=self.catalog)
        old, new = str(self.root / "old.json"), str(self.root / "new.json")
        check = lambda path: pw.execute(call, pw.parse(["adapters", "--check", "--baseline", path]))
        pw.execute(call, pw.parse(["adapters", "--snapshot", old]))
        self.row.update(capture="Full", multiplayer=False)
        self.assertEqual(check(old)["status"], "ok")    # A baseline from before the flags says nothing about them.
        pw.execute(call, pw.parse(["adapters", "--snapshot", new]))
        self.assertEqual(check(new)["status"], "ok")
        self.row.update(capture="None", multiplayer=True)
        self.assertEqual({(r["field"], r["before"], r["after"]) for r in check(new)["changes"]},
                         {("capture", "Full", "None"), ("multiplayer", False, True)})

    def test_valid_contract_can_still_fail_gameplay(self):
        path = str(self.root / "public.json")
        call = Mock(return_value=self.catalog)
        pw.execute(call, pw.parse(["adapters","--snapshot",path]))
        result = pw.execute(call, pw.parse(["adapters","--check","--baseline",path]))
        self.assertEqual(result["status"], "ok")
        case = self.cases / "power.pw.json"
        case.write_text(json.dumps(dict(version=1, steps=["bind before demo.power"],
                                        checks=[["before.x","==",10]])))
        self.assertEqual(self.impact("--capability","demo.power")["cases"],[".pawnwire/cases/power.pw.json#main"])
        def changed_game(op, **kw):
            if op == "describe":
                return dict(status="ok", project="Demo", map="Lab", target="p", adapters=[self.row],
                            capabilities=dict(batch=True,scenario=True), adapter_revision=1)
            if op == "submit":
                return dict(status="running")
            self.assertEqual(op,"collect")
            return dict(status="completed",cleanup=True,rows=[dict(step=1,cmd="adapter",fields={"x":5,"y":0})],
                        diagnostics=dict(script_error="",ensure=False,unscoped_error=False))
        result = pw.execute(changed_game, pw.parse(["case",str(case),"--output",str(self.root/"result.json")]))
        self.assertEqual(result["status"],"assertion_failed")
        self.assertEqual(result["first_failure"],"before.x")
        self.assertEqual(result["checks"][0]["verdict"],"FAIL")

    def test_passive(self):
        self.catalog["adapters"].extend([dict(self.row,name="a.event",kind="event",query=False),
                                        dict(self.row,name="a.other",args="x:number")])
        def call(op, **kw):
            if op == "adapters":
                return self.catalog
            self.assertEqual((op,kw["mode"]),("adapter","read"))
            if kw["name"]=="demo.power":
                return dict(status="probe_unavailable",reason="missing_property")
            self.assertEqual(kw["args"],{"x":1})
            return dict(status="ok")
        options = ["adapter","verify","a.event","demo.power","a.other","missing"]
        r = pw.execute(call,pw.parse(options))
        self.assertEqual(r["results"], {"a.event":"needs_case","demo.power":"missing_property",
                                        "a.other":"needs_arguments","missing":"missing"})
        r = pw.execute(call,pw.parse(options+["--args",'{"a.other":{"x":1}}']))
        self.assertEqual(r["results"]["a.other"],"ok")

    def test_variant_and_globs(self):
        (self.folder/"maintenance.json").write_text(json.dumps(dict(version=1,sources=[
            dict(paths=["**/Tide/**","**/Tide*"],capabilities=["lantern.tide"])])))
        case = dict(version=1, variants={"main":{}, "fog":{}},
                    steps=["wait .1", {"fog":"bind start lantern.tide"}])
        (self.cases/"bay.pw.json").write_text(json.dumps(case))
        for path in ["Tide/A.cpp","Source/Tide/Foo/B.cpp","Source/TideRenamed.inl","TideGauge.inl"]:
            self.assertEqual(self.impact("--changed",path)["cases"],[".pawnwire/cases/bay.pw.json#fog"])
        r = self.impact("--changed","Source/Unmapped.cpp","Notes.md","--audit")
        self.assertFalse(r["cases"])
        self.assertIn("Source/Unmapped.cpp",r["unknown"])
        self.assertIn("**/Tide*",r["unknown"])
        self.assertEqual(len(self.impact("--changed",".pawnwire/cases/bay.pw.json")["cases"]),2)

    def test_dependencies(self):
        doc = dict(version=1,requires=["setup","a.required"],
                   steps=["adapter read a.read","if_fact a.if x=true","do @a.action","end",
                          "expect a.ready x=true","sample a.flight","adapter wait a.hit","finish_series"],
                   checks=[["a.hit.id","==","$a.other.id"],["trace.status","==","OBSERVED"]])
        self.assertEqual(m.dependencies(doc,"main"),
                         {"a.required","a.read","a.if","a.action","a.ready","a.flight","a.hit","a.other"})

    def harbor(self):
        """An invented game: tide and lamp code, one single-variant case and one with three variants."""
        (self.folder/"maintenance.json").write_text(json.dumps(dict(version=1, sources=[
            dict(paths=["**/LanternBay/Private/Tide*"], capabilities=["lantern.tide", "lantern.buoy"]),
            dict(paths=["**/LanternBay/Private/Lamp*"], capabilities=["lantern.lamp"])])))
        self.write_case("harbor", dict(version=1, steps=["bind before lantern.tide", "wait .1"]))
        self.write_case("dusk", dict(version=1, variants={"calm":{}, "fog":{}, "storm":{}},
                                     steps=["wait .1", "expect lantern.lamp lit=true"]))

    def write_case(self, name, doc):
        text = doc if isinstance(doc, str) else json.dumps(doc)
        (self.cases/(name+".pw.json")).write_text(text)

    def ids(self, *cases):
        return [".pawnwire/cases/"+case for case in cases]

    def test_changed_file_selects_cases(self):
        self.harbor()
        self.assertEqual(self.impact("--changed","LanternBay/Private/TidePool.inl")["cases"],
                         self.ids("harbor.pw.json#main"))
        self.assertEqual(self.impact("--changed","Source/LanternBay/Private/LampFlicker.cpp")["cases"],
                         self.ids("dusk.pw.json#calm", "dusk.pw.json#fog", "dusk.pw.json#storm"))
        r = self.impact("--changed","docs/notes.md")
        self.assertEqual((r["capabilities"], r["cases"], r["unknown"]), ([], [], []))

    def test_direct_consumers(self):
        self.harbor()
        r = self.impact("--capability","lantern.tide","lantern.gull")
        self.assertEqual(r["cases"], self.ids("harbor.pw.json#main"))
        self.assertEqual(r["uncovered"], ["lantern.gull"])

    @patch.dict(os.environ, GIT_CONFIG_COUNT="0", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    def test_git(self):
        def git(*args):
            r = subprocess.run(["git",*args],cwd=self.root,capture_output=True)
            self.assertEqual(r.returncode,0,r.stderr)
        git("init")
        bindings=self.folder/"adapters"
        bindings.mkdir()
        old=bindings/"old.json"
        old.write_text('{"name":"game.old"}')
        case = self.cases / "steps.pw.json"
        doc = dict(version=1, variants={"main":{}, "wet":{}}, steps=["wait .2", {"wet":"key A"}])
        case.write_text(json.dumps(doc))
        duel = self.cases / "duel.pw.json"
        peers = dict(version=2, observe=[], phases=[dict(parallel=[dict(peer="@c1", steps=["wait .1"])])])
        duel.write_text(json.dumps(peers))
        torn = self.cases / "torn.pw.json"
        torn.write_text("{")
        (bindings/"bad.json").write_text("{")
        git("add","-f",".")
        git("-c","user.email=test@example.invalid","-c","user.name=test","commit","-m","baseline")
        doc["steps"][1]["wet"] = "key B"
        case.write_text(json.dumps(doc))
        self.assertEqual(self.impact("--since","HEAD")["cases"],[".pawnwire/cases/steps.pw.json#wet"])
        old.rename(bindings/"new.json")
        (bindings/"new.json").write_text('{"name":"game.new"}')
        self.assertEqual(self.impact("--since","HEAD")["capabilities"],["game.new","game.old"])
        self.assertIn(".pawnwire/adapters/old.json",self.impact("--changed",".pawnwire/adapters/old.json")["unknown"])
        peers["phases"][0]["parallel"][0]["steps"] = ["wait .2"]
        duel.write_text(json.dumps(peers))
        torn.write_text(json.dumps(dict(version=1, steps=["wait .1"])))
        (bindings/"bad.json").write_text("[]")
        r = self.impact("--since","HEAD")
        self.assertEqual(r["cases"], self.ids("duel.pw.json#main", "steps.pw.json#wet", "torn.pw.json#main"))
        self.assertIn(".pawnwire/cases/torn.pw.json prior revision unreadable", r["unknown"])
        self.assertIn(".pawnwire/adapters/bad.json unreadable", r["unknown"])

    @unittest.skipUnless(os.name == "nt", "needs Windows")
    def test_a_repository_from_someone_else_starts_no_program(self):
        env = {**{k: v for k, v in os.environ.items() if k.lower() != "nodefaultcurrentdirectoryinexepath"},
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
        git = lambda *args: subprocess.run(["git", *args], cwd=self.root, env=env, capture_output=True, check=True)
        git("init")
        (self.cases / "a.pw.json").write_text("{}")
        git("add", "-f", ".")
        git("-c", "user.email=test@example.invalid", "-c", "user.name=test", "commit", "-m", "baseline")
        (self.root / "hook.sh").write_text("#!/bin/sh\ntouch started\n", newline="\n")
        git("config", "core.fsmonitor", "./hook.sh")
        impact = lambda: subprocess.run([sys.executable, str(ROOT / "cli/pw.py"), "adapter", "impact", "--since", "HEAD",
                                         "--root", str(self.root)], cwd=self.root, env=env, capture_output=True, text=True, timeout=60)
        wanted = impact()
        self.assertFalse((self.root / "started").exists(), "core.fsmonitor of the repository was started")
        (self.root / "git.exe").write_bytes(Path(os.environ["SystemRoot"], "System32/whoami.exe").read_bytes())
        found = impact()
        self.assertEqual((found.returncode, found.stderr), (wanted.returncode, wanted.stderr), "git.exe of the folder was started")
        self.assertIn('"status"', found.stdout)

    def test_reports_in_snapshot(self):
        reports = [dict(name="lantern.log", kind="actor_report", access="read_only", capture="Full",
                        actor_class="Harbor", command="inspect HANDLE --report lantern.log")]
        self.row["binding"] = "player_state//Score"
        state = dict(status="ok", report_descriptors=reports)
        def call(op, **kw):
            return json.loads(json.dumps(self.catalog if op == "adapters" else state))
        path = self.root / "baseline.json"
        r = pw.execute(call, pw.parse(["adapters","--snapshot",str(path)]))
        self.assertEqual((r["count"], r["reports"], r["report_count"]), (1, "recorded", 1))
        check = pw.parse(["adapters","--check","--baseline",str(path)])
        clean = pw.execute(call, check)
        self.assertEqual((clean["status"], clean["reports"], clean["changes"]), ("ok", "compared", []))

        def planted(target, **change):
            old = dict(target)
            target.update(change)
            result = pw.execute(call, check)
            target.clear()
            target.update(old)
            self.assertEqual(result["status"], "adapter_drift")
            return [(c["name"], c["change"], c.get("field"), c.get("surface")) for c in result["changes"]]

        report = reports[0]
        self.assertEqual(planted(report, name="lantern.journal"),
                         [("lantern.journal","added",None,"report"), ("lantern.log","removed",None,"report")])
        self.assertEqual(planted(report, actor_class="Dock"),
                         [("lantern.log","signature","actor_class","report")])
        self.assertEqual(planted(report, capture=None), [("lantern.log","signature","capture","report")])
        self.assertEqual(planted(self.row, binding="player_state//Points"),
                         [("demo.power","binding","binding",None)])
        self.assertEqual(planted(self.row, fields="x:number"), [("demo.power","signature","fields",None)])
        del reports[0]
        self.assertEqual(pw.execute(call, check)["changes"],
                         [dict(name="lantern.log", change="removed", surface="report")])

        # A host that sends no report list cannot show that a report was removed.
        del state["report_descriptors"]
        r = pw.execute(call, check)
        self.assertEqual((r["status"], r["reports"], r["changes"]), ("unverified", "not_covered", []))
        r = pw.execute(call, pw.parse(["adapters","--snapshot",str(self.root/"bare.json")]))
        self.assertEqual(r["reports"], "not_covered")
        # A baseline without reports stays valid on a host that has them.
        state["report_descriptors"] = [report]
        r = pw.execute(call, pw.parse(["adapters","--check","--baseline",str(self.root/"bare.json")]))
        self.assertEqual((r["status"], r["reports"], r["reports_reason"]),
                         ("ok", "not_covered", "the baseline records none"))

    def test_comparison_that_did_not_happen_is_not_ok(self):
        report = dict(name="lantern.log", kind="actor_report", access="read_only")
        state = listed = dict(status="ok", report_descriptors=[report])
        def call(op, **kw):
            return dict(self.catalog if op == "adapters" else state)
        path, other = self.root / "baseline.json", self.root / "none.json"
        pw.execute(call, pw.parse(["adapters","--snapshot",str(path)]))
        check = pw.parse(["adapters","--check","--baseline",str(path)])

        # A describe that failed is not a host without reports.
        for failure in ("timeout", "access_denied", "denied"):
            state = dict(status=failure, reason="no answer")
            self.assertEqual(pw.execute(call, check), state)
            self.assertEqual(pw.execute(call, pw.parse(["adapters","--snapshot",str(other)])), state)
            self.assertFalse(other.exists())
        # A healthy single-player host without a usable world still lists its reports.
        for status in ("no_play_world", "requires_single_player", "requires_one_local_player", "no_viewport"):
            state = dict(listed, status=status)
            r = pw.execute(call, check)
            self.assertEqual((r["status"], r["reports"]), ("ok", "compared"))
        # A healthy host that sends no list: multiplayer PIE or an older plugin.
        for state in (dict(status="ok", multiplayer_pie=True), dict(status="ok")):
            r = pw.execute(call, check)
            self.assertEqual((r["status"], r["reports"]), ("unverified", "not_covered"))
        # A baseline that lists no report has nothing left to compare.
        empty = self.root / "empty.json"
        empty.write_text(json.dumps(dict(json.loads(path.read_text()), reports={})))
        r = pw.execute(call, pw.parse(["adapters","--check","--baseline",str(empty)]))
        self.assertEqual((r["status"], r["reports"]), ("ok", "not_covered"))
        self.row["meaning"] = "Changed"
        self.assertEqual(pw.execute(call, check)["status"], "adapter_drift")

        # The command line exits 1 when the reports were not compared.
        self.row["meaning"] = "Power"
        argv = ["pw", "--pid", "42", "adapters", "--check", "--baseline", str(path)]
        output = io.StringIO()
        with patch.dict(os.environ, PAWNWIRE_OUTPUT_DIR=str(self.root), LOCALAPPDATA=str(self.root),
                        PAWNWIRE_WORLD=""), \
                patch.object(pw, "select", return_value=(42, "pipe", "ticket")), \
                patch.object(pw, "connect", return_value=nullcontext(None)), \
                patch.object(pw, "request", lambda link, ticket, op, **kw: call(op)), \
                patch.object(sys, "argv", argv), redirect_stdout(output), redirect_stderr(io.StringIO()):
            self.assertEqual(pw.main(), 1)
        self.assertIn("unverified", output.getvalue())

    def test_state_paths_and_reports_are_names(self):
        self.assertEqual(m.dependencies(dict(version=1, steps=[
            "state ps:Score gs:MatchState", "expect ps:Lives=1 within=2", "expect 'gs:Round > 1'",
            "bind held pawn:Held", "sample pawn:Health pawn:Ammo", "until actor(BP_Door_C):bOpen=true",
            "until --field pc:Ready --op eq --value true", "do IA_Fire --until 'pawn:Heat<50'",
            "until speed<5", "observe --actor t1 --include report --report lantern.log"],
            checks=[["held","!=","none"]]), "main"),
            {"ps:Score","gs:MatchState","ps:Lives","gs:Round","pawn:Held","pawn:Health","pawn:Ammo",
             "actor(BP_Door_C):bOpen","pc:Ready","pawn:Heat","lantern.log"})
        self.assertEqual(m.dependencies(dict(version=2,
            observe=[dict(id="a", peer="@s", event="lantern.lit"),
                     dict(id="b", peer="@s", motion="pawn(@c1)")],
            checks=[dict(id="c", path="@c1/ps(@c2):Score", changes=True),
                    dict(id="d", path="pawn(@c2):Health", agree=["@s","@c1"]),
                    dict(id="e", before="a", then="b")],
            phases=[dict(parallel=[dict(peer="@c1",
                steps=["do IA_Fire --tap", "until '@s/gs:Phase=2' within=3"])])]), "main"),
            {"lantern.lit","ps:Score","pawn:Health","gs:Phase"})

    def test_source_group_lists_state_path(self):
        (self.folder/"maintenance.json").write_text(json.dumps(dict(version=1, sources=[
            dict(paths=["Source/**/Score.cpp"], capabilities=["@c1/ps(@c2):Score"])])))
        self.write_case("win", dict(version=1, steps=["expect ps:Score=1 within=2"]))
        self.write_case("read", dict(version=1, steps=["state ps:Score"]))
        self.write_case("other", dict(version=1, steps=["state ps:Lives"]))
        r = self.impact("--changed","Source/LanternBay/Score.cpp")
        self.assertEqual(r["cases"], self.ids("read.pw.json#main", "win.pw.json#main"))
        self.assertEqual((r["capabilities"], r["uncovered"]), (["@c1/ps(@c2):Score"], []))
        r = self.impact("--capability","@s/ps(@c1):Score")
        self.assertEqual((r["capabilities"], r["cases"]),
                         (["@s/ps(@c1):Score"], self.ids("read.pw.json#main", "win.pw.json#main")))

    def test_state_paths_ignore_letter_case(self):
        (self.folder/"maintenance.json").write_text(json.dumps(dict(version=1, sources=[
            dict(paths=["Source/**/Score.cpp"], capabilities=["PS:score", "lantern.tide"])])))
        self.write_case("win", dict(version=1, steps=["expect ps:Score=1"]))
        self.write_case("door", dict(version=1, steps=["state actor(bp_door_c)#Tag:Door.Open Pawn/Lamp:lit"]))
        self.write_case("tide", dict(version=1, steps=["bind a Lantern.Tide"]))
        r = self.impact("--changed","Source/Score.cpp")
        self.assertEqual(r["cases"], self.ids("win.pw.json#main"))
        # Adapter and report names stay exact, and output keeps what was written.
        self.assertEqual((r["capabilities"], r["uncovered"]), (["PS:score","lantern.tide"], ["lantern.tide"]))
        self.assertEqual(sorted(r["reasons"]), r["capabilities"])
        for name in ("actor(BP_Door_C)#tag:door.open", "PAWN/lamp:Lit"):
            r = self.impact("--capability",name)
            self.assertEqual((r["capabilities"], r["cases"], r["uncovered"]),
                             ([name], self.ids("door.pw.json#main"), []))
        # The user's spelling and the group's are one name.
        r = self.impact("--capability","ps:SCORE")
        self.assertEqual((r["capabilities"], r["cases"]), (["ps:SCORE"], self.ids("win.pw.json#main")))

    def test_listed_parent_path_covers_its_parts(self):
        (self.folder/"maintenance.json").write_text(json.dumps(dict(version=1, sources=[
            dict(paths=["Source/**/Items.cpp"], capabilities=["ps:Items", "lantern.tide"])])))
        self.write_case("first", dict(version=1, steps=["expect PS:items[0].Count>0"]))
        self.write_case("count", dict(version=1, steps=["state ps:Items.num"]))
        self.write_case("max", dict(version=1, steps=["state ps:ItemsMax"]))
        self.write_case("child", dict(version=1, steps=["bind a lantern.tide.low"]))
        r = self.impact("--changed","Source/Items.cpp")
        self.assertEqual(r["cases"], self.ids("count.pw.json#main", "first.pw.json#main"))
        # Only a state path covers parts. An adapter name stays exact.
        self.assertEqual((r["capabilities"], r["uncovered"]), (["lantern.tide","ps:Items"], ["lantern.tide"]))
        # A listed part is not reached by a case that reads the whole.
        self.write_case("whole", dict(version=1, steps=["state ps:Slots"]))
        r = self.impact("--capability","ps:Slots[0]")
        self.assertEqual((r["cases"], r["uncovered"]), ([], ["ps:Slots[0]"]))

    def test_listed_object_covers_its_paths(self):
        (self.folder/"maintenance.json").write_text(json.dumps(dict(version=1, sources=[
            dict(paths=["Source/**/Door.cpp"], capabilities=["actor(BP_Door_C)"])])))
        self.write_case("open", dict(version=1, steps=["expect Actor(bp_door_c):Open=true"]))
        self.write_case("there", dict(version=1, steps=["state actor(BP_Door_C)#exists actor(BP_Door_C)#tag:Door"]))
        self.write_case("way", dict(version=1,
                                    steps=["state actor(BP_Doorway_C):Open actor(BP_Doorway_C)/Hinge:Angle"]))
        self.write_case("hinge", dict(version=1, steps=["state actor(BP_Door_C)/Hinge:Open"]))
        self.write_case("pin", dict(version=1, steps=["state Actor(bp_door_c)/Hinge#exists pawn/Mesh:Visible"]))
        self.write_case("held", dict(version=1, steps=["bind a gi", "state pawn:Health pawnx:Health"]))
        self.write_case("rest", dict(version=1,
                                     steps=["state pc:A ps#attr:B gs:C gm:D gi:E t0123abcd-7:F"]))
        r = self.impact("--changed","Source/Door.cpp")
        door = ["hinge.pw.json#main", "open.pw.json#main", "pin.pw.json#main", "there.pw.json#main"]
        self.assertEqual(r["cases"], self.ids(*door))
        self.assertEqual((r["capabilities"], r["uncovered"]), (["actor(BP_Door_C)"], []))
        for name, cases in [("ACTOR(bp_door_c)", ["hinge","open","pin","there"]), ("pawn(@c2)", ["held","pin"]),
                            ("@s/PAWN", ["held","pin"]), ("pc", ["rest"]), ("ps(@c1)", ["rest"]), ("gs", ["rest"]),
                            ("gm", ["rest"]), ("t0123abcd-7", ["rest"]), ("gi", ["held","rest"])]:
            with self.subTest(name=name):
                r = self.impact("--capability",name)
                self.assertEqual((r["cases"], r["uncovered"]),
                                 (self.ids(*[c+".pw.json#main" for c in cases]), []))
        # The adapter named gi still matches when no case reads the subject.
        (self.cases/"rest.pw.json").unlink()
        self.assertEqual(self.impact("--capability","gi")["cases"], self.ids("held.pw.json#main"))
        # A listed path does not reach a case that reads something else of the object.
        r = self.impact("--capability","actor(BP_Door_C):Open")
        self.assertEqual(r["cases"], self.ids("open.pw.json#main"))

    def test_broken_cases_do_not_stop_the_rest(self):
        self.harbor()
        self.write_case("duel", dict(version=2, mode="verify",
            observe=[dict(id="hit", peer="@s", event="lantern.tide")],
            phases=[dict(parallel=[dict(peer="@c1", steps=["wait .1"])])]))
        self.write_case("torn", "{")
        self.write_case("list", "[]")
        self.write_case("later", dict(version=3, steps=["wait .1"]))
        self.write_case("half", dict(version=1, variants={"good":{}, "bad":{}},
                                     steps=[{"good":"bind a lantern.tide", "bad":"expect"}]))
        r = self.impact("--changed","LanternBay/Private/TidePool.inl")
        self.assertEqual(r["cases"], self.ids("duel.pw.json#main", "half.pw.json#good", "harbor.pw.json#main"))
        self.assertEqual([u.split(" unreadable")[0] for u in r["unknown"]],
                         self.ids("half.pw.json#bad", "later.pw.json#main", "list.pw.json", "torn.pw.json"))
        self.assertIn("unknown case version", r["unknown"][1])
        self.assertEqual(self.impact("--changed",".pawnwire/cases/duel.pw.json")["cases"],
                         self.ids("duel.pw.json#main"))

    def test_no_configuration(self):
        self.assertFalse(self.impact("--changed","docs/readme.md")["cases"])
        with self.assertRaises(ValueError):
            self.impact("--changed","../other.cpp")
