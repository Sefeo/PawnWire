# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Compile explicit multiplayer lanes and evaluate replicated motion evidence."""
import itertools
import math
import re
import time
import uuid

if __package__:
    from .verification import finalize
    from . import scenarios
else:
    from verification import finalize
    import scenarios

PRINTED_ROWS = 85   # A longer trace is thinned in what is printed. Saved case files keep every row.


def is_path(actor):
    """A state path such as @s/pawn(@c1):Health, not a player's position."""
    return ":" in actor or "#" in actor


def read(call, actor, fields=None):
    m = re.fullmatch(r"(@s|@c[1-9]\d*)/(?:p1|pawn\((@c[1-9]\d*)\))", actor)
    if not m or actor == "@s/p1":
        if "/actor(" in actor:
            raise ValueError("actor reads need a property: read '@s/actor(NAME):PROPERTY' "
                             "or compare 'actor(NAME):PROPERTY'. For pawn position use read '@s/pawn(@c1)' pos")
        raise ValueError("expected @c1/p1 or @s/pawn(@c1)")
    result = call("read", peer=m[1], owner=m[2] or m[1])
    if fields:
        keep = set(fields.split(",")) | {"status","peer","owner","WorldId","PIEInstance","NetRole","tick","host_us","reason"}
        return {k:v for k,v in result.items() if k in keep}
    return result


def raw_step(peer, step, offset):
    result=dict(peer=peer,offset_ms=offset)
    def duration(s):
        if not 0<float(s)<=10:
            raise ValueError("duration must be 1–10000 ms")
        ms=round(float(s)*1000)
        if not 1<=ms<=10000:
            raise ValueError("duration must be 1–10000 ms")
        return ms

    until=re.fullmatch(r"until (.+?)(?: within=([0-9.]+))?",step,re.S)
    if until:
        text=until[1].strip()
        if len(text)>1 and text[0]==text[-1] and text[0] in "\"'":
            text=text[1:-1]
        condition=scenarios.path_condition(text)
        if not condition:
            raise ValueError("expected until 'SUBJECT:PROPERTY<value' [within=seconds]")
        return dict(result,route="until",state=condition,within_ms=duration(until[2] or "5"))

    wait=re.fullmatch(r"wait ([0-9.]+)",step)
    if wait:
        return dict(result,route="wait",duration_ms=duration(wait[1]))
    key=re.fullmatch(r"key (\w+)(?: --ticks (\d+)| --seconds ([0-9.]+)| --tap)?",step)
    if key:
        ticks=int(key[2] or 1)
        if not 1<=ticks<=600 or (key[1] in ("MouseScrollUp","MouseScrollDown") and (ticks>1 or key[3])):
            raise ValueError("invalid key duration or wheel hold")
        if key[3]:
            result["duration_ms"]=duration(key[3])
        return dict(result,route="key",key=key[1],ticks=ticks)

    mouse=re.fullmatch(r"mouse ([-+.0-9]+) ([-+.0-9]+)(?: --ticks (\d+))?(?: --hold (\w+))?",step)
    stroke=re.fullmatch(r"stroke ([-+.0-9,/]+)(?: --hold (\w+))?",step)
    if mouse:
        rows=[(mouse[1],mouse[2],mouse[3] or "1")]
        hold=mouse[4]
    elif stroke:
        rows=[s.split(",") for s in stroke[1].split("/")]
        hold=stroke[2]
    else:
        raise ValueError("expected do, key, wait, mouse or stroke in parallel lane")
    segments=[dict(x=float(x),y=float(y),ticks=int(t)) for x,y,t in rows]
    if (len(segments)>32 or sum(s["ticks"] for s in segments)>600 or
            any(s["ticks"]<1 or max(abs(s["x"]),abs(s["y"]))>500 for s in segments)):
        raise ValueError("invalid stroke")
    if hold:
        result["key"]=hold
    return dict(result,route="stroke",segments=segments)


def lane(node, step, offset=0, *, offline=False, timed=False):
    step=step.strip()
    if not step.startswith("do "):
        return raw_step(node["seat"],step,offset)
    # Move only a trailing value past one hold. Keep duplicate and mixed flags invalid.
    step = re.sub(r"^(do [\w.-]+) (--tap|--ticks \d+|--seconds [0-9.]+) (--value=[0-9.,+-]+)$",
                  r"\1 \3 \2", step)
    match = re.fullmatch(r"do ([\w.-]+)(?: --value=([0-9.,+-]+))? (?:--tap|--ticks (\d+)|--seconds ([0-9.]+))", step)
    if not match:
        raise ValueError("expected do ACTION [--value=X,Y] --ticks N, --seconds S or --tap")
    options = ([dict(handle=match[1])] if offline else
               [a for a in node["actions"] if match[1] in (a["name"],a["handle"])])
    if not offline and not node["actions"]:
        raise ValueError(f"no_input_actions: {node['seat']} has no Enhanced Input action mapped. Press its keys with key KEY --ticks N.")
    if len(options)!=1:
        raise ValueError(f"action unavailable or ambiguous on {node['seat']}. "
                         "Use describe --peers --json and choose a mapped action handle for that seat")
    values = [float(v) for v in (match[2] or "1").split(",")]
    if not 1<=len(values)<=3 or not any(values) or not all(math.isfinite(v) and abs(v)<=1 for v in values):
        raise ValueError("invalid action value")
    count = {"bool":1,"axis1d":1,"axis2d":2,"axis3d":3}.get(options[0].get("type"))
    if count and len(values)!=count:
        raise ValueError(f"{match[1]} needs {count} components in --value ({options[0]['type']})")
    result = dict(peer=node["seat"],action=options[0]["handle"],value=values,offset_ms=offset)
    if match[4]:
        if not timed and not offline:
            raise ValueError("peer_timed_actions unavailable on this host, use --ticks")
        result["hold_s"]=float(match[4])
        if not .01<=result["hold_s"]<=5:
            raise ValueError("--seconds requires .01..5 simulation seconds")
    else:
        result["ticks"]=int(match[3] or 1)
        if not 1<=result["ticks"]<=600:
            raise ValueError("--ticks requires 1..600")
    return result


def complete(call, result):
    """A long trace arrives in parts."""
    if not result.get("trace_paged"):
        return result
    rows, start = [], 0
    while start is not None:
        page = call("trace", id=result["id"], **{"from": start})
        if page["status"] != "ok":
            return result    # Without the trace no motion check can be judged.
        rows += page["rows"]
        following = page.get("next")
        if following is not None and (type(following)!=int or following!=len(rows) or following<=start):
            return result
        start = following
    if len(rows) == result.get("trace_rows"):
        result["trace"] = rows
        del result["trace_paged"]
    return result


