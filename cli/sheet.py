# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Local 2x2 PNG sheets and Step 5 comparison sheets via Windows GDI+. No external programs or image packages."""
import ctypes as c
from contextlib import contextmanager
import json
import math
import operator
import os
from pathlib import Path
import re
import struct
import uuid


PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
MAX_TILES = 4
MIN_CROP_SPAN = 0.02
MIN_CROP_PX = 4
SIM_DRIFT_WARN_MS = 17.0
LABEL_H = 26      # one 16 px line
MIN_TILE = 200    # room for a label, and the size below which small crops get hard to read
MAX_EDGE = 1568   # long-edge limit of the smaller image tier
NARROW_CROP = "crop under 200 px, capture wider or crop less"
INPUT = {"key", "inputs", "do", "mouse", "stroke", "traverse"}
AUTO_PAD = .08           # of the box, on each side
AUTO_MAX_AREA = .8       # a larger crop saves too little to be worth losing the frame
FX_BOUNDS_LIMIT = 4      # times the player box. Niagara bounds can be a large fixed box


class Startup(c.Structure):
    _fields_ = [("version", c.c_uint), ("callback", c.c_void_p),
                ("no_thread", c.c_int), ("no_codecs", c.c_int)]


def register(sub):
    p = sub.add_parser("sheet-compare", help="build an offline side-by-side comparison sheet from saved PNGs or plan receipts")
    p.add_argument("--a", nargs="+", required=True, metavar="PATH", help="one or two PNGs, or one plan receipt JSON with 1-2 shots")
    p.add_argument("--b", nargs="+", required=True, metavar="PATH", help="one or two PNGs, or one plan receipt JSON with 1-2 shots")
    p.add_argument("--output", type=Path, required=True, help="new output .png path")
    p.add_argument("--crop", help="fixed normalized rectangle left,top,right,bottom in 0..1")
    p.add_argument("--context", action="store_true", help="include full uncropped context row (requires --crop and 1 frame per take)")
    p.add_argument("--label-a", default="A")
    p.add_argument("--label-b", default="B")
    p.add_argument("--tile-width", type=int, default=640,
                   help="maximum tile width in pixels (320..1280); tiles fit their content and are never enlarged")


def validate_frames(frames):
    for row in frames:
        path = Path(row["path"])
        if (not re.fullmatch(r"[A-Za-z]:", path.drive) or not path.is_absolute()
                or path.parts[-4:-1] != ("Saved", "PawnWire", "Shots")
                or not re.fullmatch(r"[a-fA-F0-9]{32}\.png", path.name)):
            raise ValueError("unexpected capture path")


def parse_crop(value):
    if value is None:
        return None
    if isinstance(value, (tuple, list)):
        parts = value
    else:
        raw = str(value).split(",")
        if len(raw) != 4:
            raise ValueError("--crop requires left,top,right,bottom in 0..1")
        try:
            parts = [float(x.strip()) for x in raw]
        except ValueError:
            raise ValueError("--crop requires four numeric coordinates in 0..1") from None
    if len(parts) != 4 or any(not math.isfinite(float(v)) for v in parts):
        raise ValueError("--crop requires four finite numbers in 0..1")
    left, top, right, bottom = (float(v) for v in parts)
    if not (0.0 <= left < right <= 1.0 and 0.0 <= top < bottom <= 1.0):
        raise ValueError("--crop requires 0 <= left < right <= 1 and 0 <= top < bottom <= 1")
    if (right - left) < MIN_CROP_SPAN or (bottom - top) < MIN_CROP_SPAN:
        raise ValueError(f"--crop region too small (minimum span {MIN_CROP_SPAN})")
    return (round(left, 6), round(top, 6), round(right, 6), round(bottom, 6))


def crop_rect(width, height, crop):
    if width <= 0 or height <= 0:
        raise ValueError("image dimensions must be positive")
    if crop is None:
        return (0, 0, int(width), int(height))
    left, top, right, bottom = crop
    sx = max(0, min(width - 1, round(left * width)))
    sy = max(0, min(height - 1, round(top * height)))
    ex = max(sx, min(width, round(right * width)))
    ey = max(sy, min(height, round(bottom * height)))
    sw, sh = ex - sx, ey - sy
    if sw < MIN_CROP_PX or sh < MIN_CROP_PX:
        raise ValueError(f"unusable crop region ({sw}x{sh} px from {width}x{height}; minimum {MIN_CROP_PX}px)")
    return (int(sx), int(sy), int(sw), int(sh))


def _bounds(value):
    if (isinstance(value, list) and len(value) == 4 and all(_finite(v) for v in value)
            and value[2] > value[0] and value[3] > value[1]):
        return tuple(value)
    return None


