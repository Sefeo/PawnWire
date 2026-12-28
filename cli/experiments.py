# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Compile bounded experiments to ordinary guarded PawnWire plan steps."""
import argparse
import copy
import math
import operator
import re
import shlex


MEASURES = ("holes", "regions", "end0_angle", "end1_angle", "end0_cap", "end1_cap", "width", "height", "bow", "mid", "tip0", "tip1", "aspect", "bow_ratio", "symmetry", "asymmetry", "roughness",
            "concavity", "taper", "fill", "dw", "dh", "db", "world_change", "change")
COMPARISONS = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}


def pitch_sign(value):
    if value not in ("1", "-1"):
        raise argparse.ArgumentTypeError("use -1 or 1 for axis direction, --pitch-deg for absolute pitch")
    return int(value)


def duration_options(parser, default=1, *, probe=False):
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--ticks", type=int, default=default, help="duration in game ticks")
    aliases = ["--hold"] if probe else []
    group.add_argument("--seconds", *aliases, dest="hold" if probe else "hold_s",
                       type=float, help="duration in simulation seconds (.01..5)")
    return group


def anchor(value):
    if value in ("occupied", "left", "right", "top", "bottom"):
        return value
    if (re.fullmatch(r"(?:[01]|[01]?\.\d+),(?:[01]|[01]?\.\d+)", value)
            and all(0 <= float(v) <= 1 for v in value.split(","))):
        return value
    raise argparse.ArgumentTypeError("use occupied,left,right,top,bottom or u,v in 0..1")


# These keep working, but no further work goes into them. The main help leaves them out.
FROZEN = ("experiment", "explore")
# What the others do, in the reader's words. The main help shows these.
ABOUT = dict(gesture="aim at a mesh, hold a key and drag, then report what changed",
             frame="turn and walk until a mesh fills part of the view",
             aim="turn the camera to a mesh")


