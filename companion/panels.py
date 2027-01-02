"""The map tab and the inventory, measured in the screenshot.

Many small icons that look alike lie close together there, and a model that looks at the whole window points at the wrong
one. The frame around a grid can be found to the pixel, and everything else has a fixed place next to it.
"""

from __future__ import annotations

import io
from collections.abc import Iterator, Sequence
from typing import NamedTuple

from companion.pictures import encode, pointer_box
from PIL import Image, ImageChops, ImageDraw, ImageStat

Point = tuple[float, float]

# The game draws its panels in proportion to the height of its picture. All sizes below are for this height.
HEIGHT = 1080
# What the title bar of a window, or a strip beside the camera, can take off the top, in points.
TALLEST_BAR = 44


class Layout(NamedTuple):
    """A panel with a grid. One at the right edge of the window is measured from there, in negative numbers."""

    # The line around the grid.
    left: float
    top: float
    right: float
    bottom: float
    # The middle of the first cell, and how far it is to the next one.
    cell: Point
    pitch: float
    columns: int
    rows: int
    # How much higher or lower the grid can be.
    up: float = 0
    down: float = 0


# Measured while the unique maps were chosen, with their own icons above the grid. The other kinds may need less room.
MAPS = Layout(30, 442, 636, 760, (65.8, 482.5), 48.4, 12, 6, up=150, down=60)
BAG = Layout(-656, 586, -8, 858, (-622.2, 614.7), 53, 12, 5)
# At the top of the map tab: two rows with an icon for each tier and two for special maps.
KINDS = [
    (72.2 + 66.7 * column, 189 + 69 * row) for row in (0, 1) for column in range(9)
]
KIND_NAMES = [f"T{tier}" for tier in range(1, 17)] + ["橙色特殊地图", "皇冠传奇地图"]
# On top of the grid: the tabs of its six pages.
PAGES = [(181 + 60.7 * page, 427) for page in range(6)]
# From the middle of an icon or a tab to where a click no longer counts for it.
TILE = 28
# What closes the stash, and the inventory.
MAPS_CROSS, BAG_CROSS = (630, 65), (-36, 64)

# A line is brighter than what lies this far on either side of it. There is a second line only 8 further in.
SIDE, LINE_LEVELS = 4, 15
# How far a line can be from its place in the layout.
REACH = 3
# An item right beside the frame hides that line. The other side gives its place then, if the grid is always at the same
# height, and so many of the lines between the cells are there and stand out by so much. In a full inventory the
# items hide the left line and the lines between them are dark, so only a few stand out: measured 0.27 of them, with
# the left line at 13 of the 15 a line needs. A covered frame has none of them.
INNER_LINES, INNER_LEVELS = 0.25, 8
# The picture in an empty cell varies less. A part of so few pixels tells nothing.
FLAT, FEWEST_PIXELS = 20, 40
# The icon of the chosen kind has a yellow ground, and the others a dark one. This far from its middle in both directions
# there is only the ground, and it is brighter by so much.
CORNER, CHOSEN_LEVELS = 24, 60
# So many icons can be hidden below the pointer or an item's description.
MOST_HIDDEN = 5
# So many maps are listed for the model.
MOST_LISTED = 12
# The longest side of the picture in which a person looks at the places, whatever size the model gets.
MARKED_SIDE = 1280


