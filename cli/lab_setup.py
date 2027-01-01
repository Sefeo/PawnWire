# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Version 1 managed case setup. Only the selected Play session can authorize effects."""
from argparse import Namespace
import json
import math
import re


EVIDENCE = ("start_guard", "guard_phase", "guard_index", "guard_input_tick",
            "lab_failure_phase", "lab_cleanup_error", "lab_managed", "lab_objects", "lab_start_tick", "lab_input_check_tick",
            "lab_observation_tick", "lab_cleanup_tick", "case_step", "fix", "retry_safe", "delivery")


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate Lab setup key")
    return result


def identifier(name):
    return isinstance(name, str) and re.fullmatch(r"[\w.]{1,64}", name)


def scalar(value, guard=False):
    if type(value) is bool:
        return "bool"
    if type(value) is str and "\0" not in value and len(value.encode("utf-16-le")) <= 256:
        return "string"
    if type(value) is int and abs(value) < 2**53:
        return "number"
    if not guard and type(value) is float and math.isfinite(value):
        return "number"
    raise ValueError("invalid Lab scalar (guards require bool, string or safe integer)")


def load(path):
    with path.open("rb") as stream:
        raw = stream.read(16385)
    if len(raw) > 16384:
        raise ValueError("Lab setup exceeds 16 KiB")
    try:
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
    except (RecursionError, ValueError):
        raise ValueError("invalid Lab JSON or duplicate key") from None
    if not isinstance(data, dict) or type(data.get("lab_setup")) is not int or data["lab_setup"] != 1:
        raise ValueError("expected lab_setup version 1")
    actors = data.get("create")
    if not isinstance(actors, list) or len(actors) > 8:
        raise ValueError("expected create with up to eight actors")
    phases = ["before", "ready"] + (["after"] if actors else [])
    if set(data) != {"lab_setup", "project", "map", "create", *phases} or any(
            not isinstance(data[k], str) or not re.fullmatch(r"[\w-]{1,128}", data[k]) for k in ("project", "map")):
        raise ValueError("expected project, map, before, ready and after only when creating actors")
    for item in actors:
        if (not isinstance(item, dict) or set(item) != {"type", "args"} or not identifier(item["type"])
                or "." not in item["type"] or not isinstance(item["args"], dict) or len(item["args"]) > 8):
            raise ValueError("invalid Lab actor definition")
        for name, value in item["args"].items():
            if not identifier(name):
                raise ValueError("invalid Lab argument name")
            scalar(value)
    for phase in phases:
        guards = data[phase]
        if not isinstance(guards, list) or not 1 <= len(guards) <= 16:
            raise ValueError("expected 1 to 16 guards per phase")
        seen = set()
        for triple in guards:
            if (not isinstance(triple, list) or len(triple) != 3 or not identifier(triple[0])
                    or not identifier(triple[1]) or tuple(triple[:2]) in seen):
                raise ValueError("expected unique Lab fact, field, value triples")
            seen.add(tuple(triple[:2]))
            scalar(triple[2], guard=True)
        if len({name for name, field in seen}) > 4:
            raise ValueError("at most four Lab facts per phase")
    return data


def validate_body(commands):
    if len(commands) > 47:
        raise ValueError("Lab setup leaves 47 case steps")
    for step in commands:
        if step.cmd == "wait":
            continue
        if (step.cmd == "key" and step.key and step.key.lower() != "escape" and not step.modifiers
                and not step.scroll and step.hold_s is None and not step.observe and not step.target):
            continue
        if step.cmd == "inputs" and not step.target:
            continue
        if step.cmd == "adapter":
            info = getattr(step, "scenario", None)
            if info is None and not step.fields and not step.peer:
                info = dict(name=step.name, mode=step.mode, args={})
            if (info and info.get("mode") == "read" and not info.get("args") and identifier(info["name"])
                    and not set(info) - {"name", "mode", "args", "bind"}):
                step.scenario = info
                continue
        raise ValueError("Lab cases support ticks-based keys and inputs, waits and zero-argument fact reads or binds")


def signature(text):
    if not isinstance(text, str):
        raise ValueError("missing Lab schema")
    return dict(part.split(":") for part in text.split(",")) if text else {}


