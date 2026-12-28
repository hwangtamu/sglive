"""Puts things from the inventory back into the stash.

Many small icons look alike, and a model that looks at the whole window cannot tell which cell holds what. The program
moves the pointer over one item of each kind instead, and reads its name in the description that the game shows then.
"""

from __future__ import annotations

import asyncio
import io
import re
from collections.abc import Awaitable, Callable, Sequence
from typing import NamedTuple

from companion import control, exchange, ocr, wishes
from companion.desk import Desk
from companion.exchange import Box, Point, alike, number, scan
from companion.ocr import Word, same
from companion.trade import UNREADABLE, Trader, Trouble
from companion.wishes import Wish
from PIL import Image

# How long the whole takes at most.
MOST_SECONDS = 180
# How often a click is tried that did not move anything, and how often a description is looked for.
TRIES = 2

# What is said to the stash, besides its name.
PUT = "放|存|收|丢|扔|塞|移|搬|转|挪|送"
INSIDE = "(?:回|进|到|入|在|去)"
CHEST = "(?:我的)?仓库(?:里面|里头|里)?(?:去)?"
STORES = re.compile(
    f"(?:{PUT})(?:一?下|{INSIDE})*{CHEST}|"
    f"(?:{PUT})(?:一?下|一?点儿?|一?些)?(?P<items>.{{1,20}}?){INSIDE}+{CHEST}"
)
# These ask for something else, or for the opposite. The first ones are only polite.
POLITE = "能不能|可不可以|能否"
ELSE = f"{wishes.INTO}|{wishes.ADVICE}|卖|[了过]吗|没有|没$|哪|多少|别(?!的)|不"
# How the items have come into the inventory, which says nothing about them.
BROUGHT = "(?:换|买|收|赚|拿|捡|打|剩)(?:来|到|回来?|出来?|下)的?|别的"
STORES_EN = (
    re.compile(
        r"(?:put|move|return|store|stash|deposit|dump|drop|throw|place|send|bring|transfer)\s+(?:back\s+)?"
        r"(?P<items>.+?)\s+(?:back\s+)?(?:in|into|to|inside)\s+(?:the\s+|my\s+)?stash(?:\s+tab)?$",
        re.IGNORECASE,
    ),
    re.compile(r"(?:stash|store|deposit)\s+(?P<items>.+)$", re.IGNORECASE),
)
THEM = r"^(?:it|them|this|that|these|those)$"
# Without one of these, and if no item is named, only what was exchanged last is meant.
EVERYTHING = "所有|全部|全都|东西|通货|每"
# These stay if the player only speaks of all that is there.
KEPT = ("Scroll of Wisdom", "Portal Scroll")

# The part of a cell that shows its item without the number, in shares of the cell and from its middle, and the size it is
# compared in. One of two is moved by so many pixels, because the cells are not on whole ones.
ART, SIDE, MOVED = (-0.3, -0.22, 0.46, 0.46), 24, 2
# Two icons that differ by no more than this on the average, of 255 levels, show the same.
SAME_ICON = 10

# The line below the name in the description of what can lie in a cell more than once, and what is in it.
STACK, STACK_ALIKE = "Stack Size", 0.8
AMOUNT = re.compile(r"(\d[\d.,]*)\s*/\s*\d")
SMALL_WORDS = {"of", "the", "and", "to", "in", "a"}
# Where a description stands: above the item if there is room, or else anywhere around it. In heights of the window.
ABOVE, AROUND = (-0.45, -0.6, 0.45, 0.0), (-1.2, -1.0, 1.0, 1.0)

NO_STASH = (
    "没找到仓库。先自己打开仓库，再说一次。想让我自己走过去，"
    "就把鼠标停在仓库箱子上，按住键说“记住这个是仓库”。"
)
IN_THE_WAY = "交易所的窗口关不掉，我先停下来。"
NO_BAG = "看不到背包，我先停下来。"
FULL = "{name}放不进仓库，现在开着的这一页可能满了，或者不收它。换到放得下的那一页，再说一次。"
LEFT = "还有 {cells} 格没放进去，仓库可能满了。"
NONE = "背包里没看到{what}。"
UNKNOWN = "有 {cells} 格东西我看不出是什么。"
TOO_BIG = "我只能整格地放，照你说的数量，没有哪一格放得进去，所以没动。"
TOO_LONG = "时间太久了，我先停下来。"


class Tip(NamedTuple):
    """What the game says about the item below the pointer: its name, and how many of it are in the cell."""

    name: str
    count: int