class Panels(NamedTuple):
    """What is open. Points are shares of the window, from 0 to 1."""

    # The icons above the maps, by name. Empty if the map tab is not open.
    kinds: dict[str, Point] = {}
    chosen: str = ""
    pages: Sequence[Point] = ()
    # Which of those pages is shown, counted from 0. -1 if it cannot be told.
    page: int = -1
    # Half of an icon's width and height.
    tile: Point = (0, 0)
    # The cells with a map in them, from the top of the first column downwards. None if not all can be seen.
    maps: Sequence[Point] | None = None
    # The one the pointer is on.
    pointed: Point | None = None
    # The same two for the inventory.
    bag: Sequence[Point] | None = None
    bag_pointed: Point | None = None
    # Its cells with nothing in them.
    bag_free: Sequence[Point] = ()
    # The width and height of a cell in each of the two grids.
    cell: Point = (0, 0)
    bag_cell: Point = (0, 0)
    # The maps in the inventory and their kinds, which are empty if not known. None if nobody can tell what is a map.
    bag_maps: Sequence[tuple[Point, str]] | None = None
    # Where the inventory begins, from 0 to 1 across the window. 1 if it is closed.
    edge: float = 1
    # The crosses that close the windows.
    crosses: Sequence[Point] = ()

    def turns(self, at: Point) -> bool:
        """Whether a click at a point makes the grid show other maps."""
        others = [place for name, place in self.kinds.items() if name != self.chosen]
        return any(
            abs(at[0] - x) < self.tile[0] and abs(at[1] - y) < self.tile[1]
            for x, y in (*others, *self.pages)
        )

    def roomiest(self) -> Point:
        """The free cell of the inventory with the most free ones around it. A dark item can be taken for a free cell,
        but it has filled ones around it."""
        wide, high = (1.5 * side for side in self.bag_cell)
        return max(
            self.bag_free,
            key=lambda at: sum(
                abs(at[0] - x) < wide and abs(at[1] - y) < high
                for x, y in self.bag_free
            ),
        )

    def room(self) -> Point:
        """Where something of any size can be put down. That is `roomiest` if all around it is free. Otherwise it is the
        middle of the largest free block: what covers several cells hangs with its middle on the pointer, and on a cell
        beside a filled one it would be swapped for what lies there."""
        best, (wide, high) = self.roomiest(), self.bag_cell
        left, top = min(x for x, _ in self.bag_free), min(y for _, y in self.bag_free)
        free = {
            (round((x - left) / wide), round((y - top) / high)): (x, y)
            for x, y in self.bag_free
        }
        column, row = round((best[0] - left) / wide), round((best[1] - top) / high)
        around = [(column + x, row + y) for x in (-1, 0, 1) for y in (-1, 0, 1)]
        if all(one in free for one in around):
            return best
        blocks = [
            (across * down, x, y, across, down)
            for x, y in free
            for across in (1, 2)
            for down in (1, 2, 3, 4)
            if all((x + a, y + b) in free for a in range(across) for b in range(down))
        ]
        _, x, y, across, down = max(blocks)
        x, y = free[x, y]
        return x + (across - 1) * wide / 2, y + (down - 1) * high / 2

    def item(self, at: Point) -> Point | None:
        """The filled cell of the inventory at a point."""
        return next(
            (
                (x, y)
                for x, y in self.bag or ()
                if abs(at[0] - x) < self.bag_cell[0] / 2
                and abs(at[1] - y) < self.bag_cell[1] / 2
            ),
            None,
        )


