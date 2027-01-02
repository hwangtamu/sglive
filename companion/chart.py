"""Puts the small map in the corner together to a chart of the area while the character walks, and finds ways on it.

The small map shows only what is near the character, but its lines tell all that matters. Thin ones are walls. The thick
one is where the ground goes on and nobody has been yet. An exit has an orange sign, a waypoint a white one, and a
portal a blue one. So no model is needed to find the way: the character walks to a thick line until there is a sign that
it wants. Signs are there long before the character comes to what they stand for, at the edge of the map at first. From
one look nobody can tell how far away that is, but from several.

All places on the chart are in pixels of the square that the corner of the window is scaled to. A place keeps its
numbers for as long as the chart is used.
"""

from __future__ import annotations

import functools
import itertools
import math
from dataclasses import dataclass
from typing import NamedTuple

import numpy as np
from PIL import Image

# The corner of the window is scaled to a square of this size. The character stands at this place in it, and so many
# pixels are as long as the window is high, in the world where the character stands. The same numbers in heights of the
# window are in places.py.
SIDE = 390
MIDDLE = 200.06, 189.94
UNIT = 79.44
# The map lies inside of a margin, and its frame looks like a line. What is farther away has its sign at the edge,
# beside a golden arrow.
LEFT, TOP, RIGHT, BOTTOM = 26, 17, 374, 364
EDGE, EVEN = 32, 6
# How far around the character the map is uncovered, to the sides and up or down, in UNITs.
UNCOVERED = 1.2, 0.98
# When the character has come so close to an exit, or anything else that has a sign, that sign gets on the small map,
# behind walls and where nobody has been too. From then on it is there as long as it is no farther away than the second
# number. Both are in UNITs. What is outside of the small map has its sign at the edge. It stands where it would be, but
# neither coordinate gets farther from the character than so many pixels.
NOTICED, IN_RANGE, HELD = 3.3, 5.0, 154

# How wide the lines are, those of walls and the thick one, as the spread of the filter. Walls are lilac, and the thick
# line is of a deep blue along its middle. And how much more of its colour than what is beside it a line has to have,
# everywhere, and at one place at least.
THIN, THICK = 1.1, 1.7
LILAC, BLUE = (5, 10), (10, 20)
# A line bends far more across than along. Where it turns it does not, but there it has more of its colour than that.
STRAIGHT = 2.2
# On light ground a line can hardly be seen. Where there is one already, this much is enough to know that it is still
# there.
FAINT = 3
# Shorter ones are parts of a picture.
SHORTEST, SHORTEST_RIM = 9, 12
# The thick one ends at walls. So close to it no wall can be told from its light borders, so much of it tells where its
# ends are, and so far from an end the wall is at most.
BORDERS, ENDS, JOINS = 4, 10, 16
# A door, a bridge or a slope is a mark of amber or yellow, of so many pixels across at least. Where a line goes over
# it, that is pink. This is how much green and blue there is in both, as shares of the red.
MARK, AMBER, PINK = 3, ((0.5, 0.9), (0, 0.35)), ((0.68, 0.92), (0.55, 0.88))
# A bridge has more green in it than a door, and it is longer.
YELLOW, SHORTEST_BRIDGE = 0.73, 12
# The thick line is grey there, no farther than so many pixels from the mark: that is how dark it is at most, how much
# lighter than what is beside it at least, and how much more red or blue than anything else there may be in it. So many
# pixels of that count if it is so long, and if the line goes on in its own colour. That can be a spot beside the mark.
# So much more blue and green than red it has, and it is so large at least.
OVER_MARK, GREY, TINTED = 8, (90, 25), (4, 20)
GREYS, SHORTEST_GREY, BLUER, SPOT = 8, 8, 30, 3

# Of so many pixels of wall the small map has more nearly always, and a picture of the world seldom. And so many are
# hardly ever there without a map.
LINED, SURELY_LINED = 400, 1000

# The signs. An orange one has nearly no white in it. The ring of a waypoint is lilac and that of a portal light blue:
# it has so much more green in it than red at least.
EXIT, WAYPOINT, PORTAL = "exit", "waypoint", "portal"
ESSENCE, SHRINE, FATE = "essence", "shrine", "fate"
MERCENARY = "mercenary"
MOST_WHITE, GREENISH = 20, 22
# Those of waypoints and portals are ovals, of about half this width and height. So light they are, so much lighter than
# what is around them, and on so many sides of 24 at least.
OVAL, OVAL_LIGHT, LIGHTER, SIDES = (9.0, 6.3), 105, 45, 20


class Drawn(NamedTuple):
    """A sign that is known by its shape: a picture of this size with lines so thick. Each has two ends and how light it
    is. So well it has to fit, and at its lightest places there is so much of its colour.
    """

    size: tuple[int, int]
    lines: tuple[tuple[float, float, float, float, float], ...]
    thick: float
    fit: float
    least: float


# A monster that essences hold has five cyan crystals for a sign. Its colour is how much more green and blue than red
# there is. On 900 pictures of the game nothing else came to more than 0.55.
CRYSTALS = Drawn(
    (20, 22),
    (
        (5.5, 7.0, 3.3, 19.0, 1),
        (7.5, 11.0, 6.5, 17.0, 1),
        (10.2, 2.8, 10.0, 19.5, 1),
        (12.4, 11.5, 12.5, 15.0, 1),
        (14.0, 7.0, 17.1, 18.0, 1),
    ),
    1.3,
    0.57,
    35,
)
# That of a shrine is a golden bowl with a spike. Its colour is how much more red and green than blue there is. On 1235
# pictures three of them came to 0.82 at least, and nothing else to more than 0.65.
BOWL = Drawn(
    (22, 20),
    (
        (9.6, 1.5, 10.6, 6.0, 0.9),
        (3.6, 6.6, 4.4, 10.0, 1),
        (4.0, 8.4, 11.0, 6.6, 0.9),
        (11.0, 6.6, 17.0, 8.2, 0.8),
        (17.5, 6.5, 18.0, 11.5, 1.1),
        (18.0, 11.5, 16.0, 13.5, 0.7),
        (4.6, 10.0, 6.0, 12.6, 0.6),
        (6.0, 12.6, 13.0, 14.0, 0.4),
        (13.0, 14.0, 16.0, 13.3, 0.7),
        (11.0, 7.0, 12.8, 13.5, 0.6),
        (13.0, 14.0, 13.4, 17.5, 0.4),
    ),
    1.9,
    0.73,
    30,
)

# That of a cauldron that offers fates is a dark red belly with a grey neck. So wide and high the belly is, so many
# pixels of it are red at least, and so many of the neck are grey. The sign is so large, and its middle so far above
# that of the belly. On 900 pictures of the game nothing else was like that in two looks.
BELLY, BELLY_RED, NECK, POT = ((9, 12), (6, 9)), 40, 20, ((14, 22), 5)

# That of a mercenary who can be challenged is a golden coin with dark swords across it. So wide and high the coin is,
# and so many pixels of it are golden. Heaps of gold and other things have signs of the same colour and size, but no
# swords. On 900 pictures the 77 coins came to 0.5 at least, and the 35 others to 0.4 at most.
COIN, COIN_GOLD = (12, 17), 110
# When the small map is zoomed in a notch, its signs are about a fifth larger and no longer fit the shapes above:
# shrunk by this much they do again, so they are also looked for shrunk. The coin is known by a range of sizes and
# still fits zoomed, so it needs no second look.
ZOOMED = 0.83
SWORDS = Drawn(
    (11, 11),
    (
        (1.0, 0.5, 10.0, 9.5, 1),
        (10.0, 0.5, 5.5, 5.0, 1),
        (5.5, 5.0, 1.0, 9.5, 0.5),
    ),
    1.5,
    0.45,
    0,
)

