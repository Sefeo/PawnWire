# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Single-project, single-package unattended regression runs."""
import ctypes
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
import uuid
import xml.etree.ElementTree as ET

if __package__:
    from . import input_rules, installer, lab_setup, owned, play, scenarios
else:
    import input_rules, installer, lab_setup, owned, play, scenarios


class Refusal(RuntimeError):
    """Suite control errors must propagate through managed_receipt's invalid-data handler."""


def need(condition, reason):
    if not condition:
        raise Refusal(reason)


def local(path):
    return not getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT


def inventory(folder):
    files, count, size, identities = [], 0, 0, set()
    pending = [folder]
    while pending:
        for path in pending.pop().iterdir():
            count += 1
            need(count <= 4096 and local(path), "unsafe_inventory")
            if path.is_dir():
                pending.append(path)
            elif path.name.lower().endswith((".pw.json", ".pwdraft.json")):
                info = path.stat()
                identity = info.st_dev, info.st_ino
                need(identity not in identities and info.st_nlink == 1 and path.is_file(), "case_alias")
                identities.add(identity)
                size += info.st_size
                need(len(files) < 64 and size <= 1048576, "inventory_limit")
                files.append(path)
    need(files, "empty_suite")
    return sorted(files, key=lambda p: p.relative_to(folder).as_posix())


def prepare(pw, path, doc, variant, package, project, output):
    need(doc["version"] == 1 and set(doc) <= {"version", "project", "map", "steps", "checks", "start",
         "requires", "variants", "timeout", "allow_errors"}, "unsupported_case")
    need(doc.get("project", project) == project and doc.get("map", package.split("/")[-1]) == package.split("/")[-1]
         and doc.get("start", {}).get("package", package) == package, "case_host_mismatch")
    need(re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", variant) and
         not set(doc.get("variants", {}).get(variant, {})) - {"checks"}, "invalid_variant")
    need(type(doc.get("timeout", 30)) is int and 1 <= doc.get("timeout", 30) <= 60, "invalid_timeout")
    args = pw.parse(["case", str(path), "--variant="+variant, "--output", str(output)])
    if "start" not in doc:
        body, _ = scenarios.expand(doc, variant)
        need(all(input_rules.case_step(step) if step.startswith("inputs ") else
                 re.fullmatch(r"key [A-Za-z][A-Za-z0-9_]{0,63} --ticks [1-9][0-9]{0,2}|"
                              r"wait [0-4](?:\.[0-9]{1,6})?|bind [A-Za-z][A-Za-z0-9_]{0,47} [\w.]{1,64}", step)
                 for step in body), "unsupported_body")
    plan, compiled, checks, operations = scenarios.compile_case(doc, args, pw.parse, pw._compile_plan)
    need(not operations and 1 <= len(checks) <= 32, "missing_checks")
    if "start" not in doc:
        lab_setup.validate_body(compiled.commands)
        labels = set()
        pressed = False
        for step in compiled.commands:
            need(not labels or step.cmd == "adapter", "premature_binding")
            if step.cmd == "adapter":
                label = step.scenario.get("bind")
                need(pressed and label and label not in labels, "missing_binding")
                labels.add(label)
            elif step.cmd == "key":
                pressed = True
                need(type(step.ticks) is int and 1 <= step.ticks <= 300, "unsupported_key")
            elif step.cmd == "inputs":
                pressed = True
        need(all(k.partition(".")[0] in labels and "." in k and not str(v).startswith("$")
                 for k, _, v in checks), "unsupported_check")
    args._prepared = doc, plan, compiled, checks, operations
    return args


def discover(pw, args, rows):
    cases, names = [], set()
    for path in inventory(args.folder):
        name = path.relative_to(args.folder).as_posix()
        need(len(name) <= 240 and re.fullmatch(r"[\w ./()-]+", name), "unsafe_case_name")
        try:
            doc = scenarios.load_case(path, strict=True)
            variants = doc.get("variants", {"main": {}})
            need(isinstance(variants, dict) and variants, "invalid_variants")
        except (Refusal, ValueError, OSError, RecursionError):
            rows.append(dict(name=name, outcome="error", phase="prepare", reason="invalid_case"))
            continue
        for variant in sorted(variants):
            need(len(rows) < 128, "variant_limit")
            ident = name+"#"+variant
            need(ident.casefold() not in names and re.fullmatch(r"[\w-]{1,64}", variant), "invalid_identity")
            names.add(ident.casefold())
            row = dict(name=ident, outcome="error", reason="blocked", phase="prepare")
            rows.append(row)
            try:
                output = args.output / f"case-{len(rows):03}.json"
                case = prepare(pw, path, doc, variant, args.map, args.project.stem, output)
                cases.append((row, case))
            except (Exception, SystemExit) as exc:
                row["reason"] = str(exc) if isinstance(exc, Refusal) else "invalid_case"
    need(len(cases) == len(rows), "preflight_failed")
    return cases


