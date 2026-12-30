# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Frozen bridge replies and the external Python example. No editor needed."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from cli import pw
from tests.test_fewer_steps import STATE


class ValuePlans(unittest.TestCase):
    def test_lab_capability_absent_disabled_and_disconnected(self):
        for step in ("hold", "resume", "setup set pawn:HP 10", "setup invoke pawn PawnWireLab_Ping"):
            for extra, code, advice in (({}, "lab_unavailable", "Update the PawnWire plugin"),
                                        (dict(lab=False), "lab_disabled", "Play and control, then Lab mode")):
                caps = dict(STATE["capabilities"], scenario=True, setup=True, **extra)
                call = Mock(return_value=dict(STATE, capabilities=caps))
                with self.subTest(step=step, code=code), self.assertRaisesRegex(pw.WireError, code) as caught:
                    pw.execute(call, pw.parse(["plan", step]))
                self.assertIn(advice, caught.exception.details["fix"])
                call.assert_called_once_with("describe")
            call = Mock(return_value=dict(status="disconnected"))
            result = pw.execute(call, pw.parse(["plan", step]))
            self.assertEqual(result, dict(status="disconnected"))
            call.assert_called_once_with("describe")

    def test_typed_capability(self):
        for value in (True, False, 1, 1.25):
            caps = dict(STATE["capabilities"], scenario=True, lab=True, set=True)
            call = Mock(side_effect=[dict(STATE, capabilities=caps), dict(status="running"), dict(status="completed", rows=[])])
            pw.execute(call, pw.parse(["plan", f'setup set "t1:Current HP" {json.dumps(value)}']))
            self.assertEqual(call.call_args_list[1].kwargs["steps"],
                             [dict(cmd="setup", operation="set", args=dict(path="t1:Current HP", value=value))])
        for lab in (False, True):
            call = Mock(return_value=dict(STATE, capabilities=dict(STATE["capabilities"], scenario=True, setup=True, lab=lab)))
            with self.assertRaisesRegex(pw.WireError, "updated setup" if lab else "lab_disabled"):
                pw.execute(call, pw.parse(["plan", "setup set pawn:HP 1"]))
            call.assert_called_once_with("describe")

    def test_invalid_set(self):
        for tail in ("pawn:HP nan", "pawn:HP null", "pawn:HP 1e999", "pawn:HP 1e-999", "pawn:HP 9007199254740993",
                     "pawn:HP []", "pawn:HP 1 --optional", "pawn:HP 1 2", "pawn:HP.X 2", "pawn/A/B:X 2"):
            call = Mock()
            with self.assertRaises((pw.WireError, ValueError)):
                pw.execute(call, pw.parse(["plan", "setup set " + tail]))
            call.assert_not_called()


class ActionPlans(unittest.TestCase):
    def test_invoke_is_distinct_and_requires_updated_lab(self):
        program = "setup invoke t1 PawnWireLab_Add Amount=2 Enabled=true Scale=1.5"
        for lab, invoke in ((False, True), (True, False)):
            caps = dict(STATE["capabilities"], scenario=True, setup=True, lab=lab, invoke=invoke)
            call = Mock(return_value=dict(STATE, capabilities=caps))
            with self.assertRaisesRegex(pw.WireError, "updated setup invoke" if lab else "lab_disabled"):
                pw.execute(call, pw.parse(["plan", program]))
            call.assert_called_once_with("describe")
        caps = dict(STATE["capabilities"], scenario=True, lab=True, invoke=True)
        call = Mock(side_effect=[dict(STATE, capabilities=caps), dict(status="running"), dict(status="completed", rows=[])])
        pw.execute(call, pw.parse(["plan", program]))
        self.assertEqual(call.call_args_list[1].kwargs["steps"], [dict(cmd="setup", operation="invoke",
            args=dict(subject="t1", action="PawnWireLab_Add", inputs=dict(Amount=2, Enabled=True, Scale=1.5)))])

    def test_invalid_invoke(self):
        for tail in ("", "pawn", "pawn Destroy", "pawn PawnWireLab_", "pawn/X PawnWireLab_Add",
                     "pawn PawnWireLab_Add A=1 A=2", "pawn PawnWireLab_Add A=1 a=2", "pawn PawnWireLab_Add --optional",
                     "pawn PawnWireLab_Add A=1e999", "pawn PawnWireLab_Add A=1e-999",
                     "pawn PawnWireLab_Add A=null", "pawn PawnWireLab_Add A=[]",
                     "pawn PawnWireLab_Add A=0 B=0 C=0 D=0 E=0 F=0 G=0 H=0 I=0"):
            call = Mock()
            with self.subTest(tail=tail), self.assertRaises((ValueError, pw.WireError)):
                pw.execute(call, pw.parse(["plan", "setup invoke " + tail]))
            call.assert_not_called()


