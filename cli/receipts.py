# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Read-only projections of plan and multiplayer case evidence."""
import json
import math
import os
from pathlib import Path
import re


def load(name):
    name = os.fspath(name)
    path = Path(name)
    if re.fullmatch("[a-fA-F0-9]{32}", name):
        roots = [Path("Saved/PawnWire/Plans")]
        if os.getenv("PAWNWIRE_OUTPUT_DIR"):
            roots.append(Path(os.environ["PAWNWIRE_OUTPUT_DIR"]))
        hits = {p.resolve() for root in roots if (p := root / (name + ".json")).is_file()}
        if len(hits) != 1:
            raise ValueError("receipt missing or ambiguous, give the exact JSON file")
        path = hits.pop()
    if not path.is_file() or path.suffix.lower() != ".json":
        raise ValueError("expected a receipt JSON file or full plan ID")
    with path.open("rb") as stream:
        limit = 16 * 1024 * 1024
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("receipt exceeds 16 MiB")
    result = json.loads(data)
    if (not isinstance(result, dict) or not isinstance(result.get("status"), str)
            or not any(isinstance(result.get(k), list) for k in ("rows", "lanes"))
            or (path != Path(name) and result.get("id") != name)):
        raise ValueError("invalid receipt or mismatched ID")
    return result


def motion(result):
    rows = result.get("trace", [])
    tracks = result.get("tracks", {})
    names = sorted(set(tracks).union(*(r.keys() for r in rows)) - {"ms"})
    for name in names:
        spans = tracks.get(name) or [{}]
        index = 0
        for i, span in enumerate(spans):
            end = spans[i+1]["from_ms"] if i+1 < len(spans) else math.inf
            points = []
            missing = 0
            while index < len(rows) and rows[index]["ms"] < end:
                row = rows[index]
                index += 1
                if row["ms"] < span.get("from_ms", 0) or row["ms"] > span.get("gone_ms", math.inf):
                    missing += 1
                elif name in row:
                    point = row[name]
                    if not isinstance(point, list) or len(point) != 3 or not all(math.isfinite(x) for x in point):
                        raise ValueError("invalid position")
                    points.append((row["ms"], point))
                else:
                    missing += 1
            item = dict(track=name, samples=len(points), missing=missing)
            if span:
                item["pawn"] = span["pawn"]
            if points:
                start, last = points[0][1], points[-1][1]
                item.update(first_cm=start, last_cm=last)
                if len(points) > 1:
                    item.update(displacement_cm=round(math.dist(start, last), 3),
                                excursion_cm=round(max(math.dist(start, p) for _, p in points), 3),
                                max_gap_ms=round(max(b[0]-a[0] for a, b in zip(points, points[1:])), 2))
            yield item


def select(row, keys):
    return {k: row[k] for k in keys.split() if k in row}


