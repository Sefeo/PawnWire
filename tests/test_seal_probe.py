# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
import unittest
import zlib

from tests.seal_probe import HEADER, replay


def record(track):
    raw = b'{"rows":[{"seq":3}]}'
    data = zlib.compress(raw)
    return HEADER.pack(b"PWB1", len(data), len(raw), zlib.crc32(data), track, 0, 1, 1) + data


def frame(start, ordinal, records):
    body = f"P0 test {ordinal} {start} {start+len(records)} 2 {zlib.crc32(records):08x} {ordinal} 0 0 -"
    return f"{body} {zlib.crc32(body.encode()):08x}\n".encode()


class TestSealProbe(unittest.TestCase):
    def test_every_cut(self):
        data = record(b"motion") + record(b"input")
        first, second = frame(0, 1, data), frame(len(data), 2, data)
        journal = first + second
        self.assertEqual(len(replay("test", journal, data * 2)), 2)
        for i in range(len(journal)):
            self.assertEqual(len(replay("test", journal[:i], data * 2)), int(i >= len(first)))
        for i in range(len(data) * 2):
            self.assertEqual(len(replay("test", journal, (data * 2)[:i])), int(i >= len(data)))
        for i in range(len(data)):
            damaged = bytearray(data * 2)
            damaged[i] ^= 1
            self.assertFalse(replay("test", journal, damaged))
        for i in range(len(first)):
            damaged = bytearray(journal)
            damaged[i] ^= 1
            self.assertFalse(replay("test", damaged, data * 2))

    def test_discontinuity(self):
        data = record(b"motion") + record(b"input")
        self.assertFalse(replay("other", frame(0, 1, data), data))
        self.assertFalse(replay("test", frame(1, 1, data), data))
        self.assertFalse(replay("test", frame(0, 2, data), data))
        self.assertFalse(replay("test", frame(0, 1, data), data[:len(record(b"motion"))]))
        self.assertFalse(replay("test", frame(0, 1, data * 2), data * 2))
