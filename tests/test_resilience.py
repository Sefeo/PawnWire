# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""CLI failure boundaries. Never use real session manifests or counters."""
import io
import json
import os
import sys
import subprocess
import shutil
import tempfile
import time
import unittest
from contextlib import nullcontext, redirect_stdout, redirect_stderr
from unittest.mock import patch
from pathlib import Path

from cli import pw


class RecorderTrial(unittest.TestCase):
    def setUp(self):
        from tests import report_block
        for name in ("wait_blocked", "end_reporter"):
            started = patch.object(report_block, name)
            setattr(self, name, started.start())
            self.addCleanup(started.stop)

    def test_isolated_store_preserves_engine_caches_and_custom_paths(self):
        from tests import recorder_pawns
        with tempfile.TemporaryDirectory() as tmp, patch.object(recorder_pawns.subprocess, "Popen") as popen:
            common = Path(tmp, "UnrealEngine/Common")
            for path in ("DerivedDataCache", "Zen/Data"):
                (common / path).mkdir(parents=True)
            with patch.dict(os.environ, {"LOCALAPPDATA": tmp, "UE-ZenDataPath": "custom"}):
                os.environ.pop("UE-LocalDataCachePath", None)
                popen.return_value.wait.return_value = 0
                with redirect_stdout(io.StringIO()):
                    store = recorder_pawns.run(tmp, Path(tmp, "WireTest.uproject"), "Level")
                env = popen.call_args.kwargs["env"]
                self.assertEqual(Path(env["LOCALAPPDATA"]), store)
                self.assertEqual(env["UE-ZenDataPath"], "custom")
                self.assertEqual(Path(env["UE-LocalDataCachePath"]), common / "DerivedDataCache")
                self.assertEqual(os.environ["LOCALAPPDATA"], tmp)

    def test_abnormal_exit_or_timeout_never_reaches_clip_judging(self):
        from tests import recorder_pawns
        with tempfile.TemporaryDirectory() as tmp, patch.object(recorder_pawns.subprocess, "Popen") as popen:
            game = popen.return_value
            game.wait.side_effect = [1, subprocess.TimeoutExpired("game", 150), 0]
            with self.assertRaisesRegex(SystemExit, "code 1"):
                recorder_pawns.run(tmp, Path(tmp, "first/WireTest.uproject"), "Level")
            self.assertIn("-DisablePlugins=AIAssistant,ModelContextProtocol,AllToolsets", popen.call_args.args[0])
            with self.assertRaisesRegex(SystemExit, "150 s"):
                recorder_pawns.run(tmp, Path(tmp, "second/Game.uproject"), "Level")
            self.assertFalse(any(a.startswith("-DisablePlugins") for a in popen.call_args.args[0]))
            self.assertEqual(self.wait_blocked.call_count, 2)
            self.end_reporter.assert_called_once_with(game.pid)
            game.kill.assert_called_once()
            game.wait.assert_called_with(timeout=30)


