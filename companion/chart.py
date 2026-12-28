"""Puts the small map in the corner together to a chart of the area while the character walks, and finds ways on it.

The small map shows only what is near the character, but its lines tell all that matters. Thin ones are walls. The thick
one is where the ground goes on and nobody has been yet. An exit has an orange sign, a waypoint a white one, and a
portal a blue one. So no model is needed to find the way: the character walks to a thick line until there is a sign that
it wants.

All places on the chart are in pixels of the square that the corner of the window is scaled to. A place keeps its
numbers for as long as the chart is used.
"""

from __future__ import annotations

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

# How wide the lines are that are looked for, walls and the thick one, as the spread of the filter. And how much lighter
# than what is beside it a line has to be, everywhere, and at one place at least.
THIN, THICK = 1.1, 2.4
WEAK, STRONG = 9, 17
# A line bends far more across than along.
STRAIGHT = 2.2
# On light ground a line can hardly be seen. Where there is one already, this much is enough to know that it is still
# there.
FAINT = 3
# For a line of a width between the two the wide filter answers so many times as much as the narrow one. The thick line
# is also of a deeper blue, by so much more than what is beside it.
WIDER, TINTED = 1.5, 14
# Shorter ones are parts of a picture.
SHORTEST, SHORTEST_RIM = 13, 12

# The signs. An orange one has nearly no white in it, and that of a portal has so many blue pixels at least.
EXIT, WAYPOINT, PORTAL = "exit", "waypoint", "portal"
MOST_WHITE, FEWEST_BLUE = 20, 50
# Those of waypoints and portals are ovals, of about half this width and height. So light they are, so much lighter than
# what is around them, and on so many sides of 24 at least.
OVAL, OVAL_LIGHT, LIGHTER, SIDES = (9.0, 6.3), 105, 45, 20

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
# How sure a line or a sign gets with each look, how it fades where it is not seen any more, and from when on it counts.
# From this on it was seen twice at least.
SURER, FADE, SURE, TWICE = 0.45, 0.7, 0.4, 0.6
# An orange sign cannot be anything else. One in white has to be seen twice.
FIRST = {EXIT: SURER, WAYPOINT: 0.35, PORTAL: 0.35}
# The world shines through the map and moves many times as fast. So a look tells something new after this many pixels.
MOVED = 1.5
# Two signs that are closer together than this are the same one, in UNITs.
SAME = 0.3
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
# The edge of what the character has uncovered is no farther than so many cells from where it has to be.
BEYOND = 5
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
    way: list[Place]
    # Whether the small map only ends here. Somebody has been there before the chart was begun.
    ends: bool = False
    # What was seen only once can have been something out there that has shone through.
    sure: bool = True


def square(corner: Image.Image) -> np.ndarray:
    """The corner of the window, in the size that everything here is measured in."""
    return np.asarray(
        corner.convert("RGB").resize((SIDE, SIDE), Image.Resampling.BICUBIC)
    )


def shown(square: np.ndarray) -> bool:
    """Whether the small map is there, with the sign of the character in its middle."""
    x, y = map(round, MIDDLE)
    red, green, blue = (
        square[y - 9 : y + 10, x - 9 : x + 10, n].astype(np.int16) for n in range(3)
    )
    orange = (red > 120) & (red - blue > 45) & (red - green > 18)
    return int(orange[3:-3, 3:-3].sum()) >= 14 and int(orange.sum()) < 170