def register(sub):
    for name in ("gesture", "experiment", "explore", "frame", "aim"):
        if name in FROZEN:
            p = sub.add_parser(name, description=f"{name} using a bound mesh watch and gameplay input (frozen, unproven)")
            p.add_argument("--watch", required=True)
        else:
            p = sub.add_parser(name, help=ABOUT[name], description=ABOUT[name])
            # One target. parse() refuses none, so that a plan can see which step named one.
            target = p.add_mutually_exclusive_group()
            target.add_argument("filter", nargs="?", metavar="FILTER",
                                help="the one mesh whose material, component or component class name holds TEXT, as in track")
            target.add_argument("--mesh", metavar="HANDLE", help="a mesh handle from find or surfaces")
            target.add_argument("--watch", help="a mesh already bound by track")
            if name in ("aim", "gesture"):
                p.add_argument("--allow-miss", action="store_true", help="permit input against cover blocking the target")
            if name == "aim":
                p.add_argument("--instance-at", type=point3, help="one instance within 50 cm of listed X,Y,Z")
                target.add_argument("--at", type=point3, help="a world place as X,Y,Z in centimetres")
                p.add_argument("--instance", type=instance_index,
                               help="current occupant of the index given by nearby --instances")
                p.add_argument("--require-hit", action="store_true",
                               help="stop the plan unless the mesh is under the crosshair")
        p.add_argument("--look", default="IA_MouseLook")
        p.add_argument("--pitch-sign", type=pitch_sign, default=-1, help="look axis direction (default -1)")
        p.add_argument("--target")
        p.add_argument("--timeout", type=float, default=45)
        p.add_argument("--no-save", action="store_true")
        if name == "frame":
            p.add_argument("--point", metavar="{center}", default="center",
                           help="center only, including with --look-only. Use aim --point for other anchors")
        elif name != "explore":
            p.add_argument("--point", help="center, occupied, left/right/top/bottom or u,v from upper left (0..1)", type=lambda s: s if s == "center" else anchor(s), default=None)
        else:
            p.add_argument("--anchors", default="occupied,left,right", help="comma-separated names or semicolon-separated u,v points")
            p.add_argument("--max-trials", type=int, default=12)
            p.add_argument("--directions", default="right,left,up,down")
            p.add_argument("--continue-noop", action="store_true",
                           help="continue after exactly unchanged geometry only if no-op inputs never affect undo history")
        if name == "explore":
            p.set_defaults(width=800, shots=False, restore_view=True)
        else:
            p.add_argument("--width", type=int, default=800)
            p.add_argument("--shots", action="store_true")
        p.set_defaults(sheet=None, save=None, probe=False, engine=True, delta="compact")
        if name == "frame":
            p.add_argument("--output", help="capture once to a new .png file (implies --shots)")
            framing = p.add_mutually_exclusive_group()
            framing.add_argument("--fill", type=float, default=.45, help="viewport fraction 0.05..0.9 (default 0.45)")
            framing.add_argument("--look-only", action="store_true", help="adjust view without walking or resizing")
            p.add_argument("--move", default="IA_Move")
            p.add_argument("--margin", type=float, default=.025)
            p.add_argument("--avoid-hud", action="store_true")
            p.add_argument("--avoid-pawn", action="store_true")
        if name in ("gesture", "experiment", "explore"):
            p.add_argument("--hold", required=name != "experiment")
            if name != "explore":
                p.add_argument("--restore-view", action=argparse.BooleanOptionalAction, default=True)
        if name == "gesture":
            duration_options(p, None)
            p.add_argument("--drag", required=True, help="per-tick dx,dy,ticks, e.g. --drag=-2,0,8 or slash-separated segments")
        if name in ("experiment", "explore"):
            for phase in ("ambient", "edit", "undo"):
                p.add_argument("--"+phase+"-tolerance", type=float, help=phase+" threshold in cm")
            p.add_argument("--undo", required=True, help="known gameplay undo key")
            p.add_argument("--magnitude", type=float, default=40 if name=="explore" else 60)
            duration_options(p, 15)
            p.add_argument("--tolerance", type=float, default=3, help="fallback threshold in cm")
            p.add_argument("--ambient", type=float, nargs="?", const=.4, metavar="SECONDS",
                           default=.3, help="sample idle motion before edits")
            if name == "explore":
                p.set_defaults(trial=None, modes=1, cycle=None, keep_best=None, minimize=None, weight=[],
                               target_range=[], require=[], point=None)
                continue
            inputs = p.add_mutually_exclusive_group()
            inputs.add_argument("--gestures", help="comma-separated directions (default right,left,up,down)")
            inputs.add_argument("--trial", action="append", metavar="STEPS",
                                help="repeatable input sequence, e.g. 'key J; stroke 1,0,5 --hold K'")
            p.add_argument("--ocr-region", choices=OCR_REGIONS)
            p.add_argument("--ocr", action="store_true", help="compare local Windows OCR on trial frames")
            objective = p.add_mutually_exclusive_group()
            objective.add_argument("--maximize", "--keep-best", dest="keep_best", choices=MEASURES,
                                   help="replay the highest eligible trial after verified undo (one mode)")
            objective.add_argument("--minimize", choices=MEASURES, help="replay the lowest eligible trial (one mode)")
            p.add_argument("--weight", action="append", default=[], metavar="MEASURE=SIGNED_WEIGHT",
                           help="combine range-normalized measures, negative minimizes")
            p.add_argument("--target-range", action="append", default=[], metavar="MEASURE=LOW..HIGH")
            p.add_argument("--require", action="append", default=[], metavar="EXPR",
                           help="filter trials, e.g. 'width>=100' (repeatable)")
            p.add_argument("--cycle")
            p.add_argument("--modes", type=int, default=1)
            p.add_argument("--sheet", choices=["2x2"])


def trial_inputs(a, parser, timing):
    if a.trial:
        trials = {}
        for index, program in enumerate(a.trial, 1):
            steps = []
            for part in program.split(";"):
                try:
                    words = shlex.split(part)
                except ValueError as error:
                    parser.error(str(error))
                count = 1
                if words and words[0] == "repeat":
                    if len(words) < 3 or not re.fullmatch(r"[1-9]|[1-3][0-9]|4[0-8]", words[1]):
                        parser.error("invalid trial repeat")
                    count, words = int(words[1]), words[2:]
                if not words or (words[0] not in ("key", "do", "mouse", "stroke", "wait", "until", "read")
                                 and words[:2] != ["await", "stable"]):
                    parser.error("trial requires input, wait, until, read or await stable steps")
                if words[0] == "stroke" and a.hold and not any(w.split("=")[0] == "--hold" for w in words):
                    words.extend(["--hold", a.hold])
                steps.extend([shlex.join(words)] * count)
            if not any(s.startswith(("stroke ", "mouse ", "key ", "do ")) for s in steps):
                parser.error("each trial requires an input")
            trials[f"trial{index}"] = steps
        return trials
    if not a.hold:
        parser.error("directional experiments require --hold")
    names = (a.gestures if a.gestures is not None else "right,left,up,down").split(",")
    v = a.magnitude / a.ticks
    vectors = dict(right=(v, 0), left=(-v, 0), up=(0, v), down=(0, -v))
    if any(n not in vectors for n in names) or len(names) != len(set(names)):
        parser.error("use distinct directions from right,left,up,down")
    return {n: [f"stroke {vectors[n][0]},{vectors[n][1]},{a.ticks} --hold {a.hold}{timing}"] for n in names}


