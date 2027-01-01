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
import struct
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


NORMAL_SCHEMA = 4
SCHEMA = 5
SUPPORTED_SCHEMAS = (1, 2, 3, NORMAL_SCHEMA, SCHEMA)
TRACKS = set("diagnostics objects anim fx markers contacts input actions motion keys state actors "
             "aim environment gas visuals adapters peers peer_input".split())


def linked(path):
    return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0) & 0x400)


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate clip field")
    return obj


# Format 4 keeps every block of a clip in blocks.bin. A block is this header and then its zlib stream:
# marker, stored size, unpacked size, CRC of the stored bytes, track, first and last microsecond, row count.
DATA = "blocks.bin"
RECORD = struct.Struct("<4sIII16sqqI")
MARKER = b"PWB1"
LIMIT = 8 * 1024**2    # For a file of its own, and for a block once unpacked.


def load(path, crc=None):
    if linked(path) or path.stat().st_size > LIMIT:
        raise ValueError("invalid clip file")
    raw = path.read_bytes()
    if crc is not None and f"{zlib.crc32(raw):08x}" != crc:
        raise ValueError("damaged clip block")
    return parse(raw)


def parse(raw):
    try:
        data = json.loads(raw, object_pairs_hook=unique_fields)
    except RecursionError:
        raise ValueError("excessive clip nesting") from None
    if not isinstance(data, dict):
        raise ValueError("invalid clip object")
    return data


def read_block(folder, block, origin_us=0):
    """The JSON of one block, in either layout. An index entry which names a file is a file of its own.
    Only the bytes of this block are read, so a block which the grant excludes is never loaded."""
    if "file" in block:
        return load(folder / block["file"], block["crc"])
    path = folder / DATA
    if linked(path):
        raise ValueError("invalid clip file")
    with path.open("rb") as stream:
        stream.seek(block["offset"])
        head = stream.read(RECORD.size)
        stored = stream.read(block["stored"])
    expected = (MARKER, block["stored"], block["size"], int(block["crc"], 16),
                block["track"].encode("utf-8").ljust(16, b"\0"),
                origin_us + round(block["from"] * 1e6), origin_us + round(block["to"] * 1e6), block["n"])
    if (len(head) != RECORD.size or len(stored) != block["stored"] or RECORD.unpack(head) != expected
            or zlib.crc32(stored) != expected[3]):
        raise ValueError("damaged clip block")
    inflate = zlib.decompressobj()
    try:
        raw = inflate.decompress(stored, block["size"] + 1)
    except zlib.error:
        raise ValueError("damaged clip block") from None
    if len(raw) != block["size"] or not inflate.eof or inflate.unused_data:
        raise ValueError("damaged clip block")
    return parse(raw)


def names(csv):
    return {x.strip().lower() for x in (csv or "").split(",") if x.strip()}


# Formats 3 and 4 store the effective capture choices of a Custom clip apart from its sharing grant.
DETAILS = {
    "motion": ("sampled", "tick"), "aim": ("edge", "follow"),
    "environment": ("basic", "overlaps"), "actors": ("sampled", "detailed"),
    "state": ("basic", "detailed"), "adapters": ("events", "samples"),
    "fx": ("standard", "detailed"),
}


def capture_policy(meta):
    custom = meta.get("capture_detail") == "Custom" or meta.get("mode") == "Custom"
    if meta["schema"] < 3 or (meta["schema"] >= 4 and not custom):
        if custom or "capture_policy" in meta:
            raise ValueError("Custom capture requires clip format 3, 4 or 5")
        return {}
    policy = meta.get("capture_policy")
    if (meta.get("mode") not in ("Custom", "Manual") or meta.get("capture_detail") != "Custom"
            or not isinstance(policy, dict) or policy.keys() != TRACKS or policy.get("markers") != "on"
            or type(meta.get("motion_samples")) is not int
            or not 0 <= meta["motion_samples"] <= meta["counts"].get("motion", 0)):
        raise ValueError("invalid Custom capture policy")
    def valid_time(t):
        return type(t) in (float, int) and math.isfinite(t) and t >= 0
    duration = meta["duration"]
    if (not valid_time(duration) or (not (meta["schema"] == SCHEMA and meta.get("save") is None)
            and (not valid_time(meta.get("save")) or meta["save"] > duration)) or type(meta.get("viewport_keys")) is not bool
            or any(type(n) is not int or n < 0 for n in meta["counts"].values())
            or any(not valid_time(b["from"]) or not valid_time(b["to"]) or b["to"] > duration
                   for b in meta["blocks"])):
        raise ValueError("invalid Custom timing or counts")
    for track, detail in policy.items():
        if detail not in ("off", "unavailable", *DETAILS.get(track, ("on",))):
            raise ValueError("invalid capture detail")
    disabled = {k for k, v in policy.items() if v in ("off", "unavailable")}
    transitions = meta.get("input_transitions", [])
    if not isinstance(transitions, list) or any(k not in ("keys", "actions") for k in transitions):
        raise ValueError("invalid input transitions")
    indexed = {b["track"].lower() for b in meta["blocks"]}
    indexed.update(transitions)
    for point in meta.get("highlights", []):
        track = point["track"].lower()
        if "key" in point and track != "keys":
            raise ValueError("highlight contradicts capture policy")
        indexed.add(track)
    for key in ("counts", "gaps", "loss_windows"):
        indexed.update(k.lower() for k in meta.get(key, {}))
    if (indexed - TRACKS or indexed & disabled or
            ("keys" in disabled and any(meta.get(k) for k in ("viewport_keys", "mouse_axes", "wheel_up", "wheel_down"))) or
            (policy["adapters"] != "samples" and meta.get("every_tick_samples"))):
        raise ValueError("evidence contradicts capture policy")
    return policy


# Schema 5 times on disk are generation-relative in PWB1 only. All other
# times, including the manifest index and checkpoint ends, are clip-relative.
MAX_US = (1 << 52) - 1
REJECTED = {"damaged": {"checksum", "length", "compression", "schema", "semantic", "header"},
            "uncommitted": {"no_checkpoint", "torn_checkpoint", "after_damage"}}


def micros(seconds):
    if type(seconds) not in (float, int) or not 0 <= seconds <= MAX_US / 1e6:
        raise ValueError("invalid recovery time")
    value = round(seconds * 1_000_000)
    if value > MAX_US or seconds != value / 1_000_000:
        raise ValueError("invalid recovery precision")
    return value


# Kinds which repeat by themselves. The writer leaves them out of the recent examples, not out of the changes.
ROUTINE = {"sample", "snapshot", "travel", "axis", "value", "probe", "state"}
STATEFUL = {"objects", "adapters", "state", "gas", "environment", "actions"}