def read(square: np.ndarray) -> Marks:
    """Tells the lines and the signs on the small map, given in RGB.

    The world shines through the map, and so a line is not told by its colour but by its shape: it is lighter than what
    is on both sides of it."""
    import cv2

    colours = square.astype(np.float32)
    red, green, blue = (colours[..., n] for n in range(3))
    # Lines are grey or a pale blue. Fire and gold are dark in one colour at least.
    light = np.minimum(np.minimum(red, green), blue)
    thin, bend = _ridge(light, THIN)
    thick, _ = _ridge(light, THICK)
    strength = np.maximum(thin, thick)
    weak = ((strength > WEAK) & (bend > STRAIGHT)).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(weak, connectivity=8)
    keep = np.zeros(count, bool)
    keep[np.unique(labels[strength > STRONG])] = True
    keep &= np.maximum(stats[:, 2], stats[:, 3]) >= SHORTEST
    keep[0] = False
    lines = keep[labels]
    # Beside a thin line the wide filter answers more than the narrow one, and so the best answers nearby are compared.
    around = np.ones((5, 5), np.uint8)
    wide = cv2.dilate(thick, around) > WIDER * cv2.dilate(thin, around)
    tint, _ = _ridge(np.clip(np.minimum(green, blue) - red, -40, 90), THICK)
    wide |= tint > TINTED

    outside = np.ones((SIDE, SIDE), bool)
    outside[TOP:BOTTOM, LEFT:RIGHT] = False
    # Letters and signs are brighter than any line.
    hidden = cv2.dilate((light > 165).astype(np.uint8), np.ones((9, 9), np.uint8))
    golden = ((red - blue > 80) & (red > 150)).astype(np.uint8)
    hidden |= cv2.dilate(golden, np.ones((7, 7), np.uint8))
    x, y = map(round, MIDDLE)
    hidden[y - 8 : y + 9, x - 8 : x + 9] = 1
    hidden[outside] = 1
    lines[hidden > 0] = False
    rim = _long((wide & lines).astype(np.uint8), SHORTEST_RIM)
    walls = (lines & (cv2.dilate(rim, around) == 0)).astype(np.uint8)

    signs, far = _no_signs(), _no_signs()
    orange = (
        (red > 165) & (red - green > 65) & (red - blue > 95) & (green > 45) & ~outside
    )
    white = (light > 120) & ~outside
    pale = cv2.dilate(
        (white & (blue > 170) & (blue - red > 14)).astype(np.uint8),
        np.ones((3, 3), np.uint8),
    )
    deep = blue - red > 60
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
                kind = (
                    PORTAL if np.count_nonzero(deep[box]) >= FEWEST_BLUE else WAYPOINT
                )
            if kind:
                inside = (
                    LEFT + EDGE < at[0] < RIGHT - EDGE
                    and TOP + EDGE < at[1] < BOTTOM - EDGE
                )
                (signs if inside else far)[kind].append(at)
    near = cv2.dilate(lines.astype(np.uint8), np.ones((9, 9), np.uint8))
    faint = (strength > FAINT) & (near == 0)
    return Marks(_long(walls, 8), rim, hidden, faint, signs, far)


def picture(chart: Chart) -> Image.Image:
    """The chart for people to look at: what was uncovered in brown, walls in white, what nobody has crossed yet in
    blue, where the character got stuck in red, the way that it has come in green, and a ring around each sign.
    """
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
    }.items():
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


def _no_signs() -> dict[str, list]:
    return {EXIT: [], WAYPOINT: [], PORTAL: []}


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


def _long(mask: np.ndarray, least: int) -> np.ndarray:
    """Only those parts of a mask that are so long at least."""
    import cv2

    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    keep = np.maximum(stats[:, 2], stats[:, 3]) >= least
    keep[0] = False
    return keep[labels].astype(np.uint8)


def _ellipse(share: float) -> np.ndarray:
    """What the character uncovers from where it stands, times a share, as a mask of the square."""
    down, across = np.mgrid[0:SIDE, 0:SIDE]
    x, y = MIDDLE
    wide, high = (share * reach * UNIT for reach in UNCOVERED)
    return (((across - x) / wide) ** 2 + ((down - y) / high) ** 2 < 1).astype(np.uint8)


# The thick line stays where it is as long as it is farther away than the character sees. And what nobody can doubt.
NEARBY, SEEN = _ellipse(1.06), _ellipse(0.94)


