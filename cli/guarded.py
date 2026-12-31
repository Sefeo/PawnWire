# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Review a recording into a portable case with a mandatory, native first step."""
import json
import math
import re
from argparse import Namespace

if __package__:
    from . import lab_setup
else:
    import lab_setup


def require(condition, reason="invalid guarded case"):
    if not condition:
        raise ValueError(reason)


def exact(value, names):
    require(isinstance(value, dict) and set(value) == set(names.split()))


def schema(spec):
    exact(spec, "fields version")
    require(type(spec["version"]) is int and 0 < spec["version"] < 2**31)
    fields = spec["fields"]
    require(isinstance(fields, str) and 0 < len(fields) <= 1024)
    parts = fields.split(",")
    require(all(re.fullmatch(r"[\w.]{1,64}:(bool|string|number)", p) for p in parts))
    result = lab_setup.signature(fields)
    require(len(parts) == len(result) <= 8)
    return result


def validate(doc):
    exact(doc, "version project map requires start steps checks")
    require(type(doc["version"]) is int and doc["version"] == 1 and doc["requires"] == ["start_guard"])
    start = doc["start"]
    exact(start, "package facts contracts")
    package = start["package"]
    require(isinstance(package, str) and re.fullmatch(r"/Game/(?:[\w-]+/)*[\w-]+", package)
            and package.rsplit("/", 1)[1] == doc["map"] and isinstance(doc["project"], str)
            and re.fullmatch(r"[\w-]{1,128}", doc["project"]), "confirm project and /Game/ map package")
    contracts = start["contracts"]
    require(isinstance(contracts, dict) and all(lab_setup.identifier(k) and "." in k for k in contracts))
    fields = {name: schema(spec) for name, spec in contracts.items()}
    facts = start["facts"]
    require(isinstance(facts, list) and 1 <= len(facts) <= 16, "choose 1 to 16 starting facts")
    seen = set()
    for item in facts:
        require(isinstance(item, list) and len(item) == 3)
        name, field, value = item
        require(lab_setup.identifier(name) and lab_setup.identifier(field) and (name, field) not in seen
                and fields.get(name, {}).get(field) == lab_setup.scalar(value, guard=True), "invalid starting fact")
        seen.add((name, field))
    used = {name for name, _ in seen}
    require(len(used) <= 4)
    steps = doc["steps"]
    require(isinstance(steps, list) and 3 <= len(steps) <= 48 and steps[0] == "guard start"
            and all(isinstance(s, str) for s in steps) and len("; ".join(steps)) <= 4096)
    pressed, bindings = False, {}
    for step in steps[1:]:
        bind = re.fullmatch(r"bind ([A-Za-z][A-Za-z0-9_]{0,47}) ([\w.]{1,64})", step)
        if bind:
            label, name = bind.groups()
            require(pressed and name in fields and label not in bindings)
            bindings[label] = name
            used.add(name)
            continue
        require(not bindings, "put fact bindings after gameplay")
        if re.fullmatch(r"wait (?:[0-3](?:\.\d{1,6})?|4(?:\.0{1,6})?)", step):
            continue
        key = re.fullmatch(r"key ([A-Za-z][A-Za-z0-9_]{0,63}) --ticks ([1-9]\d{0,2})", step)
        require(key and int(key[2]) <= 300 and key[1].lower() not in
                ("escape", "none", "mousescrollup", "mousescrolldown"), "expected a digital key and 1–300 ticks")
        pressed = True
    require(used == fields.keys())
    checks = doc["checks"]
    require(isinstance(checks, list) and 1 <= len(checks) <= 32, "supply a gameplay check")
    for check in checks:
        require(isinstance(check, list) and len(check) == 3 and isinstance(check[0], str))
        label, _, field = check[0].partition(".")
        value = check[2]
        require(label in bindings and check[1] in ("==", "!=")
                and not (isinstance(value, str) and value.startswith("$"))
                and fields[bindings[label]].get(field) == lab_setup.scalar(value, guard=True),
                "expected a typed literal for a bound field")


def attach(call, state, compiled):
    caps = state["capabilities"]
    require(state.get("drive") is True and all(caps.get(k) is True for k in ("start_guard", "scenario", "batch")),
            "start_guard requires an updated Bridge with Play and control")
    require(not any(state.get(k) for k in ("modified", "history_unknown", "setup", "multiplayer_pie"))
            and state.get("world") and state.get("target") and type(state.get("adapter_revision")) is int,
            "start a clean standalone Play")
    info = call("adapters", expected_world=state["world"])
    require(info.get("status") == "ok" and info.get("adapter_revision") == state["adapter_revision"],
            "adapter_changed")
    contracts = compiled.commands[0].scenario["args"]["contracts"]
    for name, spec in contracts.items():
        matches = [a for a in info["adapters"] if a["name"] == name]
        require(len(matches) == 1 and type(matches[0].get("version")) is int and all(matches[0].get(k) == v for k, v in
                dict(spec, status="ok", kind="fact", args="").items()) and matches[0].get("query") is True,
                "missing or changed starting fact " + name)
    for step in compiled.commands:
        if step.cmd == "adapter":
            step.fact_fields = schema(contracts[step.scenario["name"]])


def origin(row):
    require(isinstance(row["event"], str) and re.fullmatch(r"e[0-9]+", row["event"])
            and type(row["tick"]) is int and row["tick"] >= 0)


