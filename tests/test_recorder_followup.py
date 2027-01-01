# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tests.balanced import decision, paired
from tests.recorder_stress import check_memory, check_transition, expected, validate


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
               'PW_DRAIN cycle=1 used=20971520 peak=23085056 reads=246 tagged=524288\n')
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
                                               side_effect=lambda path, *args: files[path.name]), \
                patch('tests.recorder_stress.read_block', side_effect=lambda folder, block: files[block['file']]):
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

    def test_memory_which_stays_after_the_sessions_is_refused(self):
        mib = 1 << 20
        check_memory(0, [mib, 9 * mib, 2 * mib], [])    # The last is 1 MiB above the first: allowed.
        check_memory(60, [2 * mib], [20 * mib])
        for words, case in (('grew by 1.00', (0, [mib, 2 * mib + 1], [])),
                            ('stayed after', (60, [2 * mib + 1], [20 * mib])),
                            ('not measured', (0, [-1, -1], [])),
                            ('not measured', (60, [mib], [0, 0])),
                            ('not measured', (60, [mib], [20 * mib, -1]))):
            with self.subTest(words), self.assertRaisesRegex(ValueError, words):
                check_memory(*case)

    def long_session(self, seconds=1320, long_meta=(), tagged=1 << 20):
        """A whole long session as the fixture logs and saves it, then judged. long_meta plants a fault."""
        peers, stop = ['@s', '@c1', '@c2'], min(660, seconds // 2)
        metas, files, log = {}, {}, ['Result={Success} Name={RecorderPeers}']

        def report(seat, tick, at, every):
            data = dict(name='test.stress', peer=seat, fields=dict(cycle=1), status='ok', truncated=False)
            return dict(event='snapshot', t=at, tick=tick, data=dict(data, through_tick=tick) if every else data)

        for number, (cycle, manual, second) in enumerate(expected(1, seconds)):
            key, offset = f'{number:016x}', second - stop
            lite = 0 <= offset and second < seconds and offset % 60 == 15
            mixed = 0 <= offset and second < seconds and offset % 60 == 55
            length = 658 if manual else 600 if second == 615 else 30
            log.append(f'PW_REQUEST cycle={cycle} id={key} manual={manual} second={second}')
            metas[key] = dict(id=key, mode='Manual' if manual else 'Lite' if lite else 'Full', duration=length,
                              drops=0, gaps={}, network=peers, tail_requested=0, tail_actual=0,
                              blocks=[dict(track=t, file=t) for t in ('peers', 'adapters')])
            if second == 615 and not manual:
                metas[key].update(long_meta)
            rows = []
            for seat in peers[1:] if not lite else []:
                if manual:
                    rows += [report(seat, 1, .1, True), report(seat, 2, length - .1, True)]
                elif mixed:
                    rows += [report(seat, 1, 0, False), report(seat, 450, 15, True)]
                else:
                    rows += [report(seat, 1, 1, offset < 0)]
            files[key] = dict(peers=dict(rows=[dict(source=p) for p in peers]), adapters=dict(rows=rows))
        log += [f'PW_SAMPLE second={s} used=1 queue=0 reads=1 tagged={20 << 20} Full 30.0 / 30 s kept | 0 drops'
                for s in range(0, seconds + 1, 15)]
        log.append(f'PW_DRAIN cycle=1 used=20971520 peak=23085056 reads=246 tagged={tagged}')
        with TemporaryDirectory() as tmp, \
                patch('tests.recorder_stress.load', side_effect=lambda path, *args: metas[path.parent.name]), \
                patch('tests.recorder_stress.read_block',
                      side_effect=lambda folder, block: files[folder.name][block['file']]):
            root = Path(tmp)
            for key in metas:
                (root / 'PawnWire/Clips' / key).mkdir(parents=True)
            (root / 'run.log').write_text('\n'.join(log) + '\n')
            return validate(root, 1, seconds)

    def test_the_long_save_must_keep_ten_minutes(self):
        result = self.long_session()
        self.assertEqual((result['clips'], result['long_window_s']), (46, 600))
        self.assertEqual(result['tagged_drain_bytes'], [1 << 20])
        for words, planted in (('kept 500 s', dict(long_meta=dict(duration=500))),
                               ('Memory cap', dict(long_meta=dict(history_reason='Memory cap'))),
                               ('stayed after', dict(tagged=3 << 20))):
            with self.subTest(words), self.assertRaisesRegex(ValueError, words):
                self.long_session(**planted)
        self.assertIsNone(self.long_session(seconds=120)['long_window_s'])    # Too short to have one.
