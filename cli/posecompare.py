# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Offline comparison of two finalized-pose takes or saved plan receipts."""
import json
import math
from pathlib import Path


def register(sub):
    parser = sub.add_parser("pose-compare", help="compare two saved pose takes (plan receipt JSON or bare pose object)")
    parser.add_argument("first", type=Path)
    parser.add_argument("second", type=Path)


def _load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read pose take {path}: {exc}") from exc


def _pose(doc):
    if not isinstance(doc, dict):
        raise ValueError("pose take must be a JSON object")
    pose = doc.get("pose", doc)
    if not isinstance(pose, dict) or not isinstance(pose.get("points"), list):
        raise ValueError("no pose observation in take")
    return pose


def _dist(a, b):
    return round(math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b))), 2)


def _coverage(pose):
    return {k: pose[k] for k in ("status", "samples", "skipped", "max_gap_ms") if k in pose}


def take_warnings(a, b):
    """Differences that make excursion or step values misleading. Keeps `comparable` unchanged."""
    out = []
    spans = [take["last_ms"] - take["first_ms"] for take in (a, b)
             if "last_ms" in take and "first_ms" in take]
    if len(spans) == 2 and abs(spans[0] - spans[1]) > max(100, .1 * max(spans)):
        out.append(f"observed time differs ({spans[0]} vs {spans[1]} ms), so excursion is not like for like")
    gaps = [take.get("max_gap_ms") or 0 for take in (a, b)]
    if max(gaps) > 50 or max(gaps) > 2 * max(1, min(gaps)):
        out.append(f"sampling gaps differ or are long ({gaps[0]} vs {gaps[1]} ms), so step_cm is unreliable")
    first = [{p["name"]: p["first_cm"] for p in take["points"] if "first_cm" in p} for take in (a, b)]
    moved = {n: _dist(first[0][n], first[1][n]) for n in first[0] if n in first[1]}
    moved = {n: d for n, d in moved.items() if d > 5}
    if moved:
        out.append(f"start pose differs {json.dumps(moved)} cm")
    return out


def _montage(doc):
    """(True, first sequence of the first montage start) for a full receipt with art."""
    art = doc.get("art")
    if not isinstance(art, dict):
        return False, None
    return True, next((e.get("first_sequence") for e in art.get("events", [])
                       if e.get("event") == "montage_start"), None)


def compare(a_doc, b_doc):
    a, b = _pose(a_doc), _pose(b_doc)
    warnings = []
    comparable = True
    if a.get("space") != b.get("space"):
        warnings.append(f"space changed ({a.get('space')} vs {b.get('space')})")
        comparable = False
    if a.get("mesh") != b.get("mesh"):
        warnings.append("mesh asset changed between takes")
        comparable = False
    if a.get("subject") != b.get("subject"):
        warnings.append(f"subject pawn changed ({a.get('subject')} vs {b.get('subject')})")
    if a.get("scale") != b.get("scale"):
        warnings.append(f"mesh scale changed ({a.get('scale')} vs {b.get('scale')})")
    for label, take in (("first", a), ("second", b)):
        if take.get("binding_lost"):
            warnings.append(f"binding_lost in {label} take")
            comparable = False
        if take.get("status") != "observed":
            warnings.append(f"{label} pose status is {take.get('status')}")
        if not take.get("samples"):
            comparable = False
    ap = {p["name"]: p for p in a["points"] if isinstance(p, dict) and "name" in p}
    bp = {p["name"]: p for p in b["points"] if isinstance(p, dict) and "name" in p}
    only_a, only_b = [n for n in ap if n not in bp], [n for n in bp if n not in ap]
    if only_a or only_b:
        warnings.append(f"landmarks differ (missing in second: {only_a or 'none'}; only in second: {only_b or 'none'})")

    rows = []
    for name, pa in ap.items():
        pb = bp.get(name)
        if pb is None or any(k not in pa or k not in pb for k in ("peak_cm", "excursion_cm", "peak_ms", "step_cm")):
            continue
        rows.append({
            "name": name,
            "kind": pa.get("kind"),
            "excursion_cm": [pa["excursion_cm"], pb["excursion_cm"]],
            "excursion_delta_cm": round(pb["excursion_cm"] - pa["excursion_cm"], 2),
            "peak_shift_cm": _dist(pa["peak_cm"], pb["peak_cm"]),
            "peak_ms": [pa["peak_ms"], pb["peak_ms"]],
            "step_cm": [pa["step_cm"], pb["step_cm"]],
        })
    if not rows:
        warnings.append("no shared landmarks")
        comparable = False
    warnings += take_warnings(a, b)
    (art_a, montage_a), (art_b, montage_b) = _montage(a_doc), _montage(b_doc)
    if art_a and art_b and montage_a != montage_b:
        warnings.append(f"first montage differs ({montage_a or 'none'} vs {montage_b or 'none'})")

    result = {
        "space": a.get("space"),
        "comparable": comparable,
        "warnings": warnings,
        "coverage": {"first": _coverage(a), "second": _coverage(b)},
        "points": rows,
    }
    att_a, att_b = a.get("attachment"), b.get("attachment")
    if bool(att_a) != bool(att_b):
        warnings.append("attachment summary present in only one take")
    elif att_a and att_b:
        if att_a.get("component") != att_b.get("component") or att_a.get("relative_to") != att_b.get("relative_to"):
            warnings.append("attachment binding changed between takes")
        result["attachment"] = {
            "min_cm": [att_a["min_cm"], att_b["min_cm"]],
            "max_cm": [att_a["max_cm"], att_b["max_cm"]],
            "max_delta_cm": round(att_b["max_cm"] - att_a["max_cm"], 2),
            "end_cm": [att_a["end_cm"], att_b["end_cm"]],
            "peak_ms": [att_a["peak_ms"], att_b["peak_ms"]],
            "peak_offset_shift_cm": _dist(att_a["peak_offset_cm"], att_b["peak_offset_cm"]),
        }
    return result


def compare_files(first, second):
    return compare(_load(first), _load(second))
