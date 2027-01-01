# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Bounded plans, typed evidence and renderer-independent trajectory reports."""
from argparse import Namespace
import json
import math
from pathlib import Path
import re
import shlex
import time

if __package__:
    from . import guarded, lab_setup
    from .verification import BATCH_EVIDENCE, batch_gap, finalize
else:
    import guarded, lab_setup
    from verification import BATCH_EVIDENCE, batch_gap, finalize


def register(sub):
    review = sub.add_parser("review", help="promote an edited .pwdraft.json into a guarded case")
    review.add_argument("file", type=Path)
    review.add_argument("--output", type=Path, required=True)
    doctor_parser = sub.add_parser("doctor")
    doctor_parser.add_argument("--local", action="store_true", help="inspect process, memory and heartbeat without connecting")
    doctor_parser.add_argument("--require", nargs="+", default=[])
    case = sub.add_parser("case", help="execute one reviewed .pw.json variant")
    case.add_argument("file", type=Path)
    case.add_argument("--variant", default="main")
    case.add_argument("--target", help="require this exact version 1 player target")
    case.add_argument("--output", type=Path)
    case.add_argument("--allow-setup", action="store_true")
    case.add_argument("--lab-setup", type=Path, help="reviewed managed setup file for a version 1 case")
    case.add_argument("--frames", action="store_true")
    plotter = sub.add_parser("plot", help="offline .svg, .png or ASCII .txt from case receipts")
    plotter.add_argument("--contact", help="mark a verified event with world x, y and z")
    plotter.add_argument("files", type=Path, nargs="+")
    plotter.add_argument("--output", type=Path, required=True)


LAB_UPDATE = "Update the PawnWire plugin in the project and restart Unreal."
LAB_ENABLE = ("For authorized setup in a disposable host, choose Tools > PawnWire > Live access > "
              "Play and control, then Lab mode.")
SETUP_ADVICE = LAB_ENABLE + " Older setup also accepts -PawnWireDrive -PawnWireSetup."


def doctor(state, required):
    caps = state.get("capabilities", {})
    providers = {a["name"]: a["status"] for a in state.get("adapters", [])}
    missing = {}
    for name in required:
        if not caps.get(name) and providers.get(name) != "ok":
            missing[name] = providers.get(name, "unavailable")
    advice = []
    missing_lab = missing.keys() & {"lab", "hold", "resume", "set", "invoke"}
    if state.get("status") != "ok" and not caps and missing_lab:
        # Without a successful describe we cannot diagnose grants or plugin age.
        return dict(status=state.get("status"), registered=providers, missing={},
                    advice=["Check doctor --local and the selected Play session before diagnosing Lab access."])
    if state.get("status") != "ok":
        advice.append("Start single-player PIE with one local player and a rendered viewport.")
    if state.get("window_minimized"):
        advice.append("The Unreal window is minimized, so shot cannot capture. Ask the user to restore it.")
    if state.get("subject", {}).get("kind", "character") != "character":
        advice.append("Grounded checks, jumps, traversal, pose setup, registered fixtures and animation reads "
                      "require a Character. Lab setup set and setup invoke require a possessed pawn.")
    if state.get("status") == "ok" and state.get("actions") == [] and not state.get("multiplayer_pie"):
        advice.append("No Enhanced Input action is mapped, so do, jump and traverse cannot work. Use key and mouse.")
    if "batch" in missing:
        advice.append("Driving needs -PawnWireDrive.")
    if state.get("status") == "ok":
        if missing_lab:
            advice.append(LAB_ENABLE if caps.get("lab") is False else LAB_UPDATE)
        elif "setup" in missing:
            advice.append(SETUP_ADVICE)
    if "frame_capture" in missing:
        advice.append("Use a rendered player viewport with capture permission.")
    if any(not x for x in state.get("companions", {}).values()):
        advice.append("Check companion dependencies and module type. Editor-only modules need PIE.")
    if any("." in k for k in missing):
        advice.append("Check the project plugin build and query adapters for declarations.")
    if state.get("adapter_errors"):
        advice.append("An adapter was refused: see adapter_errors. Rebuild the project or remove that adapter. "
                      "Single-player cases do not run until then.")
    return dict(status=state.get("status") if state.get("status") != "ok" else
                "requirements_missing" if missing or state.get("adapter_errors") else "ok",
                **{k: state[k] for k in ("window_minimized", "project", "map", "mode", "nullrhi", "drive", "subject",
                   "companions", "fixtures", "capabilities", "adapter_errors") if k in state},
                registered=providers, missing=missing, advice=advice)


# SUBJECT:PROPERTY.PATH, SUBJECT#exists, SUBJECT#attr:NAME or SUBJECT#tag:NAME, then the comparison.
PATH_CONDITION = re.compile(
    r"(?P<path>(?:actor\([^)]*\)[^:#=<>!]*|[^:#=<>!]+)(?:#exists|#attr:[^=<>!]+|#tag:[^=<>!]+|:[^=<>!]+))"
    r"\s*(?P<op>!=|>=|<=|=|>|<)\s*(?P<value>.*)", re.S)


def is_path(word):
    return ":" in word or "#" in word


def path_condition(expr):
    """The engine's {path, cmp, value}, or None when expr is not a path condition."""
    match = PATH_CONDITION.fullmatch(expr.strip())
    if not match:
        return None
    op, value = match["op"], match["value"].strip()
    if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    elif not value:
        return None
    if op in (">", "<", ">=", "<="):
        try:
            float(value)
        except ValueError:
            return None
    return dict(path=match["path"].rstrip(), cmp=op, value=value)


