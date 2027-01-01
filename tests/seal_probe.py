# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Read disposable P0 frames without a manifest, trace or writer index."""
from dataclasses import dataclass
import json
import math
import struct
import zlib

HEADER = struct.Struct("<4sIII16sqqI")


@dataclass
class Seal:
    end: int
    time: float
    gap: float | None
    blocks: dict


def records(data, count):
    result = {}
    at = 0
    for _ in range(count):
        magic, size, raw, crc, name, first, last, rows = HEADER.unpack_from(data, at)
        at += HEADER.size
        track = name.rstrip(b"\0").decode("ascii")
        payload = data[at:at + size]
        at += size
        if (magic != b"PWB1" or not track or track in result or first > last or raw > 8 << 20
                or at > len(data) or zlib.crc32(payload) != crc):
            raise ValueError("bad record")
        decoder = zlib.decompressobj()
        body = decoder.decompress(payload, raw + 1)
        if not decoder.eof or decoder.unused_data or len(body) != raw:
            raise ValueError("bad payload")
        block = json.loads(body)
        if not isinstance(block["rows"], list) or len(block["rows"]) != rows:
            raise ValueError("row count")
        result[track] = block
    if at != len(data):
        raise ValueError("record count")
    return result


def replay(clip, journal, data):
    seals = []
    before = 0
    for line in journal.splitlines(keepends=True):
        if not line.endswith(b"\n") or len(line) > 256:
            break
        try:
            body, checksum = line[:-1].rsplit(b" ", 1)
            if zlib.crc32(body) != int(checksum, 16):
                break
            tag, identity, ordinal, start, end, count, crc, cut, lost, when, reason = body.decode("ascii").split()
            end, count, cut, when = int(end), int(count), float(cut), float(when)
            if (tag != "P0" or identity != clip or int(ordinal) != len(seals) + 1 or int(start) != before
                    or not before < end <= len(data) or not 1 <= count <= 64
                    or not math.isfinite(cut) or cut < (seals[-1].time if seals else 0)
                    or (lost, reason.lower()) not in {("0", "-"), ("1", "track_limit")}
                    or not 0 <= when <= cut or (lost == "0" and when != 0)):
                break
            gap = when if lost == "1" else None
            if seals and seals[-1].gap is not None and seals[-1].gap != gap:
                break
            region = data[before:end]
            if zlib.crc32(region) != int(crc, 16):
                break
            blocks = records(region, count)
        except (ValueError, TypeError, KeyError, struct.error, zlib.error):
            break
        seals.append(Seal(end, cut, gap, blocks))
        before = end
    return seals