def summary(r, view="show"):
    head = select(r, "status verdict verdict_reason first_failure reason error fix unavailable_path modified inherited_modified "
                  "history_unknown after_input stopped cleanup input_released release_unavailable truncated "
                  "trace_thinned trace_paged partial receipt_saved receipt path id checks check_notes "
                  "dropped_calls_unavailable ran_ms join_ms settle_ms coverage "
                  "failure_receipt step writes setup fixture clean_pass execution_status variant frames sheet sheet_error "
                  "world target pid delivery retry_safe interrupted interruption recovery batch_ids trace_rows "
                  "event_gap events_truncated output_error capture_error input_sent no_input "
                  "first_input input_unknown last_intervention capture_unavailable seats count "
                  "lab_failure_phase lab_cleanup_error lab_managed lab_objects lab_start_tick lab_input_check_tick lab_observation_tick lab_cleanup_tick case_step")
    if "settle_ms" in r:
        target=r.get("join_ms",0)+r["settle_ms"]
        if (r["status"]!="completed" or "join_ms" not in r or r.get("ran_ms",0)<target or
                r.get("interrupted") or r.get("interruption") or r.get("stopped") or
                any(l.get("cut") or l.get("stopped") or l.get("sent") is False for l in r.get("lanes",[])) or
                any(not s.get("reference") and (s.get("last_sample_ms",-1)<target or s.get("truncated")
                    or any("value" not in p for p in s["points"]) or len({p.get("pawn") for p in s["points"]})>1)
                    for s in r.get("state",[]))):
            head["coverage"]="incomplete"
    if "trace_rows" in r and len(r.get("trace", [])) != r["trace_rows"]:
        head["trace_incomplete"] = True
    if view == "show" and "lanes" in r:
        head["lanes"] = [select(l, "peer index action key route injected_ms observed_ms last_ms cut stopped "
                                   "ticks requested_s simulation_s max_step_s sent action_tick") for l in r["lanes"]]
    if view in ("show", "motion") and ("trace" in r or "tracks" in r):
        head["motion"] = list(motion(r))
    if view in ("show", "changes"):
        changes = []
        for series in r.get("state", []):
            ps = series["points"]
            item = select(series, "path truncated last_sample_ms reference")
            if ps:
                item.update(first=ps[0], last=ps[-1], transitions=len(ps)-1)
                if len(ps) > 1:
                    item["first_transition_ms"] = ps[1]["ms"]
                if any("value" not in p for p in ps):
                    item["gaps"] = sorted({p.get("unavailable","unknown") for p in ps if "value" not in p})
                if len({p.get("pawn") for p in ps}) > 1:
                    item["replaced"] = True
            else:
                item["unavailable"] = True
            changes.append(item)
        if changes:
            head["state"] = changes
        if "explain" in r:
            head["explain"] = r["explain"]
    if "rows" in r and view!="errors":
        head["steps"] = [select(s, "step cmd status reason path value unavailable values delta key action press_tick release_tick "
                                   "modified operation writes truncated partial cleanup release_unavailable check controls last_input_tick "
                                   "skipped taken sent action_tick delta_incomplete delta_unavailable velocity_unavailable") for s in r["rows"]
                         if view=="show" or s.get("cmd") in ("state","bind","observe","motion")]
        if any(s.get("cmd")=="state" and any("unavailable" in v for v in s.get("values",[]))
               for s in r["rows"]):
            head["coverage"]="incomplete"
    diag = r.get("diagnostics") or {}
    if diag:
        head["diagnostics"] = {k:v for k,v in diag.items() if v}
        if diag.get("dropped_calls"):
            head.update(dropped_calls_scope="run", dropped_calls_reason="no_owning_connection")
    elif "lanes" in r:
        head["diagnostics_unavailable"] = True
    return head


def compact(value):
    return json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":"))


def observation(result, *, as_json):
    """A snapshot has no automatic receipt. Keep the providers, identity and comparison."""
    data = {k: v for k, v in result.items() if k != "reports" or v}
    if as_json or result.get("status") != "ok":
        return compact(data)
    values = data.pop("values", {})
    return "\n".join([" ".join(f"{k}={compact(v)}" for k,v in data.items()),
                      *(f"{compact(k)}={compact(v)}" for k,v in values.items())])


def describe(r):
    """Only suggest reads. Bindings and game strings are data."""
    head=select(r,"status project map world target drive ready reason server modified setup peer_trials peer_timed_actions")
    if r.get("capabilities"):
        head["available"]=[k for k,v in r["capabilities"].items() if v is True]
    seats=[]
    for row in r.get("peers",[r]):
        item=select(row,"seat transport NetRole ready reason pawn WorldId")
        actions=row.get("actions",[])
        item["actions"]=[[a["name"],a.get("type")] for a in actions[:12]]
        if len(actions)>12:
            item["more_actions"]=len(actions)-12
        seats.append(item)
    head["players"]=seats
    if r.get("multiplayer_pie"):
        head["next"]="compare --help" if r.get("ready") else "describe --peers --json"
        if r.get("peer_trials") and r.get("drive") and r.get("ready"):
            head["next"]="observe --help"
            head["binding"]="Check a unique server name or class with compare 'actor(NAME):PROPERTY' before input."
        if r.get("investigation_reference"):
            head["investigation_reference"]=r["investigation_reference"]
    else:
        head["next"]="observe --help" if r.get("drive") else "describe --json"
    head["details"]="describe --peers --json" if r.get("multiplayer_pie") else "describe --json"
    return compact(head)


