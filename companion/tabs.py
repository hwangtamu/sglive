"""The names of all tabs of the stash, from the column beside it.

A player gives them numbers, single letters or names in their own language, in faint letters at times. The model that
looks for text in a whole picture overlooks many of these, but it reads them once it is shown one row after the other.
"""

from __future__ import annotations

from typing import NamedTuple

from companion import ocr
from PIL import Image

# All places are measured in heights of the window: where the rows begin, where the gap between an icon and a name is,
# and how far the longest names go. The tabs that cost nothing have no icon, and their names begin with the row.
FROM, GAP, LONGEST = 0.6395, (0.6545, 0.6585), 0.9
# Where the first row begins, how high each of them is, and how many there can be. With more tabs the column scrolls.
TOP, ROW, MOST_ROWS = 0.0927, 0.02186, 30
# On the left of the rows there is a dark strip between them and the frame. A small arrow stands there beside the chosen
# one. The buttons of the chat are in its way at one place.
FRAME, STRIP = (0.6145, 0.619), (0.6195, 0.623)
ARROW, CHAT_BUTTONS = (0.62, 0.6345), (0.665, 0.73)
# How high the title of the stash stands. The title bar of the program's own window moves everything down.
TITLE = 0.0635
SMALLEST_BAR = 0.008

# By how much a pixel differs from the ground of its row where the row ends, and for so many pixels of 1080 lines.
OTHER_GROUND, END = 26, 3
# How much brighter the frame is than the strip.
FRAME_LEVELS = 15
# How much the faintest name stands out, and how clear a name behind an icon is compared to the icon where the ground has
# no colour. There it is the world that shines through behind a number without an icon.
NAME_LEVELS = 28
NO_COLOUR, AS_CLEAR = 34, 0.4
# The world shines through the strip with the arrow too, and it can be as bright. But it does so from the top of a row to
# the bottom, and the arrow stands in the middle: that is so much brighter there, and clearly more so than in any other
# row. If no row is like that, nobody can tell which one is chosen.
ARROW_LEVELS, CLEARER = 20, 1.5
# What stands out less than that share of the letters shines through as well.
THROUGH = 0.35
# How far the ends of the rows can be apart. Most of the rows have to end at the same place, because something can shine
# through some of them. Fewer rows are no column, and a narrower one is none either.
APART, MOST, FEWEST, NARROWEST = 0.008, 0.6, 2, 0.05
# The longest name ends so far before its row does.
MARGIN = 0.0065
# A name is read again if a pixel of it has changed by so much.
CHANGED = 90


class Tab(NamedTuple):
    """The name of a tab, and the box around its row in the pixels of the picture."""

    text: str
    left: float
    top: float
    right: float
    bottom: float
    chosen: bool = False


# The pictures of the names that were read last, and what was read. They stay the same while the stash is open.
_last: dict[int, tuple[object, str]] = {}