class PausePlans(unittest.TestCase):
    def test_long_pause_allows_only_the_resumed_tick_at_the_marker(self):
        from tests.lab_trial import check_long_pause

        markers = [("pause", 1, 42, 3), ("resume", 181.5, 43, 3.016)]
        before = dict(t=.98, tick=42, sim=3)
        after = dict(t=181.49, tick=43, sim=3.016)
        check_long_pause(markers, [before, after])
        check_long_pause([markers[0], ("resume", 181.4, 42, 3)], [before, after])
        for bad in ([before, dict(after, t=90)], [before, dict(after, sim=3.5)],
                    [before, dict(t=75, tick=44, sim=4), after]):
            with self.assertRaises(AssertionError):
                check_long_pause(markers, bad)

    def test_controls_are_distinct_engine_operations(self):
        state = dict(STATE, capabilities=dict(STATE["capabilities"], scenario=True, lab=True, hold=True, resume=True))
        for program in ("hold", "resume", "resume; key Q; hold"):
            call = Mock(side_effect=[state, dict(status="running"), dict(status="completed", rows=[])])
            pw.execute(call, pw.parse(["plan", program]))
            self.assertEqual([c.args[0] for c in call.call_args_list], ["describe", "submit", "collect"])
            sent = call.call_args_list[1].kwargs
            self.assertEqual(sent["test"], "batch")
            for word, step in zip(program.split("; "), sent["steps"], strict=True):
                if word in ("hold", "resume"):
                    self.assertEqual(step, dict(cmd="setup", operation=word, args={}))

    def test_legacy_and_partial_hosts_never_receive_controls(self):
        for lab in (False, True):
            for program in ("hold", "resume", "resume; hold"):
                caps = dict(STATE["capabilities"], setup=True, legacy_setup=True, scenario=True, lab=lab)
                call = Mock(return_value=dict(STATE, capabilities=caps))
                with self.assertRaisesRegex(pw.WireError, "updated hold" if lab else "lab_disabled"):
                    pw.execute(call, pw.parse(["plan", program]))
                call.assert_called_once_with("describe")

    def test_bad_controls_never_contact_host(self):
        for program in ("hold; key Q", "key Q; resume", "hold; hold", "repeat 1 hold", "repeat 2 resume",
                        "hold --optional", "resume --optional", "hold x", "setup hold", "setup resume",
                        "resume; if changed; key Q; end", "if_fact test.x n=1; hold; end"):
            with self.subTest(program=program):
                call = Mock()
                with self.assertRaises((pw.WireError, ValueError)):
                    pw.execute(call, pw.parse(["plan", program]))
                call.assert_not_called()
        for word in ("hold", "resume", "setup hold", "setup resume"):
            with self.assertRaises(ValueError):
                pw.scenarios.expand(dict(version=1, steps=[word]), "main")
        with self.assertRaises(pw.WireError):
            pw.execute(Mock(), pw.parse(["plan", "--client", "hold"]))