def hear(text: str, brought: str = "") -> Wish | None:
    """What is to be put into the stash. None if the words are about something else, or not all of them are known.

    `brought` is what the last orders have brought.
    """
    plain = re.sub(POLITE, " ", _english(text))
    found = STORES.search(plain)
    if not found or re.search(ELSE, plain[: found.start()] + plain[found.end() :]):
        return None
    rest = f"{plain[: found.start()]} {found['items'] or ''} {plain[found.end() :]}"
    wish = wishes.about(re.sub(BROUGHT, " ", rest))
    if wish.rest:
        return None
    if wishes.names_nothing(wish) and brought and not re.search(EVERYTHING, rest):
        wish = wish._replace(items=(brought,))
    return wish._replace(text=text)


def _english(text: str) -> str:
    """An English request in the words of a Chinese one."""
    plain = wishes.asked_for(text)
    for pattern in STORES_EN:
        if found := pattern.match(plain):
            # "Put them back into the stash" does not say what.
            named = re.sub(THEM, "", found["items"], flags=re.IGNORECASE).strip()
            return f"把{wishes.translated(named) if named else ''}放回仓库"
    return text


def tip(image: Image.Image, at: Point, where: Box = ABOVE) -> Tip | None:
    """The description of the item at a point, if there can be several of it in one cell. None if there is none."""
    x, y, high = at[0] * image.width, at[1] * image.height, image.height
    left, top, right, bottom = (side * high for side in where)
    words = scan(image, (x + left, y + top, x + right, y + bottom), high)
    for line in words:
        size = AMOUNT.search(line.text)
        if size and alike(re.sub(r"[\d.,/]", "", line.text), STACK) >= STACK_ALIKE:
            if name := _heading(words, line):
                return Tip(wishes.known(_written(name)), number(size[1]) or 0)
    return None


def _written(name: str) -> str:
    """A name as it is written everywhere else. The descriptions have it in capitals."""
    return " ".join(
        word if word in SMALL_WORDS else word.capitalize()
        for word in name.lower().split()
    )


def _heading(words: Sequence[Word], line: Word) -> str:
    """The name above a line of a description. Both stand in its middle."""
    tall = line.bottom - line.top
    above = [
        word
        for word in words
        if 0 < line.centre[1] - word.centre[1] < 3 * tall
        and abs(line.centre[0] - word.centre[0]) < tall
        and word.bottom < line.centre[1]
    ]
    # It is written larger than what can shine through the description.
    return max(above, key=lambda word: word.bottom - word.top).text if above else ""


def grouped(
    image: Image.Image, cells: Sequence[Point], size: Point
) -> list[list[Point]]:
    """The cells of the inventory, those that show the same together. The kind with the most of them comes first."""
    import numpy as np

    wide, tall = size[0] * image.width, size[1] * image.height
    left, top, right, bottom = ART
    whole = SIDE + 2 * MOVED
    kinds: list[tuple[np.ndarray, list[Point]]] = []

    def differs(one: np.ndarray, other: np.ndarray) -> float:
        inner = one[MOVED : MOVED + SIDE, MOVED : MOVED + SIDE]
        steps = range(2 * MOVED + 1)
        return min(
            float(np.abs(inner - other[down : down + SIDE, over : over + SIDE]).mean())
            for down in steps
            for over in steps
        )

    for cell in cells:
        x, y = cell[0] * image.width, cell[1] * image.height
        box = x + left * wide, y + top * tall, x + right * wide, y + bottom * tall
        part = image.crop(tuple(map(round, box))).resize((whole, whole))
        icon = np.asarray(part.convert("RGB"), dtype=float)
        near = min(kinds, key=lambda kind: differs(icon, kind[0]), default=None)
        if near and differs(icon, near[0]) <= SAME_ICON:
            near[1].append(cell)
        else:
            kinds.append((icon, [cell]))
    return sorted((group for _, group in kinds), key=len, reverse=True)