def paths(values):
    if len(values) > 16:
        raise ValueError("up to 16 paths")
    return values


SETUP_VERBS = ("place", "face", "inspect", "save", "restore", "call", "spawn", "remove", "reset", "set", "invoke")


def scalar(text):
    value = json.loads(text)
    if (type(value) not in (bool, int, float) or (type(value) is int and abs(value) >= 2**53)
            or not math.isfinite(value) or (type(value) is float and value == 0
            and re.search("[1-9]", text.lower().split("e")[0]))):
        raise ValueError("expected a boolean or finite number in range")
    return value


def step(words, convert):
    op, *values = words
    if op in ("hold", "resume"):
        if values:
            raise ValueError(f"{op} takes no arguments")
        return Namespace(cmd="setup", scenario=dict(operation=op, args={}))
    if op == "finish_series":
        if values:
            raise ValueError("finish_series takes no arguments")
        return Namespace(cmd=op, scenario={})
    if not values:
        raise ValueError("missing scenario arguments")
    if op == "setup":
        operation = values.pop(0)
        if operation in ("hold", "resume"):
            raise ValueError("use literal hold or resume in a plan")
        if operation == "set":
            if len(values) != 2 or not re.fullmatch(r"(?:pawn|t[\w-]+)(?:/[^/:.#\[\]]+)?:[^/:.#\[\]]+", values[0]):
                raise ValueError('setup set "SUBJECT[/Component]:Field" VALUE')
            value = scalar(values[1])
            return Namespace(cmd=op, scenario=dict(operation=operation, args=dict(path=values[0], value=value)))
        if operation == "invoke":
            if (not 2 <= len(values) <= 10 or not re.fullmatch(r"pawn|t[\w-]+", values[0])
                    or not re.fullmatch(r"PawnWireLab_[A-Za-z0-9_]{1,116}", values[1])):
                raise ValueError("setup invoke SUBJECT PawnWireLab_NAME [key=value ...]")
            inputs = {}
            for item in values[2:]:
                key, sep, text = item.partition("=")
                if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", key) or key.lower() in {k.lower() for k in inputs}:
                    raise ValueError("expected distinct named scalar inputs")
                inputs[key] = scalar(text)
            args = dict(subject=values[0], action=values[1], inputs=inputs)
            return Namespace(cmd=op, scenario=dict(operation=operation, args=args))
        if operation not in SETUP_VERBS:
            raise ValueError("unknown setup operation")
        name = ""
        if operation in ("spawn","remove","reset"):
            if not values or not values[0].endswith("."+operation):
                raise ValueError("fixture operation requires a registered NAME."+operation)
            operation="call"
        if operation in ("call", "save", "restore"):
            if not values:
                raise ValueError("missing fixture name")
            name = values.pop(0)
        data = convert(Namespace(fields=values, mode="", name=name))
        return Namespace(cmd=op, scenario=dict(operation=operation, name=name, args=data["args"]))
    extra = {}
    if op == "bind":
        extra["bind"] = values.pop(0)
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,47}", extra["bind"]) or not values:
            raise ValueError("bind LABEL FACT [arguments]")
        if is_path(values[0]):
            if len(values) != 1:
                raise ValueError("bind LABEL SUBJECT:PROPERTY")
            return Namespace(cmd=op, scenario=dict(paths=values, **extra))
    if op == "sample" and all(map(is_path, values)):
        return Namespace(cmd=op, scenario=dict(paths=paths(values), sample=True))
    if op == "expect" and is_path(values[0]):
        seconds = 0.
        if values[-1].startswith("within="):
            seconds = float(values.pop().split("=")[1])
        condition = path_condition(" ".join(values))
        if condition is None or not 0 <= seconds <= 10:
            raise ValueError("expect SUBJECT:PROPERTY=value [within=seconds]")
        return Namespace(cmd=op, scenario=dict(state=condition, within=seconds))
    name = values.pop(0)
    if op == "expect":
        seconds = 0.
        if values and values[-1].startswith("within="):
            seconds = float(values.pop().split("=")[1])
        if not 0 <= seconds <= 10 or not values:
            raise ValueError("expect NAME field=value [within=seconds]")
        extra.update(expect=convert(Namespace(fields=values, mode="", name=name))["args"], within=seconds)
        values = []
    if op == "sample":
        extra["sample"] = True
    return Namespace(cmd="adapter", scenario=dict(convert(Namespace(fields=values, mode="read", name=name)), **extra))


def overlay(items, state, ticks):
    if len(items) > 16:
        raise ValueError("too many overlays")
    rows = []
    for raw in items:
        start, key, length, *axis = raw.split(":")
        start, length = int(start), int(length)
        if start < 0 or length <= 0 or start+length > ticks:
            raise ValueError("overlay outside stroke")
        row = dict(start=start, ticks=length)
        if axis:
            matches = [a for a in state.get("actions", []) if a["name"] == key and a["type"] == "axis2d"]
            if len(matches) != 1 or len(axis) != 2 or not all(abs(float(v)) <= 1 for v in axis):
                raise ValueError("overlay needs one Axis2D binding and values in [-1,1]")
            row.update(action=matches[0]["handle"], x=float(axis[0]), y=float(axis[1]))
        else:
            row.update(key=key)
        rows.append(row)
    return rows