class _Picture:
    """The brightest of the three colours of each pixel: the line around the maps is green, and the numbers are red."""

    def __init__(self, jpeg: bytes, height: float, pointer: Point) -> None:
        image = Image.open(io.BytesIO(jpeg))
        size = round(image.width * HEIGHT / image.height), HEIGHT
        # The decoder is much faster when it may leave out what is not needed.
        image.draft("RGB", size)
        red, green, blue = image.convert("RGB").split()
        brightest = ImageChops.lighter(ImageChops.lighter(red, green), blue)
        self.image = brightest.resize(size, Image.Resampling.BOX)
        self.width = size[0]
        self.pointer = pointer[0] * self.width, pointer[1] * HEIGHT
        # Where the pointer hides nothing.
        self.free = Image.new("1", size, 1)
        ImageDraw.Draw(self.free).rectangle(pointer_box(pointer, size), fill=0)
        # The scale of the layouts and their top in this picture, for each height of the title bar.
        self.fits = [
            ((HEIGHT - bar * HEIGHT / height) / HEIGHT, bar * HEIGHT / height)
            for bar in range(TALLEST_BAR + 1)
        ]

    def profile(self, box: tuple[int, int, int, int], across: bool) -> bytes:
        """The mean of each column of a box, or of each row."""
        part = self.image.crop(box)
        size = (part.width, 1) if across else (1, part.height)
        return part.resize(size, Image.Resampling.BOX).tobytes()

    def grid(self, layout: Layout) -> _Grid | None:
        """Finds a panel by the four lines around its grid."""
        edge = self.width if layout.left < 0 else 0
        # Rows that belong to the grid wherever it is.
        middle = (layout.top + layout.down + layout.bottom - layout.up) / 2
        columns = self.profile(
            (0, round(middle - 50), self.width, round(middle + 50)), True
        )
        rows = self.profile(
            (
                round(edge + layout.left + 40),
                0,
                round(edge + layout.right - 40),
                HEIGHT,
            ),
            False,
        )
        lines = sorted({_line_near(rows, i) for i in range(HEIGHT)} - {None})
        found: dict[tuple[int, int, int, int], bool] = {}
        for scale, bar in self.fits:
            wide, high = (
                (layout.right - layout.left) * scale,
                (layout.bottom - layout.top) * scale,
            )
            left = _line_near(columns, edge + layout.left * scale)
            right = _line_near(columns, edge + layout.right * scale)
            if left is None and right is None:
                continue
            sides = (
                round(right - wide) if left is None else left,
                round(left + wide) if right is None else right,
            )
            for line in lines:
                for top, bottom in (
                    (line, _line_near(rows, line + high)),
                    (_line_near(rows, line - high), line),
                ):
                    whole = None not in (left, right, top, bottom)
                    top = round(line - high) if top is None else top
                    bottom = round(line + high) if bottom is None else bottom
                    lower = (top - bar) / scale - layout.top
                    if -layout.up - REACH <= lower <= layout.down + REACH:
                        frame = sides[0], top, sides[1], bottom
                        found[frame] = found.get(frame, False) or whole
        # There is a second frame inside of this one, and it can be the brighter one. Only the right one has the lines
        # between the cells in their places.
        best, best_level = None, (False, 0)
        for frame, whole in found.items():
            grid = _Grid(self, layout, frame)
            levels = grid.lines(columns, rows)
            clear = sum(level >= INNER_LEVELS for level in levels) / len(levels)
            fixed = not (layout.up or layout.down)
            if whole or fixed and clear >= INNER_LINES:
                level = whole, sum(levels)
                if best is None or level > best_level:
                    best, best_level = grid, level
        return best

    def share(self, x: float, y: float) -> Point:
        return x / self.width, y / HEIGHT

    def varies(self, x: float, y: float, half: float) -> bool | None:
        """Whether there is something at a place, or None if the pointer hides it.

        It has to show in two quarters: a speck is no item.
        """
        found = []
        for x0 in (x - half, x):
            for y0 in (y - half, y):
                box = round(x0), round(y0), round(x0 + half), round(y0 + half)
                seen = ImageStat.Stat(self.image.crop(box), self.free.crop(box))
                if seen.count[0] >= FEWEST_PIXELS:
                    found.append(seen.stddev[0])
        return sorted(found)[-2:][0] > FLAT if found else None

    def ground(self, x: float, y: float, half: float) -> float:
        """How bright an icon is in its corners. The pointer hides one of them at most, and a number touches another."""
        levels = []
        for x0 in (x - half, x + half - 5):
            for y0 in (y - half, y + half - 5):
                box = round(x0), round(y0), round(x0) + 5, round(y0) + 5
                levels.append(ImageStat.Stat(self.image.crop(box)).mean[0])
        return sorted(levels)[1]