def write(root, name, data):
    path = root / (name+".tmp")
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    path.rename(root/name)


def publish(root, rows, failure, exited):
    if failure or not rows or not exited:
        rows = rows + [dict(name="[suite]", phase="suite", outcome="error", reason=failure or "incomplete")]
    failures = sum(r["outcome"] == "failure" for r in rows)
    errors = sum(r["outcome"] == "error" for r in rows)
    code = 130 if failure == "interrupted" else 2 if errors else int(bool(failures))
    report = dict(version=1, exit=code, cases=rows, closed=exited)
    xml = ET.Element("testsuite", name="PawnWire", tests=str(len(rows)), failures=str(failures), errors=str(errors))
    for row in rows:
        test = ET.SubElement(xml, "testcase", name=row["name"], classname="PawnWire", time=str(row.get("seconds", 0)))
        if row["outcome"] != "pass":
            ET.SubElement(test, row["outcome"], message=row["reason"])
        if row.get("notice"):
            ET.SubElement(test, "system-out").text = row["notice"]
    write(root, "suite.json", json.dumps(report, allow_nan=False, indent=2).encode())
    write(root, "junit.xml", ET.tostring(xml, encoding="utf-8", xml_declaration=True))
    need(json.loads((root/"suite.json").read_bytes()) == report and
         [e.get("name") for e in ET.parse(root/"junit.xml").getroot()] == [r["name"] for r in rows], "report_invalid")
    if exited and not failure:
        write(root, "complete", str(code).encode())
    return code


def verdict(receipt):
    if receipt.get("execution_status") == "plan_timeout":
        return "error", "plan_timeout"
    reason = receipt.get("verdict_reason") or receipt.get("status")
    if reason not in ("wrong_start", "script_error", "assertion_failed", "missing_evidence",
                      "missing_guard_evidence", "adapter_changed", "stale_target", "cleanup_failed",
                      "receipt_unavailable", "case_host_mismatch", "private_input", "interrupted", "disconnected"):
        reason = "inconclusive"
    if (receipt.get("execution_status") != "completed" or receipt.get("cleanup") is not True
            or receipt.get("modified") is not False or receipt.get("history_unknown") or receipt.get("evidence_gap")
            or receipt.get("suite_case") is not True or not receipt.get("checks")):
        return "error", reason
    diagnostics = receipt.get("diagnostics")
    if (not isinstance(diagnostics, dict) or diagnostics.get("ensure") is not False
            or diagnostics.get("unscoped_error") is not False or type(diagnostics.get("script_error")) is not str):
        return "error", "diagnostics_uncertain"
    if bool(diagnostics["script_error"]) != (reason == "script_error"):
        return "error", "diagnostics_conflict"
    if (receipt.get("verdict") == "PASS" and receipt.get("clean_pass") is True and receipt["status"] == "completed"
            and all(item.get("verdict") == "PASS" for item in receipt["checks"])):
        return "pass", "passed"
    if (receipt.get("verdict") == "FAIL" and receipt["status"] == "assertion_failed"
            and (reason == "script_error" or (reason == "assertion_failed"
                 and any(item.get("verdict") == "FAIL" for item in receipt["checks"])))):
        return "failure", reason
    return "error", reason


def verified_refusal(receipt, case):
    rows = receipt.get("rows")
    phase = receipt.get("guard_phase")
    if (receipt.get("start_guard") is not True or receipt.get("suite_case") is not True
            or receipt.get("modified") is not False or receipt.get("history_unknown") or receipt.get("partial")
            or receipt.get("inherited_modified") is not False or receipt.get("after_input") is not False
            or phase not in ("before", "input_check") or type(receipt.get("guard_index")) is not int
            or not 1 <= receipt["guard_index"] <= len(case._prepared[0]["start"]["facts"])
            or "first_input" in receipt or receipt.get("input_unknown") or "guard_input_tick" in receipt
            or not rows or rows[0].get("cmd") != "guard" or rows[0].get("source") != "guard"
            or rows[0].get("status") != ("wrong_start" if phase == "before" else "ok")):
        return False
    return all(row.get("world") == case.world and row.get("id") == case.batch_id
               and type(row.get("step")) is int and row["step"] == i
               and "press_tick" not in row and not row.get("viewport_down")
               for i, row in enumerate(rows, 1))


