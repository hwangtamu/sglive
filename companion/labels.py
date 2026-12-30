"""Finds the names of what lies on the ground by their colours.

The game writes such a name on a small plate of a single colour, which the player's filter has chosen. Above and below
the letters a strip of it is left bare. Nothing else in the world is so even and has such straight edges, so two strips
that belong together are found in a few hundredths of a second, where reading the whole picture would take ten times as
long.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from typing import TYPE_CHECKING, NamedTuple

from companion.filters import Colour, Look
from companion.panels import Point

if TYPE_CHECKING:
    import numpy as np

Box = tuple[float, float, float, float]

# In a picture at least so high every second pixel is enough.
FINE = 1000
# How much a level can differ from what the filter says, for the ground and for the middle of a letter. Letters are
# thin, and their edges mix with the ground. Much of the world is dark, so less is allowed for a ground that is no
# brighter than this. The game does not show every colour as the filter says: what should be (249, 150, 25) is
# (247, 151, 15), with a few levels more or less from one pixel to the next.
NEAR_GROUND, NEAR_DARK, NEAR_INK, DARK = 24, 10, 60, 64
# How high a plate is, in heights of the picture, and how much wider than high at least. The filter says how large the
# letters are, and the largest ones that it can ask for need 0.035.
LOWEST, HIGHEST, WIDER = 0.013, 0.043, 1.5
# A bare strip is at least so high and so long, and at most such a part of the plate. The two of a plate end at the same
# places, more or less. Something can cover a part of one of them, but not more than half of it.
STRIP, RUN, PART, ENDS, HALF = 0.0028, 0.03, 0.4, 0.004, 0.5
# So much of a plate has to be ink at least, without the border, which is so wide. In the game it was never less than
# 0.075, and hardly anything where something else was taken for a plate.
INKED, BORDER = 0.05, 0.0035
# The plate under the pointer is lit up: each level is about so many times what it was, and so much more.
LIT, LIFT = 1.04, 37
# Where nothing is clicked, because buttons and the small map lie over the world there: above, below, and so far to the
# left and below the upper right corner. The name of a monster that is looked at stands at the top too, on such a plate.
ABOVE, BELOW, MAP_WIDTH, MAP_BOTTOM = 0.1, 0.81, 0.27, 0.27


class Label(NamedTuple):
    """The name of something on the ground."""

    # Its left, top, right and bottom, as shares of the window from 0 to 1.
    box: Box
    look: Look
    # What it says, once it was read.
    text: str = ""

    @property
    def at(self) -> Point:
        left, top, right, bottom = self.box
        return (left + right) / 2, (top + bottom) / 2

    def covers(self, at: Point) -> bool:
        left, top, right, bottom = self.box
        return left <= at[0] <= right and top <= at[1] <= bottom


def find(
    pixels: np.ndarray, looks: Iterable[Look], pointer: Point | None = None
) -> list[Label]:
    """The plates with one of these looks in a picture of the window. The one under the pointer is found too, if it is
    said where that is."""
    looks = [*looks]
    found = _find(pixels, looks)
    if pointer is None or not all(0 <= share <= 1 for share in pointer):
        return found
    if any(label.covers(pointer) for label in found):
        # A white one does not change.
        return found
    high = pixels.shape[0]
    # No more than the rows that a plate there can take up. An even number is above them, as half of them are looked at.
    above = max(0, round((pointer[1] - HIGHEST) * high)) // 2 * 2
    rows = pixels[above : round((pointer[1] + HIGHEST) * high)]
    lit = {(ink, _lit(ground)): (ink, ground) for ink, ground in looks}
    for label in _find(rows, lit, high):
        left, top, right, bottom = label.box
        box = left, top + above / high, right, bottom + above / high
        label = Label(box, lit[label.look])
        found += [label] * label.covers(pointer)
    return found


def _lit(colour: Colour) -> Colour:
    return tuple(min(255, round(LIT * level + LIFT)) for level in colour)


def _find(
    pixels: np.ndarray, looks: Iterable[Look], high: int | None = None
) -> list[Label]:
    """The plates in some rows of a picture that is so high."""
    import cv2
    import numpy as np

    high, wide = high or pixels.shape[0], pixels.shape[1]
    step = 2 if high >= FINE else 1
    small = np.ascontiguousarray(pixels[::step, ::step])
    inks: dict[Colour, list[Colour]] = {}
    for colour, ground in looks:
        inks.setdefault(ground, []).append(colour)
    strip = max(2, round(STRIP * high / step)), round(RUN * high / step)
    border, found = round(BORDER * high), []
    for ground, those in inks.items():
        near = NEAR_GROUND if max(ground) > DARK else NEAR_DARK
        mask = _like(small, ground, near)
        if cv2.countNonZero(mask) < 2 * strip[0] * strip[1]:
            continue
        bare = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones(strip, np.uint8))
        count, _, stats, _ = cv2.connectedComponentsWithStats(bare, connectivity=4)
        for box in _pairs(stats[1:count, :4].tolist(), high / step):
            left, top, right, bottom = (at * step for at in box)
            plate = pixels[
                top + border : bottom - border, left + border : right - border
            ]
            if colour := ink(plate, those):
                share = left / wide, top / high, right / wide, bottom / high
                label = Label(share, (colour, ground))
                # Two grounds can be so much alike that one plate is found with both.
                twins = [one for one in found if one.covers(label.at)]
                shown = np.median(plate[: strip[0]].reshape(-1, 3), axis=0)
                if all(_off(ground, shown) < _off(one.look[1], shown) for one in twins):
                    found = [one for one in found if one not in twins] + [label]
    return found


def _off(colour: Colour, shown: Sequence[float]) -> float:
    return max(abs(one - other) for one, other in zip(colour, shown))


def _pairs(strips: Sequence[list[int]], high: float) -> Iterator[tuple[int, ...]]:
    """The boxes of plates, from the left, the top, the width and the height of each bare strip. The picture is so
    high."""
    strips, used = sorted(strips, key=lambda strip: strip[1]), set()
    for one, (left, top, wide, upper) in enumerate(strips):
        if one in used:
            continue
        for other in range(one + 1, len(strips)):
            start, below, long, lower = strips[other]
            whole = below + lower - top
            if whole > HIGHEST * high:
                break
            ends = abs(left - start), abs(left + wide - start - long)
            box = min(left, start), top, max(left + wide, start + long), below + lower
            if (
                whole >= LOWEST * high
                and max(upper, lower) <= PART * whole
                and min(ends) <= ENDS * high
                and min(wide, long) >= HALF * max(wide, long)
                and box[2] - box[0] >= WIDER * whole
            ):
                used.add(other)
                yield box
                break


def reachable(at: Point, wide: float) -> bool:
    """Whether a click at a place goes to the world, and not to something that lies over it. `wide` is how much wider
    than high the window is."""
    x, y = at
    on_map = x > 1 - MAP_WIDTH / wide and y < MAP_BOTTOM
    return ABOVE < y < BELOW and not on_map


def _like(pixels: np.ndarray, colour: Colour, near: int) -> np.ndarray:
    """Which pixels have a colour, more or less."""
    import cv2

    low = tuple(max(0, level - near) for level in colour)
    high = tuple(min(255, level + near) for level in colour)
    return cv2.inRange(pixels, low, high)


def ink(plate: np.ndarray, inks: Iterable[Colour]) -> Colour | None:
    """Which of these colours the letters on a plate have. None if there are no such letters."""
    shares = {one: float(_like(plate, one, NEAR_INK).mean()) / 255 for one in inks}
    best = max(shares, key=shares.get)
    return best if shares[best] >= INKED else None