MESH_HANDLE = re.compile(r"f[0-9A-F]{8}-[0-9]+|m[0-9a-f]{8}")    # As find and surfaces give them.


def point3(text):
    """A world place typed as X,Y,Z."""
    try:
        values = [float(part) for part in text.split(",")]
    except ValueError:
        values = []
    if len(values) != 3 or not all(math.isfinite(v) and abs(v) < 1e9 for v in values):
        raise argparse.ArgumentTypeError("expected a world place as X,Y,Z")
    return values


def instance_index(text):
    if not re.fullmatch(r"[0-9]{1,7}", text):
        raise argparse.ArgumentTypeError("expected an instance index, 0 or more")
    return int(text)


def target_step(a):
    """The step which binds the mesh that the command names. None with --watch, which is bound already."""
    mesh, text = getattr(a, "mesh", None), getattr(a, "filter", None)
    # find prints handle=..., so a handle is easily typed where the filter goes. No component is named so.
    if text is not None and MESH_HANDLE.fullmatch(text):
        mesh, text = text, None
    if mesh is None and text is None:
        return None
    value = text if mesh is None else mesh
    if not value.strip() or ";" in value:    # A semicolon would end the plan step.
        raise ValueError("a mesh filter or handle cannot be empty or hold a semicolon")
    if mesh is not None:
        return shlex.join(["track", "--mesh", mesh])
    return shlex.join(["track", *(["--"] if text.startswith("-") else []), text])