def interrupt_batch(editor, pw, case, row):
    # Ctrl+C can also arrive between polls, when the pipe is still open.
    # Disconnect first. Never send another input or reuse a pending reply.
    editor.close()
    ident = getattr(case, "batch_id", None)
    if not ident:
        return
    deadline = time.monotonic()+8

    def collect(op, **fields):
        need(time.monotonic() < deadline, "interrupt_timeout")
        return editor.read(op, expected_world=case.world, **fields)

    while True:
        receipt = collect("collect", id=ident)
        need(receipt.get("id") == ident, "wrong_receipt")
        if receipt.get("status") != "running":
            break
        time.sleep(.05)
    need(receipt.get("world") == case.world and receipt.get("suite_case") is True, "wrong_receipt")
    pw.expand_receipt(collect, receipt)
    rows = receipt.get("rows", [])
    need(not receipt.get("input_unknown") and not receipt.get("truncated")
         and all(item.get("world") == case.world and item.get("id") == ident and item.get("step") == i
                 for i, item in enumerate(rows, 1)), "unconfirmed_cleanup")
    # An inputs row has a count for each control in place of the viewport pair which a key row has.
    schedules = [item for item in rows if "controls" in item and "press_tick" in item]
    if receipt.get("cleanup") is not True:
        # A stopped schedule can send every release and still close before the player processed one.
        need(not any(item.get("cleanup") is not True and lab_setup.releases_reached(item["controls"])
                     for item in schedules), "inputs_release_unprocessed")
        need(False, "unconfirmed_cleanup")
    keys = [item for item in rows if "controls" not in item and ("press_tick" in item or item.get("viewport_down"))]
    commands = case._prepared[2].commands
    need(bool(keys or schedules) == bool(receipt.get("first_input")) and all(
         item.get("viewport_down") is True and item.get("viewport_up") is True
         and type(item.get("release_tick")) is int and item["release_tick"] >= item["press_tick"]
         for item in keys) and all(
         item["step"] <= len(commands) and commands[item["step"]-1].cmd == "inputs"
         and lab_setup.delivered_inputs(commands[item["step"]-1], item) for item in schedules), "unconfirmed_release")
    if keys or schedules:
        last = max(item["release_tick"] for item in keys + schedules)
        while True:
            state = collect("describe")
            need(state.get("world") == case.world and state.get("target") == case._suite_target,
                 "stale_target")
            if state["tick"] > last:
                break
            time.sleep(.02)
    row["cleanup"] = True


class Budget:
    """Stop issuing gameplay commands at the deadline. Only cleanup gets the extra minute."""

    def __init__(self, args):
        start = time.monotonic()
        self.end = start + args.total_timeout
        self.startup = min(self.end, start + args.startup_timeout)
        self.teardown = False

    def check(self):
        need(time.monotonic() < self.end + (60 if self.teardown else 0), "suite_timeout")


def execute_cases(editor, request, pw, args, cases, budget=None):
    worlds, targets = set(), set()
    for row, case in cases:
        if budget:
            budget.teardown = False
            budget.check()
        begin = time.monotonic()
        row.update(phase="start", reason="start_failed", cleanup=False)
        primary = None
        try:
            need(play._start(editor, True, 60)["status"] == "ok", "start_failed")
            live = editor.read("suite_status")
            state = editor.read("describe")
            need(live["play_package"] == args.map and live["idle"] is False and
                 request("play", action="status").get("mine") is True, "unexpected_play")
            need(state["project"] == args.project.stem and state["drive"] is True and
                 not any(state.get(k) for k in ("multiplayer_pie", "modified", "setup", "history_unknown")) and
                 state["world"] and state["world"] not in worlds and state["target"] and state["target"] not in targets,
                 "unclean_play")
            worlds.add(state["world"])
            targets.add(state["target"])
            case.world = case._suite_world = state["world"]
            case._suite_target = state["target"]
            row.update(phase="case", reason="case_failed")
            result = pw.execute(request, case)
            need(case.output.is_file(), "missing_receipt")
            receipt = case._suite_receipt
            need(receipt["id"] == result["id"] == case.batch_id and receipt["world"] == state["world"]
                 and case.output.read_bytes() == json.dumps(receipt, allow_nan=False).encode(), "wrong_receipt")
            if receipt["status"] == "wrong_start":
                need(verified_refusal(receipt, case), "invalid_refusal")
            outcome, reason = verdict(receipt)
            if receipt.get("verdict") == "FAIL":
                row["gameplay_failure"] = True
            row.update(outcome=outcome, reason=reason, receipt=case.output.name, cleanup=receipt.get("cleanup") is True)
            if receipt.get("notice"):
                row["notice"] = receipt["notice"]
        except BaseException as exc:
            primary = exc
            if budget:
                budget.teardown = True
            if isinstance(exc, KeyboardInterrupt) or (isinstance(exc, Refusal) and str(exc) == "suite_timeout"):
                row.update(outcome="error", reason="interrupted")
                try:
                    interrupt_batch(editor, pw, case, row)
                except Exception:
                    row.update(cleanup=False, cleanup_error="unconfirmed_cleanup")
            if isinstance(exc, Refusal):
                row["reason"] = str(exc)
            raise
        finally:
            if budget:
                budget.teardown = True
            try:
                row["stopped"] = False
                if editor.read("suite_status")["idle"] is True:
                    row["stopped"] = True
                    need(primary is not None, "unexpected_stop")
                else:
                    need(play._stop(editor, False, 30)["status"] == "ok" and editor.read("suite_status")["idle"] is True,
                         "stop_failed")
                    row["stopped"] = True
            except Exception:
                row["stop_error"] = "stop_failed"
                if primary is None:
                    raise
            finally:
                row["seconds"] = round(time.monotonic()-begin, 3)
                with (args.output/"journal.jsonl").open("a", encoding="utf8") as log:
                    log.write(json.dumps(row)+"\n")
        # An inconclusive receipt stays an error. A confirmed stop and idle editor
        # allow the next case to attempt its own clean start.
        if budget:
            budget.teardown = False
            budget.check()


