"""Knows the things in the inventory again by their icons.

The game says what lies in a cell only while the pointer rests on it, and looking at all of them takes half a minute. So
everything is read once. The companion keeps its icon under results/companion/icons, and after that a look is enough.
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from companion.panels import Point
from PIL import Image
from PIL.PngImagePlugin import PngInfo

if TYPE_CHECKING:
    import numpy as np

FOLDER = Path(__file__).resolve().parents[1] / "results/companion/icons"

# A cell is compared in so many pixels, whatever its size on the screen. Around it is a rim, so that it can be moved.
CELL, RIM = 48, 3
# It is blurred by so much first, because not every icon lies on whole pixels of the screen.
BLUR = 0.8
# What is compared, in shares of the cell: the number at the top says nothing about the thing, and neither do the lines
# between the cells.
BELOW, EDGE = 0.4, 0.1
# One icon is moved over the other for the best fit, by no more than so many pixels. The steps get smaller.
MOVES, STEP, FINE = 1.5, 0.5, 0.25
# Two icons are the same if their levels differ nowhere by more than this, on the average over a small square. In the
# real game the same thing differs by up to 10 in two cells, whatever the size of the window, and another thing by 45 or
# more. Two tiers of maps are the most alike: they differ by at least 24.
SQUARE, SAME = 7, 15
# They cannot be the same if a rough picture of them, in so many pixels, differs by more on the average.
ROUGH, ROUGHLY = (8, 5), 25
# So many of the known icons that are roughly the same are compared exactly.
MOST_COMPARED = 6


class Known(NamedTuple):
    """What an icon stands for."""

    # Empty if it says no more than that this is no currency: two rings with the same icon have different names.
    name: str
    # Whether several of it can lie in one cell.
    stacks: bool = True


class Kind(NamedTuple):
    """The cells that show the same."""

    icon: np.ndarray
    cells: list[Point]


class Icons:
    """The icons of everything that was read so far, each of them in a file of its own."""

    def __init__(self, folder: Path | None = None) -> None:
        self.folder = folder or FOLDER
        self.kept: list[tuple[Known, Path, np.ndarray, np.ndarray]] | None = None

    def find(self, icon: np.ndarray) -> Known | None:
        """What this icon stands for. None if it was never seen."""
        place = self._place(icon)
        return None if place is None else self._all()[place][0]

    def learn(self, icon: np.ndarray, known: Known) -> None:
        """Keeps what an icon stands for. What was thought of it before was wrong, if it was something else."""
        place = self._place(icon)
        if place is not None:
            before, path, *_ = self._all()[place]
            if before == known:
                return
            del self._all()[place]
            path.unlink(missing_ok=True)
        self.folder.mkdir(parents=True, exist_ok=True)
        # A player who looks into the folder can see what is known, and remove what is wrong.
        name = re.sub(r"[^\w '()-]", "", known.name).strip() or "unnamed"
        numbers = itertools.chain([""], (f" {n}" for n in itertools.count(2)))
        paths = (self.folder / f"{name}{number}.png" for number in numbers)
        path = next(path for path in paths if not path.exists())
        said = PngInfo()
        said.add_text("name", known.name)
        said.add_text("stacks", str(int(known.stacks)))
        Image.fromarray(icon.round().astype("uint8")).save(path, pnginfo=said)
        self._all().append((known, path, icon, _rough(icon)))

    def _place(self, icon: np.ndarray) -> int | None:
        """Which of the kept icons is the same as this one."""
        import numpy as np

        rough = _rough(icon)
        near = sorted(
            (float(np.abs(one[3] - rough).mean()), place)
            for place, one in enumerate(self._all())
        )
        found = [
            (_apart(icon, self._all()[place][2]), place)
            for far, place in near[:MOST_COMPARED]
            if far < ROUGHLY
        ]
        far, place = min(found, default=(SAME + 1, None))
        return place if far <= SAME else None

    def _all(self) -> list[tuple[Known, Path, np.ndarray, np.ndarray]]:
        if self.kept is None:
            self.kept = [
                (known, path, icon, _rough(icon))
                for path in sorted(self.folder.glob("*.png"))
                if (read := _read(path))
                for known, icon in [read]
            ]
        return self.kept


def cut(image: np.ndarray, at: Point, cell: Point) -> np.ndarray:
    """The icon in a cell of the inventory. `at` is its middle and `cell` its size, both as shares of the picture."""
    import cv2
    import numpy as np

    height, width = image.shape[:2]
    x, y, size = at[0] * width, at[1] * height, cell[1] * height
    left, top = max(0, int(x - size)), max(0, int(y - size))
    around = image[top : int(y + size), left : int(x + size)]
    scale, whole = CELL / size, CELL + 2 * RIM
    # The middles of the pixels lie half a pixel from their corners.
    shift = [
        whole / 2 - 0.5 - scale * (x - left - 0.5),
        whole / 2 - 0.5 - scale * (y - top - 0.5),
    ]
    moved = np.array([[scale, 0, shift[0]], [0, scale, shift[1]]])
    blurred = cv2.GaussianBlur(around, (0, 0), BLUR / scale)
    return cv2.warpAffine(blurred, moved, (whole, whole)).astype(np.float32)


def same(one: np.ndarray, other: np.ndarray) -> bool:
    """Whether two icons show the same thing."""
    import numpy as np

    rough = float(np.abs(_rough(one) - _rough(other)).mean())
    return rough < ROUGHLY and _apart(one, other) <= SAME


def grouped(image: Image.Image, cells: Sequence[Point], cell: Point) -> list[Kind]:
    """The cells of the inventory by what they show. The kind with the most of them comes first."""
    import numpy as np

    picture, kinds = np.asarray(image), []
    for at in cells:
        icon = cut(picture, at, cell)
        kind = next((kind for kind in kinds if same(icon, kind.icon)), None)
        if kind:
            kind.cells.append(at)
        else:
            kinds.append(Kind(icon, [at]))
    return sorted(kinds, key=lambda kind: len(kind.cells), reverse=True)


def _shown(icon: np.ndarray) -> np.ndarray:
    """The part of an icon that is compared."""
    down = slice(RIM + round(BELOW * CELL), RIM + round((1 - EDGE) * CELL))
    across = slice(RIM + round(EDGE * CELL), RIM + round((1 - EDGE) * CELL))
    return icon[down, across]


def _rough(icon: np.ndarray) -> np.ndarray:
    import cv2

    return cv2.resize(_shown(icon), ROUGH, interpolation=cv2.INTER_AREA)


def _apart(one: np.ndarray, other: np.ndarray) -> float:
    """By how many levels two icons differ where they differ the most."""
    import cv2
    import numpy as np

    shown = _shown(one)

    def differs(by: Point) -> np.ndarray:
        way = np.float32([[1, 0, by[0]], [0, 1, by[1]]])
        return np.abs(
            shown - _shown(cv2.warpAffine(other, way, other.shape[1::-1]))
        ).mean(axis=2)

    def best(ways: Sequence[float], around: Point) -> Point:
        places = [(around[0] + x, around[1] + y) for x in ways for y in ways]
        return min(places, key=lambda by: float(differs(by).mean()))

    by = best(np.arange(-MOVES, MOVES + STEP / 2, STEP), (0, 0))
    by = best((-FINE, 0, FINE), by)
    return float(cv2.blur(differs(by), (SQUARE, SQUARE)).max())


def _read(path: Path) -> tuple[Known, np.ndarray] | None:
    """What a file holds. None if it is none of those that are written here."""
    import numpy as np

    try:
        with Image.open(path) as image:
            said, icon = image.info, np.asarray(image.convert("RGB"), dtype=np.float32)
    except OSError:
        return None
    if icon.shape != (CELL + 2 * RIM, CELL + 2 * RIM, 3) or "name" not in said:
        return None
    return Known(said["name"], said.get("stacks") == "1"), icon