class Receipts(unittest.TestCase):
    def test_case_rows_cannot_contradict_clean_header(self):
        state = dict(STATE, project="Demo", map="Lab", adapter_revision=1,
                     capabilities=dict(STATE["capabilities"], scenario=True, batch=True, lab=False))
        header = dict(status="completed", id="1"*32, inherited_modified=False, after_input=False,
                      cleanup=True, diagnostics=dict(script_error="", ensure=False, unscoped_error=False))
        dirty = dict(modified=True, setup="fixture")
        unknown = dict(history_unknown=True)
        for paged in (True, False):
            for stamps, extra, value, verdict in (
                    ({}, {}, 1, "PASS"),
                    (dirty, {}, 1, "INCONCLUSIVE"),
                    (dict(modified=True), {}, 1, "INCONCLUSIVE"),
                    (dict(setup="fixture"), {}, 1, "INCONCLUSIVE"),
                    (unknown, {}, 1, "INCONCLUSIVE"),
                    (dirty, dict(dirty, inherited_modified=True), 1, "PASS"),
                    (unknown, unknown, 1, "PASS"),
                    (dirty, {}, 0, "FAIL"),
                    (unknown, {}, 0, "FAIL")):
                with self.subTest(paged=paged, stamps=stamps, extra=extra, value=value), tempfile.TemporaryDirectory() as d:
                    case, receipt = Path(d)/"sample.pw.json", Path(d)/"out.json"
                    case.write_text(json.dumps(dict(version=1, steps=["read p1 pos", "bind start game.fact"],
                                                    checks=[["start.x", "==", 1]])))
                    rows = [dict(step=1, cmd="read", status="ok", **stamps),
                            dict(step=2, cmd="bind", status="ok", fields=dict(x=value))]
                    batch = header | extra | (dict(row_count=2) if paged else dict(rows=rows))
                    call = Mock(side_effect=[state, dict(status="running"), batch, *rows])
                    brief = pw.execute(call, pw.parse(["case", str(case), "--output", str(receipt)]))
                    pages = [c.kwargs["row"] for c in call.call_args_list if "row" in c.kwargs]
                    self.assertEqual(pages, [0, 1] if paged else [])
                    saved = json.loads(receipt.read_text())
                    self.assertEqual(saved["rows"], rows)
                    for result in (brief, saved):
                        self.assertEqual((result["verdict"], result["clean_pass"]), (verdict, not stamps))
                        if verdict == "FAIL":
                            self.assertEqual(result["first_failure"], "start.x")

    FACE = dict(step=1, cmd="setup", status="ok", operation="face", tick=41, modified=True)
    KEY = dict(step=2, cmd="key", status="delivered")
    BEFORE = dict(status="completed", modified=True, setup="fixture", inherited_modified=False,
                  first_input=dict(step=2, tick=43, cmd="key"),
                  last_intervention=dict(step=1, tick=41, operation="face"), after_input=False)

    def test_submit_save_and_collect_paged_snapshot(self):
        state = dict(STATE, fixtures=dict(revision=2),
                     capabilities=dict(STATE["capabilities"], scenario=True, setup=True, lab=True))
        rows = [self.FACE, self.KEY]
        batch = "1" * 32
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "saved.json"
            args = pw.parse(["plan", "setup face pitch=0; key J", "--save", str(path)])
            call = Mock(side_effect=[state, dict(status="running"), dict(self.BEFORE, id=batch, row_count=2), *rows])
            result = pw.execute(call, args)
            self.assertEqual([c.args[0] for c in call.call_args_list],
                             ["describe", "submit", "collect", "collect", "collect"])
            pw.persist(args, result, path)
            saved = json.loads(path.read_text())
            self.assertEqual(saved["rows"], rows)
            for page in (dict(row_count=2), dict(rows=rows)):
                collect = pw.parse(["collect", batch])
                transport = Mock(side_effect=[dict(self.BEFORE, id=batch, **page), *rows])
                again = pw.execute(transport, collect)
                self.assertEqual(again, saved)
                text = pw.live_output(7, again, collect)
                for token in ("inherited_modified=0", "first_input={step=2 tick=43 cmd=key}",
                              "last_intervention={step=1 tick=41 operation=face}", "after_input=0",
                              "operation=face status=ok tick=41"):
                    self.assertIn(token, text)
                self.assertEqual(json.loads(pw.live_output(7, again, pw.parse(["collect", batch, "--json"]))),
                                 dict(saved, pid=7))

    def test_bad_page_stops_and_no_dispatch_is_invented(self):
        with self.assertRaisesRegex(pw.WireError, "receipt_row_unavailable"):
            pw.expand_receipt(Mock(return_value=self.KEY), dict(self.BEFORE, row_count=1, id="1"*32))
        failure = dict(status="target_changed", modified=True, setup="fixture", inherited_modified=True,
                       last_intervention=dict(step=1, tick=33, operation="call"), after_input=False,
                       rows=[dict(self.FACE, status="target_changed", operation="call", tick=33)])
        text = pw.live_output(1, failure, pw.parse(["plan", "setup call game.action"]))
        self.assertIn("operation=call status=target_changed tick=33", text)
        self.assertNotIn("first_input", text)
        self.assertIn("inherited_modified=1", text)

    def test_disabled_setup_preserves_code_and_names_both_grants(self):
        state = dict(STATE, capabilities=dict(STATE["capabilities"], scenario=True, setup=False))
        with self.assertRaisesRegex(pw.WireError, "^setup_disabled$") as caught:
            pw.execute(Mock(return_value=state), pw.parse(["plan", "setup face pitch=0"]))
        for option in ("Lab mode", "-PawnWireSetup"):
            self.assertIn(option, caught.exception.details["fix"])