class _Grid:
    """A panel that was found, with its frame in the pixels of the picture."""

    def __init__(self, picture: _Picture, layout: Layout, frame: Sequence[int]) -> None:
        self.picture, self.layout = picture, layout
        self.left, self.top, right, bottom = frame
        self.across = (right - self.left) / (layout.right - layout.left)
        self.down = (bottom - self.top) / (layout.bottom - layout.top)

    def place(self, at: Point) -> Point:
        return (
            self.left + (at[0] - self.layout.left) * self.across,
            self.top + (at[1] - self.layout.top) * self.down,
        )

    def above(self, at: Point) -> Point:
        """A place that does not move with the grid. It is measured from the bottom, where nothing covers the game."""
        return self.place(at)[0], HEIGHT - (HEIGHT - at[1]) * self.across

    def lines(self, columns: bytes, rows: bytes) -> list[int]:
        """How clearly each line between the cells shows. They are dark between two items, and bright otherwise."""
        (x, y), pitch = self.layout.cell, self.layout.pitch
        lines = [
            (columns, self.place((x + pitch * (column + 0.5), y))[0])
            for column in range(self.layout.columns - 1)
        ]
        lines += [
            (rows, self.place((x, y + pitch * (row + 0.5)))[1])
            for row in range(self.layout.rows - 1)
        ]
        return [
            max(max(_line(profile, i), _line(profile, i, -1)) for i in _around(at, 1))
            for profile, at in lines
        ]

    def pitch(self) -> Point:
        """The size of a cell, as shares of the picture."""
        pitch = self.layout.pitch
        return self.picture.share(pitch * self.across, pitch * self.down)

    def cells(self) -> Iterator[Point]:
        (x, y), pitch = self.layout.cell, self.layout.pitch
        for column in range(self.layout.columns):
            for row in range(self.layout.rows):
                yield self.place((x + pitch * column, y + pitch * row))

    def filled(self) -> tuple[list[Point] | None, Point | None]:
        """The cells with something in them, and which of them the pointer is on.

        There is no list if the pointer hides a cell, or brings up an item's description, which hides others.
        """
        pitch = self.layout.pitch * self.across
        at = self.picture.pointer
        found, hidden = [], False
        for x, y in self.cells():
            something = self.picture.varies(x, y, pitch * 0.35)
            if something:
                found.append(self.picture.share(x, y))
                if abs(at[0] - x) < pitch / 2 and abs(at[1] - y) < pitch / 2:
                    return None, found[-1]
            hidden |= something is None
        return None if hidden else found, None


def _around(at: float, reach: int) -> range:
    return range(round(at) - reach, round(at) + reach + 1)


def _line(profile: bytes, i: int, sign: int = 1) -> int:
    """By how much a line stands out from both of its sides, or a dark one with -1 as sign."""
    if not SIDE <= i < len(profile) - SIDE:
        return 0
    before, after = profile[i] - profile[i - SIDE], profile[i] - profile[i + SIDE]
    return min(sign * before, sign * after)


def _line_near(profile: bytes, at: float) -> int | None:
    """Where the clearest line close to a place is."""
    level, i = max((_line(profile, i), i) for i in _around(at, REACH))
    return i if level >= LINE_LEVELS else None


