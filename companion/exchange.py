"""The Currency Exchange that Faustus opens, read from a screenshot.

Every part of the window has a fixed place around the words MARKET RATIO, which are looked for first. So the amounts and
the ratios are read exactly where they stand, and nothing else on the screen can be taken for them.

A point is easily lost in small letters, and 1.50:1 becomes 150:1. So a price is only worked out from two whole numbers:
how many pieces are given, and how many the game says they bring. The ratios it writes have to agree with that.
"""

from __future__ import annotations

import math
import re
import statistics
from collections.abc import Mapping, Sequence
from difflib import SequenceMatcher
from itertools import pairwise
from typing import NamedTuple

from companion import ocr
from companion.ocr import Word, letters, same
from PIL import Image, ImageChops, ImageDraw, ImageStat

Point = tuple[float, float]
Box = tuple[float, float, float, float]

WANT, HAVE = "want", "have"

# Pictures are read in this size: the height of the game's picture in pixels.
SCAN_HEIGHT, READ_HEIGHT = 1080, 1440
# How far down the window the words are looked for. A title bar can move them.
SCAN = 0.08, 0.42
# The game's picture can be so much lower than the window, which can have a title bar.
LOWEST = 0.85

# All places below are measured from the middle of the words MARKET RATIO, in heights of the game's picture. They were
# the same to a few pixels in twelve pictures of the versions from 3.25 to 3.30.
TITLE, PLACE, HERE = "MARKET RATIO", "PLACE ORDER", (0.0, 0.0)
WANT_TITLE, HAVE_TITLE, BUTTON = (-0.231, 0.022), (0.232, 0.022), (-0.002, 0.137)
TITLE_LINE, BUTTON_LINE = (-0.078, -0.013, 0.078, 0.013), (-0.064, 0.126, 0.06, 0.15)
NAMES = {WANT: (-0.305, 0.038, -0.13, 0.086), HAVE: (0.16, 0.038, 0.33, 0.086)}
AMOUNTS = {WANT: (-0.145, 0.049, -0.054, 0.076), HAVE: (0.032, 0.049, 0.113, 0.076)}
MARKET_LINE, OWN_LINE = (-0.066, 0.009, 0.066, 0.033), (-0.042, 0.05, 0.042, 0.074)
GOLD_LINE, COUNT_LINE = (-0.05, 0.097, 0.05, 0.12), (0.302, 0.138, 0.34, 0.156)
BUTTON_BOX = (-0.075, 0.124, 0.068, 0.15)
# Where to click: the box with the item, and the end of the field with the amount.
CHOOSE = {WANT: (-0.225, 0.062), HAVE: (0.235, 0.062)}
FIELDS = {WANT: (-0.066, 0.062), HAVE: (0.101, 0.062)}
# A place where there is never anything, however many orders are listed: the margin to the right of them. The pointer rests
# here, far away from the names and amounts, whose first letters it would hide. A click here only makes the game take
# over a number that was typed. A click on a finished order would take what it has brought onto the pointer.
PARKED = (0.344, 0.29)
# What hangs on the pointer is drawn over it, and the margin is plain. So much of this part of it has another brightness
# then than a part further down, by so many levels.
AROUND, BELOW, OTHER_LEVEL, HANGS = (-0.02, -0.022, 0.014, 0.022), 0.106, 25, 0.05

# The orders stand in two columns of five. These are from the middle of an order's first line.
ORDER_COLUMNS, ORDER_ROWS = (-0.185, 0.153), tuple(0.223 + 0.1063 * n for n in range(5))
ORDER_WANT, ORDER_HAVE = (-0.075, -0.013, -0.018, 0.014), (0.016, -0.013, 0.078, 0.014)
ORDER_STATE = (-0.075, 0.036, 0.075, 0.063)
ORDER_BUYING, ORDER_SELLING = (-0.119, 0.016), (0.119, 0.016)
# Its second line, with its own ratio and the best one of all orders like it, the numbers on its two icons, and the cross
# that closes it.
ORDER_OWN, ORDER_BEST = (-0.085, 0.018, -0.003, 0.0385), (0.003, 0.018, 0.085, 0.0385)
ORDER_BOUGHT = (-0.147, -0.0115, -0.097, 0.0085)
ORDER_LEFT, ORDER_CLOSE = (0.09, -0.0115, 0.142, 0.0085), (0.164, 0.0135)
STATES = {"ORDERLISTED": "listed", "ORDERCOMPLETED": "completed"}
STATES["ORDERCANCELLED"] = "cancelled"

# While the pointer is here, a table comes up below it with the offers of other players. In the first place it hides none
# of them.
RATIO_SPOTS = (-0.055, -0.004), (0.0, 0.0)
# Its header and its first row, which are lower where it has a title, how far the rows are apart, and the two columns.
TABLE_HEADS, TABLE_ROWS, TABLE_PITCH = (0.05, 0.074), (0.0695, 0.0945), 0.0213
TABLE_HEAD, HEAD_ALIKE = (-0.075, -0.0105, 0.066, 0.0115), 0.6
OFFERS = 5
OFFER_RATIO, OFFER_STOCK = (-0.078, -0.0085, -0.01, 0.0095), (
    0.012,
    -0.0085,
    0.056,
    0.0095,
)
# With Alt held there are two such tables below each other: what can be had, and the offers of those who want the same.
# From the title of a table to its first row. After the last row, one more says how much there is at worse prices.
AVAILABLE, COMPETING = "AVAILABLE TRADES", "COMPETING TRADES"
BOTH_BOX, TITLE_ROW = (-0.095, 0.035, 0.095, 0.41), 0.042
TABLE_BOX = (-0.095, 0.035, 0.095, 0.23)

