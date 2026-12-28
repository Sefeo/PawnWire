# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Single-session evidence. No gameplay input, rollback, or fixture operations."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile
import uuid

if __package__:
    from . import experiments, sheet
else:
    import experiments, sheet


def register(sub):
    p = sub.add_parser("inspect", help="explore Blueprint-visible actor properties or a registered read-only report")
    p.add_argument("actor", help="actor handle, watch ID, pawn, pc, ps, gs, gm, gi, actor(NAME) or SUBJECT/COMPONENT, "
                                 "or near to search the pawn and the actors around it")
    p.add_argument("--match", help="list values whose name contains TEXT, each with a path for state")
    p.add_argument("--all", action="store_true",
                   help="with --match, keep names that hold TEXT only inside a word when others start a word with it")
    p.add_argument("--cm", type=float, help="with near, how far to search (default 1000)")
    p.add_argument("--class", dest="kind", help="with near, only actors whose class name contains TEXT")
    p.add_argument("--report", help="actor report from describe.report_descriptors. Use nearby for its owner handle")
    p.add_argument("--peer", help="multiplayer: the player whose machine this reads, such as @c2")
    p.set_defaults(mark=None, compare=None, include=None)
    for cmd in ("observe", "discover", "checkpoint"):
        p = sub.add_parser(cmd)
        p.add_argument("--include", help="pawn,camera,actor,inputs,hud,nearby,focus,properties,report")
        p.add_argument("--actor", help="actor handle, or mesh watch ID for properties and reports")
        p.add_argument("--report", help="exploratory report for --actor, implies report")
        if cmd == "discover":
            p.add_argument("--ocr", action="store_true", help="on empty Slate HUD, capture and OCR once")
            p.add_argument("--ocr-region", choices=experiments.OCR_REGIONS, help="implies --ocr")
        if cmd == "checkpoint":
            p.add_argument("operation", choices=("mark", "diff", "compare"))
            p.add_argument("name")
            p.add_argument("other", nargs="?")
        else:
            group = p.add_mutually_exclusive_group()
            group.add_argument("--mark")
            group.add_argument("--compare")
            if cmd == "observe":
                group.add_argument("--trial", help="one guarded input sequence between two samples, no undo")
    p = sub.add_parser("capture")
    p.add_argument("operation", choices=("show", "ocr", "compare", "sheet"))
    p.add_argument("handles", nargs="+")
    p.add_argument("--region", choices=experiments.OCR_REGIONS, default="full")
    p.add_argument("--crop", help="fixed normalized rectangle left,top,right,bottom in 0..1")
    p.add_argument("--context", action="store_true", help="include full uncropped context tile within the 4-tile limit (requires --crop)")
    p.add_argument("--tile-width", type=int, default=800, help="maximum tile width in pixels (320..1280)")


def check_name(name):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", name):
        raise ValueError("invalid observation name")
    return name


def options(a, base=None):
    report = a.report or (base or {}).get("report")
    default = "inputs,hud,nearby,focus" if a.cmd == "discover" else "pawn,camera"
    if a.cmd == "inspect":
        default = "report" if report else "properties"
    keys = (a.include or (base or {}).get("include") or default).split(",")
    actor = a.actor or (base or {}).get("actor")
    if report:
        if not re.fullmatch(r"[A-Za-z0-9_.]{1,64}", report) or "." not in report:
            raise ValueError("invalid report name")
        if "report" not in keys:
            keys.append("report")
    if "report" in keys and not report:
        raise ValueError("report needs --report NAME")
    providers = set(keys)
    if len(providers) != len(keys) or providers - set("pawn camera inputs hud nearby focus actor properties report".split()):
        raise ValueError("invalid observation providers")
    needs_actor = providers & {"actor", "properties", "report"}
    if needs_actor and not actor:
        raise ValueError("actor observation needs --actor HANDLE")
    if actor and not needs_actor:
        keys.append("actor")
    config = dict(include=",".join(keys))
    if actor:
        config["actor"] = actor
    if report:
        config["report"] = report
    if base and config != base:
        raise ValueError("observation providers or actor changed")
    return config


def exploratory(config):
    return bool(set(config["include"].split(",")) & {"properties", "report"})


def changes(before, after):
    if before.keys() != after.keys():
        raise ValueError("checkpoint providers changed")
    delta = {}
    for key, value in after.items():
        old = before[key]
        if old == value:
            continue
        if key in ("properties", "report"):
            previous, current = old["fields"], value["fields"]
            for name in sorted(previous.keys() | current.keys()):
                if previous.get(name) != current.get(name):
                    delta[f"{key}.{name}"] = dict(before=previous.get(name), after=current.get(name))
            if old.get("truncated") != value.get("truncated"):
                delta[f"{key}.$truncated"] = dict(before=old["truncated"], after=value["truncated"])
        else:
            delta[key] = dict(before=old, after=value)
    return delta


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix("." + uuid.uuid4().hex)
    tmp.write_text(json.dumps(value), encoding="utf8")
    tmp.replace(path)


def load(path):
    if not path.is_file():
        raise ValueError("unknown session evidence " + path.stem)
    return json.loads(path.read_text(encoding="utf8"))