def timestamp(row, extra=""):
    exact(row, "event tick seconds source possession " + extra)
    origin(row)
    require(type(row["seconds"]) in (int, float) and math.isfinite(row["seconds"]) and row["seconds"] >= 0
            and isinstance(row["source"], str)
            and (row["possession"] is None or type(row["possession"]) in (int, str)))


def attach_control(call, state, compiled, checks):
    info = call("adapters", expected_world=state["world"])
    require(info.get("status") == "ok" and info.get("adapter_revision") == state["adapter_revision"])
    for step in compiled.commands:
        if step.cmd == "adapter":
            matches = [a for a in info["adapters"] if a.get("name") == step.scenario["name"]]
            require(len(matches) == 1 and matches[0].get("query") is True and matches[0].get("kind") == "fact"
                    and matches[0].get("status") == "ok" and matches[0].get("args") == "")
            step.fact_fields = lab_setup.signature(matches[0]["fields"])
            for key, op, value in checks:
                label, _, field = key.partition(".")
                if label == step.scenario["bind"]:
                    kind = lab_setup.scalar(value)
                    require(step.fact_fields.get(field) == kind and (kind == "number" or op in ("==", "!=")))


def promote(draft):
    exact(draft, "draft clip window project map package presses mapped start_samples check_candidates issues review")
    require(type(draft["draft"]) is int and draft["draft"] == 1 and draft["issues"] == [] and draft["review"] == [],
            "resolve every issue and clear the review checklist after checking the draft")
    require(isinstance(draft["presses"], list) and isinstance(draft["start_samples"], dict)
            and isinstance(draft["check_candidates"], list))
    window = draft["window"]
    require(isinstance(draft["clip"], str) and re.fullmatch("[0-9a-f]{16}", draft["clip"])
            and isinstance(window, list) and len(window) == 2
            and all(type(t) in (float, int) and math.isfinite(t) for t in window)
            and 0 <= window[0] < window[1] <= window[0]+30 and isinstance(draft["mapped"], list))
    for action in draft["mapped"]:
        timestamp(action, "action")
        require(isinstance(action["action"], str))
    steps = ["guard start"]
    previous = None
    for press in draft["presses"]:
        require(isinstance(press, dict) and set(press) <= {"key", "ticks", "down", "up", "wait_before"}
                and isinstance(press.get("key"), str) and type(press.get("ticks")) is int
                and "down" in press and "up" in press)
        down, up = press["down"], press["up"]
        timestamp(down)
        timestamp(up)
        require(down["source"] == up["source"] == "viewport" and down["tick"] < up["tick"]
                and down["seconds"] < up["seconds"])
        require(previous is None or (previous["tick"] < down["tick"] and previous["seconds"] < down["seconds"]),
                "overlapping_keys: remove an overlapping press or record the keys separately")
        previous = up
        if "wait_before" in press:
            require(type(press["wait_before"]) in (int, float))
            steps.append(f"wait {press['wait_before']}")
        steps.append(f"key {press['key']} --ticks {press['ticks']}")
    contracts, facts, checks, labels = {}, [], [], {}
    for name, sample in draft["start_samples"].items():
        timestamp(sample, "fields schema version")
        require(isinstance(sample, dict) and isinstance(sample.get("fields"), dict))
        require(sample["source"] == "adapter" and not any(type(v) is float for v in sample["fields"].values()),
                "Starting facts require exact strings, booleans or integers with magnitude below 2^53, never floats.")
        contracts[name] = dict(fields=sample["schema"], version=sample["version"])
        facts.extend([name, field, value] for field, value in sample["fields"].items())
    for check in draft["check_candidates"]:
        exact(check, "fact field observed expected op event tick before_last_press")
        origin(check)
        require(check["op"] in ("==", "!=") and type(check["before_last_press"]) is bool,
                "choose == or != for each check")
        observed_type = lab_setup.scalar(check["observed"])
        require(isinstance(check, dict) and check.get("expected") is not None,
                "supply expected values or remove unwanted check candidates")
        name = check["fact"]
        require(lab_setup.identifier(name) and lab_setup.identifier(check["field"]))
        require(name in contracts and schema(contracts[name]).get(check["field"]) == observed_type,
                "check does not match the recorded fact contract")
        if name not in labels:
            labels[name] = f"result{len(labels)+1}"
            steps.append(f"bind {labels[name]} {name}")
        checks.append([labels[name]+"."+check["field"], check["op"], check["expected"]])
    doc = dict(version=1, project=draft["project"], map=draft["map"], requires=["start_guard"],
               steps=steps, checks=checks, start=dict(package=draft["package"], facts=facts, contracts=contracts))
    validate(doc)
    return doc


def review(args, compile_case, parse, compile_plan):
    require(args.file.name.endswith(".pwdraft.json") and args.output.name.endswith(".pw.json"),
            "review needs a .pwdraft.json input and a new .pw.json output")
    with args.file.open("rb") as stream:
        raw = stream.read(65537)
    require(len(raw) <= 65536, "draft exceeds 64 KiB")
    doc = promote(json.loads(raw.decode("utf-8-sig"), object_pairs_hook=lab_setup.unique))
    compile_case(doc, Namespace(variant="main", allow_setup=False, frames=False), parse, compile_plan)
    data = json.dumps(doc, indent=2, allow_nan=False).encode() + b"\n"
    require(len(data) <= 65536, "case exceeds 64 KiB")
    with args.output.open("xb") as out:
        out.write(data)
    return dict(status="reviewed", output=str(args.output), steps=len(doc["steps"]), checks=len(doc["checks"]))