def _area(box):
    return (box[2] - box[0]) * (box[3] - box[1])


def auto_crop(frames, width):
    """One crop around the player and effects of every shot, so that tiles show the same area.

    Returns (crop, note). The crop is None when the full frame should be used.
    """
    boxes, notes = [], []
    for row in frames:
        player = _bounds(row.get("subject_bounds"))
        boxes.append(player)
        for effect in map(_bounds, row.get("fx_bounds") or []):
            if effect and player and _area(effect) > FX_BOUNDS_LIMIT * _area(player):
                notes = ["fx_bounds_ignored, the effect may be cut off"]
            else:
                boxes.append(effect)
    seen = [(max(0, b[0]), max(0, b[1]), min(1, b[2]), min(1, b[3])) for b in boxes if b]
    seen = [b for b in seen if b[2] > b[0] and b[3] > b[1]]
    if not seen:
        return None, "; ".join(notes + ["no bounds in view, full frame"])
    left, top = min(b[0] for b in seen), min(b[1] for b in seen)
    right, bottom = max(b[2] for b in seen), max(b[3] for b in seen)
    dx, dy = AUTO_PAD * (right - left), AUTO_PAD * (bottom - top)
    left, top, right, bottom = max(0, left - dx), max(0, top - dy), min(1, right + dx), min(1, bottom + dy)

    def widen(low, high, need):
        need = min(1, need)
        if high - low >= need:
            return low, high
        low = max(0, min(1 - need, (low + high - need) / 2))
        return low, low + need

    left, right = widen(left, right, MIN_TILE / width)
    top, bottom = widen(top, bottom, MIN_CROP_SPAN)
    if _area((left, top, right, bottom)) > AUTO_MAX_AREA:
        return None, "; ".join(notes + ["bounds cover over 80% of the frame, full frame"])
    return parse_crop((left, top, right, bottom)), "; ".join(notes) or None


def png_info(path):
    p = Path(path)
    if p.suffix.lower() != ".png" or not p.is_file():
        raise ValueError(f"missing or non-PNG file: {p}")
    size = p.stat().st_size
    if size < 24:
        raise ValueError(f"truncated PNG file: {p}")
    with p.open("rb") as f:
        header = f.read(24)
    if header[:8] != PNG_MAGIC or header[12:16] != b"IHDR":
        raise ValueError(f"invalid PNG header: {p}")
    width, height = struct.unpack(">II", header[16:24])
    if width <= 0 or height <= 0:
        raise ValueError(f"invalid PNG dimensions ({width}x{height}): {p}")
    return dict(path=str(p.resolve()), width=int(width), height=int(height), bytes=int(size))


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _clock_offset(row, anchor=None):
    if anchor and _finite(row.get("sim_s")) and _finite(anchor.get("sim_s")):
        delta = (row["sim_s"] - anchor["sim_s"]) * 1000.0
        return f"sim {delta:+.0f}ms", "sim_s", round(delta, 1)
    if anchor and _finite(row.get("ms")) and _finite(anchor.get("ms")):
        delta = row["ms"] - anchor["ms"]
        return f"wall {delta:+.0f}ms", "wall_ms", round(delta, 1)
    if _finite(row.get("offset_ms")):
        clock = str(row.get("clock") or "unknown")[:16]
        return f"{clock} {row['offset_ms']:+.0f}ms", clock, round(float(row["offset_ms"]), 1)
    if row.get("utc"):
        return str(row["utc"])[:24], "utc", None
    return "unaligned", "unaligned", None


def image_tokens(width, height):
    """Claude's published rule. An estimate for other providers."""
    return math.ceil(width / 28) * math.ceil(height / 28)


