# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Compile motion plans and expand opt-in numeric presets."""
import argparse
import json
import math
from pathlib import Path

TUNING = dict(degrees=2, gain=.45, cap=5, pitch=1, delay_ms=0, windup_ms=95,
              active_ms=60, reach=180, facing=45, horizon=2, speed=None, inherit=0,
              height=0, min_speed=0, max_error=100, grace_ms=200)


def selectors(p):
    group = p.add_mutually_exclusive_group()
    for field in ("class", "actor", "mesh"):
        group.add_argument("--" + field)
    for field in ("tag", "component", "socket"):
        p.add_argument("--" + field)
    p.add_argument("--owner", choices=["p1"])
    p.add_argument("--point", choices=["root", "updated", "bounds"], default="root")
    p.add_argument("--pick", choices=["unique", "first"], default="unique")
    p.add_argument("--include", choices=["existing", "spawned", "existing,spawned"], default="existing,spawned")
    p.add_argument("--cm", type=float, default=5000)
    p.add_argument("--launch", type=float, default=100)
    p.add_argument("--radius", type=float, default=180)
    p.add_argument("--max-speed", type=float, default=100000)


def register(sub):
    ops = sub.add_parser("motion").add_subparsers(dest="op", required=True)
    scan = ops.add_parser("scan")
    selectors(scan)
    scan.add_argument("--peer")
    scan.add_argument("--seconds", type=float, default=2)
    show = ops.add_parser("show")
    show.add_argument("id")
    show.add_argument("--index", type=int)
    show.add_argument("--cursor", type=int, default=0)
    show.add_argument("--events", action="store_true")


def compile_step(words):
    op, rest = words[0], words[1:]
    if op == "motion" and rest:
        op, rest = rest[0], rest[1:]
    elif op == "await":
        rest = rest[1:]
    p = argparse.ArgumentParser(prog=op, allow_abbrev=False)
    p.add_argument("name")
    p.add_argument("--seconds", "--timeout", "--tail", type=float, default=.01 if op == "report" else 3)
    if op == "arm":
        selectors(p)
    elif op == "await":
        condition = p.add_mutually_exclusive_group(required=True)
        condition.add_argument("--check")
        condition.add_argument("--event", choices="spawn launch approach crossing contact stop lost destroy overlap bounce projectile_stop".split())
    elif op in ("engage", "predict", "follow"):
        p.add_argument("--look", default="IA_MouseLook")
        p.add_argument("--preset")
        p.add_argument("--muzzle", help="exact player mesh socket for shot origin")
        p.add_argument("--weapon", help="exact player mesh socket for melee forward axis")
        p.add_argument("--origin", choices=["camera"], default="camera")
        if op != "follow":
            p.add_argument("--mode", choices=["hitscan", "projectile", "melee"], default="hitscan")
        if op == "engage":
            p.add_argument("--key", required=True)
            p.add_argument("--start-key")
        p.add_argument("--start-ticks", type=int, default=1)
        for k in TUNING:
            p.add_argument("--" + k.replace("_", "-"), type=float)
    elif op != "report":
        raise ValueError("unknown motion step")
    data = {k: v for k, v in vars(p.parse_args(rest)).items() if v is not None}
    if "check" in data:
        import re
        match = re.fullmatch(r"(speed|closing|distance|closest|peak|path|age_ms)([<>]=?)(-?\d+(?:\.\d+)?)", data.pop("check"))
        if not match:
            raise ValueError("expected a motion check such as closing>100")
        data.update(metric=match[1], compare=match[2], value=float(match[3]))
    if op in ("engage", "predict", "follow"):
        preset = data.pop("preset", None)
        values = dict(TUNING)
        if preset:
            source = json.loads(Path(".pawnwire/motion.json").read_text(encoding="utf8"))
            tuning = source.get(preset) if isinstance(source, dict) else None
            if not isinstance(tuning, dict) or not tuning.keys() <= TUNING.keys() or any(
                    type(v) not in (int, float) for v in tuning.values()):
                raise ValueError("invalid numeric motion preset")
            values.update(tuning)
        data = {k: v for k, v in (values | data).items() if v is not None}
        data.setdefault("mode", "hitscan")
        if (data.get("weapon") and data["mode"] != "melee") or (data.get("muzzle") and data["mode"] == "melee"):
            raise ValueError("weapon facing requires melee and muzzle requires ranged")
        if data["mode"] == "projectile" and not data.get("speed"):
            raise ValueError("projectile mode needs speed in cm/s")
    if any(isinstance(v, (int, float)) and not math.isfinite(v) for v in data.values()):
        raise ValueError("nonfinite motion value")
    data["name"] = data["name"].removeprefix("@")
    return argparse.Namespace(cmd="motion", payload=dict(op=op, **data))


def execute(call, args):
    if args.op == "show":
        return call("motion_show", id=args.id, cursor=args.cursor,
                    **({"index": args.index} if args.index is not None else {}),
                    **({"events": True} if args.events else {}))
    state = call("describe")
    if state["status"] != "ok":
        return state
    if not state.get("capabilities", {}).get("motion"):
        return dict(status="motion_unavailable")
    import uuid
    run = uuid.uuid4().hex
    fields = {k: v for k, v in vars(args).items() if k not in
              ("pid", "round_id", "profile", "json", "cmd", "op") and v is not None}
    result = call("submit", test="batch", id=run, target=state["target"], timeout=35,
                  steps=[dict(cmd="motion", op="scan", name="scan", **fields)])
    return call("collect", id=run, block=True) if result["status"] == "running" else result