ROOT = Path(__file__).resolve().parents[1]


class CombatRecipe(unittest.TestCase):
    def test_relative_placement_requires_stationary_enemy_and_same_identity(self):
        from examples.combat import reproduce

        actor = dict(name="BP_CombatEnemy_C_0", handle="t1", **{"class": "BP_CombatEnemy_C"})
        obj = dict(world="W", object=actor["name"], uid=1, lifetime=2, pos=[2790, 1750, 300],
                   velocity=[0, 0, 0], **{"class": actor["class"]})
        first = dict(actors=[actor], truncated=False)
        second = dict(actors=[dict(actor, handle="t2", cm=105, yaw=0)], truncated=False)
        start = dict(rows=[{}, {}, dict(actual=[150, 1750, 443], target="P1"), {}, dict(target="P1")],
                     inherited_modified=False)
        place = dict(actual=[2685, 1750, 310], target="P2")
        finish = dict(rows=[{}, {}, place, dict(place, look=[1, 0, 0])], inherited_modified=True)
        with tempfile.TemporaryDirectory() as temp:
            case = Mock(side_effect=[start, finish])
            run = Mock(side_effect=[first, obj, second, obj])
            pose, seen = reproduce.relative_setup(run, case, Path(temp), "W", "P0")
            self.assertEqual((pose["target"], seen), ("P2", second))
            self.assertEqual(case.call_args.args[1]["steps"][2], "setup place x=2685 y=1750 z=310 yaw=0 pitch=0")
            self.assertEqual(case.call_args.args[2], "P1")
            for bad in (dict(first, actors=[]), dict(first, truncated=True), dict(first, actors=[actor, actor])):
                with self.assertRaises(ValueError):
                    reproduce.relative_setup(Mock(return_value=bad), Mock(return_value=start), Path(temp), "W", "P0")
            for change in (dict(pos=[float("nan"), 1750, 300]), dict(pos=[0, 0, 0]), dict(velocity=[1, 0, 0])):
                with self.assertRaises(ValueError):
                    reproduce.relative_setup(Mock(side_effect=[first, obj | change]), Mock(return_value=start),
                                             Path(temp), "W", "P0")
            for change in (dict(uid=3), dict(lifetime=4), dict(world="wrong")):
                with self.assertRaises(ValueError):
                    reproduce.relative_setup(Mock(side_effect=[first, obj, second, obj | change]),
                                             Mock(side_effect=[start, finish]), Path(temp), "W", "P0")

    def test_installed_shell_timeout_reaps_actual_client_without_replay(self):
        from examples.combat import reproduce

        def encounter(run, world, *, relative=False):
            run("describe")
            return dict(name="enemy", handle="t1"), dict(first_input={}, rows=[dict(adapter=dict(tick=7))] * 9)

        popen = subprocess.Popen
        for hang in (True, False):
            with self.subTest(hang=hang), tempfile.TemporaryDirectory(prefix="Combat project ") as folder:
                root = Path(folder)
                entry = root / "Plugins/PawnWire/CLI/cli/pw.py"
                entry.parent.mkdir(parents=True)
                entry.write_text("""import json, os, sys, time
for line in sys.stdin:
    with open('calls.txt', 'a') as log:
        print(json.dumps([os.getpid(), sys.argv[1:], line]), file=log)
    if os.path.exists('hang'):
        time.sleep(10)
    print(json.dumps(dict(pid=42, world='W', status='ok')), flush=True)
""")
                if hang:
                    (root / "hang").touch()
                children = []

                def launch(*args, **kwargs):
                    child = popen(*args, cwd=root, **kwargs)
                    children.append(child)
                    return child

                with patch.object(subprocess, "Popen", launch), patch.object(reproduce, "encounter", encounter), \
                        patch("builtins.print") as output:
                    if hang:
                        with self.assertRaisesRegex(ValueError, "command timed out"):
                            reproduce.reproduce(42, "W", timeout=1)
                        output.assert_not_called()
                    else:
                        reproduce.reproduce(42, "W")
                        output.assert_called_once()
                child, = children
                self.assertIsNotNone(child.returncode)
                self.assertEqual(child.returncode != 0, hang)
                self.assertEqual(json.loads((root / "calls.txt").read_text()),
                                 [child.pid, ["--pid", "42", "--world", "W", "shell"], "describe --json\n"])

    def test_combat_control_timeout_reaps_client_without_replay(self):
        from tests.lab_live import combat_client, combat_reply

        with tempfile.TemporaryDirectory(prefix="Lab controls ") as folder:
            root = Path(folder)
            args = combat_client(root, 42, "W") + ["shell"]
            entry = Path(args[1])
            entry.parent.mkdir(parents=True)
            entry.write_text("import sys, time\n"
                             "with open('calls.txt', 'a') as log: log.write(input() + '\\n')\n"
                             "time.sleep(10)\n")
            with subprocess.Popen(args, cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True) as shell:
                with self.assertRaises(subprocess.TimeoutExpired):
                    combat_reply(shell, ["case", "fault"], timeout=1)
                self.assertIsNotNone(shell.poll())
                self.assertNotEqual(shell.returncode, 0)
            self.assertEqual((root / "calls.txt").read_text().splitlines(), ["case fault"])

    def test_activation_and_identity(self):
        from examples.combat import reproduce

        actor = dict(handle="t1-2", name="BP_CombatEnemy_C_0", **{"class": "BP_CombatEnemy_C"}, cm=140, yaw=-1)
        good = dict(actors=[actor], truncated=False)
        self.assertEqual(reproduce.enemy(good), actor)
        for change in (dict(actors=[]), dict(actors=[actor, actor]), dict(truncated=True), dict(origin="camera"),
                       *(dict(actors=[dict(actor, **bad)]) for bad in
                         ({"class": "Other"}, dict(yaw=90), dict(cm=500), dict(name="Other"),
                          dict(handle='t1"; key Q; "')))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                reproduce.enemy(good | change)
        original = json.loads((ROOT / "examples/combat/hit.pw.json").read_text())
        prep, attack = reproduce.prepare_case(), reproduce.attack_case(actor)
        self.assertEqual(prep["steps"][2:5], original["steps"][1:4])
        self.assertEqual(prep["allow_errors"], original["allow_errors"])
        for check in original["checks"]:
            self.assertIn(check, attack["checks"])
        self.assertEqual([s for s in attack["steps"] if s.startswith("do ")], ["do IA_ComboAttack --tap"])
        self.assertEqual(attack["steps"][3], 'setup set "t1-2:Current HP" 10')
        for doc in (prep, attack):
            self.assertEqual(pw.execute(None, pw.parse(["plan", "; ".join(doc["steps"]), "--validate"]))["status"], "ok")

    def test_hit_requires_dispatch_and_same_victim(self):
        from examples.combat import reproduce

        actor = dict(handle="t1", name="BP_CombatEnemy_C_0")
        hit = dict(by_player=True, to_player=False, damage=1, victim=actor["name"], hit=1)
        event = dict(world="W", name="combat.hit", role="standalone", tick=10, fields=hit)
        path = "t1:Current HP"
        rows = [{} for _ in range(11)]
        rows[3] = dict(path=path, before=5, direct=True, requested=10, immediate=10, next=10, tick=3, next_tick=4)
        rows[5] = dict(path=path, value=10, tick=5)
        rows[7] = dict(action="IA_ComboAttack", route="enhanced_action", press_tick=6, action_tick=6, release_tick=7)
        rows[8] = dict(adapter=event, tick=11)
        rows[9] = dict(fields=dict(enemy=actor["name"], hit=1, exists=True))
        rows[10] = dict(path=path, value=9, tick=12)
        result = dict(rows=rows, world="W", inherited_modified=True, after_input=False,
                      first_input=dict(step=8, cmd="do", tick=6), last_intervention=dict(step=4, operation="set", tick=3))
        reproduce.verify_hit(result, actor)
        reproduce.verify_health(result)
        for obj, key, bad in ((hit, "by_player", False), (hit, "to_player", True), (hit, "victim", "other"),
                              (event, "world", "old"), (event, "role", "client"), (event, "tick", 6),
                              (rows[9]["fields"], "hit", 2), (rows[10], "path", "t2:Current HP"),
                              (rows[10], "value", 10), (result["first_input"], "tick", 5)):
            original = obj[key]
            obj[key] = bad
            with self.subTest(key=key), self.assertRaises(ValueError):
                reproduce.verify_hit(result, actor)
                reproduce.verify_health(result)
            obj[key] = original


class Guidance(unittest.TestCase):
    def test_installed_openings_and_size(self):
        for name, limit in (("playtest", 14234), ("aiming", 6654)):
            guide = (ROOT / "skills/pawnwire/references" / (name + ".md")).read_text(encoding="utf8")
            self.assertLessEqual(len(guide.encode()), limit)
            opening = "\n".join(guide.splitlines()[:25])
            for phrase in ("gesture", "adapter wait", "plan", "read before and after", "damage",
                           "open the image", "no change seen", "strength", "distance"):
                self.assertIn(phrase, opening, name)

    def test_external_script(self):
        # Run the actual Markdown block with a stand-in installed command. No live pipe.
        doc = (ROOT / "docs/playing.md").read_text(encoding="utf8")
        script = doc.split("```python\n", 1)[1].split("```", 1)[0]
        good = dict(status="completed", verdict="PASS", clean_pass=True)
        with tempfile.TemporaryDirectory(prefix="Lab project ") as folder:
            root = Path(folder)
            entry = root / "Plugins/PawnWire/CLI/cli/pw.py"
            entry.parent.mkdir(parents=True)
            for code, body, error, expected in (
                    (0, json.dumps(good), "warning", "Door closes PASS"),
                    (0, json.dumps(dict(good, verdict="OBSERVED")), "", "OBSERVED"),
                    (0, json.dumps(dict(good, clean_pass=False)), "", "False"),
                    (1, '{"verdict":"FAIL"}', "warning", "FAIL"),
                    (2, json.dumps(good), "bad_command", "bad_command"),
                    (2, "", '{"error":"disconnected"}', "disconnected"),
                    (0, "not JSON", "", "JSONDecodeError")):
                with self.subTest(code=code, body=body, error=error):
                    log = root / "calls.txt"
                    log.write_text("")
                    entry.write_text("import json, sys\n"
                                     "with open('calls.txt', 'a') as log: print(json.dumps(sys.argv[1:]), file=log)\n"
                                     f"sys.stdout.write({body!r})\nsys.stderr.write({error!r})\n"
                                     f"sys.exit({code})\n")
                    result = subprocess.run([sys.executable, "-c", script], cwd=root, timeout=10,
                                            capture_output=True, text=True)
                    passed = body == json.dumps(good) and code == 0
                    self.assertEqual(result.returncode == 0, passed, result.stderr)
                    self.assertIn(expected, result.stdout if passed else result.stderr)
                    calls = log.read_text().splitlines()
                    self.assertEqual(len(calls), 2 if passed else 1)
                    self.assertEqual(json.loads(calls[0]), ["--pid", "4321", "--world", "WORLD", "--json",
                                                           "case", "Door opens.pw.json", "--output",
                                                           "Door opens.receipt.json"])
