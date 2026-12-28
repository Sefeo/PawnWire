# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Pixel sprites for the README. Dots leave the layer underneath visible."""
import re

INK, MINT, VIOLET, BUTTER = '#260F50', '#97FBC6', '#BB73FF', '#FFF4C2'
PALETTE = {'#': INK, 'o': MINT, 'v': VIOLET, 's': '#8645DB'}

HEAD = """
.......#######......
.....##vvvvvvv##....
....#vvoovvvvvvv#...
...#voovvvvvvvvvv#..
..#voovvvvvvvvvvvv#.
..#vvvvvvvvvvv#####.
.#vvvvvv###########.
.#vvvv##############
#vvvvv###oo###oo####
#vvvvv###oo###oo####
#svvvv###oo###oo####
.#svvv#############.
.#ssvvv#########vv#.
..#ssvvvvvvvvvvvv#..
...##ssvvvvvvvv##...
.....##########.....
"""

RUN = """
...............##############.....
............###v#oooooooooo#v#....
..........##vvvs#############...###..
.........#vvv####svvvvvvvv#sv###ooo#.
........#ooo#...#svvvvvvvv#svv#o#ooo#
........#o#o#...#svvvvvvvvv####oooo#.
.........###...#svvvvvvvvvv#...####..
..............#ssvvvvvvvvvvv#.....
.............#################....
....####.....#vooooooooooooov#....
...#....#...#svvvvvvvvvvvvvvvv#...
..#......####sssssssssssssssss#...
..#.........###################...
#####.........#svv#......#vv#...###.
#vvv#........#svv#........#vv###vvv#
#####.......#####..........#vvvvvoo#
.#o#o#......#vvvo##.........#svooo#.
.#####......#svvvvo#.........#soo#..
............########..........###...
"""

PEEK = """
...............#######..............
.............##vvvvvvv##............
............#vvoovvvvvvv#...........
...........#voovvvvvvvvvv#..........
..........#voovvvvvvvvvvv#..........
.........#vvvvvvvvvv#####v#.........
.........#vvvvv##########v#.........
........#vv##############vs#....####.....
........#v###############vs#...#....#....
........#v###oo####oo####vs#..#......#...
........#v###oo####oo####v#..#.......#...
.........#v##oo####oo#vvvv#..#.....#####.
.........#v###########vss#..#......#vvv#.
..........#vvvvvvvvvvss##..#.......#####
.........####ssvvvvv#####.#.........#o#o#
........#oooo########oooo##.........#####
.......#oooooo#oooo#oooooo#..........
.......#oo#o#o######o#o#oo#..........
........#o#o#o#....#o#o#o#...........
.........#####......#####............
"""

# One grid per letter, top to bottom.
LETTERS = {
    'P': '#####./######/##..##/##..##/######/#####./##..../##..../##....',
    'a': '....../....../....../.####./....##/.#####/##..##/##..##/.#####',
    'w': '......../......../......../##....##/##....##/##.##.##/##.##.##/########/.##..##.',
    'n': '....../....../....../#####./######/##..##/##..##/##..##/##..##',
    'W': '##.....##/##.....##/##.....##/##.....##/##..#..##/##.###.##/####.####/###...###/.##...##.',
    'i': '##/##/../../##/##/##/##/##',
    'r': '...../...../...../##.##/#####/###../##.../##.../##...',
    'e': '....../....../....../.####./##..##/######/##..../##..../.#####',
}


def sprite(grid, x, y, size, palette=PALETTE):
    paths = {key: [] for key in palette}
    for row, line in enumerate(grid.strip().splitlines()):
        for run in re.finditer(r'([^.])\1*', line):
            width = len(run[0]) * size
            paths[run[1]].append(f'M{x + run.start()*size} {y + row*size}h{width}v{size}h-{width}Z')
    return '\n'.join(f'<path fill="{palette[key]}" d="{"".join(parts)}"/>'
                     for key, parts in paths.items() if parts)


def wordmark(x, y, size):
    rows = zip(*(LETTERS[ch].split('/') for ch in 'PawnWire'), strict=True)
    return sprite('\n'.join('.'.join(row) for row in rows), x, y, size)

ARROW = """
......#...
......##..
......###.
##########
##########
......###.
......##..
......#...
"""

KEY = """
..############..
.#oooooooooooo#.
#oooooooooooooo#
#oooooooooooooo#
#oooooooooooooo#
#oooooooooooooo#
#oooooooooooooo#
#oooooooooooooo#
#oooooooooooooo#
.#oooooooooooo#.
.##############.
#vvvvvvvvvvvvvv#
#ssssssssssssss#
.##############.
"""

CLIP = """
######################
#o##o##o##o##o##o##o##
######################
#vvvvvvvvvvvvvvvvvvvv#
#vvvvvvvvoovvvvvvvvvv#
#vvvvvvvvoooovvvvvvvv#
#vvvvvvvvoooooovvvvvv#
#vvvvvvvvoooooovvvvvv#
#vvvvvvvvoooovvvvvvvv#
#vvvvvvvvoovvvvvvvvvv#
#vvvvvvvvvvvvvvvvvvvv#
######################
#o##o##o##o##o##o##o##
######################
"""

COPY = """
.....###########
.....#ooooooooo#
###########oooo#
#vvvvvvvvv#oooo#
#vvvvvvvvv#oooo#
#v##vvvvvv#oooo#
#vv##vvvvv#oooo#
#vvv##vvvv#oooo#
#vv##vvvvv#oooo#
#v##vvvvvv#oooo#
#vvvvv###v######
#vvvvvvvvv#
#vvvvvvvvv#
###########
"""

GEM = """
.....oo.....
....obbo....
...obbbbo...
..obbbbbbo..
.oooobboooo.
ooooobbooooo
.vvvoooovvv.
..vvvoovvv..
...vvoovv...
....voov....
.....vv.....
"""

BACK = """
.......#######......
.....##vvvvvvv##....
....#vvvvvvvvvvv#...
...#vvvvvvvvvvvvv#..
..#vvvvvvvvvvvvvvv#.
..#vvvvvvvvvvvvvvv#.
.#vvvvvvvvvvvvvvvvv#
.#vvvvvvvvvvvvvvvvv#
#vvvvvvvvvvvvvvvvvv#
#vvvvvvvvvvvvvvvvvv#
#svvvvvvvvvvvvvvvvs#
.#svvvvvvvvvvvvvvs#.
.#ssvvvvvvvvvvvvss#.
..#ssssssssssssss#..
...##ssssssssss##...
....############....
...#voooooooooov#...
..################..
.#vv#vvvvvvvvvv#vv#.
#vv#svvvvvvvvvvs#vv#
#v#ssvvvvvvvvvvss#v#
"""