# The list of items to choose from covers the exchange. The names have the same size in both, and three of them stand in
# a row. A row that is not full stands in the middle.
LIST_BOX = (-0.42, -0.1, 0.42, 0.74)
LIST_TITLE, LIST_CLOSE, LIST_PARKED = (0.0, -0.068), (0.404, -0.066), (0.30, -0.066)
# The items stand between these two lines, and below them is a field to search for them.
LIST_TOP, LIST_BOTTOM = -0.055, 0.67
SEARCH, SEARCH_LEFT, SEARCH_LINE = (0.135, 0.699), -0.052, (-0.062, 0.686, 0.156, 0.712)
SEARCH_BOX = (-0.42, LIST_BOTTOM, 0.42, 0.8)
# What stands in it as long as nothing was typed and it has no caret. When a list opens, the field has the caret.
HINT, HINT_ALIKE = "Type keywords here", 0.6
# So far from that place a word can be that stands in the field. Between it and the items, the names of things in the
# world can be seen.
SEARCH_REACH = (0.03, 0.013)
# From the left edge of the categories to that of the names in the first column, half of the way to the next column, and
# from the left edge of an item to its name.
FIRST_NAMES, HALF_COLUMN, ICON = 0.2272, 0.1026, 0.039
# From the middle of an icon to its name, and the part of the icon where the game writes how many there are.
ICON_MIDDLE, ICON_NUMBER = 0.0215, (-0.0215, -0.022, 0.0135, -0.001)
# That number is white. Less than this share of the place of its first digit is, if none is written there. It is measured
# with the digit in this height.
WHITER, PALER, BLANK = 150, 50, 0.01
LINE_HEIGHT = 48
ROW, ALIGNED = 0.0436, 0.02
# Two lines of one name are a little closer together than the last line of a name and the first one of the next. Where
# there is only one line, the next one is further away than NEIGHBOUR. No name ends with one of the words of GOES_ON.
SAME_NAME, NEIGHBOUR, GOES_ON = 0.0218, 0.029, re.compile(r"\b(?:of|the)$")
OWNED = "owned"
PERSON, OPTION, STASH, GUILD = "faustus", "Currency Exchange", "stash", "guild"
# Where the title of the open stash stands: left, top, right and bottom from the corner of the window, in heights of it.
STASH_TITLE = (0.2, 0.03, 0.42, 0.14)
# What can stand on the button that closes an order for good, if the game asks about it.
AGREES = {"OK", "YES", "CONFIRM", "ACCEPT"}
# The whole window is looked through in these parts. In one piece, a few words in the middle are easily overlooked. What
# lies on the border of one part is inside another one.
PARTS = [
    (left, top, left + 0.42, top + 0.56)
    for left in (0.0, 0.29, 0.58)
    for top in (0.0, 0.44)
]
CATEGORIES = {
    *("all", "popular", "currency", "delirium", "essences", "breach", "legion"),
    "fragments",
    *("delve", "divinationcards", "scarabs", "oils", "catalysts", "expedition"),
    *("scoutingreports", "lifeforce", "omens", "tattoos", "runegrafts", OWNED),
}
FEWEST_CATEGORIES = 3
# From one category to the next one, from their left edge to the middle of the list, and the line of one of them.
CATEGORY, CATEGORY_EDGE, CATEGORY_LINE = 0.0373, 0.398, (-0.056, -0.013, 0.056, 0.013)

# A text is the one that was looked for if so much of it agrees.
ALIKE = 0.8
# What the game writes instead of a ratio if nobody takes an item now.
NO_STOCK = "No Stock"
# By how much a ratio can be off, because it is written with two decimals.
ROUNDED = 0.0051
NUMBER_TEXT = re.compile(r"\d[\d.,]*(?=\D*$)")
FIRST_NUMBER = re.compile(r"\d+(?:[.,]\d{3}(?!\d))*")
# Six of ten. The line between the two numbers is often taken for a 1, or for nothing.
COUNT_TEXT = re.compile(r"^(10|\d)(?:\D|1)?10$")
# The letters of an amount are red if the player does not have so much, and grey if the game has filled it in. What is
# brighter than INK belongs to them, and what is brighter than WHITE only to those the player has typed. So large a share
# of them must be red or white. The caret is white too, but it is thin.
INK, WHITE, REDDER = 70, 150, 0.35
RED_SHARE, WHITE_SHARE = 0.15, 0.2
# The button is dark as long as no order can be placed. Otherwise it is red.
LIT = 25


# Where an amount comes from: from the player, or from the game. An amount that is more than the player has is short.
TYPED, FILLED, SHORT = "typed", "filled", "short"
STATE_NAMES = {TYPED: "输入的", FILLED: "游戏填的", SHORT: "红字"}


class Amount(NamedTuple):
    number: int | None = None
    state: str = ""

    def __str__(self) -> str:
        return f"{self.number}（{STATE_NAMES[self.state]}）" if self.state else "空"


class Order(NamedTuple):
    want: int | None
    have: int | None
    # "listed", "completed" or "cancelled".
    state: str
    # The middle of its two icons: what it has bought, and what is left to sell.
    buying: Point
    selling: Point
    # The cross that closes it.
    close: Point = (0, 0)
    # Only if it was looked at closely: what the two icons say, and the ratio of the best order of this kind.
    bought: int | None = None
    left: int | None = None
    best: float | None = None

    @property
    def price(self) -> float | None:
        """How many pieces it asks for one."""
        return self.want / self.have if self.want and self.have else None


# The words are not found in exactly the same place in every picture, in heights of the game. And so much of a page has
# to be read in the same way twice.
SAME_PLACE, SAME_PAGE = 0.01, 0.8


class Place(NamedTuple):
    """Where the exchange is in a picture."""

    # The middle of the words MARKET RATIO and the height of the game, in pixels, and the size of the picture.
    middle: Point
    height: float
    size: tuple[int, int]

    def at(self, spot: Point) -> Point:
        """A place that is measured from the middle, as shares of the picture from 0 to 1."""
        x, y = (
            (middle + part * self.height) / length
            for middle, part, length in zip(self.middle, spot, self.size, strict=True)
        )
        return x, y

    def near(self, other: Place) -> bool:
        """Whether the exchange was in the same place in another picture."""
        moved = math.dist(self.middle, other.middle)
        return self.size == other.size and moved < SAME_PLACE * self.height

    def spot(self, at: Point) -> Point:
        """The way back: how far from the middle a place is, in heights of the game."""
        x, y = (
            (share * length - middle) / self.height
            for share, middle, length in zip(at, self.middle, self.size, strict=True)
        )
        return x, y