def cause(ref):
    """The other track without which a cited row may not be used. A contact or a marker causes object snapshots."""
    if ref["track"] != "objects":
        return None
    return {"save": "markers", "stop": "markers", "bookmark": "markers", "incident": "contacts"}.get(ref["event"])


def evidence_contract(evidence, blocks, duration):
    """References to verified rows near the end. Everything they claim is checked again on the row itself."""
    def check(ref):
        if (ref.keys() != {"seq", "s", "track", "event", "block"} or type(ref["seq"]) is not int
                or type(ref["block"]) is not int or not 0 <= ref["block"] < len(blocks)
                or not isinstance(ref["event"], str) or not 0 < len(ref["event"]) <= 64
                or not ref["event"].isascii() or ref["event"] != ref["event"].lower()
                or micros(ref["s"]) > duration):
            raise ValueError("invalid recovered evidence")
        block = blocks[ref["block"]]
        if block["track"] != ref["track"] or not block["n"] or not block["first"] <= ref["seq"] <= block["last"]:
            raise ValueError("invalid recovered evidence")
        return ref["track"], cause(ref)
    if evidence.keys() != {"recent", "changes"} or not all(isinstance(v, list) for v in evidence.values()):
        raise ValueError("invalid recovered evidence")
    recent, changes = evidence["recent"], evidence["changes"]
    kinds, groups = set(), {}
    for ref in recent:
        group = check(ref)
        groups[group] = groups.get(group, 0) + 1
        kinds.add((group, ref["event"]))
        if ref["event"] in ROUTINE or groups[group] > 2:
            raise ValueError("invalid recovered evidence")
    pairs = []
    for before, after in changes:
        pairs.append(check(before))
        if pairs[-1] != check(after) or before["track"] not in STATEFUL or before["seq"] >= after["seq"]:
            raise ValueError("invalid recovered evidence")
    for order in ([r["seq"] for r in recent], [after["seq"] for _, after in changes]):
        if order != sorted(set(order)):
            raise ValueError("invalid recovered evidence")
    if len(kinds) != len(recent) or len(set(pairs)) != len(pairs):
        raise ValueError("invalid recovered evidence")


def observed_state(track, row, payload):
    """What a row says of one subject, as (subject, state, ticks), or nothing when it cannot be compared.
    WireJournal.cpp Observe chooses the rows by the same rules."""
    event, data, ticks = row["event"].lower(), row.get("data", {}), None
    if "invalid" in row:
        return None
    if track == "actions":
        if event != "value" or "value" not in row:
            return None
        return (row.get("action"), payload.get("possession")), {"value": row["value"]}, ticks
    if track == "objects":
        keys = ("object", "class", "uid", "lifetime")
        ignored = {*keys, "asset", "owner", "related", "package_dirty", "class_dirty", "pos"}
        state = {k: v for k, v in data.items() if k not in ignored}
    elif track == "adapters" and event == "snapshot":
        keys = ("name", "peer", "world", "generation")
        state = data.get("fields")
        if data.get("status") != "ok" or data.get("truncated") or data.get("clipped"):
            return None
        if "through_tick" in data:
            ticks = row["tick"], data["through_tick"]
    elif track == "adapters" and event == "fact":
        keys, state = ("name", "peer", "world", "pawn", "schema", "version"), data.get("fields")
    elif track in ("state", "gas", "environment") and event in ("state", "change"):
        keys, state = ("object", "field"), {str(data.get("field")): data.get("value")}
    else:
        return None
    return (tuple(compact(data.get(k)) for k in keys), state, ticks) if isinstance(state, dict) else None


def recovery_contract(m):
    r = m["recovery"]
    required = {"source", "retained_from_s", "verified_through_s", "missing_end",
                "missing_duration_s", "termination", "rejected", "evidence"}
    source = r["source"]
    if source not in ("manual", "history", "f9"):
        raise ValueError("invalid recovery source")
    required.add("press" if source == "f9" else "checkpoint_ends_us")
    optional = {"rejected_truncated"}
    if source == "history":
        optional.add("missing_start")
    duration, origin = micros(m["duration"]), micros(r["retained_from_s"])
    if (not required <= r.keys() <= required | optional
            or any(type(r[k]) is not bool for k in optional & r.keys())
            or m.get("ended_early") != "interrupted" or r["missing_end"] is not True
            or r["missing_duration_s"] is not None or r["termination"] != "unknown"
            or micros(r["verified_through_s"]) != duration or origin + duration > MAX_US
            or (origin and source != "history") or (source == "manual") != (m["mode"] == "Manual")
            or m["mode"] not in ("Manual", "Lite", "Full", "Custom")
            or not any(b["n"] for b in m["blocks"]) or "saved_utc" in m):
        raise ValueError("inconsistent recovery")
    for field in ("recovered_utc", "captured_utc"):
        if field == "captured_utc" and field not in m:
            continue
        stamp = m[field]
        if not isinstance(stamp, str) or "T" not in stamp or not stamp.endswith("Z"):
            raise ValueError("invalid recovery timestamp")
        datetime.fromisoformat(stamp[:-1] + "+00:00")
    for key in ("sample_p95_us", "sample_peak_us"):
        value = m[key]
        if value is not None and (type(value) not in (int, float) or not 0 <= value < math.inf):
            raise ValueError("invalid sample timing")
    rejected = r["rejected"]
    if not isinstance(rejected, list) or len(rejected) > 4 or (r.get("rejected_truncated") and len(rejected) != 4):
        raise ValueError("invalid rejection list")
    for item in rejected:
        if (not isinstance(item, dict) or item.keys() != {"state", "reason"}
                or item["reason"] not in REJECTED[item["state"]]):
            raise ValueError("invalid rejected region")
    if source != "f9":
        ends = r["checkpoint_ends_us"]
        if (not isinstance(ends, list) or not 1 <= len(ends) <= 5
                or any(type(e) is not int or not 0 <= e <= duration for e in ends)
                or ends != sorted(ends) or ends[-1] != duration):
            raise ValueError("invalid checkpoint ends")
    elif r["press"] not in ("verified", "before_press", "unverified", "post_play"):
        raise ValueError("invalid press state")
    if r.get("press") == "verified":
        if (type(m["marker_seq"]) is not int or m["marker_seq"] <= 0
                or micros(m["save"]) > duration
                or micros(m["tail_actual"]) != duration - micros(m["save"])
                or micros(m["tail_requested"]) < micros(m["tail_actual"])):
            raise ValueError("invalid save anchor")
    elif m["save"] is not None or "marker_seq" in m or m.get("tail_actual") is not None or m.get("tail_requested") is not None:
        raise ValueError("unverified save anchor")
    previous = 0
    for b in m["blocks"]:
        start, end = micros(b["from"]), micros(b["to"])
        if (b["track"] not in TRACKS or not previous <= end <= duration or start > end
                or ("travel_from" in b and (b["track"] != "actors" or micros(b["travel_from"]) > end))
                or (b["n"] and (type(b["first"]) is not int or type(b["last"]) is not int
                                or not 0 < b["first"] <= b["last"] < 2**53))):
            raise ValueError("invalid recovered index")
        previous = end
    evidence_contract(r["evidence"], m["blocks"], duration)
    gaps = m.get("gaps", {})
    if (not gaps.keys() <= TRACKS or sum(gaps.values()) != m["drops"]
            or any(n <= 0 for n in gaps.values()) or m.get("loss_windows", {}).keys() != gaps.keys()
            or not m["counts"].keys() <= TRACKS or any(type(n) is not int or n < 0 for n in m["counts"].values())):
        raise ValueError("invalid recovered counts")
    for hint in m.get("highlights", []):
        if hint["track"] not in TRACKS or micros(hint["s"]) > duration:
            raise ValueError("invalid recovered highlight")
    return origin


