"""Where things are that cannot be seen, as the small map in the corner tells.

The small map of a hideout shows all of it, and writes the names of people. The stash has only an icon there, which
looks like that of other chests. But neither moves: once the stash was seen, the names tell from everywhere else where
it is.
"""

from __future__ import annotations

import io
import json
import math
import statistics
from collections.abc import Mapping
from pathlib import Path

from companion import ocr
from companion.ocr import Word, letters
from companion.panels import Point
from companion.scene import DIRECTIONS, MAP_WIDTH
from PIL import Image

FILE = Path(__file__).resolve().parents[1] / "results/companion/places.json"

# The character stands so far from the right edge and the top of the window on the small map, in heights of the window.
CHARACTER = 0.1315, 0.1315
# The letters are only a few pixels high. In a square of so many pixels they are large enough to be read.
READ_SIDE = 780
SHORTEST_NAME = 3
# How long something is on the map that is as long as the window is high, in the world where the character stands. A
# name stands so far above its icon, and that of a thing in the world so far above the ground.
SCALE, ABOVE_ICON, ABOVE_GROUND = 0.055, 0.0125, 0.1
# The camera looks down at an angle: what is higher up in the window is farther away, and smaller. So far above the
# window would be the horizon. Measured with names that were seen from two places of a hideout.
HORIZON = 1.4
# So many names have to say the same, and that is as exact as they are written beside their icons.
FEWEST_NAMES, OFF = 2, 0.6


def ground(at: Point, wide: float, above: float = ABOVE_GROUND) -> Point:
    """How far it is from the character to the thing with a name at a place in the window, to the right and down. This
    and all other ways are given in heights of the window, as long as they are where the character stands.
    """
    x, y = (at[0] - 0.5) * wide, at[1] + above
    near = (0.5 + HORIZON) / (y + HORIZON)
    return x * near, (0.5 + HORIZON) * (1 - near)


def window(way: Point, wide: float, above: float = 0.0) -> Point:
    """The opposite: where the window shows a place on the ground that is so far to the right and down from the
    character, or what is so far above that place."""
    near = 1 - way[1] / (0.5 + HORIZON)
    return 0.5 + way[0] / near / wide, (0.5 + HORIZON) / near - HORIZON - above


def direction(way: Point) -> str:
    return DIRECTIONS[round(math.atan2(way[1], way[0]) * 4 / math.pi) % 8]


def corner(jpeg: bytes) -> list[Word]:
    """The words on the small map, with their places in pixels of the square that is read."""
    with Image.open(io.BytesIO(jpeg)) as image:
        side = round(image.height * MAP_WIDTH)
        square = image.crop((image.width - side, 0, image.width, side))
    size = READ_SIDE, READ_SIDE
    return ocr.read(square.convert("RGB").resize(size, Image.Resampling.BICUBIC))


def on_map(jpeg: bytes) -> dict[str, Point]:
    """The names on the small map in their letters, and the way from the character to each of them."""
    found: dict[str, list[Point]] = {}
    for word in corner(jpeg):
        name = letters(word.text)
        if name.isalpha() and len(name) >= SHORTEST_NAME:
            x, y = (at / READ_SIDE * MAP_WIDTH for at in word.centre)
            across, down = x - MAP_WIDTH + CHARACTER[0], y + ABOVE_ICON - CHARACTER[1]
            found.setdefault(name, []).append((across / SCALE, down / SCALE))
    return {name: ways[0] for name, ways in found.items() if len(ways) == 1}


class Places:
    """What was seen in the hideouts and towns. It is kept for the next time."""

    def __init__(self) -> None:
        # For each area and each thing in it: the way to the thing, and to each name on the map at that moment.
        self.known: dict[str, dict[str, tuple[Point, dict[str, Point]]]] | None = None

    def load(self) -> dict:
        if self.known is None:
            try:
                self.known = json.loads(FILE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.known = {}
        return self.known

    def knows(self, area: str, thing: str) -> bool:
        return thing in self.load().get(area, {})

    def learn(
        self, area: str, thing: str, way: Point, names: Mapping[str, Point]
    ) -> None:
        """Remembers the way to a thing that can be seen now."""
        if area and len(names) >= FEWEST_NAMES:
            self.load().setdefault(area, {})[thing] = way, dict(names)
            FILE.parent.mkdir(parents=True, exist_ok=True)
            FILE.write_text(
                json.dumps(self.known, ensure_ascii=False), encoding="utf-8"
            )

    def find(self, area: str, thing: str, names: Mapping[str, Point]) -> Point | None:
        """The way to a thing that was seen before. None if it was not, or if the player has moved the furniture since
        then. Another player's hideout can have the same name too."""
        if not self.knows(area, thing):
            return None
        way, then = self.known[area][thing]
        moved = [
            (names[name][0] - then[name][0], names[name][1] - then[name][1])
            for name in names.keys() & then.keys()
        ]
        if len(moved) < FEWEST_NAMES:
            return None
        across, down = (statistics.median(axis) for axis in zip(*moved, strict=True))
        agree = sum(math.dist(one, (across, down)) < OFF for one in moved)
        return (way[0] + across, way[1] + down) if agree * 2 > len(moved) else None