class Exchange(NamedTuple):
    """What the open window shows."""

    place: Place
    # The items that are chosen, or empty texts.
    names: Mapping[str, str]
    amounts: Mapping[str, Amount]
    # What the game writes: at which ratio other players take or give so many pieces, and that of the two amounts.
    market: str
    own: str
    gold: int | None
    # Whether an order can be placed.
    lit: bool
    # How many of the ten places for orders are taken.
    count: int | None

    @property
    def unwanted(self) -> bool:
        """Whether nobody takes the chosen item now."""
        return alike(self.market, NO_STOCK) >= ALIKE

    def like(self, other: Exchange) -> bool:
        """Whether another picture shows the same. Not every letter of a name is read in the same way each time."""
        return (
            all(same(name, other.names[side]) for side, name in self.names.items())
            and self.amounts == other.amounts
            and prices(self.market) == prices(other.market)
            and (self.lit, self.count) == (other.lit, other.count)
        )

    def __str__(self) -> str:
        sides = [
            f"{self.names[side] or '没选'} {self.amounts[side]}"
            for side in (WANT, HAVE)
        ]
        return (
            f"想要 {sides[0]}，拥有 {sides[1]}，行情 {self.market}，自己的比例 {self.own}，"
            f"金币 {self.gold}，按钮{'亮' if self.lit else '灰'}，订单 {self.count}/10"
        )


class Offer(NamedTuple):
    """What other players give at once: so many pieces of the wanted item, at so many for one of the player's."""

    price: float
    stock: int


class Side(NamedTuple):
    """The offers of one side of the market, the best first, and how many pieces there are at worse prices."""

    offers: Sequence[Offer] = ()
    more: int = 0


class Market(NamedTuple):
    """Both sides of the market for the two chosen items."""

    # What the player can have at once. The stock is counted in the wanted item.
    available: Side
    # Those who want the same as the player, and how many pieces of the player's item they give. The first one asks for
    # the least. Orders of the player are among them.
    competing: Side

    @property
    def ratios(self) -> tuple:
        return tuple(tuple(offer.price for offer in side.offers) for side in self)

    def like(self, other: Market) -> bool:
        """Whether another picture shows the same prices. The stock changes at any moment."""
        return self.ratios == other.ratios


class Entry(NamedTuple):
    name: str
    # How many the player has, if that could be read. A digit of it can be missing.
    count: int | None
    at: Point
    # The middle of the icon beside the name.
    icon: Point = (0, 0)
    # Where that number was seen, in pixels.
    figure: Box | None = None

    def among(self, others: Sequence[Entry]) -> bool:
        """Whether another picture has the same item in the same place."""
        return any(
            math.dist(self.at, other.at) < SAME_PLACE and same(self.name, other.name)
            for other in others
        )


class Beside(NamedTuple):
    """Where the number of an item stands in the list, in pixels: from the middle of its icon to its left edge and to its
    middle, and how high it is."""

    left: float
    middle: float
    high: float


class Choices(NamedTuple):
    """The open list of items."""

    # Where it is, by its title and its categories, and the same by its search field. Those two were never seen in one
    # picture, so each part is measured from what it was seen with.
    place: Place
    field: Place
    # For which of the two boxes it is, if that can be read.
    side: str
    entries: Sequence[Entry]
    # The categories on the left, written in small letters and without spaces.
    categories: Mapping[str, Point]
    # What was typed into the search field.
    typed: str
    # Whether the page has room for no more items, so that there can be others below.
    full: bool

    @property
    def beside(self) -> Beside | None:
        """Where the numbers of this page stand on the icons, if any was seen there apart from a name."""
        width, height = self.place.size
        first, highest, last, lowest = (
            side * self.place.height for side in ICON_NUMBER
        )
        found = []
        for entry in self.entries:
            if entry.figure and entry.figure[0] < entry.figure[2]:
                left, top, right, bottom = entry.figure
                x, y = entry.icon[0] * width, entry.icon[1] * height
                across, down = (left + right) / 2 - x, (top + bottom) / 2 - y
                # What was read anywhere else says nothing about the others.
                if first < across < last and highest < down < lowest:
                    found.append((left - x, down, bottom - top))
        return (
            Beside(*map(statistics.median, zip(*found, strict=True))) if found else None
        )

    def like(self, other: Choices) -> bool:
        """Whether another picture shows the same page. Of so many small names, a few are read in another way each time,
        and one can be overlooked."""
        most = max(len(self.entries), len(other.entries))
        return (
            alike(self.typed, other.typed) >= ALIKE
            and sum(entry.among(other.entries) for entry in self.entries)
            >= SAME_PAGE * most
        )

    def find(self, name: str) -> Entry | None:
        """The item with a name, unless two could be meant."""
        fits = [entry for entry in self.entries if same(entry.name, name)]
        exact = [entry for entry in fits if letters(entry.name) == letters(name)]
        fits = exact or fits
        return fits[0] if len({letters(entry.name) for entry in fits}) == 1 else None

    def __str__(self) -> str:
        side = {WANT: "想要", HAVE: "拥有"}.get(self.side, "")
        items = "，".join(
            f"{entry.name}{f' ×{entry.count}' if entry.count else ''}"
            for entry in self.entries
        )
        return f"{side}列表（搜索“{self.typed}”）：{items or '空的'}"


def alike(text: str, other: str) -> float:
    """How much of two texts agrees, from 0 to 1. Only letters and digits count."""
    return SequenceMatcher(None, letters(text), letters(other), False).ratio()


def number(text: str) -> int | None:
    """A whole number at the end of a text. The game writes 1,425 or 1.425 for the same."""
    found = NUMBER_TEXT.search(text)
    return int(re.sub(r"\D", "", found[0])) if found else None


