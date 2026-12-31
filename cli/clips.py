# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Read a local, explicitly shared PawnWire clip without connecting to Unreal."""
import argparse
from datetime import datetime, timezone
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import re
import zlib


def quoted(text):
    """Text as one PowerShell argument. PowerShell also ends a quoted text at each of the four curly single quotes."""
    return "'" + re.sub("['\u2018\u2019\u201a\u201b]", r"\g<0>\g<0>", str(text)) + "'"


def own_command():
    """This copy of the CLI, as typed in PowerShell in the project's folder or in the checkout's, as Unreal's Copy
    command writes it. PowerShell starts neither form without its "./"."""
    root = Path(__file__).resolve().parents[1]
    # An install records itself in install.json. The reader has no .uplugin, and a copy made by hand has no record.
    if not any((root.parent / name).is_file() for name in ("install.json", "PawnWire.uplugin")):
        return "./pw.cmd"
    cli = root / "pw"
    return command_for(cli, next((p for p in root.parents if next(p.glob("*.uproject"), None)), None))


def command_for(cli, project):
    text = "./" + cli.relative_to(project).as_posix() if project else cli.as_posix()
    if project and all(c.isalnum() or c in "./_-" for c in text):
        return text
    # In a full path, or one that holds [ ], PowerShell takes the file `pw` for Git Bash, unless the name is complete.
    return "& " + quoted(text + ".cmd")


def compact(data):
    return json.dumps(data, separators=(",", ":"), allow_nan=False)


def text_value(value):
    if isinstance(value, float):
        return f"{value:.4f}".rstrip("0").rstrip(".")
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, list):
        return "(" + ",".join(map(text_value, value)) + ")"
    if isinstance(value, dict):
        return "{" + fields(value) + "}"
    if isinstance(value, str) and re.fullmatch(r"[\w./:+-]+", value, re.ASCII):
        return value
    return compact(value)


def fields(data):
    return " ".join(f"{k if re.fullmatch('[a-zA-Z0-9_]+', k) else compact(k)}={text_value(v)}"
                    for k, v in data.items() if k != "rows")


def render(data, as_json):
    if as_json:
        return compact(data)
    if "pid" in data:
        data = dict(data)
        if "target" in data and "actions" not in data and "world" in data:
            # Exact identifiers remain available in JSON and on discovery.
            for k in ("sim_s", "ms", "source", "seq"):
                data.pop(k, None)
            if data.get("quality") == "sample":
                data.pop("quality")
    return "\n".join([fields(data), *(fields(row) for row in data.get("rows", []))])


def fits(result, limit=2048):
    return all(len(render(result, mode).encode()) + 2 <= limit for mode in (True, False))


def seconds(value):
    n = float(value[:-2]) / 1000 if value.endswith("ms") else float(value.removesuffix("s"))
    if not math.isfinite(n) or n < 0:
        raise argparse.ArgumentTypeError("invalid time")
    return n


def parser(sub):
    commands = sub.add_parser("clip", help="read explicitly shared clips offline").add_subparsers(
        dest="operation", required=True)
    commands.add_parser("list").add_argument("--cursor")
    draft = commands.add_parser("draft", help="propose a private, non-executable test from a shared clip")
    draft.add_argument("id")
    draft.add_argument("--from", dest="start", type=seconds, default=0.)
    draft.add_argument("--to", type=seconds)
    draft.add_argument("--output", type=Path, required=True, metavar="NAME.pwdraft.json")
    show = commands.add_parser("show")
    show.add_argument("id")
    show.add_argument("--build", action="store_true")
    show.add_argument("--multiplayer", action="store_true",
                      help="show recorded peer roles and a shared-track follow-up command")
    coverage = commands.add_parser("coverage")
    coverage.add_argument("id")
    coverage.add_argument("--sources", action="store_true", help="scan shared exploratory snapshots by seat and source")
    coverage.add_argument("--cursor")
    impact = commands.add_parser("impact", help="measure four selected events in simulation time")
    impact.add_argument("id")
    for name in ("input", "montage", "contact", "activation"):
        impact.add_argument(name, help="event ID eN")
    impact.add_argument("--max-ms", type=float, default=80)
    travel = commands.add_parser("motion", help="compact movement segments for selected actors and children")
    read_options(travel, motion=True)
    travel.add_argument("--component")
    travel.add_argument("--min-speed", type=float, default=0, help="minimum measured peak in cm/s")
    paged = [travel]
    for name in ("read", "inspect", "object", "summarize"):
        cmd = commands.add_parser(name)
        paged.append(cmd)
        read_options(cmd)
        if name=="summarize":
            cmd.add_argument("--peers",help="comma-separated PIE views")
        if name == "inspect":
            cmd.add_argument("--event", required=True)
        if name == "object":
            cmd.add_argument("name")
    # A cursor belongs to what these commands' own options ask for. `pw` puts timings and session fields into
    # the same args, which differ between two calls.
    for cmd in paged:
        cmd.set_defaults(cursor_options=("operation", *(a.dest for a in cmd._actions
                                                        if a.dest not in ("help", "cursor"))))