# How far from where it should be the map can have moved since the last look, and how much of its lines has to be where
# it was then, compared with how much it usually is. Only if that is not so close by, it is looked for farther away.
REACHES = {10: 0.75, 26: 0.6, 64: 0.5}
USUAL, LEAST_USUAL = 0.6, 0.35
# How much better a movement has to fit that is so many pixels away from the expected one.
UNEXPECTED, OFF = 0.05, 10
# An older chart has to fit nearly as well as usual, because the character can be anywhere by now.
SAME_PLACE = 0.8
# Fewer pixels of lines than this say nothing about the movement.
FEWEST = 70
# How sure a line or a sign gets with each look, what is left of that for a sign that is not seen any more, and from
# when on it counts. From this on it was seen twice at least.
SURER, FADE, SURE, TWICE = 0.45, 0.7, 0.4, 0.6
# How much less sure a line gets where it is not seen any more. A wall is still there, but in front of light ground it
# can hardly be seen for a while. The thick line moves on.
LESS_SURE, FADES = 0.1, 0.25
# So sure is a wall that stays when the thick line comes close to it.
WELL_KNOWN = 1.4
# No line gets surer than 1 but a wall, which can get so sure. If walls were forgotten as fast as the rest, the chart
# would follow the last few looks, and each of these is off by a part of a pixel. After a round trip that was 12 pixels.
SUREST = 3.0
# An orange sign cannot be anything else, nor can that of a shrine. The others have to be seen twice, and that is only
# so when the character has moved.
FIRST = {
    EXIT: SURER,
    WAYPOINT: 0.35,
    PORTAL: 0.35,
    ESSENCE: 0.35,
    SHRINE: SURER,
    FATE: 0.35,
    MERCENARY: 0.35,
}
# The world shines through the map and moves many times as fast. So a look tells something new after this many pixels.
MOVED = 1.5
# Two signs that are closer together than this are the same one, in UNITs. At the edge it is so many pixels. There a
# look misses one at times. If several do, it is farther away than it seemed, or it was something else. But a name or
# another sign can hide it for longer, if that covers such a share of what is so far to both sides, and up and down.
SAME, SAME_AT_EDGE = 0.3, 20
LASTING, MISSED = 0.9, 0.75
OVER, SIGN = 0.25, (6, 8)
# How much of the ground nobody has been close enough to is counted in squares of this size, in UNITs.
COARSE = 0.25
# The chart has so many pixels at first, and gets so many more on each side when the character comes near its end.
FIRST_SIZE, MORE = 1200, 600
# What is known about the ground: that it was on the small map, and that nothing hid the lines there.
ON_MAP, CLEAR = 1, 2

# The ground is looked at in cells of so many pixels.
CELL = 3
# With so many cells of room to the next wall the character walks freely. With less a step counts twice, three times ...
NARROW = 3.5, 2.5, 1.5
# So many times it counts where the ground was not seen from close by, and where a sign or a name has always hidden the
# lines. Each of these numbers has to go into TURNS.
UNSURE, UNSEEN, TURNS = 3, 6, 12
MOST_STEPS = 9000
# So many cells to both sides, and up and down, the sign of an exit hides.
HIDES = 2, 4
# Where the character has been for so many cells in a row, there is a way back.
WAY_BACK = 5
# A line ends where only one line goes away from a cell, among so many cells to each side. It goes on for so many cells
# at most to the next line.
AROUND, MENDS = 4, 3
# A line goes on behind a name or a sign. Its last cells there, so many, point about to where it comes out again: this
# is the least cosine of the angle between the two directions. Behind a corner that is not so, but then it is no farther
# than so many cells. What comes no closer to the name or sign than this, in cells, only goes past. And no sign or door
# is larger than the last number.
TAIL, POINTS, CORNER, PAST, LONGEST = 4.5, 0.6, 8, 1.0, 18
# It is about straight there: it gets no farther aside than so many cells, or such a share of its length if that is
# more.
BEND = 3, 0.25
# So many cells long a line has to be to go on anywhere.
SPECK = 4
# The edge of what the character has uncovered is no farther than so many cells from where it has to be.
BEYOND = 5
# Out in the open it can go all around the character. So a long line is looked at in pieces of about so many cells.
PIECE = 18
# Lines that are more than so many cells away from what the character has uncovered are of what was uncovered before
# that, and all of that is no farther from them than the second number.
ELSEWHERE = 8, 26
# A step to the side and one straight on count the same. That is how much longer a way is on the average.
SKEW = 1.15
# How many steps longer the way may be for one cell closer to the goal.
CLOSER = 5
# So many cells from a wall that the character touches it can have come from. And from its middle to what it touches it
# is so far, in UNITs.
CAME_FROM, TOUCHES = 4, 0.04

Place = tuple[float, float]


class Marks(NamedTuple):
    """What the small map shows, as masks of the square, and the signs on it with their places in the square."""

    walls: np.ndarray
    rim: np.ndarray
    # Where a name or a sign may hide a line, and where one that is known may still be.
    hidden: np.ndarray
    faint: np.ndarray
    signs: dict[str, list[Place]]
    # The same for what is farther away. These signs stand at the edge.
    far: dict[str, list[Place]]


@dataclass
class Sign:
    """Something on the chart that has a sign on the small map."""

    at: Place
    sure: float = SURER
    # Where an exit leads to, once that was read in the world. Such a sign stays for good.
    name: str = ""
    # Whether the name was read before there was a sign on the small map, so that nobody knows exactly where it is.
    guessed: bool = False


class Goal(NamedTuple):
    """A place on the chart that the character can walk to."""

    at: Place
    # From the character to there, in pixels, and how long the line is there that nobody has crossed yet.
    distance: float
    length: float
    # The last cell of the way there.
    cell: tuple[int, int]
    # Whether the small map only ends here. Somebody has been there before the chart was begun.
    ends: bool = False
    # What was seen only once can have been something out there that has shone through.
    sure: bool = True


def square(corner: Image.Image) -> np.ndarray:
    """The corner of the window, in the size that everything here is measured in."""
    return np.asarray(
        corner.convert("RGB").resize((SIDE, SIDE), Image.Resampling.BICUBIC)
    )


def shown(square: np.ndarray, marks: Marks | None = None) -> bool:
    """Whether the small map is there, with the sign of the character in its middle.

    A name can cover most of that sign. If there are enough of the lines of a map, what is left of the sign will do.
    """
    x, y = map(round, MIDDLE)
    red, green, blue = (
        square[y - 9 : y + 10, x - 9 : x + 10, n].astype(np.int16) for n in range(3)
    )
    # The bridge that the character can be on is yellow, that is, it has more green.
    orange = (red > 120) & (red - blue > 45) & (red - green > 45)
    least = 4 if marks is not None and int(marks.walls.sum()) > LINED else 14
    return int(orange[3:-3, 3:-3].sum()) >= least and int(orange.sum()) < 170