def await_idle(editor, args, deadline):
    # Unreal may answer during initialization, then stall for several seconds
    # on the next frame. Absorb lost replies on reads before sending Play once.
    consecutive = 0
    while time.monotonic() < deadline:
        ready = editor.once("suite_status")
        if ready is None:
            consecutive = 0
            continue
        need(ready.get("status") == "ok" and ready.get("idle") is True
             and ready.get("package") == args.map and Path(ready["project_file"]).samefile(args.project),
             "unexpected_editor")
        consecutive += 1
        if consecutive == 3:
            return
        time.sleep(.1)
    raise Refusal("startup_failed")


def launch(pw, args, cases, exe):
    import msvcrt
    owner = uuid.uuid4().hex
    sessions = Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Sessions"
    argv = [exe, args.project, args.map, "-RenderOffscreen", "-unattended", "-NoLiveCoding", "-nosound",
            "-NoP4", "-NoSplash", "-nocef", "-PawnWire", "-PawnWireDrive", "-PawnWireSuite"]
    budget = Budget(args)
    with owned.child(argv, dict(os.environ, PAWNWIRE_SUITE_OWNER=owner), args.project.parent) as (pid, wait):
        startup = budget.startup
        while wait(.1) is None and time.monotonic() < startup:
            try:
                _, name, ticket = pw.select(sessions, pid)
                break
            except pw.WireError as exc:
                if not str(exc).startswith("no_session"):
                    raise
        else:
            raise Refusal("startup_failed")
        manifest = sessions / f"{pid}.json"
        info = json.loads(manifest.read_bytes())
        need(Path(info["plugin"]).samefile(args.project.parent / installer.PLUGIN), "unexpected_plugin")

        def connect():
            pipe = pw.connect(name)
            try:
                server = ctypes.c_ulong()
                handle = ctypes.c_void_p(msvcrt.get_osfhandle(pipe.fileno()))
                need(ctypes.windll.kernel32.GetNamedPipeServerProcessId(handle, ctypes.byref(server))
                     and server.value == pid and wait() is None, "unexpected_server")
                return pipe
            except BaseException:
                pipe.close()
                raise

        def send(pipe, op, **kw):
            budget.check()
            try:
                return pw.request(pipe, ticket, op, suite_owner=owner, **kw)
            except KeyboardInterrupt:
                # A pending reply cannot be distinguished from the next status
                # response. Disconnect to release input and reconnect for teardown.
                editor.close()
                raise

        editor = play.Editor(connect, send, pw.WireError)

        def exchange(op, **kw):
            if editor.pipe is None:
                editor.pipe = connect()
            polling = op == "collect" and kw.pop("block", False)
            until = time.monotonic()+75
            while True:
                reply = send(editor.pipe, op, **kw)
                if not polling or reply.get("status") != "running":
                    return reply
                budget.check()
                need(reply.get("id", kw["id"]) == kw["id"] and time.monotonic() < until, "collect_timeout")
                time.sleep(.05)

        def request(op, **kw):
            try:
                return exchange(op, **kw)
            except (pw.WireError, OSError):
                editor.close()
                if op not in ("submit", "collect") or not kw.get("id"):
                    raise
                return exchange("collect", id=kw["id"], expected_world=kw["expected_world"],
                                **({"row": kw["row"]} if "row" in kw else {"block": True}))

        try:
            try:
                await_idle(editor, args, startup)
                execute_cases(editor, request, pw, args, cases, budget)
            finally:
                budget.teardown = True
                if editor.read("suite_status")["idle"] is True:
                    need(request("suite_close")["status"] == "closing", "close_failed")
                    editor.close()
                    code = wait(min(45, max(0, budget.end + 60 - time.monotonic())))
                    need(code == 0, "editor_timeout" if code is None else "editor_nonzero")
                    need(not manifest.exists(), "session_remains")
                    args._exited = True
                else:
                    raise Refusal("editor_busy")
        finally:
            editor.close()


