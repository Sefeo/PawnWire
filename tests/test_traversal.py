# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
import unittest
from unittest.mock import Mock
from cli import pw


class TraversalTests(unittest.TestCase):
    def test_single_submission(self):
        state = dict(status="ok", target="current", capabilities=dict(guard_aim=True), actions=[
            dict(name="Walk", handle="m"), dict(name="View", handle="l")])
        call = Mock(side_effect=[state, {"status": "matched"}])
        args = pw.parse("traverse t1 --move Walk --look View --range 180 --jump-key SpaceBar "
                        "--key E --shift 4 --pitch -1".split())
        pw.execute(call, args)
        self.assertEqual(call.call_count, 2)
        self.assertEqual(call.call_args.kwargs, dict(
            target="current", test="traverse", id=args.id, ticks=1, timeout=10, actor="t1",
            move="m", look="l", range=180, jump_key="SpaceBar", key="E", shift=4, flag="",
            guard_aim=True, degrees=2, pitch=-1, offset=0))

    def test_unresolved_action_never_falls_back(self):
        cases = (
            ("missing", ["traverse", "t1", "--use", "Interact"], dict(actions=[dict(name="IA_Other", handle="o")]), "stale_or_missing_action"),
            ("truncated", ["traverse", "t"], dict(truncated=True, actions=[dict(name="IA_MouseLook", handle="a")]),
             "ambiguous_action"),
        )
        for catalog, words, fields, expected in cases:
            with self.subTest(catalog=catalog):
                call = Mock(return_value=dict(status="ok", target="p", capabilities=dict(guard_aim=True), **fields))
                self.assertEqual(pw.execute(call, pw.parse(words))["status"], expected)
                call.assert_called_once_with("describe")

    def test_delta(self):
        call = Mock()
        pw.execute(call, pw.parse("read p1 pos --since c1".split()))
        call.assert_called_once_with("read", fields="pos", since="c1")

    def test_explicit_key(self):
        call = Mock(side_effect=[dict(status="ok", target="p"), dict(status="read_only")])
        args = pw.parse(["key", "J"])
        self.assertEqual(pw.execute(call, args)["status"], "read_only")
        call.assert_called_with("submit", target="p", id=args.id, test="key", key="J", ticks=1, timeout=10)

    def test_compact_receipt_keeps_gaps(self):
        result = dict(status="visibility_miss", id="r", visibility_target=False,
                      visibility_hit="Wall", callbacks=[{"actor": "player"}], callbacks_truncated=True)
        args = pw.parse(["traverse", "t", "--require-hit"])
        text = pw.live_output(1, result, args)
        self.assertIn("visibility_hit=Wall", text)
        self.assertIn("callbacks_truncated=1", text)
        self.assertNotIn("player", text)
        args.json = True
        self.assertIn("player", pw.live_output(1, result, args))

    def test_plan_aborts_on_first_missed_condition(self):
        call = Mock(side_effect=[dict(status="ok", target="p"), dict(status="delivered"),
                                 dict(status="timeout")])
        args = pw.parse(["plan", "key J; until grounded=false; key K", "--client"])
        result = pw.execute(call, args)
        self.assertEqual(result["status"], "timeout")
        self.assertEqual(result["step"], 2)
        self.assertEqual(call.call_count, 3)
        self.assertTrue(all(c.kwargs["target"] == "p" for c in call.call_args_list[1:]))

    def test_continuous_stroke(self):
        call = Mock(side_effect=[dict(status="ok", target="p"), dict(status="delivered")])
        args = pw.parse(["stroke", "3,-2,2/4,0,1", "--hold", "LeftMouseButton"])
        pw.execute(call, args)
        self.assertEqual(call.call_args.kwargs["stroke"], [3, -2, 3, -2, 4, 0])
        self.assertEqual(call.call_args.kwargs["ticks"], 3)
        self.assertEqual(call.call_args.kwargs["key"], "LeftMouseButton")

    def test_bad_plan_cannot_start(self):
        for text in ("key J; stroke 1,2,301", "key J; wait 12", "key J; read old pos", "key J; plan jump"):
            call = Mock()
            with self.assertRaises(pw.WireError):
                pw.execute(call, pw.parse(["plan", text]))
            call.assert_not_called()

    def test_watch_propagates_and_loss_stops_plan(self):
        call = Mock(side_effect=[dict(status="ok", target="p"), dict(status="ok", watch="w"),
                                 dict(status="mesh_hidden")])
        result = pw.execute(call, pw.parse(["plan", "track Sheet; key J; key K", "--client"]))
        self.assertEqual(result["status"], "mesh_hidden")
        self.assertEqual(call.call_args.kwargs["watch"], "w")
        self.assertEqual(call.call_count, 3)

    def test_checkpoint_rejects_unknown_or_failed_measure(self):
        for data, expected in [({}, "unavailable_measure"), ({"bow": 4}, "condition_failed")]:
            call = Mock(side_effect=[dict(status="ok", target="p"), dict(status="ok", **data)])
            result = pw.execute(call, pw.parse(["plan", "shape --check bow>10; key E", "--watch", "w", "--client"]))
            self.assertEqual(result["status"], expected)
            call.assert_called_with("read", target="p", query="shape", watch="w")
            self.assertEqual(call.call_count, 2)

    def test_checkpoint_compact(self):
        args = pw.parse(["shape", "w"])
        result = dict(status="ok", watch="w", basis="vertices", width=100, profile=[1,2,3],
                      thickness=[1,4,1], bow=2, center=[0,0,0])
        text = pw.live_output(1, result, args)
        self.assertIn("bow=2", text)
        self.assertNotIn("center", text)

    def test_batch_submission(self):
        state = dict(status="ok", target="t", actions=[dict(name="Walk", handle="a")])
        call = Mock(side_effect=[state, dict(status="running"), dict(status="completed")])
        args = pw.parse(["plan", "do Walk --until x>0; await mesh cloth; await stable; shape --check bow>1",
                         "--profile"])
        result = pw.execute(call, args)
        self.assertEqual(result["status"], "completed")
        self.assertEqual([c.args[0] for c in call.call_args_list], ["describe", "submit", "collect"])
        payload = call.call_args_list[1].kwargs
        self.assertEqual(payload["steps"][0]["action"], "a")
        self.assertEqual(payload["steps"][3]["checks"][0]["threshold"], 1)
        self.assertEqual(payload["target"], "t")
        call.assert_called_with("collect", id=payload["id"], block=True)

    def test_bad_wait_and_no_fallback(self):
        for text in ("await stable", "await mesh", "await mesh M --timeout 11", "await mesh M; await stable --quiet 5"):
            call = Mock()
            with self.assertRaises(pw.WireError):
                pw.execute(call, pw.parse(["plan", text]))
            call.assert_not_called()
        call = Mock(return_value=dict(status="ok", target="t"))
        with self.assertRaises(pw.WireError):
            pw.execute(call, pw.parse(["plan", "key J; shot"]))
        call.assert_called_once_with("describe")

    def test_runner_selection_and_no_automatic_retry(self):
        for flags in ([], ["--engine"]):
            call = Mock(side_effect=[dict(status="ok", target="p"), dict(status="unsupported_test")])
            result = pw.execute(call, pw.parse(["plan", "key J; key K", *flags]))
            self.assertEqual(result["status"], "unsupported_test")
            self.assertEqual(call.call_count, 2)
            self.assertEqual(call.call_args.kwargs["test"], "batch")
            self.assertEqual(len(call.call_args.kwargs["steps"]), 2)
        call = Mock()
        with self.assertRaisesRegex(pw.WireError, "--client"):
            pw.execute(call, pw.parse(["plan", "key J; await mesh Sheet", "--client"]))
        call.assert_not_called()

    def test_client_only_step_is_explicit(self):
        call = Mock(side_effect=[dict(status="ok", target="p"), dict(status="ok")])
        result = pw.execute(call, pw.parse(["plan", "object t1", "--client"]))
        self.assertEqual(result["status"], "completed")
        self.assertEqual(call.call_args.kwargs["query"], "object")

    def test_compact_delta_and_gaps(self):
        a = dict(step=1, cmd="shape", status="ok", watch="a", width=15, height=20, bow=2)
        b = dict(a, step=2, width=19, bow=1, profile=[None, 45])
        self.assertIn("dw=+4 db=-1 gaps", pw.checkpoint(b, a))
        self.assertNotIn("db=", pw.checkpoint(dict(b, watch="b"), a))
        self.assertNotIn("45", pw.checkpoint(b, a))
        self.assertIn("bow=?", pw.checkpoint(dict(a, bow=None)))
        self.assertNotEqual(pw.parse(["key", "J"]).id, pw.parse(["key", "J"]).id)

    def test_bookmark_never_reuses_live_handles(self):
        import tempfile
        from pathlib import Path
        import json
        state = dict(status="ok", project="demo", map="M", target="old")
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "p.json"
            call = Mock(side_effect=[state, dict(status="ok", pos=[1, 2, 3])])
            pw.execute(call, pw.parse(["bookmark", str(path)]))
            data = dict(project="demo", map="M", pos=[1, 2, 3])
            self.assertEqual(json.loads(path.read_text()), data)
            call = Mock(side_effect=[dict(state, target="new"), dict(status="setup_disabled")])
            self.assertEqual(pw.execute(call, pw.parse(["tp", str(path)]))["status"], "setup_disabled")
            call.assert_called_with("teleport", target="new", **data)
            for bad in [dict(data, map="N"), dict(data, pos=[1, False, 3]), dict(data, target="old")]:
                path.write_text(json.dumps(bad))
                call = Mock(return_value=state)
                with self.assertRaises(pw.WireError):
                    pw.execute(call, pw.parse(["tp", str(path)]))
                call.assert_called_once_with("describe")

    def test_target_pin_and_setup_exclusion(self):
        call = Mock(return_value=dict(status="ok", target="new"))
        result = pw.execute(call, pw.parse(["plan", "key J", "--target", "old"]))
        self.assertEqual(result["status"], "stale_target")
        call.assert_called_once_with("describe")
        with self.assertRaises(pw.WireError):
            pw.execute(call, pw.parse(["plan", "tp spawn.json"]))

    def test_receipt_pages(self):
        call = Mock(side_effect=[dict(step=1, status="ok"), dict(step=2, status="timeout")])
        result = pw.expand_receipt(call, dict(status="timeout", id="p", row_count=2))
        self.assertEqual(result["rows"][-1]["status"], "timeout")
        call.assert_called_with("collect", id="p", row=1)
        with self.assertRaises(pw.WireError):
            pw.expand_receipt(call, dict(status="ok", row_count=49))

    @unittest.skipUnless(pw.os.name == "nt", "Windows live CLI")
    def test_compact_plan_archives_full_receipt(self):
        import io
        import json
        import tempfile
        from contextlib import redirect_stdout
        from pathlib import Path
        from unittest.mock import patch, mock_open
        receipt = dict(status="completed", id="0"*32, rows=[
            dict(cmd="shape", step=1, status="ok", width=15, height=8, bow=1,
                 profile=[0, 1, 0], thickness=[1, 3, 1], watch="w")])
        with tempfile.TemporaryDirectory() as root:
            args = pw.parse(["plan", "shape", "--watch", "w", "--profile"])
            replies = [dict(status="ok", target="current"), dict(status="running"), receipt]
            text = io.StringIO()
            with (patch.dict(pw.os.environ, LOCALAPPDATA=root, PAWNWIRE_OUTPUT_DIR=str(Path(root) / 'PawnWire/Plans')), patch.object(pw, "parse", side_effect=[args, pw.parse(["shape"])]),
                  patch.object(pw, "select", return_value=(1, "pipe", "ticket")),
                  patch.object(pw, "connect", mock_open()), patch.object(pw, "request", side_effect=replies),
                  redirect_stdout(text)):
                self.assertEqual(pw.main(), 0)
            saved = json.loads((Path(root) / "PawnWire/Plans" / ("0"*32 + ".json")).read_text())
            self.assertEqual(saved["rows"][0]["profile"], [0, 1, 0])
            self.assertNotIn("thickness", text.getvalue())
            self.assertEqual(saved["client"]["reply_bytes"], len(text.getvalue().rstrip().encode()))
