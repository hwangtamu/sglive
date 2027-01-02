"""The exchange in the window of the game, as the broker uses it. The trader moves the mouse for it.

Nothing is taken for done before the window shows it, and an order is only placed if what the game itself fills in for
it goes together with the price that the broker has read.
"""

from __future__ import annotations

import asyncio
import math
import re
import time
from collections.abc import AsyncIterator, Callable, Sequence
from functools import partial

from companion import control, exchange, landmarks, scene, trade, wishes
from companion.broker import Deal, Full, Refused
from companion.exchange import HAVE, SHORT, WANT, Market, Order, Point
from companion.ocr import same
from companion.scene import Thing
from companion.trade import (
    GREY,
    TOO_FEW,
    TRIES,
    Lot,
    Missing,
    Trader,
    Trouble,
)
from PIL import Image

# So many markets in a row can be unreadable at first, before it must be something else.
BLIND = 4
# What is filled at once has to bring at least so much of what was expected.
AS_GOOD = 0.98
# What the game fills in for an order that will wait is for those who sell at once. It is less than the order asks for,
# but not by more than this, or one of the two prices was read wrong.
FAR_LESS = 4
# How many items are watched. The categories of the game's list, those with the most trade first, and those of a kind.
MOST_WATCHED = 150
CATEGORIES = "popular currency fragments scarabs essences delve catalysts oils delirium breach legion".split()

# Two places that are closer together are in the same cell of the inventory.
SAME_CELL = 0.01

# What players call the tabs of the stash with the items of a kind, and those with all that is ordinary currency.
TAB_NAMES = {
    "精华": "ess|精华",
    "圣甲虫": "scar|frag|甲虫|碎片",
    "化石": "foss|delve|化石|地心|矿",
    "共振器": "reso|delve|共振|地心|矿",
    "圣油": "oil|blight|油|凋落|枯萎",
    "催化剂": "cata|ulti|催化",
    "纹身": "tatt|纹身",
    "预兆": "omen|预兆",
}
CURRENCY_TABS = "curr|通货|货币"
# So many of them are opened, and the game takes so long to show what is in one. The row on top of the stash is above
# that share of the window.
MOST_TABS, LOADS, TABS_ABOVE = 3, 1.5, 0.17

SLOW = "搜索框里打不进字。套利要选几百次物品，一页页翻太慢。把输入法切到英文，再说“继续套利”。"
UNSEEN = "按住 Alt 看不到买卖两边的价格，没法套利。请看看游戏设置里 Alt 是不是被改了，或者把日志发给我。"