def read_options(read, motion=False):
    read.add_argument("id")
    if motion:
        read.set_defaults(tracks="actors", severity=None)
    else:
        read.add_argument("--tracks")
        read.add_argument("--severity", choices=["warning", "error", "blueprint", "ensure"])
    read.add_argument("--object")
    read.add_argument("--fields")
    read.add_argument("--cursor")
    read.add_argument("--limit", type=int, choices=range(1,16), default=15)
    window = read.add_mutually_exclusive_group()
    window.add_argument("--from", dest="start", type=seconds)
    window.add_argument("--around")
    window.add_argument("--at")
    read.add_argument("--to", type=seconds)
    read.add_argument("--before", type=seconds, default=.25)
    read.add_argument("--after", type=seconds, default=.55)


SCHEMA = 2      # Newest format. Stable Character and peer clips can still use 1.
TRACKS = set("diagnostics objects anim fx markers contacts input actions motion keys state actors "
             "aim environment gas visuals adapters peers peer_input".split())


def linked(path):
    return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0) & 0x400)


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate clip field")
    return obj


def load(path, crc=None):
    if linked(path) or path.stat().st_size > 8 * 1024**2:
        raise ValueError("invalid clip file")
    raw = path.read_bytes()
    if crc is not None and f"{zlib.crc32(raw):08x}" != crc:
        raise ValueError("damaged clip block")
    try:
        data = json.loads(raw, object_pairs_hook=unique_fields)
    except RecursionError:
        raise ValueError("excessive clip nesting") from None
    if not isinstance(data, dict):
        raise ValueError("invalid clip object")
    return data


def names(csv):
    return {x.strip().lower() for x in (csv or "").split(",") if x.strip()}


class UnknownFormat(ValueError):
    pass