def compile_steps(a, parser):
    for key in ("look", "move", "hold", "undo", "cycle"):
        value = getattr(a, key, None)
        if value is not None and not re.fullmatch(r"[A-Za-z0-9_]{1,96}", value):
            parser.error(f"invalid {key}")
    if not .1 <= a.timeout <= 120 or not 64 <= a.width <= 4096:
        parser.error("invalid timeout or width")
    if a.cmd in ("experiment", "explore"):
        for phase in ("ambient", "edit", "undo"):
            key = phase + "_tolerance"
            value = getattr(a, key)
            if value is None:
                value = a.tolerance
            if not .01 <= value <= 100:
                parser.error(key + " must be .01..100 cm")
            setattr(a, key, value)
    if a.cmd == "explore":
        return compile_exploration(a, parser)
    at, instance = getattr(a, "at", None), getattr(a, "instance", None)
    where = getattr(a, "instance_at", None)
    if where is not None and (at is not None or instance is not None):
        parser.error("--instance-at replaces --at or --instance")
    if (at is not None or instance is not None or where is not None) and a.point not in (None, "center"):
        parser.error("--point picks a place on a mesh. --at and --instance already name one")
    a.point = a.point or "center"
    if at is not None:
        if instance is not None or getattr(a, "require_hit", False):
            parser.error("--instance and --require-hit need a mesh, not --at")
        place = ",".join(f"{v:.10g}" for v in at)
        steps = [f"traverse @point --at={place} --degrees 0.35 --look {a.look} --pitch-sign {a.pitch_sign}", "wait .2"]
        return "; ".join(steps + ([f"shot result --width {a.width}"] if a.shots else []))
    base = f"traverse @watch --degrees 0.35 --look {a.look} --pitch-sign {a.pitch_sign}"
    aim = base + (f" --point {a.point}" if a.point != "center" else "")
    if a.cmd == "frame":
        if a.output:
            a.shots = True
        if a.point != "center":
            parser.error("frame supports center only. Use aim FILTER --point POINT")
        if not .05 <= a.fill <= .9:
            parser.error("--fill must be between 0.05 and 0.9")
        if not 0 <= a.margin <= .4:
            parser.error("margin must be 0..0.4")
        aim += f" --fill {a.fill} --margin {a.margin}"
        aim += " --look-only" if a.look_only else f" --move {a.move}"
        if a.avoid_hud:
            aim += " --avoid-hud"
        if a.avoid_pawn:
            aim += " --avoid-pawn"
    timing = ""
    if getattr(a, "hold_s", None) is not None:
        timing = f" --seconds {a.hold_s}"
    elif a.cmd == "gesture" and a.ticks is not None:
        timing = f" --ticks {a.ticks}"
    if getattr(a, "ocr", False):
        a.shots = True
    try:
        steps = [step for step in (target_step(a), aim) if step]
    except ValueError as error:
        parser.error(str(error))
    if instance is not None:
        steps[-1] += f" --instance {instance}"
    if where is not None:
        steps[-1] += " --instance-at=" + ",".join(map(str, where))
    if getattr(a, "allow_miss", False):
        steps[-1] += " --allow-miss"
    if a.cmd == "aim" and getattr(a, "require_hit", False):
        steps[-1] += " --require-hit"
    if a.cmd in ("frame", "aim"):
        # The measurements of a whole instanced mesh say nothing about one of its instances.
        steps += ["wait .2"] + ([] if instance is not None or where is not None else ["shape"])
        if a.shots:
            steps.append(f"shot result --width {a.width}")
    elif a.cmd == "gesture":
        if not re.fullmatch(r"[-+0-9.,/]+", a.drag):
            parser.error("invalid --drag")
        steps += ["shape --mark base", f"stroke {a.drag} --hold {a.hold}{timing}"]
        if a.restore_view:
            steps.append(base + " --restore-view")
        steps += ["await stable", "shape --compare base"]
        if a.shots:
            steps.append(f"shot result --width {a.width}")
    else:
        if (not 1 <= a.ticks <= 300 or not 0 < a.magnitude <= 200*a.ticks or
                not .01 <= a.tolerance <= 100 or not 1 <= a.modes <= 4 or
                (a.modes > 1 and not a.cycle) or not a.restore_view):
            parser.error("invalid experiment bounds, missing cycle key or disabled view recovery")
        a.require = list(a.require)
        a.weights = {}
        for item in a.weight:
            key, _, raw = item.partition("=")
            try:
                value = float(raw)
            except ValueError:
                parser.error("expected signed weight, e.g. width=2")
            if (key not in MEASURES or key in a.weights or not 0 < abs(value) <= 1e6
                    or a.keep_best or a.minimize):
                parser.error("use unique nonzero signed weights without --maximize or --minimize")
            a.weights[key] = value
        for item in a.target_range:
            key, _, interval = item.partition("=")
            low, _, high = interval.partition("..")
            try:
                if float(low) > float(high):
                    parser.error("reversed target range")
            except ValueError:
                parser.error("expected measure=low..high")
            a.require.extend([key + ">=" + low, key + "<=" + high])
        a.conditions = []
        for expr in a.require:
            match = re.fullmatch(r"(\w+)(<=|>=|<|>)(-?(?:\d+(?:\.\d+)?|\.\d+))", expr)
            if not match or match[1] not in MEASURES or not math.isfinite(float(match[3])):
                parser.error("expected a measured constraint such as width>=100")
            a.conditions.append((match[1], match[2], float(match[3])))
        if len(a.conditions) > 15:
            parser.error("at most 15 requirements")
        a.keep_best = a.keep_best or a.minimize or bool(a.weights)
        if a.keep_best and a.modes != 1:
            parser.error("replay requires one mode")
        trials = trial_inputs(a, parser, timing)
        if a.sheet and len(trials)*a.modes > 4:
            parser.error("a sheet holds at most four trials")
        a.series = []
        a.replays = {}
        prefix = [aim, "await stable", "shape --mark base"]
        if a.ambient is not None:
            if not .02 <= a.ambient <= 4:
                parser.error("--ambient requires .02..4 seconds")
            prefix += [f"wait {a.ambient/2}", f"shape --compare base --check world_change<={a.ambient_tolerance}"] * 2
        programs = []
        for mode in range(a.modes):
            steps = []
            if mode:
                steps += [f"key {a.cycle}", "wait .2", "shape --compare base --check world_change<=" + str(a.undo_tolerance)]
            if a.modes > 1:
                steps.append("read hud")
            for name, inputs in trials.items():
                label = f"m{mode+1}_{name}"
                action = inputs.copy()
                if any(step.startswith("stroke ") for step in inputs):
                    action.append(base + " --restore-view")
                elif any(step.startswith("mouse ") for step in inputs):
                    action.append(aim)
                action.append("await stable --quiet .3")
                a.replays[label] = action
                steps += action + [f"shape --compare base --mark {label} --check world_change>{a.edit_tolerance}"]
                if a.shots or a.sheet:
                    steps.append(f"shot {label} --width {a.width}")
                steps += [f"key {a.undo}", "wait .3", "await stable",
                          f"shape --compare base --check world_change<={a.undo_tolerance}"]
            programs.append(steps)
        steps = prefix + [s for program in programs for s in program]
        if len(steps) > 48 or len("; ".join(steps)) > 4096:
            if any(len(prefix + p) > 48 or len("; ".join(prefix + p)) > 4096 for p in programs):
                parser.error("experiment exceeds one mode's plan limit, reduce trials")
            a.series = ["; ".join(prefix + p) for p in programs]
            return a.series[0]
    if len(steps) > 48:
        parser.error("experiment exceeds 48 steps, reduce modes or gestures")
    return "; ".join(steps)