class Chart:
    def __init__(self) -> None:
        size = FIRST_SIZE, FIRST_SIZE
        self.walls, self.rim = (np.zeros(size, np.float32) for _ in range(2))
        # What the character has uncovered on its way, and with it all else where every line was to be seen that is
        # there.
        self.passed, self.known = (np.zeros(size, np.uint8) for _ in range(2))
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
        # The signs at the edge at the last look, as ways from the character.
        self.far: dict[str, list[Place]] = _no_signs()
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
        self.trail.append(self.at)
        self.far = {
            kind: [(x - MIDDLE[0], y - MIDDLE[1]) for x, y in places]
            for kind, places in marks.far.items()
        }
        if self.drawn is None or math.dist(self.drawn, self.at) > MOVED:
            self.drawn = self.at
            self._draw(marks)
        return True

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
        for name in ("walls", "rim", "passed", "known", "looked", "blocked"):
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
        passed = self.passed[part]
        passed |= SEEN
        # A line where the character has been is a wall, however thick it looks.
        walls, rim, clear = (
            marks.walls | (marks.rim & passed),
            marks.rim & (1 - passed),
            marks.hidden == 0,
        )
        for lines, seen in ((self.walls[part], walls > 0), (self.rim[part], rim > 0)):
            lines[~seen & clear & ~marks.faint] *= FADE
            lines[seen] = np.minimum(1, lines[seen] + SURER)
        self.rim[part][passed > 0] = 0
        still = walls | (rim & (1 - NEARBY))
        self.known[part] |= cv2.dilate(still, np.ones((7, 7), np.uint8)) | SEEN
        looked = self.looked[part]
        # A little less than that, so that every line goes beyond it.
        looked[TOP + EVEN : BOTTOM - EVEN, LEFT + EVEN : RIGHT - EVEN] |= ON_MAP
        looked[clear & (looked > 0)] |= CLEAR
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

    def block(self, way: Place, size: float) -> None:
        """Notes that there is something of about this size in front of the character, if it walks in this direction."""
        import cv2

        length, ahead = math.hypot(*way) or 1.0, (size + TOUCHES) * UNIT
        x, y = (
            round(at + ahead * step / length - first)
            for at, step, first in zip(self.at, way, self.origin, strict=True)
        )
        cv2.circle(self.blocked, (x, y), round(size * UNIT), 1, -1)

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
        lines = (small(walls > SURE) > 0.12) | (self.rim > 0)
        self.narrow, closed = narrow, lines.astype(np.uint8)
        if not narrow:
            # A gap of one or two cells is a piece of a line that was not seen.
            closed = cv2.morphologyEx(
                closed, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8)
            )
        # Two cells of a line can touch at a corner only. Nobody gets through there, and so one beside them is closed
        # too.
        a, b, c, d = closed[:-1, :-1], closed[:-1, 1:], closed[1:, :-1], closed[1:, 1:]
        b |= a & d & (1 - c)
        a |= b & c & (1 - d)
        # The character has walked through this gap.
        trail = np.zeros_like(closed)
        cv2.polylines(
            trail, [np.array([self.cell(at) for at in chart.trail], np.int32)], False, 1
        )
        closed[(trail > 0) & ~lines] = 0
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
        clear = small(looked & CLEAR > 0) > 0.9
        unseen = ~clear & (cv2.dilate(trail, np.ones((7, 7), np.uint8)) == 0)
        self.open = ((closed == 0) & (sure | clear)).astype(np.uint8)
        self.open[small(blocked > 0) > 0.3] = 0
        # Where the map ends the ground goes on too.
        self.end = (small(looked & ON_MAP > 0) < 0.9).astype(np.uint8)
        # How many cells it is from each place to the nearest wall.
        self.room = cv2.distanceTransform(self.open | self.end, cv2.DIST_L2, 3)
        self.at, self.start = chart.at, self._start(chart, lines, signs)
        slow = 1 + sum((self.room <= least).astype(np.uint8) for least in NARROW)
        slow[~sure] = np.maximum(slow[~sure], UNSURE)
        slow[unseen] = UNSEEN
        self._flood(slow)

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
            touched = reached & lines
            count, labels = cv2.connectedComponents(
                cv2.dilate(touched, around), connectivity=8
            )
            for number in range(1, count):
                rows, columns = np.nonzero((labels == number) & (touched > 0))
                if len(rows) < 3:
                    continue
                length = math.hypot(np.ptp(rows) + 1, np.ptp(columns) + 1) * CELL
                # The place in the middle of the stretch.
                n = np.argmin(
                    (rows - rows.mean()) ** 2 + (columns - columns.mean()) ** 2
                )
                middle = int(columns[n]), int(rows[n])
                if cell := self.beside(*middle):
                    ends = lines is self.end
                    sure = ends or np.mean(self.sure[rows, columns]) > 0.3
                    ways = self.distance(cell), length, self.way(cell)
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
        return cell and Goal(at, self.distance(cell), 0.0, self.way(cell))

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