def native_layout(boxes, roles, cols, limit):
    """Fit tiles to their content. Shrinks when needed, never enlarges."""
    cols = min(cols, len(boxes))
    limit = min(limit, MAX_EDGE // cols)
    crops = [min(w, limit) for (w, _), role in zip(boxes, roles) if role != "context"]
    tile = max(MIN_TILE, *crops)
    drawn = []
    for w, h in boxes:
        scale = min(1.0, tile / w)
        drawn.append((max(1, round(w * scale)), max(1, round(h * scale))))
    rows = [max(h for _, h in drawn[i:i + cols]) + LABEL_H for i in range(0, len(drawn), cols)]
    return dict(cols=cols, tile=tile, rows=rows, drawn=drawn, width=tile * cols, height=sum(rows))


def _layout(tiles, cols, limit):
    return native_layout([tile["source_box"][2:4] for tile in tiles], [tile["role"] for tile in tiles], cols, limit)


def _short_time(text, clock):
    # A full UTC stamp cannot fit a small tile. The time of day still tells frames apart.
    return text.split("T", 1)[-1] if clock == "utc" else text


def _fit_label(api, g, font, index, name, when, width):
    """Cut the name, never the time."""
    layout, box = (c.c_float * 4)(0, 0, 10000, 100), (c.c_float * 4)()
    while True:
        text = " ".join(part for part in (str(index), name, when) if part)
        if not name:
            return text
        status = api.GdipMeasureString(g, text, -1, font, layout, None, box, None, None)
        if status:
            raise OSError(f"GDI+ status {status}")
        if box[2] <= width:
            return text
        name = name[:-1].rstrip()


def _render(temp, layout, tiles, crop_box):
    with drawing(temp, layout["width"], layout["height"], 0xff15191e) as (api, g, font, brush, create, check):
        _bind_gdi_crop_funcs(api)
        loaded = {}
        for i, tile in enumerate(tiles):
            sp = tile["source_path"]
            img = loaded.get(sp)
            if img is None:
                img = create(api.GdipLoadImageFromFile, api.GdipDisposeImage, sp)
                loaded[sp] = img
            row = i // layout["cols"]
            text = tile["label"]
            if "short" in tile:
                text = tile["drawn"] = _fit_label(api, g, font, tile["index"], *tile.pop("short"), layout["tile"] - 16)
            _draw_tile(api, g, img, layout["tile"] * (i % layout["cols"]), sum(layout["rows"][:row]),
                       layout["tile"], layout["rows"][row], layout.get("pad", LABEL_H),
                       tuple(tile["source_box"]), border_crop=crop_box if tile["role"] == "context" else None,
                       label=text, font=font, brush=brush)


def _draw_tile(api, g, img, x, y, tile_w, tile_h, pad_bottom, src_box, border_crop=None, label="", font=None, brush=None):
    sx, sy, sw, sh = src_box
    avail_h = max(1, tile_h - pad_bottom)
    scale = min(1.0, tile_w / sw, avail_h / sh)
    dw = max(1, round(sw * scale))
    dh = max(1, round(sh * scale))
    dx = x + (tile_w - dw) // 2
    dy = y + (avail_h - dh) // 2
    status = api.GdipDrawImageRectRectI(g, img, dx, dy, dw, dh, sx, sy, sw, sh, 2, None, None, None)
    if status:
        raise OSError(f"GDI+ status {status}")
    if border_crop is not None:
        left, top, right, bottom = border_crop
        rx = dx + round(left * dw)
        ry = dy + round(top * dh)
        rw = max(1, round((right - left) * dw))
        rh = max(1, round((bottom - top) * dh))
        pen = c.c_void_p()
        if api.GdipCreatePen1(0xfff5b942, c.c_float(2.0), 2, c.byref(pen)):
            raise OSError("GDI+ CreatePen1 failed")
        try:
            api.GdipSetPenDashStyle(pen, 1)
            if api.GdipDrawRectangleI(g, pen, rx, ry, rw, rh):
                raise OSError("GDI+ DrawRectangleI failed")
        finally:
            api.GdipDeletePen(pen)
    if label and font is not None and brush is not None:
        rect = (c.c_float * 4)(x + 8, y + avail_h + 3, tile_w - 16, pad_bottom - 4)
        status = api.GdipDrawString(g, label, -1, font, rect, None, brush)
        if status:
            raise OSError(f"GDI+ status {status}")


def _validate_tile_width(tile_width):
    if not isinstance(tile_width, int) or isinstance(tile_width, bool) or not 320 <= tile_width <= 1280:
        raise ValueError("--tile-width must be an integer between 320 and 1280")
    return tile_width


def compose_detailed(frames, folder=None, *, crop=None, context=False, tile_width=800,
                     allow_external=False, output=None, anchor=None, cols=2, rows_count=2,
                     legacy_labels=False, max_tiles=MAX_TILES):
    if not frames:
        raise ValueError("at least one frame is required")
    auto, crop_note = crop == "auto", None
    crop_box = None if auto else parse_crop(crop)
    if context and crop_box is None and not auto:
        raise ValueError("--context requires --crop")
    tile_w = _validate_tile_width(tile_width)
    if not allow_external:
        validate_frames(frames)
    if auto:
        crop_box, crop_note = auto_crop(frames, min(png_info(row["path"])["width"] for row in frames))
        context = context and crop_box is not None    # Context of a full frame would repeat it.
    plain = legacy_labels and crop_box is None and not context
    # Fixed tiles only when a shot fills one. Smaller shots get tiles that fit them.
    legacy = plain and any(png_info(row["path"])["width"] >= tile_w for row in frames)
    if context and len(frames) + 1 > max_tiles:
        raise ValueError(f"--context with {len(frames)} frames exceeds {MAX_TILES}-tile sheet limit")
    if not context and len(frames) > max_tiles:
        raise ValueError(f"{len(frames)} frames exceeds {max_tiles}-tile sheet limit")

    plan_tiles = []
    if context:
        plan_tiles.append((frames[0], True))
    for frame in frames:
        plan_tiles.append((frame, False))

    if len(plan_tiles) > cols * rows_count:
        raise ValueError(f"{len(plan_tiles)} tiles do not fit in {cols}x{rows_count} grid")

    resolved = []
    seen_paths = {}
    warnings = []
    dims = set()
    ref = anchor if anchor is not None else frames[0]
    clocks = set()

    for idx, (row, is_ctx) in enumerate(plan_tiles, 1):
        p = str(row["path"])
        info = seen_paths.get(p)
        if info is None:
            info = png_info(p)
            seen_paths[p] = info
        w, h = info["width"], info["height"]
        if row.get("width") and row.get("height") and (row["width"], row["height"]) != (w, h):
            warnings.append(f"tile {idx} metadata size {row['width']}x{row['height']} differs from PNG {w}x{h}")
        dims.add((w, h))
        src_box = (0, 0, w, h) if is_ctx else crop_rect(w, h, crop_box)
        off_text, clock_kind, off_ms = _clock_offset(row, ref)
        clocks.add(clock_kind)
        if plain:
            # A plan shot that followed an input shows the time from that press, not the time of day.
            anchored = anchor and clock_kind in ("sim_s", "wall_ms")
            when = off_text if anchored else row.get("utc", "")
            name = str(row.get("label", ""))[:48]
        if legacy:
            step = f"step {row.get('step', idx)}"    # An unlabelled shot is named by its step already.
            label = f"{idx}   {name}   {step}   {when}" if name != step else f"{idx}   {step}   {when}"
            short = {}
        elif plain:
            when = str(when or "")
            label = " ".join(part for part in (str(idx), name, when) if part)
            short = dict(short=(name, when if anchored else _short_time(when, "utc")))
        else:
            tag = "[ctx]" if is_ctx else ("[crop]" if crop_box else "[full]")
            base = str(row.get("display_label") or row.get("label") or f"f{idx}")[:28]
            label = f"{idx} {tag} {base}  {off_text}"
            short = dict(short=(base, _short_time(off_text, clock_kind)))
        resolved.append(dict(
            short,
            index=idx,
            role="context" if is_ctx else ("crop" if crop_box else "full"),
            label=label,
            source_path=info["path"],
            source_size=[w, h],
            source_box=list(src_box),
            clock=clock_kind,
            offset_ms=off_ms,
            step=row.get("step"),
        ))

    if len(dims) > 1:
        warnings.append("source image dimensions differ across tiles")
    if any(tile["role"] == "crop" and tile["source_box"][2] < MIN_TILE for tile in resolved):
        warnings.append(NARROW_CROP)
    if "unaligned" in clocks:
        warnings.append("one or more tiles lack timing metadata for offset alignment")
    elif "utc" in clocks and "sim_s" not in clocks and "wall_ms" not in clocks:
        warnings.append("alignment uses UTC timestamps only (not simulation time)")
    elif "wall_ms" in clocks and "sim_s" not in clocks:
        warnings.append("alignment uses wall-clock ms only (not simulation time)")

    if output is not None:
        final = Path(output).absolute()
        if final.suffix.lower() != ".png" or os.path.lexists(final):
            raise ValueError("--output requires a new .png file")
        final.parent.mkdir(parents=True, exist_ok=True)
        temp = final.with_name(uuid.uuid4().hex + ".png")
    else:
        if folder is None:
            raise ValueError("output folder is required")
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        final = (folder / (uuid.uuid4().hex + ".png")).absolute()
        temp = final

    if legacy:
        # Ordinary case sheets keep fixed tiles, without rows or columns that would hold nothing.
        used = min(cols, len(resolved))
        rows = [round(tile_w * 480 / 800)] * math.ceil(len(resolved) / used)
        layout = dict(cols=used, tile=tile_w, rows=rows, pad=30, width=tile_w * used, height=sum(rows))
    else:
        layout = _layout(resolved, cols, tile_w)
    try:
        _render(temp, layout, resolved, crop_box)
        if temp != final:
            with final.open("xb") as dst:
                dst.write(temp.read_bytes())
    finally:
        if temp != final:
            temp.unlink(missing_ok=True)

    source_bytes = sum(info["bytes"] for info in seen_paths.values())
    if "sim_s" in clocks and len(clocks) == 1:
        alignment = "sim_s_delta"
    elif "wall_ms" in clocks and not (clocks - {"wall_ms"}):
        alignment = "wall_ms_delta"
    elif "sim_s" in clocks or "wall_ms" in clocks:
        alignment = "mixed_clocks"
    else:
        alignment = "unaligned"

    return dict(
        sheet=str(final),
        width=layout["width"],
        height=layout["height"],
        image_tokens=image_tokens(layout["width"], layout["height"]),
        bytes=final.stat().st_size,
        source_bytes=source_bytes,
        crop=list(crop_box) if crop_box else None,
        crop_note=crop_note,
        context=bool(context),
        clock="sim_s" if alignment == "sim_s_delta" else ("wall_ms" if alignment == "wall_ms_delta" else ("mixed" if alignment == "mixed_clocks" else "unaligned")),
        alignment=alignment,
        tiles=resolved,
        warnings=warnings,
        crop_scope="model_input_only",
        retained_originals=True,
    )


def compose(frames, folder, *, crop=None, context=False, tile_width=800, anchor=None):
    meta = compose_detailed(frames, folder, crop=crop, context=context,
                            tile_width=tile_width, anchor=anchor, legacy_labels=True)
    return meta["sheet"]


def compose_grid(frames, folder, *, anchor=None):
    """Five to nine pictures on one sheet, three to a row."""
    return compose_detailed(frames, folder, tile_width=MAX_EDGE // 3, anchor=anchor, cols=3, rows_count=3,
                            legacy_labels=True, max_tiles=9)["sheet"]


# Two pictures show the same when no pixel moved by more than the first in any colour, and no 8x8 block moved by
# more than the second on average. The first allows the noise of a still scene; the second catches a faint change.
SAME_PIXEL = 12
SAME_BLOCK = 1.5


class _Locked(c.Structure):
    _fields_ = [("width", c.c_uint), ("height", c.c_uint), ("stride", c.c_int), ("format", c.c_int),
                ("scan0", c.c_void_p), ("reserved", c.c_void_p)]


def pixels(path):
    """(width, height, BGRA bytes) of a PNG."""
    info = png_info(path)
    width, height = info["width"], info["height"]
    api = c.WinDLL("gdiplus.dll", winmode=0x800)
    token, image = c.c_void_p(), c.c_void_p()
    if api.GdiplusStartup(c.byref(token), c.byref(Startup(1, None, 0, 1)), None):
        raise OSError("GDI+ did not start")
    try:
        if api.GdipLoadImageFromFile(info["path"], c.byref(image)):
            raise ValueError(f"cannot read {path}")
        try:
            area, data = (c.c_int * 4)(0, 0, width, height), _Locked()
            if api.GdipBitmapLockBits(image, area, 1, 0x26200A, c.byref(data)):
                raise ValueError(f"cannot read the pixels of {path}")
            try:
                return width, height, c.string_at(data.scan0, data.stride * height)
            finally:
                api.GdipBitmapUnlockBits(image, c.byref(data))
        finally:
            api.GdipDisposeImage(image)
    finally:
        api.GdiplusShutdown(token)


def same_picture(first, second):
    """Whether two PNGs show the same. Strict: a small change that can be seen is a change."""
    width, height, a = pixels(first)
    other_width, other_height, b = pixels(second)
    if (width, height) != (other_width, other_height):
        return False
    if a == b:
        return True
    stride = width * 4
    for top in range(0, height, 8):
        rows = range(top, min(top + 8, height))
        totals = [[0] * len(range(0, width, 8)) for _ in range(3)]
        for y in rows:
            one, two = a[y * stride:(y + 1) * stride], b[y * stride:(y + 1) * stride]
            if one == two:
                continue
            if max(map(abs, map(operator.sub, one, two))) > SAME_PIXEL:
                return False
            for colour, sums in enumerate(totals):
                for block, x in enumerate(range(colour, stride, 32)):
                    sums[block] += sum(one[x:x + 32:4]) - sum(two[x:x + 32:4])
        for sums in totals:
            for block, total in enumerate(sums):
                if abs(total) > SAME_BLOCK * len(rows) * min(8, width - 8 * block):
                    return False
    return True


def input_anchor(rows, shot):
    """The last input before the shot, so two takes show the same moment after it."""
    before = rows[:rows.index(shot)]
    row = next((r for r in reversed(before) if r.get("cmd") in INPUT and _finite(r.get("sim_s"))), None)
    # A row's sim_s is when its step ended. The art timeline counts from the press, and so does this.
    return dict(row, sim_s=row["press_sim_s"]) if row and _finite(row.get("press_sim_s")) else row


def _load_take(paths, default_label):
    if not paths:
        raise ValueError(f"take {default_label} requires at least one PNG or receipt JSON")
    frames = []
    meta = {}
    anchor = None    # PNG inputs carry no timing, so there is nothing to anchor or warn about.
    missing_input = False
    for raw in paths:
        p = Path(raw)
        if not p.is_file():
            raise ValueError(f"missing input file: {p}")
        if p.suffix.lower() == ".json":
            if len(paths) != 1:
                raise ValueError(f"take {default_label}: pass either one receipt JSON or 1-2 PNG paths")
            try:
                doc = json.loads(p.read_text(encoding="utf8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ValueError(f"cannot read receipt {p}: {exc}") from exc
            if not isinstance(doc, dict):
                raise ValueError(f"receipt {p} must be a JSON object")
            rows = [r for r in doc.get("rows", []) if isinstance(r, dict)]
            shots = [r for r in rows if r.get("cmd") == "shot" and r.get("path")]
            if not shots:
                raise ValueError(f"receipt {p} contains no shot rows with paths")
            if len(shots) > 2:
                raise ValueError(f"receipt {p} contains {len(shots)} shots; select up to 2 PNG paths per take")
            anchor = input_anchor(rows, shots[0])
            missing_input = anchor is None
            pose = doc.get("pose") if isinstance(doc.get("pose"), dict) else {}
            art = doc.get("art") if isinstance(doc.get("art"), dict) else {}
            meta = dict(
                world=doc.get("world") or (shots[0].get("world") if shots else None),
                target=doc.get("target"),
                mesh=pose.get("mesh"),
                space=pose.get("space"),
                art_events=len(art.get("events", [])) if isinstance(art.get("events"), list) else None,
            )
            for idx, s in enumerate(shots, 1):
                frames.append(dict(
                    path=s["path"],
                    width=s.get("width"),
                    height=s.get("height"),
                    sim_s=s.get("sim_s"),
                    ms=s.get("ms"),
                    tick=s.get("tick"),
                    utc=s.get("utc"),
                    step=s.get("step", idx),
                    label=s.get("label") or f"{default_label}{idx}",
                    display_label=f"{default_label}:{s.get('label') or f's{idx}'}",
                ))
        else:
            info = png_info(p)
            frames.append(dict(
                path=info["path"],
                width=info["width"],
                height=info["height"],
                step=len(frames) + 1,
                label=p.stem,
                display_label=f"{default_label}:{p.stem[:20]}",
            ))
    if len(frames) > 2:
        raise ValueError(f"take {default_label} accepts at most 2 frames")
    return frames, meta, anchor or frames[0], missing_input


def compare_sheet(first, second, output, *, crop=None, context=False,
                  label_a="A", label_b="B", tile_width=640):
    crop_box = parse_crop(crop)
    if context and crop_box is None:
        raise ValueError("--context requires --crop")
    frames_a, meta_a, anchor_a, unanchored_a = _load_take(first, label_a)
    frames_b, meta_b, anchor_b, unanchored_b = _load_take(second, label_b)
    if len(frames_a) != len(frames_b):
        raise ValueError(f"matched take comparison requires the same number of frames ({len(frames_a)} vs {len(frames_b)})")
    if context and len(frames_a) > 1:
        raise ValueError("--context requires 1 frame per take to fit the 4-tile comparison limit")

    # Side-by-side ordering: row 0 = context (when enabled) or first pair; left = A, right = B.
    warnings = []
    for key in ("world", "target", "mesh", "space"):
        va, vb = meta_a.get(key), meta_b.get(key)
        if va is not None and vb is not None and va != vb:
            warnings.append(f"{key} differs between takes ({va} vs {vb})")
    for side, unanchored in ((label_a, unanchored_a), (label_b, unanchored_b)):
        if unanchored:
            warnings.append(f"take {side}: no input before the shot, so times count from the first shot")

    if len(frames_a) == 1 and not context:
        ordered = [frames_a[0], frames_b[0]]
        cols, rows_count = 2, 1
        ctx_flags = [False, False]
    elif len(frames_a) == 1 and context:
        ordered = [frames_a[0], frames_b[0], frames_a[0], frames_b[0]]
        cols, rows_count = 2, 2
        ctx_flags = [True, True, False, False]
    else:
        ordered = [frames_a[0], frames_b[0], frames_a[1], frames_b[1]]
        cols, rows_count = 2, 2
        ctx_flags = [False, False, False, False]

    tile_w = _validate_tile_width(tile_width)

    final = Path(output).absolute()
    if final.suffix.lower() != ".png" or os.path.lexists(final):
        raise ValueError("--output requires a new .png file")
    final.parent.mkdir(parents=True, exist_ok=True)
    temp = final.with_name(uuid.uuid4().hex + ".png")

    resolved = []
    seen_paths = {}
    dims = set()
    clocks = set()
    pair_offsets = {}

    for idx, (row, is_ctx) in enumerate(zip(ordered, ctx_flags), 1):
        side = label_a if (idx % 2 == 1) else label_b
        pair_idx = (idx - 1) // 2
        anchor = anchor_a if (idx % 2 == 1) else anchor_b
        info = seen_paths.get(row["path"])
        if info is None:
            info = png_info(row["path"])
            seen_paths[row["path"]] = info
        w, h = info["width"], info["height"]
        dims.add((w, h))
        src_box = (0, 0, w, h) if is_ctx else crop_rect(w, h, crop_box)
        off_text, clock_kind, off_ms = _clock_offset(row, anchor)
        clocks.add(clock_kind)
        if not is_ctx and off_ms is not None and clock_kind in ("sim_s", "wall_ms"):
            pair_offsets.setdefault((pair_idx, clock_kind), []).append(off_ms)
        tag = "[ctx]" if is_ctx else ("[crop]" if crop_box else "[full]")
        base = str(row.get("display_label") or row.get("label") or side)[:28]
        label = f"{idx} {tag} {base}  {off_text}"
        resolved.append(dict(
            short=(str(side), _short_time(off_text, clock_kind)),
            index=idx,
            take=side,
            role="context" if is_ctx else ("crop" if crop_box else "full"),
            label=label,
            source_path=info["path"],
            source_size=[w, h],
            source_box=list(src_box),
            clock=clock_kind,
            offset_ms=off_ms,
            step=row.get("step"),
        ))

    if len(dims) > 1:
        warnings.append("source image dimensions differ between compared takes")
    if any(tile["role"] == "crop" and tile["source_box"][2] < MIN_TILE for tile in resolved):
        warnings.append(NARROW_CROP)
    for (pair_idx, clock_kind), vals in pair_offsets.items():
        if len(vals) == 2 and abs(vals[0] - vals[1]) > SIM_DRIFT_WARN_MS:
            warnings.append(f"pair {pair_idx + 1} capture offset differs by {abs(vals[0] - vals[1]):.0f}ms ({clock_kind})")
    if "unaligned" in clocks:
        warnings.append("one or more frames lack timing metadata for offset alignment")
    elif "wall_ms" in clocks and "sim_s" not in clocks:
        warnings.append("alignment uses wall-clock ms only (not simulation time)")

    layout = _layout(resolved, 2, tile_w)    # A is always the left column, B the right.
    try:
        _render(temp, layout, resolved, crop_box)
        with final.open("xb") as dst:
            dst.write(temp.read_bytes())
    finally:
        temp.unlink(missing_ok=True)

    source_bytes = sum(info["bytes"] for info in seen_paths.values())
    if "sim_s" in clocks and len(clocks) == 1:
        alignment = "sim_s_delta"
    elif "wall_ms" in clocks and not (clocks - {"wall_ms"}):
        alignment = "wall_ms_delta"
    elif "sim_s" in clocks or "wall_ms" in clocks:
        alignment = "mixed_clocks"
    else:
        alignment = "unaligned"

    return dict(
        sheet=str(final),
        width=layout["width"],
        height=layout["height"],
        image_tokens=image_tokens(layout["width"], layout["height"]),
        bytes=final.stat().st_size,
        source_bytes=source_bytes,
        layout=f"{cols}x{rows_count}",
        crop=list(crop_box) if crop_box else None,
        context=bool(context),
        clock="sim_s" if alignment == "sim_s_delta" else ("wall_ms" if alignment == "wall_ms_delta" else ("mixed" if alignment == "mixed_clocks" else "unaligned")),
        alignment=alignment,
        takes={label_a: meta_a, label_b: meta_b},
        tiles=resolved,
        warnings=warnings,
        crop_scope="model_input_only",
        retained_originals=True,
    )


def _bind_gdi_crop_funcs(api):
    api.GdipDrawImageRectRectI.argtypes = [
        c.c_void_p, c.c_void_p,
        c.c_int, c.c_int, c.c_int, c.c_int,
        c.c_int, c.c_int, c.c_int, c.c_int,
        c.c_int, c.c_void_p, c.c_void_p, c.c_void_p,
    ]
    api.GdipDrawImageRectRectI.restype = c.c_int
    api.GdipCreatePen1.argtypes = [c.c_uint32, c.c_float, c.c_int, c.POINTER(c.c_void_p)]
    api.GdipCreatePen1.restype = c.c_int
    api.GdipSetPenDashStyle.argtypes = [c.c_void_p, c.c_int]
    api.GdipSetPenDashStyle.restype = c.c_int
    api.GdipDrawRectangleI.argtypes = [c.c_void_p, c.c_void_p, c.c_int, c.c_int, c.c_int, c.c_int]
    api.GdipDrawRectangleI.restype = c.c_int


@contextmanager
def drawing(output, width, height, background):
    api = c.WinDLL("gdiplus.dll", winmode=0x800)
    token = c.c_void_p()
    handles = []

    def check(status):
        if status:
            raise OSError(f"GDI+ status {status}")

    def create(ctor, release, *args):
        handle = c.c_void_p()
        check(ctor(*args, c.byref(handle)))
        handles.append((release, handle))
        return handle

    check(api.GdiplusStartup(c.byref(token), c.byref(Startup(1, None, 0, 1)), None))
    try:
        canvas = create(api.GdipCreateBitmapFromScan0, api.GdipDisposeImage, width, height, 0, 0x26200a, None)
        g = create(api.GdipGetImageGraphicsContext, api.GdipDeleteGraphics, canvas)
        check(api.GdipGraphicsClear(g, background))
        family = c.c_void_p()
        check(api.GdipCreateFontFamilyFromName("Segoe UI", None, c.byref(family)))
        handles.append((api.GdipDeleteFontFamily, family))
        font = create(api.GdipCreateFont, api.GdipDeleteFont, family, c.c_float(16), 0, 2)
        brush = create(api.GdipCreateSolidFill, api.GdipDeleteBrush, 0xffffffff)
        yield api, g, font, brush, create, check
        png = (c.c_ubyte * 16).from_buffer_copy(uuid.UUID("557cf406-1a04-11d3-9a73-0000f81ef32e").bytes_le)
        check(api.GdipSaveImageToFile(canvas, str(output), png, None))
    finally:
        for release, handle in reversed(handles):
            release(handle)
        api.GdiplusShutdown(token)


def trajectory_png(output, views, labels, colors):
    temp = output.with_name(uuid.uuid4().hex + ".png")
    try:
        with drawing(temp,1050,760,0xfff6f8fa) as (api,g,font,brush,create,check):
            check(api.GdipSetSmoothingMode(g,4))

            def label(x,y,text,color=0xff19283a,width=970):
                rect = (c.c_float * 4)(x,y,width,26)
                check(api.GdipSetSolidFillColor(brush,color))
                check(api.GdipDrawString(g,text,-1,font,rect,None,brush))

            label(44,18,"World trajectory in centimetres")
            pens = []
            for i,name in enumerate(labels):
                color = 0xff000000 | int(colors[i][1:],16)
                pen = create(api.GdipCreatePen1,api.GdipDeletePen,color,c.c_float(3),2)
                if i:
                    check(api.GdipSetPenDashStyle(pen,i))
                pens.append((pen,color))
                label(44+248*i,54,name,color,238)
            for view in views:
                label(44,view["y"]-19,view["caption"])
                check(api.GdipSetSolidFillColor(brush,0xffffffff))
                check(api.GdipFillRectangleI(g,brush,44,view["y"]+15,960,258))
                for key,u,v,r in view["markers"]:
                    check(api.GdipSetSolidFillColor(brush,0xffe8dacc))
                    check(api.GdipFillEllipseI(g,brush,round(u-r),round(v-r),round(2*r),round(2*r)))
                    label(round(u)-30,round(v)-27,key,width=100)
                for (pen,color),path in zip(pens,view["paths"]):
                    points = (c.c_float*(2*len(path)))(*(v for pt in path for v in pt))
                    check(api.GdipDrawLines(g,pen,points,len(path)))
                    x,y = path[-1]
                    check(api.GdipSetSolidFillColor(brush,color))
                    check(api.GdipFillEllipseI(g,brush,round(x)-5,round(y)-5,10,10))
                for (pen,color),(x,y) in zip(pens,view["hits"]):
                    check(api.GdipSetPenDashStyle(pen,0))
                    x,y = round(x),round(y)
                    for dy in (-6,6):
                        check(api.GdipDrawLineI(g,pen,x-6,y-dy,x+6,y+dy))
                for i,(pen,_) in enumerate(pens):
                    check(api.GdipSetPenDashStyle(pen,i))
            label(44,716,"Dots mark final samples. Crosses mark reported contacts. Anchors and approximate envelope use the first run.")
        with output.open("xb") as file:
            file.write(temp.read_bytes())
    finally:
        temp.unlink(missing_ok=True)