def prices(text: str) -> list[float]:
    """What a ratio such as 12.50:1 or 1:28.95 can mean: how many pieces the player gets for one.

    One of its sides is always 1. A lost point or colon leaves more than one meaning.
    """
    text = re.sub(r"[^\d.,:]", "", text.replace("：", ":"))
    if text.count(":") == 1:
        want, have = text.split(":")
        sides = [(want, False)] * (have == "1") + [(have, True)] * (want == "1")
    else:
        # The colon was taken for another sign, mostly for an 8.
        sides = [(text[:-1], False)] * text.endswith("1")
        sides += [(text[1:], True)] * text.startswith("1")
        sides += [(side.removesuffix("8"), False) for side, below in sides if not below]
        sides += [(side.removeprefix("8"), True) for side, below in sides if below]
    found = []
    for side, below in sides:
        plain = side.strip(".,")
        # It has two decimals at most, so three digits after a separator are thousands.
        plain = re.sub(r"[.,](?=\d{3}(?:\D|$))", "", plain).replace(",", ".")
        if not re.fullmatch(r"\d+(\.\d+)?", plain) or not float(plain):
            continue
        values = [float(plain)]
        if len(plain) > 2 and "." not in plain:
            values.append(float(plain) / 100)
        found += [1 / value if below else value for value in values]
    return found


def meant(text: str, price: float) -> float | None:
    """That meaning of a ratio which is closest to a price. None if it has no meaning."""
    return min(
        prices(text),
        key=lambda each: max(each, price) / min(each, price),
        default=None,
    )


def agrees(text: str, gives: int, gets: int) -> bool:
    """Whether a ratio can be the one at which so many pieces bring so many. The game leaves out fractions of a piece."""
    return any(
        gets <= each * gives * (1 + ROUNDED) + 0.001
        and each * gives * (1 - ROUNDED) - 0.001 < gets + 1
        for each in prices(text)
    )


class _View:
    """A picture of the window, from which parts are cut out in the size they are read in."""

    def __init__(self, image: Image.Image, place: Place) -> None:
        self.image, self.place = image, place
        self.middle, self.height = place.middle, place.height

    def box(self, part: Box, spot: Point = (0, 0)) -> tuple[int, int, int, int]:
        left, top, right, bottom = part
        (x, y), h = self.middle, self.height
        x, y = x + spot[0] * h, y + spot[1] * h
        return (
            round(x + left * h),
            round(y + top * h),
            round(x + right * h),
            round(y + bottom * h),
        )

    def cut(self, part: Box, spot: Point = (0, 0)) -> Image.Image:
        return scaled(self.image.crop(self.box(part, spot)), READ_HEIGHT / self.height)

    def lines(self, *parts: tuple[Box, Point]) -> list[str]:
        return ocr.lines([self.cut(part, spot) for part, spot in parts])


def scaled(image: Image.Image, scale: float) -> Image.Image:
    size = max(1, round(image.width * scale)), max(1, round(image.height * scale))
    return image.resize(size, Image.Resampling.BICUBIC)


def scan(image: Image.Image, box: Box, height: float) -> list[Word]:
    """The words in a part of a picture, given in pixels, with their places in the whole picture."""
    left, top, right, bottom = (round(side) for side in box)
    left, top = max(0, left), max(0, top)
    right, bottom = min(image.width, right), min(image.height, bottom)
    if right <= left or bottom <= top:
        return []
    scale = SCAN_HEIGHT / height
    return [
        Word(
            word.text,
            left + word.left / scale,
            top + word.top / scale,
            left + word.right / scale,
            top + word.bottom / scale,
        )
        for word in ocr.read(scaled(image.crop((left, top, right, bottom)), scale))
    ]


def read(image: Image.Image, near: Place | None = None) -> Exchange | None:
    """Reads the exchange in a picture of the game's window. None if it is not open.

    `near` is where it was a moment ago. If it is still there, this is four times as fast.
    """
    if near is not None and near.size == image.size:
        view = _View(image, near)
        title, button = view.lines((TITLE_LINE, HERE), (BUTTON_LINE, HERE))
        if min(alike(title, TITLE), alike(button, PLACE)) >= ALIKE:
            return _contents(view)
    top, bottom = (share * image.height for share in SCAN)
    place = _found(scan(image, (0, top, image.width, bottom), image.height), image.size)
    return _contents(_View(image, place)) if place else None


def _found(words: Sequence[Word], size: tuple[int, int]) -> Place | None:
    """Where the exchange is, by the words that are always in it."""
    title = _best(words, TITLE)
    if title is None:
        return None
    x, y = title.centre

    def beside(text: str, spot: Point) -> Point | None:
        """Where a word is that belongs at a spot. The same words can also stand elsewhere on the screen."""
        near = [
            word
            for word in words
            if abs(word.centre[0] - x - spot[0] * size[1]) < 0.05 * size[1]
            and abs(word.centre[1] - y - spot[1] * size[1]) < 0.03 * size[1]
        ]
        found = _best(near, text)
        return found.centre if found else None

    # The letter I is often taken for another one, or for none.
    want, have = beside("WANT", WANT_TITLE), beside("HAVE", HAVE_TITLE)
    button = beside(PLACE, BUTTON)
    if want and have:
        height = (have[0] - want[0]) / (HAVE_TITLE[0] - WANT_TITLE[0])
    elif button:
        height = (button[1] - y) / BUTTON[1]
    else:
        return None
    if not LOWEST * size[1] < height < 1.05 * size[1]:
        return None
    return Place((x, y), min(height, size[1]), size)


def _contents(view: _View) -> Exchange:
    want_text, have_text, market, own, gold, count = view.lines(
        (AMOUNTS[WANT], HERE),
        (AMOUNTS[HAVE], HERE),
        (MARKET_LINE, HERE),
        (OWN_LINE, HERE),
        (GOLD_LINE, HERE),
        (COUNT_LINE, HERE),
    )
    taken = COUNT_TEXT.search(count.replace(" ", "").lower().replace("o", "0"))
    return Exchange(
        view.place,
        {side: _name(view, side) for side in (WANT, HAVE)},
        {
            WANT: _amount(view, WANT, want_text),
            HAVE: _amount(view, HAVE, have_text),
        },
        market,
        own,
        number(gold),
        _lit(view),
        int(taken[1]) if taken else None,
    )


def _best(words: Sequence[Word], text: str) -> Word | None:
    """The word that is most like a text, if it is like it at all."""
    best = max(words, key=lambda word: alike(word.text, text), default=None)
    return best if best and alike(best.text, text) >= ALIKE else None


def _name(view: _View, side: str) -> str:
    """The item in one of the two boxes. A long name has two lines."""
    words = scan(view.image, view.box(NAMES[side]), view.height)
    # The edge of the icon can be taken for a sign.
    name = re.sub("^[^A-Za-z]+", "", " ".join(word.text.strip() for word in words))
    return "" if alike(name, "Click to Select") >= ALIKE else name