def samples(call, result):
    for row in result.get("rows", []):
        if row.get("cmd") != "finish_series" or "count" not in row:
            continue
        data = row["samples"] = []
        count = row["count"]
        if type(count) is not int or not 0 <= count <= 600:
            raise ValueError("invalid series length")
        while len(data) < count:
            page = call("series_page", id=result["id"], cursor=len(data))
            points = page.get("samples")
            if page.get("status") != "ok" or not points or len(data)+len(points) > count:
                row["gap"] = "series_unavailable"
                break
            data.extend(points)


def trajectory(result, spec):
    row = next((r for r in result.get("rows", []) if r.get("cmd") == "finish_series"), {})
    path = []
    missing = bool(row.get("gap") or row.get("dropped"))
    activation = None
    ended = False
    for sample in row.get("samples", []):
        f = sample["fields"]
        if spec.get("where", {}).get("count") == 1 and f.get("count") not in (0, 1):
            missing = True
        if any(f.get(k) != v or isinstance(f.get(k), bool) != isinstance(v, bool)
               for k,v in spec.get("where", {}).items()):
            ended |= bool(path)
            continue
        if "identity" in spec:
            identity = f.get(spec["identity"])
            if identity is None or (activation is not None and activation != identity):
                missing = True
                break
            activation = identity
        point = [sample["sim_s"], *(f.get(k) for k in ("x","y","z"))]
        if ended or not all(type(v) in (float,int) and math.isfinite(v) for v in point):
            missing = True
            break
        if path and not 0 < point[0]-path[-1][0] <= .15:
            missing = True
            break
        path.append(point)
    if len(path)<2:
        return dict(status="INCONCLUSIVE" if row else "UNAVAILABLE", points=path)
    segments = [(b[0]-a[0], [y-x for x,y in zip(a[1:],b[1:])]) for a,b in zip(path,path[1:])]
    velocities = [[v/dt for v in delta] for dt,delta in segments]
    lengths = [math.hypot(*delta) for _,delta in segments]
    turn = sum(math.acos(max(-1.,min(1.,sum(x*y for x,y in zip(a,b))/(math.hypot(*a)*math.hypot(*b)))))
               for a,b in zip(velocities,velocities[1:]) if math.hypot(*a)*math.hypot(*b)>1e-6)
    return dict(status="INCONCLUSIVE" if missing else "OBSERVED", points=path, activation=activation,
                length_cm=sum(lengths), turn_deg=math.degrees(turn),
                peak_cm_s=max(math.hypot(*v) for v in velocities),
                peak_cm_s2=max((math.dist(a,b)*2/(path[i+2][0]-path[i][0])
                                for i,(a,b) in enumerate(zip(velocities,velocities[1:]))),default=None))


def evaluate(result, checks, bindings):
    outcomes = []
    for item in checks:
        key, op, expected = item
        value = bindings.get(key)
        if isinstance(expected,str) and expected.startswith("$"):
            expected = bindings.get(expected[1:])
        if key.startswith("trace.") and bindings.get("trace.status") in ("INCONCLUSIVE","UNAVAILABLE"):
            verdict = bindings["trace.status"]
        elif value is None or expected is None:
            verdict = "INCONCLUSIVE" if result["status"] != "completed" else "UNAVAILABLE"
        elif op in ("==","!="):
            same = value == expected and isinstance(value,bool) == isinstance(expected,bool)
            verdict = "PASS" if same == (op=="==") else "FAIL"
        elif type(value) in (int,float) and type(expected) in (int,float):
            verdict = "PASS" if (value>expected if op==">" else value<expected) else "FAIL"
        else:
            verdict = "UNAVAILABLE"
        outcomes.append(dict(field=key, actual=value, op=op, expected=expected, verdict=verdict))
    return outcomes


def rate_notice(recorded, rows):
    """A case replays ticks, so a different frame rate changes how long each control is held."""
    best = None
    for row in rows:
        ends = [row.get(k) for k in ("press_tick", "release_tick", "press_sim_s", "release_sim_s")]
        if row.get("cmd") != "inputs" or any(type(v) not in (int, float) for v in ends):
            continue
        ticks, seconds = ends[1] - ends[0], ends[3] - ends[2]
        # A few frames say nothing about the rate. Take the longest schedule.
        if ticks >= 10 and seconds > 0 and (not best or ticks > best[0]):
            best = ticks, seconds
    if not recorded or not best:
        return None
    rate = best[0] / best[1]
    if max(rate, recorded) / min(rate, recorded) <= 1.25:
        return None
    return f"Recorded at {recorded:.0f} fps, replayed at {rate:.0f}. Movement may differ."


def distance_to_path(points, anchor, dims=3):
    """Continuous closest approach along measured straight segments only."""
    best = math.inf
    for a,b in zip(points,points[1:]):
        start = [v-q for v,q in zip(a[1:1+dims],anchor)]
        delta = [v-u for u,v in zip(a[1:1+dims],b[1:1+dims])]
        size = sum(v*v for v in delta)
        t = max(0.,min(1.,-sum(v*d for v,d in zip(start,delta))/size)) if size else 0.
        best = min(best,math.hypot(*(v+t*d for v,d in zip(start,delta))))
    return best


def spatial(trace, spec, bindings):
    if trace["status"] != "OBSERVED":
        return
    def position(name):
        return [bindings.get(name+"."+axis) for axis in "xyz"]
    path=trace["points"]
    if "target" in spec:
        point=position(spec["target"])
        if None not in point:
            trace["closest_cm"]=distance_to_path(path,point)
            trace["target"]=point
    if "obstacle" in spec:
        obj=spec["obstacle"]
        point=position(obj["label"])
        radius=bindings.get(obj["label"]+".radius_cm")
        body=bindings.get(obj["body"]+".radius_cm")
        if None not in point and all(type(r) in (int,float) and r > 0 for r in (radius,body)):
            trace["obstacle"]=point
            trace["radius_cm"]=radius
            trace["side_cm"]=distance_to_path(path,point,2)
            trace["clearance_cm"]=trace["side_cm"]-radius-body