def compile_exploration(a, parser):
    """One ordinary experiment batch per anchor, bounded across the whole call."""
    if a.shots or not a.restore_view or not 1 <= a.max_trials <= 24:
        parser.error("explore requires view recovery, no captures and 1..24 trials")
    names = a.anchors.split(";" if ";" in a.anchors or re.fullmatch(r"[0-9.]+,[0-9.]+", a.anchors) else ",")
    try:
        anchors = [anchor(v) for v in names]
    except argparse.ArgumentTypeError as exc:
        parser.error(str(exc))
    directions = a.directions.split(",")
    if (len(set(anchors)) != len(anchors) or len(set(directions)) != len(directions)
            or not set(directions) <= {"right", "left", "up", "down"}):
        parser.error("use distinct anchors and directions from right,left,up,down")
    a.series, a.replays, a.probes = [], {}, {}
    a.conditions = []
    for point in anchors:
        remaining = a.max_trials - len(a.probes)
        if not remaining:
            break
        group = directions[:remaining]
        for batch in ([[v] for v in group] if a.continue_noop else [group]):
            child = copy.copy(a)
            child.cmd, child.point, child.gestures = "experiment", point, ",".join(batch)
            program = compile_steps(child, parser)
            for old, inputs in child.replays.items():
                label = "m1_e" + str(len(a.probes)+1)
                program = program.replace("--mark "+old+" ", "--mark "+label+" ")
                a.replays[label] = inputs
                drag = inputs[0].split()[1]
                follow = (f"gesture --watch {a.watch} --hold {a.hold} --point {point} --drag={drag}"
                          f" --look {a.look} --pitch-sign {a.pitch_sign}")
                if a.hold_s is not None:
                    follow += f" --seconds {a.hold_s}"
                a.probes[label] = dict(anchor=point, direction=old[3:], command=follow)
            a.series.append(program)
    return a.series[0]


def summarize_trials(args, result):
    """Keep every observed response, including a halted trial. Never infer undo from delivery."""
    matrix, pending, baseline = [], None, {}
    for row in result.get("rows", []):
        mark = row.get("mark")
        if mark == "base":
            baseline = row
        elif mark in args.replays:
            pending = dict(trial=mark, **getattr(args, "probes", {}).get(mark, {}))
            matrix.append(pending)
            motion = row.get("world_change")
            pending["world_change"] = motion
            if "idle_motion" in row:
                pending["idle_motion"] = row["idle_motion"]
            pending["edit_tolerance"] = args.edit_tolerance
            pending["delta"] = {k: round(row[k]-baseline[k], 3) for k in MEASURES
                                if k in baseline and k in row and isinstance(row[k], (int, float))
                                and isinstance(baseline[k], (int, float))}
            pending["status"] = ("uncertain_effect" if motion is None else "no_effect" if motion == 0
                                 else "uncertain_effect" if row.get("status") != "ok" else "recovery_unverified")
        elif pending and row.get("cmd") == "shape" and pending["status"] == "recovery_unverified":
            pending["status"] = "changed" if row.get("status")=="ok" and "world_change" in row else "undo_failed"
            pending = None
    result["trials"] = matrix
    result["verified_recoveries"] = sum(t["status"]=="changed" for t in matrix)
    if result["status"] != "completed":
        result["partial"] = bool(matrix)
        last = next((r for r in reversed(result.get("rows", [])) if not r.get("skipped")), {})
        if result["status"] == "condition_failed" and matrix and matrix[-1]["status"] != "changed":
            result["stop_reason"] = matrix[-1]["status"]
            if result["stop_reason"] == "uncertain_effect":
                result["recheck"] = f"shape {args.watch}"
                result["undo_skipped"] = True
        elif result["status"] == "condition_failed" and last.get("mark") != "kept":
            result["stop_reason"] = "unstable"
        else:
            result["stop_reason"] = result["status"]