class Desk:
    """Everything that a broker needs to be done at the exchange."""

    def __init__(self, trader: Trader) -> None:
        self.trader, self.note = trader, trader.note
        # Whether both sides of a market were seen before, and how often they were not since then.
        self.sighted, self.blind = False, 0
        # The items whose market was seen last, and that market.
        self.last: tuple[tuple[str, str], Market] | None = None
        # The cells of the inventory that were filled before anything came in, or None if that is not known, and whether
        # something has come in since they were empty of it.
        self.own: list[Point] | None = None
        self.received = False
        # How many cells of what has come in the stash did not take last time.
        self.remaining = 0

    def now(self) -> float:
        return time.time()

    async def pause(self, seconds: float) -> None:
        await asyncio.sleep(seconds)

    # ---- Looking

    async def orders(self) -> list[Order]:
        rows: list[Order] = []
        for tries in range(TRIES + 1):
            if tries:
                await self.trader.open()
            rows = await self.trader.rows(closely=True)
            if self.trader.near.count in (None, len(rows)):
                return rows
        raise Trouble(f"订单看不清，只认出 {len(rows)} 个，我先停下来。")

    async def choose(self, want: str, have: str) -> None:
        trader = self.trader
        await trader.pair(want, have)
        if not trader.can_search:
            raise Trouble(SLOW)

    async def market(self, want: str, have: str) -> Market | None:
        try:
            await self.choose(want, have)
        except Missing as missing:
            self.note(str(missing))
            # The list can still be open.
            await self.trader.open()
            return None
        seen = await self.sides((want, have))
        if seen:
            self.last, self.sighted, self.blind = ((want, have), seen), True, 0
            return seen
        self.blind += 1
        if self.blind >= BLIND and not self.sighted:
            raise Trouble(UNSEEN)
        return None

    async def sides(self, items: tuple[str, str]) -> Market | None:
        """Both sides of the market, which the game shows while the key is held."""
        trader, found = self.trader, self.trader.near

        def its_own(seen: Market) -> bool:
            """Right after an item was chosen, the game can still show the market of the one before. No two are alike,
            unless nobody trades them."""
            new = self.last is None or items == self.last[0] or seen != self.last[1]
            return new or not any(seen.ratios)

        trader.hands.move(found.place.at(exchange.RATIO_SPOTS[0]))
        control.key_down("alt")
        try:
            return await trader.settled(
                lambda image: exchange.market(image, found), its_own
            )
        finally:
            control.key_up("alt")
            trader.park()

    async def count(self, item: str, hint: int | None) -> int:
        await self.trader.choose(HAVE, item)
        return await self.trader.most(hint)

    async def listing(
        self, categories: Sequence[str], kinds: Sequence[str]
    ) -> list[str]:
        """The items in some of the categories, or those of some kinds, as the game writes them."""
        trader, names = self.trader, []
        await trader.unfold(WANT)
        listed = await trader.whole()
        for category in categories:
            if category not in listed.categories or len(names) >= MOST_WATCHED:
                continue
            listed = await trader.tab(listed, category)
            async for page in trader.pages(listed):
                for entry in page.entries:
                    if kinds and not any(
                        wishes.belongs(entry.name, kind) for kind in kinds
                    ):
                        continue
                    # The next page can begin with rows of this one, and an item can be in two categories.
                    if not any(same(entry.name, name) for name in names):
                        names.append(wishes.known(entry.name))
        await trader.hands.click(trader.open_list.place.at(exchange.LIST_CLOSE))
        if not await trader.ready():
            await trader.open()
        self.note(f"要看的 {len(names)} 种：{names}")
        return names[:MOST_WATCHED]

    # ---- Orders

    async def prepare(self, deal: Deal) -> tuple[int, int]:
        trader = self.trader
        try:
            await self.choose(deal.want, deal.have)
        except Missing as missing:
            await trader.open()
            raise Refused("changed", str(missing)) from missing
        await trader.clear()
        found = await trader.fill(HAVE, deal.gives)
        if found.amounts[HAVE].state == SHORT:
            raise Refused("short", f"{deal.have} 没有 {deal.gives} 个")
        offered, gets = await trader.offered(deal.gives), deal.gets
        if offered is None:
            raise Refused("changed", "行情没看清")
        if deal.at_once:
            if offered < AS_GOOD * gets:
                raise Refused("changed", f"现在只能换 {offered} 个")
            gets = offered
        elif offered > gets or FAR_LESS * (offered + 1) < gets:
            raise Refused("changed", f"现在能换 {offered} 个，和看到的价钱对不上")
        await trader.fill(WANT, gets)
        problem = await trader.checked(Lot(deal.have, deal.gives, gets), deal.want)
        if problem:
            why = {TOO_FEW: "short", GREY: "dark"}.get(problem, "changed")
            raise Refused(why, problem)
        return gets, trader.near.gold or 0

    async def submit(self, deal: Deal) -> None:
        await self.trader.submit(deal.have)

    async def close(self, place: int, row: Order) -> bool:
        trader, rows = self.trader, await self.orders()
        if not _still(rows, place, row) or rows[place].state != "listed":
            return False
        await trader.hands.click(rows[place].close, "ctrl")
        trader.park()

        def closed(image: Image.Image) -> bool:
            found = trader.window(image)
            now = exchange.orders(image, found) if found else rows
            return len(now) < len(rows) or now[place].state != "listed"

        if await trader.until(closed):
            return True
        if at := await trader.until(exchange.agreement, seconds=0):
            self.note("游戏问要不要撤单，点了确认")
            await trader.hands.click(at)
            trader.park()
            if await trader.until(closed):
                return True
        await trader.open()
        return False

    async def take(self, place: int, row: Order) -> None:
        rows = await self.orders()
        orders = len(rows)
        while len(rows) == orders:
            if not _still(rows, place, row):
                raise Trouble("订单和刚才看到的不一样了，我先停下来。")
            if not await self.trader.take(rows, rows[place], closely=True):
                raise Full
            self.received = True
            rows = await self.orders()

    # ---- The inventory

    async def unpack(self) -> None:
        """Looks at what is in the inventory before anything comes in."""
        async with self.trader.unpacked() as bag:
            self.own = list(bag.bag) if bag else None
        filled = "看不到" if self.own is None else f"{len(self.own)} 格有东西"
        self.note(f"背包：{filled}")

    async def tidy(self) -> bool:
        moved = await self.stow("套利：背包满了，去仓库放一下……")
        await self.trader.open()
        return moved

    async def stow(self, caption: str, currency: bool = False) -> bool:
        """Walks to the stash and leaves there what has come in, on the page for `currency` if that is said and there
        is one. False if nothing of it moves."""
        if self.own is None:
            # Nobody knows what belongs to the player.
            return False
        hands = self.trader.hands
        self.trader.show(caption)
        if not await self.leave():
            return False
        moved = await self.reach_stash()
        if moved and currency:
            if await self.turn_to(re.compile(CURRENCY_TABS, re.IGNORECASE), []):
                await asyncio.sleep(LOADS)
        moved = moved and await self.put_away()
        await hands.press("space")
        await asyncio.sleep(control.SETTLE_SECONDS)
        return moved

    async def leave(self) -> bool:
        """Closes all windows. False if the exchange is still open."""
        trader = self.trader
        # The first click outside would drop what hangs on the pointer.
        if trader.near:
            await trader.free_pointer()
        else:
            await trader.let_go()
        for tries in range(TRIES):
            if tries:
                # A box for numbers can have kept the key for itself. It does not after the list was open.
                await trader.unfold(WANT)
                await trader.hands.click(trader.open_list.place.at(exchange.LIST_CLOSE))
                await trader.ready()
            await trader.hands.press("space")
            await asyncio.sleep(control.SETTLE_SECONDS)
            image = await trader.hands.look()
            if not await asyncio.to_thread(trader.window, image):
                return True
        self.note("交易所关不掉")
        return False

    async def reach_stash(self) -> bool:
        """Opens the stash, also if the character has to look for it. False if it is not found."""
        if await self.open_stash():
            return True
        if self.trader.walk_to is None:
            return False
        try:
            await self.trader.walk_to(landmarks.STASH)
        except Trouble as trouble:
            self.note(f"没走到仓库：{trouble}")
            return False
        return True

    async def open_stash(self) -> bool:
        """Walks to the stash and opens it, if it can be seen."""

        def named(image: Image.Image) -> Point | None:
            return exchange.outside(image).stash

        async for at in self.places(landmarks.STASH, named):
            await self.trader.hands.click(at)
            if await self.trader.until(exchange.stash_open, trade.WALK):
                return True
        self.note("没打开仓库")
        return False

    async def show_tabs(self, kind: str) -> list[str]:
        """Opens the tabs of the stash that are named after a kind of items, one after the other, and then the exchange
        again. Gives their names."""
        trader, seen = self.trader, list[Thing]()
        names = re.compile(TAB_NAMES.get(kind, CURRENCY_TABS), re.IGNORECASE)
        trader.show(f"先翻一下仓库的{kind or '通货'}页……")
        if await self.leave() and await self.reach_stash():
            while len(seen) < MOST_TABS and await self.turn_to(names, seen):
                await asyncio.sleep(LOADS)
        self.note(f"仓库里翻过的页：{[tab.text for tab in seen]}")
        await trader.open()
        return [tab.text for tab in seen]

    async def turn_to(self, names: re.Pattern[str], seen: list[Thing]) -> bool:
        """Opens the next tab of the open stash that has such a name, and adds it to those that were `seen`. False if
        there is none left."""
        hands = self.trader.hands
        image = await hands.look()
        found = [
            (tab, name[0])
            for tab in await asyncio.to_thread(tabs_of, image)
            if (name := names.search(tab.text))
            and not any(math.dist(tab.at, one.at) < SAME_CELL for one in seen)
        ]
        if not found:
            return False
        tab, name = found[0]
        seen.append(tab)
        await hands.click(tab.within(name))
        # The game explains the tab below the pointer, and that covers others.
        hands.move(trade.ASIDE)
        return True

    async def places(
        self, name: str, named: Callable[[Image.Image], Point | None]
    ) -> AsyncIterator[Point]:
        """Where something in the hideout or in a town is, found in one way after the other: by the name that stands
        over it, by that name while the key for all names is held, and by what the player has taught.
        """
        trader = self.trader
        if trader.walk_to and trader.in_the_wild():
            return
        for look in (partial(trader.until, seconds=trade.NAMES_SHOWN), trader.labelled):
            if at := await look(named):
                self.note(f"{landmarks.KNOWN[name][0]}的名字：{at}")
                yield at
        for match in await asyncio.to_thread(landmarks.match_all, trader.hands.jpeg):
            if match.landmark.name == name:
                yield match.at

    async def put_away(self) -> bool:
        """Moves what has come in from the inventory into the open stash. False if nothing moves."""
        before = await self.cells()
        for number, cell in enumerate(before):
            await self.trader.hands.click(cell, "ctrl")
            if not number and len(await self.cells()) == len(before):
                # The open page of the stash does not take it.
                break
        after = await self.cells()
        self.received, self.remaining = bool(after), len(after)
        self.note(f"背包里收来的：放之前 {len(before)} 格，放之后 {len(after)} 格")
        return len(after) < len(before)

    async def cells(self) -> list[Point]:
        """The cells of the inventory with something that has come in."""
        bag = await self.trader.bag()
        return [
            cell
            for cell in (bag.bag if bag else ())
            if not any(math.dist(cell, own) < SAME_CELL for own in self.own)
        ]


def tabs_of(image: Image.Image) -> list[Thing]:
    """The tabs of the open stash that can be seen, beside it or on top of it."""
    words = scene.words_of(image)
    column = scene.column_of(image, words)
    things = scene.arrange(words, image.size, column=column).things
    if column:
        return [thing for thing in things if thing.part == scene.TABS]
    return [t for t in things if t.part == scene.LEFT and t.at[1] < TABS_ABOVE]


def _still(rows: Sequence[Order], place: int, row: Order) -> bool:
    """Whether an order is still in its place. They move up when one before them is taken away."""
    return place < len(rows) and (rows[place].want, rows[place].have) == (
        row.want,
        row.have,
    )