class Clip:
    def __init__(self, root, key):
        if not re.fullmatch("[0-9a-f]{16}", key):
            raise ValueError("invalid clip ID")
        self.base = root / key
        if self.base.resolve().parent != root.resolve() or (self.base.exists() and (linked(root) or linked(self.base))):
            raise ValueError("invalid clip directory")
        try:
            self.share = load(self.base / "shared.json")
        except FileNotFoundError:
            raise ValueError("clip unavailable or private") from None
        policy = self.share.get("exclude")
        if (not isinstance(policy, str) or len(policy) > 256 or names(policy) - TRACKS
                or not isinstance(self.share.get("note"), str)
                or not isinstance(self.share.get("revision", "legacy"), str)):
            raise ValueError("invalid clip grant")
        self.excluded = names(policy)
        self.share.setdefault("revision", "legacy")
        self.info = load(self.base / "manifest.json")
        found = self.info.get("schema")
        if type(found) is not int or found not in (1, SCHEMA):
            raise UnknownFormat(f"clip_format: this clip has format {json.dumps(found)[:20]}, but this CLI reads formats 1 and {SCHEMA}. "
                                "Use the CLI of the PawnWire version that saved the clip, or a newer one.")
        if self.info.get("id") != key:
            raise ValueError("clip ID mismatch: the clip's folder and its manifest.json name different clips")
        blocks = self.info["blocks"]
        if not isinstance(blocks, list) or len(blocks) > 12000:
            raise ValueError("invalid clip index")
        files = set()
        for b in blocks:
            if (not isinstance(b, dict) or not isinstance(b.get("track"), str)
                    or b["track"].lower() not in TRACKS
                    or not isinstance(b.get("file"), str) or b["file"] in files
                    or not re.fullmatch(r"[0-9]{5}\.json", b["file"])
                    or not isinstance(b.get("crc"), str)
                    or not re.fullmatch(r"[0-9a-f]{8}", b["crc"])
                    or not all(isinstance(b.get(k), (float, int)) and math.isfinite(b[k])
                               for k in ("from", "to"))
                    or b["to"] < b["from"]):
                raise ValueError("invalid clip block index")
            files.add(b["file"])
        if (not isinstance(self.info.get("counts"), dict) or
                not isinstance(self.info.get("gaps", {}), dict) or
                any(type(n) is not int or n < 0 for n in
                    [self.info.get("drops"), *self.info.get("gaps", {}).values()])):
            raise ValueError("invalid clip counts")
        if self.excluded:
            # A total over the original clip can disclose losses on private tracks.
            # Legacy clips without attribution cannot prove zero visible losses.
            gaps = self.info.get("gaps")
            self.info["drops"] = (sum(v for k, v in gaps.items() if k.lower() not in self.excluded)
                                  if isinstance(gaps, dict) and sum(gaps.values()) == self.info["drops"]
                                  else None)
        stamp = self.info.get("saved_utc")
        if stamp:
            self.saved = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        else:
            self.saved = datetime.fromtimestamp((self.base / "manifest.json").stat().st_mtime, timezone.utc)
        self.saved_local = self.saved.astimezone().isoformat(timespec="seconds")
        self.blocks = [b for b in self.info["blocks"] if b["track"].lower() not in self.excluded]
        self.decoded = 0

    def legacy_input(self):
        # Early 0.4 manifests spent all their highlights on axes. Recover just
        # keyboard milestones for short shared clips, without decoding motion.
        if ("keys" in self.excluded or "mouse_axes" in self.info or
                not self.info["counts"].get("keys") or self.info["duration"]>60):
            return
        axes = up = down = 0
        points = []
        for b in self.blocks:
            if b["track"] != "keys":
                continue
            for row in self.payload(b)["rows"]:
                key = row.get("key")
                if row["event"]=="axis" and key in ("MouseX","MouseY"):
                    axes += 1
                if row["event"]!="down":
                    continue
                if key=="MouseScrollUp":
                    up += 1
                elif key=="MouseScrollDown":
                    down += 1
                elif key not in ("W","A","S","D") and len(points)<128:
                    points.append(dict(track="keys",event="down",key=key,id=f"e{row['seq']}",s=round(row["t"],3)))
        self.info.update(mouse_axes=axes,wheel_up=up,wheel_down=down)
        self.info["highlights"] = sorted(points+[r for r in self.info.get("highlights",[]) if r["track"]!="keys"], key=lambda r:r["s"])

    def show(self, build=False, multiplayer=False):
        m = self.info
        result = dict(id=m["id"], saved=self.saved_local, map=m["map"], duration=round(m["duration"], 3),
                      save=round(m["save"], 3), drops=m["drops"], mode=m["mode"])
        if self.excluded:
            result["drop_scope"] = "visible_tracks"
        if "tail_actual" in m:
            result.update(tail_requested=m["tail_requested"], tail_actual=m["tail_actual"])
        if "network" in m:
            result["multiplayer"] = True
        elif multiplayer:
            raise ValueError("clip has no multiplayer metadata")
        if "capture_detail" in m:
            result["capture_detail"] = m["capture_detail"]
        if "network" in m and "peers" not in self.excluded:
            result["network"] = {p:{k:v for k,v in settings.items()
                if k.startswith("NetPkt") or k in ("seat","transport","status","WorldId","PIEInstance") or v}
                for p,settings in m["network"].items()}
        if build:
            result.update({k: m[k] for k in ("project", "world", "engine", "build", "revision",
                                             "plugin", "sample_p95_us", "sample_peak_us")})
            result.update({k: m[k] for k in ("presentation","live_coding","source_dirty") if k in m})
        else:
            result["tracks"] = {k: v for k, v in m["counts"].items() if k.lower() not in self.excluded}
            if not self.excluded:
                result["events"] = m["events"]
            else:
                result["filtered"] = True
            if m.get("gaps"):
                result["gaps"] = {k:v for k,v in m["gaps"].items() if k.lower() not in self.excluded}
            if self.share["note"]:
                result["note"] = self.share["note"]
            if "mouse_axes" in m and "keys" not in self.excluded:
                result["mouse"] = dict(axes=m["mouse_axes"], up=m["wheel_up"], down=m["wheel_down"])
            if "highlights" in m:
                visible = [r for r in m["highlights"] if r["track"].lower() not in self.excluded]
                milestones = [r for r in visible if r["event"].lower() not in ("axis","value","sample","state","up")]
                # Preserve diagnostic evidence and varied controls before repeated presses.
                seen = set()
                ranked = []
                for row in milestones:
                    kind = (row["track"], row.get("key",row["event"]))
                    priority = 0 if row["track"] in ("diagnostics","markers") else 1
                    if kind in seen:
                        priority += 4
                    if row.get("key") in ("LeftShift","LeftControl","RightShift","RightControl","SpaceBar"):
                        priority += 2
                    if row["event"].endswith("_candidate"):
                        continue
                    seen.add(kind)
                    ranked.append((priority,row))
                result["rows"] = [row for _,row in sorted(ranked,key=lambda pair:pair[0])[:8]]
        if multiplayer:
            network = result.get("network", {})
            server = network.get("@s", {})
            if "transport" in server:
                result["server"] = {"server": "dedicated", "local": "listen"}.get(server["transport"], "unknown")
            # Keep the world-to-seat mapping even when detailed network settings are large.
            if network and not build:
                result["network"] = {alias: {k: v for k, v in settings.items()
                                             if k in ("seat", "WorldId", "PIEInstance") or
                                             (k.startswith("NetPkt") and v)}
                                     for alias, settings in network.items()}
            tracks = [name for name in ("keys", "peer_input", "adapters", "peers")
                      if name not in self.excluded and m["counts"].get(name)]
            if tracks:
                result["next_command"] = f"{own_command()} clip read {m['id']} --tracks {','.join(tracks)}"
            else:
                result["next_command"] = f"{own_command()} clip coverage {m['id']}"
            if "peers" in tracks:
                result["peer_fields"] = "source=view action=pawn_owner"
        while not fits(result, 2048 if "network" in result or multiplayer else 1024):
            result["shortened"] = True
            if result.get("rows"):
                result["rows"].pop()
            elif "network" in result:
                del result["network"]
                result["network_omitted"]=True
            elif "events" in result:
                del result["events"]
            else:
                key = max((k for k, v in result.items() if isinstance(v, str)), key=lambda k: len(result[k]))
                if len(result[key]) < 8:
                    raise ValueError("oversize overview")
                result[key] = result[key][:len(result[key])//2] + "..."
        if "rows" in result:
            result["rows"].sort(key=lambda row:row["s"])
        return result

    def payload(self, block):
        if not re.fullmatch(r"[0-9]{5}\.json", block["file"]):
            raise ValueError("invalid block name")
        self.decoded += 1
        payload = load(self.base / block["file"], block["crc"])
        rows = payload.get("rows")
        if (not isinstance(rows, list) or len(rows) != block["n"]
                or any(not isinstance(row, dict) for row in rows)):
            raise ValueError("invalid clip rows")
        return payload

    def event(self, anchor):
        if not re.fullmatch(r"e\d+", anchor):
            raise ValueError("expected save or e<sequence>")
        seq = int(anchor[1:])
        for block in self.blocks:
            if block["n"] and block["first"] <= seq <= block["last"]:
                for row in self.payload(block)["rows"]:
                    if row["seq"] == seq:
                        return dict(row, track=block["track"].lower())
        raise ValueError("event unavailable")

    def anchor(self, anchor):
        if anchor == "save":
            return self.info["save"], None
        row = self.event(anchor)
        return row["t"], row["seq"]

    def impact(self, args):
        if not 0 <= args.max_ms <= 30000:
            raise ValueError("invalid timing limit")
        events = [self.event(key) for key in (args.input, args.montage, args.contact, args.activation)]
        press, montage, hit, fx = events
        if not ((press["track"] in ("input", "keys") and press["event"].lower() == "down")
                or (press["track"] == "actions" and any(press.get("value", [])))):
            raise ValueError("expected press or nonzero action")
        for event, track, kind, source in ((montage, "anim", "montage_start", "callback"),
                                          (hit, "contacts", "block", "actor_hit"),
                                          (fx, "fx", "activated", "callback")):
            if (event["track"], event["event"].lower(), event.get("source")) != (track, kind, source):
                raise ValueError("expected " + kind + " callback")
        if any(not math.isfinite(e.get("sim", math.nan)) for e in events):
            raise ValueError("missing simulation time")
        ordered = all(a["seq"] < b["seq"] and a["sim"] <= b["sim"] for a, b in zip(events, events[1:]))
        ms = (fx["sim"] - hit["sim"]) * 1000
        result = dict(id=args.id, ordered=ordered, elapsed_ms=round(ms, 4), max_ms=args.max_ms,
                      timing="unknown", same_attack="unverified", drops=self.info.get("drops"), rows=[])
        if self.excluded:
            result["drop_scope"] = "visible_tracks"
        if result["drops"] == 0 and hit.get("count", 1) == 1:
            result["timing"] = "within" if ordered and 0 <= ms <= args.max_ms + 1e-7 else "outside"
        for e in events:
            data = e.get("data", {})
            item = dict(event=e["event"], id="e" + str(e["seq"]), sim=e["sim"])
            for key in ("owner", "object", "lifetime", "system", "sequences"):
                if key in data:
                    item[key] = data[key]
            result["rows"].append(item)
        if not fits(result):
            result["rows"] = [{k: r[k] for k in ("event", "id", "sim")} for r in result["rows"]]
            result["shortened"] = True
        if not fits(result):
            raise ValueError("oversized impact evidence")
        return result

    def rows(self, a, resume=0, *, inspect_block=None):
        travel = getattr(a, "operation", None) == "motion"
        tracks = names(a.tracks)
        if a.severity:
            tracks = {"diagnostics"}
        if a.object and not tracks:
            tracks = {"objects"}
        if tracks & self.excluded:
            raise ValueError("track unavailable")
        start = a.start or 0
        end = a.to if a.to is not None else self.info["duration"]
        anchor = seq = None
        if a.at or a.around:
            anchor, seq = self.anchor(a.at or a.around)
            start = anchor if a.at else anchor - a.before
            end = anchor + (0.1 if a.at else a.after)
        if end < start:
            raise ValueError("invalid interval")
        selected = names(a.fields)
        groups = itertools.groupby(self.blocks, key=lambda b: (b["from"], b["to"]))
        for group, (_, blocks) in enumerate(groups):
            if group < resume:
                continue
            batch = []
            for block in blocks:
                track = block["track"].lower()
                first = block.get("travel_from", block["from"]) if travel else block["from"]
                if (tracks and track not in tracks) or first > end or block["to"] < start:
                    continue
                if a.object and "objects" in block and a.object not in block["objects"]:
                    continue
                payload = self.payload(block)
                if inspect_block:
                    inspect_block(block, payload)
                identity = {}
                if self.info["schema"] == 2 and track in ("motion", "actions", "keys", "input"):
                    if "possession" in payload:
                        identity = dict(possession=payload["possession"], body_kind=payload.get("body_kind"))
                        if (type(identity["possession"]) is not int or identity["possession"] < 1 or
                                identity["body_kind"] not in ("character", "pawn", "none")):
                            raise ValueError("invalid clip possession")
                    elif track in ("motion", "actions"):
                        raise ValueError("missing clip possession")
                axes = payload.get("axes") if track == "keys" and self.info["schema"] == 2 else None
                if (payload.get("held") or axes) and not a.at and start <= block["from"] <= end:
                    baseline = dict(t=block["from"], seq=-1, event="baseline", held=payload.get("held", {}), track=track, **identity)
                    if axes:
                        baseline["axes"] = axes
                    batch.append(baseline)
                for row in payload["rows"]:
                    t, data = row["t"], row.get("data", {})
                    if travel and (row["event"].lower() != "travel" or
                                   (a.component and data.get("component") != a.component) or
                                   data.get("peak_cm_s", 0) < a.min_speed):
                        continue
                    first_t = row.get("from", t) if travel else t
                    if row.get("last", t) < start or first_t > end:
                        continue
                    if a.severity and row["event"].lower() != a.severity:
                        continue
                    if a.object and data.get("object") != a.object:
                        continue
                    if a.at == "save" and (not self.info.get("marker_seq") or self.info["marker_seq"] not in (row["seq"], data.get("related"))):
                        continue
                    if a.at and seq and seq not in (row["seq"], data.get("related")):
                        continue
                    item = dict(row, track=track, **identity)
                    if selected:
                        item = {k: v for k, v in item.items()
                                if k in ("t", "seq", "event", "source", "tick", "track", "possession", "body_kind") or k.lower() in selected}
                        item["data"] = {k: v for k, v in data.items() if k.lower() in selected}
                        missing = selected - {k.lower() for k in [*row, *data, *identity]}
                        if missing:
                            item["missing"] = sorted(missing)
                    if anchor is not None:
                        item["offset_s"] = t - anchor
                    if first_t < start or row.get("last", t) > end:
                        item["partial_group"] = True
                    batch.append(item)
            for row in sorted(batch, key=lambda r: (r["t"], r["seq"])):
                yield group, row

    def source_coverage(self, args):
        if "adapters" in self.excluded:
            raise ValueError("track unavailable")
        query = argparse.Namespace(tracks="adapters", severity=None, object=None, fields=None,
                                   start=None, to=None, at=None, around=None)
        sources = {}
        previous = {}
        for _, row in self.rows(query):
            if row["event"].lower() != "snapshot":
                continue
            data = row["data"]
            key = (data["name"], data["peer"], data["world"])
            if key not in sources and len(sources) >= 512:
                raise ValueError("too many snapshot sources")
            item = sources.setdefault(key, dict(name=key[0], peer=key[1], world=key[2],
                                                snapshots=0, unavailable=0, truncated=0))
            item["snapshots"] += 1
            item["unavailable"] += data["status"] != "ok"
            item["truncated"] += bool(data.get("truncated"))
            item["last_status"] = data["status"]
            if "through_tick" not in data:
                previous.pop(key, None)
                continue
            first, last = row["tick"], data["through_tick"]
            if last < first:
                raise ValueError("invalid snapshot range")
            item.setdefault("observed_ticks", 0)
            item.setdefault("ranges", 0)
            if data["status"] != "ok" or data.get("truncated"):
                previous.pop(key, None)
                continue
            if previous.get(key) != (data["generation"], first):
                item["ranges"] += 1
            item.setdefault("first_tick", first)
            item["last_tick"] = last
            item["observed_ticks"] += last - first + 1
            previous[key] = (data["generation"], last + 1)
            if data.get("clipped"):
                item["clipped"] = True
                previous.pop(key, None)
        result = dict(id=args.id, rows=[], adapter_drops=self.info.get("gaps", {}).get("adapters", 0))
        tag = hashlib.sha256(compact([args.id, self.share["revision"], sorted(self.excluded), "sources"]).encode()).hexdigest()[:12]
        if args.cursor and not re.fullmatch(tag + r"-[0-9]{1,3}", args.cursor):
            raise ValueError("expired or mismatched cursor")
        start = int(args.cursor.split("-")[1]) if args.cursor else 0
        for index, item in enumerate(sources.values()):
            if index < start:
                continue
            result["next"] = f"{tag}-{index}"
            if not fits(dict(result, rows=[*result["rows"], item])):
                if not result["rows"]:
                    raise ValueError("oversize source")
                return result
            result["rows"].append(item)
        result.pop("next", None)
        return result

    def no_motion(self):
        """Why a single-player clip has no movement. Both answers say only what the clip itself shows."""
        times = [row["sim"] for b in self.blocks if b["track"] == "markers"
                 for row in self.payload(b)["rows"] if "sim" in row]
        # Paused throughout, or shorter than one tick. Then nobody's movement could be sampled.
        if len(times) > 1 and len(set(times)) == 1:
            return "game_time_stood_still"
        return "no_pawn_sampled" if self.info["schema"] == 2 else "no_walking_character_sampled"

    def coverage(self):
        m = self.info
        current = "viewport_keys" in m
        descriptions = {
            "keys": "viewport_buttons_axes", "input": "mapped_edges", "actions": "enhanced_values",
            "motion": "character_camera", "contacts": "player_hits", "objects": "snapshots",
            "state": "selected_properties", "actors": "related_subset", "aim": "edge_candidates",
            "environment": "floor_volume", "gas": "sampled_specs_tags",
            "anim": "montages", "fx": "tracked_components" if current else "player_only",
            "diagnostics": "filtered_logs", "markers": "recorder"}
        if m["schema"] == 2:
            descriptions["motion"] = "possessed_pawn_camera"
        if "network" in m:
            descriptions.update(peers="replicated_pawn_roots",peer_input="local_action_changes",
                                keys="per_player_buttons_axes")
        if "adapters" in self.excluded or "adapters" in m["counts"] or "adapters" in m.get("gaps", {}):
            descriptions["adapters"] = "project_capabilities"
        if m.get("presentation") == "nearby_world_and_tracked":
            descriptions.update(visuals="component_hints",fx="nearby_and_tracked")
        result = dict(id=m["id"], mode=m["mode"], drops=m["drops"], rows=[])
        if self.excluded:
            result["drop_scope"] = "visible_tracks"
        full = m.get("capture_detail", m["mode"]) == "Full"
        for track, scope in descriptions.items():
            row = {"track": track}
            if track == "adapters":
                row["source"] = "adapter"
            if track in self.excluded:
                row["status"] = "excluded"
            elif not current and track in ("keys","state","actors","aim","environment","gas"):
                row["status"] = "unsupported"
            elif (track == "visuals" and not full) or (track == "keys" and not m.get("viewport_keys")) or (
                    not current and track in ("anim", "fx") and not full):
                row["status"] = "disabled"
            else:
                count = m["counts"].get(track, 0)
                if track == "motion" and m["schema"] == 2:
                    count = m.get("motion_samples")
                    if type(count) is not int or not 0 <= count <= m["counts"].get(track, 0):
                        raise ValueError("invalid motion sample count")
                lost = m.get("gaps", {}).get(track, 0)
                row.update(status="loss" if lost else "observed" if count else "unobserved",
                           scope=scope, count=count)
                multiplayer = "network" in m or m["counts"].get("peers")
                if track == "motion" and current and not (count or lost or multiplayer):
                    row["reason"] = self.no_motion()
                if lost:
                    row["lost"] = lost
                    windows = m.get("loss_windows")
                    window = windows.get(track) if isinstance(windows, dict) else None
                    if isinstance(window, dict):
                        first, last = window.get("first"), window.get("last")
                        if (window.get("reason") in ("block_bytes", "block_rows", "frame_limit",
                                                     "incident_limit", "track_limit", "window_boundary", "multiple")
                                and all(type(t) in (int, float) for t in (first, last))
                                and 0 <= first <= last <= m["duration"]):
                            row.update(loss_reason=window["reason"], first_loss_s=round(first, 4),
                                       last_loss_s=round(last, 4))
            result["rows"].append(row)
        return result

    def summary(self, args):
        # Keep only a short motion window and recent montage starts. Replay from
        # the chosen window for stable pagination across block boundaries.
        allowed = {"keys","input","motion","actions","anim","actors","state","gas","markers","adapters","peers","peer_input"} - self.excluded
        if args.tracks:
            if names(args.tracks) - allowed:
                raise ValueError("summary track unavailable")
            allowed &= names(args.tracks)
        if args.fields or args.severity or args.object:
            raise ValueError("use clip read for field, severity and object filters")
        if not allowed:
            return
        query = argparse.Namespace(**vars(args))
        query.tracks = ",".join(sorted(allowed))
        requested=names(getattr(args,"peers",None))
        network=self.info.get("network",{})
        if requested and (not requested<=set(network)|{v["seat"] for v in network.values()} or "peers" in self.excluded):
            raise ValueError("peer unavailable")
        host=network.get("@s",{}).get("seat")
        if host and requested.intersection({"@s",host}):
            requested=requested|{"@s",host}
        snapshots = {}
        columns={}
        origin=None
        previous=None
        last_display=-1
        last = stall = None
        moving = flagged = False
        animations = []
        wheel = None
        possession = None
        for _, row in self.rows(query):
            t, event = row["t"], row["event"].lower()
            track, data = row["track"], row.get("data", {})
            if "possession" in row and row["possession"] != possession:
                possession = row["possession"]
                last = stall = None
                moving = flagged = False
            out = dict(t=round(t, 3), id=f"e{row['seq']}", event=event)
            if wheel and (t-wheel["end"]>.3 or (track=="keys" and event=="down" and row.get("key")!=wheel["key"])):
                yield 0, wheel
                wheel = None
            if columns and (t-origin>=.05 or track!="peers" or row.get("action") in columns.get(row["source"],{})):
                # Retain one stationary anchor per second. Moving frames are paged.
                positions={view:{k:v for k,v in data_row.items() if k!="offset_ms"}
                           for view,data_row in columns.items()}
                if positions!=previous or origin-last_display>=1:
                    yield 0,dict(t=round(origin,3),views=columns)
                    previous,last_display=positions,origin
                columns={}
            if track=="peers":
                peer=row["source"]
                if requested and peer not in requested:
                    continue
                if not columns:
                    origin=t
                columns.setdefault(peer,{"offset_ms":round((t-origin)*1000,1)})[row["action"]]=[
                    round(x,1) for x in row["pos"]]
                continue
            if track=="keys" and row.get("WorldId"):
                if (not requested or row["source"] in requested) and event in ("down","up","axis"):
                    yield 0,dict(out,peer=row["source"],key=row.get("key"),**(
                        {"value":row["value"]} if event=="axis" else {}))
                continue
            if track=="peer_input":
                if not requested or row["source"] in requested:
                    yield 0,dict(out,peer=row["source"],action=row["action"],value=row["value"])
                continue
            if track == "motion" and event == "sample":
                pos = row["pos"]
                if last and self.info["schema"] == 2 and ("velocity" not in row or "velocity" not in last or
                             ("sim" in row and "sim" in last and row["sim"] <= last["sim"]) or
                             self.info.get("gaps", {}).get("motion")):
                    last = stall = None
                if last:
                    dt = t - last["t"]
                    distance = math.dist(pos, last["pos"])
                    speed = max(math.hypot(*p["velocity"]) for p in (last, row))
                    if 0 < dt <= .25 and distance > max(300, speed*dt*3 + 100):
                        yield 0, dict(out, event="teleport_candidate", cm=round(distance))
                    if dt > .3:
                        stall = None
                last = row
                if not moving or not row.get("grounded") or not stall or math.dist(stall[1], pos)>5:
                    stall = (t,pos) if moving and row.get("grounded") else None
                    flagged = False
                elif not flagged and t-stall[0] >= .75:
                    flagged = True
                    yield 0, dict(out, event="stuck_candidate", since=round(stall[0],3))
            elif track == "actions":
                if event == "reset":
                    moving = False
                values = row.get("held", {}) if event=="baseline" else {row.get("action",""):row.get("value",[])}
                for action, value in values.items():
                    if action.lower() in ("move","ia_move","ia_movement"):
                        moving = math.hypot(*value) > .25
                if not moving:
                    stall = None
            elif track == "anim" and event == "montage_start":
                asset = data.get("sequences") or data.get("asset","")
                if "/Transient." in asset:
                    asset = ""
                animations = [a for a in animations[-31:] if t-a[0]<20]
                animations.append((t,asset))
                if len(animations) >= 8:
                    pattern = animations[-4:]
                    for i in range(len(animations)-7):
                        earlier = animations[i:i+4]
                        if (pattern[0][0]-earlier[-1][0] > .4 and .15 < t-pattern[0][0] < 2 and
                                all(a[1]==b[1] and abs((a[0]-earlier[0][0])-(b[0]-pattern[0][0])) < .04
                                    for a,b in zip(earlier,pattern))):
                            yield 0, dict(out, event="repeated_sequence_candidate",
                                          first=round(earlier[0][0],3), second=round(pattern[0][0],3),
                                          basis="montage_timing" if not all(a[1] for a in pattern) else "assets_timing")
                            break
            elif track == "keys" and event=="down":
                if row.get("key") in ("MouseScrollUp","MouseScrollDown"):
                    if not wheel:
                        wheel = dict(out,event="wheel_burst",key=row["key"],count=0)
                    wheel["count"] += 1
                    wheel["end"] = round(t,3)
                else:
                    yield 0, dict(out,key=row.get("key"),source=row["source"])
            elif track=="motion" and event in ("grounded","off_ground"):
                yield 0, out
            elif track == "adapters":
                if requested and data.get("peer") not in requested:
                    continue
                if event != "snapshot":
                    yield 0, dict(out, name=data.get("name",data.get("event")), peer=data.get("peer"), fields=data.get("fields"))
                    continue
                key = (data["world"], data["peer"], data["name"])
                point = dict(out, seq=row["seq"], **{k: data[k] for k in
                             ("world","peer","name","generation","status","quality","truncated","fields") if k in data})
                end_tick = data.get("through_tick")
                if end_tick is not None:
                    point.update(tick=row["tick"], through_tick=end_tick)
                    if data.get("clipped") or row.get("partial_group"):
                        point["partial_group"] = True
                prior = snapshots.pop(key, None)
                if data["status"] == "ok" and not data.get("truncated"):
                    if prior:
                        adjacent = (prior[2] is None and end_tick is None) or (
                            prior[2] is not None and end_tick is not None and prior[2]+1 == row["tick"])
                        if prior[0] != data["generation"] or not adjacent:
                            point["discontinuity"] = True
                        elif compact(prior[1]) != compact(data["fields"]):
                            point["before"] = prior[1]
                    if len(snapshots) >= 512:
                        snapshots.clear()
                    if not data.get("clipped"):
                        snapshots[key] = data["generation"], data["fields"], end_tick
                yield 0, point
            elif track=="markers" or (track=="actors" and event not in ("sample","baseline","travel")):
                yield 0, dict(out, object=data.get("object","")[:64])
            elif track in ("gas","state") and event=="change" and data.get("value") not in (None,""):
                if track=="gas" or data.get("field")=="movement_config" or not re.fullmatch(r"-?[\d.]+",str(data["value"])):
                    yield 0, dict(out,field=data.get("field","")[:48],value=str(data["value"])[:80])

        if columns:
            yield 0,dict(t=round(origin,3),views=columns)
        if wheel:
            yield 0, wheel

    def read(self, args):
        signature = compact([self.share["revision"], sorted(self.excluded),
                             {k: getattr(args, k) for k in args.cursor_options}])
        tag = hashlib.sha256(signature.encode()).hexdigest()[:12]
        resume = offset = 0
        if args.cursor:
            match = re.fullmatch(tag + r"-(\d{1,6})-(\d{1,12})", args.cursor)
            if not match:
                raise ValueError("expired or mismatched cursor")
            resume, offset = int(match[1]), int(match[2])
        result = dict(id=args.id, drops=self.info["drops"], rows=[])
        if self.excluded:
            result["drop_scope"] = "visible_tracks"
        if args.operation == "summarize":
            result["inferences"] = "candidates"
        if args.operation == "inspect":
            result["anchor"] = args.event
        # Stream time blocks. Large values continue as fragments of a JSON row.
        def pieces():
            stream = self.summary(args) if args.operation == "summarize" else self.rows(args, resume)
            for group, row in stream:
                if args.operation == "motion" and not args.fields:
                    data = row["data"]
                    point = {k: data[k] for k in ("object", "component", "point", "cm", "peak_cm_s",
                                                   "actor_peak_cm_s", "near_cm", "end") if k in data}
                    if "from_sim" in data and "to_sim" in data:
                        point["ms"] = round((data["to_sim"] - data["from_sim"]) * 1000, 1)
                    row = dict(seq=row["seq"], id=f"e{row['seq']}", t=round(row.get("from", row["t"]), 3),
                               **point, **({"partial": True} if row.get("partial_group") else {}))
                if fits(row, 1580):
                    yield group, row
                else:
                    raw = compact(row)
                    for i in range(0, len(raw), 520):
                        yield group, dict(seq=row["seq"], offset=i, fragment=raw[i:i+520], more=i+520 < len(raw))
        rows = result["rows"]
        for group, items in itertools.groupby(pieces(), key=lambda item: item[0]):
            for i, (_, row) in enumerate(items):
                if group == resume and i < offset:
                    continue
                result["next"] = f"{tag}-{group}-{i}"
                if len(rows) == args.limit or not fits(dict(result, rows=[*rows, row])):
                    return result
                rows.append(row)
        result.pop("next", None)
        if not rows:
            result["status"] = "NOT_CAPTURED" if args.at else "no_rows"
        return result


def execute(args, root=None):
    if root is None:
        root = Path(os.environ["LOCALAPPDATA"]) / "PawnWire/Clips"
    if args.operation == "list":
        result = {"status": "ok", "rows": []}
        entries = []
        for path in root.glob("*/shared.json"):
            key = path.parent.name
            try:
                clip = Clip(root, key)
                entries.append((-clip.saved.timestamp(), key, clip.saved_local))
            except UnknownFormat:
                result.setdefault("unknown_format", []).append(key)    # clip show says which format.
            except (OSError, KeyError, ValueError, TypeError, AttributeError, OverflowError):
                continue
        entries.sort()
        if args.cursor:
            keys = [entry[1] for entry in entries]
            if args.cursor not in keys:
                raise ValueError("expired or mismatched cursor")
            entries = entries[keys.index(args.cursor)+1:]
        result["rows"] = [dict(id=key, saved=stamp) for _, key, stamp in entries[:15]]
        if len(entries) > 15:
            result["next"] = result["rows"][-1]["id"]
        return result
    clip = Clip(root, args.id)
    if args.operation == "draft":
        if __package__:
            from . import drafts
        else:
            import drafts
        return drafts.write(clip, args)
    if args.operation == "show":
        if not args.build:
            clip.legacy_input()
        return clip.show(args.build, args.multiplayer)
    if args.operation == "impact":
        return clip.impact(args)
    if args.operation == "coverage":
        if args.sources:
            return clip.source_coverage(args)
        if args.cursor:
            raise ValueError("coverage cursor requires --sources")
        return clip.coverage()
    if args.operation == "motion":
        if not math.isfinite(args.min_speed) or args.min_speed < 0:
            raise ValueError("clip motion requires a nonnegative minimum speed")
    if args.operation == "object":
        args.object = args.name
        if not args.tracks:
            available = {"objects","actors","state","aim","environment","fx","gas","contacts","visuals"} - clip.excluded
            if not available:
                raise ValueError("track unavailable")
            args.tracks = ",".join(sorted(available))
    if args.operation == "inspect":
        args.at = args.event
        args.around = None
    return clip.read(args)


def main(argv):
    """Standalone entry point for the offline distribution."""
    import sys
    root = argparse.ArgumentParser(prog="pw")
    parser(root.add_subparsers(dest="cmd", required=True))
    if "--json" in argv and "--text" in argv:
        root.error("choose --text or --json")
    words = [a for a in argv if a not in ("--json", "--text", "--profile")]
    if words[:1] == ["review"]:
        root.error("pw review requires the full PawnWire CLI. This Reader can create drafts with pw clip draft.")
    args = root.parse_args(words)
    args.json = "--json" in argv
    try:
        print(render(execute(args), args.json))
    except (ValueError, KeyError, TypeError, AttributeError, OSError, OverflowError) as exc:
        print(render({"error": str(exc)[:250], "stage": "prepare"}, args.json), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    import sys
    raise SystemExit(main(sys.argv[1:]))
