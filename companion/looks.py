"""Which things in the inventory are maps.

Nobody has to teach this: while the map tab shows the maps of one kind, everything in its grid is such a map. The
companion keeps how one of them looks under results/companion/looks, and knows it again in the inventory.
"""

from __future__ import annotations

import io
from collections.abc import Iterable
from pathlib import Path

from companion.panels import KIND_NAMES, Panels, Point
from PIL import Image, ImageChops, ImageStat

FOLDER = Path(__file__).resolve().parents[1] / "results/companion/looks"

# A cell is compared in so many pixels, whatever its size on the screen.
CELL = 48
# The stone rim is the same for all tiers. It lies between these distances from the middle, in a square of this size.
RIM, WHOLE = (14, 21), 42
# Only the number in the middle tells one tier from another.
MIDDLE = 24
# By how many of these pixels a map can be off the middle of its cell, and how much smaller or larger it can be drawn.
REACH = 6
SIZES = (0.88, 0.94, 1, 1.06, 1.12)
# Measured with the icons of all tiers: the rims of two maps agree by at least 0.7, and those of other things by at most
# 0.4. The numbers agree by at least 0.92 if the tier is the same, and by at most 0.90 if it is another one.
MAP_ALIKE, KIND_ALIKE = 0.55, 0.91
# By how many levels the pixels of one cell differ on average between two pictures while the same thing lies in it.
SAME_LEVELS = 6


class Looks:
    def __init__(self) -> None:
        self.known: dict[str, Image.Image] = {}
        # The kinds that were seen since the start.
        self.fresh: set[str] = set()
        for kind in KIND_NAMES:
            try:
                look = Image.open(FOLDER / f"{kind}.png").convert("RGB")
            except OSError:
                continue
            if look.size == (CELL, CELL):
                self.known[kind] = look

    def learn(self, jpeg: bytes, found: Panels) -> None:
        """Keeps how a map of the chosen kind looks, once after each start."""
        if not found.maps or not found.chosen or found.chosen in self.fresh:
            return
        look = _cut(_open(jpeg), found.maps[0], found.cell, CELL)
        self.known[found.chosen] = look
        self.fresh.add(found.chosen)
        FOLDER.mkdir(parents=True, exist_ok=True)
        look.save(FOLDER / f"{found.chosen}.png")

    def maps(self, jpeg: bytes, found: Panels) -> list[tuple[Point, str]] | None:
        """The maps in the inventory and their kinds. A kind is empty if it is none of those seen so far.

        None if no map was seen so far, or if the inventory cannot be read.
        """
        if found.bag is None or not self.known:
            return None
        try:
            import cv2
            import numpy as np
        except ImportError:
            return None

        def drawn(look: Image.Image, pixels: int) -> list:
            """The middle of a look, as it is in each of the sizes."""
            return [
                np.asarray(_cut(look, (0.5, 0.5), (1 / size, 1 / size), pixels))
                for size in SIZES
            ]

        def alike(there, parts: list, mask=None) -> float:
            """How well a place agrees with the best of these parts, from -1 to 1."""
            found = [
                cv2.matchTemplate(there, part, cv2.TM_CCOEFF_NORMED, mask=mask)
                for part in parts
            ]
            # An even ground gives no number.
            return float(np.nan_to_num(found, nan=-1, posinf=-1).max())

        y, x = np.mgrid[:WHOLE, :WHOLE] - (WHOLE - 1) / 2
        away = np.hypot(x, y)
        rim = ((away > RIM[0]) & (away < RIM[1])).astype(np.float32)
        rims = drawn(next(iter(self.known.values())), WHOLE)
        numbers = {kind: drawn(look, MIDDLE) for kind, look in self.known.items()}
        image, result = _open(jpeg), []
        for at in found.bag:
            whole, middle = (
                np.asarray(_cut(image, at, found.bag_cell, pixels + 2 * REACH))
                for pixels in (WHOLE, MIDDLE)
            )
            if alike(whole, rims, np.dstack([rim] * 3)) < MAP_ALIKE:
                continue
            fits = {kind: alike(middle, parts) for kind, parts in numbers.items()}
            kind = max(fits, key=fits.get)
            result.append((at, kind if fits[kind] >= KIND_ALIKE else ""))
        return result


def item(jpeg: bytes, at: Point, found: Panels) -> Image.Image:
    """The picture of a cell in the inventory."""
    return cells(jpeg, [at], found)[0]


def cells(jpeg: bytes, spots: Iterable[Point], found: Panels) -> list[Image.Image]:
    """The pictures of some cells in the inventory."""
    image = _open(jpeg)
    return [_cut(image, at, found.bag_cell, CELL) for at in spots]


def same(look: Image.Image, other: Image.Image) -> bool:
    """Whether two pictures of a cell show the same thing."""
    return max(ImageStat.Stat(ImageChops.difference(look, other)).mean) < SAME_LEVELS


def _open(jpeg: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(jpeg))
    # Twice as fine as needed is enough, and the decoder is faster then.
    image.draft("RGB", (image.width * 1000 // image.height, 1000))
    return image.convert("RGB")


def _cut(image: Image.Image, at: Point, cell: Point, pixels: int) -> Image.Image:
    """The part of a picture around the middle of a cell, whose width and height are given as shares of the
    picture's."""
    x, y = at[0] * image.width, at[1] * image.height
    half = cell[1] * image.height * pixels / CELL / 2
    # The part may not reach beyond the picture.
    box = (
        max(0, x - half),
        max(0, y - half),
        min(image.width, x + half),
        min(image.height, y + half),
    )
    return image.resize((pixels, pixels), Image.Resampling.BICUBIC, box)