def motion_samples(call, result, index):
    # Retrieve pages only after the engine completes the run.
    for receipt in result.get("rows", []):
        summary = receipt.get("motion")
        if isinstance(summary, dict) and summary.get("index") == index:
            if "gap" in summary.get("events","").split(",") or summary.get("segments",1) != 1:
                return {"status":"INCONCLUSIVE","points":[]}
    rows=[]
    cursor=0
    for _ in range(500):
        page=call("motion_show",id=result["id"],index=index,cursor=cursor)
        if page.get("status")!="ok" or page.get("drops"):
            return {"status":"INCONCLUSIVE","points":[]}
        rows.extend(page["samples"])
        if "next" not in page:
            break
        if not cursor < page["next"] <= 12000:
            raise ValueError("invalid motion cursor")
        cursor=page["next"]
    entries={}
    for r in rows:
        if r["event"]=="lost" or any(k in r.get("derived","") for k in ("gap","state_change")):
            return {"status":"INCONCLUSIVE","points":[]}
        entries[r["sim_s"]]=dict(sim_s=r["sim_s"],fields=dict(zip("xyz",r["pos"])))
    return trajectory({"rows":[dict(cmd="finish_series",samples=list(entries.values()))]},{})


def load_case(file, *, strict=False):
    if not file.name.endswith(".pw.json") or file.stat().st_size>65536:
        raise ValueError("expected .pw.json up to 64 KiB")
    with file.open("rb") as stream:
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError("case exceeds 64 KiB")
    def pairs(items):
        if strict or any(k in ("start", "draft") or (k == "requires" and isinstance(v, list)
                         and "start_guard" in v) for k, v in items):
            return lab_setup.unique(items)
        return dict(items)
    doc = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=pairs)
    if isinstance(doc, dict) and "draft" in doc:
        raise ValueError("not_a_case: review the draft before running a case")
    if not strict and isinstance(doc, dict) and "start" in doc:
        doc = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=lab_setup.unique)
    version = doc.get("version") if isinstance(doc, dict) else None
    if type(version) is not int:
        raise ValueError(f"not_a_case: {file.name} has no \"version\", which every PawnWire case starts with (1 or 2).")
    return doc


def allowed_errors(doc):
    """The errors a case expects. Only the case can excuse one, and only by category and text."""
    allow = doc.get("allow_errors", [])
    if not isinstance(allow, list) or len(allow) > 8 or any(
            not isinstance(e, dict) or set(e) != {"category", "contains"}
            or not all(isinstance(v, str) for v in e.values())
            or not e["category"] or not 8 <= len(e["contains"]) <= 256 for e in allow):
        raise ValueError("allow_errors needs up to 8 entries of category and contains (8 to 256 characters)")
    return allow


def expand(doc, variant_name):
    if "start" in doc or (isinstance(doc.get("requires"), list) and "start_guard" in doc["requires"]):
        guarded.validate(doc)
        guarded.require(variant_name == "main")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", variant_name):
        raise ValueError("invalid variant")
    if type(doc.get("version")) is not int or doc["version"] != 1:
        raise ValueError(f"unknown case version {json.dumps(doc.get('version'))[:20]}: this CLI reads 1 and 2")
    variant = doc.get("variants",{"main":{}})[variant_name]
    checks = variant.get("checks", doc.get("checks",[]))
    if not isinstance(checks,list) or any(not isinstance(c,list) or len(c)!=3 for c in checks):
        raise ValueError("expected a list of three-part assertions")
    if not isinstance(doc.get("requires",[]),list) or not all(isinstance(k,str) for k in doc.get("requires",[])):
        raise ValueError("expected a list of capability names")
    for key,op,expected in checks:
        if type(expected) not in (str, bool, int, float) or isinstance(expected,float) and not math.isfinite(expected):
            raise ValueError("expected a finite scalar assertion")
        if not isinstance(key,str) or op not in ("==","!=",">","<"):
            raise ValueError("invalid assertion")
    if not isinstance(doc["steps"], list):
        raise ValueError("expected a list of case steps")
    allowed_errors(doc)
    recorded = doc.get("recorded_fps")
    if "recorded_fps" in doc and not (type(recorded) in (int, float) and 1 <= recorded <= 1000):
        raise ValueError("recorded_fps is the frame rate of the recording, a number from 1 to 1000. "
                         "Remove it to run the case without the comparison")
    if "motion_index" in doc and (type(doc["motion_index"]) is not int or doc["motion_index"] < 0):
        raise ValueError("invalid motion index")
    spec = doc.get("trajectory", {})
    if not isinstance(spec, dict) or not isinstance(spec.get("where", {}), dict):
        raise ValueError("invalid trajectory filters")
    if any(k in spec and not isinstance(spec[k],str) for k in ("target","identity")):
        raise ValueError("expected trajectory field names")
    if not isinstance(spec.get("last",[]),list) or not all(isinstance(k,str) for k in spec.get("last",[])):
        raise ValueError("expected a list of trajectory fields")
    if "obstacle" in spec and not all(isinstance(spec["obstacle"].get(k), str) for k in ("label", "body")):
        raise ValueError("obstacle requires label and body bindings")
    program = []
    names = set()
    for cmd in doc["steps"]:
        if isinstance(cmd,dict):
            if cmd.get("cmd") == "setup" and ("args" in cmd or "operation" in cmd):
                raise ValueError("raw batch steps are unavailable in cases")
            cmd=cmd.get(variant_name,cmd.get("*",""))
            if cmd == "":
                continue
        words = shlex.split(cmd) if isinstance(cmd, str) else []
        if not words or ";" in cmd or words[0] == "repeat":
            raise ValueError("one instruction per case step")
        if "--optional" in words:
            raise ValueError("a case step cannot be --optional: every step of a case has to succeed")
        first = words[0]
        if first in ("hold", "resume") or (first == "setup" and words[1:2] in (["hold"], ["resume"])):
            raise ValueError("hold and resume require a plan outside a case")
        if first == "setup" and (len(words) < 2 or words[1] not in SETUP_VERBS):
            raise ValueError("unknown setup operation")
        if first == "bind":
            if len(words) < 3 or words[1] in names:
                raise ValueError("expected unique fact binding")
            names.add(words[1])
        program.append(cmd)
    if not program:
        raise ValueError("empty case")
    return program, checks