def _amount(view: _View, side: str, text: str) -> Amount:
    """A number and its colour, which says where it comes from and whether the player has so much."""
    import numpy as np

    field = _inner(view.image.crop(view.box(AMOUNTS[side])).convert("RGB"))
    pixels = np.asarray(field).astype(int)
    red, others = pixels[..., 0], pixels[..., 1:].max(axis=-1)
    brightest = np.maximum(red, others)
    reddish = ((red > INK) & (red - others > REDDER * red)).sum()
    ink, white = (brightest > INK).sum(), (brightest > WHITE).sum()
    if not ink:
        return Amount()
    found = number(text) if re.fullmatch(r"[\d., ]+", text) else None
    if reddish > RED_SHARE * ink:
        return Amount(found, SHORT)
    return Amount(found, TYPED if white > WHITE_SHARE * ink else FILLED)


def _inner(field: Image.Image) -> Image.Image:
    margin_x, margin_y = field.width // 12, field.height // 6
    return field.crop(
        (margin_x, margin_y, field.width - margin_x, field.height - margin_y)
    )


def _lit(view: _View) -> bool:
    red, green, blue = view.image.crop(view.box(BUTTON_BOX)).convert("RGB").split()
    reddish = ImageChops.subtract(red, ImageChops.lighter(green, blue))
    return ImageStat.Stat(reddish).median[0] > LIT


def covered(image: Image.Image, found: Exchange) -> float:
    """How much of the place where the pointer rests is covered, from 0 to 1: by the pointer itself, if the game draws
    it into its picture, and by what hangs on it."""
    import numpy as np

    view, below = _View(image, found.place), (PARKED[0], PARKED[1] + BELOW)
    here, there = (
        np.asarray(view.image.crop(view.box(AROUND, spot)).convert("RGB")).max(axis=-1)
        for spot in (PARKED, below)
    )
    return float((abs(here.astype(int) - np.median(there)) > OTHER_LEVEL).mean())


def orders(image: Image.Image, found: Exchange, closely: bool = False) -> list[Order]:
    """The orders below, in the order in which the game fills the places. `closely` also reads what is written small."""
    view = _View(image, found.place)
    spots = [(x, y) for y in ORDER_ROWS for x in ORDER_COLUMNS]
    texts = view.lines(*((ORDER_STATE, spot) for spot in spots))
    listed = []
    for number_of, (spot, text) in enumerate(zip(spots, texts, strict=True)):
        likely = max(STATES, key=lambda state: alike(text, state))
        state = STATES[likely] if alike(text, likely) >= ALIKE else ""
        if not state and number_of >= (found.count or 0):
            continue
        want, have = view.lines((ORDER_WANT, spot), (ORDER_HAVE, spot))
        if not state:
            # A finished order of which a part was taken can be without a word, and without the second ratio.
            own, best = view.lines((ORDER_OWN, spot), (ORDER_BEST, spot))
            if not prices(own) or prices(best):
                continue
            state = "completed"
        order = Order(
            number(want),
            number(have),
            state,
            *(
                found.place.at((spot[0] + x, spot[1] + y))
                for x, y in (ORDER_BUYING, ORDER_SELLING, ORDER_CLOSE)
            ),
        )
        listed.append(_closely(view, spot, order) if closely else order)
    return listed


def _closely(view: _View, spot: Point, order: Order) -> Order:
    """Adds what an order has brought so far, what is left of it, and how good the best one like it is."""
    own, best, bought, left = view.lines(
        (ORDER_OWN, spot), (ORDER_BEST, spot), (ORDER_BOUGHT, spot), (ORDER_LEFT, spot)
    )
    if not (order.want and order.have) and (order.want or order.have):
        # One of the two numbers was not read, but the ratio says what it is.
        each = prices(own)[:1]
        if each and order.have:
            order = order._replace(want=round(order.have * each[0]))
        elif each:
            order = order._replace(have=round(order.want / each[0]))
    if not order.price:
        return order
    return order._replace(
        **dict(zip(("bought", "left"), _progress(order, bought, left), strict=True)),
        best=meant(best, order.price),
    )


def _progress(order: Order, bought: str, left: str) -> tuple[int | None, int | None]:
    """How much an order has bought, and how much is left to sell. The pictures on the icons spoil some of the numbers.

    Whoever takes a part of a listed order pays its price, so that the one follows from the other.
    """
    each = order.want / order.have

    def readings(text: str, most: int) -> list[int]:
        """What the digits can be. A part of the picture behind them can look like one more."""
        digits = re.sub(r"\D", "", re.sub("[OoDQ]", "0", text))
        found = [int(digits[:end]) for end in range(len(digits), 0, -1)]
        return [one for one in found if one <= most]

    # A better price can bring some more than was asked for.
    haves = readings(left, order.have)
    wants = readings(bought, max(order.want + 1, round(1.5 * order.want)))
    if order.state == "listed":
        # Otherwise it would be finished.
        haves = [rest for rest in haves if rest]
        wants = [got for got in wants if got < order.want]
    for got in wants:
        for rest in haves:
            if abs(got - (order.have - rest) * each) <= 1 + each:
                return got, rest
    if order.state == "completed":
        return (wants[0] if wants else None), (haves[0] if haves else None)
    if haves:
        return int((order.have - haves[0]) * each), haves[0]
    if wants:
        return wants[0], max(0, math.ceil(order.have - wants[0] / each))
    return None, None


def offers(image: Image.Image, found: Exchange, price: float) -> list[Offer]:
    """What other players offer, the best for the player first. Only while the pointer is on the ratio.

    `price` is about how much one piece brings. It decides what a ratio means that has lost its point.
    """
    view, listed = _View(image, found.place), []
    heads = view.lines(*((TABLE_HEAD, (0.0, y)) for y in TABLE_HEADS))
    likeness = [alike(head, "Ratio Stock") for head in heads]
    if max(likeness) < HEAD_ALIKE:
        return []
    top = TABLE_ROWS[likeness.index(max(likeness))]
    words = scan(image, view.box(TABLE_BOX), view.height)
    for text, stock in _table(view, words, top)[:OFFERS]:
        each, pieces = meant(text, price), number(stock)
        # A worse offer never stands above a better one, so this one was read wrong.
        if not each or not pieces or listed and each > listed[-1].price:
            break
        listed.append(Offer(each, pieces))
    return listed


