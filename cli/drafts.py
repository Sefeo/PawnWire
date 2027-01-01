# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Offline suggestions only. Keep the standalone Reader independent of the live CLI.

The Reader is staged with input_rules.py, which holds the names a case can press and nothing that needs a host.
"""
from argparse import Namespace
import json
import math
import re

if __package__:
    from . import input_rules
else:
    import input_rules

MOUSE_AXES = ("mousex", "mousey", "mousewheelaxis")
WHEEL = ("mousewheelaxis", "mousescrollup", "mousescrolldown")


def window(clip, start, end, issues):
    tracks = {"keys", "input", "adapters", "motion"} - clip.excluded
    if not tracks:
        return []
    size = count = 0
    for block in clip.blocks:
        if block["track"].lower() not in tracks:
            continue
        if any(type(block[k]) not in (int, float) for k in ("from", "to")):
            raise ValueError("invalid block range")
        if block["track"].lower() in tracks and block["from"] <= end and block["to"] >= start:
            size += clip.block_size(block)
            if type(block["n"]) is not int or block["n"] < 0:
                raise ValueError("invalid row count")
            count += block["n"]
            if size > 16 * 1024**2 or count > 20000:
                raise ValueError("draft scan limit, select a shorter window")
    args = Namespace(tracks=",".join(sorted(tracks)), start=start, to=end, operation="read",
                     at=None, around=None, object=None, fields=None, severity=None)
    result, seen = [], set()

    def inspect(block, payload):
        held = set(payload.get("held", {}))
        axes = set(payload.get("axes", {}))
        for event in payload["rows"]:
            t = event["t"]
            if (type(t) not in (int, float) or not math.isfinite(t)
                    or not block["from"] <= t <= block["to"]):
                raise ValueError("event outside its block")
            if block["track"].lower() == "keys" and t < start:
                edge = event["event"].lower()
                if edge == "down":
                    held.add(event["key"])
                elif edge == "up":
                    held.discard(event["key"])
                elif edge == "axis" and event["key"].lower() not in MOUSE_AXES:
                    value = event.get("value")    # Left out when it was not a finite number.
                    if type(value) not in (int, float) or not math.isfinite(value):
                        raise ValueError("invalid axis sample")
                    if value:
                        axes.add(event["key"])
                    else:
                        axes.discard(event["key"])
                elif edge == "reset":
                    held.clear()
                    axes.clear()
        if block["track"].lower() == "keys" and block["from"] < start and (held or axes):
            issues.add("held_at_boundary")

    for _, row in clip.rows(args, inspect_block=inspect):
        seq = row["seq"]
        if (type(seq) is not int or type(row["t"]) not in (int, float) or not math.isfinite(row["t"])
                or not start <= row["t"] <= end):
            raise ValueError("invalid draft timeline")
        if seq == -1 and row["event"] == "baseline":
            result.append(row)
            continue
        if (seq <= 0 or seq in seen or type(row.get("tick")) is not int or row["tick"] < 0
                or not isinstance(row["event"], str)):
            raise ValueError("invalid draft event")
        seen.add(seq)
        result.append(row)
    return sorted(result, key=lambda r: (r["t"], r["seq"]))


def source(row):
    return dict(event="e" + str(row["seq"]), tick=row["tick"], seconds=row["t"],
                source=row.get("source"), possession=row.get("possession"))


def edge(row):
    """A press keeps its game time too, which a replay at another frame rate is compared by."""
    return dict(source(row), sim=row["sim"]) if "sim" in row else source(row)


def presses(rows, issues, refused=None, too_long=None):
    """Pair the down and up rows. A row which a case cannot replay adds an issue and leaves the held keys alone."""
    held, gaps = {}, {}
    interrupted = set()
    previous = released = last_time = None
    result = []
    for row in rows:
        if row["track"] != "keys":
            continue
        event, key = row["event"].lower(), row.get("key")
        if event == "baseline":
            if not held or row.get("held") != dict.fromkeys(held, True) or row.get("axes"):
                issues.add("held_at_boundary")
            continue
        if isinstance(key, str) and key.lower() in WHEEL:
            issues.add("wheel_not_replayed")
            continue
        if event == "axis" and isinstance(key, str):
            issues.add("mouse_motion_not_replayed" if key.lower() in MOUSE_AXES else "stick_motion_not_replayed")
            continue
        if event in ("reset", "resume"):
            if row.get("source") in ("focus", "settings"):
                issues.add("input_capture_gap")
            if held:
                issues.add("interrupted_input")
                interrupted.update(held)
                held.clear()
            continue
        if last_time == row["t"] or row.get("count", 1) != 1:
            issues.add("ambiguous_edge")
        last_time = row["t"]
        if (event not in ("up", "down") or row.get("source") != "viewport"
                or not isinstance(key, str) or not re.fullmatch("[A-Za-z][A-Za-z0-9_]{0,63}", key)
                or key.lower() in ("escape", "none")):
            issues.add("unsupported_input_or_reset")
        elif key.lower() not in input_rules.BUTTON_NAMES:
            issues.add("unsupported_key")
            if refused is not None:
                refused.add(key)
        elif event == "down":
            interrupted.discard(key)
            if key in held:
                issues.add("unpaired_key")
            elif not held and previous is not None and row["tick"] > previous + 1:
                issues.add("review_input_gap")
                gaps[row["seq"]] = round(row["t"] - released, 3)
            held.setdefault(key, row)
        elif key in interrupted:
            # A release from before the reset cannot complete a new press.
            interrupted.remove(key)
        elif key not in held:
            issues.add("unpaired_key")
        else:
            down = held.pop(key)
            ticks = row["tick"] - down["tick"]
            if not 1 <= ticks <= input_rules.MAX_TICKS:
                issues.add("unsupported_hold")
                if too_long is not None and ticks > 0:
                    too_long.append((key, ticks))
            else:
                result.append(dict(key=key, ticks=ticks, down=edge(down), up=edge(row)))
                if down["seq"] in gaps:
                    result[-1]["gap_before"] = gaps[down["seq"]]
            previous = row["tick"] if previous is None else max(previous, row["tick"])
            released = row["t"] if released is None else max(released, row["t"])
    result.sort(key=lambda press: press["down"]["seconds"])
    if held:
        issues.add("unpaired_key")
    if not result:
        issues.add("missing_input")
    if len(result) > 46:
        issues.add("step_limit")
    return result


def valid_fields(data):
    parts = data["schema"].split(",")
    if len(parts) > 40 or not all(re.fullmatch(r"[\w.]{1,64}:(bool|string|number)", p) for p in parts):
        return False
    schema = dict(p.split(":") for p in parts)
    if len(schema) != len(parts) or schema.keys() != data["fields"].keys():
        return False
    for field, value in data["fields"].items():
        if field == "pawn":
            return False
        if schema[field] == "number":
            if type(value) not in (int, float) or abs(value) >= 2**53 or not math.isfinite(value):
                return False
        elif schema[field] == "bool":
            if type(value) is not bool:
                return False
        elif not isinstance(value, str) or len(value.encode("utf-16-le")) > 256 or "\0" in value:
            return False
    return True


def facts(rows, first, last, world, issues):
    subjects, before, after = set(), {}, {}
    origins = {}
    for row in rows:
        if row["track"] != "adapters" or row["event"] != "fact":
            continue
        data = row["data"]
        name = data.get("name")
        if isinstance(data.get("fields"), dict) and any(type(v) is float for v in data["fields"].values()):
            issues.add("float_fact_requires_review")
        if (row.get("source") != "adapter" or data.get("peer") != "standalone"
                or not all(isinstance(data.get(k), str) and data[k] for k in ("world", "pawn", "schema", "name"))
                or not re.fullmatch(r"[A-Za-z0-9_.]{1,64}", name)
                or (world is not None and world != data["world"])
                or type(data.get("version")) is not int or not isinstance(data.get("fields"), dict)
                or not valid_fields(data)):
            issues.add("unresolved_fact")
            continue
        subjects.add((data["world"], data["pawn"]))
        eligible = {k:v for k,v in data["fields"].items() if type(v) is not float}
        sample = dict(source(row), fields=eligible, schema=data["schema"], version=data["version"])
        if name in before and any(sample[k] != before[name][k] for k in ("schema", "version")):
            issues.add("changed_fact_contract")
        if first and row["tick"] < first["tick"] and row["t"] < first["seconds"]:
            if eligible:
                before[name] = sample
            else:
                before.pop(name, None)
        elif first and row["seq"] > int(first["event"][1:]) and row["tick"] >= first["tick"]:
            # A periodic refresh is not a new change. Remember when the final value first appeared.
            previous = after.get(name, {}).get("fields", {})
            for field, value in eligible.items():
                if type(previous.get(field)) is not type(value) or previous[field] != value:
                    origins[name, field] = sample
            after[name] = sample
    if len(subjects) > 1:
        issues.add("different_subjects")
    if not before:
        issues.add("missing_start")
    candidates = []
    for name, sample in after.items():
        if name not in before:
            continue
        for field, value in sample["fields"].items():
            initial = before[name]["fields"]
            if field in initial and (type(initial[field]) != type(value) or initial[field] != value):
                changed = origins[name, field]
                candidates.append(dict(fact=name, field=field, observed=value, expected=None, op=None,
                                       event=changed["event"], tick=changed["tick"], seconds=changed["seconds"],
                                       before_last_press=changed["tick"] < last["tick"]))
    if not candidates:
        issues.add("missing_observed_change")
    return before, candidates


def suggest_wait(keys, checks, issues):
    if not keys or not checks:
        return
    release = max(key["up"]["seconds"] for key in keys)
    delay = max(check["seconds"] for check in checks) - release
    wait = max(.25, round(1.5 * delay, 6))
    keys[-1]["wait_after"] = wait
    bindings = len({check["fact"] for check in checks})
    if 1 + len(keys) + math.ceil(wait / 4) + bindings > 48:
        issues.add("step_limit")


def write(clip, args):
    path, meta = args.output, clip.info
    if not path.name.endswith(".pwdraft.json") or clip.base.parent.resolve() in path.resolve().parents:
        raise ValueError("choose a new .pwdraft.json outside the clip store")
    start = args.start
    end = meta["duration"] if args.to is None else args.to
    if not (type(meta["duration"]) in (float, int) and math.isfinite(meta["duration"])
            and 0 <= start < end <= meta["duration"] and end - start <= 30):
        raise ValueError("select a positive draft window up to 30 seconds within the clip")
    issues = {"interrupted_recording"} if clip.recovery else set()
    rows = window(clip, start, end, issues)
    if meta["drops"] != 0:
        issues.add("lost_or_unknown_rows")
    if "network" in meta:
        issues.add("multiplayer")
    if "keys" in clip.excluded:
        issues.add("keys_excluded")
    elif meta.get("viewport_keys") is not True:
        issues.add("keys_unavailable")
    if "adapters" in clip.excluded:
        issues.add("facts_excluded")
    for track, why in clip.omissions({"keys", "input", "actions", "adapters"}).items():
        issues.add(track + ("_disabled_custom" if why.startswith("disabled") else "_unavailable"))
    if clip.pawns:
        owners = {(r.get("possession"), r.get("body_kind")) for r in rows if r["track"] != "adapters"}
        if len(owners) != 1 or next(iter(owners))[1] not in ("character", "pawn"):
            issues.add("uncertain_possession")
    if any(r.get("partial_group") for r in rows):
        issues.add("partial_window")
    refused, too_long = set(), []
    keys = presses(rows, issues, refused, too_long)
    mapped = [dict(source(r), action=r["action"]) for r in rows if r["track"] == "input"
              and r["event"].lower() == "down" and isinstance(r.get("action"), str)]
    first = keys[0]["down"] if keys else mapped[0] if mapped else None
    last = keys[-1]["down"] if keys else mapped[-1] if mapped else None
    before, checks = facts(rows, first, last, meta.get("world"), issues)
    suggest_wait(keys, checks, issues)
    for check in checks:
        del check["seconds"]
    level = re.sub(r"^UEDPIE_[0-9]+_", "", meta.get("map", ""))
    if not level or not meta.get("project"):
        issues.add("missing_host")
    proposal = dict(draft=1, clip=args.id, window=[start, end], project=meta.get("project"), map=level,
                    package=None, presses=keys, mapped=mapped, start_samples=before, check_candidates=checks,
                    issues=sorted(issues), review=["confirm_package", "verify_start_and_timing", "supply_expected_values"])
    raw = bytearray()
    for piece in json.JSONEncoder(indent=2, allow_nan=False).iterencode(proposal):
        if len(raw) + len(piece) >= 65536:
            raise ValueError("draft exceeds 64 KiB, select a shorter window")
        raw.extend(piece.encode("ascii"))
    raw.extend(b"\n")
    if type(clip)(clip.base.parent, args.id).share != clip.share:
        raise ValueError("clip sharing changed")
    with path.open("xb") as out:
        out.write(raw)
    result = dict(status="draft", output=str(path), presses=len(keys), candidates=len(checks), issues=sorted(issues))
    fixes = [f"{key} is held for {ticks} ticks, and one press holds at most {input_rules.MAX_TICKS}. "
             "Draft a shorter window, or record at a lower frame rate." for key, ticks in too_long[:4]]
    if refused:
        fixes.append(f"Neither `key` nor `inputs` can press {', '.join(sorted(refused))}. "
                     "Draft a window without it, or replace it with a key the game also accepts.")
    if "review_input_gap" in issues:
        fixes.append("A case does not wait in a pause unless you add it. Each press after one has `gap_before` in "
                     "seconds: copy it into `wait_before` where the game needs the time.")
    if "float_fact_requires_review" in issues:
        fixes.append("Use an exact string, boolean or safe integer for starting facts. Floats cannot guard input.")
    if fixes:
        result["fix"] = " ".join(fixes)
    return result