def read(square: np.ndarray) -> Marks:
    """Tells the lines and the signs on the small map, given in RGB.

    The world shines through the map, and the rocks beside a wall have light edges too. But only a line has more of its
    colour than what is on both sides of it."""
    import cv2

    colours = square.astype(np.float32)
    red, green, blue = (colours[..., n] for n in range(3))
    light = np.minimum(np.minimum(red, green), blue)
    bluer = np.minimum(green, blue) - red
    lines, pieces = _lines(blue - np.maximum(red, green), THIN, LILAC, SHORTEST)
    rim, blues = _lines(bluer, THICK, BLUE, SHORTEST_RIM)

    outside = np.ones((SIDE, SIDE), bool)
    outside[TOP:BOTTOM, LEFT:RIGHT] = False
    # Letters and signs are brighter than any line.
    hidden = cv2.dilate((light > 165).astype(np.uint8), np.ones((9, 9), np.uint8))

    def coloured(shares: tuple[tuple[float, float], tuple[float, float]]) -> np.ndarray:
        (low, high), (least, most) = shares
        some = (green > low * red) & (green < high * red)
        return (red > 90) & some & (blue > least * red) & (blue < most * red)

    around = np.ones((2 * BORDERS + 1,) * 2, np.uint8)
    mark = _long((coloured(AMBER) & (red < 200)).astype(np.uint8), MARK)
    at_mark = cv2.dilate(mark, around) > 0
    ridges = _ridge(light, THIN)[0] > FAINT
    pink = coloured(PINK) & at_mark & ridges
    # Between a mark and the grey of the ground there is such a colour too. But a line is lighter than both its sides.
    close, line = np.ones((3, 3), np.uint8), np.where(pink | pieces, light, 0)
    pink &= cv2.dilate(line, close) >= cv2.dilate(light, close)
    # Signs of these colours are brighter.
    golden = (red - blue > 80) & (red > 150) & ~(at_mark & (red < 200))
    golden = cv2.dilate(golden.astype(np.uint8), np.ones((7, 7), np.uint8))
    hidden |= golden
    x, y = map(round, MIDDLE)
    hidden[y - 8 : y + 9, x - 8 : x + 9] = 1
    hidden[outside] = 1
    golder = np.maximum(np.minimum(red, green) - blue, 0)

    def shaped(bluer, golder, red, green, blue):
        """The signs that are known by their shape, in a picture of this size."""
        found = [
            (kind, sign.size, at)
            for kind, sign, colour in (
                (ESSENCE, CRYSTALS, bluer),
                (SHRINE, BOWL, golder),
            )
            for at in _find(sign, colour)
        ]
        return found + [(FATE, POT[0], at) for at in _pots(red, green, blue)]

    drawn = shaped(bluer, golder, red, green, blue)
    # The same signs again with the map shrunk, in case it is zoomed in a notch. What is found at the usual size
    # counts, and a shrunk find beside it is the same sign.
    small = cv2.resize(square, None, fx=ZOOMED, fy=ZOOMED, interpolation=cv2.INTER_AREA)
    theirs = small.astype(np.float32)
    red_s, green_s, blue_s = (theirs[..., n] for n in range(3))
    for kind, (wide, high), at in shaped(
        np.minimum(green_s, blue_s) - red_s,
        np.maximum(np.minimum(red_s, green_s) - blue_s, 0),
        red_s,
        green_s,
        blue_s,
    ):
        at = at[0] / ZOOMED, at[1] / ZOOMED
        if all(
            kind != other or math.dist(at, there) > wide
            for other, _, there in drawn
        ):
            drawn.append((kind, (round(wide / ZOOMED), round(high / ZOOMED)), at))
    drawn = [
        (kind, size, at)
        for kind, size, at in drawn
        if not outside[round(at[1]), round(at[0])]
    ]
    drawn += [
        (MERCENARY, (COIN[1], COIN[1]), at)
        for at in _coins(red, green, blue)
        if not outside[round(at[1]), round(at[0])]
    ]
    for _, (wide, high), (left, top) in drawn:
        left, top = round(left), round(top)
        across = slice(left - wide // 2, left + wide // 2 + 1)
        hidden[top - high // 2 : top + high // 2 + 1, across] = 1
    lines, pieces = lines | pink, pieces | pink
    # Along a bridge the line is lilac and pink by turns. Each of these pieces is short, but not all of them together.
    bridge = _long(mark & (green > YELLOW * red), SHORTEST_BRIDGE)
    along = (cv2.dilate(bridge, around) > 0) & pieces & (hidden == 0)
    along = along.astype(np.uint8)
    along &= _long(cv2.dilate(along, close), SHORTEST + 2)
    lines[hidden > 0] = rim[hidden > 0] = False
    rim = _long(rim.astype(np.uint8), SHORTEST_RIM)
    if (mark & ~golden).any():
        size = (2 * OVER_MARK + 1,) * 2
        near = cv2.dilate(mark & ~golden, np.ones(size, np.uint8)) & (hidden == 0)
        grey = (light > GREY[0]) & (_ridge(light, THICK)[0] > GREY[1])
        grey &= (bluer > -TINTED[0]) & (blue - np.maximum(red, green) < TINTED[1])
        sure = (bluer > BLUER) & (hidden == 0)
        rim |= _grown(grey & (near > 0), blues & (hidden == 0) | sure, sure)
    beside = cv2.dilate(rim, around) > 0
    lines[beside] = along[beside] = False
    walls = _long(lines.astype(np.uint8), 8) | along
    _join(rim, walls)

    signs, far = _no_signs(), _no_signs()
    orange = (
        (red > 165) & (red - green > 65) & (red - blue > 95) & (green > 45) & ~outside
    )
    white = (light > 120) & ~outside
    pale = cv2.dilate(
        (white & (blue > 170) & (blue - red > 14)).astype(np.uint8), close
    )
    for mask, across, down, least in (
        (orange, (7, 20), (10, 26), 70),
        (pale, (14, 28), (12, 24), 130),
    ):
        for at, box in _blobs(mask.astype(np.uint8), across, down, least):
            if mask is orange:
                kind = EXIT if np.count_nonzero(white[box]) <= MOST_WHITE else ""
            elif not _oval(light, at):
                kind = ""
            else:
                ring = np.median((green - red)[box][white[box]])
                kind = PORTAL if ring > GREENISH else WAYPOINT
            if kind:
                (signs if _inside(at) else far)[kind].append(at)
    for kind, _, at in drawn:
        (signs if _inside(at) else far)[kind].append(at)
    near = cv2.dilate(walls | rim, around)
    # The frame, a name or a sign can leave such a short piece of a line that it does not count as one.
    faint = ridges & (near == 0) | (pieces & ~beside)
    return Marks(walls, rim, hidden, faint, signs, far)


def picture(chart: Chart) -> Image.Image:
    """The chart for people to look at: what was uncovered in brown, walls in white, what nobody has crossed yet in
    blue, where the character got stuck in red, the way that it has come in green, and a ring around each sign. The
    ring is small where nobody knows exactly how far away that is."""
    import cv2

    left, top, wide, high = cv2.boundingRect(chart.looked)
    part = slice(top, top + high), slice(left, left + wide)
    show = np.zeros((high, wide, 3), np.uint8)
    show[chart.looked[part] > 0] = 24, 26, 30
    show[chart.passed[part] > 0] = 52, 46, 38
    show[chart.rim[part] > SURE] = 0, 150, 255
    show[chart.walls[part] > SURE] = 230, 230, 230
    show[chart.blocked[part] > 0] = 150, 30, 30
    corner = chart.origin[0] + left, chart.origin[1] + top
    trail = np.array([(x - corner[0], y - corner[1]) for x, y in chart.trail], np.int32)
    if len(trail):
        cv2.polylines(show, [trail], False, (70, 210, 70), 1, cv2.LINE_AA)
        cv2.circle(show, tuple(map(int, trail[-1])), 4, (255, 240, 0), -1)
    for kind, colour in {
        EXIT: (255, 110, 0),
        WAYPOINT: (190, 190, 255),
        PORTAL: (90, 90, 255),
        ESSENCE: (0, 230, 230),
        SHRINE: (255, 215, 0),
        FATE: (220, 40, 40),
        MERCENARY: (255, 160, 200),
    }.items():
        for sign in chart.hinted(kind):
            at = round(sign.at[0] - corner[0]), round(sign.at[1] - corner[1])
            cv2.circle(show, at, 6, colour, 1, cv2.LINE_AA)
        for sign in chart.seen(kind):
            at = round(sign.at[0] - corner[0]), round(sign.at[1] - corner[1])
            cv2.circle(show, at, 12, colour, 2, cv2.LINE_AA)
            cv2.putText(
                show,
                sign.name,
                (at[0] + 15, at[1] + 4),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.4,
                colour,
                1,
                cv2.LINE_AA,
            )
    return Image.fromarray(show)


def _inside(at: Place) -> bool:
    """Whether a sign stands where its thing is, and not at the edge."""
    x, y = at
    return LEFT + EDGE < x < RIGHT - EDGE and TOP + EDGE < y < BOTTOM - EDGE


@functools.cache
def _drawn(sign: Drawn) -> np.ndarray:
    import cv2

    fine, (wide, high) = 8, sign.size
    shape = np.zeros((high * fine, wide * fine), np.float32)
    for x, y, end, bottom, light in sign.lines:
        line = np.zeros(shape.shape, np.uint8)
        ends = (round(x * fine), round(y * fine)), (
            round(end * fine),
            round(bottom * fine),
        )
        cv2.line(line, *ends, 255, round(sign.thick * fine), cv2.LINE_AA)
        shape = np.maximum(shape, line * np.float32(light))
    return cv2.resize(shape, sign.size, interpolation=cv2.INTER_AREA)


def _find(sign: Drawn, colour: np.ndarray) -> list[Place]:
    """The middles of all signs that look like this one, in a picture of how much there is of its colour."""
    import cv2

    fits = cv2.matchTemplate(colour, _drawn(sign), cv2.TM_CCOEFF_NORMED)
    (wide, high), found = sign.size, []
    # Where nothing has any colour at all it is no number.
    fits[~np.isfinite(fits)] = -1
    while True:
        _, best, _, (x, y) = cv2.minMaxLoc(fits)
        if best < sign.fit:
            return found
        fits[
            max(0, y - high // 2) : y + high // 2, max(0, x - wide // 2) : x + wide // 2
        ] = -1
        if np.percentile(colour[y : y + high, x : x + wide], 90) > sign.least:
            found.append((x + wide / 2, y + high / 2))


def _pots(red: np.ndarray, green: np.ndarray, blue: np.ndarray) -> list[Place]:
    """The middles of the signs of cauldrons."""
    belly = (red > 75) & (red - green > 40) & (red - blue > 38) & (green < 112)
    most, least = np.maximum(np.maximum(red, green), blue), np.minimum(green, blue)
    grey, found = (most > 58) & (most - np.minimum(red, least) < 40), []
    for (x, y), (rows, _) in _blobs(belly.astype(np.uint8), *BELLY, BELLY_RED):
        above = slice(max(0, rows.start - 9), max(0, rows.start - 1))
        middle = slice(max(0, round(x) - 3), round(x) + 4)
        # On brown ground the sign of the character looks like that as well.
        own = math.dist((x, y), MIDDLE) < 10
        if not own and np.count_nonzero(grey[above, middle]) >= NECK:
            found.append((x, y - POT[1]))
    return found


def _coins(red: np.ndarray, green: np.ndarray, blue: np.ndarray) -> list[Place]:
    """The middles of the signs of mercenaries."""
    import cv2

    gold = (red > 130) & (green > 100) & (blue < 0.62 * green) & (red - green < 75)
    found, dark = [], -(red + green)
    for _, (rows, columns) in _blobs(gold.astype(np.uint8), COIN, COIN, COIN_GOLD):
        x, y = (columns.start + columns.stop) / 2, (rows.start + rows.stop) / 2
        left, top = max(0, round(x) - 9), max(0, round(y) - 9)
        part = dark[top : top + 19, left : left + 19]
        if min(part.shape) < 11:
            continue
        fits = cv2.matchTemplate(part, _drawn(SWORDS), cv2.TM_CCOEFF_NORMED)
        if fits.max() > SWORDS.fit:
            found.append((x, y))
    return found


def _no_signs() -> dict[str, list]:
    return {kind: [] for kind in FIRST}


def _blobs(mask: np.ndarray, wide: tuple[int, int], high: tuple[int, int], least: int):
    """The middles of all parts of a mask that have about this size, and the boxes around them."""
    import cv2

    count, _, stats, centres = cv2.connectedComponentsWithStats(mask, connectivity=8)
    for (left, top, across, down, size), (x, y) in zip(
        stats[1:count], centres[1:count], strict=True
    ):
        if (
            wide[0] <= across <= wide[1]
            and high[0] <= down <= high[1]
            and size >= max(least, 0.5 * across * down)
        ):
            yield (float(x), float(y)), (
                slice(top, top + down),
                slice(left, left + across),
            )


def _oval(light: np.ndarray, at: Place) -> bool:
    """Whether there is a light oval around this place. The names of things shine through the map too, and letters are
    as white as these signs."""
    import cv2

    soft, turns = cv2.GaussianBlur(light, (0, 0), 0.7), np.arange(24) * math.tau / 24

    def around(share: float) -> np.ndarray:
        x, y = (
            np.clip(np.rint(a + share * b * along), 0, SIDE - 1).astype(int)
            for a, b, along in zip(
                at, OVAL, (np.cos(turns), np.sin(turns)), strict=True
            )
        )
        return soft[y, x]

    line = np.max([around(share) for share in (0.8, 0.9, 1.0, 1.1, 1.2)], axis=0)
    beyond = np.min([around(share) for share in (1.4, 1.5, 1.6)], axis=0)
    sides = (line > OVAL_LIGHT) & (line - beyond > LIGHTER)
    return np.count_nonzero(sides) >= SIDES


def _ridge(light: np.ndarray, size: float) -> tuple[np.ndarray, np.ndarray]:
    """How much lighter each place is than what is beside it, if it is on a line of about this width, and how many times
    more it bends across the line than along it."""
    import cv2

    soft = cv2.GaussianBlur(light, (0, 0), size)
    over = cv2.Sobel(soft, cv2.CV_32F, 2, 0, ksize=3) / 4
    down = cv2.Sobel(soft, cv2.CV_32F, 0, 2, ksize=3) / 4
    both = cv2.Sobel(soft, cv2.CV_32F, 1, 1, ksize=3) / 4
    middle, spread = (over + down) / 2, np.sqrt(((over - down) / 2) ** 2 + both**2)
    across, along = spread - middle, np.abs(middle + spread)
    return np.maximum(across, 0) * size**2 * 2, across / np.maximum(along, 0.15)


def _lines(
    tone: np.ndarray, size: float, enough: tuple[float, float], least: int
) -> tuple[np.ndarray, np.ndarray]:
    """The lines of about this width that have enough of a tone everywhere, and more at one place at least, and that are
    so long. And all that could be pieces of such lines."""
    import cv2

    (strength, bend), (weak, strong) = _ridge(np.maximum(tone, 0), size), enough
    line = (strength > strong) | (strength > weak) & (bend > STRAIGHT)
    mask = line.astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    keep = np.zeros(count, bool)
    keep[np.unique(labels[strength > strong])] = True
    keep &= np.maximum(stats[:, 2], stats[:, 3]) >= least
    keep[0] = False
    return keep[labels], mask > 0


def _grown(grey: np.ndarray, blues: np.ndarray, sure: np.ndarray) -> np.ndarray:
    """The grey parts of the thick line, with all that is connected to them in its own colour. Without anything of which
    that is sure they are rocks."""
    import cv2

    both = (grey | blues).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(both, connectivity=8)
    keep = np.maximum(stats[:, 2], stats[:, 3]) >= SHORTEST_GREY
    keep &= np.bincount(labels[grey & ~blues], minlength=count) >= GREYS
    keep &= np.bincount(labels[sure], minlength=count) >= SPOT
    keep[0] = False
    return keep[labels]


def _join(rim: np.ndarray, walls: np.ndarray) -> None:
    """Lets the thick line go on to the walls that are close to its ends."""
    import cv2

    around, down = (2 * ENDS + 1,) * 2, np.arange(SIDE, dtype=np.float32)[:, None]
    here = rim.astype(np.float32)
    count, x, y = (
        cv2.boxFilter(what, -1, around, normalize=False, borderType=cv2.BORDER_CONSTANT)
        for what in (here, here * down.T, here * down)
    )
    # At an end all of the line around is on one side.
    count = np.maximum(count, 1)
    off = np.hypot(x / count - down.T, y / count - down) * (rim > 0)
    number, labels = cv2.connectedComponents((off > 0.35 * ENDS).astype(np.uint8))
    for n in range(1, number):
        y, x = np.unravel_index(np.argmax(off * (labels == n)), off.shape)
        top, left = max(0, y - JOINS), max(0, x - JOINS)
        there = walls[top : y + JOINS + 1, left : x + JOINS + 1]
        pieces, those = cv2.connectedComponents(there)
        for piece in range(1, pieces):
            rows, columns = np.nonzero(those == piece)
            far = np.hypot(rows + top - y, columns + left - x)
            k = np.argmin(far)
            if far[k] <= JOINS:
                to = int(columns[k] + left), int(rows[k] + top)
                cv2.line(rim, (int(x), int(y)), to, 1)


def _long(mask: np.ndarray, least: int) -> np.ndarray:
    """Only those parts of a mask that are so long at least."""
    import cv2

    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    keep = np.maximum(stats[:, 2], stats[:, 3]) >= least
    keep[0] = False
    return keep[labels].astype(np.uint8)


def _held(edge: Place) -> list[bool]:
    """Which coordinates of a sign at the edge can be any larger ones, as seen from the character."""
    return [abs(step) > HELD - 3 for step in edge]


def _beyond(edge: Place, guess: Place, most: float) -> Place:
    """Where that is of which the sign stands there at the edge, both as seen from the character. A coordinate that is
    not held is the right one. The other one is farther out, and it is taken from the guess as far as that can be true:
    farther away than `most` it is not."""
    held = _held(edge)
    way = [
        math.copysign(max(abs(far), HELD), step) if stuck else step
        for step, far, stuck in zip(edge, guess, held, strict=True)
    ]
    fixed = sum(step**2 for step, stuck in zip(way, held, strict=True) if not stuck)
    rest = sum(step**2 for step in way) - fixed
    if rest and fixed + rest > most**2:
        share = math.sqrt(max(most**2 - fixed, 0) / rest)
        way = [
            math.copysign(max(abs(step) * share, HELD), step) if stuck else step
            for step, stuck in zip(way, held, strict=True)
        ]
    return way[0], way[1]


def _behind(lines: np.ndarray, hidden: np.ndarray, trail: np.ndarray) -> np.ndarray:
    """The pieces of lines that nobody has seen because a name or a sign is over them, as a mask. No line ends there,
    and so each piece goes from the end of one line to that of another one. `trail` is where the character has been.
    """
    import cv2

    found, around = np.zeros(lines.shape, np.uint8), np.ones((3, 3), np.uint8)
    # A speck is no end of a wall.
    lines = _long(lines, SPECK)
    count, places, stats, _ = cv2.connectedComponentsWithStats(
        hidden.astype(np.uint8), connectivity=8
    )
    more = math.ceil(TAIL)
    for number in range(1, count):
        x, y, wide, high = stats[number, :4]
        left, top = max(0, x - more), max(0, y - more)
        part = slice(top, y + high + more), slice(left, x + wide + more)
        beside = cv2.dilate((places[part] == number).astype(np.uint8), around)
        count_there, labels, _, middles = cv2.connectedComponentsWithStats(
            beside & lines[part]
        )
        rows, columns = np.nonzero(lines[part])
        cells, groups = np.stack([columns, rows], 1), labels[rows, columns]
        lined = cv2.connectedComponents(lines[part], connectivity=8)[1][rows, columns]
        ends = {}
        # The first one is all that is not beside it.
        for n in range(1, count_there):
            touching = cells[groups == n]
            same = cells[lined == lined[groups == n][0]]
            # It can go along there for a while and end at one side.
            one = touching[np.argmax(np.hypot(*(touching - middles[n]).T))]
            two = touching[np.argmax(np.hypot(*(touching - one).T))]
            long = math.dist(one, two) > TAIL
            for k, end in enumerate((one, two) if long else (middles[n],)):
                way = end - same[np.hypot(*(same - end).T) < TAIL].mean(0)
                # If the line is on both sides, it only goes past.
                if np.hypot(*way) > PAST:
                    ends[n, k] = end.astype(float), way / np.hypot(*way)
        pairs = []
        for n, m in itertools.combinations(ends, 2):
            if n[0] == m[0]:
                continue
            (one, way), (two, back) = ends[n], ends[m]
            across, far = two - one, math.dist(one, two)
            turns = min(way @ across, -back @ across) < POINTS * far
            if not turns or far < CORNER:
                pairs.append((turns, far, n, m))
        pieces = []

        def goes(one: np.ndarray, two: np.ndarray) -> bool:
            """Adds the piece between two places, if it can be one."""
            if math.dist(one, two) > LONGEST:
                return False
            piece = _beyond_trail(one + (left, top), two + (left, top), trail)
            pieces.extend([piece] if piece else [])
            return bool(piece)

        for *_, n, m in sorted(pairs):
            if n in ends and m in ends and goes(ends[n][0], ends[m][0]):
                del ends[n], ends[m]
        for n, (one, way) in ends.items():
            # What is left can only go to a line that goes past.
            others = cells[(groups > 0) & (groups != n[0])] - one
            far = np.hypot(*others.T)
            others, far = (what[others @ way > POINTS * far] for what in (others, far))
            if len(far):
                goes(one, one + others[np.argmin(far)])
        for piece in pieces:
            cv2.polylines(found, [np.rint(piece).astype(np.int32)], False, 1)
    return found


def _beyond_trail(one: np.ndarray, two: np.ndarray, trail: np.ndarray) -> list:
    """The piece of a line between two places that the character has always stayed on one side of. Nothing if it has
    gone through there."""
    far = math.dist(one, two)
    along = (two - one) / far
    aside = np.array([-along[1], along[0]])
    past, off = (trail - one) @ along, (trail - one) @ aside
    # The character touches the wall when it walks along it, and where that bends it is on the other side of a straight
    # line.
    bend = max(BEND[0], BEND[1] * far)
    away = np.flatnonzero(np.abs(off) > bend)
    for n in np.flatnonzero(np.diff(np.sign(off[away]))):
        there = slice(away[n], away[n + 1] + 1)
        here, step = off[there][:-1], np.diff(off[there])
        turned = np.flatnonzero((here < 0) != (here + step < 0))
        share = -here[turned] / step[turned]
        through = past[there][turned] + share * np.diff(past[there])[turned]
        if np.any((through > 0) & (through < far)):
            return []
    # Which side that is, tells where it was beside this piece. If it was no farther away there, it went back there at
    # last.
    beside = (past > 0) & (past < far)
    main = np.sign(off[away[beside[away]]] if beside[away].any() else off[away[-1:]])
    if not len(main) or main.min() < main.max():
        return [one, two]
    # From here on it counts how far it was on the other side, right beside this piece. The wall goes around all of
    # that.
    aside, off = -main[0] * aside, -main[0] * off
    close = np.flatnonzero(beside & (off > -1) & (off < bend))
    highest: dict[int, float] = {}
    for n in close:
        highest[round(past[n])] = max(off[n], highest.get(round(past[n]), -1))
    around = [one + n * along + (highest[n] + 1.5) * aside for n in sorted(highest)]
    return [one, *around, two]


def _mended(lines: np.ndarray, trail: np.ndarray) -> np.ndarray:
    """The pieces of lines that were not seen though nothing is over them, as a mask. The line around the ground has no
    end. Where one ends, it goes on to the line that it points to, if that is close. Beside a doorway lines turn round,
    and in a narrow way they go past each other, but none of them ends there. `trail` is where the character has been.
    """
    import cv2

    found, here = np.zeros(lines.shape, np.uint8), lines.astype(np.uint8)
    # Only where all cells beside one are on the same side.
    beside = cv2.filter2D(here, -1, BESIDE, borderType=cv2.BORDER_CONSTANT)
    rows, columns = np.nonzero(here & cv2.LUT(beside, TIPS))
    if not len(rows):
        return found
    # The squares around all of these cells, and what is connected with the middle of each.
    size = 2 * AROUND + 1
    squares = np.lib.stride_tricks.sliding_window_view(
        np.pad(lines, AROUND), (size, size)
    )
    squares = squares[rows, columns]
    line = np.zeros_like(squares)
    line[:, AROUND, AROUND] = True
    while True:
        more = line.copy()
        more[:, 1:] |= line[:, :-1]
        more[:, :-1] |= line[:, 1:]
        wider = more.copy()
        wider[:, :, 1:] |= more[:, :, :-1]
        wider[:, :, :-1] |= more[:, :, 1:]
        wider &= squares
        if (wider == line).all():
            break
        line = wider
    # Where it crosses the border of the square, all the way round.
    side = range(size - 1)
    border = [(0, n) for n in side] + [(n, size - 1) for n in side]
    border += [(size - 1 - down, size - 1 - right) for down, right in border]
    down, right = np.array(border).T
    crosses = line[:, down, right]
    once = (crosses & ~np.roll(crosses, 1, 1)).sum(1) == 1
    # A thin wall that ends looks like a thick line.
    solid = np.pad(cv2.erode(here, np.ones((3, 3), np.uint8)), 2)
    solid = np.lib.stride_tricks.sliding_window_view(solid, (5, 5))[rows, columns]
    thin = ~solid.any((1, 2))
    steps, count = np.arange(size) - AROUND, line.sum((1, 2))
    way = -np.stack([line.sum(1) @ steps, line.sum(2) @ steps], 1) / count[:, None]
    # And only where another line is close.
    close = np.hypot(*np.meshgrid(steps, steps)) <= MENDS
    other = (squares & ~line & close).any((1, 2))
    for n in np.flatnonzero(once & thin & other & (np.hypot(*way.T) > PAST)):
        # What it points to that is no part of it.
        off = np.argwhere(squares[n] & ~line[n])[:, ::-1] - AROUND
        far = np.hypot(*off.T)
        points = off @ way[n] > POINTS * far * np.hypot(*way[n])
        off, far = off[(far <= MENDS) & points], far[(far <= MENDS) & points]
        if not len(off):
            continue
        one = np.array([columns[n], rows[n]], float)
        piece = _beyond_trail(one, one + off[np.argmin(far)], trail)
        if piece:
            cv2.polylines(found, [np.rint(piece).astype(np.int32)], False, 1)
    return found


def _tips() -> tuple[np.ndarray, np.ndarray]:
    """What each cell beside another one counts, and for each sum of these whether that can be the end of a line: then
    all of them are on the same side."""
    around = (0, 0), (0, 1), (0, 2), (1, 2), (2, 2), (2, 1), (2, 0), (1, 0)
    counts = np.zeros((3, 3), np.float32)
    for n, at in enumerate(around):
        counts[at] = 2**n
    there = np.arange(256)[:, None] >> np.arange(8) & 1
    starts = (there & ~np.roll(there, 1, 1) & 1).sum(1)
    return counts, ((starts == 1) & (there.sum(1) <= 4)).astype(np.uint8)


BESIDE, TIPS = _tips()


def _tight(lines: np.ndarray) -> np.ndarray:
    """Two cells of a line can touch at a corner only. Nobody gets through there, and so one beside them counts too."""
    lines = lines.copy()
    a, b, c, d = lines[:-1, :-1], lines[:-1, 1:], lines[1:, :-1], lines[1:, 1:]
    b |= a & d & ~c
    a |= b & c & ~d
    return lines


def _ellipse(share: float) -> np.ndarray:
    """What the character uncovers from where it stands, times a share, as a mask of the square."""
    down, across = np.mgrid[0:SIDE, 0:SIDE]
    x, y = MIDDLE
    wide, high = (share * reach * UNIT for reach in UNCOVERED)
    return (((across - x) / wide) ** 2 + ((down - y) / high) ** 2 < 1).astype(np.uint8)


# The thick line stays where it is as long as it is farther away than the character sees. Then what the character has
# uncovered, and nobody can doubt it. The thick line consists of straight pieces, and so it comes a little closer than
# that. But it is never as close as this.
NEARBY, SEEN, CLOSE = _ellipse(1.06), _ellipse(0.94), _ellipse(0.82)


MASKS = "walls", "rim", "passed", "been", "known", "looked", "blocked"


class Chart:
    def __init__(self) -> None:
        size = FIRST_SIZE, FIRST_SIZE
        self.walls, self.rim = (np.zeros(size, np.float32) for _ in range(2))
        # What the character has uncovered on its way, all of that where the thick line cannot be, and with it all else
        # where every line was to be seen that is there.
        self.passed, self.been, self.known = (
            np.zeros(size, np.uint8) for _ in range(3)
        )
        # What was on the small map so far, and where the character could not walk although there is no wall.
        self.looked, self.blocked = (np.zeros(size, np.uint8) for _ in range(2))
        # The place that the first row and column of all these are for, and that of the square's corner at the last
        # look.
        self.origin = 0, 0
        self.corner = FIRST_SIZE // 2 - round(MIDDLE[0]), FIRST_SIZE // 2 - round(
            MIDDLE[1]
        )
        # Where the character was at each look, and at the last one that told something new.
        self.trail: list[Place] = []
        self.drawn: Place | None = None
        self.signs: dict[str, list[Sign]] = _no_signs()
        # What the character has not been close to, but its sign was at the edge. The places are not much more than
        # directions.
        self.hints: dict[str, list[Sign]] = _no_signs()
        # How well the last look has fitted, how well they usually do, and how many in a row have not.
        self.fit, self.usual, self.misfits = 0.0, USUAL, 0

    @property
    def at(self) -> Place:
        return self.corner[0] + MIDDLE[0], self.corner[1] + MIDDLE[1]

    def seen(self, kind: str) -> list[Sign]:
        """The signs of a kind that nobody can doubt."""
        return [sign for sign in self.signs[kind] if sign.sure > SURE]

    def add(self, marks: Marks, expected: Place = (0.0, 0.0)) -> bool:
        """Takes in one more look. `expected` is how far the character should have walked since the last one. False if
        the look does not fit to the chart."""
        if self.trail:
            self._room()
            moved = self._moved(marks, expected)
            if moved is None:
                self.misfits += 1
                return False
            self.corner = self.corner[0] + moved[0], self.corner[1] + moved[1]
        self.misfits = 0
        self.take_in(marks)
        return True

    def take_in(self, marks: Marks) -> None:
        """Adds what a look shows at the place where the square is now."""
        self.trail.append(self.at)
        if self.drawn is None or math.dist(self.drawn, self.at) > MOVED:
            self.drawn = self.at
            self._draw(marks)
        for kind, places in marks.far.items():
            seen = [(x - MIDDLE[0], y - MIDDLE[1]) for x, y in places]
            self._follow(kind, seen, marks.hidden)

    def still(self, marks: Marks) -> bool:
        """Whether the character is still where the last look was taken, for going on with an older chart."""
        if not self.trail or self._moved(marks, (0.0, 0.0)) is None:
            return False
        return self.fit > SAME_PLACE * self.usual

    def _part(self) -> tuple[slice, slice]:
        """Where the square is in the masks."""
        x, y = self.corner[0] - self.origin[0], self.corner[1] - self.origin[1]
        return slice(y, y + SIDE), slice(x, x + SIDE)

    def _room(self) -> None:
        """Makes the chart larger before the character comes to its end."""
        rows, columns = self._part()
        spare = 2 * max(REACHES) + 8
        if (
            min(rows.start, columns.start) > spare
            and max(rows.stop, columns.stop) < len(self.walls) - spare
        ):
            return
        for name in MASKS:
            setattr(self, name, np.pad(getattr(self, name), MORE))
        self.origin = self.origin[0] - MORE, self.origin[1] - MORE

    def _moved(self, marks: Marks, expected: Place) -> tuple[int, int] | None:
        """How far the square has moved on the chart since the last look."""
        import cv2

        most = max(REACHES)
        guess = tuple(max(-most, min(most, round(step))) for step in expected)
        still = marks.walls | (marks.rim & (1 - NEARBY))
        if int(still.sum()) < FEWEST:
            self.fit = 0.0
            return guess

        def soft(mask: np.ndarray) -> np.ndarray:
            return cv2.GaussianBlur(mask.astype(np.float32), (0, 0), 1.3)

        lines = soft(still)[TOP:BOTTOM, LEFT:RIGHT]
        whole = float((lines * lines.max()).sum())
        rows, columns = self._part()
        for reach, enough in REACHES.items():
            # From where the character was to where it should be by now, and so far around that.
            (left, right), (up, down) = (
                (min(0, step) - reach, max(0, step) + reach) for step in guess
            )
            part = (
                slice(rows.start + TOP + up, rows.start + BOTTOM + down),
                slice(columns.start + LEFT + left, columns.start + RIGHT + right),
            )
            there = soft((self.walls[part] > SURE) | (self.rim[part] > SURE))
            both = cv2.matchTemplate(there, lines, cv2.TM_CCORR)
            # A line can be there now that nobody could see before, but one that was there cannot be anywhere else.
            known = self.known[part].astype(np.float32) * float(lines.max())
            seen = cv2.matchTemplate(known, lines, cv2.TM_CCORR)
            x, y = np.meshgrid(np.arange(left, right + 1), np.arange(up, down + 1))
            off = np.hypot(x - guess[0], y - guess[1]) / OFF
            here = np.unravel_index(np.argmin(off), off.shape)
            if seen[here] < 0.25 * whole and both.max() < 0.2 * whole:
                # All that is to be seen here is new.
                self.fit = 0.0
                return guess
            share = both / np.maximum(seen, 0.3 * whole)
            cost = UNEXPECTED * np.where(off < 1, off**2, 2 * off - 1)
            best = np.unravel_index(np.argmax(share - cost), share.shape)
            self.fit, moved = float(share[best]), (int(x[best]), int(y[best]))
            # At the end of a reach it could fit even better beyond that.
            ends = moved[0] in (left, right) or moved[1] in (up, down)
            if self.fit >= enough * self.usual and not (ends and reach < most):
                self.usual = max(LEAST_USUAL, 0.9 * self.usual + 0.1 * self.fit)
                return moved
        return None

    def _draw(self, marks: Marks) -> None:
        import cv2

        part = self._part()
        been, passed = self.been[part], self.passed[part]
        been |= CLOSE
        passed |= SEEN
        # The thick line is never where the character has been.
        walls, rim, clear = marks.walls, marks.rim & (1 - been), marks.hidden == 0
        around = np.ones((2 * BORDERS + 1,) * 2, np.uint8)
        beside = cv2.dilate(marks.rim, around) > 0
        for lines, seen, most, less in (
            (self.walls[part], walls > 0, SUREST, LESS_SURE),
            (self.rim[part], rim > 0, 1, FADES),
        ):
            stays = marks.faint | (beside & (lines > WELL_KNOWN))
            gone = ~seen & clear & ~stays
            lines[gone] = np.maximum(lines[gone] - less, 0)
            lines[seen] = np.minimum(most, lines[seen] + SURER)
        self.rim[part][been > 0] = 0
        still = walls | (rim & (1 - NEARBY))
        self.known[part] |= cv2.dilate(still, np.ones((7, 7), np.uint8)) | SEEN
        # A little less than that, so that every line goes beyond it.
        inside = slice(TOP + EVEN, BOTTOM - EVEN), slice(LEFT + EVEN, RIGHT - EVEN)
        looked, clear = self.looked[part][inside], clear[inside]
        looked |= ON_MAP
        looked[clear] |= CLEAR
        for kind, places in marks.signs.items():
            found = [(self.corner[0] + x, self.corner[1] + y) for x, y in places]
            self._note(kind, found, marks.hidden)

    def _note(self, kind: str, places: list[Place], hidden: np.ndarray) -> None:
        """Gets surer of the signs that are seen again, and forgets what was something else that shone through."""
        signs = self.signs[kind]
        for sign in signs:
            near = min(
                places, key=lambda place: math.dist(place, sign.at), default=None
            )
            if near and math.dist(near, sign.at) < SAME * UNIT:
                sign.at, sign.guessed = near, False
                sign.sure = min(1, sign.sure + SURER)
                places.remove(near)
                continue
            x, y = (
                round(sign.at[0]) - self.corner[0],
                round(sign.at[1]) - self.corner[1],
            )
            inside = (
                LEFT + EDGE + 5 < x < RIGHT - EDGE - 5
                and TOP + EDGE + 5 < y < BOTTOM - EDGE - 5
            )
            if inside and not sign.name and not hidden[y, x]:
                sign.sure *= FADE
        signs[:] = [sign for sign in signs if sign.sure > 0.1] + [
            Sign(place, FIRST[kind]) for place in places
        ]

    def _follow(self, kind: str, places: list[Place], hidden: np.ndarray) -> None:
        """Keeps track of what has its sign at the edge. `places` are those of the signs there, as seen from the
        character."""
        here, reach = self.at, IN_RANGE * UNIT
        signs, hints = self.signs[kind], self.hints[kind]

        def edge(sign: Sign) -> Place:
            x, y = (
                max(-HELD, min(HELD, a - b)) for a, b in zip(sign.at, here, strict=True)
            )
            return x, y

        def covered(sign: Sign) -> bool:
            (x, y), (wide, high) = edge(sign), SIGN
            x, y = round(x + MIDDLE[0]), round(y + MIDDLE[1])
            over = hidden[y - high : y + high + 1, x - wide : x + wide + 1]
            return over.mean() > OVER

        found: dict[int, int] = {}
        for far, n, m in sorted(
            (math.dist(edge(sign), place), n, m)
            for n, sign in enumerate([*signs, *hints])
            for m, place in enumerate(places)
        ):
            if far < SAME_AT_EDGE and n not in found and m not in found.values():
                found[n] = m
        for n, sign in enumerate(hints, len(signs)):
            way = sign.at[0] - here[0], sign.at[1] - here[1]
            if n in found:
                way = _beyond(places[found[n]], way, reach)
                sign.sure = min(1, sign.sure + SURER)
                if sign.sure > TWICE and not any(_held(places[found[n]])):
                    # It stands where it is, and so it is as good as any other sign.
                    signs.append(Sign((here[0] + way[0], here[1] + way[1]), sign.sure))
                    sign.sure = 0
            elif any(math.dist(sign.at, other.at) < UNIT for other in signs):
                # Now it is on the small map itself.
                sign.sure = 0
            elif (far := math.hypot(*way)) < reach and not covered(sign):
                sign.sure *= LASTING
                if far > 0.95 * reach or sign.sure < MISSED:
                    way = tuple(1.01 * reach / max(far, 1) * step for step in way)
            sign.at = here[0] + way[0], here[1] + way[1]
        hints[:] = [sign for sign in hints if sign.sure > 0.1]
        for m, place in enumerate(places):
            if m in found.values():
                continue
            # If somebody has been here before the chart was begun, it can be closer or farther away. The next looks
            # tell.
            way = _beyond(place, (reach, reach), NOTICED * UNIT)
            hints.append(Sign((here[0] + way[0], here[1] + way[1]), FIRST[kind]))

    def hinted(self, kind: str) -> list[Sign]:
        """What was at the edge for more than one look."""
        return [sign for sign in self.hints[kind] if sign.sure > TWICE]

    def fresh(self, places: list[Place]) -> list[float]:
        """How much of the ground around each place the character has never been close to, as a share. If anything with
        a sign was in the rest, the small map would have shown it."""
        import cv2

        size, reach = COARSE * UNIT, round(NOTICED / COARSE)
        cells = np.array([*self.trail, *places]) / size
        cells = np.rint(cells - cells.min(axis=0)).astype(int) + reach + 1
        trail, goals = cells[: len(self.trail)], cells[len(self.trail) :]
        been = np.ones(cells.max(axis=0)[::-1] + reach + 2, np.uint8)
        been[trail[:, 1], trail[:, 0]] = 0
        new = cv2.distanceTransform(been, cv2.DIST_L2, 5) > reach
        down, across = np.mgrid[-reach : reach + 1, -reach : reach + 1]
        disc = np.hypot(across, down) <= reach
        return [
            float(
                new[y - reach : y + reach + 1, x - reach : x + reach + 1][disc].mean()
            )
            for x, y in goals
        ]

    def forget(self, marks: Marks, nearby: bool = False) -> None:
        """Forgets all lines and all ground but what this look shows, or only the lines nearby. The signs stay, and
        where the character has been."""
        if nearby:
            for mask in (self.walls, self.rim, self.blocked):
                mask[self._part()] = 0
        else:
            for name in MASKS:
                getattr(self, name)[:] = 0
        self.drawn = self.at
        self._draw(marks)

    def block(self, way: Place, size: float, start: Place | None = None) -> None:
        """Notes that there is something of about this size in front of the character, or of another place, if it walks
        in this direction."""
        import cv2

        length, ahead = math.hypot(*way) or 1.0, (size + TOUCHES) * UNIT
        x, y = (
            round(at + ahead * step / length - first)
            for at, step, first in zip(start or self.at, way, self.origin, strict=True)
        )
        cv2.circle(self.blocked, (x, y), round(size * UNIT), 1, -1)

    def shun(self, at: Place, size: float) -> None:
        """Notes that the character should not go to a place, and not past it. Half of the way there stays free."""
        reach = round(size * UNIT)
        x, y = (round(a - b) for a, b in zip(at, self.origin, strict=True))
        down, across = np.mgrid[-reach : reach + 1, -reach : reach + 1]
        way = np.subtract(at, self.at)
        beyond = across * way[0] + down * way[1] > -(way @ way) / 2
        part = self.blocked[y - reach : y + reach + 1, x - reach : x + reach + 1]
        part[(np.hypot(across, down) <= reach) & beyond] = 1

    def unblock(self, at: Place, size: float) -> None:
        """Forgets all that was taken for something in the way around a place, but no lines."""
        import cv2

        x, y = (round(a - b) for a, b in zip(at, self.origin, strict=True))
        cv2.circle(self.blocked, (x, y), round(size * UNIT), 0, -1)

    def clear(self, at: Place, size: float = 0.15) -> None:
        """Forgets the lines around a place, because a door was opened there. Those that are still there come back."""
        import cv2

        x, y = (round(a - b) for a, b in zip(at, self.origin, strict=True))
        for mask in (self.walls, self.blocked):
            cv2.circle(mask, (x, y), round(size * UNIT), 0, -1)

    def ways(self, narrow: bool = False) -> Ways:
        """`narrow` finds the ways through the narrowest gaps too. Some of these are only pieces of a wall that were not
        seen."""
        return Ways(self, narrow)


class Ways:
    """How far it is from the character to every place that can be reached, at one moment."""

    def __init__(self, chart: Chart, narrow: bool = False) -> None:
        import cv2

        # The part of the chart that was looked at, in cells that are the same ones each time.
        left, top, wide, high = cv2.boundingRect(chart.looked)
        first, above = left // CELL - 1, top // CELL - 1
        wide, high = (left + wide) // CELL + 2 - first, (top + high) // CELL + 2 - above
        part = slice(above * CELL, (above + high) * CELL), slice(
            first * CELL, (first + wide) * CELL
        )
        self.left, self.top = (
            chart.origin[0] + first * CELL,
            chart.origin[1] + above * CELL,
        )

        def small(mask: np.ndarray) -> np.ndarray:
            """How much of each cell is covered."""
            mask = mask.astype(np.uint8) * 255
            return cv2.resize(mask, (wide, high), interpolation=cv2.INTER_AREA) / 255

        walls, rim, passed, looked, blocked = (
            lines[part]
            for lines in (
                chart.walls,
                chart.rim,
                chart.passed,
                chart.looked,
                chart.blocked,
            )
        )
        self.rim = (small(rim > SURE) > 0.2).astype(np.uint8)
        # A place where nobody has been is at the end of what the character has uncovered, or it was seen twice at
        # least.
        inside = (small(passed > 0) > 0).astype(np.uint8)
        ends = cv2.dilate(inside, np.ones((2 * BEYOND + 1,) * 2, np.uint8))
        self.sure = (small(rim > TWICE) > 0.1) | (ends > 0)
        lines = seen = (small(walls > SURE) > 0.12) | (self.rim > 0)
        clear, mapped = small(looked & CLEAR > 0) > 0.9, small(looked & ON_MAP > 0)
        trail = (np.array(chart.trail) - (self.left, self.top)) / CELL - 0.5
        # When all lines were forgotten, the character has come from farther away than what is known now.
        beside = ((trail < 0) | (trail > (wide - 1, high - 1))).any(axis=1)
        trail = (
            trail[min(len(trail), np.flatnonzero(beside)[-1] + 2) - 1 :]
            if beside.any()
            else trail
        )
        if not narrow:
            hidden = (mapped > 0.9) & ~clear & ~lines
            lines = lines | (_behind(lines.astype(np.uint8), hidden, trail) > 0)
            lines = lines | (_mended(lines, trail) > 0)
        lines = _tight(lines)
        self.narrow, closed = narrow, lines.astype(np.uint8)
        walked = np.zeros_like(closed)
        cv2.polylines(walked, [np.rint(trail).astype(np.int32)], False, 1)
        signs = np.zeros_like(lines)
        for sign in chart.seen(EXIT):
            # The sign stands on the line, and hides it.
            (x, y), (across, down) = self.cell(sign.at), HIDES
            signs[
                max(0, y - down) : y + down + 1, max(0, x - across) : x + across + 1
            ] = True
        closed[signs] = 1
        # What was seen from close by, what was only on the map, and where a line can be that nobody has seen so far.
        sure = cv2.dilate(inside, np.ones((5, 5), np.uint8)) > 0
        unseen = ~clear & (cv2.dilate(walked, np.ones((7, 7), np.uint8)) == 0)
        # Before the chart was begun, somebody can have been where there are lines, but nobody was where there are none.
        ring, reach = (np.ones((2 * wide + 1,) * 2, np.uint8) for wide in ELSEWHERE)
        nearby = cv2.dilate(inside, ring)
        nearby |= cv2.dilate((seen & (nearby == 0)).astype(np.uint8), reach)
        ground = sure | (clear & (nearby > 0))
        self.open = ((closed == 0) & ground).astype(np.uint8)
        self.open[small(blocked > 0) > 0.3] = 0
        self._go_back(trail)
        # Where the map ends the ground goes on too.
        self.end = (mapped < 0.9).astype(np.uint8)
        # How many cells it is from each place to the nearest wall.
        self.room = cv2.distanceTransform(self.open | self.end, cv2.DIST_L2, 3)
        self.at, self.start = chart.at, self._start(chart, lines, signs)
        slow = 1 + sum((self.room <= least).astype(np.uint8) for least in NARROW)
        slow[~sure] = np.maximum(slow[~sure], UNSURE)
        slow[unseen] = UNSEEN
        self._flood(slow)

    def _go_back(self, trail: np.ndarray) -> None:
        """The character can go back to wherever it has been. What is in the way there is no wall, or it is none any
        more, like the line of a door that has been opened."""
        import cv2

        _, pieces = cv2.connectedComponents(self.open, None, 8)
        # Half a cell with each step.
        far = np.append(0, np.cumsum(np.abs(np.diff(trail, axis=0)).max(axis=1)))
        steps = np.arange(0, far[-1] + 0.5, 0.5)
        x, y = (np.rint(np.interp(steps, far, trail[:, n])).astype(int) for n in (0, 1))
        along = pieces[y, x]
        turns = [0, *(np.flatnonzero(np.diff(along)) + 1).tolist(), len(along)]
        same: dict[int, int] = {}

        def root(piece: int) -> int:
            while piece in same:
                piece = same[piece]
            return piece

        last = None
        for start, end in itertools.pairwise(turns):
            stretch = slice(start, end)
            wide = max(np.ptp(x[stretch]), np.ptp(y[stretch])) + 1
            # Along a wall it can look as if the character had been behind it for a few steps.
            if not along[start] or wide < WAY_BACK:
                continue
            piece = root(int(along[start]))
            if last and root(last[0]) != piece:
                same[root(last[0])] = piece
                through = y[last[1] : start], x[last[1] : start]
                # That can be right beside a corner of a wall. It leads nowhere else.
                for down, right in set(zip(*through, strict=True)):
                    beside = slice(down - 1, down + 2), slice(right - 1, right + 2)
                    for other in np.unique(pieces[beside]).tolist():
                        if other and root(other) != piece:
                            self.open[beside][pieces[beside] == other] = 0
                self.open[through] = 1
            last = piece, end

    def _start(
        self, chart: Chart, lines: np.ndarray, signs: np.ndarray
    ) -> tuple[int, int]:
        """The cell that the character stands in. Whoever stands there can also leave."""
        x, y = self.cell(chart.at)
        around = slice(max(0, y - 1), y + 2), slice(max(0, x - 1), x + 2)
        if not lines[y, x] and not signs[y, x]:
            self.open[around][~lines[around]] = 1
            return x, y
        # The character touches a wall, or stands in front of an exit. It is on the side that it came from.
        reach = max(HIDES) + 2 if signs[y, x] else 2
        came = next(
            (
                at
                for at in reversed(chart.trail)
                if math.dist(at, chart.at) > CAME_FROM * CELL
            ),
            chart.at,
        )
        top, left = max(0, y - reach), max(0, x - reach)
        rows, columns = np.nonzero(self.open[top : y + reach + 1, left : x + reach + 1])
        cells = [
            (int(p) + left, int(q) + top) for p, q in zip(columns, rows, strict=True)
        ]
        if not cells:
            self.open[around] = 1
            return x, y
        start = min(
            cells,
            key=lambda cell: math.dist(cell, (x, y)) + math.dist(cell, self.cell(came)),
        )
        self.at = self.place(start)
        return start

    def cell(self, at: Place) -> tuple[int, int]:
        return int((at[0] - self.left) // CELL), int((at[1] - self.top) // CELL)

    def place(self, cell: tuple[int, int]) -> Place:
        return self.left + (cell[0] + 0.5) * CELL, self.top + (cell[1] + 0.5) * CELL

    def _flood(self, slow: np.ndarray) -> None:
        """Goes on from the character to the places beside it, and notes after how many steps each place was reached. A
        place that counts so many times can be entered only in every so manieth step."""
        import cv2

        enter = [
            ((self.open > 0) & (turn % slow == 0)).astype(np.uint8)
            for turn in range(TURNS)
        ]
        corners, around = np.ones((3, 3), np.uint8), np.ones((3, 3), np.uint8)
        corners[::2, ::2] = 0
        (x, y), (high, wide) = self.start, self.open.shape
        reached = np.zeros_like(self.open)
        self.far = np.full(self.open.shape, -1, np.int32)
        reached[y, x], self.far[y, x] = 1, 0
        # In one round every place is entered that is beside the others, and nothing gets farther than so many cells. So
        # it is enough to look around those that were reached in the last round.
        left, top, right, bottom = x, y, x + 1, y + 1
        for step in range(TURNS, MOST_STEPS, TURNS):
            left, top = max(0, left - TURNS), max(0, top - TURNS)
            right, bottom = min(wide, right + TURNS), min(high, bottom + TURNS)
            part = slice(top, bottom), slice(left, right)
            here, before = reached[part], reached[part].copy()
            since = np.zeros_like(here)
            for turn in range(1, TURNS + 1):
                grown = cv2.dilate(here, corners if turn % 2 else around)
                np.bitwise_and(grown, enter[turn % TURNS][part], out=grown)
                np.bitwise_or(here, grown, out=here)
                np.add(since, here, out=since)
            new = here > before
            if not new.any():
                break
            self.far[part][new] = step - since[new].astype(np.int32)
            a, b, across, down = cv2.boundingRect(new.astype(np.uint8))
            left, top, right, bottom = (
                left + a,
                top + b,
                left + a + across,
                top + b + down,
            )

    def reach(self) -> float:
        """How far away the farthest place is that can be reached."""
        rows, columns = np.nonzero(self.far >= 0)
        if not len(rows):
            return 0.0
        x, y = self.start
        return float(np.hypot(columns - x, rows - y).max() * CELL)

    def way(self, cell: tuple[int, int]) -> list[Place]:
        """The places from the character to a cell that was reached."""
        (x, y), back = cell, []
        high, wide = self.far.shape
        while True:
            back.append(self.place((x, y)))
            here = self.far[y, x]
            if here <= 0:
                break
            best, lead = None, None
            for a, b in itertools.product((-1, 0, 1), repeat=2):
                p, q = x + a, y + b
                if (
                    (a or b)
                    and 0 <= p < wide
                    and 0 <= q < high
                    and 0 <= self.far[q, p] < here
                ):
                    rank = self.far[q, p] + 0.4 * (a != 0 and b != 0), -self.room[q, p]
                    if best is None or rank < best:
                        best, lead = rank, (p, q)
            if lead is None:
                break
            x, y = lead
        return back[::-1]

    def goals(self) -> list[Goal]:
        """Where the ground goes on and nobody has been yet, or where the map has ended so far, if the character can get
        there."""
        import cv2

        around = np.ones((3, 3), np.uint8)
        reached = cv2.dilate((self.far >= 0).astype(np.uint8), around)
        found = []
        for lines in (self.rim, self.end):
            touched, ends = reached & lines, lines is self.end
            count, labels, stats, _ = cv2.connectedComponentsWithStats(
                cv2.dilate(touched, around), connectivity=8
            )
            rows, columns = np.nonzero(touched)
            pieces: dict[tuple[int, int, int], list[int]] = {}
            for n, key in enumerate(
                zip(labels[rows, columns], rows // PIECE, columns // PIECE)
            ):
                pieces.setdefault(key, []).append(n)
            for (number, *_), piece in pieces.items():
                across, down = stats[number, 2:4] - 2
                if max(across, down) < 2 or len(piece) < 3:
                    continue
                y, x = rows[piece], columns[piece]
                # The place in the middle of the piece.
                n = np.argmin((y - y.mean()) ** 2 + (x - x.mean()) ** 2)
                middle = int(x[n]), int(y[n])
                if cell := self.beside(*middle):
                    sure = ends or np.mean(self.sure[y, x]) > 0.3
                    length = math.hypot(across, down) * CELL
                    ways = self.distance(cell), length, cell
                    found.append(Goal(self.place(middle), *ways, ends, bool(sure)))
        return found

    def distance(self, cell: tuple[int, int]) -> float:
        return float(self.far[cell[1], cell[0]] * CELL * SKEW)

    def beside(self, x: int, y: int, reach: int = 2) -> tuple[int, int] | None:
        """A cell close to this one that was reached, on the side of a line that the character is on."""
        top, left = max(0, y - reach), max(0, x - reach)
        steps = self.far[top : max(0, y + reach + 1), left : max(0, x + reach + 1)]
        rows, columns = np.nonzero(steps >= 0)
        if not len(rows):
            return None
        off = np.hypot(rows + top - y, columns + left - x)
        n = np.argmin(steps[rows, columns] + CLOSER * off)
        return int(columns[n] + left), int(rows[n] + top)

    def to(self, at: Place, reach: float = 0.45) -> Goal | None:
        """The way to a place on the chart, or to one so near to it at most. None if there is none."""
        cell = self.beside(*self.cell(at), round(reach * UNIT / CELL))
        return cell and Goal(at, self.distance(cell), 0.0, cell)

    def ahead(self, way: list[Place], at: Place, most: float = 0.55) -> Place:
        """The farthest place on a way that the character can walk to in a straight line from where it is by now."""
        first = min(range(len(way)), key=lambda n: math.dist(way[n], at))
        best = way[min(len(way) - 1, first + 2)]
        for place in way[first + 2 :]:
            if math.dist(at, place) > most * UNIT:
                break
            if self.straight(at, place):
                best = place
        return best

    def straight(self, one: Place, two: Place) -> bool:
        steps = max(2, int(math.dist(one, two) / 2))
        xs, ys = (
            np.linspace(a, b, steps + 1)[1:] for a, b in zip(one, two, strict=True)
        )
        columns, rows = ((xs - self.left) // CELL).astype(int), (
            (ys - self.top) // CELL
        ).astype(int)
        inside = (
            (rows >= 0)
            & (rows < self.open.shape[0])
            & (columns >= 0)
            & (columns < self.open.shape[1])
        )
        return bool(inside.all() and (self.open[rows, columns] > 0).all())