def authorize(commands, case):
    """Check the actual commands after plan shortcuts and fixture aliases expand."""
    operations = set()
    for command in commands:
        if command.cmd == "setup":
            if command.scenario["operation"] not in SETUP_VERBS:
                raise ValueError("unknown setup operation")
            operations.add(command.scenario["operation"])
            if not case.allow_setup:
                raise ValueError("review setup and pass --allow-setup")
        if command.cmd == "shot" and not case.frames:
            raise ValueError("review frames and pass --frames")
    return operations


def compile_case(doc, args, parse, compile_plan):
    program, checks = expand(doc, args.variant)
    if "start" in doc:
        guarded.require(not args.frames and not getattr(args, "lab_setup", None) and not args.allow_setup)
        program = program[1:]
    plan=parse(["plan","; ".join(program),"--delta","off","--profile","--timeout",str(doc.get("timeout",30))]
               +(["--sheet","2x2"] if args.frames else []))
    plan.allow_errors=allowed_errors(doc)
    compiled=compile_plan(plan, case=True)
    operations=authorize(compiled.commands, args)
    if "start" in doc:
        lab_setup.validate_body(compiled.commands)
        start = dict(doc["start"], project=doc["project"])
        compiled.commands.insert(0, Namespace(cmd="guard", scenario={"args": start}))
        compiled.parts.insert(0, "guard start")
    return plan, compiled, checks, operations


def prepare_case(args, parse, compile_plan):
    if not getattr(args, "lab_setup", None):
        return None
    if not args.allow_setup:
        raise ValueError("review Lab setup and pass --allow-setup")
    if args.frames or getattr(args, "validate", False) or getattr(args, "preflight", False):
        raise ValueError("managed setup requires a live case without frames")
    doc = load_case(args.file, strict=True)
    if doc["version"] != 1 or {"trajectory", "motion_index", "allow_errors"} & doc.keys():
        raise ValueError("Lab setup requires a version 1 case without trajectory or allow_errors")
    plan, compiled, checks, operations = compile_case(doc, args, parse, compile_plan)
    lab_setup.validate_body(compiled.commands)
    compiled.source_steps = [i for i, step in enumerate(doc["steps"], 1)
                             if not isinstance(step, dict) or step.get(args.variant, step.get("*", "")) != ""]
    return doc, plan, compiled, checks, operations, lab_setup.load(args.lab_setup)


