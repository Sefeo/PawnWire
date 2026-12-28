# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Step 5 comparison sheets, local cropping, clock labels, and safety guards."""
import contextlib
import ctypes as c
import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import Mock, patch
import uuid
import zlib

from cli import evidence, pw, sheet
from tests.host import action_host, single_submission


def _make_png(path, width, height, pixel_fn):
    def chunk(kind, data):
        crc = zlib.crc32(kind + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)

    raw = bytearray()
    for y in range(height):
        raw.append(0)
        for x in range(width):
            r, g, b = pixel_fn(x, y, width, height)
            raw.extend((r, g, b, 255))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b"")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _quadrant_color(x, y, w, h):
    if y < h // 2:
        return (220, 40, 40) if x < w // 2 else (40, 200, 60)
    return (40, 80, 230) if x < w // 2 else (230, 200, 40)


def _solid_color(rgb):
    return lambda x, y, w, h: rgb


def _pixels(path, points):
    """Read colours back from a PNG, since metadata cannot show what was drawn."""
    api = c.WinDLL("gdiplus.dll", winmode=0x800)
    token, bitmap, argb = c.c_void_p(), c.c_void_p(), c.c_uint32()
    assert not api.GdiplusStartup(c.byref(token), c.byref(sheet.Startup(1, None, 0, 1)), None)
    try:
        assert not api.GdipCreateBitmapFromFile(str(path), c.byref(bitmap))
        out = []
        for x, y in points:
            assert not api.GdipBitmapGetPixel(bitmap, x, y, c.byref(argb)), (x, y)
            out.append((argb.value >> 16 & 255, argb.value >> 8 & 255, argb.value & 255))
        api.GdipDisposeImage(bitmap)
        return out
    finally:
        api.GdiplusShutdown(token)


class SheetTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.shots = self.root / "Saved" / "PawnWire" / "Shots"

    def _shot(self, name=None, width=160, height=120, pixel_fn=None):
        p = self.shots / (name or (uuid.uuid4().hex + ".png"))
        return _make_png(p, width, height, pixel_fn or _quadrant_color)

    def test_parse_crop_and_rect(self):
        self.assertEqual(sheet.parse_crop("0.25, 0.2, 0.75, 0.8"), (0.25, 0.2, 0.75, 0.8))
        self.assertIsNone(sheet.parse_crop(None))
        for bad in ("0,0,1", "a,0,1,1", "nan,0,1,1", "-0.1,0,1,1", "0,0,1.2,1",
                    "0.5,0,0.5,1", "0.6,0,0.4,1", "0,0,0.01,1", "0,0.5,1,0.505"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                sheet.parse_crop(bad)
        self.assertEqual(sheet.crop_rect(200, 100, (0.5, 0.0, 1.0, 0.5)), (100, 0, 100, 50))
        with self.assertRaisesRegex(ValueError, "unusable crop"):
            sheet.crop_rect(20, 20, (0.0, 0.0, 0.1, 0.5))

    def test_png_info_validation(self):
        ok = self._shot(width=64, height=48)
        info = sheet.png_info(ok)
        self.assertEqual((info["width"], info["height"]), (64, 48))
        bad = self.root / "bad.png"
        bad.write_bytes(b"not a png at all" * 4)
        with self.assertRaisesRegex(ValueError, "invalid PNG"):
            sheet.png_info(bad)
        txt = self.root / "file.txt"
        txt.write_text("hi")
        with self.assertRaisesRegex(ValueError, "non-PNG"):
            sheet.png_info(txt)
        with self.assertRaisesRegex(ValueError, "missing"):
            sheet.png_info(self.root / "missing.png")

    def test_native_layout_sizes_and_tokens(self):
        crop, frame = (303, 330), (1013, 550)
        for boxes, roles, limit, size, tokens in (
            ([crop] * 2, ["crop"] * 2, 640, (606, 356), 286),
            ([crop] * 4, ["crop"] * 4, 640, (606, 712), 572),
            ([frame] * 2 + [crop] * 2, ["context"] * 2 + ["crop"] * 2, 640, (606, 547), 440),
            ([frame] * 2, ["full"] * 2, 640, (1280, 373), 644),
        ):
            with self.subTest(size=size):
                layout = sheet.native_layout(boxes, roles, 2, limit)
                self.assertEqual((layout["width"], layout["height"]), size)
                self.assertEqual(sheet.image_tokens(*size), tokens)
        # One tile takes one column, and nothing is enlarged.
        single = sheet.native_layout([(80, 60)], ["crop"], 2, 640)
        self.assertEqual((single["width"], single["drawn"]), (200, [(80, 60)]))

    def test_legacy_sheet_keeps_tiles_and_drops_empty_cells(self):
        for width, height, sizes in (
                (160, 120, ((1, (200, 146), 48), (2, (400, 146), 90), (3, (400, 292), 165))),
                (800, 120, ((1, (800, 480), 522), (2, (1600, 480), 1044), (3, (1600, 960), 2030)))):
            row = dict(path=str(self._shot(width=width, height=height)), width=width, height=height, step=1, label="a")
            for count, size, tokens in sizes:
                with self.subTest(width=width, count=count):
                    out = sheet.compose([row] * count, self.root / "Legacy")
                    info = sheet.png_info(out)
                    self.assertEqual((info["width"], info["height"]), size)
                    self.assertEqual(sheet.image_tokens(*size), tokens)

    def test_plain_small_sheet_fits_four_shots_and_keeps_the_times(self):
        key = dict(cmd="key", key="F", step=1, press_sim_s=10.0, sim_s=10.017)
        shots = [dict(cmd="shot", step=2 + i, path=str(self._shot(width=320, height=173)), width=320, height=173,
                      sim_s=10.1 + i, label="a_very_long_label_that_cannot_fit_in_a_small_tile") for i in range(4)]
        with patch.object(sheet, "_render", wraps=sheet._render) as render:
            result = dict(rows=[key] + shots)
            pw.make_sheet(result, self.root / "Small")
        info = sheet.png_info(result["sheet"])
        self.assertEqual((info["width"], info["height"]), (640, 398))
        self.assertLessEqual(sheet.image_tokens(640, 398), 400)
        for i, tile in enumerate(render.call_args.args[2]):
            self.assertTrue(tile["drawn"].startswith(f"{i + 1} a_"), tile["drawn"])
            self.assertTrue(tile["drawn"].endswith(f"sim {100 + 1000 * i:+d}ms"), tile["drawn"])
            self.assertNotIn("step", tile["label"])

    def test_one_full_size_shot_keeps_the_whole_sheet_at_full_size(self):
        small = dict(path=str(self._shot()), width=160, height=120, step=1)
        wide = dict(path=str(self._shot(width=1013, height=550)), width=1013, height=550, step=2)
        out = sheet.compose([small, wide], self.root / "Mixed")
        self.assertEqual(sheet.png_info(out)["width"], 1600)

    def test_short_labels_keep_the_time_and_narrow_crops_warn(self):
        row = dict(path=str(self._shot()), width=160, height=120, step=1,
                   label="a_very_long_label_that_cannot_fit", utc="2026-12-23T11:34:42.747Z")
        meta = sheet.compose_detailed([row], self.root / "Short", crop="0,0,0.5,0.5")
        tile = meta["tiles"][0]
        self.assertTrue(tile["drawn"].startswith("1 a_"))
        self.assertTrue(tile["drawn"].endswith("11:34:42.747Z"))
        self.assertNotIn("cannot_fit", tile["drawn"])
        self.assertIn("2026-12-23T11:34:42.747Z", tile["label"])
        self.assertNotIn("short", tile)
        self.assertIn(sheet.NARROW_CROP, meta["warnings"])
        self.assertEqual(meta["image_tokens"], sheet.image_tokens(meta["width"], meta["height"]))
        wide = dict(path=str(self._shot(width=600, height=120)), width=600, height=120, sim_s=1.0, step=1)
        meta = sheet.compose_detailed([wide], self.root / "Wide", crop="0,0,0.5,0.5")
        self.assertNotIn(sheet.NARROW_CROP, meta["warnings"])
        self.assertEqual(meta["width"], 300)

    def test_compose_detailed_crop_and_context_gdi(self):
        f1 = dict(path=str(self._shot(width=160, height=120)), width=160, height=120,
                  sim_s=10.0, step=1, label="start")
        f2 = dict(path=str(self._shot(width=160, height=120)), width=160, height=120,
                  sim_s=10.15, step=3, label="release")
        out_dir = self.root / "Sheets"
        meta = sheet.compose_detailed([f1, f2], out_dir, crop="0.5,0.5,1.0,1.0", context=True, tile_width=400)
        self.assertTrue(Path(meta["sheet"]).is_file())
        self.assertEqual(sheet.png_info(meta["sheet"])["width"], 400)
        self.assertEqual(meta["alignment"], "sim_s_delta")
        self.assertEqual(meta["clock"], "sim_s")
        self.assertEqual(meta["crop_scope"], "model_input_only")
        self.assertTrue(meta["retained_originals"])
        self.assertEqual([t["role"] for t in meta["tiles"]], ["context", "crop", "crop"])
        self.assertEqual(meta["tiles"][1]["source_box"], [80, 60, 80, 60])
        self.assertEqual(meta["tiles"][2]["offset_ms"], 150.0)
        self.assertIn("sim +150ms", meta["tiles"][2]["label"])
        # Original files untouched.
        self.assertTrue(Path(f1["path"]).is_file())
        self.assertTrue(Path(f2["path"]).is_file())
        # Legacy compose still works.
        legacy = sheet.compose([f1, f2], out_dir)
        self.assertTrue(Path(legacy).is_file())
        self.assertEqual(sheet.png_info(legacy)["width"], 400)
        # Context + 4 frames exceeds 4-tile budget.
        with self.assertRaisesRegex(ValueError, "4-tile"):
            sheet.compose_detailed([f1, f2, f1, f2], out_dir, crop="0,0,0.5,0.5", context=True)

    def test_compare_sheet_side_by_side_and_context(self):
        a = _make_png(self.root / "take_a.png", 160, 120, _solid_color((200, 50, 50)))
        b = _make_png(self.root / "take_b.png", 160, 120, _solid_color((50, 180, 90)))
        out_1x2 = self.root / "cmp_1x2.png"
        meta = sheet.compare_sheet([a], [b], out_1x2, crop="0.25,0.25,0.75,0.75", label_a="small", label_b="large", tile_width=400)
        self.assertEqual(meta["layout"], "2x1")
        self.assertEqual(sheet.png_info(out_1x2)["width"], 400)
        self.assertEqual(meta["alignment"], "unaligned")
        self.assertTrue(any("lack timing metadata" in w for w in meta["warnings"]))
        # Existing output path refused.
        with self.assertRaisesRegex(ValueError, "new .png"):
            sheet.compare_sheet([a], [b], out_1x2, crop="0.25,0.25,0.75,0.75")
        # Context row makes 2x2.
        out_ctx = self.root / "cmp_ctx.png"
        meta_ctx = sheet.compare_sheet([a], [b], out_ctx, crop="0.25,0.25,0.75,0.75", context=True, tile_width=400)
        self.assertEqual(meta_ctx["layout"], "2x2")
        self.assertEqual([t["role"] for t in meta_ctx["tiles"]], ["context", "context", "crop", "crop"])
        self.assertTrue(Path(out_ctx).is_file())

    def test_compare_sheet_receipts_warnings_and_limits(self):
        a1 = _make_png(self.root / "a1.png", 160, 120, _solid_color((200, 50, 50)))
        a2 = _make_png(self.root / "a2.png", 160, 120, _solid_color((220, 80, 50)))
        b1 = _make_png(self.root / "b1.png", 160, 120, _solid_color((50, 180, 90)))
        b2 = _make_png(self.root / "b2.png", 200, 120, _solid_color((50, 220, 90)))
        ra = self.root / "ra.json"
        rb = self.root / "rb.json"
        ra.write_text(json.dumps(dict(
            world="w1", target="p1", pose=dict(mesh="/Game/M1", space="player"),
            rows=[dict(cmd="shot", path=str(a1), width=160, height=120, sim_s=1.0, step=1, label="windup"),
                  dict(cmd="shot", path=str(a2), width=160, height=120, sim_s=1.20, step=3, label="release")])), encoding="utf8")
        rb.write_text(json.dumps(dict(
            world="w2", target="p1", pose=dict(mesh="/Game/M2", space="player"),
            rows=[dict(cmd="shot", path=str(b1), width=160, height=120, sim_s=5.0, step=1, label="windup"),
                  dict(cmd="shot", path=str(b2), width=200, height=120, sim_s=5.26, step=3, label="release")])), encoding="utf8")
        out = self.root / "cmp_receipts.png"
        meta = sheet.compare_sheet([ra], [rb], out, crop="0.2,0.2,0.8,0.8", tile_width=400)
        self.assertEqual(meta["layout"], "2x2")
        self.assertEqual(meta["alignment"], "sim_s_delta")
        joined = " | ".join(meta["warnings"])
        for needle in ("world differs", "mesh differs", "dimensions differ", "offset differs by 60ms"):
            self.assertIn(needle, joined)
        # Disallow context with 2 frames per take, and mismatched counts.
        with self.assertRaisesRegex(ValueError, "1 frame per take"):
            sheet.compare_sheet([ra], [rb], self.root / "bad_ctx.png", crop="0.2,0.2,0.8,0.8", context=True)
        with self.assertRaisesRegex(ValueError, "same number"):
            sheet.compare_sheet([a1], [b1, b2], self.root / "mismatch.png")
        # Offline CLI command via pw.main().
        out_cli = self.root / "cmp_cli.png"
        buf = io.StringIO()
        with patch("sys.argv", ["pw", "sheet-compare", "--a", str(ra), "--b", str(rb),
                                "--output", str(out_cli), "--crop", "0.2,0.2,0.8,0.8", "--tile-width", "400"]):
            with contextlib.redirect_stdout(buf):
                rc = pw.main()
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(parsed["layout"], "2x2")
        self.assertTrue(out_cli.is_file())
        self.assertEqual(set(parsed), {"sheet", "width", "height", "image_tokens", "layout", "crop", "alignment", "warnings"})
        self.assertNotIn(a1.name, buf.getvalue())
        full = io.StringIO()
        with patch("sys.argv", ["pw", "sheet-compare", "--json", "--a", str(ra), "--b", str(rb),
                                "--output", str(self.root / "cmp_full.png")]), contextlib.redirect_stdout(full):
            self.assertEqual(pw.main(), 0)
        self.assertEqual(json.loads(full.getvalue())["tiles"][0]["source_path"], str(a1.resolve()))

    def test_crop_pixels_show_only_the_chosen_quadrant(self):
        row = dict(path=str(self._shot(width=480, height=400)), width=480, height=400, step=1, label="q")
        grid = [(x, y) for x in (2, 60, 120, 180, 237) for y in (2, 60, 100, 150, 197)]
        for crop, colour in (("0,0,0.5,0.5", (220, 40, 40)), ("0.5,0,1,0.5", (40, 200, 60)),
                             ("0,0.5,0.5,1", (40, 80, 230)), ("0.5,0.5,1,1", (230, 200, 40))):
            with self.subTest(crop=crop):
                meta = sheet.compose_detailed([row], self.root / "Quadrant", crop=crop)
                self.assertEqual((meta["width"], meta["height"]), (240, 226))
                self.assertEqual(set(_pixels(meta["sheet"], grid)), {colour})

    def test_take_a_is_on_the_left(self):
        colours = [(200, 50, 50), (50, 180, 90), (60, 60, 210), (220, 210, 60)]
        a1, b1, a2, b2 = (_make_png(self.root / f"side{i}.png", 240, 160, _solid_color(rgb))
                          for i, rgb in enumerate(colours))
        meta = sheet.compare_sheet([a1, a2], [b1, b2], self.root / "sides.png")
        self.assertEqual((meta["width"], meta["height"]), (480, 372))
        self.assertEqual(_pixels(meta["sheet"], [(120, 80), (360, 80), (120, 266), (360, 266)]), colours)

    def test_compare_sheet_times_shots_from_the_input_before_them(self):
        def receipt(name, key_s, *shot_s):
            rows = [dict(cmd="key", key="J", step=1, sim_s=key_s - 1), dict(cmd="key", key="L", step=2, sim_s=key_s),
                    dict(cmd="wait", step=3, sim_s=key_s + 0.1)]
            for i, at in enumerate(shot_s):
                png = _make_png(self.root / f"{name}{i}.png", 240, 160, _solid_color((90, 90, 90)))
                rows.append(dict(cmd="shot", step=4 + i, path=str(png), width=240, height=160, sim_s=at))
            path = self.root / f"{name}.json"
            path.write_text(json.dumps(dict(rows=rows)), encoding="utf8")
            return path

        small = receipt("small", 8.945682, 9.192870)
        meta = sheet.compare_sheet([small], [receipt("large", 12.432625, 12.681320)], self.root / "same.png")
        self.assertEqual([t["offset_ms"] for t in meta["tiles"]], [247.2, 248.7])
        self.assertEqual(meta["warnings"], [])
        meta = sheet.compare_sheet([small], [receipt("late", 12.432625, 13.681320)], self.root / "late.png")
        self.assertIn("capture offset differs by 1002ms", " | ".join(meta["warnings"]))
        # Both shots of a take count from the input before the first one.
        meta = sheet.compare_sheet([receipt("two", 2.0, 2.2, 2.5)], [receipt("other", 7.0, 7.2, 7.5)],
                                   self.root / "two.png")
        self.assertEqual([t["offset_ms"] for t in meta["tiles"]], [200.0, 200.0, 500.0, 500.0])
        # A receipt without an input says so and counts from its first shot.
        bare = self.root / "bare.json"
        bare.write_text(json.dumps(dict(rows=[r for r in json.loads(small.read_text())["rows"]
                                               if r["cmd"] == "shot"])), encoding="utf8")
        meta = sheet.compare_sheet([small], [bare], self.root / "bare.png")
        self.assertIn("take B: no input before the shot", " | ".join(meta["warnings"]))
        self.assertEqual(meta["tiles"][1]["offset_ms"], 0.0)

    def test_plan_sheet_times_shots_from_the_press(self):
        shot = dict(cmd="shot", step=3, path=str(self._shot()), width=160, height=120, sim_s=10.267)
        key = dict(cmd="key", key="F", step=1, press_sim_s=10.0, sim_s=10.017)
        for rows, expected in (([key, dict(cmd="wait", step=2, sim_s=10.2), shot], 267.0),
                               ([shot], 0.0)):    # No input, so from the first shot.
            with self.subTest(expected=expected):
                result = dict(rows=rows)
                pw.make_sheet(result, self.root / "Press", crop="0,0,0.5,0.5")
                self.assertEqual(result["sheet_meta"]["tiles"][0]["offset_ms"], expected)

    def test_auto_crop_covers_every_shot(self):
        player = [0.4, 0.3, 0.6, 0.8]
        crop, note = sheet.auto_crop([dict(subject_bounds=player, fx_bounds=[[0.55, 0.4, 0.7, 0.5]]),
                                      dict(subject_bounds=[0.3, 0.3, 0.5, 0.8])], 1000)
        self.assertEqual((crop, note), ((0.268, 0.26, 0.732, 0.84), None))    # 8% of the union on each side.
        # At least 200 px wide, and moved inside the frame rather than cut.
        crop, note = sheet.auto_crop([dict(subject_bounds=[0.0, 0.4, 0.05, 0.6])], 1000)
        self.assertEqual((crop[0], crop[2]), (0.0, 0.2))
        # A large fixed Niagara box says nothing about visible particles.
        crop, note = sheet.auto_crop([dict(subject_bounds=player, fx_bounds=[[-1.0, -1.0, 2.0, 2.0]])], 1000)
        self.assertEqual(note, "fx_bounds_ignored, the effect may be cut off")
        self.assertEqual(crop, sheet.auto_crop([dict(subject_bounds=player)], 1000)[0])
        for rows, reason in (([dict()], "no bounds"), ([dict(subject_bounds=[0.4, 0.3, 0.4, 0.8])], "no bounds"),
                             ([dict(subject_bounds=[1.2, 0.3, 1.5, 0.8])], "no bounds"),
                             ([dict(subject_bounds=[0.02, 0.02, 0.98, 0.98])], "over 80%")):
            with self.subTest(rows=rows):
                crop, note = sheet.auto_crop(rows, 1000)
                self.assertIsNone(crop)
                self.assertIn(reason, note)

    def test_auto_crop_sheet(self):
        row = dict(path=str(self._shot(width=480, height=400)), width=480, height=400, step=1, label="q",
                   subject_bounds=[0.1, 0.1, 0.4, 0.4])
        meta = sheet.compose_detailed([row], self.root / "Auto", crop="auto")
        self.assertIsNone(meta["crop_note"])
        self.assertEqual(set(_pixels(meta["sheet"], [(10, 10), (100, 60)])), {(220, 40, 40)})
        row.pop("subject_bounds")
        meta = sheet.compose_detailed([row], self.root / "Auto", crop="auto", context=True)
        self.assertEqual((meta["crop"], meta["context"], len(meta["tiles"])), (None, False, 1))
        self.assertIn("full frame", meta["crop_note"])
        result = dict(rows=[dict(row, cmd="shot")])
        pw.make_sheet(result, self.root / "Auto", crop="auto")
        self.assertIn("crop_note", pw.render_result(1, dict(result, status="completed"),
                                                    pw.parse(["plan", "wait .1"])))

    def test_auto_crop_plan_needs_a_new_host(self):
        state = action_host(pawn_art=True, batch_shot=True, frame_capture=True)
        words = ["plan", "--sheet", "2x2", "--crop", "auto", "shot"]
        with self.assertRaisesRegex(pw.WireError, "art_events host"):
            pw.run_plan(Mock(return_value=state), pw.parse(words))
        state["capabilities"]["art_events"] = True
        sent = single_submission(state, pw.parse(["plan", "--sheet", "2x2", "--crop", "auto", "--no-save", "shot"]))
        self.assertTrue(sent["art"])
        with self.assertRaisesRegex(pw.WireError, "not probe"):
            pw.run_plan(Mock(), pw.parse(["probe", "F", "--sheet", "2x2", "--crop", "auto"]))

    def test_uncropped_plan_sheet_times_shots_from_the_press(self):
        shot = dict(cmd="shot", step=3, path=str(self._shot()), width=160, height=120,
                    sim_s=10.267, utc="2026-12-23T12:00:00.000Z")
        key = dict(cmd="key", key="F", step=1, press_sim_s=10.0, sim_s=10.017)
        for rows, expected in (([key, shot], "sim +267ms"), ([shot], shot["utc"])):
            with self.subTest(expected=expected), patch.object(sheet, "_render", wraps=sheet._render) as render:
                result = dict(rows=rows)
                pw.make_sheet(result, self.root / "Uncropped")
                self.assertTrue(Path(result["sheet"]).is_file(), result)
                label = render.call_args.args[2][0]["label"]
                self.assertTrue(label.endswith(expected), label)

    def test_plan_crop_validation_before_input(self):
        call = Mock()
        for argv in (
            ["plan", "--crop", "0.2,0.2,0.8,0.8", "shot a"],
            ["plan", "--sheet", "2x2", "--context", "shot a"],
            ["plan", "--sheet", "2x2", "--crop", "bad", "shot a"],
            ["plan", "--sheet", "2x2", "--crop", "0.2,0.2,0.8,0.8", "--context",
             "shot a; shot b; shot c; shot d"],
        ):
            with self.subTest(argv=argv), self.assertRaises(pw.WireError):
                pw.execute(call, pw.parse(argv))
        call.assert_not_called()

    def test_evidence_remember_preserves_clocks_and_crop_sheet(self):
        dest = self.root / "exports"
        args_cfg = pw.parse(["session", "configure", "--output-dir", str(dest)])
        args_cfg.store = self.root
        evidence.configure(args_cfg)
        src = self._shot(width=160, height=120)
        row = dict(path=str(src), width=160, height=120, sim_s=2.5, ms=9000.0, tick=42, step=1)
        args_shot = pw.parse(["shot"])
        args_shot.store = self.root
        evidence.remember(args_shot, row)
        handle = row["capture"]
        stored = json.loads((self.root / f"{handle}.json").read_text(encoding="utf8"))
        self.assertEqual((stored["sim_s"], stored["ms"], stored["tick"]), (2.5, 9000.0, 42))
        call = Mock()
        args_cmp = pw.parse(["capture", "compare", handle, handle,
                             "--crop", "0.25,0.25,0.75,0.75", "--context", "--tile-width", "400"])
        args_cmp.store = self.root
        result = pw.execute(call, args_cmp)
        call.assert_not_called()
        self.assertEqual(result["frames"], 0)
        self.assertTrue(result["same_png"])
        self.assertEqual(result["sheet_meta"]["crop"], [0.25, 0.25, 0.75, 0.75])
        self.assertTrue(result["sheet_meta"]["context"])
        self.assertTrue(Path(result["sheet"]).is_file())


if __name__ == "__main__":
    unittest.main()
