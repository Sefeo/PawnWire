# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Draw the pictures of the README and the plugin. Run from anywhere: py -3 tools/pictures/build.py

Writes the README illustrations, logos and social-preview.png in docs/assets/, and
PawnWire/Resources/Icon128.png. Change words, colours or positions here, never in those files.

terminal.svg shows the staged cast in docs/validation.md as it stands, so run this after that entry changes.
The SVG files need Python only. The PNG files are drawn by Microsoft Edge without a window. Another
version of Edge may give other bytes: look at the picture, then update its SHA-256 in tools/export-allow.txt.
"""
import hashlib
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

from mascot import (ARROW, BACK, BUTTER, CLIP, COPY, GEM, HEAD, INK, KEY, MINT,
                    PALETTE, PEEK, RUN, VIOLET, sprite, wordmark)
from wirefont import G, num, place, text

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / 'docs/assets'
WINE, TILE, RED, CREAM, ROSE = '#1C0A14', '#351222', '#FF4F5E', '#FFEBD8', '#8E3350'

# The pawn, one single stroke on a 128 x 128 grid: (path, stroke width, joins, end nodes)
PAWN = {
    'final': ("M44 117H112V100H97L77 72V57H94V47H77V43L87 34V18L75 7H53L41 18V34L51 43V47H34V57H51V72L31 100H16V117", 10, 'miter', ((44, 117), (16, 117))),
    # simpler and heavier, for small sizes
    'small': ("M18 113H110V101H96L77 62H93V52H77V46L87 37V21L75 11H53L41 21V37L51 46V52H35V62H51L32 101H18Z", 13, 'miter', ()),
}
OCT = {  # letters with cut corners, for the banner
    'P': (44, "M0 70V0H32L44 12V30L32 42H0"), 'A': (46, "M0 70V14L14 0H32L46 14V70M0 44H46"),
    'W': (64, "M0 0V58L12 70H20L32 58V20V58L44 70H52L64 58V0"), 'N': (46, "M0 70V0H4L42 70H46V0"),
    'I': (28, "M0 0H28M14 0V70M0 70H28"), 'R': (44, "M0 70V0H32L44 12V28L32 40H0M27 46L43 70"), 'E': (38, "M38 0H0V70H38M0 34H32"),
    'L': (36, "M0 0V70H36"), 'Y': (44, "M0 0V16L22 38L44 16V0M22 38V70"), 'O': (46, "M12 0H34L46 12V58L34 70H12L0 58V12Z"),
    'S': (42, "M42 12L30 0H12L0 12V22L12 34H30L42 46V58L30 70H12L0 58"), 'U': (44, "M0 0V58L12 70H32L44 58V0"),
    'G': (44, "M44 12L32 0H12L0 12V58L12 70H32L44 58V38H26"), 'T': (44, "M0 0H44M22 0V70"),
}


def stroke(d, color, width, join='round', cap='round', extra=''):
    return (f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{num(width)}" '
            f'stroke-linecap="{cap}" stroke-linejoin="{join}"{extra}/>')


def octtext(s, x, top, cap, gap=20, space=36):
    k, pen, out = cap / 70, 0, []
    for ch in s:
        if ch == ' ':
            pen += space
            continue
        w, p = OCT[ch]
        out.append(place(p, x + pen * k, top, k))
        pen += w + gap
    return ''.join(out), x + (pen - gap) * k


def centred(fn, s, cx, top, cap, **kw):
    right = fn(s, 0, top, cap, **kw)[1]
    return fn(s, cx - right / 2, top, cap, **kw)[0]


def pawn(kind, x, y, k, color):
    d, w, join, nodes = PAWN[kind]
    dots = ''.join(f'\n<circle cx="{num(a * k + x)}" cy="{num(b * k + y)}" r="{num(8 * k)}" fill="{color}"/>' for a, b in nodes)
    return stroke(place(d, x, y, k), color, w * k, join) + dots


def svg(w, h, title, body, defs='', desc=''):
    d = f'<defs>{defs}</defs>\n' if defs else ''
    d += f'<desc>{desc}</desc>\n' if desc else ''
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img">\n'
            f'<title>{title}</title>\n{d}' + '\n'.join(body) + '\n</svg>\n')


def banner():
    line = centred(octtext, 'PLAYER ONE IS YOUR AGENT', 810, 266, 31)
    return svg(1280, 400, 'PawnWire. Player one is your agent.', [
        f'<rect width="1280" height="400" rx="22" fill="{BUTTER}"/>',
        '<path fill="#EEDBA9" d="M137 358h189v9H137z"/>',
        sprite(RUN, 48, 178, 9),
        sprite(HEAD, 147, 43, 9),
        sprite('..v..\n..v..\nvvvvv\n..v..\n..v..', 91, 89, 7),
        sprite('.v.\nvvv\n.v.', 341, 123, 6),
        wordmark(425, 96, 14),
        stroke(line, INK, 5, 'miter', 'square')])


def social_banner(w=1280, h=400, k=1.98, top=35, down=0, line_top=330, line_cap=34, rx=22):
    """The title screen: the pawn stands in the middle of a board, inside a target frame."""
    hor, cx = 232 + down, w / 2
    rows = [hor + (h - hor) * t for t in (0, .13, .31, .56, 1)]
    tiles = []
    for r in range(4):
        a, b = rows[r], rows[r + 1]
        fa, fb = (.34 + .66 * (a - hor) / (h - hor)), (.34 + .66 * (b - hor) / (h - hor))
        for c in range(-6, 6):
            if (r + c) % 2 == 0:
                s = 190
                tiles.append(f'M{num(cx + c * s * fa)} {num(a)}H{num(cx + (c + 1) * s * fa)}L{num(cx + (c + 1) * s * fb)} {num(b)}H{num(cx + c * s * fb)}Z')
    left = centred(octtext, 'PAWN', cx - 370, 98 + down, 108, gap=19)
    rightw = centred(octtext, 'WIRE', cx + 370, 98 + down, 108, gap=26)
    line = centred(octtext, 'PLAYER ONE IS YOUR AGENT', cx, line_top, line_cap)
    t, b, l, r = 26 + down, 294 + down, cx - 128, cx + 128
    frame = f'M{l} {t + 34}V{t}H{l + 34}M{r - 34} {t}H{r}V{t + 34}M{r} {b - 34}V{b}H{r - 34}M{l + 34} {b}H{l}V{b - 34}'
    return svg(w, h, 'PawnWire. Player one is your agent.', [
        f'<rect width="{w}" height="{h}" rx="{rx}" fill="{WINE}"/>',
        '<!-- board -->', f'<path d="{"".join(tiles)}" fill="{TILE}" clip-path="url(#card)"/>',
        '<!-- target frame and pawn -->', stroke(frame, ROSE, 5, 'miter', 'square'),
        pawn('final', cx - 64 * k, top + down, k, RED),
        '<!-- name and line -->', stroke(left + rightw, CREAM, 20, 'miter', 'square'),
        stroke(line, CREAM, line_cap * 6 / 34, 'miter', 'square')],
        f'<clipPath id="card"><rect width="{w}" height="{h}" rx="{rx}"/></clipPath>')


def logo(kind):
    k, dx, dy = {'final': (.82, 11.5, 11.6), 'small': (.8, 12.8, 14.4)}[kind]
    return svg(128, 128, 'PawnWire', [f'<rect width="128" height="128" rx="26" fill="{TILE}"/>', pawn(kind, dx, dy, k, RED)])


ENTRY = '## A staged cast interruption'
CELL, CAP, LEFT = 52, 22.2, 56       # terminal letter cell (font units), capital height, left edge


def benchmark():
    """The words and the title of the terminal picture: the command and reply in ENTRY of docs/validation.md."""
    page = (ROOT / 'docs/validation.md').read_text(encoding='utf-8')
    entry = page.partition(ENTRY + '\n')[2].partition('\n## ')[0]
    route = entry.partition('\n### PawnWire\n')[2].partition('\n### ')[0]
    blocks = re.findall(r'^```\w*\n(.*?)\n```$', route, re.M | re.S)
    if len(blocks) != 2:
        sys.exit(f'docs/validation.md: expected one command and one reply under "{ENTRY}", "### PawnWire"')
    words = []
    for line in '\n'.join(blocks).split('\n'):
        if not line.startswith('  fx '):
            words.append(line)
        elif words[-1] != '  \u2026':      # the effect's setup is left out, and the picture says so
            words.append('  \u2026')
    times = {}
    for event in 'montage_start', 'montage_interrupted', 'activated':
        at = [int(m[1]) for m in (re.match(rf' +(\d+)ms {event} ', line) for line in words) if m]
        if len(at) != 1:
            sys.exit(f'docs/validation.md: expected one {event} line under "{ENTRY}", found {len(at)}')
        times[event] = at[0]
    return words, (f'A PawnWire command presses F and reports a cast cut short after '
                   f'{times["montage_interrupted"] - times["montage_start"]} ms, with its effect at {times["activated"]} ms')


def row_top(i):
    return 208 + 42 * i + (18 if i else 0)


def terminal(w=1280):
    """One real command and its reply. Each line is one <path>; the words stand in <desc>."""
    words, title = benchmark()
    lines = [part for line in words for part in line.replace(" first_input=", "\n  first_input=").splitlines()]
    h = row_top(len(lines) - 1) + 58
    body = [
        f'<rect width="{w}" height="{h}" rx="22" fill="{BUTTER}"/>',
        f'<rect y="130" width="{w}" height="{h - 130}" rx="22" fill="{INK}"/>',
        f'<rect x="8" y="138" width="{w - 16}" height="40" rx="12" fill="{VIOLET}"/>',
        f'<path fill="{MINT}" d="M32 150h16v16H32zM62 150h16v16H62zM92 150h16v16H92z"/>',
        sprite(PEEK, 892, 18, 7),
        f'<rect x="8" y="186" width="{w - 16}" height="{h - 194}" rx="14" fill="#170D2E"/>',
        '<!-- marks the command; not part of the text -->',
        stroke(f'M28 {row_top(0) + 4}L38 {row_top(0) + 12}L28 {row_top(0) + 20}', MINT, 4)]
    for i, line in enumerate(lines):
        missing = set(line) - set(G) - {' '}
        if missing:
            sys.exit(f'wirefont.py has no letter for {sorted(missing)} in: {line}')
        d, right = text(line, LEFT, row_top(i), CAP, mono=CELL)
        if right > w - 10:
            sys.exit(f'too long for the terminal picture: {line}')
        cut = ' montage_interrupted ' in line
        color = '#FFF9ED' if re.match(r' +\d+ms ', line) else '#C5B5E4'
        if cut or i == 0:
            color = '#FF91AD' if cut else MINT
        body.append(stroke(d, color, 3.4 if i == 0 or cut else 2.9))
    return svg(w, h, title, body, desc=escape('\n'.join(words)))


def label(words, x, y, size, color=INK):
    return stroke(centred(text, words, x, y, size), color, size * .15)


def record():
    body = [f'<rect width="1280" height="222" rx="22" fill="{BUTTER}"/>',
            sprite(KEY, 104, 32, 7), label('F9', 160, 52, 32),
            sprite(CLIP, 403, 32, 7), sprite(COPY, 744, 32, 7),
            sprite(HEAD, 1040, 24, 7),
            sprite('#########\n#ooooooo#\n#o#o#o#o#\n#ooooooo#\n#######o#\n.......##',
                   1168, 18, 7)]
    for x in (320, 640, 960):
        body.append(sprite(ARROW, x - 25, 61, 5, {'#': '#8243CC'}))
    for i, caption in enumerate(('Save clip', 'Review clip', 'Copy command', 'Paste in chat')):
        body.append(label(caption, 160 + i * 320, 158, 29))
    return svg(1280, 222, 'From F9 to agent chat', body)


def multiplayer():
    """Swap the camera and player colours across the two views."""
    coral = dict(PALETTE, v='#FF928E', s='#D45179', o=BUTTER)
    body = []
    for i, (near, far) in enumerate(((PALETTE, coral), (coral, PALETTE))):
        x = 648 * i
        body.extend([
            f'<rect x="{x}" width="632" height="264" rx="20" fill="{INK}"/>',
            label(f'PLAYER {i+1}', x + 113, 25, 24, near['v']),
            f'<g transform="translate({2*x + 632} 0) scale(-1 1)">' if i else '<g>',
            f'<path fill="#492A80" d="M{x} 218v-91h48V99h52v41h75v-26h48v45h47v-20h91v-25h85v29h66V93h51v28h29v97Z"/>',
            f'<path fill="#7650B4" d="M{x} 218v-35h100v-21h77v18h59v15h174v-40h96v22h126v41Z"/>',
            f'<path fill="{MINT}" d="M{x} 218h632v8H{x}z"/>',
            sprite(BACK, x + 42, 71, 7, near),
            sprite(GEM, x + 280, 94, 6, {'o': MINT, 'b': '#FAFFEC', 'v': '#36BBC4'}),
            f'<g transform="translate({2*x + 964} 0) scale(-1 1)">',
            sprite(RUN, x + 398, 142, 4, far),
            sprite(HEAD, x + 442, 82, 4, far),
            '</g>',
        ])
        for dx, y, k in ((246, 64, 4), (362, 85, 3), (378 if i else 548, 31, 5), (265, 156, 2)):
            body.append(sprite('.o.\nooo\n.o.', x + dx, y, k, {'o': BUTTER}))
        body.append('</g>')
    return svg(1280, 264, 'One gem, two viewpoints', body)


def benchmarks():
    # The two ends of the bar sag under the weight of the brackets.
    arms = """