def market(image: Image.Image, found: Exchange) -> Market | None:
    """Both sides of the market. Only while the pointer is on the ratio and Alt is held."""
    view = _View(image, found.place)
    words = scan(image, view.box(BOTH_BOX), view.height)
    texts, first = (
        {},
        view.middle[1] + (TABLE_HEADS[0] + 0.5 * TABLE_PITCH) * view.height,
    )
    for title in (AVAILABLE, COMPETING):
        if word := _best(words, title):
            top = (word.centre[1] - view.middle[1]) / view.height + TITLE_ROW
            texts[title] = _table(view, words, top)
            if AVAILABLE not in texts and word.centre[1] > first:
                # There is a table above it, whose title was not read.
                return None
    # A lost point makes a price a hundred times as high. Most of them are read right, and all are close together.
    ratios = [found.market, *(ratio for rows in texts.values() for ratio, _ in rows)]
    firsts = [each[0] for each in map(prices, ratios) if each]
    if not texts or not firsts:
        return None
    usual = statistics.median_low(firsts)
    available = _side(texts.get(AVAILABLE, ()), usual, -1)
    competing = _side(texts.get(COMPETING, ()), usual, 1)
    if available is None or competing is None:
        return None
    if available.offers and competing.offers:
        gives, asks = available.offers[0].price, competing.offers[0].price
        # Whoever asks for less than somebody gives would have got it.
        if asks < gives * (1 - 2 * ROUNDED):
            return None
    return Market(available, competing)


def _table(view: _View, words: Sequence[Word], top: float) -> list[tuple[str, str]]:
    """The ratio and the stock in each row of a table, and in the one below them.

    The ratios begin and end at another place in every table. Where no words were found, the usual place is read.
    """
    rows, last = [], 0
    for row in range(1, OFFERS + 2):
        spot = (0.0, top + TABLE_PITCH * (row - 1))
        y = view.middle[1] + spot[1] * view.height
        line = [
            word
            for word in sorted(words, key=lambda word: word.left)
            if abs(word.centre[1] - y) < 0.4 * TABLE_PITCH * view.height
        ]
        ratio = "".join(word.text for word in line if word.centre[0] < view.middle[0])
        stock = "".join(word.text for word in line if word.centre[0] > view.middle[0])
        if not prices(ratio):
            (ratio,) = view.lines((OFFER_RATIO, spot))
        if number(stock) is None:
            (stock,) = view.lines((OFFER_STOCK, spot))
        rows.append((ratio, stock))
        if re.search("[:：]", ratio):
            last = row
    # A table with fewer rows is lower, and the numbers of the orders below it have no colon.
    return rows[:last]


def _side(rows: Sequence[tuple[str, str]], usual: float, sign: int) -> Side | None:
    """One side of the market. The prices go up with the rows if `sign` is 1, and down if it is -1.

    None if it has to be read again. A single row that was read wrong is left out.
    """
    listed: list[Offer] = []
    for text, stock in rows[:OFFERS]:
        each, pieces = meant(text, usual), number(stock)
        if not each or not pieces or listed and sign * (each - listed[-1].price) < 0:
            continue
        listed.append(Offer(each, pieces))
    if len(listed) < len(rows[:OFFERS]) - 1:
        return None
    more = number(rows[OFFERS][1]) if len(rows) > OFFERS else None
    return Side(tuple(listed), more or 0)


def choices(image: Image.Image, known: Choices | None = None) -> Choices | None:
    """Reads the list of items to choose from. None if it is not open.

    `known` is what was read before. If the list is still in the same place, this is twice as fast. It moves if another
    window opens or closes beside it.
    """
    if known is None:
        place = _folded_out(image)
        if place is None:
            return None
        field = _search_field(image, place)
    else:
        place, field = known.place, known.field
    view, text = _View(image, place), typed(image, field)
    words = scan(image, view.box(LIST_BOX), image.height)
    column = _column(words, place.height)
    left, top, _, bottom = view.box((-CATEGORY_EDGE, LIST_TOP, 0, LIST_BOTTOM))
    # The game could hide the categories while it looks for a word.
    if not column and (known is None or not text or _best(words, TITLE)):
        return choices(image) if known else None
    if known and column and abs(_edge(column) - left) > ALIGNED * place.height:
        return choices(image)
    left = _edge(column) if column else left
    inside = [word for word in words if top < word.centre[1] < bottom]
    entries = _entries(view, inside, left + FIRST_NAMES * place.height)
    lowest = max((entry.at[1] for entry in entries), default=0) * image.height
    return Choices(
        place,
        field,
        _title(words, column)[0] if column else known.side,
        entries,
        {
            letters(word.text): (
                word.centre[0] / image.width,
                word.centre[1] / image.height,
            )
            for word in inside
            if word in column or letters(word.text) == OWNED
        },
        text,
        lowest > bottom - 1.9 * ROW * place.height,
    )


def unfolded(image: Image.Image, known: Choices) -> bool:
    """Whether the list is open where it was before. This is quick, because only two lines of it are read."""
    name = max(known.categories, key=lambda name: (name == "currency", len(name)))
    (category,) = _View(image, known.place).lines(
        (CATEGORY_LINE, known.place.spot(known.categories[name]))
    )
    (hint,) = _View(image, known.field).lines((SEARCH_LINE, HERE))
    return alike(category, name) >= ALIKE or _hints(hint)


def typed(image: Image.Image, field: Place) -> str:
    """What stands in the search field of the open list. A single sign is only the caret."""
    (text,) = _View(image, field).lines((SEARCH_LINE, HERE))
    return "" if len(letters(text)) < 2 or _hints(text) else text


def has_caret(image: Image.Image, place: Place) -> bool:
    """Whether letters would arrive in the search field of the list. The game shows its hint there as long as they do
    not."""
    return not any(_hints(word.text) for word in _below(image, place))