def attach(call, state, data, compiled):
    caps = state["capabilities"]
    if any(caps.get(k) is not True for k in ("lab", "prepare", "batch", "scenario")) or not state.get("drive"):
        raise ValueError("updated host, drive and Lab access required")
    types = state.get("lab_types")
    if (not isinstance(types, dict) or type(types.get("revision")) is not int
            or type(state.get("adapter_revision")) is not int or not state.get("world") or not state.get("target")):
        raise ValueError("missing Lab registry or Play identity")
    if data["project"] != state["project"] or data["map"] != re.sub(r"^UEDPIE_\d+_", "", state["map"]):
        raise ValueError("case_host_mismatch: Lab project or map changed")
    for item in data["create"]:
        if signature(types.get(item["type"])) != {k: scalar(v) for k, v in item["args"].items()}:
            raise ValueError("invalid Lab actor arguments")
    detail = call("adapters", expected_world=state["world"])
    if detail.get("status") != "ok" or detail.get("adapter_revision") != state["adapter_revision"]:
        raise ValueError("Lab adapters changed")
    facts = {a["name"]: signature(a.get("fields")) for a in detail["adapters"]
             if a.get("status") == "ok" and a.get("kind") == "fact" and a.get("query") is True and a.get("args") == ""}
    for phase in ("before", "ready", "after"):
        for fact, field, value in data.get(phase, []):
            if facts.get(fact, {}).get(field) != scalar(value, guard=True):
                raise ValueError("missing or incompatible Lab guard")
    for step in compiled.commands:
        if step.cmd == "adapter":
            step.fact_fields = facts.get(step.scenario["name"])
            if step.fact_fields is None:
                raise ValueError("expected a registered zero-argument fact")
    args = dict(data, revision=types["revision"])
    compiled.commands.insert(0, Namespace(cmd="setup", scenario=dict(operation="prepare", args=args)))
    compiled.parts.insert(0, "prepare")


def fact_matches(step, row):
    fields = row.get("fields")
    if (row.get("cmd") != "adapter" or row.get("status") != "ok" or row.get("name") != step.scenario["name"]
            or not isinstance(fields, dict)):
        return False
    try:
        return {k: scalar(v) for k, v in fields.items()} == step.fact_fields
    except ValueError:
        return False


def schedule_matches(controls, evidence):
    """Buttons send once per press. Axes sample every tick and release between runs."""
    expected = {}
    ends = {}
    for item in sorted(controls, key=lambda c: c["start"]):
        name = item["key"].casefold()
        samples, releases = expected.get(name, (0, 0))
        axis = "value" in item
        samples += item["ticks"] if axis else 1
        if not axis or ends.get(name) != item["start"]:
            releases += 1
        expected[name] = samples, releases
        ends[name] = item["start"] + item["ticks"]
    if not isinstance(evidence, list) or len(evidence) != len(expected):
        return False
    for row in evidence:
        if not isinstance(row, dict) or not isinstance(row.get("key"), str):
            return False
        counts = expected.pop(row["key"].casefold(), None)
        if not counts:
            return False
        for key, count in zip(("sent", "observed", "release_attempts", "releases_observed"),
                              (counts[0], counts[0], counts[1], counts[1])):
            if type(row.get(key)) is not int or row[key] != count:
                return False
    return not expected


def releases_reached(evidence):
    """Every press and release which was sent reached the viewport. It does not say that the player processed them."""
    counts = ("sent", "observed", "release_attempts", "releases_observed")
    return (isinstance(evidence, list) and bool(evidence)
            and all(isinstance(row, dict) and all(type(row.get(k)) is int for k in counts)
                    and row["sent"] == row["observed"] and row["release_attempts"] == row["releases_observed"]
                    and bool(row["sent"]) == bool(row["release_attempts"]) for row in evidence))


def delivered_inputs(step, row):
    """A whole schedule ran: every interval was sent and released over the scheduled ticks, and cleanup confirmed."""
    down, up = row.get("press_tick"), row.get("release_tick")
    span = max(c["start"] + c["ticks"] for c in step.controls) - min(c["start"] for c in step.controls)
    return (row.get("cleanup") is True and type(down) is int and type(up) is int and up - down == span
            and schedule_matches(step.controls, row.get("controls")))