def text(data):
    lines=[]
    lanes=data.pop("lanes",[])
    tracks=data.pop("motion",[])
    state=data.pop("state",[])
    steps=data.pop("steps",[])
    diag=data.pop("diagnostics",{})
    if diag.get("dropped_calls"):
        data.pop("dropped_calls_scope", None)
        data.pop("dropped_calls_reason", None)
    if data.get("receipt"):
        data.pop("id",None)
    for k in ("ran_ms","join_ms"):
        if k in data:
            data[k]=round(data[k],2)
    def fields(row):
        return " ".join(f"{k}={compact(v)}" for k,v in row.items())
    lines.append(fields(data))
    for step in steps:
        values=step.pop("values",None)
        if step.get("cmd")=="observe" and isinstance(values,dict):
            pawn=values.get("pawn",{})
            point=pawn.get("pos")
            if point is not None:
                step["cm"]=[round(x,3) for x in point]
            if "grounded" in pawn:
                step["grounded"]=pawn["grounded"]
            if "velocity_unavailable" in pawn:
                step["velocity_unavailable"]=pawn["velocity_unavailable"]
            if set(values)-{"pawn"} or not pawn:
                step["providers"]=values
        elif step.get("cmd")=="state" and isinstance(values,list):
            step["values"]=[select(v,"path value unavailable reason") for v in values]
        elif values is not None:
            step["values"]=values
        if not step.get("delta"):
            step.pop("delta",None)
        lines.append(fields(step))
    for lane in lanes:
        for k in ("injected_ms","observed_ms","last_ms","simulation_s"):
            if k in lane:
                lane[k]=round(lane[k],4)
        lines.append(fields(lane))
    for t in tracks:
        name=compact(t.pop("track"))
        def point(p):
            return compact([round(x,3) for x in p])
        start=point(t.pop("first_cm",[]))
        end=point(t.pop("last_cm",[]))
        delta=t.pop("displacement_cm",None)
        peak=t.pop("excursion_cm",None)
        if peak is not None:
            t["delta_cm"]=delta
            if peak!=delta:
                t["peak_cm"]=peak
        if not t["missing"]:
            del t["missing"]
        if start==end and peak==0:
            lines.append(f"{name} cm {start} sampled excursion=0 "+fields(t))
        else:
            lines.append(f"{name} cm {start}->{end} "+fields(t))
    # Share long identical subject paths without conflating their per-machine coverage.
    subjects = {}
    for s in state:
        peer, _, subject = s.get("path", "").partition("/")
        if re.fullmatch(r"@(?:s|c[1-4])", peer) and len(subject) > 32:
            subjects[subject] = subjects.get(subject, 0) + 1
    labels = {}
    for s in state:
        def value(p):
            return compact(p["value"] if set(p)=={"ms","value"} else p)
        path=s.pop("path")
        peer, _, subject = path.partition("/")
        if subjects.get(subject, 0) > 1 and re.fullmatch(r"@(?:s|c[1-4])", peer):
            if subject not in labels:
                labels[subject] = f"path{len(labels)+1}"
                lines.append(f"{labels[subject]}={compact(subject)}")
            path=peer+"/"+labels[subject]
        path=compact(path)
        if "last_sample_ms" in s:
            s["last_sample_ms"]=round(s["last_sample_ms"],2)
        before=value(s.pop("first",{}))
        after=value(s.pop("last",{}))
        lines.append(f"{path} {before}->{after} "+fields(s))
    if diag.get("dropped_calls"):
        # Only diagnostics nested in a run come from FRunDiagnostics, never compare history.
        calls = []
        for row in diag.pop("dropped_calls"):
            call = dict(row)
            if call.get("actor") and call.get("server_actor") == call["actor"]:
                call.pop("server_actor")
                call["server_match"] = True
            calls.append(call)
        lines.append("scope=run reason=no_owning_connection dropped_calls="+compact(calls))
    if diag:
        lines.append("run "+fields(diag))
    return "\n".join(lines)


def render(result, view="show", *, as_json=False):
    try:
        data=summary(result, view)
        return compact(data) if as_json else text(data)
    except (KeyError, TypeError, IndexError, AttributeError, OverflowError, RecursionError) as exc:
        raise ValueError("invalid receipt data") from exc