class Recovery(unittest.TestCase):
    def setUp(self):
        self.launcher_env = os.environ.copy()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, LOCALAPPDATA=tmp.name, PAWNWIRE_OUTPUT_DIR=tmp.name,
                         PAWNWIRE_WORLD="", PAWNWIRE_PHASE="gameplay")
        env.start()
        self.addCleanup(env.stop)
        self.workspace = pw.metrics_root() / "workspace"
        pw.metrics_command(self.workspace, "start")

    def invoke(self, *args, code=2):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["pw", "--pid", "42", *args, "--json"]), \
                redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(pw.main(), code, err.getvalue())
        return json.loads((err if code else out).getvalue().splitlines()[-1])

    def test_validation_offline(self):
        with patch.object(pw, "connect", side_effect=AssertionError):
            result = self.invoke("plan", "--validate", "key Four; wait .3; adapter read demo.player", code=0)
            self.assertEqual(result["steps"], 3)
            error = self.invoke("plan", "--validate", "wait .3; tap Four")
            self.assertIn("step 2 'tap', use key", error["error"])
            self.assertNotIn("id", error)
            self.assertEqual(pw.metrics_command(self.workspace, "stop")["failures"], {"invalid_step": 1})

    @unittest.skipUnless(os.name == "nt", "Windows client")
    def test_before_write_no_receipt(self):
        def busy(name):
            time.sleep(.015)
            raise pw.WireError("pipe_busy")
        with patch.object(pw, "select", return_value=(42, "fake", "test")), \
                patch.object(pw, "connect", busy), patch.object(pw, "request") as request:
            result = self.invoke("key", "Q")
            request.assert_not_called()
            self.assertNotIn("id", result)
            self.assertTrue(result["retry_safe"])
            self.assertEqual(result["delivery"], "not_sent")
            self.assertEqual(result["stage"], "connect")
            summary = pw.metrics_command(self.workspace, "stop")
            self.assertEqual(summary["failures"], {"pipe_busy": 1})
            self.assertGreater(summary["connect_ms"], 10)
            self.assertGreaterEqual(summary["total_cli_ms"], summary["connect_ms"])

    @unittest.skipUnless(os.name == "nt", "Windows client")
    def test_timeout_before_during_after_submission(self):
        for delivery, replies in (("not_sent", []), ("delivery_unknown", [dict(status="ok", target="t")]),
                                  ("accepted", [dict(status="ok", target="t"), dict(status="running")])):
            with self.subTest(delivery), patch.object(pw, "select", return_value=(42, "fake", "test")), \
                    patch.object(pw, "connect", return_value=nullcontext(None)), \
                    patch.object(pw, "request", side_effect=replies+[pw.WireError("response_timeout")]):
                result = self.invoke("key", "Q")
                self.assertEqual(result["delivery"], delivery)
                self.assertEqual("id" in result, bool(replies))
                self.assertFalse(result["retry_safe"])
        self.assertEqual(pw.metrics_command(self.workspace, "stop")["failures"], {"response_timeout": 3})

    def test_recovered_capture_counted_once(self):
        source = self.workspace / "Saved/PawnWire/Shots" / ("a"*32 + ".png")
        source.parent.mkdir(parents=True)
        source.write_bytes(b"example")
        result = dict(status="ok", id="b"*32, method="slate_viewport", path=str(source),
                      width=100, height=120, client=dict(requests=1, polls=1, wall_ms=2))
        run = (self.workspace / "active").read_text()
        args = pw.parse(["collect", result["id"]])
        args.store = self.workspace / "evidence"
        with patch.object(pw.evidence.sheet, "validate_frames"):
            pw.evidence.remember(args, result)
        self.assertIn("capture", result)
        for cmd in (args, args, pw.parse(["shot"])):
            pw.count_invocation(self.workspace, run, cmd, result, 42)
        summary = pw.metrics_command(self.workspace, "stop")
        self.assertEqual(summary["frames"], 1)
        self.assertEqual(summary["requests"], 3)

    def test_capture_receipt_and_legacy_response(self):
        for pending in (False, True):
            calls = []
            def send(op, **params):
                calls.append(op)
                if pending and op == "shot":
                    return dict(status="running", id=params["id"])
                if op == "collect":
                    self.assertEqual(params["id"], args.capture_id)
                return dict(status="ok", path="shot.png")
            args = pw.parse(["shot"])
            self.assertEqual(pw.execute(send, args)["path"], "shot.png")
            self.assertEqual(calls, ["shot", "collect"] if pending else ["shot"])

    @unittest.skipUnless(os.name == "nt", "Windows client")
    def test_shot_reply_is_one_line(self):
        root = Path(os.environ["LOCALAPPDATA"])      # The temporary folder, so ASCII on a test machine.
        source = root / "Saved/PawnWire/Shots" / ("a"*32 + ".png")
        source.parent.mkdir(parents=True)
        source.write_bytes(b"\x89PNG\r\n\x1a\nexample")
        ok = dict(status="ok", path=source.as_posix(), width=640, height=345, method="slate_viewport",
                  utc="2026-12-24T01:02:03.004Z", setup="teleport", modified=True)

        def run(reply, *args, code=0):
            out = io.StringIO()
            with patch.object(sys, "argv", ["pw", "--pid", "42", "shot", *args]), redirect_stdout(out), \
                    redirect_stderr(io.StringIO()), patch.object(pw, "select", return_value=(42, "fake", "test")), \
                    patch.object(pw, "connect", return_value=nullcontext(None)), \
                    patch.object(pw, "request", return_value=dict(reply)):
                self.assertEqual(pw.main(), code, out.getvalue())
            return out.getvalue().splitlines()

        pw.metrics_command(self.workspace, "stop")
        line, = run(ok)
        self.assertRegex(line, r"^ok 640x345 capture=c[0-9a-f]{16} setup=teleport path=")
        self.assertTrue(line.endswith("path=" + ok["path"]), line)
        dest = root / "asked for.png"
        line, = run(ok, "--output", str(dest))
        self.assertTrue(line.endswith(" path=" + str(dest)), line)
        self.assertEqual(run(dict(status="capture_disabled"), code=1), ["pid=42 status=capture_disabled"])
        full = json.loads("".join(run(ok, "--json")))
        self.assertEqual(set(full), {"pid", "capture", *ok})
        self.assertEqual((full["path"], full["width"]), (ok["path"], 640))
        other, = run(dict(ok, path="C:/Документи/x.png"))     # Unreadable here, so escaped as before.
        self.assertTrue(other.endswith('path="C:/\\u0414\\u043e\\u043a\\u0443\\u043c\\u0435\\u043d\\u0442\\u0438/x.png"'), other)

    @unittest.skipUnless(os.name == "nt", "Windows client")
    def test_capture_timeout_retains_id(self):
        with patch.object(pw, "select", return_value=(42, "fake", "test")), \
                patch.object(pw, "connect", return_value=nullcontext(None)), \
                patch.object(pw, "request", side_effect=[dict(status="running"), pw.WireError("response_timeout")]) as request:
            result = self.invoke("shot")
            self.assertEqual(result["id"], request.call_args_list[0].kwargs["id"])
            self.assertEqual(result["recovery"], "collect "+result["id"])

    def test_busy_vs_access(self):
        for state in ("busy", "missing", "denied"):
            with patch("builtins.open", side_effect=OSError()), patch.object(pw, "pipe_state", return_value=state), \
                    patch.object(time, "monotonic", side_effect=[0, 4]):
                with self.assertRaisesRegex(pw.WireError, "pipe_"+state):
                    pw.connect("dummy")

    @unittest.skipUnless(os.name == "nt", "Windows client")
    def test_stalled_heartbeat_independent_of_live_pipe(self):
        root = Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Sessions"
        root.mkdir(parents=True)
        token = "a"*32
        (root/"42.json").write_text(json.dumps(dict(pid=42, id=token, ticket="secret")))
        (root/(token+".health")).write_text(str((int(time.time())-12+62135596800)*10000000))
        with patch.object(pw, "pipe_state", return_value="busy"), patch.object(pw, "connect", side_effect=AssertionError):
            report = self.invoke("doctor", "--local", code=0)
            self.assertEqual(report["heartbeat"], "stale")
            self.assertEqual(report["pipe"], "busy")
            self.assertNotIn("secret", str(report))

    def test_shell_keeps_identity_and_stops_on_failure(self):
        original = sys.argv
        lines = io.StringIO("read\nkey Q\nkey G\n")
        seen = []
        def run():
            seen.append(sys.argv[1:])
            return len(seen) == 2
        with patch.object(sys, "stdin", lines), patch.object(pw, "main", run):
            self.assertEqual(pw.shell(pw.parse(["--pid", "42", "--world", "w", "shell"])), 1)
        self.assertIs(sys.argv, original)
        self.assertEqual(seen, [["--pid", "42", "--world", "w", "read"],
                                ["--pid", "42", "--world", "w", "key", "Q"]])

    def test_import_failure_diagnostic(self):
        injection = """
import builtins, runpy
original = builtins.__import__
def fail(name, *args, **kwargs):
    if name == 'evidence':
        raise MemoryError
    return original(name, *args, **kwargs)
builtins.__import__ = fail
runpy.run_path('cli/pw.py', run_name='__main__')
"""
        proc = subprocess.run([sys.executable, "-B", "-c", injection], capture_output=True, text=True,
                              cwd=Path(__file__).resolve().parents[1])
        self.assertEqual(proc.returncode, 3, proc.stderr)
        self.assertEqual(json.loads(proc.stderr), dict(stage="import", error="memory_exhausted", delivery="not_sent"))

    def test_a_file_that_nests_too_deep_is_refused_without_a_traceback(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "deep.json"
            file.write_text("[" * 200_000 + "]" * 200_000, encoding="utf-8")
            done = subprocess.run([sys.executable, "-B", "cli/pw.py", "pose-compare", str(file), str(file), "--json"],
                                  capture_output=True, text=True, cwd=Path(__file__).resolve().parents[1])
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertNotIn("Traceback", done.stderr)
        self.assertTrue(json.loads(done.stderr.splitlines()[0])["error"].startswith("json_too_deep:"), done.stderr)

    @unittest.skipUnless(os.name == "nt", "PowerShell launcher")
    def test_launcher_reports_early_editor_exit(self):
        self.check_editor_exit(False)
        self.check_editor_exit(True)

    def check_editor_exit(self, diagnostics):
        root = Path(os.environ["PAWNWIRE_OUTPUT_DIR"])
        (root / "WireTest.uproject").write_text('{"EngineAssociation":"5.8"}')
        (root / "Engine/Build").mkdir(parents=True, exist_ok=True)
        (root / "Engine/Build/Build.version").write_text('{"MajorVersion":5,"MinorVersion":8,"PatchVersion":4}')
        script = """
function Start-Process {
    New-Item -ItemType Directory -Force (Split-Path $launchLog) | Out-Null
    Set-Content -LiteralPath $launchLog -Value 'Assertion failed: synthetic-private-data'
    [pscustomobject]@{Id=2147483647; HasExited=$true; ExitCode=3}
}
try {
    ./tools/Test-PIE.ps1 -Benchmark -StartupDiagnostics:($env:TEST_DIAG -eq '1') -LaunchAttempt 2 -EngineRoot $env:PAWNWIRE_OUTPUT_DIR -HostRoot $env:PAWNWIRE_OUTPUT_DIR
} catch {
    if ($_.Exception.Message -notlike '*editor exited (3)*') { throw }
    exit 0
}
"""
        proc = subprocess.run([shutil.which("pwsh") or "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                              capture_output=True, text=True, cwd=Path(__file__).resolve().parents[1], timeout=30,
                              env=self.launcher_env | {"PAWNWIRE_OUTPUT_DIR": str(root), "TEST_DIAG": str(int(diagnostics))})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rows = [json.loads(line.split(" ", 1)[1]) for line in proc.stdout.splitlines()
                if line.startswith("BenchmarkHealth ")]
        self.assertEqual([row["stage"] for row in rows], ["launch", "failed"])
        self.assertEqual(rows[-1]["attempt"], 2)
        self.assertEqual(rows[-1]["exit_code"], 3)
        self.assertEqual(rows[-1]["failure_kind"], "editor_exited")
        self.assertEqual(rows[-1]["failure_stage"], "before_session")
        self.assertEqual(rows[-1]["root_cause"], "unknown")
        self.assertEqual(rows[-1]["process"], "UnrealEditor.exe")
        self.assertEqual(rows[-1].get("log_signal"), "assertion" if diagnostics else None)
        self.assertNotIn("synthetic-private-data", proc.stdout + proc.stderr)
        self.assertFalse(rows[-1]["pipe_seen"])
        self.assertIn("available_commit_bytes", rows[-1]["health"])