def eligible(args, row):
    return all(isinstance(row.get(key), (int, float)) and math.isfinite(row[key])
               and COMPARISONS[op](row[key], value) for key, op, value in args.conditions)


def filter_trials(args, result):
    if result["status"] != "completed":
        return
    rows = [r for r in result["rows"] if r.get("mark") in args.replays]
    result["eligible"] = [r["mark"] for r in rows if eligible(args, r)]
    if not result["eligible"]:
        missing = any(key not in r for r in rows for key, _, _ in args.conditions)
        result["status"] = "unavailable_measure" if missing or not rows else "no_matching_trial"


def replay_steps(args, rows):
    """Replay only a single measured, restored trial with a comparable baseline."""
    candidates = [r for r in rows if r.get("mark") in args.replays and eligible(args, r)]
    weights = getattr(args, "weights", {}) or {args.keep_best: -1 if args.minimize else 1}
    if not candidates or any(not isinstance(r.get(k), (int, float)) or not math.isfinite(r[k])
                             for k in weights for r in candidates):
        return None
    limits = {k: (min(r[k] for r in candidates), max(r[k] for r in candidates)) for k in weights}
    def score(row):
        return sum(weights[k] * ((row[k]-lo)/(hi-lo)) for k, (lo, hi) in limits.items() if hi > lo)
    best = max(candidates, key=score)
    baseline = next((r for r in rows if r.get("mark") == "base"), None)
    if baseline is None:
        return None
    parts = args.steps.split("; ")
    check = "shape --mark base"
    for field in ("width", "height", "bow", "mid"):
        if field in baseline:
            low, high = baseline[field]-args.undo_tolerance, baseline[field]+args.undo_tolerance
            check += f" --check {field}>={low:.6f} --check {field}<={high:.6f}"
    verify = f"shape --compare base --mark kept --check world_change>{args.edit_tolerance}"
    for expr in args.require:
        verify += " --check " + re.sub(r"(?<!\d)\.", "0.", expr)
    trial = [parts[0], "await stable", check, *args.replays[best["mark"]], verify]
    return best["mark"], "; ".join(trial)


OCR_REGIONS = ("left", "right", "top", "bottom", "full")


def recognize(rows, region="full"):
    """Only read paths returned by the current shot operations."""
    import json
    import os
    from pathlib import Path
    import subprocess
    if __package__:
        from .sheet import validate_frames
    else:
        from sheet import validate_frames
    previous = []
    for row in rows:
        if row.get("cmd") != "shot" or not row.get("path"):
            continue
        try:
            validate_frames([row])
            exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            result = subprocess.run([str(exe), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "RemoteSigned", "-File",
                                     str(Path(__file__).with_name("Read-Hud.ps1")), str(Path(row["path"])), region],
                                    capture_output=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
            if result.returncode:
                raise ValueError(result.stderr.decode("utf-8", "replace")[:240])
            lines = json.loads(result.stdout)
            row["labels"] = [dict(text=s[:160]) for s in lines[:64]]
            row["ocr_region"] = region
            row["coverage"] = "local_viewport_ocr"
            previous = hud_delta(row, previous)
        except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
            row["ocr_error"] = str(error)[:240]


def hud_delta(row, previous):
    current = [item["text"] for item in row["labels"] if item.get("text")]
    row["hud_added"] = [s for s in current if s not in previous]
    row["hud_removed"] = [s for s in previous if s not in current]
    return current