def run(call, args, parse, compile_plan, run_plan, metrics):
    started = time.perf_counter()
    managed = getattr(args, "_managed", None) or prepare_case(args, parse, compile_plan)
    prepared = getattr(args, "_prepared", None)
    doc = prepared[0] if prepared else managed[0] if managed else load_case(args.file)
    if getattr(args,"preflight",False):
        if doc["version"]!=2:
            raise ValueError("case preflight requires version 2")
        if __package__:
            from . import peers
        else:
            import peers
        return peers.run(call,doc,args.allow_setup,preflight=True)
    if doc.get("version")==2:
        if args.target is not None:
            raise ValueError("--target requires a version 1 case")
        if __package__:
            from . import peers
        else:
            import peers
        peers.validate_setup(doc,args.allow_setup)
        if args.variant!="main" or args.frames:
            raise ValueError("multiplayer cases require main without frames")
        dest=args.output or Path("Saved/PawnWire/Cases")/(args.file.stem+"-main.json")
        dest.parent.mkdir(parents=True,exist_ok=True)
        with dest.open("x",encoding="utf8") as out:
            result=peers.run(call,doc,args.allow_setup)
            json.dump(result,out)
        result["path"]=str(dest)
        return result
    if managed:
        _, plan, compiled, checks, operations, setup = managed
    elif prepared:
        _, plan, compiled, checks, operations = prepared
    else:
        plan, compiled, checks, operations = compile_case(doc, args, parse, compile_plan)
    state=call("describe")
    if state.get("multiplayer_pie"):
        return finalize(dict(status="single_player_only",
                             alternative="write a version 2 case, or pw play start --single"), [], verify=True)
    requirements = ["scenario", "batch", *doc.get("requires", [])]
    if any(step.cmd == "inputs" for step in compiled.commands):
        requirements.append("inputs")
    if args.frames:
        requirements.append("frame_capture")
    if managed:
        requirements.extend(("lab", "prepare"))
    if operations:
        requirements.append("setup")
    for verb in ("set", "invoke"):
        if verb in operations:
            requirements.extend(("lab", verb))
    diag = doctor(state, requirements)
    if diag["status"]!="ok":
        return finalize(diag, [], verify=True, modified=state.get("modified"))
    level = re.sub(r"^UEDPIE_\d+_", "", state["map"])
    differs = [f"the case wants {key} {wanted!r}, but Unreal has {found!r}" for key, wanted, found in
               (("project", doc.get("project", state["project"]), state["project"]), ("map", doc.get("map") or level, level))
               if wanted != found]
    if differs:
        raise ValueError(f"case_host_mismatch: {'; '.join(differs)}.")
    if args.target is not None and args.target != state["target"]:
        return finalize(dict(status="stale_target"), [], verify=True, modified=state.get("modified"))
    if managed:
        lab_setup.attach(call, state, setup, compiled)
        plan.managed_world = state["world"]
    guarded_run = "start" in doc
    if prepared:
        if state["world"] != args._suite_world or state["target"] != args._suite_target:
            raise ValueError("stale_target")
        plan.managed_world = state["world"]
        if not guarded_run:
            guarded.attach_control(call, state, compiled, checks)
    if guarded_run:
        guarded.attach(call, state, compiled)
        plan.managed_world = state["world"]
        args._guarded = True
    plan.target=state["target"]
    dest=args.output or Path("Saved/PawnWire/Cases")/(args.file.stem+"-"+args.variant+".json")
    dest.parent.mkdir(parents=True,exist_ok=True)
    with dest.open("x",encoding="utf8") as out:
        result=run_plan(lambda op,**kw: state if op=="describe" else call(op,**kw),plan,compiled)
        if args.frames and result["status"]=="completed" and not result.get("sheet"):
            result["status"]="sheet_unavailable"
        result.update(variant=args.variant, map=state["map"],project=state["project"])
        # A notice only. Many cases do not depend on distance, so the verdict stays.
        if notice := rate_notice(doc.get("recorded_fps"), result.get("rows", [])):
            result["notice"] = notice
        bindings={}
        if managed and type(result.get("step")) is int and 1 < result["step"] <= len(compiled.commands):
            result["case_step"] = compiled.source_steps[result["step"] - 2]
        for step,row in zip(compiled.commands,result.get("rows",[])):
            if (managed or guarded_run or prepared) and (step.cmd != "adapter" or not lab_setup.fact_matches(step, row)):
                continue
            label = getattr(step, "scenario", {}).get("bind")
            if label:
                bindings.update({label+"."+k:v for k,v in row.get("fields",{}).items()})
                if row.get("cmd")=="bind" and row.get("value") is not None:
                    bindings[label] = row["value"]    # A path holds one value.
            if not managed and "adapter" in row:
                event=row["adapter"]
                bindings.update({event["name"]+"."+k:v for k,v in event["fields"].items()})
            if not managed and "motion" in row and isinstance(row["motion"],dict):
                bindings.update({"motion."+k:v for k,v in row["motion"].items()})
                bindings["motion.drops"]=row.get("drops")
        if "trajectory" in doc or "motion_index" in doc:
            spec=doc.get("trajectory",{})
            trace=(motion_samples(call,result,doc["motion_index"]) if "motion_index" in doc and
                   result["status"]=="completed" else trajectory(result,spec))
            spatial(trace,spec,bindings)
            for field in spec.get("last",[]):
                values=[s["fields"][field] for r in result.get("rows",[]) if r["cmd"]=="finish_series"
                        for s in r.get("samples",[]) if field in s["fields"] and
                        all(s["fields"].get(k)==v for k,v in spec.get("where",{}).items())]
                if values:
                    bindings["trace."+field]=values[-1]
            for field in ("clearance_cm","closest_cm","side_cm"):
                if field in trace:
                    bindings["trace."+field]=trace[field]
            result["trajectory"]=trace
            bindings["trace.status"]=trace["status"]
            bindings["trace.activation"]=trace.get("activation")
            bindings["trace.turn_deg"]=trace.get("turn_deg")
        verify = bool(checks)
        if "trajectory" in result and not any(c[0]=="trace.status" for c in checks):
            checks = [*checks, ["trace.status","==","OBSERVED"]]
        result["checks"]=evaluate(result,checks,bindings)
        result["bindings"]=bindings
        rows = result.get("rows", [])
        outcomes = []
        if state.get("history_unknown"):
            result["history_unknown"] = True
        modified = state.get("modified",False)
        setup_gap = False
        for step,part,row in zip(compiled.commands,compiled.parts,rows):
            if row.get("skipped"):
                continue
            if step.cmd == "setup":
                operation = step.scenario["operation"]
                if "inherited_modified" in result:
                    if row.get("cmd") != "setup" or row.get("operation") != operation:
                        setup_gap = True
                elif operation not in ("save", "inspect"):
                    # Legacy hosts do not report whether the callback actually ran.
                    modified = True
            if row.get("status")=="condition_failed" and row.get("check"):
                outcomes.append((row["check"],"FAIL"))
            elif row.get("cmd")=="expect" and row.get("status")=="ok" and row.get("check"):
                outcomes.append((row["check"],"PASS"))
            elif step.cmd=="shape" and step.check and row.get("cmd")=="shape" and row.get("status")=="ok":
                outcomes.append((part.strip(),"PASS"))
        verify = verify or bool(outcomes)
        outcomes.extend((c["field"],c["verdict"]) for c in result["checks"])
        result["execution_status"] = result["status"]
        if not managed and state.get("setup"):
            result.setdefault("setup", state["setup"])
        if any(row.get("release_unavailable") or row.get("cleanup") is False or
               (row.get("cmd") == "inputs" and not row.get("skipped") and row.get("cleanup") is not True)
               for row in rows):
            result["cleanup"] = False
        gap = None
        if len(rows) != len(compiled.commands) or any(row.get("step") != i or not row.get("cmd")
                                             for i,row in enumerate(rows,1)):
            gap = "incomplete_steps"
        elif result.get("cleanup") is not True:
            gap = "cleanup_unconfirmed"
        elif setup_gap:
            gap = "missing_evidence"
        elif not verify and any(c["verdict"]!="PASS" for c in result["checks"]):
            gap = "missing_evidence"
        if managed or guarded_run or prepared:
            gap = gap or lab_setup.evidence_gap(result, state, compiled.commands, plan.batch_id)
            if prepared and result.get("suite_case") is not True:
                gap = "missing_suite_evidence"
            if gap and result.get("lab_managed"):
                result.setdefault("fix", "Verify the starting state in a fresh Play before repeating.")
        else:
            gap = gap or batch_gap(result, state)
        if (managed or guarded_run or prepared) and result["status"] in ("ok", "delivered", "condition_failed"):
            result["status"] = "invalid_lab_receipt"
        if gap and (guarded_run or prepared):
            result["evidence_gap"] = gap
        finalize(result, outcomes, verify=verify, modified=modified, gap=gap)
        if result["status"]=="completed" and result["verdict"] in ("FAIL","INCONCLUSIVE"):
            result["status"]="assertion_failed" if result["verdict"]=="FAIL" else "inconclusive"
        result["client"] = dict(metrics, wall_ms=(time.perf_counter()-started)*1000,
                                requests=sum(x["count"] for x in metrics["ops"].values()),
                                polls=metrics.get("polls", 0))
        json.dump(result,out,allow_nan=False)
        if prepared:
            args._suite_receipt = result
    writes = [r for r in rows if r.get("operation") in ("set", "invoke")]
    return dict(**({"writes": writes} if writes else {}), status=result["status"],receipt=str(dest),variant=args.variant,checks=result["checks"],
                frames=sum(r.get("cmd")=="shot" and bool(r.get("path")) for r in result.get("rows",[])),
                sheet=result.get("sheet"),sheet_error=result.get("sheet_error"),
                step=result.get("step"),setup=result.get("setup"),client=result["client"],
                **{k:result[k] for k in ("reason","execution_status","verdict","verdict_reason","first_failure",
                   "clean_pass","modified","diagnostics","cleanup","world","id","notice",*BATCH_EVIDENCE,*lab_setup.EVIDENCE,"truncated") if k in result})