def read(image: Image.Image, title: float) -> list[Tab]:
    """The rows of the column, from the top to the bottom. `title` is how high the title of the stash stands, as a
    share of the window. Empty if there is no column."""
    import numpy as np

    high = image.height
    bar = (title - TITLE) / (1 - TITLE)
    bar = bar if bar > SMALLEST_BAR else 0
    # The game draws its windows in proportion to what the title bar leaves of the height.
    unit = high * (1 - bar)
    first, row = high * bar + TOP * unit, ROW * unit
    left, right = round(FROM * unit), min(round(LONGEST * unit), image.width)
    bottom = round(first + MOST_ROWS * row) + 1
    pixels = np.asarray(image.convert("RGB").crop((0, 0, right, bottom)))
    pixels = pixels.astype(np.int16)

    def lines(number: int, inner: float = 0) -> slice:
        """The lines of a row, without a share of it above and below."""
        above, below = (
            first + (number + inner) * row,
            first + (number + 1 - inner) * row,
        )
        return slice(round(above), round(below))

    # The ground of a row shows above and below its name, and ends where the row does.
    edge, grounds, ends = max(1, round(row / 9)), [], []
    for number in range(MOST_ROWS):
        part = pixels[lines(number), left:]
        rims = [rim.mean(axis=0) for rim in (part[1 : 1 + edge], part[-1 - edge : -1])]
        ground = np.median(np.mean(rims, axis=0)[: round(0.02 * unit)], axis=0)
        # A letter reaches into one of the two at most.
        apart = np.min([np.abs(rim - ground).max(axis=1) for rim in rims], axis=0)
        other = apart > OTHER_GROUND
        run = max(2, round(END * unit / 1080))
        whole = np.convolve(other, np.ones(run), "valid") >= run
        grounds.append(ground)
        ends.append(int(whole.argmax()) if whole.any() else len(other))
    # The rows of a column all end at the same place, from the first one on, and what is below them is the world.
    ends, rows, width = np.array(ends), 0, 0
    for end in set(ends.tolist()):
        if NARROWEST * unit < end < right - left - run:
            belong = np.flatnonzero(np.abs(ends - end) <= APART * unit)
            for number, last in enumerate(belong, 1):
                if number >= MOST * (last + 1) and last >= rows:
                    rows, width = int(last) + 1, end
    if rows < FEWEST:
        return []
    if rows > MOST * MOST_ROWS and grounds[rows - 1].max() < NO_COLOUR:
        # It is hard to see where a row without a colour ends. A long column that ends with one goes on.
        while rows < MOST_ROWS and grounds[rows].max() < NO_COLOUR:
            rows += 1

    frame, strip = (
        pixels[:, round(start * unit) : round(end * unit)].mean(axis=2)
        for start, end in (FRAME, STRIP)
    )
    framed = [
        frame[lines(number)].mean(axis=0).max() - np.median(strip[lines(number)])
        > FRAME_LEVELS
        for number in range(rows)
    ]
    if sum(framed) < MOST * rows:
        return []
    while not framed[rows - 1]:
        # The lower side of the frame is as wide as a row, and so it can look like one more.
        rows -= 1

    names = {}
    for number in range(rows):
        inside = slice(left, left + width - round(MARGIN * unit))
        part = pixels[lines(number)][1:-1, inside]
        name = _name(part, grounds[number], *(round(at * unit) - left for at in GAP))
        if name is not None:
            names[number] = np.pad(name, ((0, 0), (round(row / 3), round(row / 3))))
    texts = _texts(names)

    side = pixels[:, round(ARROW[0] * unit) : round(ARROW[1] * unit)].max(axis=2)
    rim, levels = round(row / 8) + 1, {}
    for number in range(rows):
        if not CHAT_BUTTONS[0] < TOP + (number + 0.5) * ROW < CHAT_BUTTONS[1]:
            whole = side[lines(number)]
            rims = np.concatenate([whole[1:rim], whole[-rim:-1]])
            levels[number] = side[lines(number, 0.25)].mean() - rims.mean()
    chosen = max(levels, key=levels.get)
    others = max(
        (level for number, level in levels.items() if number != chosen), default=0
    )
    if levels[chosen] < max(ARROW_LEVELS, CLEARER * others):
        chosen = None
    return [
        Tab(
            text,
            left,
            first + number * row,
            left + width,
            first + (number + 1) * row,
            number == chosen,
        )
        for number, text in texts.items()
        if text
    ]


def _name(part, ground, gap: int, behind: int):
    """The letters of a name from the pixels of its row, from 0 for the ground to 1. None if there is no name."""
    import numpy as np

    apart = np.abs(part - ground).max(axis=2)
    # How clearly there is something in each column of pixels.
    shown = np.sort(apart, axis=0)[-3]
    icon, name = shown[:gap].max(), shown[behind:].max()
    # Behind an icon there is a name, however faint. A number without an icon stands on a ground without a colour.
    least = AS_CLEAR * icon if ground.max() < NO_COLOUR else 0
    if shown[gap:behind].min() < NAME_LEVELS < name and name > least:
        start = gap + int(shown[gap:behind].argmin())
        apart, shown = apart[:, start:], shown[start:]
    clearest = shown.max()
    written = np.flatnonzero(shown > max(NAME_LEVELS, THROUGH * clearest))
    if not len(written):
        return None
    apart = apart[:, written[0] : written[-1] + 1]
    return ((apart / clearest - THROUGH) / (1 - THROUGH)).clip(0, 1)


def _texts(names: dict) -> dict[int, str]:
    """Reads the names that look different from those of the last time."""
    global _last
    import numpy as np

    known, wanted = {}, {}
    for number, name in names.items():
        # Dark letters on a white ground, whatever the player has coloured them in.
        name = (255 - 255 * name).astype(np.int16)
        before, text = _last.get(number, (None, ""))
        if before is None or before.shape != name.shape:
            wanted[number] = name
        elif np.abs(before - name).max() > CHANGED:
            wanted[number] = name
        else:
            known[number] = before, text
    pictures = [Image.fromarray(name.astype(np.uint8)) for name in wanted.values()]
    for (number, name), text in zip(wanted.items(), ocr.rows(pictures), strict=True):
        known[number] = name, text
    _last = known
    return {number: known[number][1] for number in names}