def read(jpeg: bytes, height: float, pointer: Point) -> Panels:
    """Looks for both panels in the picture of a window that is `height` points high."""
    picture = _Picture(jpeg, height, pointer)
    bag, maps = picture.grid(BAG), picture.grid(MAPS)
    found = Panels()
    if bag:
        cells, pointed = bag.filled()
        places = [picture.share(*at) for at in bag.cells()]
        found = Panels(
            bag=cells,
            bag_pointed=pointed,
            bag_free=[at for at in places if cells is not None and at not in cells],
            bag_cell=bag.pitch(),
            edge=bag.left / picture.width,
            crosses=[picture.share(*bag.above(BAG_CROSS))],
        )
    if maps is None:
        return found
    icons = [maps.above(at) for at in KINDS]
    # Another tab can have a frame at the same place.
    missing = [at for at in icons if not picture.varies(*at, 20 * maps.across)]
    if len(missing) > MOST_HIDDEN:
        return found
    levels = [picture.ground(*at, CORNER * maps.across) for at in icons]
    brightest = max(levels)
    cells, pointed = maps.filled()
    stands_out = brightest - sorted(levels)[len(levels) // 2] > CHOSEN_LEVELS
    # The tab of the page that is shown is a brighter green than the others.
    tabs = [
        picture.image.getpixel(
            tuple(round(v) for v in maps.place((x + 13, y + 13)))
        )
        for x, y in PAGES
    ]
    shown = max(range(len(tabs)), key=lambda i: tabs[i])
    return found._replace(
        page=shown if tabs[shown] - sorted(tabs)[len(tabs) // 2] > 30 else -1,
        kinds={
            name: picture.share(*at) for name, at in zip(KIND_NAMES, icons, strict=True)
        },
        chosen=KIND_NAMES[levels.index(brightest)] if stands_out else "",
        pages=[picture.share(*maps.place(at)) for at in PAGES],
        tile=picture.share(TILE * maps.across, TILE * maps.down),
        maps=cells,
        pointed=pointed,
        cell=maps.pitch(),
        crosses=[picture.share(*maps.above(MAPS_CROSS)), *found.crosses],
    )


def summary(found: Panels) -> str:
    """What was recognized, for the log."""
    maps = "没认出地图页"
    if found.kinds:
        count = "没数清" if found.maps is None else f"{len(found.maps)} 张"
        maps = f"地图页选中 {found.chosen or '不明'}，格子里 {count}"
    bag = "背包没数清" if found.bag is None else f"背包 {len(found.bag)} 格"
    known = "、".join(kind or "等级不明" for _, kind in found.bag_maps or ())
    return f"{maps}，{bag}{f'，里面的地图：{known}' if known else ''}"


def mark(jpeg: bytes, found: Panels, nodes: Sequence[Point] = ()) -> bytes:
    """The picture with a box at every place, and at the nodes of the Atlas, for a person to see whether they are
    right."""
    image = Image.open(io.BytesIO(jpeg)).convert("RGB")
    canvas = ImageDraw.Draw(image)
    half, line = image.height // 80, max(1, image.height // 400)
    for places, colour in (
        ((*found.kinds.values(), *found.pages, *found.crosses), "red"),
        ((*(found.maps or ()), *(found.bag or ())), "cyan"),
        (nodes, "lime"),
    ):
        for x, y in places:
            x, y = x * image.width, y * image.height
            canvas.rectangle(
                (x - half, y - half, x + half, y + half), None, colour, line
            )
    return encode(image, MARKED_SIDE)


def by(more: int) -> str:
    return f"{'多' if more > 0 else '少'}了 {abs(more)} 格"


def change(before: Panels, now: Panels) -> str:
    """What came of a round, as far as it can be measured."""
    news = []
    if now.kinds and not before.kinds:
        news.append("地图页打开了")
    elif now.chosen != before.chosen and now.chosen:
        news.append(f"格子换成了 {now.chosen}")
    if None not in (before.bag, now.bag) and len(now.bag) != len(before.bag):
        news.append(f"背包{by(len(now.bag) - len(before.bag))}")
    return "，".join(news)


def describe(now: Panels, size: tuple[int, int], missing: int | None = None) -> str:
    """What is open and the measured places, for the model, in the coordinates it uses.

    `missing` is how many maps are still to be taken. Only so many are offered: a small model takes all that it is offered.
    """

    def place(at: Point) -> str:
        return f"{round(at[0] * size[0])} {round(at[1] * size[1])}"

    lines = []
    if now.kinds:
        chosen = now.chosen or "选中的那种地图"
        if now.pointed:
            count = "鼠标指针正指着其中一张"
        elif now.maps is None:
            count = "鼠标指针那里挡住了一些格子，张数没有数清"
        else:
            count = f"这一页有 {len(now.maps)} 张"
        lines.append(f"- 仓库开着地图页，格子里现在放的是 {chosen}，{count}。")
        if missing == 0:
            lines.append("- 玩家要的张数已经取够，不要再取。")
        elif now.pointed:
            lines.append(f"- 取指针指着的这张：ctrl+click {place(now.pointed)}")
        elif now.maps:
            listed = "；".join(
                f"ctrl+click {place(at)}"
                for at in now.maps[: min(missing or MOST_LISTED, MOST_LISTED)]
            )
            lines.append(f"- 取 {chosen}，一个动作取一张：{listed}")
        elif now.maps is not None:
            pages = "；".join(
                f"{number}：click {place(at)}" for number, at in enumerate(now.pages, 1)
            )
            lines.append(
                f"- {chosen}的张数不是 0 的话，可能还没显示出来，先 wait 0.5 再看。换分页，{pages}"
            )
        icons = "；".join(
            f"{name}：click {place(at)}"
            for name, at in now.kinds.items()
            if name != now.chosen
        )
        lines.append(f"- 要的不是 {chosen}，就先换过去，等新截图再取。{icons}")
    if now.bag is not None:
        lines.append(f"- 背包 60 格里有 {len(now.bag)} 格放着东西。")
    if not lines:
        return ""
    return (
        "\n\n程序从最新截图里量出来的，比你看的准，要点这些地方就照抄：\n"
        + "\n".join(lines)
    )