def ascii_plot(views, labels):
    lines = ["Paths in cm   " + "   ".join(f"{i+1} {label}" for i,label in enumerate(labels)),
             "O obstacle   T target   X contact   * overlap   axes scaled independently"]
    for view in views:
        lines.append(view["caption"].replace("·","/"))
        grid = [[" "] * 86 for _ in range(14)]
        points = [p for path in view["paths"] for p in path] + [(x,y) for _,x,y,_ in view["markers"]] + view["hits"]
        def scale(i, size):
            low = min(p[i] for p in points)
            high = max(p[i] for p in points)
            return lambda p: round((p[i]-low)*size/(high-low)) if high>low else size//2
        x, y = scale(0,85), scale(1,13)
        for i,path in enumerate(view["paths"]):
            for a,b in zip(path,path[1:]):
                dx,dy = x(b)-x(a), y(b)-y(a)
                n = max(1,abs(dx),abs(dy))
                for j in range(n+1):
                    row = grid[y(a)+round(j*dy/n)]
                    col = x(a)+round(j*dx/n)
                    row[col] = str(i+1) if row[col] in (" ",str(i+1)) else "*"
        for key,u,v,_ in view["markers"]:
            grid[y((u,v))][x((u,v))] = key[0].upper()
        for hit in view["hits"]:
            grid[y(hit)][x(hit)] = "X"
        lines.extend("|"+"".join(row)+"|" for row in grid)
    return "\n".join(lines)+"\n"


def compare(base, other):
    """Compare only the common time span measured from each first sample."""
    a, b = base["points"], other["points"]
    times = sorted(set(p[0]-row[0][0] for row in (a,b) for p in row))
    stop = min(row[-1][0]-row[0][0] for row in (a,b))

    def at_times(row):
        i = 0
        for t in times:
            if t > stop:
                break
            while i+2 < len(row) and row[i+1][0]-row[0][0] < t:
                i += 1
            u, v = row[i:i+2]
            fraction = (t-(u[0]-row[0][0])) / (v[0]-u[0])
            yield [x+fraction*(y-x) for x,y in zip(u[1:], v[1:])]

    distances = [math.dist(u,v) for u,v in zip(at_times(a),at_times(b))]
    return dict(common_s=stop, initial_cm=distances[0], max_separation_cm=max(distances),
                final_common_cm=distances[-1],
                anchors_changed=any(base.get(k) != other.get(k) for k in ("target","obstacle","radius_cm")))


