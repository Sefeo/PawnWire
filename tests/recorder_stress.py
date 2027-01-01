# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Reconcile test-host save requests with private clips after editor shutdown."""
import json
from pathlib import Path
import re
import sys

from cli.clips import load, read_block

MIB = 1 << 20
# Tagged memory: how much more the last restart session may leave behind than the first, and how much the long
# session may leave after it has drained. Both were set before the first run which measured them.
GROWTH, LEFT = MIB, 2 * MIB
LONG = 615    # The last save before the first change of mode, so the longest window which the schedule keeps.


def expected(cycles, seconds):
    if not seconds:
        return [(i, int(i % 3 == 2 and i < cycles), 1 if i % 3 == 2 and i < cycles else 4)
                for i in range(1, cycles + 1)]
    stop = min(660, seconds // 2)
    saves = [*range(15, stop, 60), *range(stop + 15, seconds, 20), seconds + 5]
    return [(1, 1, 2)] + [(1, 0, s) for s in saves]


def check_transition(rows, duration):
    first = next((i for i, row in enumerate(rows) if row[2]), None)
    if (not first or abs(duration - rows[first][1] - 15) > .5 or
            any(not row[2] for row in rows[first:])):
        raise ValueError('expected sparse history followed by 15 seconds of every-tick reports')


def check_memory(seconds, drains, samples):
    """Tagged memory of each drain and sample. A number below 0 means that the tracking did not run."""
    if min(drains + samples) < 0 or (seconds and not max(samples)):
        raise ValueError('tagged memory was not measured')
    if seconds and max(drains) > LEFT:
        raise ValueError(f'{max(drains) / MIB:.2f} MiB of tagged memory stayed after the long session drained')
    if not seconds and drains[-1] - drains[0] > GROWTH:
        raise ValueError(f'tagged memory grew by {(drains[-1] - drains[0]) / MIB:.2f} MiB over {len(drains)} sessions')


def validate(root, cycles, seconds):
    log = (root / 'run.log').read_text(encoding='utf8', errors='replace')
    drains = [tuple(map(int, row)) for row in re.findall(
        r'PW_DRAIN cycle=(\d+) used=(\d+) peak=(\d+) reads=(\d+) tagged=(-?\d+)', log)]
    if ('Result={Success} Name={RecorderPeers}' not in log or
            [d[0] for d in drains] != list(range(1, cycles + 1)) or
            any(u != 20 << 20 or not u <= p <= 64 << 20 or not n for _, u, p, n, _ in drains)):
        raise ValueError('incomplete run or admission did not drain')
    requests = re.findall(r'PW_REQUEST cycle=(\d+) id=([a-f0-9]{16}) manual=(\d) second=(\d+)', log)
    store = root / 'PawnWire/Clips'
    ids = {key for _, key, _, _ in requests}
    if ([(int(i), int(m), int(s)) for i, _, m, s in requests] != expected(cycles, seconds)
            or len(ids) != len(requests) or ids != {p.name for p in store.iterdir()}):
        raise ValueError('save inventory mismatch')
    durations = []
    manual_ticks = {}
    samples = re.findall(r'PW_SAMPLE (.*)', log)
    if seconds and ([int(s.split()[0].split('=')[1]) for s in samples] != list(range(0, seconds+1, 15))
                    or any(' | 0 drops' not in s for s in samples)):
        raise ValueError('missing churn samples or reported loss')
    # A sample without the field reads -1, which check_memory refuses.
    tagged = [int((re.search(r' tagged=(-?\d+) ', s) or (0, -1))[1]) for s in samples]
    check_memory(seconds, [d[4] for d in drains], tagged)
    long_window = None
    for cycle, key, manual, second in requests:
        folder = store / key
        meta = load(folder / 'manifest.json')
        offset = int(second) - min(660, seconds // 2)
        lite = 0 <= offset and int(second) < seconds and offset % 60 == 15
        mode = 'Manual' if manual == '1' else 'Lite' if lite else 'Full'
        if (meta['id'] != key or (folder / 'shared.json').exists() or meta['drops'] or meta['gaps']
                or meta['mode'] != mode
                or set(meta['network']) != {'@s', '@c1', '@c2'}):
            raise ValueError(f'invalid clip {key}: {meta["gaps"]}')
        # A run too short to reach the long save, or one whose mode changes start before it, has none to judge.
        if manual == '0' and int(second) == LONG and min(660, seconds // 2) > LONG:
            long_window = meta['duration']
            if long_window < 599 or meta.get('history_reason') == 'Memory cap':
                raise ValueError(f'the long save kept {long_window} s of 600, {meta.get("history_reason", "")!r}')
        tail = not seconds and int(cycle) % 3 == 1 and int(cycle) < cycles
        if meta['tail_requested'] != (3 if tail else 0) or (tail and meta['tail_actual'] >= 3):
            raise ValueError('expected interrupted tail')
        seats = {}
        # Changing cadence within Full preserves the preceding sparse history.
        mixed = 0 <= offset and int(second) < seconds and offset % 60 == 55
        dense = not seconds or offset < 0
        sources = set()
        for block in meta['blocks']:
            for row in read_block(folder, block)['rows']:
                if block['track'] == 'peers':
                    sources.add(row['source'])
                if block['track'] == 'adapters' and row['event'] == 'snapshot':
                    data = row['data']
                    if data['name'] == 'test.stress':
                        if data['fields']['cycle'] != int(cycle):
                            raise ValueError('previous PIE session in clip')
                        every = 'through_tick' in data
                        if (not mixed and every != dense) or data['status'] != 'ok' or data['truncated']:
                            raise ValueError(f'wrong report cadence or incomplete report at {second}')
                        seats.setdefault(data['peer'], []).append((row['tick'], row['t'], every))
        if sources != {'@s', '@c1', '@c2'} or set(seats) != (set() if lite else {'@c1', '@c2'}):
            raise ValueError(f'wrong sources or reports at {second}: {sources}, {set(seats)}')
        if mixed:
            for seat, rows in seats.items():
                check_transition(rows, meta['duration'])
        if seconds and manual == '1':
            for seat, rows in seats.items():
                if (rows[0][1] > .5 or meta['duration'] - rows[-1][1] > .5 or
                        any(b[0] != a[0]+1 for a, b in zip(rows, rows[1:]))):
                    raise ValueError(f'incomplete every-tick manual recording for {seat}')
                manual_ticks[seat] = len(rows)
        durations.append(meta['duration'])
    if seconds and durations[0] < min(660, seconds // 2) - 3:
        raise ValueError('short manual clip')
    return dict(cycles=cycles, churn_seconds=seconds, clips=len(ids), drops=0,
                longest_s=max(durations), long_window_s=long_window, peak_bytes=max(d[2] for d in drains),
                tagged_drain_bytes=[d[4] for d in drains], tagged_peak_sampled_bytes=max(tagged, default=None),
                manual_ticks=manual_ticks, samples=samples)


if __name__ == '__main__':
    root = Path(sys.argv[1])
    result = validate(root, int(sys.argv[2]), int(sys.argv[3]))
    (root / 'results.json').write_text(json.dumps(result, indent=2))
    print({k:v for k,v in result.items() if k != 'samples'})