#####..............#####
#ooo#..............#ooo#
#####..............#####
.#v#................#v#.
.#s#................#s#.
.#v####..........####v#.
.#vooo##........##ooov#.
..#oooov#......#voooo#..
...###vv########vv###...
......#oooooooooo#......
......############......
.......#vvvvvvvv#.......
......#svvvvvvvvv#......
.....#svvvvvvvvvvv#.....
....################....
....#voooooooooooov#....
...#ssssssssssssssss#...
...##################...
.....#vv#......#vv#.....
...##vvv#......#vvv##...
..#voooo#......#oooov#..
..#######......#######..
"""
    body = [f'<rect width="1280" height="246" rx="22" fill="{BUTTER}"/>',
            '<path fill="#EBD6A3" d="M486 226h308v8H486z"/>',
            stroke('M298 89H410V73H486V57H794V73H870V89H982', INK, 16, 'miter', 'square'),
            sprite(arms, 532, 30, 9), sprite(HEAD, 580, 16, 6)]
    for side in (1, -1):
        body.append('<g>' if side == 1 else '<g transform="translate(1280 0) scale(-1 1)">')
        body.extend([
            f'<path fill="{INK}" d="M320 30h22V16h81v14h18v118h-18v14h-81v-14h-22Z"/>',
            f'<path fill="{VIOLET}" d="M332 42h12v94h-12zM354 28h58v122h-58z"/>',
            stroke('M394 62L370 89L394 116', INK, 12, 'miter', 'square'),
            sprite('.v.\nvvv\n.v.', 219, 62, 11),
            sprite('.v.\nvvv\n.v.', 155, 139, 6),
            stroke('M282 119v23M261 115v13M467 44V24', INK, 7, 'miter', 'square'),
            '</g>'])
    return svg(1280, 246, 'PawnWire lifts code brackets', body)


def drawings():
    """The text of every SVG file, by its name in docs/assets/."""
    return {'banner.svg': banner(), 'logo.svg': logo('final'), 'logo-small.svg': logo('small'), 'terminal.svg': terminal(),
            'benchmarks.svg': benchmarks(), 'record.svg': record(), 'multiplayer.svg': multiplayer()}


def edge():
    folders = [os.environ.get(name) for name in ('ProgramFiles(x86)', 'ProgramFiles', 'LOCALAPPDATA')]
    for folder in filter(None, folders):
        path = Path(folder) / 'Microsoft/Edge/Application/msedge.exe'
        if path.is_file():
            return str(path)
    return shutil.which('msedge') or sys.exit('Microsoft Edge not found: the SVG files are written, the PNG files are not')


def png(browser, drawing, w, h):
    """The bytes of a w x h PNG of an SVG text."""
    with tempfile.TemporaryDirectory(prefix='pawnwire-pictures-', ignore_cleanup_errors=True) as folder:
        folder = Path(folder)
        (folder / 'drawing.svg').write_text(drawing, encoding='utf-8')
        page, shot = folder / 'page.html', folder / 'shot.png'
        page.write_text(f'<body style="margin:0;background:transparent"><img src="drawing.svg" width={w} height={h} style="display:block">',
                        encoding='utf-8')
        subprocess.run([browser, '--headless', '--disable-gpu', '--hide-scrollbars', '--no-first-run', f'--user-data-dir={folder / "profile"}',
                        '--force-device-scale-factor=1', '--default-background-color=00000000', f'--screenshot={shot}',
                        f'--window-size={w},{h}', page.as_uri()], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60, check=True)
        data = shot.read_bytes() if shot.is_file() else b''
    if data[:8] != b'\x89PNG\r\n\x1a\n' or struct.unpack('>II', data[16:24]) != (w, h):
        sys.exit(f'Edge gave no {w} x {h} PNG')
    return data


def write(path, data):
    old = path.read_bytes() if path.is_file() else b''
    if path.suffix == '.svg':
        old = old.replace(b'\r\n', b'\n')      # Git may check text out with Windows line ends
    same = old == data
    path.write_bytes(data)
    print(f'{"same   " if same else "CHANGED"} {path.relative_to(ROOT).as_posix()} sha256={hashlib.sha256(data).hexdigest()}')


if __name__ == '__main__':
    for name, drawing in drawings().items():
        write(ASSETS / name, drawing.encode('utf-8'))
    browser = edge()
    preview = social_banner(h=640, down=92, line_top=492, line_cap=50, rx=0)
    write(ASSETS / 'social-preview.png', png(browser, preview, 1280, 640))
    write(ROOT / 'PawnWire/Resources/Icon128.png', png(browser, logo('small'), 128, 128))