def plot(files, output, contact=None):
    from html import escape
    fmt = output.suffix.lower()
    if not 1 <= len(files) <= 4 or fmt not in (".svg",".txt",".png"):
        raise ValueError("one to four receipts and .svg, .txt or .png required")
    runs=[json.loads(p.read_text(encoding="utf8")) for p in files]
    for p, r in zip(files, runs):
        if not isinstance(r, dict) or not {"project", "map", "trajectory"} <= r.keys():
            raise ValueError(f"not_a_receipt: {p.name} is not the saved result of a case with a trajectory. plot reads the "
                             "JSON file that case writes to Saved/PawnWire/Cases.")
    if len({(r["project"],re.sub(r"^UEDPIE_\d+_","",r["map"])) for r in runs})!=1:
        raise ValueError("incompatible project or map")
    traces=[r["trajectory"] for r in runs]
    if any(t["status"]!="OBSERVED" or not 2<=len(t["points"])<=600 for t in traces):
        raise ValueError("incomplete series")
    for trace in traces:
        for point in trace["points"]:
            if len(point) != 4 or any(type(v) not in (int,float) or not math.isfinite(v) for v in point):
                raise ValueError("invalid point")
        if any(a[0] >= b[0] for a,b in zip(trace["points"],trace["points"][1:])):
            raise ValueError("invalid sample times")
    colors=["#007466","#b44a14","#5440ae","#7e395b"]
    svg=['<svg xmlns="http://www.w3.org/2000/svg" width="1050" height="760" viewBox="0 0 1050 760">',
         '<rect width="100%" height="100%" fill="#f6f8fa"/><g font-family="Segoe UI, sans-serif" fill="#19283a">',
         '<text x="44" y="43" font-size="24">World trajectory · centimetres</text>']
    points=[p for t in traces for p in t["points"]]
    hits = []
    if contact:
        for run in runs:
            events = [r["adapter"] for r in run["rows"] if r.get("adapter",{}).get("name")==contact]
            if len(events) != 1 or run["status"] != "completed":
                raise ValueError("expected one verified contact event per completed run")
            xyz = [events[0]["fields"][key] for key in "xyz"]
            if not all(type(v) in (int,float) and math.isfinite(v) for v in xyz):
                raise ValueError("invalid contact position")
            hits.append(xyz)
            points.append([0,*xyz])
    for key in ("obstacle","target"):
        if key in traces[0]:
            points.append([0,*traces[0][key]])
    if "obstacle" in traces[0]:
        x,y,z = traces[0]["obstacle"]
        radius = traces[0]["radius_cm"]
        points.extend([[0,x-radius,y-radius,z],[0,x+radius,y+radius,z]])
    for i,r in enumerate(runs):
        svg.append(f'<text x="{44+248*i}" y="78" fill="{colors[i]}">{escape(r["variant"][:24])}</text>')
    views = []
    for axis,y,title in ((2,114,"Top · X / Y"),(3,429,"Side · X / Z")):
        xmin,xmax=min(p[1] for p in points),max(p[1] for p in points)
        low,high=min(p[axis] for p in points),max(p[axis] for p in points)
        scale=min(900/max(xmax-xmin,1),215/max(high-low,1))
        caption = f"{title}    ·    X {xmin:.0f} to {xmax:.0f}    ·    vertical {low:.0f} to {high:.0f}"
        view = dict(caption=caption, y=y, paths=[], markers=[], hits=[])
        views.append(view)
        svg.append(f'<text x="44" y="{y}">{title}    ·    X {xmin:.0f} to {xmax:.0f}    ·    vertical {low:.0f} to {high:.0f}</text>')
        svg.append(f'<rect x="44" y="{y+15}" width="960" height="258" fill="white" stroke="#ccdae6"/>')
        for key in ("obstacle","target"):
            if key not in traces[0]:
                continue
            pos=traces[0][key]
            cx=524+(pos[0]-(xmin+xmax)/2)*scale
            cy=y+144-(pos[axis-1]-(low+high)/2)*scale
            radius=traces[0]["radius_cm"]*scale if axis==2 and key=="obstacle" else 5
            view["markers"].append((key,cx,cy,radius))
            svg.append(f'<circle cx="{cx}" cy="{cy}" r="{radius}" fill="#d0bba2" opacity=".55"/>')
            svg.append(f'<text x="{cx}" y="{cy-10}" text-anchor="middle" font-size="12">{key}</text>')
        for i,t in enumerate(traces):
            coords=[(524+(p[1]-(xmin+xmax)/2)*scale,y+144-(p[axis]-(low+high)/2)*scale) for p in t["points"]]
            view["paths"].append(coords)
            pts=" ".join(f"{x:.2f},{v:.2f}" for x,v in coords)
            dash='stroke-dasharray="7 5"' if i else ""
            svg.append(f'<polyline points="{pts}" {dash} fill="none" stroke="{colors[i]}" stroke-width="3"/>')
            svg.append(f'<circle cx="{coords[-1][0]}" cy="{coords[-1][1]}" r="5" fill="{colors[i]}"/>')
        for i,hit in enumerate(hits):
            x=524+(hit[0]-(xmin+xmax)/2)*scale
            v=y+144-(hit[axis-1]-(low+high)/2)*scale
            view["hits"].append((x,v))
            svg.append(f'<path d="M{x-6} {v-6}l12 12m0 -12l-12 12" stroke="{colors[i]}" stroke-width="3"/>')
    svg.append('<text x="44" y="738">Dots mark final samples. Crosses mark reported contacts. Anchors and approximate envelope use the first run.</text></g></svg>')
    labels = [r["variant"][:24] for r in runs]
    if fmt == ".png":
        if __package__:
            from .sheet import trajectory_png
        else:
            from sheet import trajectory_png
        trajectory_png(output, views, labels, colors)
    else:
        with output.open("x", encoding="utf8") as file:
            file.write("\n".join(svg) if fmt == ".svg" else ascii_plot(views,labels))
    return dict(status="ok",path=str(output),
                comparisons=[compare(traces[0],t) for t in traces[1:]],
                runs=[{k:v for k,v in t.items() if k!="points"} for t in traces])
