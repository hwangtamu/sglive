"""Makes the maps in the stash ready, many at a time.

It reads what the game says about each map on the page of the stash for maps, and takes those out that need something.
In the inventory all of them are identified first, then the blue ones and those that this player cannot play become
white, and then the white ones rare. With Shift held, one orb after the other is used without a way back to the stack.
Then they go back, and the next ones come out. Whatever is ready already stays where it is.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
from collections import Counter
from collections.abc import Callable, Sequence
from typing import NamedTuple

from companion import maps, ocr, trade, wishes
from companion.cards import MAGIC, NORMAL, RARE, UNIQUE, Card
from companion.exchange import Point
from companion.maps import ALCHEMY, ALL, HIGHEST, SCOURING, WISDOM, Mapper, Order
from companion.panels import Panels
from companion.stow import TOO_LONG
from companion.trade import Trouble

# What is done with the maps: they are made ready, or only the blue ones are, or they are only identified.
ROLL, BLUE, IDENTIFY = "roll", "blue", "identify"

MANY = "批量|成批|整批|一批批?|大量"
CHEST = "仓库"
A_MAP = "(?:的)?(?:地图|图)?"
BLUES = f"(?:蓝色?|魔法){A_MAP}"
# "重铸" is what the Orb of Scouring does.
SCOURS = f"(?:重铸|洗白)(?!石)(?:掉|一下|所有|全部|仓库里?的?)*(?:{BLUES}|{A_MAP})?"
READS = "(?:[没未](?:有|经)?)?(?:鉴定|辨识|识别)(?:过的?)?(?!卷|石)(?:掉|一下|完|好)*"
# What comes with it says nothing more.
JOINS = "包括|包含|其中|顺便|同时|并且?|以及|还有"
ROLLS = f"{maps.WHAT_ROLLS}|洗"
# They go back in any case.
BACK = "(?:洗?[完好]了?)?(?:然后|再|就|都|后|之后|并)*(?:把它们)?(?:放|存|收|塞)(?:回|进|到)(?:去|仓库(?:里面?)?)"
# Whoever says one of these wants to have them in the inventory, or to do something else with them.
STAYS = "拿出|取出|拿来|出来|别放|不要放|不用放|留在|装置"
IN_BAG = "身上|背?包(?!括|含)里?"
ANY_TIER = "(?:所有|全部|每个?|各个?|任何)(?:等级|级别|级|阶)的?"


def _pages(found: re.Match) -> str:
    """Pages that were named in English, in the words of a Chinese request."""
    return f"第{found[1]}到{found[2] or found[1]}页"


# Some of the pages that a tier has: "第 1-6 页", "第三页" and "前两页".
_N = maps._N
PAGES = (
    rf"(?:第)?(?P<first>{_N})(?:页)?(?:[-~～—–]|到|至)(?:第)?(?P<last>{_N})页(?:里面?)?"
    rf"|前(?P<many>{_N})页(?:里面?)?|第(?P<one>{_N})页(?:里面?)?"
)
ENGLISH = (
    (
        r"(?:\b(?:on|from|in)\s+(?:the\s+)?)?\bpages?\s*(\d+)(?:\s*(?:-|to)\s*(\d+))?",
        _pages,
    ),
    (r"\b(?:in\s+)?(?:bulk|batch(?:es)?|mass)\b", "批量"),
    (r"\bidentify(?:ing)?\b", "鉴定"),
    (r"\b(?:scour|reforge)(?:ing)?\b", "重铸"),
    (r"\b(?:blue|magic)\b", "蓝色"),
    (r"\b(?:in|from)\s+(?:the\s+|my\s+)?stash\b", "仓库里的"),
)

# So many times something is tried that changes nothing, and how long the whole takes at most.
TRIES, MOST_SECONDS = 3, 3600

STARTS = {
    ROLL: "开始洗仓库里的 {tier} 地图，会用掉知识卷轴、重铸石和点金石。要停就说“停”。",
    BLUE: "开始重铸仓库里的蓝色 {tier} 地图，再点金，会用掉重铸石和点金石。要停就说“停”。",
    IDENTIFY: "开始鉴定仓库里的 {tier} 地图，会用掉知识卷轴。要停就说“停”。",
}
TAKES, WORKS = "看仓库里的 {tier}，第 {page} 页……", "这一批 {count} 张，在{what}……"
DOING = {WISDOM: "鉴定", SCOURING: "用重铸石", ALCHEMY: "点金"}
IDENTIFIED = "鉴定了 {count} 张地图。"
NOTHING = "{where}{tier} 地图里，没有要{what}的。"
WHAT = {ROLL: "洗", BLUE: "重铸", IDENTIFY: "鉴定"}
RETURNED = "都放回仓库了。"
NOT_RETURNED = "有 {count} 张放不回仓库，还在背包里，地图页可能满了。"
NO_CARD = "看不清地图的说明，我先停下来。"
NO_ROOM = "背包满了，腾出几格再说一次。"
OTHERS_LEFT = "另外有 {count} 张不用动。"


class Task(NamedTuple):
    """What the player wants to have done with many maps."""

    what: str = ROLL
    # Which ones: how many, of which tiers, and what they may not have.
    order: Order = Order(rolls=True, count=ALL)
    # Whether they lie in the inventory, and stay there.
    here: bool = False
    # The first and the last of the pages that are to be looked at. 0 as the last one means all.
    first: int = 1
    last: int = 0


def hear(text: str) -> Task | None:
    """What is to be done with many maps. None if the words are about something else. A few maps that come out of the
    stash to be opened are a matter for maps.py."""
    plain = text
    for english, chinese in ENGLISH:
        plain = re.sub(english, chinese, plain, flags=re.IGNORECASE)
    plain = maps._chinese(plain)
    first, last = 1, 0
    if found := re.search(PAGES, plain):
        ends = [found["first"] or found["one"] or "1"]
        ends.append(found["last"] or found["many"] or found["one"])
        first, last = sorted(wishes.count(end) or 0 for end in ends)
        if not first:
            return None
        # Only the stash has pages.
        plain = plain.replace(found[0], CHEST + "里的")
    if re.search(f"{STAYS}|{wishes.ADVICE}|{wishes.ASKED}", plain):
        return None
    many, chest, here = (
        bool(re.search(words, plain)) for words in (MANY, CHEST, IN_BAG)
    )
    rest, back = re.subn(BACK, " ", plain)
    rest = re.sub(f"{MANY}|{JOINS}", " ", rest)
    rest, scours = re.subn(SCOURS, " 图 ", rest)
    rest, blues = re.subn(BLUES, " 图 ", rest)
    rest, reads = re.subn(READS, " ", rest)
    rolls = bool(re.search(ROLLS, rest))
    if rolls:
        what = BLUE if blues and not (scours or reads or many) else ROLL
    elif scours or blues and re.search("点", rest):
        what = BLUE
    elif reads:
        what = IDENTIFY
    else:
        return None
    if what == ROLL and (here and not (many or back) or not (many or chest or back)):
        return None
    if scours + blues + reads and not re.search(maps.MAP, plain):
        # Other things can be blue too.
        return None
    rest, every = re.subn(ANY_TIER, " ", rest)
    order = maps.hear(rest if rolls else f"洗{rest}")
    if order and order.unknown:
        return Task(what, order)
    if order is None or not order.rolls:
        return None
    if order.aim or order.this or order.again or order.area:
        return None
    if order.count > 0 and what == ROLL and not (many or back):
        # "从仓库拿五张 T6 洗了" leaves them in the inventory.
        return None
    if every:
        order = order._replace(tier=HIGHEST, least=1)
    order = order._replace(count=order.count or ALL, takes=False)
    return Task(what, order, here and not chest, first, last)


class Batcher:
    """Does something with many maps, by the hands of the Mapper."""

    def __init__(self, mapper: Mapper) -> None:
        self.mapper, self.trader = mapper, mapper.trader
        self.begin(Task())

    def begin(self, task: Task) -> None:
        self.task = task
        # How many are finished, and what those say that could not be made ready.
        self.finished = 0
        self.hopeless: list[Card] = []
        # How many need nothing, and why others are not changed, by the page that they lie on.
        self.fine: dict[tuple[int, int], int] = {}
        self.others: dict[tuple[int, int], Counter[str]] = {}

    async def answer(
        self, words: str, process: int, start: Callable[[], None]
    ) -> str | None:
        """Does what the words ask for, and gives what to say then. None if they are about something else."""
        task = hear(words)
        if task is None or not await asyncio.to_thread(ocr.ready):
            return None
        if task.order.unknown:
            names = "、".join(maps.cards.MODS)
            return maps.UNKNOWN.format(what=task.order.unknown, names=names)
        self.trader.attach(process)
        self.mapper.begin()
        self.begin(task)
        start()
        try:
            async with asyncio.timeout(MOST_SECONDS):
                return await self.do()
        except (Trouble, TimeoutError) as trouble:
            said = self.told()
            said += str(trouble) if isinstance(trouble, Trouble) else TOO_LONG
            self.mapper.note(
                f"批量洗图停下来了：{said} 最后的画面：{self.trader.keep()}"
            )
            return said

    async def do(self) -> str:
        mapper, order = self.mapper, self.task.order
        await mapper.arrive()
        if not self.task.here:
            tier = order.tier or mapper.usual()
            order = order._replace(tier=tier, least=order.least or tier)
            mapper.show(STARTS[self.task.what].format(tier=order.called))
        await mapper.stash()
        bag = await mapper.freed()
        if self.task.here:
            cells = list(await mapper.maps_in(bag, order, one=False))
            await self.work(cells[: None if order.count == ALL else order.count])
            return self.told() or self.nothing("背包里的", order)
        for lower in range(order.tier, order.least - 1, -1):
            await self.tier(lower)
            if not self.missing:
                break
        said = self.told()
        # Those that were finished lie among the others now.
        fine = sum(self.fine.values()) - self.finished
        if self.finished and order.count == ALL and fine > 0:
            said += OTHERS_LEFT.format(count=fine)
        if self.finished:
            return said + RETURNED
        return (said if self.hopeless else "") + self.nothing("仓库里的 ", order)

    def nothing(self, where: str, order: Order) -> str:
        tier = order.called if order.tier else ""
        return NOTHING.format(where=where, tier=tier, what=WHAT[self.task.what])

    @property
    def missing(self) -> int:
        """How many more are to be done."""
        count = self.task.order.count
        return maps.HIGHEST * 1000 if count == ALL else max(0, count - self.finished)

    def told(self) -> str:
        """What was done, and what it has cost."""
        mapper = self.mapper
        mapper.fine, mapper.left = 0, sum(self.others.values(), Counter())
        if self.hopeless:
            mapper.left[maps.STUBBORN] = len(self.hopeless)
        identifies = self.task.what == IDENTIFY
        mapper.done = 0 if identifies else self.finished
        said = IDENTIFIED.format(count=self.finished) if identifies else ""
        return (said if self.finished else "") + mapper.told()

    # ---- The page of the stash for maps

    async def tier(self, tier: int) -> None:
        """Does it with all maps of a tier that need it, as many at a time as fit into the inventory."""
        # What was put back lies there too.
        number = self.task.first - 1
        while self.missing and not 0 < self.task.last <= number:
            page = await self.open(tier, number)
            if page is None:
                break
            room = min(len(page.bag_free), self.missing)
            if not room:
                raise Trouble(NO_ROOM)
            if wanted := await self.wanted(page, (tier, number), room):
                await self.batch(wanted, page)
            else:
                number += 1

    async def open(self, tier: int, number: int) -> Panels | None:
        """One of the pages that a tier has. None if there is no such page or no such map."""
        mapper, name = self.mapper, f"T{tier}"
        mapper.show(TAKES.format(tier=name, page=number + 1))
        page = await mapper.map_tab()
        if name not in page.kinds or number >= max(1, len(page.pages)):
            return None
        for _ in range(maps.TRIES):
            if page.chosen == name:
                break
            await self.trader.hands.click(page.kinds[name])
            page = await mapper.turned(lambda now: now.chosen == name and now.maps)
        if page.chosen != name:
            mapper.note(f"点了 {name}，选中的还是 {page.chosen}")
            return None
        if page.pages:
            # At first the maps of the page before are still to be seen. Those of the open one stay as they are.
            before = page.maps or ()
            await self.trader.hands.click(page.pages[number])
            page = await mapper.turned(
                lambda now: now.maps
                and (len(now.maps) != len(before) or maps._new_in(now.maps, before))
            )
        return page

    async def wanted(
        self, page: Panels, place: tuple[int, int], most: int
    ) -> list[Point]:
        """The maps on a page that need something, but no more than so many."""
        found, self.fine[place], self.others[place] = list[Point](), 0, Counter()
        for at in page.maps or ():
            card = await self.mapper.card(at)
            if card is None:
                self.others[place][maps.UNCLEAR] += 1
            elif why := self.fixed(card):
                self.others[place][why] += 1
            elif any(card.like(other) for other in self.hopeless):
                continue
            elif not self.next(card):
                self.fine[place] += 1
            else:
                found.append(at)
                if len(found) == most:
                    break
        return found

    async def batch(self, wanted: Sequence[Point], page: Panels) -> None:
        """Takes maps out of the open page, does what they need, and puts them back. If the player interrupts that, they
        stay in the inventory."""
        # From the last one to the first, so that none of them can move up into a place that is still to be clicked on.
        await self.trader.hands.click_each(wanted[::-1], "ctrl")
        cells = maps._new(await self.mapper.bag(), page.bag)
        if not cells:
            raise Trouble(maps.NOT_TAKEN)
        self.mapper.note(f"从仓库拿出来 {len(cells)} 张要处理的地图")
        try:
            await self.work(cells)
        except Trouble as trouble:
            # An orb is used up, for example. What went wrong first is what matters.
            with contextlib.suppress(Trouble):
                await self.put_back(cells)
            raise trouble
        await self.put_back(cells)

    async def put_back(self, cells: Sequence[Point]) -> None:
        await self.mapper.map_tab()
        if left := await self.mapper.stower.click(cells):
            raise Trouble(NOT_RETURNED.format(count=len(left)))

    # ---- What each map needs

    def fixed(self, card: Card) -> str:
        """Why a map is left as it is although it is not as it should be. Empty for all others."""
        if self.task.what == IDENTIFY:
            return ""
        if card.rarity == UNIQUE:
            return maps.LEGEND
        return maps.CORRUPT if card.fixed and self.is_bad(card) else ""

    def is_bad(self, card: Card) -> bool:
        return card.unread or bool(card.bad(self.task.order.avoid))

    def next(self, card: Card, begun: bool = False) -> str:
        """The orb that a map needs next. Empty if it needs none. A blue one that was `begun` with is no longer blue."""
        what = self.task.what
        if what == BLUE and card.rarity != MAGIC and not begun:
            return ""
        if card.unread:
            return "" if card.fixed and what != IDENTIFY else WISDOM
        if what == IDENTIFY or card.fixed:
            return ""
        if card.rarity == NORMAL:
            return ALCHEMY
        good = card.rarity == RARE and not card.bad(self.task.order.avoid)
        return "" if good else SCOURING

    async def work(self, cells: Sequence[Point]) -> None:
        """Does with the maps in these cells what they need, the same step with all of them."""
        mapper, cards = self.mapper, dict[Point, Card]()
        for at in cells:
            card = await mapper.card(at)
            if card and not self.fixed(card) and self.next(card):
                cards[at] = card
        rolled, failures = Counter[Point](), 0
        while cards:
            for orb in (WISDOM, SCOURING, ALCHEMY):
                those = [at for at in cards if self.next(cards[at], True) == orb]
                if not those:
                    continue
                mapper.show(WORKS.format(count=len(cells), what=DOING[orb]))
                before = {at: cards[at] for at in those}
                changed = await self.use(orb, those, cards)
                for at in changed:
                    if orb == SCOURING:
                        mapper.removed.update(before[at].bad(self.task.order.avoid))
                    rolled[at] += orb == ALCHEMY
                failures = 0 if changed else failures + 1
                if failures == TRIES:
                    raise Trouble(maps.NO_USE.format(orb=wishes.spoken(orb)))
            for at, card in [*cards.items()]:
                if not self.next(card, True):
                    del cards[at]
                    if card.fixed and self.fixed(card):
                        self.hopeless.append(card)
                    else:
                        self.finished += 1
                elif rolled[at] >= maps.MOST_ROLLS and card.rarity == RARE:
                    del cards[at]
                    self.hopeless.append(card)

    async def use(
        self, orb: str, those: Sequence[Point], cards: dict[Point, Card]
    ) -> list[Point]:
        """Uses an orb on each of these cells, and reads what the maps say then into `cards`. Gives the cells where it
        has worked."""
        mapper, hands = self.mapper, self.trader.hands
        place = await mapper.find(orb)
        # Without an orb on the pointer, a click would pick the map up.
        there = await mapper.stower.described(place)
        those = those[: max(1, there.count if there else 1)]
        try:
            await hands.click(place, right=True)
            await hands.click_each(those, "shift")
        finally:
            moved = await self.let_go(those)
        changed = []
        for at in those:
            old = cards[at]

            def other(now: Card, old: Card = old) -> bool:
                return (now.rarity, now.unread) != (old.rarity, old.unread)

            card = None if moved else await mapper.card(at, other, trade.SOON)
            if card:
                mapper.spent[orb] += 1
                changed.append(at)
            elif card := await mapper.card(at):
                pass
            else:
                raise Trouble(NO_CARD)
            cards[at] = card
        if len(changed) < len(those):
            mapper.note(f"{orb}：{len(those)} 张里有 {len(changed)} 张变了")
        return changed

    async def let_go(self, those: Sequence[Point]) -> bool:
        """Takes the orb off the pointer, or a map. Gives whether it was a map: if the orb was not taken, each click has
        put one map down and picked the next one up. All of them are still there, but each lies in another cell.
        """
        await self.trader.hands.click(self.mapper.aside, right=True)
        bag = await self.mapper.bag()
        empty = [at for at in those if not bag.item(at)]
        for at in empty:
            await self.mapper.put_back(at)
        return bool(empty)
