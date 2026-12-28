# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tests.balanced import decision, paired
from tests.recorder_stress import check_transition, expected, validate


class Followup(unittest.TestCase):
    def test_full_preserves_sparse_prefix_across_cadence_change(self):
        rows = [(1, 0, False), (450, 15, True), (451, 15.03, True)]
        check_transition(rows, 30)
        for invalid in (rows[1:], rows[:1], rows + [(452, 15.06, False)]):
            with self.assertRaises(ValueError):
                check_transition(invalid, 30)
        with self.assertRaises(ValueError):
            check_transition(rows, 25)

    def test_noisy_control_or_short_screen_cannot_pass(self):
        off = [[i, 10] + [0]*4 + [i]*18 + [0]*7 for i in range(100)]
        lite = [r.copy() for r in off]
        for row in lite[::10]:
            row[1] += 1
        delta = paired(off, lite, 10)
        self.assertEqual(delta["frame_ms"]["p95"], 1)
        self.assertEqual(delta["mean_5s_ms"]["p95"], .1)
        pairs = dict.fromkeys(("first", "second", "control", "reverse_control"), paired(off, off, 10))
        self.assertEqual(decision(pairs, True, 1), "screen only")
        self.assertEqual(decision(pairs, False, 10), "inconclusive")
        self.assertEqual(decision(pairs, True, 10), "pass")
        pairs["second"] = delta
        self.assertEqual(decision(pairs, True, 10), "fail")
        pairs["reverse_control"] = delta
        self.assertEqual(decision(pairs, True, 10), "inconclusive")

    def test_request_schedule(self):
        self.assertEqual(expected(3, 0), [(1,0,4), (2,1,1), (3,0,4)])
        self.assertEqual(expected(1, 60), [(1,1,2), (1,0,15), (1,0,45), (1,0,65)])
        self.assertEqual(len(expected(1, 1800)), 70)

    def test_restart_requires_private_current_session_and_full_drain(self):
        key = '0123456789abcdef'
        log = ('Result={Success} Name={RecorderPeers}\n'
               f'PW_REQUEST cycle=1 id={key} manual=0 second=4\n'
               'PW_DRAIN cycle=1 used=20971520 peak=23085056 reads=246\n')
        peers = ['@s', '@c1', '@c2']
        reports = [dict(event='snapshot', t=1, tick=1, data=dict(
            name='test.stress', peer=seat, fields=dict(cycle=1),
            through_tick=1, status='ok', truncated=False)) for seat in peers[1:]]
        meta = dict(id=key, mode='Full', duration=4, drops=0, gaps={}, network=peers,
                    tail_requested=0, tail_actual=0,
                    blocks=[dict(track=t, file=t, crc='test') for t in ('peers', 'adapters')])
        files = {'manifest.json': meta, 'peers': dict(rows=[dict(source=p) for p in peers]),
                 'adapters': dict(rows=reports)}
        with TemporaryDirectory() as tmp, patch('tests.recorder_stress.load',
                                               side_effect=lambda path, *args: files[path.name]):
            root = Path(tmp)
            clip = root / 'PawnWire/Clips' / key
            clip.mkdir(parents=True)
            (root / 'run.log').write_text(log)
            self.assertEqual(validate(root, 1, 0)['clips'], 1)
            reports[0]['data']['fields']['cycle'] = 0
            with self.assertRaisesRegex(ValueError, 'previous PIE'):
                validate(root, 1, 0)
            (clip / 'shared.json').touch()
            with self.assertRaisesRegex(ValueError, 'invalid clip'):
                validate(root, 1, 0)
            (root / 'run.log').write_text(log.replace('20971520', '20971521'))
            with self.assertRaisesRegex(ValueError, 'drain'):
                validate(root, 1, 0)