def brief(result):
    """The same result with a long trace thinned, for printing."""
    trace = result.get("trace")
    if not trace or len(trace) <= PRINTED_ROWS:
        return result
    step = -(-len(trace) // (PRINTED_ROWS - 1))
    rows = trace[::step]
    if rows[-1] is not trace[-1]:
        rows.append(trace[-1])
    return dict(result, trace=rows, trace_thinned=step)


def parallel(text, timeout):
    m = re.fullmatch(r"parallel(?: skew_ms=(\d+))?\s*\{([^{}]+)\}",text.strip())
    if not m:
        raise ValueError("expected parallel skew_ms=20 { @c1 [do ACTION --tap] | @c2 [do ACTION --tap] }")
    lanes = []
    for item in m[2].split("|"):
        # A step may name an array element, such as Items[0].
        part = re.fullmatch(r"(@c[1-9]\d*)(\s+follow)?\s*\[((?:[^\[\]]|\[\d+\])+)\]",item.strip())
        if not part:
            raise ValueError("invalid parallel lane")
        lane = dict(peer=part[1],steps=[s.strip() for s in part[3].split(';')])
        if part[2]:
            lane["follow_new_pawn"] = True
        lanes.append(lane)
    return dict(mode="explore",timeout_ms=int(timeout*1000),phases=[
        dict(id="parallel",parallel=lanes,max_skew_ms=int(m[1] or 20),max_late_ms=50)])


def pawn_at(tracks, name, ms):
    """Which pawn a track shows at a time. None when the host did not say."""
    found = None
    for part in tracks.get(name, ()):
        if part["from_ms"] <= ms:
            found = part["pawn"]
    return found


def motion_metrics(rows, tracks=None):
    """Same-host-time disagreement only. No inferred server correction."""
    tracks = tracks or {}
    if not rows:
        return {}
    metrics={}
    for name in rows[0]:
        if not name.startswith("@c") or "/" not in name:
            continue
        server="@s/"+name.split("/",1)[1]
        errors=[]
        reversals=[]
        prev=last=None
        gaps=0
        shown=None
        for r in rows:
            pawn=pawn_at(tracks,name,r.get("ms",0))
            # Two machines may briefly show different pawns after a respawn. Those are never compared.
            if server not in r or name not in r or pawn!=pawn_at(tracks,server,r.get("ms",0)):
                prev=last=None
                gaps+=1
                continue
            if pawn!=shown:
                prev=last=None
                shown=pawn
            errors.append((math.dist(r[server],r[name]),r["ms"]))
            if last and 0<r["ms"]-last["ms"]<=100:
                delta=[a-b for a,b in zip(r[name],last[name])]
                if prev and sum(a*b for a,b in zip(delta,prev))<0:
                    reversals.append((math.hypot(*delta),r["ms"]))
                prev=delta
            else:
                prev=None
            last=r
        if errors:
            peak,when=max(errors)
            entry=dict(peak_cm=round(peak,2),at_ms=round(when,2),
                       final_cm=round(errors[-1][0],2),missing=gaps)
            if reversals:
                distance,t=max(reversals)
                entry["reversal_candidate"]=dict(cm=round(distance,2),at_ms=round(t,2),cause="unknown")
            metrics[name]=entry
    return metrics


def moved(rows, name, check, covered, ended):
    """Verdict and note for one pawn's part of a track. Its rows never cross a death or respawn."""
    if rows and all(name in r for r in rows):
        if max(math.dist(rows[0][name],r[name]) for r in rows)>=check["displacement_cm_min"]:
            return "PASS", None
        if ended:
            return "INCONCLUSIVE", "pawn_gone"
        if covered:
            return "FAIL", None
    return "INCONCLUSIVE", None


def displacement(rows, parts, name, check):
    within=check["within_ms"]
    window=[r for r in rows if r["ms"]<=within]
    covered=rows[-1]["ms"]>=within
    if not parts:
        return moved(window,name,check,covered,False)
    if check.get("pawn")!="respawned":
        end=parts[0].get("gone_ms",math.inf)
        return moved([r for r in window if r["ms"]<end],name,check,covered,end<=within)
    outcome=("INCONCLUSIVE","no_new_pawn")
    for part in parts[1:]:
        end=part.get("gone_ms",math.inf)
        outcome=moved([r for r in window if part["from_ms"]<=r["ms"]<end],name,check,covered,end<=within)
        if outcome[0]=="PASS":
            break
    return outcome


def stopped_seats(result):
    """Seats whose lanes ended before all their input was sent."""
    return {row["peer"]:row["stopped"] for row in result.get("lanes",[]) if "stopped" in row}


def undelivered(result):
    """Seats with a step whose input did not all reach the game, and why."""
    return {row["peer"]:row.get("stopped") or row["cut"] for row in result.get("lanes",[])
            if "stopped" in row or "cut" in row}


def left(rows, spans, name, tolerance):
    """True once a pawn was farther than `tolerance` cm from its first place. A new pawn has its own."""
    first = {}
    for row in rows:
        if name in row:
            start = first.setdefault(pawn_at(spans,name,row["ms"]),row[name])
            if math.dist(start,row[name])>tolerance:
                return True
    return False


def judge(result, tracks, checks):
    rows = result.get("trace",[])
    if result["status"]!="completed" or not rows or result.get("truncated") or not result.get("cleanup"):
        return "INCONCLUSIVE"
    spans = result.get("tracks",{})
    cut = undelivered(result)
    driven = {row["peer"] for row in result.get("lanes",[]) if row.get("route") not in ("wait","until")}
    outcomes, notes = {}, {}
    for check in checks:
        verdict, note = "INCONCLUSIVE", None
        if "track" in check:
            name = tracks[check["track"]]
            verdict, note = displacement(rows,spans.get(name),name,check)
            # A lane cut short cannot show that the game ignored input it never got, and neither can a
            # player who was sent none.
            seat = name.split("/")[-1]
            if verdict=="FAIL" and cut and (seat in cut or seat not in driven):
                verdict, note = "INCONCLUSIVE", cut.get(seat,"lane_stopped")
        else:
            a,b = (tracks[k] for k in check["converge"])
            start = result["join_ms"]
            end = start+check["within_ms"]
            previous, since, widest, broken, shown, first = start, None, None, False, None, None
            for row in rows:
                t = row["ms"]
                if t<start or t>end:
                    continue
                # What happened in a wide gap is not known, so agreement starts again after it.
                if t-previous>check["max_gap_ms"]:
                    since=None
                    if not widest or t-previous>widest[0]:
                        widest=(t-previous,previous)
                previous=t
                pawn = pawn_at(spans,a,t)
                if a not in row or b not in row or pawn!=pawn_at(spans,b,t):
                    broken=True
                    break
                if first is None or pawn!=shown:
                    shown, since = pawn, None
                    first=next((r for r in rows if b in r and pawn_at(spans,b,r["ms"])==pawn), None)
                if (math.dist(row[a],row[b])<=check["tolerance_cm"] and
                        first and math.dist(first[b],row[b])>check["tolerance_cm"]):
                    if since is None:
                        since=t
                    if t-since>=check["hold_ms"]:
                        verdict="PASS"
                        break
                else:
                    since=None
            # A fail needs the whole window without a wide gap.
            if (verdict!="PASS" and not broken and not widest
                    and previous>=end-check["max_gap_ms"] and rows[-1]["ms"]>=end):
                verdict="FAIL"
            if widest:
                note = f"sample_gap {round(widest[0],1):g} ms at {round(widest[1])} ms"
            # A copy left behind was seen only if one of the two pawns went somewhere at all.
            if verdict=="FAIL" and not any(left(rows,spans,n,check["tolerance_cm"]) for n in (a,b)):
                verdict, note = "INCONCLUSIVE", cut.get(a.split("/")[-1],"lane_stopped") if cut else "nothing_moved"
        outcomes[check["id"]]=verdict
        if note:
            notes[check["id"]]=note
    result["checks"]=outcomes
    if notes:
        result["check_notes"]=notes
    if "FAIL" in outcomes.values():
        return "FAIL"
    return "PASS" if outcomes and set(outcomes.values())=={"PASS"} else "INCONCLUSIVE"


def judge_events(result, observers, checks):
    if (result["status"]!="completed" or not result.get("cleanup") or
            result.get("event_gap") or not checks):
        return "INCONCLUSIVE"
    inputs={row["peer"]:row.get("injected_ms") for row in result.get("lanes",[]) if not row.get("index",0)}
    matches, outcomes, delays, notes = {}, {}, {}, {}
    cut = undelivered(result)
    for c in checks:
        name=c["id"]
        if "before" in c:
            a,b=matches.get(c["before"]),matches.get(c["then"])
            outcomes[name]="INCONCLUSIVE" if not (a and b) or a["ms"]==b["ms"] else (
                "PASS" if a["ms"]<b["ms"] else "FAIL")
            continue
        key=c["event"]
        spec=observers[key]
        source=matches.get(c.get("after"))
        start=source["ms"] if source else inputs.get(c.get("after_input"))
        if start is None:
            outcomes[name]="INCONCLUSIVE"
            continue
        candidates=[]
        match=c.get("match",[])
        uncertain=bool(source and any(k not in source["fields"] for k in match))
        for row in result["events"]:
            f=row["fields"]
            if row["peer"]!=spec["peer"] or row["event"]!=spec["event"]:
                continue
            if not start<=row["ms"]<=start+c["within_ms"]:
                continue
            if any(k not in f for k in ("actor","target") if k in spec) or any(k not in f for k in match):
                uncertain=True
                continue
            if any(f[k]!=spec[k] for k in ("actor","target") if k in spec):
                continue
            if source and any(k not in source["fields"] or
                              type(f[k])!=type(source["fields"][k]) or f[k]!=source["fields"][k]
                              for k in match):
                continue
            candidates.append(row)
        if uncertain or any(k not in row["fields"] for row in candidates for k in c.get("where",{})):
            outcomes[name]="INCONCLUSIVE"
        elif len(candidates)!=c["count"] or any(
                (type(row["fields"][k])!=type(v) or row["fields"][k]!=v)
                for row in candidates for k,v in c.get("where",{}).items()):
            outcomes[name]="FAIL"
            # An event too few may only be the input which never arrived.
            if cut and len(candidates)<c["count"]:
                outcomes[name], notes[name] = "INCONCLUSIVE", "lane_stopped"
        else:
            outcomes[name]="PASS"
            if len(candidates)==1:
                matches[key]=candidates[0]
                delays[name]=round(candidates[0]["ms"]-start,3)
            # And no event at all may be what that input would have caused.
            if cut and not c["count"]:
                outcomes[name], notes[name] = "INCONCLUSIVE", "lane_stopped"
    result.update(checks=outcomes,intervals_ms=delays)
    if notes:
        result["check_notes"]=notes
    return "FAIL" if "FAIL" in outcomes.values() else (
        "PASS" if set(outcomes.values())=={"PASS"} else "INCONCLUSIVE")


ADVICE = ("A server call on an actor this client does not own is dropped: the server never ran it. "
          "Call it on an actor the player owns, such as their controller or pawn.")
HOLD_MS = 500


def same(a, b):
    """Two values read at one path, compared as the engine compares them."""
    if type(a) is bool or type(b) is bool:
        return type(a) is type(b) and a == b
    if type(a) is int and type(b) is int:    # Whole numbers are compared exactly.
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= max(1e-4, abs(b) * 1e-6)
    return a == b


def shown(point):
    return point["value"] if "value" in point else dict(unavailable=point.get("unavailable"))


def first_change(points):
    """When a machine first showed something else than at the start."""
    for point in points[1:]:
        start = points[0]
        if ("value" in point) != ("value" in start) or "value" in point and not same(point["value"], start["value"]):
            return point["ms"]
    return None


def binding_help(result):
    """Offer read-only repairs. Never infer a server identity from a client or retry a submission."""
    reasons = [result.get("status"), result.get("reason")]
    reasons.extend(v.get("unavailable") for v in result.get("missing", []))
    if "ambiguous_actor" in reasons:
        fix = "Multiple matches. Use the exact server object name in actor(NAME) and verify with compare."
    elif "not_found" in reasons:
        fix = ("Check nearby --peer '@c1' --class CLASS for local candidates. "
               "Use a unique server class or exact server name in compare 'actor(NAME):PROPERTY'.")
    elif "not_present" in reasons:
        fix = "Check authority and replica separately with compare. A missing copy is not a false property."
    elif any(r in ("invalid_path", "no_property", "not_exposed", "not_a_value") for r in reasons):
        fix = ("Check the exposed property with compare 'actor(NAME):PROPERTY'. "
               "For position use read '@s/pawn(@c1)' pos. #owner is not a state selector.")
    else:
        return result
    return {"fix": fix, **result}


def compare(call, paths, seconds=0.0):
    """One path on every machine, now or over a few seconds, and why a machine differs."""
    if not 0 <= seconds <= 10:
        raise ValueError("--seconds must be between 0 and 10")
    state = call("describe")
    if not state.get("multiplayer_pie"):
        raise ValueError("compare needs multiplayer Play")
    machines = ["@s"] + sorted(n["seat"] for n in state.get("peers", []) if n.get("transport") == "UNetConnection")
    groups = []
    for path in paths:
        if path.startswith("@"):
            machine, _, rest = path.partition("/")
            wanted = [machine]
        else:
            rest, wanted = path, machines
        group = next((g for g in groups if g[0] == rest), None)
        if not group:
            groups.append(group := [rest, []])
        group[1].extend(m for m in wanted if m not in group[1])
    requested = [machine + "/" + rest for rest, wanted in groups for machine in wanted]
    if len(requested) > 16:
        raise ValueError(f"compare reads up to 16 values and these are {len(requested)}: "
                         "name fewer paths, or give a machine such as @s/PATH")
    key = uuid.uuid4().hex
    result = call("submit", test="peer_compare", id=key, paths=requested, duration_ms=round(seconds * 1000))
    if result["status"] == "running":
        result = call("collect", id=key, block=True)
    if "state" not in result:
        return binding_help(result)
    rows = {row["path"]: row["points"] for row in result["state"]}
    explained = {row["path"]: row for row in result.get("explain", [])}
    shortened = {row["path"] for row in result["state"] if row.get("truncated")}
    report = []
    for rest, wanted in groups:
        seen = {m: rows.get(m + "/" + rest) for m in dict.fromkeys(["@s", *wanted])}
        seen = {m: points for m, points in seen.items() if points}
        ends = {m: points[-1] for m, points in seen.items()}
        first = ends[next(iter(ends))]
        entry = dict(path=rest, agree=all("value" in p and "value" in first and same(p["value"], first["value"])
                                          for p in ends.values()),
                     values={m: shown(p) for m, p in ends.items()})
        pawns = {m: p["pawn"] for m, p in ends.items() if "pawn" in p}
        if len(set(pawns.values())) > 1:    # Equal values on an old and a new pawn do not count.
            entry.update(agree=False, pawns=pawns)
        short = [m for m in seen if m + "/" + rest in shortened]
        if short:    # What the machine showed last was not kept.
            entry.update(agree=False, truncated=short)
        changed = {m: first_change(points) for m, points in seen.items()}
        if any(v is not None for v in changed.values()):
            entry["first_changed_ms"] = {m: v for m, v in changed.items() if v is not None}
        history = {m: [[p["ms"], shown(p)] for p in points] for m, points in seen.items() if len(points) > 2}
        if history:
            entry["history"] = history
        differences = []
        for machine in seen:
            why = explained.get(machine + "/" + rest)
            if why:
                differences.append(dict(peer=machine, **{k: v for k, v in why.items() if k != "path"}))
        if differences:
            entry["differences"] = differences
        missing = [p for p in ends.values() if "unavailable" in p]
        if missing and not differences:
            hint = binding_help(dict(missing=missing))
            if "fix" in hint:
                entry["fix"] = hint["fix"]
        report.append(entry)
    answer = dict(status="ok" if result["status"] == "completed" else result["status"], paths=report)
    if seconds:
        answer["seconds"] = seconds
    if result.get("dropped_calls"):
        answer.update(dropped_calls=result["dropped_calls"], dropped_calls_scope="recent_play_history",
                      dropped_calls_reason="no_owning_connection", advice=ADVICE)
    if result.get("dropped_calls_unavailable"):    # No list at all would read as no dropped call.
        answer["dropped_calls_unavailable"] = result["dropped_calls_unavailable"]
    return answer


def on_server(path):
    return path if path.startswith("@") else "@s/" + path


def server_series(result, path):
    """What the server showed at this path, whichever machine a check names and whichever check read it."""
    key = "@s/" + on_server(path).partition("/")[2]
    return [row["points"] for row in result.get("state", []) if row["path"] == key]


def state_paths(checks):
    """The paths the state checks of a case need, and how long they must be watched."""
    paths, tail = [], 0
    for check in checks:
        kinds = [k for k in ("cmp", "changes", "agree") if k in check]
        keys = set(check) - {"hold_ms", "pawn"}
        within, hold = check.get("within_ms"), check.get("hold_ms", HOLD_MS)
        path = check.get("path")
        if (len(kinds) != 1 or not isinstance(path, str) or not is_path(path)
                or type(within) is not int or type(hold) is not int or within <= 0 or hold < 0 or within + hold > 30000
                or check.get("pawn", "respawned") != "respawned" or "pawn" in check and "pawn(@" not in path
                or keys != {"id", "path", "within_ms", kinds[0]} | ({"value"} if kinds == ["cmp"] else set())):
            raise ValueError("invalid state check: expected id, path, within_ms and one of cmp with value, "
                             "changes or agree")
        if kinds == ["agree"]:
            peers = check["agree"]
            if (path.startswith("@") or not isinstance(peers, list) or len(set(peers)) < 2
                    or not all(isinstance(p, str) and re.fullmatch(r"@s|@c[1-9]\d*", p) for p in peers)):
                raise ValueError("agree names two or more machines, and its path names none")
            paths += [dict(id=check["id"], path=p + "/" + path) for p in peers]
        elif kinds == ["changes"]:
            if check["changes"] is not True:
                raise ValueError("changes must be true")
            paths.append(dict(id=check["id"], path=path))
        else:
            paths.append(dict(id=check["id"], path=path, cmp=check["cmp"], value=check["value"]))
        tail = max(tail, within + hold)
    if len(paths) > 16:
        raise ValueError("state checks read up to 16 paths")
    return paths, tail


def held(points, met, within, hold, ran):
    """True once something holds in time and stays so. None when the run ended before that was known."""
    unsure = False
    for i, point in enumerate(points):
        if point["ms"] > within or not met(point):
            continue
        end = point["ms"] + hold
        if all(met(q) for q in points[i + 1:] if q["ms"] <= end):
            if ran >= end:
                return True
            unsure = True
    return None if unsure or ran < within else False


def agreed(points, within, hold, ran):
    """Whether machines agree over the whole run. None when it ended before that was known.

    Every difference must be over within `within` ms, the first one counted from the start. It is over once
    they agree again for `hold` ms. A point where no machine has a value, as after a death, compares nothing.
    So do values which no machine had until after `within`: nobody was seen to differ."""
    if all(point["agree"] is None for point in points if point["ms"] <= within):
        return None
    differs, agrees, proven, unsure = 0, None, False, False
    for i, point in enumerate(points):
        until = points[i + 1]["ms"] if i + 1 < len(points) else ran
        if point["agree"]:
            agrees = point["ms"] if agrees is None else agrees
            if differs is not None and until - agrees >= hold:
                if agrees - differs > within:
                    return False
                differs, proven = None, True
        elif point["agree"] is None and proven:
            unsure = unsure or differs is not None and point["ms"] - differs >= hold
            differs = agrees = None
        else:
            agrees = None
            differs = point["ms"] if differs is None else differs
    if differs is None:
        return None if unsure else True
    return False if (ran if agrees is None else agrees) - differs > within else None


def alike(points):
    """Whether machines show the same value, and on a pawn's path the same pawn. None when none has a value."""
    if not any("value" in p for p in points):
        return None
    first = points[0]
    return all("value" in p and "value" in first and same(p["value"], first["value"])
               and p.get("pawn") == first.get("pawn") for p in points)


def together(series):
    """One timeline of what several machines showed: at each change, everyone's latest point."""
    for ms in sorted({p["ms"] for points in series for p in points}):
        yield dict(ms=ms, all=[next((p for p in reversed(points) if p["ms"] <= ms), {}) for points in series])


def absence(check):
    """A check that a thing is not there."""
    return ("cmp" in check and check["path"].endswith("#exists")
            and str(check["value"]).lower() == ("false" if check["cmp"] == "=" else "true"))


def from_start(points, hold):
    """True when a condition was already met at the first reading and stayed for `hold` ms."""
    return all(p.get("met") for p in points if p["ms"] <= points[0]["ms"] + hold)


def saw_change(check, series, hold):
    """Whether a state check that passed saw anything happen. What holds when nothing happens proves nothing
    about input that never arrived."""
    if check.get("pawn") == "respawned" or "changes" in check:
        return True
    if "agree" in check:
        return any(first_change(points) is not None for points in series)
    return not from_start(series[0], hold)


def differed(series, within, hold, ran):
    """True when two machines each showed a value and these differed for longer than `within` ms on end, or for
    `hold` ms up to the end of the run."""
    line = list(together(series))
    ends = [t["ms"] for t in line[1:]] + [ran]
    for one, other in itertools.combinations(range(len(series)), 2):
        since = None
        for t, until in zip(line, ends):
            pair = [t["all"][one], t["all"][other]]
            if all("value" in p for p in pair) and not alike(pair):
                since = t["ms"] if since is None else since
                if until - since > within:
                    return True
            else:
                since = None
        if since is not None and ran - since >= hold:
            return True
    return False


def saw_fault(check, series, within, hold, ran):
    """Whether a state check that failed saw the game do wrong, which no missing input explains."""
    if "agree" in check:
        return differed(series, within, hold, ran)
    # A thing that was not there and then appeared. Every other condition may only be waiting for the input.
    return absence(check) and series[0][0].get("met") is True


def ending(points, on_pawn):
    """Where a series stops answering for what a check asked about, as (index, why): the player left, or the
    pawn read first was replaced. None while it still answers. Points without a pawn end nothing."""
    first = None
    for i, point in enumerate(points):
        if point.get("unavailable") == "player_left":
            return i, "player_left"
        if on_pawn and "pawn" in point:
            first = first or point["pawn"]
            if point["pawn"] != first:
                return i, "pawn_gone"
    return None


def judge_state(result, checks):
    outcomes, notes = {}, {}
    cut = undelivered(result)
    # A value this machine was never meant to have is not a failure there.
    unmeant = {row["path"]: row["reason"] for row in result.get("explain", []) if row.get("expected")}
    ran = result.get("ran_ms", 0)
    for check in checks:
        verdict, note = "INCONCLUSIVE", None
        # Two checks may read one path, so each takes its own rows: only they say whether its condition held.
        rows = {row["path"]: row for row in result.get("state", []) if row.get("id") in (None, check["id"])}
        keys = ([p + "/" + check["path"] for p in check["agree"]] if "agree" in check
                else [on_server(check["path"])])
        series = [rows.get(k, {}).get("points", []) for k in keys]
        left_once = any(p.get("unavailable") == "player_left" for points in series for p in points)
        within, hold = check["within_ms"], check.get("hold_ms", HOLD_MS)
        if check.get("pawn") == "respawned":
            # The old pawn is the one the server had first. Each machine is judged from its first reading of
            # another one, and whatever it shows after that counts, including losing that pawn too.
            server = next((points for points in server_series(result, check["path"]) if points), series[0])
            old = server[0].get("pawn") if server else None

            def since(points):
                new = (i for i, p in enumerate(points) if p.get("pawn") and p["pawn"] != old)
                return points[next(new, len(points)):]
            if server and not since(server):
                note = "no_new_pawn"
            series = [since(points) for points in series]
        # Unless a check asks for the new pawn, only what was read before the old one went can answer it.
        # Agreement compares pawns itself and keeps the whole series.
        whole, lost, until = series, None, ran
        if "agree" not in check and check.get("pawn") != "respawned":
            end = ending(series[0], on_server(check["path"]).partition("/")[2].startswith("pawn("))
            if end:
                index, lost = end
                series, until = [series[0][:index]], series[0][index]["ms"]
        excused = next((unmeant[k] for k in keys if k in unmeant), None)
        if note or result.get("status") != "completed" or not result.get("cleanup"):
            pass
        elif "agree" in check and left_once:
            note = "player_left"    # What its machine showed while its player was away is not known.
        elif not all(any("value" in p for p in points) for points in series):
            note = excused or lost or "never_arrived"
        elif any(rows[k].get("truncated") for k in keys if k in rows):
            note = "truncated"
        else:
            if "agree" in check:
                line = list(together(series))
                answer = agreed([dict(ms=t["ms"], agree=alike(t["all"])) for t in line], within, hold, until)
                if answer is None and all(alike(t["all"]) is None for t in line if t["ms"] <= within):
                    note = "arrived_late"
                elif answer is None and alike(line[-1]["all"]) is False:
                    note = "still_differs"    # It began too late in the run to be judged.
            elif "changes" in check:
                start = next(p["value"] for p in series[0] if "value" in p)
                answer = held(series[0], lambda p: "value" in p and not same(p["value"], start), within, hold, until)
            elif absence(check) and series[0][0].get("value") is not True:
                # A thing that was never there has to stay away the whole time. One that was there at the
                # first reading has to go away, which is judged like any other condition.
                if not all(p.get("met") for p in series[0]):
                    answer = False if all("value" in p for p in series[0]) else None
                else:
                    answer = True if until >= within else None
                    # A name the server never had may be a typing mistake, which every machine lacks.
                    if answer and not any(p.get("value") is True
                                          for points in server_series(result, check["path"]) for p in points):
                        note = "never_seen"
                        if not on_server(check["path"]).startswith("@s/"):
                            answer = None
            else:
                answer = held(series[0], lambda p: p.get("met") is True, within, hold, until)
            if answer:
                verdict = "PASS"
                if cut and not saw_change(check, series, hold):
                    verdict, note = "INCONCLUSIVE", "lane_stopped"
                elif ("cmp" in check and not absence(check) and check.get("pawn") != "respawned"
                      and from_start(series[0], hold)):
                    note = "already_true"    # It holds whatever the input did.
            elif answer is False:
                # The last point says why nothing was read, such as a player who left.
                gone = [points[-1].get("unavailable") for points in whole if "value" not in points[-1]]
                verdict, note = ("INCONCLUSIVE", excused or (gone[0] if gone else None)) if excused or gone else ("FAIL", None)
                if verdict == "FAIL" and cut and not saw_fault(check, series, within, hold, until):
                    verdict, note = "INCONCLUSIVE", "lane_stopped"
            elif lost:
                note = note or lost    # It was not known yet when the series ended.
        outcomes[check["id"]] = verdict
        if note:
            notes[check["id"]] = note
    return outcomes, notes


def judge_waits(result):
    """A wait is part of the case: a value that arrived and never matched fails it, unless input was missing."""
    outcomes, notes = {}, {}
    lanes = result.get("lanes", [])
    for row in lanes:
        if row.get("route") != "until":
            continue
        name = f"until {row['peer']}[{row.get('index', 0)}]"
        if "met_ms" in row:
            outcomes[name] = "PASS"
            if row.get("already_true"):    # Met at its first look, whatever the input did.
                notes[name] = "already_true"
        else:
            outcomes[name] = "FAIL" if row.get("stopped") == "wait_unmet" else "INCONCLUSIVE"
            notes[name] = row.get("stopped", result.get("status"))
            # The wait never began, or another step's input did not all arrive. A wait that ran out, and
            # the rest of its own lane, are not such a step.
            if outcomes[name] == "FAIL" and (row.get("sent") is False or any(
                    other is not row and ("cut" in other or other.get("stopped") not in
                                          (None, "wait_unmet", "wait_never_arrived")) for other in lanes)):
                outcomes[name], notes[name] = "INCONCLUSIVE", "lane_stopped"
    return outcomes, notes


def validate_setup(doc, allow):
    if doc.get("setup") and not allow:
        raise ValueError("review setup and pass --allow-setup")
    if doc.get("setup"):
        setup=doc["setup"]
        if (not isinstance(setup,list) or not 1<=len(setup)<=5
                or any(not isinstance(row,dict) or set(row)!={"peer","outbound"} for row in setup)):
            raise ValueError("setup is a list of outbound profiles")
        if len({str(row["peer"]) for row in setup})!=len(setup):
            raise ValueError("setup takes one outbound profile for each sender")
        for row in setup:
            outbound=row["outbound"]
            if not isinstance(outbound,dict) or set(outbound)!={"NetPktLag","NetPktLoss","NetPktDup","NetPktOrder"}:
                raise ValueError("setup outbound requires NetPktLag, NetPktLoss, NetPktDup and NetPktOrder (use 0 or false for disabled fields)")


def unready(state, needed):
    """Each needed seat that cannot take part, with its reason."""
    rows={n["seat"]:n for n in state.get("peers",[]) if n.get("seat")}
    return {seat:rows.get(seat,{}).get("reason","absent" if seat not in rows else "not_ready")
            for seat in sorted(s for s in needed if s and s!="@s")
            if not rows.get(seat,{}).get("ready",seat in rows and state.get("ready"))}


def run(call, doc, allow=False, *, trial=None, preflight=False):
    offline = call is None
    validate_setup(doc,allow)
    if set(doc)-{"version","mode","timeout_ms","topology","require","setup","phases","observe","checks",
                 "allow_errors"}:
        raise ValueError("unsupported multiplayer case option")
    allow_errors=scenarios.allowed_errors(doc)
    if doc.get("mode") not in ("verify","explore"):
        raise ValueError("invalid mode")
    if len(doc.get("phases",[]))!=1:
        raise ValueError("one parallel phase supported")
    phase=doc["phases"][0]
    if phase.get("join","all")!="all":
        raise ValueError("join must be all")
    if set(phase)-{"id","ready_ms","parallel","max_late_ms","max_skew_ms","join"}:
        raise ValueError("unsupported phase option")
    ready_ms=phase.get("ready_ms",0)
    if type(ready_ms)!=int or not 0<=ready_ms<=5000:
        raise ValueError("invalid readiness timeout")
    # Only the players this case drives or watches must be ready. Others may be dead or still joining.
    needed={item.get("peer") for item in phase.get("parallel",[])}
    for item in doc.get("observe",[]):
        match=re.fullmatch(r"p1|pawn\((@c[1-9]\d*)\)",str(item.get("motion","")))
        if match:
            needed.add(match[1] or item.get("peer"))
    until=time.monotonic()+ready_ms/1000
    if offline:
        topology=doc.get("topology", {})
        count=topology.get("players",4)
        if type(count)!=int or not 1<=count<=4 or topology.get("server","dedicated") not in ("listen","dedicated"):
            raise ValueError("invalid topology")
        state=dict(multiplayer_pie=True, ready=True, server=topology.get("server","dedicated"),
                   peers=[dict(seat=f"@c{i}",transport="local" if i==1 and topology.get("server")=="listen"
                               else "UNetConnection") for i in range(1,count+1)])
    else:
        state=call("describe")
    while not offline and state.get("multiplayer_pie") and unready(state,needed) and time.monotonic()<until:
        time.sleep(.05)
        state=call("describe")
    def unavailable(reason, **extra):
        return finalize(dict(status=reason,**extra), [], verify=True, modified=state.get("modified"))
    def not_ready():
        if state.get("multiplayer_pie") and not unready(state,needed):
            return None
        waiting=unready(state,needed) if state.get("multiplayer_pie") else {}
        return unavailable("peers_not_ready",**(dict(seats=waiting) if waiting else {}),
                           fix="Check describe --peers --brief for available seats and readiness.",
                           **({"reason":state["reason"]} if state.get("reason") else {}))
    refused=not_ready()
    if refused:
        return refused
    seats={n["seat"]:n for n in state["peers"] if n["seat"]}
    if doc.get("topology",{}) and doc["topology"]!=dict(server=state["server"],players=len(seats)):
        return unavailable("wrong_topology")
    for req in doc.get("require",[]):
        if set(req)!={"peer","subject","owned","NetRole"}:
            raise ValueError("unsupported requirement")
        if (req.get("subject")!="p1" or req.get("owned") is not True or req["peer"] not in seats
                or (not offline and seats[req["peer"]]["NetRole"]!=req["NetRole"])):
            return unavailable("requirements_unmet")
    motion={}
    observers={}
    for item in doc.get("observe",[]):
        if item["id"] in motion or item["id"] in observers:
            raise ValueError("duplicate observer")
        if "event" in item:
            if (set(item)-{"peer","id","event","actor","target"} or
                    any(item[k] not in seats for k in ("actor","target") if k in item)):
                raise ValueError("unsupported observer")
            observers[item["id"]]=item
            continue
        if set(item)!={"id","peer","motion","point","NetRole"} or item.get("point")!="root":
            return unavailable("observer_unavailable")
        motion[item["id"]]=item
    # A player can be ready on the server before the others have received their pawn.
    tracks, waited = {}, False
    while True:
        copies={}
        for name,item in motion.items():
            if name in tracks:
                continue
            if offline:
                viewer=item["peer"]
                owner=item["motion"]
                if owner!="p1" and not re.fullmatch(r"pawn\(@c[1-4]\)",owner):
                    raise ValueError("invalid motion subject")
                owner=viewer if owner=="p1" else owner[5:-1]
                if owner not in seats or (viewer!="@s" and viewer not in seats):
                    raise ValueError("invalid motion peer")
                tracks[name]=viewer+"/"+owner
                continue
            row=read(call,item["peer"]+"/"+item["motion"])
            if row["status"]=="ok" and row["NetRole"]==item["NetRole"]:
                tracks[name]=row["peer"]+"/"+row["owner"]
            else:
                copies[name]=row["NetRole"] if row["status"]=="ok" else row.get("reason",row["status"])
        if not copies or time.monotonic()>=until:
            break
        waited=True
        time.sleep(.05)
    if copies:
        return unavailable("replica_unavailable",copies=copies)
    if waited:    # The first description can be stale by now.
        state=call("describe")
        refused=not_ready()
        if refused:
            return refused
        seats={n["seat"]:n for n in state["peers"] if n["seat"]}
    every=doc.get("checks",[])
    checks=[c for c in every if "path" not in c]
    asked=[c for c in every if "path" in c]
    if tracks and observers:
        raise ValueError("choose event or motion checks")
    if any(not isinstance(c.get("id"),str) or not c["id"] for c in every):
        raise ValueError("expected nonempty check ID")
    if len({c["id"] for c in every})!=len(every):
        raise ValueError("duplicate check")
    # A lane's wait is judged, so a case may check nothing else.
    waiting=any(str(s).startswith("until ") for phase in doc.get("phases",[])
                for lane in phase.get("parallel",[]) for s in lane.get("steps",[]))
    if doc["mode"]=="verify" and not every and not waiting:
        raise ValueError("verify requires checks")
    paths,tail=state_paths(asked)
    windows={}
    for check in checks:
        if observers:
            if set(check)=={"id","before","then"} and check["before"] in windows and check["then"] in windows:
                continue
            ref=check.get("after")
            if (set(check)-{"id","event","after","after_input","match","where","within_ms","count"}
                    or ("after" in check)==("after_input" in check)
                    or check.get("event") in windows
                    or ("match" in check and "after" not in check)
                    or ("after" in check and not ref)
                    or not isinstance(check.get("where",{}),dict)
                    or not all(type(v) in (int,float,bool,str) for v in check.get("where",{}).values())
                    or not isinstance(check.get("match",[]),list)
                    or not all(isinstance(k,str) for k in check.get("match",[]))
                    or type(check.get("count"))!=int or check.get("event") not in observers or check.get("count") not in (0,1)
                    or type(check.get("within_ms")) is not int or check["within_ms"]<=0
                    or (ref not in windows if ref else check.get("after_input") not in seats)):
                raise ValueError("invalid event dependency")
            duration=windows.get(ref,0)+check["within_ms"]
            windows[check["event"]]=duration
            tail=max(tail,duration)
            continue
        keys=[check["track"]] if "track" in check else check.get("converge",[])
        if not keys or any(k not in tracks for k in keys):
            raise ValueError("unsupported check or track")
        if "track" in check:
            if (set(check)-{"pawn"}!={"id","track","within_ms","displacement_cm_min"} or
                    check.get("pawn","respawned")!="respawned" or
                    type(check["within_ms"])!=int or not 0<check["within_ms"]<=30000 or
                    type(check["displacement_cm_min"]) not in (float,int) or
                    not 0<check["displacement_cm_min"]<math.inf):
                raise ValueError("invalid displacement check")
            tail=max(tail,check["within_ms"])
        if "converge" in check:
            if (set(check)!={"id","converge","after_join","within_ms","hold_ms","max_gap_ms","tolerance_cm"} or
                    len(keys)!=2 or check["after_join"]!=phase["id"] or
                    tracks[keys[0]]==tracks[keys[1]] or
                    tracks[keys[0]].split("/")[-1]!=tracks[keys[1]].split("/")[-1] or
                    not all(type(check[k]) in (float,int) and math.isfinite(check[k]) and check[k]>0
                            for k in ("within_ms","max_gap_ms","hold_ms","tolerance_cm"))):
                raise ValueError("invalid convergence check")
            tail=max(tail,check["within_ms"])
    lanes=[]
    for item in phase["parallel"]:
        if (set(item)-{"peer","offset_ms","steps","follow_new_pawn"} or not isinstance(item.get("steps"),list)
                or type(item.get("follow_new_pawn",False)) is not bool
                or not 1<=len(item["steps"])<=8 or item["peer"] not in seats
                or any(l["peer"]==item["peer"] for l in lanes)):
            raise ValueError("expected one lane with 1-8 steps per selected seat")
        for index,step in enumerate(item["steps"]):
            try:
                action=lane(seats[item["peer"]],step,item.get("offset_ms",0) if not index else 0,
                            offline=offline,timed=state.get("peer_timed_actions",False))
            except ValueError as error:
                raise ValueError(f"{item['peer']} step {index+1}: {error}") from error
            if item.get("follow_new_pawn"):
                action["follow"]=True
            lanes.append(dict(action,index=index))
    if (tail>(3000 if observers else 30000) or tail>max(doc.get("timeout_ms",0),3000)
            or not 1<=len(lanes)<=32 or len({l["peer"] for l in lanes})>4):
        raise ValueError("parallel requires 1-4 seats, up to 3000 ms of events or 30000 ms of motion "
                         "within the timeout")
    if any(c.get("after_input") and c["after_input"] not in {l["peer"] for l in lanes if not l["index"] and l.get("route") not in ("wait","until")} for c in checks):
        raise ValueError("input reference requires a driven seat")
    # On a listen server one seat is the server's own world, which cannot differ from itself.
    if state.get("server")=="listen":
        host={seat for seat,node in seats.items() if node.get("transport")=="local"}
        for check in every:
            machines=check.get("agree") or [tracks[k].split("/")[0] for k in check.get("converge",[])]
            if machines and len({"@s" if m in host else m for m in machines})<2:
                return unavailable("same_machine",check=check["id"])
    key=uuid.uuid4().hex
    # One profile goes as an object, the form an editor without the list reads.
    rows=doc.get("setup")
    options=dict(setup=rows[0] if len(rows)==1 else rows) if rows else {}
    if trial is not None:
        if not offline and not state.get("peer_trials"):
            raise ValueError("peer_trials unavailable on this host. Check describe --brief and update the Bridge before trials")
        if trial.compare_peers and not trial.state:
            raise ValueError("--compare-peers requires --state")
        machines=["@s"]+[n["seat"] for n in seats.values() if n.get("transport")=="UNetConnection"]
        for path in trial.state:
            if not is_path(path) or (trial.compare_peers and path.startswith("@")):
                raise ValueError("expected state path without machine when comparing peers")
            paths.extend([m+"/"+path for m in machines] if trial.compare_peers and not offline else [on_server(path)])
        paths=list(dict.fromkeys(paths))
        if len(paths)>16:
            raise ValueError("trial reads up to 16 paths after expansion")
        options["trial"]=True
        tail=round(trial.settle*1000)
        if tail>doc["timeout_ms"]:
            raise ValueError("settle exceeds timeout")
        views={"@s/"+seat for seat in seats}
        views.update(l["peer"]+"/"+l["peer"] for l in lanes if l["peer"] in machines)
        options["tracks"]=sorted(views)
    if offline or preflight:
        for field,limit in (("max_late_ms",1000),("max_skew_ms",1000)):
            if type(phase.get(field))!=int or not 0<=phase[field]<=limit:
                raise ValueError("invalid "+field)
        if type(doc.get("timeout_ms"))!=int or not 100<=doc["timeout_ms"]<=30000:
            raise ValueError("invalid timeout_ms")
        for l in lanes:
            if type(l["offset_ms"])!=int or not 0<=l["offset_ms"]<=doc["timeout_ms"]:
                raise ValueError("invalid offset")
        names=[p if isinstance(p,str) else on_server(p["path"]) for p in paths]
        unresolved=set()
        for step in lanes:
            if step.get("route")=="until":
                path=step["state"]["path"]
                names.append(path if path.startswith("@") else step["peer"]+"/"+path)
                unresolved.add("future condition")
            if step.get("route") in ("key","stroke"):
                unresolved.add("raw input route and key")
        if observers:
            unresolved.add("event registration and emission")
        if rows:
            unresolved.add("network setup")
        names=list(dict.fromkeys(names))
        for path in names:
            if not re.fullmatch(r"(@s|@c[1-4])/(?:(?:pawn|ps)\(@c[1-4]\)|gs|gm|actor\([^)]+\))"
                                r"(?:/[\w.-]+)?(?:#exists|(?:#attr|#tag)?:\w+(?:\[\d+\]|\.\w+)*)",path):
                raise ValueError("invalid peer path "+path)
        if not offline:
            if not state.get("drive"):
                raise ValueError("drive permission required")
            if rows and not state.get("setup"):
                raise ValueError("setup permission required")
            if names:
                answer=call("read",query="peer_state",paths=names)
                if answer.get("status")!="ok":
                    return binding_help(answer)
                missing=[v for v in answer["values"] if "value" not in v]
                if missing or len(answer["values"])!=len(names):
                    return binding_help(dict(status="baseline_unavailable",missing=missing))
        return dict(status="ok",input_sent=False,bindings="unresolved" if offline else "partial" if unresolved else "checked",
                    unresolved=sorted(unresolved),
                    runtime="unverified",steps=len(lanes))
    if paths:
        options["paths"]=paths
    if observers:
        options["events"]=[dict(peer=p,event=e) for p,e in sorted({
            (o["peer"],o["event"]) for o in observers.values()})]
    if tracks:
        options["tracks"]=sorted(set(tracks.values()))    # Record only what the checks use.
    if allow_errors:
        options["allow_errors"]=allow_errors
    result=call("submit",test="parallel",id=key,target=state["target"],lanes=lanes,
                timeout_ms=doc["timeout_ms"],observe_ms=tail,max_skew_ms=phase["max_skew_ms"],
                max_late_ms=phase["max_late_ms"],**options)
    if result["status"]=="running":
        result=call("collect",id=key,block=True)
    result=complete(call,result)
    if trial is not None:
        result=binding_help(result)
    if stopped_seats(result):
        result["stopped"]=stopped_seats(result)
    fixture = state.get("fixtures", {}).get("active")
    if fixture:
        result["fixture"] = fixture
    if options.get("setup"):
        result["setup"] = options["setup"]
    if not observers and "trace" in result:
        result["disagreement"]=motion_metrics(result["trace"],result.get("tracks"))
    verify = doc["mode"]=="verify"
    gap = None
    if verify:
        if result.get("cleanup") is not True or result.get("input_released") is not True:
            gap = "cleanup_unconfirmed"
        elif observers and (result.get("event_gap") is not False or "events" not in result):
            gap = "event_gap"
        elif not observers and (result.get("truncated") or result.get("trace_paged")):
            gap = "trace_truncated"
        elif options.get("setup") and ("baseline" not in result or result.get("restored") != result["baseline"]):
            gap = "restore_unconfirmed"
        elif observers:
            if checks:
                judge_events(result,observers,checks)
        elif checks:
            judge(result,tracks,checks)
        outcomes,notes=judge_waits(result)
        if asked:
            found,why=judge_state(result,asked)
            outcomes.update(found)
            notes.update(why)
        if outcomes:
            result.setdefault("checks",{}).update(outcomes)
        if notes:
            result.setdefault("check_notes",{}).update(notes)
    dropped=(result.get("diagnostics") or {}).get("dropped_calls")
    if dropped:
        result.update(dropped_calls=dropped, dropped_calls_scope="run",
                      dropped_calls_reason="no_owning_connection", advice=ADVICE)
    return finalize(result, list(result.get("checks", {}).items()), verify=verify,
                    modified=fixture or state.get("modified"), gap=gap)