def _hints(text: str) -> bool:
    return alike(text, HINT) >= HINT_ALIKE


def _folded_out(image: Image.Image) -> Place | None:
    """Where the list is, by its title and its categories."""
    words = scan(image, (0, 0, *image.size), image.height)
    column = _column(words, image.height)
    if not column:
        return None
    lines = [word.centre[1] for word in column]
    step = statistics.median(below - line for line, below in pairwise(lines))
    # How many steps it is from the first one to the last one, even if some in between were overlooked.
    height = (lines[-1] - lines[0]) / round((lines[-1] - lines[0]) / step) / CATEGORY
    height = min(max(height, LOWEST * image.height), image.height)
    _, title = _title(words, column)
    x, y = _edge(column) + CATEGORY_EDGE * height, lines[0] + ROW * height / 2
    if title:
        x, y = title.centre[0], title.centre[1] - LIST_TITLE[1] * height
    return Place((x, y), height, image.size)


def arrived(image: Image.Image, listed: Choices, word: str) -> Place | None:
    """Where the search field is by a word that was typed there. None if it cannot be seen."""
    if alike(typed(image, listed.field), word) >= ALIKE:
        return listed.field
    found = _best(_below(image, listed.place), word)
    return _by_field(found, listed.place) if found else None


def _search_field(image: Image.Image, place: Place) -> Place:
    """The same for a list that has just been opened: by the hint in the empty field, or by the last word. Without any,
    it is where it always is."""
    left, middle = place.middle[0] + SEARCH_LEFT * place.height, SEARCH[1]
    middle = place.middle[1] + middle * place.height
    inside = [
        word
        for word in _below(image, place)
        if len(letters(word.text)) > 1
        and abs(word.left - left) < SEARCH_REACH[0] * place.height
        and abs(word.centre[1] - middle) < SEARCH_REACH[1] * place.height
    ]
    found = max(inside, key=lambda word: len(letters(word.text)), default=None)
    return _by_field(found, place) if found else place


def _below(image: Image.Image, place: Place) -> list[Word]:
    """What is written below the items of the list."""
    return scan(image, _View(image, place).box(SEARCH_BOX), image.height)


def _by_field(word: Word, place: Place) -> Place:
    x = word.left - SEARCH_LEFT * place.height
    y = word.centre[1] - SEARCH[1] * place.height
    return place._replace(middle=(x, y))


def _column(words: Sequence[Word], height: float) -> list[Word]:
    """The categories, which stand below each other. Nothing if there are too few of them."""
    known = [word for word in words if letters(word.text) in CATEGORIES]
    column = max(
        ([word for word in known if _aligned(word, one, height)] for one in known),
        key=len,
        default=[],
    )
    if len(column) < FEWEST_CATEGORIES:
        return []
    return sorted(column, key=lambda word: word.centre[1])


def _edge(column: Sequence[Word]) -> float:
    return sum(word.left for word in column) / len(column)


def _title(words: Sequence[Word], column: Sequence[Word]) -> tuple[str, Word | None]:
    """For which box the list is, and the title that says it."""
    above = [
        word
        for word in words
        if word.text.strip().isupper()
        and word.left > _edge(column)
        and word.bottom < column[0].bottom
    ]
    for side, text in ((WANT, "WANT"), (HAVE, "HAVE")):
        if title := _best(above, text):
            return side, title
    return "", None


def _aligned(word: Word, other: Word, height: float) -> bool:
    return abs(word.left - other.left) < ALIGNED * height


def _entries(view: _View, words: Sequence[Word], first: float) -> list[Entry]:
    """The items, from the left to the right and from the top to the bottom. `first` is where the first names begin."""
    height = view.height
    columns = [first + HALF_COLUMN * height * half for half in range(5)]
    parts: dict[float, list[Word]] = {column: [] for column in columns}
    numbers = []
    for word in words:
        text = word.text.strip()
        if re.fullmatch(r"\d[\d.,]*", text):
            numbers.append(word)
        # The headings are written in capitals, and so is what the game explains about an item.
        elif text.isupper() or sum(map(str.isalpha, text)) < 3:
            continue
        else:
            # The number on the icon can be taken for the beginning of the name.
            joined = re.match(r"(\d[\d.,]*)\s*(?=\D)", text)
            left = word.left + (ICON * height if joined else 0)
            column = min(columns, key=lambda column: abs(column - left))
            if abs(column - left) > ALIGNED * height:
                continue
            if joined:
                middle = left - ICON * height
                numbers.append(word._replace(text=joined[1], right=middle))
                word = word._replace(text=text[joined.end() :], left=left)
            parts[column].append(word)
    entries = []
    for column, lines in parts.items():
        for name in _names(sorted(lines, key=lambda word: word.centre[1]), height):
            y = sum(line.centre[1] for line in name) / len(name)
            figure = next(
                (
                    word
                    for word in numbers
                    if abs(word.centre[1] - y) < ROW * height / 2
                    and -1.3 * ICON * height < word.centre[0] - column
                    and word.centre[0] - column < 2 * (HALF_COLUMN - ICON) * height
                ),
                None,
            )
            right = max(line.right for line in name)
            entries.append(
                (
                    round((y - view.middle[1]) / (ROW * height)),
                    Entry(
                        " ".join(line.text.strip() for line in name),
                        number(figure.text) if figure else None,
                        (
                            (column + right) / 2 / view.image.width,
                            y / view.image.height,
                        ),
                        (
                            (column - ICON_MIDDLE * height) / view.image.width,
                            y / view.image.height,
                        ),
                        figure[1:] if figure else None,
                    ),
                )
            )
    entries.sort(key=lambda entry: (entry[0], entry[1].at[0]))
    return [entry for _, entry in entries]