def observe(call, a):
    other = None
    if a.cmd == "checkpoint":
        mark = a.name if a.operation == "mark" else None
        compare = None if mark else a.name
        other = a.other
        if other and a.operation != "compare":
            raise ValueError("use checkpoint compare A B for two saved observations")
    else:
        mark, compare = a.mark, a.compare

    def path(name):
        return a.store / ("mark-" + check_name(name) + ".json")

    if mark:
        check_name(mark)
    prior = load(path(compare)) if compare else None
    config = options(a, prior["config"] if prior else None)
    if other:
        result = load(path(other))
    else:
        result = call("read", query="observe", **config)
        if result["status"] != "ok":
            return result
        result["config"] = config
    if not result.get("world") or not result.get("target") or not result.get("values"):
        raise ValueError("missing observation identity or data")
    if a.world and a.world != result["world"]:
        raise ValueError("session_changed")
    if mark:
        save(path(mark), result)
        result["mark"] = mark
    if prior:
        if any(result[k] != prior[k] for k in ("world", "target", "config")):
            raise ValueError("checkpoint world, target or providers changed")
        delta = changes(prior["values"], result["values"])
        result.update(changed=bool(delta), changes=delta, baseline=compare)
    if a.cmd == "discover":
        hud_fallback(call, a, result, result["values"].get("hud"))
    return result


def hud_fallback(call, args, result, hud):
    """Opt-in evidence only. Never feed OCR results to a gameplay condition."""
    if not getattr(args, "ocr", False) or not hud or hud.get("labels") != []:
        return
    shot = call("shot", hud=True, width=1920, expected_world=result["world"])
    if shot.get("status") != "ok" or not shot.get("path"):
        result["ocr_error"] = shot.get("status", "capture_unavailable")
        return
    shot.update(cmd="shot", step=1, label="HUD fallback", fallback=True)
    result["rows"] = [shot]
    experiments.recognize([shot], args.ocr_region or "full")


def configure(a):
    dest = a.output_dir.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest):
        pass
    save(a.store / "output.json", str(dest))
    return dict(status="ok", output_dir=str(dest))


def output_dir(a):
    path = a.store / "output.json"
    return Path(load(path)) if path.exists() else None


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            h.update(block)
    return h.hexdigest()


def remember(a, result):
    standalone = a.cmd == "shot" or (a.cmd == "collect" and "path" in result and "method" in result)
    rows = [result] if standalone else result.get("rows", [])
    for row in rows:
        if row.get("cmd", "shot") != "shot" or not row.get("path"):
            continue
        try:
            original = Path(row.pop("_source", row["path"]))
            handle = "c" + uuid.uuid4().hex[:16]
            meta = dict(path=str(original), width=row["width"], height=row["height"],
                        step=row.get("step", 1), utc=row.get("utc", ""),
                        label=row.get("label") or handle, cmd="shot", capture=handle)
            for key in ("sim_s", "ms", "tick"):
                if key in row:
                    meta[key] = row[key]
            sheet.validate_frames([meta])
            dest = output_dir(a)
            if dest and not getattr(a, "output", None):
                target = dest / (handle + ".png")
                with original.open("rb") as src, target.open("xb") as out:
                    shutil.copyfileobj(src, out)
                row["path"] = str(target)
            meta.update(export=row["path"], digest=digest(original))
            save(a.store / (handle + ".json"), meta)
            row["capture"] = handle
        except (OSError, ValueError, KeyError) as exc:
            result["capture_error"] = str(exc)[:200]


def reuse(a):
    count = len(a.handles)
    if count != {"show": 1, "ocr": 1, "compare": 2, "sheet": count}[a.operation] or count > 4:
        raise ValueError("show/ocr take one handle, compare two, sheet one to four")
    rows = []
    for handle in a.handles:
        if not re.fullmatch("c[0-9a-f]{16}", handle):
            raise ValueError("invalid capture handle")
        row = load(a.store / (handle + ".json"))
        sheet.validate_frames([row])
        if digest(Path(row["path"])) != row["digest"]:
            raise ValueError("capture changed")
        rows.append(row)
    result = dict(status="ok", reused=count, frames=0)
    if a.operation == "ocr":
        experiments.recognize(rows, a.region)
        if "ocr_error" in rows[0]:
            result["status"] = "ocr_failed"
    if a.operation in ("sheet", "compare"):
        crop = getattr(a, "crop", None)
        context = bool(getattr(a, "context", False))
        tile_width = getattr(a, "tile_width", 800)
        if crop is not None or context or tile_width != 800:
            crop_box = sheet.parse_crop(crop)
            if context and crop_box is None:
                raise ValueError("--context requires --crop")
            detail = sheet.compose_detailed(rows, output_dir(a) or a.store / "Sheets",
                                            crop=crop_box, context=context, tile_width=tile_width)
            result["sheet"] = detail["sheet"]
            result["sheet_meta"] = {k: v for k, v in detail.items() if k != "sheet"}
        else:
            result["sheet"] = sheet.compose(rows, output_dir(a) or a.store / "Sheets")
    if a.operation == "compare":
        result["same_png"] = rows[0]["digest"] == rows[1]["digest"]
    for row in rows:
        exported = Path(row.pop("export"))
        if exported != Path(row["path"]) and exported.is_file() and digest(exported) == row["digest"]:
            row["path"] = str(exported)
        del row["digest"]
    result["captures"] = rows
    return result


def receipt(result):
    if result.get("status") in ("completed", "running", "ok") or "rows" not in result:
        return
    done = [r for r in result["rows"] if not r.get("skipped") and
            r.get("status") in ("ok", "matched", "aimed", "delivered", "completed")]
    result["failure_receipt"] = dict(reason=result.get("stop_reason") or result["status"],
                                     failed_step=result.get("step"), completed_steps=len(done),
                                     last_completed=done[-1].get("step") if done else None,
                                     state="unverified", retry_safe=False)
    result.setdefault("partial", bool(done))