def evidence_gap(result, state, commands, run_id):
    """Disposal has no source step. It must follow input and precede observed absence."""
    control = commands[0].cmd not in ("guard", "setup")
    guarded = commands[0].cmd != "setup"
    missing = "missing_guard_evidence" if guarded else "missing_lab_evidence"
    if (result.get("suite_case" if control else "start_guard" if guarded else "lab_managed") is not True
            or result.get("id") != run_id or result.get("world") != state["world"]
            or type(result.get("inherited_modified")) is not bool or result.get("input_unknown")
            or result.get("partial") or result.get("truncated") or result.get("cleanup") is not True
            or "lab_failure_phase" in result or "lab_cleanup_error" in result):
        return missing
    rows = result["rows"]
    start = result.get("lab_start_tick")
    ready = rows[0].get("tick")
    if type(ready) is not int or ready < 0:
        return missing
    if guarded:
        if (result["inherited_modified"] or result.get("after_input") is not False or
                any(result.get(k) for k in ("modified", "setup", "history_unknown", "last_intervention",
                                            "guard_phase", "guard_index", "lab_managed"))):
            return missing
    elif type(start) is not int or not 0 <= start < ready or rows[0].get("operation") != "prepare":
        return missing
    last = 0 if control else ready
    first = None
    for i, (row, step) in enumerate(zip(rows, commands), 1):
        if (row.get("cmd") != step.cmd or row.get("skipped") or type(row.get("step")) is not int
                or row["step"] != i
                or row.get("status") != {"wait": "completed", "key": "delivered",
                                         "inputs": "delivered"}.get(step.cmd, "ok")):
            return missing
        if guarded and step.cmd == "guard" and (row.get("quality") != "observed" or row.get("source") != "guard"):
            return missing
        if guarded and row.get("id") != run_id:
            return missing
        if guarded or step.cmd != "wait":
            if row.get("world") != state["world"] or type(row.get("tick")) is not int or row["tick"] < last:
                return missing
            if step.cmd == "wait":
                last = row["tick"]
        if step.cmd == "adapter":
            if not fact_matches(step, row) or (guarded and row.get("bind") != step.scenario["bind"]):
                return missing
            last = row["tick"]
        if step.cmd == "key":
            down, up = row.get("press_tick"), row.get("release_tick")
            if (row.get("id") != run_id or str(row.get("key", "")).casefold() != step.key.casefold()
                    or type(down) is not int or type(up) is not int or not last <= down <= up <= row["tick"]
                    or row.get("viewport_down") is not True or row.get("viewport_up") is not True):
                return missing
            if guarded and up - down != step.ticks:
                return missing
            first = first or dict(step=i, tick=down, cmd="key")
            last = row["tick"]
        if step.cmd == "inputs":
            down, up = row.get("press_tick"), row.get("release_tick")
            if row.get("id") != run_id or not delivered_inputs(step, row) or not last <= down <= up <= row["tick"]:
                return missing
            first = first or dict(step=i, tick=down, cmd="inputs")
            last = row["tick"]
        if (row.get("modified") or row.get("setup")) and result.get("modified") is not True:
            return missing
        if row.get("history_unknown") and not result.get("history_unknown"):
            return missing
    check_tick = result.get("guard_input_tick" if guarded else "lab_input_check_tick")
    if control:
        check_tick = first and first["tick"]
    if result.get("first_input") != first or check_tick != (first and first["tick"]):
        return missing
    if first and any(type(t) is not int for t in (
            result["first_input"]["step"], result["first_input"]["tick"], check_tick)):
        return missing
    if guarded:
        return None if first else missing
    count = len(commands[0].scenario["args"]["create"])
    objects = result.get("lab_objects")
    if not isinstance(objects, list) or len(objects) != count or result.get("after_input") is not bool(first and count):
        return missing
    if (count or result["inherited_modified"]) and (result.get("modified") is not True or not result.get("setup")):
        return missing
    if not count:
        return missing if any(k in result for k in ("last_intervention", "lab_cleanup_tick", "lab_observation_tick")) else None
    mark = result.get("last_intervention")
    end = result.get("lab_cleanup_tick")
    if (not isinstance(mark, dict) or mark.get("operation") != "dispose" or "step" in mark
            or type(mark.get("tick")) is not int or type(end) is not int or not last <= mark["tick"] < end
            or type(result.get("lab_observation_tick")) is not int or result["lab_observation_tick"] != end):
        return missing
    for i, item in enumerate(objects, 1):
        if (not isinstance(item, dict) or type(item.get("ordinal")) is not int or item["ordinal"] != i
                or any(item.get(k) is not True for k in ("allocated", "init_started", "release_called", "released", "gone"))):
            return missing
    return None