class Stower:
    """Understands what is to be put away, and does it."""

    def __init__(
        self,
        trader: Trader,
        show: Callable[[str], None],
        note: Callable[[str], None],
        find_stash: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self.trader, self.show, self.note = trader, show, note
        self.find_stash = find_stash
        # Where the last description stood, and whether one was seen at all.
        self.where, self.seen = ABOVE, False

    async def answer(
        self, words: str, process: int, begin: Callable[[], None]
    ) -> str | None:
        """Does what the words ask for, and gives what to say then. None if they are about something else.

        `begin` is called before the first click.
        """
        wish = hear(words, self.trader.got)
        if wish is None:
            return None
        if not await asyncio.to_thread(ocr.ready):
            self.note(ocr.MISSING)
            return UNREADABLE
        self.trader.attach(process)
        begin()
        try:
            async with asyncio.timeout(MOST_SECONDS):
                return await self.store(wish)
        except (Trouble, TimeoutError) as trouble:
            said = str(trouble) if isinstance(trouble, Trouble) else TOO_LONG
            self.note(f"放回仓库停下来了：{said} 最后的画面：{self.trader.keep()}")
            return said

    async def store(self, wish: Wish) -> str:
        """Puts away what is meant. Gives a report."""
        trader = self.trader
        self.show("去仓库……")
        await self.reach()
        bag = await trader.bag()
        if bag is None:
            raise Trouble(NO_BAG)
        if bag.bag_free:
            await trader.put_down(bag)
            bag = await trader.bag() or bag
        # The picture that the cells were found in.
        image = Image.open(io.BytesIO(trader.hands.jpeg)).convert("RGB")
        groups = await asyncio.to_thread(grouped, image, bag.bag, bag.bag_cell)
        self.show("看看背包里有什么……")
        seen: list[tuple[str, list[Point]]] = []
        for group in groups:
            found = await self.described(group[0])
            seen.append((found.name if found else "", group))
        self.note(f"背包里有：{[(name, len(group)) for name, group in seen]}")
        chosen: dict[str, list[Point]] = {}
        for name, group in seen:
            if name and _meant(wish, name):
                chosen.setdefault(name, []).extend(group)
        if not chosen:
            unknown = sum(len(group) for name, group in seen if not name)
            return NONE.format(what=_called(wish)) + (
                UNKNOWN.format(cells=unknown) if unknown else ""
            )
        done, left = [], 0
        for name, cells in chosen.items():
            self.show(f"放回仓库：{wishes.spoken(name)}")
            moved, rest = await self.move(name, await self.part(wish, cells))
            left += rest
            if moved:
                done.append(f"{moved} 格{wishes.spoken(name)}")
        if not done:
            return TOO_BIG
        text = f"放回仓库了：{'、'.join(done)}。"
        return text + (LEFT.format(cells=left) if left else "")

    async def reach(self) -> None:
        """Opens the stash, whatever is open now."""
        trader = self.trader
        desk = Desk(trader)
        if await trader.is_open():
            # The exchange and its lists stand in front of the inventory.
            if not await desk.leave():
                raise Trouble(IN_THE_WAY)
            trader.near = None
        elif await asyncio.to_thread(exchange.stash_open, await trader.hands.look()):
            return
        else:
            # A click into the world would drop what hangs on the pointer.
            async with trader.unpacked() as bag:
                if bag and bag.bag_free:
                    await trader.put_down(bag)
        if not await desk.open_stash():
            if self.find_stash is None:
                raise Trouble(NO_STASH)
            await self.find_stash()

    async def described(self, cell: Point) -> Tip | None:
        """What the game says about the item in a cell."""
        self.trader.hands.move(cell)
        for tries in range(TRIES):
            await asyncio.sleep(control.SETTLE_SECONDS)
            image = await self.trader.hands.look()
            places = [self.where]
            if tries and not self.seen:
                # Nobody knows yet where they stand.
                places.append(AROUND)
            for where in places:
                if found := await asyncio.to_thread(tip, image, cell, where):
                    self.where, self.seen = where, True
                    return found
        return None

    async def part(self, wish: Wish, cells: Sequence[Point]) -> Sequence[Point]:
        """Those of the cells that are to be put away, if the player has said how many pieces. Stacks stay whole."""
        if not (wish.amount or wish.keep or wish.half):
            return cells
        found = [await self.described(cell) for cell in cells]
        counts = [one.count if one else 0 for one in found]
        most = sum(counts) // 2 if wish.half else sum(counts) - wish.keep
        most = min(wish.amount, most) if wish.amount else most
        part = []
        for cell, count in zip(cells, counts, strict=True):
            if 0 < count <= most:
                part.append(cell)
                most -= count
        return part

    async def move(self, name: str, cells: Sequence[Point]) -> tuple[int, int]:
        """Moves the items in some cells into the stash. Gives how many cells are empty now, and how many are not."""
        trader = self.trader
        if not cells:
            return 0, 0
        for _ in range(TRIES):
            await trader.hands.click(cells[0], "ctrl")
            bag = await trader.bag()
            if bag is None:
                raise Trouble(NO_BAG)
            if bag.item(cells[0]) is None:
                break
        else:
            raise Trouble(FULL.format(name=wishes.spoken(name)))
        for cell in cells[1:]:
            await trader.hands.click(cell, "ctrl")
        bag = await trader.bag()
        if bag is None:
            raise Trouble(NO_BAG)
        left = sum(1 for cell in cells if bag.item(cell))
        return len(cells) - left, left


def _meant(wish: Wish, name: str) -> bool:
    """Whether an item is one of those that are to be put away."""
    if wishes.stays(name, wish.without):
        return False
    if wish.items or wish.kinds:
        return wish.means(name)
    return not any(same(name, kept) for kept in KEPT)


def _called(wish: Wish) -> str:
    """What the player has asked for, as it is read aloud."""
    names = [wishes.spoken(item) for item in wish.items] + list(wish.kinds)
    return "和".join(names) or "能放回去的东西"