def project_rows(block, rows, origin, duration):
    track = block["track"]
    prior = 0
    for row in rows:
        for k in ("t", "from", "last"):
            if k in row:
                row[k] = (micros(row[k]) - origin) / 1_000_000
        t = row["t"]
        # Delayed diagnostics and travel can originate before the seal starts.
        if (not 0 <= row.get("from", t) <= t <= row.get("last", t) <= block["to"] <= duration
                or (t < block["from"] and track != "diagnostics")
                or ("from" in row and (track != "actors" or row["event"] != "travel"))
                or type(row["seq"]) is not int or not prior < row["seq"] < 2**53
                or not isinstance(row["event"], str) or row.get("track", track) != track
                or type(row.get("count", 1)) is not int or row.get("count", 1) <= 0
                or ("key" in row and track != "keys")):
            raise ValueError("invalid recovered row")
        prior = row["seq"]
    if rows and (rows[0]["seq"] != block["first"] or prior != block["last"]):
        raise ValueError("invalid recovered sequence range")
    travel = [r["from"] for r in rows if "from" in r]
    if block.get("travel_from") != min(travel, default=None):
        raise ValueError("invalid travel bounds")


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
        if type(found) is not int or found not in SUPPORTED_SCHEMAS:
            raise UnknownFormat(f"clip_format: this clip has format {json.dumps(found)[:20]}, but this CLI reads formats 1 to {SCHEMA}. "
                                "Use the CLI of the PawnWire version that saved the clip, or a newer one.")
        if self.info.get("id") != key:
            raise ValueError("clip ID mismatch: the clip's folder and its manifest.json name different clips")
        if (found == SCHEMA) != ("recovery" in self.info):
            raise ValueError("recovery requires clip format 5")
        self.recovery = self.info.get("recovery")
        if found == SCHEMA and not self.recovery:
            raise ValueError("invalid recovery")
        blocks = self.info["blocks"]
        if not isinstance(blocks, list) or len(blocks) > 12000:
            raise ValueError("invalid clip index")
        files = set()
        end = 0
        for b in blocks:
            if (not isinstance(b, dict) or not isinstance(b.get("track"), str)
                    or b["track"].lower() not in TRACKS
                    or not isinstance(b.get("crc"), str)
                    or not re.fullmatch(r"[0-9a-f]{8}", b["crc"])
                    or not all(isinstance(b.get(k), (float, int)) and math.isfinite(b[k])
                               for k in ("from", "to"))
                    or b["to"] < b["from"]):
                raise ValueError("invalid clip block index")
            if found < 4:
                if (not isinstance(b.get("file"), str) or b["file"] in files
                        or not re.fullmatch(r"[0-9]{5}\.json", b["file"])):
                    raise ValueError("invalid clip block index")
                files.add(b["file"])
            else:
                # The records follow one another in the order of the index, with nothing between them.
                if ("file" in b or any(type(b.get(k)) is not int for k in ("offset", "stored", "size", "n"))
                        or b["offset"] != end or not 0 < b["stored"] <= LIMIT or not 0 < b["size"] <= LIMIT
                        or not 0 <= b["n"] < 2**32 or len(b["track"]) > 16):
                    raise ValueError("invalid clip block index")
                end += RECORD.size + b["stored"]
        if found >= 4:
            if type(self.info.get("data_bytes")) is not int or self.info["data_bytes"] != end:
                raise ValueError("invalid clip block index")
            data = self.base / DATA
            if end and (not data.is_file() or linked(data) or data.stat().st_size != end):
                raise ValueError(f"damaged clip: {DATA} does not have the length in its manifest.json")
        if (not isinstance(self.info.get("counts"), dict) or
                not isinstance(self.info.get("gaps", {}), dict) or
                any(type(n) is not int or n < 0 for n in
                    [self.info.get("drops"), *self.info.get("gaps", {}).values()])):
            raise ValueError("invalid clip counts")
        self.blocks = [b for b in blocks if b["track"].lower() not in self.excluded]
        self.decoded = self.origin = 0
        self.policy = capture_policy(self.info)
        if self.recovery:
            self.validate_recovery()
        if self.excluded:
            # A total over the original clip can disclose losses on private tracks.
            # Legacy clips without attribution cannot prove zero visible losses.
            gaps = self.info.get("gaps")
            self.info["drops"] = (sum(v for k, v in gaps.items() if k.lower() not in self.excluded)
                                  if isinstance(gaps, dict) and sum(gaps.values()) == self.info["drops"]
                                  else None)
        stamp = self.info.get("recovered_utc" if self.recovery else "saved_utc")
        if stamp:
            self.saved = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        else:
            self.saved = datetime.fromtimestamp((self.base / "manifest.json").stat().st_mtime, timezone.utc)
        self.saved_local = self.saved.astimezone().isoformat(timespec="seconds")

    def warning(self, detail=False):
        if not self.recovery:
            return {}
        r = self.recovery
        result = dict(ended_early="interrupted", missing_end=True)
        if detail:
            public = {k: r[k] for k in ("source", "verified_through_s", "missing_end",
                                         "missing_duration_s", "termination")}
            public.update(integrity="verified", scope="at_recovery", read_checks="consumed_blocks")
            if r.get("missing_start"):
                public["missing_start"] = True
            if not self.excluded:
                public.update(retained_from_s=r["retained_from_s"], rejected=r["rejected"])
                if r.get("rejected_truncated"):
                    public["rejected_truncated"] = True
                if "checkpoint_ends_us" in r:
                    ends = sorted(set(r["checkpoint_ends_us"]))
                    public["checkpoint_intervals"] = len(ends)-1
                    public["recent_max_checkpoint_span_s"] = (max(b-a for a,b in zip(ends, ends[1:])) / 1e6
                                                               if len(ends) > 1 else None)
            else:
                public["restricted"] = True
            if "markers" not in self.excluded and "press" in r:
                public["press"] = r["press"]
            result.update(schema=SCHEMA, recovery=public, recovered_utc=self.info["recovered_utc"])
            if "captured_utc" in self.info:
                result["captured_utc"] = self.info["captured_utc"]
        return result

    def validate_recovery(self):
        try:
            self.origin = recovery_contract(self.info)
            for track in self.info.get("gaps", {}):
                window = self.loss_window(track)
                if not window or type(window.get("at_most", False)) is not bool:
                    raise ValueError
                for start, end in window.get("ranges", [[window["first"], window["last"]]]):
                    micros(start)
                    micros(end)
            if self.recovery.get("press") == "verified":
                marker = self.info["marker_seq"]
                if "markers" not in self.excluded:
                    match = self.event(f"e{marker}")
                    if (match["track"] != "markers" or match["event"] != "save"
                            or match["t"] != self.info["save"]):
                        raise ValueError
                else:
                    self.info["save"] = None
                    for key in ("marker_seq", "tail_requested", "tail_actual"):
                        self.info.pop(key, None)
        except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
            raise ValueError("invalid recovered clip or save anchor") from None

    def observations(self, track_filter=None):
        """Recheck visible blocks for aggregate replies. Never trust cached highlights."""
        latest, counts = {}, {}
        # Sequence ranges can overlap between tracks. Once all remaining
        # blocks start later, an earlier ID cannot recur in a valid payload.
        seen = set()
        selected = (b for b in self.blocks if not track_filter or b["track"] == track_filter)
        for block in sorted(selected, key=lambda b: b.get("first", 0) if b["n"] else 0):
            track = block["track"]
            if block["n"]:
                seen = {seq for seq in seen if seq >= block["first"]}
            for row in self.payload(block)["rows"]:
                if row["seq"] in seen:
                    raise ValueError("ambiguous recovered event")
                seen.add(row["seq"])
                counts[track] = counts.get(track, 0) + row.get("count", 1)
                point = (row.get("last", row["t"]), row["seq"])
                if point > latest.get(track, (-1, 0)):
                    latest[track] = point
        expected = {k:v for k,v in self.info["counts"].items()
                    if v and k not in self.excluded and (not track_filter or k == track_filter)}
        if "markers" in self.excluded:
            # Object totals may include snapshots derived from private markers.
            expected.pop("objects", None)
            if "objects" in counts:
                expected["objects"] = counts["objects"]
        if expected != counts:
            raise ValueError("invalid recovered observation counts")
        return latest, counts

    def cited(self, ref, cache):
        """The row behind a reference and its block's payload. Call it for visible references only."""
        number = ref["block"]
        if number not in cache:
            cache[number] = self.payload(self.info["blocks"][number])
        for row in cache[number]["rows"]:
            if row["seq"] == ref["seq"]:
                if row["t"] != ref["s"] or row["event"].lower() != ref["event"]:
                    break
                return row, cache[number]
        raise ValueError("invalid recovered evidence")

    def last_evidence(self):
        """At most five verified rows before the verified end, most useful first. They are chosen examples, not the last
        events, and nothing here says why the recording stopped."""
        evidence, cache = self.recovery["evidence"], {}

        def spelled(value):
            return json.dumps(value, sort_keys=True)

        def visible(ref):
            return not {ref["track"], cause(ref)} & self.excluded

        def point(ref, row):
            # Of a grouped row the age is that of its last occurrence.
            return dict(id=f"e{ref['seq']}", track=ref["track"],
                        s=round(ref["s"], 3), age_s=round(self.info["duration"] - row.get("last", row["t"]), 3))

        def change(before, after):
            (old, old_payload), (new, new_payload) = self.cited(before, cache), self.cited(after, cache)
            track = after["track"]
            a, b = observed_state(track, old, old_payload), observed_state(track, new, new_payload)
            if not a or not b or a[0] != b[0] or spelled(a[1]) == spelled(b[1]) or old["t"] > new["t"]:
                return None
            if (a[2] is None) != (b[2] is None) or (a[2] and a[2][1] + 1 != b[2][0]):
                return None
            window = self.loss_window(track)
            if window and any(old["t"] <= end and new["t"] >= start
                              for start, end in window.get("ranges", [[window["first"], window["last"]]])):
                return None
            data = new.get("data", {})
            item = dict(point(after, new), since=f"e{before['seq']}", since_s=round(before["s"], 3))
            name = new.get("action") or data.get("object") or data.get("name")
            if name:
                item["of"] = str(name)[:48]
            if data.get("peer") not in (None, "standalone"):
                item.update(peer=data["peer"], world=data.get("world"))
            fields = sorted(k for k in a[1].keys() | b[1].keys()
                            if (k in a[1], spelled(a[1].get(k))) != (k in b[1], spelled(b[1].get(k))))
            shown = {k: [a[1].get(k), b[1].get(k)] for k in fields[:2]}
            shown = {k: v for k, v in shown.items() if len(k) <= 48 and len(compact(v)) <= 96}
            if shown:
                item["changed"] = shown
            if len(shown) < len(fields):
                item["not_shown"] = len(fields) - len(shown)    # Inspect both IDs for the rest.
            return item

        # Look only at the newest of each sort: what changed in the game, and the player's own action.
        changes = {}
        for before, after in evidence["changes"]:
            if visible(before) and visible(after):
                changes[after["track"] == "actions"] = before, after
        checked = {own: change(*pair) for own, pair in changes.items()}
        changes = {own: item for own, item in checked.items() if item}
        unconfirmed = len(checked) - len(changes)
        recent = [ref for ref in evidence["recent"] if visible(ref)]
        fault = next((ref for ref in reversed(recent)
                      if ref["track"] == "diagnostics" and ref["event"] in ("error", "blueprint")), None)
        taken = {item["id"] for item in changes.values()}
        chosen = [ref for ref in reversed(recent) if ref is not fault and f"e{ref['seq']}" not in taken]
        examples = []
        for ref in ([fault] if fault else []) + chosen[:5 - len(changes) - bool(fault)]:
            row, _ = self.cited(ref, cache)
            data = row.get("data", {})
            item = dict(point(ref, row), event=ref["event"])
            for key in ("key", "action"):
                if key in row:
                    item[key] = str(row[key])[:48]
            name = data.get("object") or data.get("name")
            if name:
                item["of"] = str(name)[:48]
            if row.get("count", 1) > 1:
                item.update(count=row["count"], last_s=round(row.get("last", row["t"]), 3))
            if ref["track"] == "diagnostics":
                item["scope"] = row.get("scope") or data.get("scope") or "unknown"
            world = row.get("WorldId") or data.get("WorldId")
            if world:
                item.update(peer=row["source"], world=world) if "WorldId" in row else item.update(world=world)
            elif data.get("peer") not in (None, "standalone"):
                item.update(peer=data["peer"], world=data.get("world"))
            examples.append(item)
        # The reply drops rows from the end when it has to be shortened.
        head = examples[:1] if fault else []
        rows = [*head, *([changes[False]] if False in changes else []), *examples[len(head):],
                *([changes[True]] if True in changes else [])]
        result = dict(rows=rows, evidence="selected, age_s is before the verified end" if rows else "none visible")
        if unconfirmed:
            # Two cited rows which cannot be compared, for example across a loss.
            result["unconfirmed_changes"] = unconfirmed
        return result

    def shorten(self, result, build, multiplayer):
        """Take one thing out of a recovered overview: first what another command also tells, then the least useful
        rows. The warning and the verified end never go, and the first row, an error if there is one, goes last."""
        rows = result.get("rows", [])
        if not build and "follow_up" not in result:
            # Before the first row goes, so that the command still reaches all of them.
            first = min((row.get("since_s", row["s"]) for row in rows), default=None)
            result["follow_up"] = (f"{own_command()} clip coverage {result['id']}" if first is None else
                                   f"{own_command()} clip read {result['id']} --from {max(0, round(first - .001, 3))}")
            return
        if self.trim_conflict(result):
            return
        if "disabled" in result:
            del result["disabled"]
            result["coverage"] = "see clip coverage"
            return
        optional = ["tracks", "peer_fields", "gaps", "requested_history_s", "history_reason", "capture_detail",
                    "captured_utc", "presentation", "source_dirty"]
        if "network" in result and not multiplayer:
            optional.insert(0, "network")
        text = max(("map", "note", "project", "world", "engine", "build", "revision", "plugin"),
                   key=lambda k: len(compact(result.get(k))))
        size = len(compact(result.get(text)))
        for part in (*optional, text if size > 120 else None, rows[1:], "network", "next_command",
                     text if size > 16 else None, rows):
            if part and isinstance(part, list):
                rows.pop()
                if not rows:
                    result["evidence"] = "see follow_up"
                return
            if isinstance(part, str) and part == text and part in result:
                # A few escaped characters can still exceed the byte limit. Halve
                # the content, excluding any ellipsis from a previous pass.
                value = str(result[part]).removesuffix("...")
                shorter = value[:len(value) // 2] + "..."
                result[part] = shorter if len(compact(shorter)) < size else "..."
                return
            if isinstance(part, str) and part in result:
                del result[part]
                if part == "network":
                    result["network_omitted"] = True
                return
        if "rejected" not in result["recovery"]:
            raise ValueError("oversize recovered overview")
        del result["recovery"]["rejected"]
        result["recovery"]["details"] = "coverage"

    def at_most(self, track=None):
        """Whether a visible loss count is an upper bound. Many losses are added up in 100 ms steps,
        and a window which starts or ends inside a step counts all of it."""
        windows = self.info.get("loss_windows")
        return isinstance(windows, dict) and any(
            isinstance(window, dict) and window.get("at_most") is True
            for name, window in windows.items()
            if name.lower() not in self.excluded and track in (None, name))

    def ended_early(self):
        """Why a manual recording stopped by itself, or nothing."""
        if self.recovery:
            return "interrupted"
        why = self.info.get("ended_early")
        return why if why in ("index_limit", "store_full", "memory", "write_failed") else None

    @property
    def pawns(self):
        """Whether motion and input blocks say whose they are. Format 4 states it, earlier ones by their number."""
        return self.info["schema"] in (2, 3) or (self.info["schema"] >= 4 and self.info.get("pawns") is True)

    def block_size(self, block):
        """The unpacked bytes of a block, which is what a limit on reading counts."""
        return (self.base / block["file"]).stat().st_size if "file" in block else block["size"]

    def omissions(self, tracks):
        return {k: ("disabled (custom)" if self.policy[k] == "off" else "unavailable")
                for k in sorted(tracks - self.excluded) if self.policy.get(k) in ("off", "unavailable")}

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

    def add_action_conflicts(self, result, tracks=None):
        conflicts = self.info.get("action_name_conflicts", {})
        # Early format 4 trials listed tracks only.
        if isinstance(conflicts, list) and all(isinstance(k, str) for k in conflicts):
            conflicts = {k: dict(names=[], more=True) for k in conflicts}
        if not isinstance(conflicts, dict):
            raise ValueError("invalid action name conflicts")
        visible = {}
        for track, notice in conflicts.items():
            if (track not in ("actions", "peer_input") or not isinstance(notice, dict)
                    or type(notice.get("more")) is not bool or not isinstance(notice.get("names"), list)
                    or len(notice["names"]) > 8
                    or any(not isinstance(n, str) or not 0 < len(n) <= 64 for n in notice["names"])):
                raise ValueError("invalid action name conflicts")
            if (track not in self.excluded and self.policy.get(track) not in ("off", "unavailable")
                    and (not tracks or track in tracks)):
                visible[track] = dict(names=list(notice["names"]), more=notice["more"])
        if visible:
            result["action_name_conflicts"] = visible

    @staticmethod
    def trim_conflict(result):
        notices = result.get("action_name_conflicts", {}).values()
        largest = max(notices, key=lambda n: len(n["names"]), default=None)
        if not largest or not largest["names"]:
            return False
        largest["names"].pop()
        largest["more"] = True
        return True

    def show(self, build=False, multiplayer=False):
        m = self.info
        result = dict(id=m["id"], saved=self.saved_local, map=m["map"], duration=round(m["duration"], 3),
                      save=round(m["save"], 3) if m["save"] is not None else None, drops=m["drops"], mode=m["mode"])
        if self.recovery:
            result.pop("saved")
            result.update(self.warning(True), duration=m["duration"], save=m["save"])
            latest, observed = self.observations("markers" if build else None)
            if self.recovery["source"] == "manual" and "markers" in latest:
                marker = self.event("e" + str(latest["markers"][1]))
                if marker["event"] == "stop":
                    result["finalization"] = "interrupted"
        self.add_action_conflicts(result)
        if self.at_most():
            result["drops_at_most"] = True
        if self.ended_early():
            result["ended_early"] = self.ended_early()
        if self.excluded:
            result["drop_scope"] = "visible_tracks"
        if self.policy:
            result["coverage"] = "custom"
            result["disabled"] = sorted(k for k, v in self.policy.items() if v == "off" and k not in self.excluded)
        if "requested_history_s" in m:
            result["requested_history_s"] = m["requested_history_s"]
            result["history_reason"] = m.get("history_reason", "unknown")
        if m.get("tail_actual") is not None:
            result.update(tail_requested=m["tail_requested"], tail_actual=m["tail_actual"])
        if "network" in m and not (self.recovery and "peers" in self.excluded):
            result["multiplayer"] = True
        elif multiplayer:
            raise ValueError("clip has no multiplayer metadata")
        if "capture_detail" in m:
            result["capture_detail"] = m["capture_detail"]
        if "network" in m and "peers" not in self.excluded and not self.omissions({"peers"}):
            result["network"] = {p:{k:v for k,v in settings.items()
                if k.startswith("NetPkt") or k in ("seat","transport","status","WorldId","PIEInstance") or v}
                for p,settings in m["network"].items()}
        if build:
            result.update({k: m[k] for k in ("project", "world", "engine", "build", "revision",
                                             "plugin", "sample_p95_us", "sample_peak_us")})
            result.update({k: m[k] for k in ("presentation","live_coding","source_dirty") if k in m})
        else:
            result["tracks"] = {k: v for k, v in m["counts"].items() if k.lower() not in self.excluded}
            if self.recovery:
                result["tracks"] = observed
                result.update(self.last_evidence())
            elif not self.excluded:
                result["events"] = m["events"]
            else:
                result["filtered"] = True
            if m.get("gaps"):
                gaps = {k:v for k,v in m["gaps"].items() if k.lower() not in self.excluded}
                if gaps or not self.recovery:
                    result["gaps"] = gaps
            if self.share["note"]:
                result["note"] = self.share["note"]
            if not self.recovery and "mouse_axes" in m and "keys" not in self.excluded and not self.omissions({"keys"}):
                result["mouse"] = dict(axes=m["mouse_axes"], up=m["wheel_up"], down=m["wheel_down"])
            if not self.recovery and "highlights" in m:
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
        # A recovered overview also carries its warning and the last evidence.
        while not fits(result, 2048 if "network" in result or multiplayer or (self.recovery and not build) else 1024):
            result["shortened"] = True
            if self.recovery:
                self.shorten(result, build, multiplayer)
            elif self.trim_conflict(result):
                continue
            elif result.get("rows"):
                result["rows"].pop()
            elif "disabled" in result:
                del result["disabled"]
                result["coverage"] = "see clip coverage"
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
            # Recovered rows of one moment keep the recorder's order.
            result["rows"].sort(key=lambda row: (row["s"], int(row["id"][1:]) if self.recovery else 0))
        return result

    def payload(self, block):
        self.decoded += 1
        if block["track"].lower() in self.excluded:
            raise ValueError("track unavailable")
        payload = read_block(self.base, block, self.origin) if self.recovery else read_block(self.base, block)
        rows = payload.get("rows")
        if (not isinstance(rows, list) or len(rows) != block["n"]
                or any(not isinstance(row, dict) for row in rows)):
            raise ValueError("invalid clip rows")
        if self.recovery:
            project_rows(block, rows, self.origin, self.info["duration"])
            if ("held" in payload and block["track"] not in ("actions", "keys")
                    or "axes" in payload and block["track"] != "keys"):
                raise ValueError("invalid recovered baseline")
            if "markers" in self.excluded and block["track"] == "objects":
                rows[:] = [r for r in rows if r["event"].lower() not in ("save", "stop", "bookmark")]
            if "markers" in self.excluded and block["track"] == "actors":
                for row in rows:
                    data = row.get("data", {})
                    if row["event"] == "travel" and data.get("end") in ("save", "record_stop", "boundary"):
                        data.pop("end")
        if self.policy:
            track = block["track"].lower()
            if (("axes" in payload and track != "keys") or
                    ("held" in payload and track not in ("actions", "keys")) or
                    any(row.get("track", track) != track or
                        (track != "keys" and "key" in row) or
                        (track == "aim" and self.policy[track] == "edge" and
                         str(row.get("source")).lower() == "follow") or
                        (track == "environment" and self.policy[track] == "basic" and
                         str(row.get("data", {}).get("field")).lower() == "overlaps") or
                        (track == "adapters" and self.policy[track] == "events" and
                         (row["event"].lower() in ("snapshot", "probe") or
                          (row["event"].lower() == "fact" and "pawn" in row.get("data", {})))) or
                        any(type(row[k]) not in (int, float) for k in ("from", "t", "last") if k in row) or
                        not 0 <= row.get("from", row["t"]) <= row["t"] <= row.get("last", row["t"]) <= self.info["duration"]
                        for row in rows)):
                raise ValueError("invalid Custom payload")
        if block["track"].lower() == "markers" and ("peers" in self.excluded or self.omissions({"peers"})):
            for row in rows:
                if str(row.get("event", "")).lower() == "fixture":
                    row.pop("data", None)
        return payload

    def event(self, anchor):
        if not re.fullmatch(r"e\d+", anchor):
            raise ValueError("expected save or e<sequence>")
        seq = int(anchor[1:])
        match = None
        for block in self.blocks:
            if block["n"] and block["first"] <= seq <= block["last"]:
                for row in self.payload(block)["rows"]:
                    if row["seq"] == seq:
                        if match is not None:
                            raise ValueError("ambiguous recovered event")
                        match = dict(row, track=block["track"].lower())
                        if not self.recovery:
                            return match
        if match is not None:
            return match
        raise ValueError("event unavailable")

    def anchor(self, anchor):
        if anchor == "save":
            if self.info["save"] is None:
                raise ValueError("save anchor unavailable")
            return self.info["save"], None
        row = self.event(anchor)
        return row["t"], row["seq"]

    def impact(self, args):
        required = {"anim", "contacts", "fx"}
        if self.policy and required & self.excluded:
            raise ValueError("track unavailable")
        if self.omissions(required):
            return dict(id=args.id, status="unavailable", unavailable=self.omissions(required), **self.warning())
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
                      timing="unknown", same_attack="unverified", drops=self.info.get("drops"), rows=[], **self.warning())
        if self.at_most():
            result["drops_at_most"] = True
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
                if self.recovery and track == "diagnostics":
                    first = 0  # Drained later than the originating event.
                if (tracks and track not in tracks) or first > end or block["to"] < start:
                    continue
                if a.object and "objects" in block and a.object not in block["objects"]:
                    continue
                payload = self.payload(block)
                if inspect_block:
                    inspect_block(block, payload)
                identity = {}
                if self.pawns and track in ("motion", "actions", "keys", "input"):
                    if "possession" in payload:
                        identity = dict(possession=payload["possession"], body_kind=payload.get("body_kind"))
                        if (type(identity["possession"]) is not int or identity["possession"] < 1 or
                                identity["body_kind"] not in ("character", "pawn", "none")):
                            raise ValueError("invalid clip possession")
                    elif track in ("motion", "actions"):
                        raise ValueError("missing clip possession")
                axes = payload.get("axes") if track == "keys" and self.pawns else None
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
        if self.policy and self.policy["adapters"] != "samples":
            raise ValueError("adapter samples unavailable in Custom")
        query = argparse.Namespace(tracks="adapters", severity=None, object=None, fields=None,
                                   start=None, to=None, at=None, around=None)
        sources = {}
        previous = {}
        gap = self.loss_window("adapters") if self.recovery else None
        spans = gap.get("ranges", [[gap["first"], gap["last"]]]) if gap else []
        prior_time = None
        for _, row in self.rows(query):
            if prior_time is not None and any(prior_time <= end and row["t"] >= start for start,end in spans):
                previous.clear()
            prior_time = row["t"]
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
        result = dict(id=args.id, rows=[], adapter_drops=self.info.get("gaps", {}).get("adapters", 0), **self.warning())
        if self.at_most("adapters"):
            result["adapter_drops_at_most"] = True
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
        return "no_pawn_sampled" if self.pawns else "no_walking_character_sampled"

    def loss_window(self, track):
        windows = self.info.get("loss_windows")
        window = windows.get(track) if isinstance(windows, dict) else None
        if isinstance(window, dict):
            first, last = window.get("first"), window.get("last")
            if (window.get("reason") in ("block_bytes", "block_rows", "frame_limit", "incident_limit",
                                        "track_limit", "window_boundary", "recording_limit", "multiple")
                    and all(type(t) in (int, float) for t in (first, last))
                    and 0 <= first <= last <= self.info["duration"]):
                if "ranges" in window:
                    spans = window["ranges"]
                    if (not isinstance(spans, list) or not 1 <= len(spans) <= 16
                            or any(not isinstance(pair, list) or len(pair) != 2
                                   or any(type(t) not in (int, float) for t in pair)
                                   or not first <= pair[0] <= pair[1] <= last for pair in spans)
                            or spans[0][0] != first or spans[-1][1] != last
                            or any(a[1] >= b[0] for a, b in zip(spans, spans[1:]))):
                        return None
                return window
        return None

    def coverage(self, cursor=None):
        m = self.info
        current = "viewport_keys" in m
        descriptions = {
            "keys": "viewport_buttons_axes", "input": "mapped_edges", "actions": "enhanced_values",
            "motion": "character_camera", "contacts": "player_hits", "objects": "snapshots",
            "state": "selected_properties", "actors": "related_subset", "aim": "edge_candidates",
            "environment": "floor_volume", "gas": "sampled_specs_tags",
            "anim": "montages", "fx": "tracked_components" if current else "player_only",
            "diagnostics": "filtered_logs", "markers": "recorder"}
        if self.pawns:
            descriptions["motion"] = "possessed_pawn_camera"
        if "network" in m:
            descriptions.update(peers="replicated_pawn_roots",peer_input="local_action_changes",
                                keys="per_player_buttons_axes")
        if "adapters" in self.excluded or "adapters" in m["counts"] or "adapters" in m.get("gaps", {}):
            descriptions["adapters"] = "project_capabilities"
        if m.get("presentation") == "nearby_world_and_tracked":
            descriptions.update(visuals="component_hints",fx="nearby_and_tracked")
        if self.policy:
            descriptions.update(adapters="project_capabilities", visuals="component_hints",
                                peers="replicated_pawn_roots", peer_input="local_action_changes")
        result = dict(id=m["id"], mode=m["mode"], drops=m["drops"], rows=[], **self.warning(True))
        if self.recovery:
            for track in sorted(m["counts"].keys() | m.get("gaps", {}).keys() | {b["track"] for b in self.blocks}):
                descriptions.setdefault(track, "recorded")
        elif cursor:
            raise ValueError("coverage cursor requires --sources")
        self.add_action_conflicts(result)
        if self.at_most():
            result["drops_at_most"] = True
        if self.ended_early():
            result["ended_early"] = self.ended_early()
        if self.excluded:
            result["drop_scope"] = "visible_tracks"
        full = m.get("capture_detail", m["mode"]) == "Full"
        for track, scope in descriptions.items():
            row = {"track": track}
            if self.recovery and track in self.excluded:
                continue
            if track in result.get("action_name_conflicts", {}):
                row["action_name_conflicts"] = result["action_name_conflicts"][track]
            if track == "adapters":
                row["source"] = "adapter"
            if track in self.excluded:
                row["status"] = "excluded"
            elif self.policy.get(track) == "off":
                row.update(status="disabled", reason="custom")
            elif self.policy.get(track) == "unavailable":
                row.update(status="unavailable", reason="context")
            elif not current and track in ("keys","state","actors","aim","environment","gas"):
                row["status"] = "unsupported"
            elif (track == "visuals" and not full and not self.policy) or (track == "keys" and not m.get("viewport_keys")) or (
                    not current and track in ("anim", "fx") and not full):
                row["status"] = "disabled"
            else:
                if self.policy:
                    row["detail"] = self.policy[track]
                    if track == "environment" and self.policy[track] == "basic":
                        row["overlaps"] = "disabled (custom)"
                if track in ("keys", "actions") and track in m.get("input_transitions", []):
                    row["partial"] = "focus or settings changed"
                count = m["counts"].get(track, 0)
                if track == "motion" and self.pawns:
                    count = m.get("motion_samples")
                    if type(count) is not int or not 0 <= count <= m["counts"].get(track, 0):
                        raise ValueError("invalid motion sample count")
                lost = m.get("gaps", {}).get(track, 0)
                row.update(status="loss" if lost else "observed" if count else "unobserved",
                           scope=scope, count=count)
                multiplayer = "network" in m or m["counts"].get("peers")
                if not self.recovery and track == "motion" and current and not (count or lost or multiplayer):
                    row["reason"] = self.no_motion()
                if lost:
                    row["lost"] = lost
                    if self.at_most(track):
                        row["lost_at_most"] = True
                    if window := self.loss_window(track):
                        row.update(loss_reason=window["reason"], first_loss_s=round(window["first"], 4),
                                   last_loss_s=round(window["last"], 4))
            if self.recovery:
                if window := self.loss_window(track):
                    row["gap_intervals_s"] = window.get("ranges", [[window["first"], window["last"]]])
            result["rows"].append(row)
        if self.recovery:
            items, result["rows"] = result["rows"], []
            tag = hashlib.sha256(compact([m["id"], self.share["revision"], sorted(self.excluded), "coverage"]).encode()).hexdigest()[:12]
            if cursor and not re.fullmatch(tag + r"-[0-9]{1,2}", cursor):
                raise ValueError("expired or mismatched cursor")
            start = int(cursor.split("-")[1]) if cursor else 0
            if cursor and start >= len(items):
                raise ValueError("invalid coverage cursor")
            for i in range(start, len(items)):
                result["next"] = f"{tag}-{i}"
                page = [*result["rows"], items[i]]
                # Reserve the two observation fields (time and event ID) before
                # accessing payloads. Earlier pages require no re-decode.
                while not fits(dict(result, rows=page), 2048 - 80 * len(page)):
                    if result["rows"]:
                        return self.coverage_observations(result, True)
                    if not self.trim_conflict(result):
                        raise ValueError("oversize coverage row")
                result["rows"] = page
            return self.coverage_observations(result, False)
        # The track row shares its notice with the header. Shorten both together.
        while "action_name_conflicts" in result and not fits(result) and self.trim_conflict(result):
            pass
        return result

    def coverage_observations(self, result, more):
        if not more:
            result.pop("next", None)
        for row in result["rows"]:
            track = row["track"]
            latest, counts = self.observations(track)
            row["last_observed_s"] = None
            if track in latest:
                row["last_observed_s"] = latest[track][0]
                row["last_event"] = "e" + str(latest[track][1])
            if track == "objects" and "markers" in self.excluded and "count" in row:
                row["count"] = counts.get(track, 0)
                if not row["count"] and row["status"] == "observed":
                    row["status"] = "unobserved"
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
        motion_loss = []
        if self.recovery:
            # Without uninterrupted evidence do not carry state into a later inference.
            for name in allowed & self.info.get("gaps", {}).keys():
                gap = self.loss_window(name)
                motion_loss.extend(gap.get("ranges", [[gap["first"], gap["last"]]]))
        elif "motion" in allowed and self.info.get("gaps", {}).get("motion"):
            # Legacy clips may have a count but no reliable time bounds.
            window = self.loss_window("motion") or {"first":0, "last":self.info["duration"]}
            motion_loss = window.get("ranges", [(window["first"], window["last"])])
        last = stall = None
        moving = flagged = False
        animations = []
        wheel = None
        possession = None
        prior_time = None
        for _, row in self.rows(query):
            t, event = row["t"], row["event"].lower()
            track, data = row["track"], row.get("data", {})
            if self.recovery and prior_time is not None and any(
                    prior_time <= end and t >= start for start, end in motion_loss):
                if wheel:
                    yield 0, wheel
                if columns:
                    yield 0, dict(t=round(origin,3), views=columns)
                snapshots.clear()
                animations.clear()
                columns = {}
                last = stall = wheel = previous = None
                moving = flagged = False
            prior_time = t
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
                if "pos" in row:
                    columns.setdefault(peer,{"offset_ms":round((t-origin)*1000,1)})[row["action"]]=[
                        round(x,1) for x in row["pos"]]
                continue
            if track=="keys" and row.get("WorldId"):
                if (not requested or row["source"] in requested) and event in ("down","up","axis"):
                    yield 0,dict(out,peer=row["source"],key=row.get("key"),**(
                        {"value":row.get("value")} if event=="axis" else {}))
                continue
            if track=="peer_input":
                if not requested or row["source"] in requested:
                    yield 0,dict(out,peer=row["source"],action=row["action"],value=row.get("value"))
                continue
            if track == "motion" and event == "sample":
                pos = row.get("pos")
                if pos is None:
                    last = stall = None
                    continue
                if last and any(last["t"] <= end and t >= start for start, end in motion_loss):
                    last = stall = None
                if last and ("velocity" not in row or "velocity" not in last or
                             (self.pawns and "sim" in row and "sim" in last and row["sim"] <= last["sim"])):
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
                # A named reset ends that action only, so it reads like its release below.
                if event == "reset" and not row.get("action"):
                    moving = False
                values = row.get("held", {}) if event=="baseline" else {
                    row.get("action",""):[] if event=="reset" else row.get("value",[])}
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
                fields = data.get("fields")
                if data["status"] == "ok" and not data.get("truncated") and isinstance(fields, dict):
                    if prior:
                        adjacent = (prior[2] is None and end_tick is None) or (
                            prior[2] is not None and end_tick is not None and prior[2]+1 == row["tick"])
                        if prior[0] != data["generation"] or not adjacent:
                            point["discontinuity"] = True
                        elif compact(prior[1]) != compact(fields):
                            point["before"] = prior[1]
                    if len(snapshots) >= 512:
                        snapshots.clear()
                    if not data.get("clipped"):
                        snapshots[key] = data["generation"], fields, end_tick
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
        result = dict(id=args.id, drops=self.info["drops"], rows=[], **self.warning())
        if self.recovery and "save" in (args.at, args.around):
            self.anchor("save")
        if self.at_most():
            result["drops_at_most"] = True
        if self.excluded:
            result["drop_scope"] = "visible_tracks"
        if self.policy:
            requested = {"diagnostics"} if args.severity else names(args.tracks)
            if requested & self.excluded:
                raise ValueError("track unavailable")
            if args.object and not requested:
                requested = {"objects"}
            missing = self.omissions(requested)
            if missing:
                result["unavailable"] = missing
                if requested == missing.keys():
                    result["status"] = "unavailable"
                    return result
        if args.operation == "summarize":
            result["inferences"] = "candidates"
        if args.operation == "inspect":
            result["anchor"] = args.event
        if args.operation in ("read", "summarize"):
            selected = {"diagnostics"} if args.severity else names(args.tracks)
            self.add_action_conflicts(result, selected or ({"objects"} if args.object else None))
            # Reserve space for at least one fragment and its continuation cursor.
            while not fits(result, 800) and self.trim_conflict(result):
                pass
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
                if fits(row, 1580) and fits(dict(result, rows=[row], next="x"*32)):
                    yield group, row
                else:
                    raw = compact(row)
                    width = 160 if self.recovery or result.get("unavailable") or result.get("action_name_conflicts") else 520
                    for i in range(0, len(raw), width):
                        yield group, dict(seq=row.get("seq"), offset=i, fragment=raw[i:i+width], more=i+width < len(raw))
        rows = result["rows"]
        for group, items in itertools.groupby(pieces(), key=lambda item: item[0]):
            for i, (_, row) in enumerate(items):
                if group == resume and i < offset:
                    continue
                result["next"] = f"{tag}-{group}-{i}"
                if len(rows) == args.limit or not fits(dict(result, rows=[*rows, row])):
                    if not rows:
                        raise ValueError("oversize clip response")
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
                entries.append((-clip.saved.timestamp(), key, clip.saved_local, bool(clip.recovery)))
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
        for _, key, stamp, recovered in entries[:15]:
            item = dict(id=key, recovered=stamp, ended_early="interrupted") if recovered else dict(id=key, saved=stamp)
            if result["rows"] and not fits(dict(result, rows=[*result["rows"], item], next=key)):
                break
            result["rows"].append(item)
        if len(entries) > len(result["rows"]):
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
        if not args.build and not clip.recovery:
            clip.legacy_input()
        return clip.show(args.build, args.multiplayer)
    if args.operation == "impact":
        return clip.impact(args)
    if args.operation == "coverage":
        if args.sources:
            return clip.source_coverage(args)
        return clip.coverage(args.cursor)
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