def check_owner(project):
    script = ("$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; "
              "Get-CimInstance Win32_Process -Filter \"Name LIKE 'UnrealEditor%'\" | "
              "Select-Object CommandLine | ConvertTo-Json -Compress")
    done = subprocess.run([installer.system("WindowsPowerShell/v1.0/powershell.exe"), "-NoProfile",
                           "-NonInteractive", "-Command", script], capture_output=True, timeout=20, check=True)
    processes = json.loads(done.stdout or b"[]")
    for item in processes if isinstance(processes, list) else [processes]:
        paths = re.findall(r'"([^"]+\.uproject)"|(\S+\.uproject)', item["CommandLine"] or "", re.I)
        need(paths, "editor_unknown")
        for quoted, bare in paths:
            path = Path(quoted or bare)
            need(path.is_absolute() and path.is_file() and not path.samefile(project), "editor_open")


def host(args):
    need(args.project.suffix == ".uproject" and args.project.is_file(), "invalid_project")
    need(re.fullmatch(r"/Game/(?:[\w-]+/)*[\w-]+", args.map), "invalid_package")
    root = args.project.parent
    asset = root / "Content" / (args.map[6:]+".umap")
    need(asset.is_file() and asset.resolve() == asset and asset.resolve().is_relative_to(root), "missing_level")
    check_owner(args.project)
    data = json.loads(args.project.read_text(encoding="utf-8-sig"))
    engine = installer.find_engine(args.project, data.get("EngineAssociation", ""), args.engine)
    exe = Path(engine["path"]) / "Engine/Binaries/Win64/UnrealEditor.exe"
    need(exe.is_file(), "missing_editor")
    modules = installer.installed(root, args.project)["modules"]
    need(modules in ("bridge", "both"), "bridge_required")
    installer.check_build(root, modules)
    return exe


def main(args, pw):
    rows, phase, failure, exited = [], "output", "", False
    try:
        need(not args.pid and not args.world and not args.round_id and local(args.folder), "invalid_session")
        args.project = args.project.resolve(strict=True)
        args.folder = args.folder.resolve(strict=True)
        args.output = args.output.resolve()
        need(args.folder.is_dir() and not args.output.is_relative_to(args.folder), "invalid_output")
        args.output.mkdir()
    except (Refusal, OSError, ValueError):
        print("Choose an existing suite folder and a new output directory outside it.", file=sys.stderr)
        return 2
    try:
        phase = "preflight"
        cases = discover(pw, args, rows)
        write(args.output, "inventory.json", json.dumps([row["name"] for row in rows]).encode())
        phase = "host"
        with installer.one_at_a_time(args.project):
            exe = host(args)
            phase = "editor"
            launch(pw, args, cases, exe)
            exited = True
    except (Exception, KeyboardInterrupt, SystemExit) as exc:
        exited = getattr(args, "_exited", False)
        failure = (str(exc) if isinstance(exc, Refusal) else exc.reason if isinstance(exc, installer.Refusal)
                   else "interrupted" if isinstance(exc, KeyboardInterrupt) else phase+"_failed")
        # A failed stop, close or Job wait can mask the original Ctrl+C.
        cause = exc.__context__
        seen = set()
        while cause is not None and id(cause) not in seen:
            if isinstance(cause, KeyboardInterrupt):
                if failure != "interrupted":
                    rows.append(dict(name="[teardown]", phase=phase, reason=failure, outcome="error"))
                failure = "interrupted"
                break
            seen.add(id(cause))
            cause = cause.__context__
        print("Suite stopped during "+phase+" ("+failure+").", file=sys.stderr)
    try:
        code = publish(args.output, rows, failure, exited)
    except (Refusal, OSError, ValueError, ET.ParseError):
        print("Could not publish suite results.", file=sys.stderr)
        return 2
    print(json.dumps(dict(status="suite", exit=code, cases=len(rows), closed=exited)))
    return code