def _names(lines: Sequence[Word], height: float) -> list[list[Word]]:
    """Puts the lines of a column together to names of one line or two."""
    gaps = [
        (below.centre[1] - line.centre[1]) / height for line, below in pairwise(lines)
    ]
    # How bad the best way to divide the first lines is, and the names it gives: for no line, for one, and so on.
    best: list[tuple[float, list[list[Word]]]] = [(0.0, [])]
    for end, line in enumerate(lines, 1):
        alone = all(gap > NEIGHBOUR for gap in gaps[max(0, end - 2) : end])
        bad, names = best[-1]
        ways = [(bad + (0 if alone else 1), [*names, [line]])]
        if end > 1 and gaps[end - 2] < NEIGHBOUR:
            above, (bad, names) = lines[end - 2], best[-2]
            # And none begins with a small letter.
            if GOES_ON.search(above.text.strip()) or line.text.strip()[:1].islower():
                bad -= 1
            else:
                bad += gaps[end - 2] - SAME_NAME
            ways.append((bad, [*names, [above, line]]))
        best.append(min(ways, key=lambda way: way[0]))
    return best[-1][1]


def counted(
    image: Image.Image,
    entries: Sequence[Entry],
    place: Place,
    beside: Beside | None = None,
) -> list[Entry]:
    """The same items with the numbers on their icons that were overlooked, such as a single digit.

    `beside` is where others have theirs. If nothing is written there, the player has none, and the count is 0. It is
    None if something is there that cannot be read, or if nobody knows where to look.
    """
    view, completed = _View(image, place), []
    for entry in entries:
        count = entry.count
        if count is None and beside and _blank(image, entry, beside):
            count = 0
        elif count is None:
            # It is read as it is: made larger, the strokes of the icon look like a digit beside the number.
            spot = place.spot(entry.icon)
            (text,) = ocr.lines([image.crop(view.box(ICON_NUMBER, spot))])
            found = FIRST_NUMBER.search(text)
            count = number(found[0]) or None if found else None
        completed.append(entry._replace(count=count))
    return completed


def _blank(image: Image.Image, entry: Entry, beside: Beside) -> bool:
    """Whether nothing white is where the first digit of an item's number would be."""
    import numpy as np

    left = entry.icon[0] * image.width + beside.left
    middle, high = entry.icon[1] * image.height + beside.middle, beside.high
    # A digit is not as wide as it is high.
    sides = (
        left - 0.2 * high,
        middle - 0.6 * high,
        left + 0.8 * high,
        middle + 0.6 * high,
    )
    digit = image.crop(tuple(map(round, sides))).convert("RGB")
    shades = np.asarray(scaled(digit, LINE_HEIGHT / digit.height), dtype=int)
    darkest, brightest = shades.min(axis=-1), shades.max(axis=-1)
    return ((darkest > WHITER) & (brightest - darkest < PALER)).mean() < BLANK


def mark(image: Image.Image, found: Exchange | Choices) -> Image.Image:
    """The picture with a box around all that is read, for a person to see whether the boxes are right."""
    marked, view = image.copy(), _View(image, found.place)
    canvas, line = ImageDraw.Draw(marked), max(1, image.height // 500)
    if isinstance(found, Exchange):
        parts = [
            *(TITLE_LINE, MARKET_LINE, OWN_LINE, GOLD_LINE, COUNT_LINE, BUTTON_BOX),
            *(*NAMES.values(), *AMOUNTS.values()),
        ]
        boxes = [view.box(part) for part in parts]
        spots = [(x, y) for y in ORDER_ROWS for x in ORDER_COLUMNS][: found.count or 0]
        boxes += [
            view.box(part, spot)
            for spot in spots
            for part in (ORDER_WANT, ORDER_HAVE, ORDER_STATE)
        ]
    else:
        boxes = [entry.figure for entry in found.entries if entry.figure]
        boxes += [
            view.box(CATEGORY_LINE, found.place.spot(at))
            for at in found.categories.values()
        ]
        boxes.append(_View(image, found.field).box(SEARCH_LINE))
    for box in boxes:
        canvas.rectangle(box, None, "lime", line)
    return marked


def agreement(image: Image.Image) -> Point | None:
    """The button to agree with, if the game asks something in the middle of the window."""
    middle, height = image.width / 2, image.height
    box = middle - 0.4 * height, 0.2 * height, middle + 0.4 * height, 0.8 * height
    for word in scan(image, box, height):
        if word.text.strip().upper() in AGREES:
            return word.centre[0] / image.width, word.centre[1] / height
    return None


class Outside(NamedTuple):
    """What leads to the exchange while it is closed."""

    # The name over the head of Faustus, and the line to choose in a conversation.
    name: Point | None
    option: Point | None
    # The name over the stash. The stash of the guild has another one.
    stash: Point | None = None


def outside(image: Image.Image) -> Outside:
    """Looks through the whole window."""
    size = image.size * 2
    words = [
        word
        for part in PARTS
        for word in scan(
            image, [share * side for share, side in zip(part, size)], image.height
        )
    ]

    def share(word: Word) -> Point:
        return word.centre[0] / image.width, word.centre[1] / image.height

    def nearest(found: Sequence[Word]) -> Point | None:
        """The one that is closest to the character, who stands in the middle."""
        return min(
            map(share, found), key=lambda at: math.dist(at, (0.5, 0.5)), default=None
        )

    # Names in the world are written in capitals. The map writes small ones, and the chat stands at the edge.
    names = [
        word
        for word in words
        if sum(map(str.isupper, word.text)) > sum(map(str.islower, word.text))
    ]
    option = _best([word for word in words if not word.text.isupper()], OPTION)
    left, top, right, bottom = (side * image.height for side in STASH_TITLE)
    return Outside(
        nearest(
            [
                word
                for word in names
                if alike(letters(word.text)[: len(PERSON)], PERSON) >= ALIKE
            ]
        ),
        share(option) if option else None,
        nearest(
            [
                word
                for word in names
                if letters(word.text) == STASH
                and not (
                    left < word.centre[0] < right and top < word.centre[1] < bottom
                )
                and not any(_follows(word, other) for other in names)
            ]
        ),
    )


def _follows(word: Word, other: Word) -> bool:
    """Whether a name in the world is only the end of a longer one that was read in two parts."""
    high = word.bottom - word.top
    level = abs(word.centre[1] - other.centre[1]) < high / 2
    return level and other.left < word.left and word.left - other.right < high


def stash_open(image: Image.Image) -> bool:
    """Whether the window of the stash is open, by its title."""
    box = [side * image.height for side in STASH_TITLE]
    title = "".join(letters(word.text) for word in scan(image, box, image.height))
    # That of the guild says so.
    return STASH in title and GUILD not in title
