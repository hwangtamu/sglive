"""Buys items at the Currency Exchange and sells them again for more, with money that the player has set aside for it.

The broker decides what to do and keeps the account. A floor does it: the window of the game, or a market in a test. So
the same decisions can be tried out for many hours of trade in a second.

It never uses more than it was given and what it has earned with that, does not sell for less than it has paid unless
the player wants that, and never touches an order that is not its own.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import NamedTuple, Protocol

from companion import market
from companion.exchange import Market, Order
from companion.market import DIVINE, MONEY, Book, Rate, Terms, Way
from companion.wishes import CHAOS, spoken

HOUR = 3600.0
MINUTE = 60.0
# Two prices that are closer together are the same.
NEARLY = 1e-3
# So many items are looked at before something is bought, and so often in a single round.
BATCH, ROUNDS = 6, 4
# How long to wait for others if there is nothing to do. After so many orders that could not be placed it ends.
REST, DARK = 20.0, 3
# Nothing tells two orders with the same numbers apart, so one of the numbers is changed, but not by more than this.
OTHER_NUMBERS = 0.03
# An order that has bought so much of what it wants is not worth waiting for the rest.
ENOUGH = 0.8
# So many sales are kept.
MOST_SALES = 1000

FULL = "背包满了，换到的东西收不进来。把背包里的通货放回仓库，再说“继续套利”。"
NO_RATE = "神圣石的价钱看不清，我先停下来。"
STUCK = "单撤不掉，请点一下订单右边的叉自己撤。"


@dataclass(frozen=True)
class Rules:
    """How careful the broker is. Parts are shares of all it has, and profits are shares of what was paid."""

    # A purchase has to promise so much, or so much if it can be sold on at once.
    profit: float = 0.08
    sure_profit: float = 0.025
    # So much goes into an item that was never traded before, and at most so much into one that sells well. With little
    # money it is at least so much, in Chaos Orbs, but not more than half of it.
    trial: float = 0.1
    share: float = 0.25
    least: float = 30.0
    # Nothing more is bought while so much of it lies in things that are not sold yet.
    goods: float = 0.6
    # So many orders at once, and so many of them to buy. The player keeps some of the ten places.
    orders: int = 8
    purchases: int = 5
    # How long an order can wait for somebody. One that was outbid is looked after when this time has passed, and each
    # time after twice as long, because a new order costs gold again.
    patience: float = 40 * MINUTE
    beaten: float = 2 * MINUTE
    # How often the prices of an open order are compared, and how old known prices can be.
    checks: float = 10 * MINUTE
    fresh: float = 15 * MINUTE
    # An item that nobody has sold is left alone for so long, and one that brings nothing is looked at again after that.
    pause: float = 90 * MINUTE
    # An order is replaced to get so much more for the same.
    moves: float = 0.04
    # What is sold at once has to bring so much of what an order could bring that waits.
    quick: float = 0.96
    # A price that rises by so much in a short time was probably made by somebody who wants to sell.
    jump: float = 1.25
    # The first guess of how long an order waits, in hours, and how long one takes that is filled at once.
    waits: float = 0.5
    at_once: float = 0.03


@dataclass
class Deal:
    """An order of the broker."""

    item: str
    money: str
    buys: bool
    pieces: int
    amount: int
    # What it was worth in Chaos Orbs when it was placed: the money, or what the pieces have cost.
    cost: float
    # When it was placed, and when the first one was that it goes on with.
    at: float
    began: float
    at_once: bool = False
    # How often it was placed again because others were better, and how often its price was lowered because nobody
    # wanted the pieces.
    moved: int = 0
    hurry: int = 0
    # Whether it was seen among the orders in the window, and when its price was compared with the others.
    seen: bool = False
    checked: float = 0.0
    # As soon as it is finished: what it has brought, and what is left of what was given.
    got: int | None = None
    rest: int | None = None

    @property
    def want(self) -> str:
        return self.item if self.buys else self.money

    @property
    def have(self) -> str:
        return self.money if self.buys else self.item

    @property
    def gets(self) -> int:
        return self.pieces if self.buys else self.amount

    @property
    def gives(self) -> int:
        return self.amount if self.buys else self.pieces

    @property
    def ratio(self) -> float:
        return self.gets / self.gives

    @property
    def terms(self) -> Terms:
        return Terms(self.pieces, self.amount)

    def __str__(self) -> str:
        does, wants = ("买", "出") if self.buys else ("卖", "要")
        return f"{does} {self.pieces} 个 {self.item}，{wants} {self.amount} 个 {self.money}"


@dataclass
class Stock:
    """Pieces that were bought and are not listed for sale."""

    pieces: int = 0
    # What all of them have cost, in Chaos Orbs, and since when they are there.
    cost: float = 0.0
    since: float = 0.0
    # The same two as of an order, and until when it is no use to try.
    moved: int = 0
    hurry: int = 0
    rest: float = 0.0


@dataclass
class Known:
    """What was learned about an item."""

    # How often it was bought and sold, and what that has brought.
    rounds: int = 0
    earned: float = 0.0
    # How many hours the orders to buy and to sell have waited, and how many there were.
    buying: float = 0.0
    buys: int = 0
    selling: float = 0.0
    sales: int = 0
    # What buyers usually give for it in Chaos Orbs, and when that was seen.
    usual: float = 0.0
    seen: float = 0.0
    # Until when it is left alone.
    rest: float = 0.0


class Sale(NamedTuple):
    at: float
    item: str
    pieces: int
    # What was paid for them, and what they have brought, in Chaos Orbs.
    cost: float
    brought: float


@dataclass
class Account:
    """What the broker may use, and what has become of it. It is kept in a file."""

    # What the player has given, and what is there of it in money.
    budget: dict[str, int] = field(default_factory=dict)
    cash: dict[str, int] = field(default_factory=dict)
    # What was in the account and is gone, because the player has used it for something else. In Chaos Orbs.
    used: float = 0.0
    deals: list[Deal] = field(default_factory=list)
    stock: dict[str, Stock] = field(default_factory=dict)
    known: dict[str, Known] = field(default_factory=dict)
    sales: list[Sale] = field(default_factory=list)
    gold: int = 0
    # The items to look at, for which kinds they are, and when they were listed.
    watch: list[str] = field(default_factory=list)
    kinds: list[str] = field(default_factory=list)
    watched: float = 0.0
    # The last price of a Divine Orb.
    rate: Rate | None = None

    def save(self, path: Path) -> None:
        """Writes all of it, or nothing."""
        path.parent.mkdir(parents=True, exist_ok=True)
        draft = path.with_suffix(".new")
        draft.write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=1), "utf-8"
        )
        os.replace(draft, path)

    @classmethod
    def load(cls, path: Path) -> Account:
        """What was saved, or an empty account if there is none."""
        try:
            kept = json.loads(path.read_text("utf-8"))
        except FileNotFoundError:
            return cls()
        kept["deals"] = [Deal(**deal) for deal in kept["deals"]]
        for name, kind in (("stock", Stock), ("known", Known)):
            kept[name] = {item: kind(**about) for item, about in kept[name].items()}
        kept["sales"] = [Sale(*sale) for sale in kept["sales"]]
        kept["rate"] = Rate(*kept["rate"]) if kept["rate"] else None
        return cls(**kept)

    def value(self, money: str) -> float:
        """What a piece of money brings in Chaos Orbs."""
        return 1.0 if money == CHAOS else self.rate.brings if self.rate else 0.0

    def total(self, moneys: Mapping[str, int]) -> float:
        return sum(number * self.value(money) for money, number in moneys.items())

    @property
    def goods(self) -> float:
        """What everything has cost that is not sold yet."""
        listed = sum(deal.cost for deal in self.deals if not deal.buys)
        return listed + sum(stock.cost for stock in self.stock.values())

    @property
    def worth(self) -> float:
        """All that belongs to the account in Chaos Orbs. What is not sold yet counts as much as it has cost."""
        ordered = sum(deal.cost for deal in self.deals if deal.buys)
        return self.total(self.cash) + self.goods + ordered

    @property
    def earned(self) -> float:
        """What the sales have brought in all, in Chaos Orbs."""
        return self.worth + self.used - self.total(self.budget)

    @property
    def idle(self) -> bool:
        """Whether nothing was bought or ordered that is still open."""
        return not (self.deals or self.stock)

    def allow(self, budget: Mapping[str, int]) -> None:
        """Sets how much the broker may use. What it has earned stays in the account, as long as something is open."""
        if self.idle:
            self.cash, self.used, self.sales, self.gold = {}, 0.0, [], 0
            self.budget = {}
        for money in {*self.budget, *budget}:
            change = budget.get(money, 0) - self.budget.get(money, 0)
            self.cash[money] = self.cash.get(money, 0) + change
        self.budget = dict(budget)

    def add(self, item: str, pieces: int, cost: float, since: float) -> Stock:
        """Puts pieces of an item to the others that are there."""
        stock = self.stock.setdefault(item, Stock(since=since))
        stock.pieces, stock.cost = stock.pieces + pieces, stock.cost + cost
        return stock

    def pay(self, deal: Deal, sign: int) -> None:
        """Takes what an order gives out of the account, or puts it back."""
        if deal.item == DIVINE or deal.buys:
            self.cash[deal.have] = self.cash.get(deal.have, 0) + sign * deal.gives
            return
        stock = self.add(deal.item, sign * deal.pieces, sign * deal.cost, deal.began)
        stock.moved, stock.hurry = deal.moved, deal.hurry
        if stock.pieces <= 0:
            del self.stock[deal.item]

    def open(self, item: str, buys: bool) -> list[Deal]:
        return [one for one in self.deals if (one.item, one.buys) == (item, buys)]


class Refused(Exception):
    """An order that was not placed, and why: "short" if there are fewer pieces than that, "dark" if the button does
    nothing, which mostly means that there is no gold left, or "changed" if the price is no longer the same.
    """

    def __init__(self, why: str, said: str = "") -> None:
        super().__init__(said or why)
        self.why = why


class Full(Exception):
    """There is no more room in the inventory."""


class Halt(Exception):
    """Why the broker cannot go on, in words for the player."""


class Floor(Protocol):
    """What can be done at the exchange. All of it takes a few seconds."""

    def now(self) -> float: ...

    async def pause(self, seconds: float) -> None: ...

    async def orders(self) -> Sequence[Order]:
        """All orders in the window, looked at closely."""

    async def market(self, want: str, have: str) -> Market | None:
        """Both sides of the market. None if that cannot be read, or the items cannot be chosen."""

    async def prepare(self, deal: Deal) -> tuple[int, int]:
        """Fills in an order. Gives how many pieces it asks for, which the game says if it is to be filled at once, and
        what it costs in gold. Raises Refused if it cannot be placed like that."""

    async def submit(self, deal: Deal) -> None:
        """Places the order that is filled in."""

    async def close(self, place: int, row: Order) -> bool:
        """Closes the order in one of the places. False if nothing happens."""

    async def take(self, place: int, row: Order) -> None:
        """Takes what a finished order has brought, and what is left of it. Raises Full if there is no room."""

    async def tidy(self) -> bool:
        """Makes room in the inventory. False if that is not possible."""

    async def count(self, item: str, hint: int | None) -> int:
        """How many pieces of an item the player has."""


class Idea(NamedTuple):
    """Something to buy, and how it could be sold."""

    item: str
    way: Way
    out: Way
    # The profit for each Chaos Orb, and the Chaos Orbs in an hour.
    profit: float
    score: float

    def __str__(self) -> str:
        parts = []
        for words, way in (("买", self.way), ("卖", self.out)):
            when = "立刻成交" if way.at_once else "挂着等"
            pieces, amount = way.terms
            parts.append(f"{words} {pieces} 个对 {amount} 个 {way.money}，{when}")
        return f"{self.item}：{'；'.join(parts)}；利润 {self.profit:.0%}"


# What becomes of an order that was looked after: it stays, it is placed again at another price, or it is only closed.
STAYS, AGAIN, ENDS = "stays", "again", "ends"


class Broker:
    """Trades with the money of an account. Whatever stops it, the account says what is where."""

    def __init__(
        self,
        floor: Floor,
        account: Account,
        show: Callable[[str], None],
        note: Callable[[str], None],
        save: Callable[[], None] = lambda: None,
        rules: Rules = Rules(),
    ) -> None:
        self.floor, self.account, self.rules = floor, account, rules
        self.show, self.note, self.save = show, note, save
        # What was read of the market, by item and money.
        self.books: dict[str, dict[str, Book]] = {}
        # The orders in the window, which of them belongs to which deal, and the numbers of those that belong to none.
        self.rows: list[Order] = []
        self.seats: dict[int, int] = {}
        self.others: set[tuple] | None = None
        # Until when the price of a Divine Orb is known, and when an item is looked at again.
        self.rated = 0.0
        self.again: dict[str, float] = {}
        # Whether orders can be closed, and how often one could not be placed although it should.
        self.closes, self.dark = True, 0
        # Whether all items were looked at once.
        self.toured = False

    @property
    def now(self) -> float:
        return self.floor.now()

    # ---- A round

    async def run(self, until: float, once: bool = False) -> None:
        """Trades until this time, or for one round only. It also ends if no order can be placed any more."""
        while True:
            busy = await self.round(ROUNDS if once else 1)
            if self.dark >= DARK:
                raise Halt("下单按钮一直是灰的，多半是金币用完了，我先停下来。")
            if once or self.now >= until:
                return
            if not busy:
                self.show(self.waiting())
                await self.floor.pause(min(REST, max(0.0, until - self.now)))

    async def round(self, looks: int = 1) -> bool:
        """Does all that can be done now, and looks at more items so many times. Gives whether there was anything."""
        before = self.standing
        await self.settle()
        await self.rates()
        await self.sell()
        await self.review()
        looked = 0
        for _ in range(looks):
            number = await self.scan()
            await self.buy()
            looked += number
            if not number:
                break
        if looks > 1 and self.standing != before:
            # Some orders are filled at once.
            await self.settle()
            await self.sell()
        return bool(looked) or self.standing != before

    @property
    def standing(self) -> tuple:
        """What changes with every order."""
        return len(self.account.sales), [deal.at for deal in self.account.deals]

    def waiting(self) -> str:
        """What is shown while there is nothing to do."""
        earned = self.account.earned
        sign = "赚了" if earned >= 0 else "亏了"
        return f"套利：{sign} {abs(earned):.0f} 混沌石，挂着 {len(self.account.deals)} 单，等成交……"

    # ---- Orders that are there

    async def settle(self) -> None:
        """Compares the account with the orders in the window, and takes what the finished ones have brought."""
        while True:
            self.rows = list(await self.floor.orders())
            self.seats = matched(self.account.deals, self.rows, self.others)
            finished = []
            for deal in list(self.account.deals):
                place = self.seats.get(id(deal))
                if place is None:
                    self.gone(deal)
                    continue
                deal.seen, row = True, self.rows[place]
                if row.state != "listed":
                    finished.append((place, row, deal))
            self.others = {
                (row.want, row.have)
                for place, row in enumerate(self.rows)
                if place not in self.seats.values()
            }
            self.save()
            if not finished:
                return
            place, row, deal = max(finished, key=lambda one: one[0])
            if deal.got is None:
                # It is written down first, because some of it can be taken before something goes wrong.
                deal.got, deal.rest = result(deal, row)
                self.save()
            self.show(f"套利：收货 {spoken(deal.want)}")
            await self.take(place, row)

    async def take(self, place: int, row: Order) -> None:
        for _ in range(2):
            try:
                return await self.floor.take(place, row)
            except Full:
                self.note("背包满了")
                if not await self.floor.tidy():
                    break
        raise Halt(FULL)

    def gone(self, deal: Deal) -> None:
        """An order is not in the window any more."""
        self.account.deals.remove(deal)
        if deal.got is None and not deal.seen:
            self.note(f"没有这一单，给的东西还在：{deal}")
            deal.got, deal.rest = 0, deal.gives
        elif deal.got is None:
            self.note(f"这一单不见了，当作成交后被收走了：{deal}")
            deal.got, deal.rest = deal.gets, 0
        self.booked(deal, deal.got, deal.rest or 0)

    def booked(self, deal: Deal, got: int, rest: int) -> None:
        """Enters what an order has brought and what is left of it."""
        account, now = self.account, self.now
        used = 1 - rest / deal.gives
        if deal.item == DIVINE or deal.buys:
            account.cash[deal.have] = account.cash.get(deal.have, 0) + rest
        if deal.item == DIVINE or not deal.buys:
            account.cash[deal.want] = account.cash.get(deal.want, 0) + got
        self.note(f"结清：{deal}；得到 {got} 个，退回 {rest} 个")
        if deal.item == DIVINE:
            # Money was only changed.
            return
        known = account.known.setdefault(deal.item, Known())
        hours = (now - deal.began) / HOUR
        if deal.buys:
            if got:
                # If only a fraction of a piece of money was used, nothing of it is missing.
                cost = deal.cost * (used or min(1, got / deal.gets))
                account.add(deal.item, got, cost, now)
                if not rest and not deal.at_once:
                    known.buying, known.buys = known.buying + hours, known.buys + 1
            return
        cost = deal.cost * used
        if rest:
            stock = account.add(deal.item, rest, deal.cost - cost, deal.began)
            stock.moved, stock.hurry = deal.moved, deal.hurry
        if got:
            brought = got * account.value(deal.money)
            sale = Sale(now, deal.item, deal.pieces - rest, cost, brought)
            account.sales = [*account.sales, sale][-MOST_SALES:]
            known.earned += brought - cost
            if not rest:
                known.rounds += 1
                if not deal.at_once:
                    known.selling, known.sales = known.selling + hours, known.sales + 1

    async def review(self) -> None:
        """Looks after orders that were outbid, and after those that nobody has wanted for a long time."""
        for deal in list(self.account.deals):
            place = self.seats.get(id(deal))
            if place is None or deal not in self.account.deals or not self.closes:
                continue
            row, rules = self.rows[place], self.rules
            beaten = bool(row.best) and row.best < deal.ratio * (1 - NEARLY)
            since = self.now - max(deal.checked, deal.at)
            wait = min(rules.beaten * 2**deal.moved, rules.patience)
            if since < (min(wait, rules.checks) if beaten else rules.checks):
                continue
            deal.checked = self.now
            what = await self.judged(deal, row, self.now - deal.at >= wait)
            if what != STAYS:
                await self.withdraw(deal, what == AGAIN)

    async def judged(self, deal: Deal, row: Order, ripe: bool) -> str:
        """What is to become of an order. Only a ripe one is placed again because others are better."""
        account, rules = self.account, self.rules
        if deal.item == DIVINE:
            return ENDS
        late = self.now - deal.at > rules.patience
        if deal.buys and (row.bought or 0) >= ENOUGH * deal.pieces:
            return ENDS
        if deal.buys and late and not row.bought:
            # Nobody sells it.
            account.known.setdefault(deal.item, Known()).rest = self.now + rules.pause
            return ENDS
        page = (await self.look(deal.item, [deal.money], deal.buys)).get(deal.money)
        if page is None:
            return STAYS
        pieces, price = remaining(deal, row), deal.terms.price
        first = market.rival(page.bids if deal.buys else page.asks, pieces)
        blocked = bool(first) and (first.price > price) == deal.buys
        if deal.buys:
            if self.jumped(deal.item):
                # Whoever follows such a price is left with the pieces.
                return STAYS
            idea = self.idea(deal.item, rules.profit, again=deal)
            if idea and (blocked and ripe or late):
                return AGAIN
            if idea and idea.way.money == deal.money and not idea.way.at_once:
                # The others give much less now.
                cheaper = idea.way.terms.price < price * (1 - rules.moves)
                return AGAIN if cheaper else STAYS
            return STAYS if self.idea(deal.item, rules.profit / 2, again=deal) else ENDS
        cost = deal.cost * pieces / deal.pieces
        stock = Stock(pieces, cost, deal.began, deal.moved, deal.hurry)
        if late and not blocked:
            stock.hurry += 1
        way = self.way_out(deal.item, stock)
        if way is None:
            return STAYS
        change = way.each / (price * account.value(deal.money)) - 1
        deal.hurry = stock.hurry
        if blocked and ripe or late:
            return AGAIN if change < -NEARLY else STAYS
        return AGAIN if change > rules.moves else STAYS

    async def withdraw(self, deal: Deal, again: bool) -> None:
        """Takes an order back, and goes on with what it has not brought yet if it is to be placed again."""
        self.note(f"撤单：{deal}")
        if not await self.closed(deal) or deal.item == DIVINE:
            return
        if not deal.buys:
            if stock := self.account.stock.get(deal.item):
                stock.moved = deal.moved + 1
            await self.offer(deal.item)
        elif again:
            await self.purchase(deal.item, deal)
        else:
            await self.offer(deal.item)

    async def closed(self, deal: Deal) -> bool:
        """Closes an order and takes what is in it. False if that does not work."""
        for _ in range(2):
            place = self.seats[id(deal)]
            await self.floor.close(place, self.rows[place])
            # It can also have been filled just now.
            await self.settle()
            if deal not in self.account.deals:
                return True
        self.closes = False
        self.note("撤单没有反应，以后不撤了")
        return False

    # ---- Prices

    async def look(
        self, item: str, moneys: Sequence[str], buying: bool
    ) -> dict[str, Book]:
        """Reads the market of an item. The companion's own orders are left out."""
        for money in moneys:
            view = (item, money) if buying else (money, item)
            seen = await self.floor.market(*view)
            if seen is None:
                self.books.get(item, {}).pop(money, None)
                continue
            page = market.book(seen, buying, self.now)
            for deal in self.account.deals:
                if (deal.item, deal.money) != (item, money):
                    continue
                place = self.seats.get(id(deal))
                row = self.rows[place] if place is not None else None
                side = "bids" if deal.buys else "asks"
                others = market.without(
                    getattr(page, side), deal.terms, remaining(deal, row)
                )
                page = page._replace(**{side: others})
            self.books.setdefault(item, {})[money] = page
            self.note(f"行情 {item}（{money}）：{page}")
        pages = self.books.get(item, {})
        if CHAOS in moneys and CHAOS in pages:
            self.remember(item, pages[CHAOS])
        return pages

    def remember(self, item: str, page: Book) -> None:
        """Keeps in mind what an item usually costs."""
        if not page.sound:
            return
        known, price = self.account.known.setdefault(item, Known()), page.bids[0].price
        if self.now - known.seen > 12 * HOUR or not known.usual:
            known.usual = price
        else:
            known.usual += 0.2 * (price - known.usual)
        known.seen = self.now

    async def rates(self) -> None:
        """What a Divine Orb is worth now."""
        if self.rated > self.now:
            return
        seen = await self.floor.market(CHAOS, DIVINE)
        page = market.book(seen, False, self.now) if seen else Book()
        self.rated = self.now + (self.rules.fresh if page.sound else self.rules.beaten)
        if page.sound:
            brings, costs = market.rival(page.bids, 3), market.rival(page.asks, 3)
            self.account.rate = Rate(brings.price, costs.price)
            self.note(f"神圣石：{self.account.rate}")
        elif not self.account.rate and CHAOS not in self.account.budget:
            # Nobody knows what there is to trade with.
            raise Halt(NO_RATE)

    def fresh(self, item: str) -> dict[str, Book]:
        """The prices of an item that are not too old."""
        return {
            money: page
            for money, page in self.books.get(item, {}).items()
            if self.now - page.at < self.rules.fresh
        }

    def moneys(self, item: str, worth: float) -> list[str]:
        """What so much of an item can be traded in. For less than a Divine Orb nobody gives any of them."""
        rate = self.account.rate
        return [CHAOS, DIVINE] if rate and worth >= rate.brings else [CHAOS]

    async def scan(self) -> int:
        """Looks at a few more items. Gives how many."""
        if self.room(True) < 1 or self.free < self.rules.least / 2:
            return 0
        known = self.account.known
        items = [
            item
            for item in self.account.watch
            if item not in MONEY and not (item in known and known[item].rest > self.now)
        ]
        due = [item for item in items if self.again.get(item, 0) <= self.now]
        self.toured = all(item in self.again for item in items)
        batch = sorted(due, key=self.promise, reverse=True)[:BATCH]
        for item in batch:
            self.show(f"套利：看行情 {spoken(item)}")
            self.again[item] = self.now + self.rules.fresh
            if CHAOS not in await self.look(item, [CHAOS], True):
                known.setdefault(item, Known()).rest = self.now + self.rules.pause
        for item in batch:
            lot = self.lot(item)
            if DIVINE in self.moneys(item, lot) and CHAOS in self.books.get(item, {}):
                self.show(f"套利：看行情 {spoken(item)}")
                await self.look(item, [DIVINE], True)
            if not self.idea(item, self.rules.profit / 2):
                self.again[item] = self.now + self.rules.pause
        return len(batch)

    def promise(self, item: str) -> tuple:
        """What to look at first: what has brought something, then what was never looked at."""
        known = self.account.known.get(item, Known())
        return known.earned > 0, item not in self.again, known.earned, -known.seen

    # ---- What to buy

    def room(self, buys: bool) -> int:
        """How many more orders can be placed."""
        account, rules = self.account, self.rules
        room = min(rules.orders - len(account.deals), 10 - len(self.rows))
        if not buys:
            return room
        if account.goods > rules.goods * account.worth:
            # The prices could be falling.
            return 0
        purchases = sum(deal.buys for deal in account.deals)
        # What was bought needs a place too, as soon as it is there.
        return min(rules.purchases - purchases, room - len(account.stock) - 1)

    @property
    def free(self) -> float:
        """How much money can be used, in Chaos Orbs."""
        cash = self.account.cash.items()
        return self.account.total({money: max(0, number) for money, number in cash})

    def lot(self, item: str) -> float:
        """How much can be spent on an item now, in Chaos Orbs."""
        account, rules = self.account, self.rules
        rounds, whole = account.known.get(item, Known()).rounds, account.worth
        share = min(rules.share, rules.trial * 2 ** min(rounds, 9))
        most = max(share * whole, min(rules.least, whole / 2))
        tied = sum(deal.cost for deal in account.deals if deal.item == item)
        tied += account.stock[item].cost if item in account.stock else 0
        if tied and not rounds:
            # Nobody knows yet whether it can be sold.
            return 0.0
        return max(0.0, min(most - tied, self.free))

    def idea(
        self, item: str, needed: float | None = None, again: Deal | None = None
    ) -> Idea | None:
        """The best way to buy an item and to sell it again. None if it does not pay.

        `again` is an order that is there and would be replaced.
        """
        pages, known = self.fresh(item), self.account.known.get(item, Known())
        if not pages or self.jumped(item):
            return None
        rules, rate = self.rules, self.account.rate
        needed = needed or rules.profit * (1 if self.toured else 1.5)
        worth, best = again.cost if again else self.lot(item), None
        for way in market.ways_in(item, pages, rate, worth):
            for out in market.ways_out(way.terms.pieces, pages, rate):
                profit = out.each / way.each - 1
                sure = way.at_once and out.at_once
                if profit < (rules.sure_profit if sure else needed):
                    continue
                hours = self.hours(known, way, True) + self.hours(known, out, False)
                score = profit * way.worth / hours
                if best is None or score > best.score:
                    best = Idea(item, way, out, profit, score)
        return best

    def jumped(self, item: str) -> bool:
        """Whether the buyers suddenly give much more than usual."""
        known, page = self.account.known.get(item), self.fresh(item).get(CHAOS)
        if not (known and known.usual and page and page.bids):
            return False
        return page.bids[0].price > self.rules.jump * known.usual

    def hours(self, known: Known, way: Way, buys: bool) -> float:
        """How long an order will probably wait."""
        if way.at_once:
            return self.rules.at_once
        waited = (known.buying, known.buys) if buys else (known.selling, known.sales)
        total, times = waited
        return self.rules.at_once + (self.rules.waits + total) / (1 + times)

    async def buy(self) -> None:
        """Buys what promises the most, as long as there are money and places."""
        tried: set[str] = set()
        while self.room(True) > 0 and self.free > 0:
            ideas = [
                idea
                for item in self.books
                if item not in tried
                and self.account.known.get(item, Known()).rest <= self.now
                and not self.account.open(item, True)
                and (idea := self.idea(item))
            ]
            if not ideas:
                return
            best = max(ideas, key=lambda idea: idea.score)
            tried.add(best.item)
            await self.purchase(best.item)

    async def purchase(self, item: str, before: Deal | None = None) -> None:
        """Places an order for an item, if that still pays. `before` is the one that it takes the place of."""
        if self.room(True) <= 0 or not (idea := self.idea(item)):
            return
        if self.now - self.books[item][idea.way.money].at > MINUTE:
            await self.look(item, [idea.way.money], True)
            if not (idea := self.idea(item)):
                return
        way = idea.way
        if self.account.cash.get(way.money, 0) < way.terms.amount:
            await self.change(way.money, way.terms.amount)
            if self.account.cash.get(way.money, 0) < way.terms.amount:
                return
        pieces, amount = way.terms
        self.show(
            f"套利：买 {pieces} 个 {spoken(item)}，出 {amount} 个{spoken(way.money)}"
        )
        self.note(f"想法：{idea}")
        began, moved = (before.began, before.moved + 1) if before else (self.now, 0)
        if await self.order(item, way, True, way.worth, began, moved) and way.at_once:
            await self.settle()
            await self.offer(item)

    async def change(self, money: str, needed: int) -> None:
        """Changes the other kind of money into this one, so that there is enough of it."""
        account, rate = self.account, self.account.rate
        missing = needed - account.cash.get(money, 0)
        if not rate or self.room(False) < 1:
            return
        if money == CHAOS:
            pieces = min(int(missing / rate.brings) + 1, account.cash.get(DIVINE, 0))
            amount = int(pieces * rate.brings)
        else:
            pieces, amount = missing, int(missing * rate.costs) + 1
            if amount > account.cash.get(CHAOS, 0):
                return
        if pieces < 1:
            return
        way = Way(CHAOS, Terms(pieces, amount), float(amount), True)
        self.show(f"套利：换零钱 {pieces} 个{spoken(DIVINE)}")
        if await self.order(DIVINE, way, money == DIVINE, way.worth, self.now):
            await self.settle()

    async def order(
        self,
        item: str,
        way: Way,
        buys: bool,
        cost: float,
        began: float,
        moved: int = 0,
        hurry: int = 0,
    ) -> bool:
        """Places an order and enters it into the account. False if that was not possible."""
        account, now = self.account, self.now
        if (terms := self.apart(way.terms, buys)) is None:
            self.note(f"已经有一样的单了：{item} {way}")
            return False
        deal = Deal(
            *(item, way.money, buys, *terms, cost, now, began, way.at_once),
            *(moved, hurry),
        )
        try:
            gets, gold = await self.floor.prepare(deal)
        except Refused as refused:
            self.note(f"没下单：{deal}：{refused}")
            await self.refused(deal, refused.why)
            return False
        self.dark = 0
        if buys:
            deal.pieces = gets
        else:
            deal.amount = gets
        # It is written down before it is placed, so that it is never forgotten. If it is not placed after all, it will
        # not be among the orders in the window.
        account.pay(deal, -1)
        account.deals.append(deal)
        account.gold += gold
        self.save()
        await self.floor.submit(deal)
        return True

    def apart(self, terms: Terms, buys: bool) -> Terms | None:
        """The numbers of an order, changed a little if there is one with the same. None if that makes it too bad."""
        there = {(row.want, row.have) for row in self.rows}
        while (tuple(terms) if buys else (terms.amount, terms.pieces)) in there:
            pieces, amount = terms
            if OTHER_NUMBERS * max(pieces, amount) < 1:
                return None
            if pieces >= amount:
                # Fewer pieces for the same money. If they are sold, one of them is left.
                terms = Terms(pieces - 1, amount)
            else:
                terms = Terms(pieces, amount + 1 if buys else amount - 1)
        return terms

    async def refused(self, deal: Deal, why: str) -> None:
        """An order could not be placed."""
        account = self.account
        if why == "dark":
            self.dark += 1
        elif why == "short":
            # The player has used some of it.
            there = await self.floor.count(deal.have, deal.gives)
            if deal.item == DIVINE or deal.buys:
                missing = max(0, account.cash.get(deal.have, 0) - there)
                account.cash[deal.have] = account.cash.get(deal.have, 0) - missing
                account.used += missing * account.value(deal.have)
            else:
                stock = account.stock[deal.item]
                missing = max(0, stock.pieces - there)
                cost = stock.cost * missing / stock.pieces
                account.used += cost
                stock.pieces, stock.cost = stock.pieces - missing, stock.cost - cost
                if not stock.pieces:
                    del account.stock[deal.item]
            self.note(f"{deal.have} 只有 {there} 个")
            self.save()
        elif not deal.buys and deal.item in account.stock:
            account.stock[deal.item].rest = self.now + self.rules.beaten
        elif deal.item != DIVINE:
            known = account.known.setdefault(deal.item, Known())
            known.rest = self.now + self.rules.checks

    # ---- What to sell

    async def sell(self) -> None:
        """Offers what was bought, the most expensive first."""
        stock = self.account.stock
        for item in sorted(stock, key=lambda item: stock[item].cost, reverse=True):
            if item in stock and not self.gathers(item):
                await self.offer(item)

    def gathers(self, item: str) -> bool:
        """Whether more of an item is about to come, so that it is not worth an order yet."""
        stock, deals = self.account.stock[item], self.account.open(item, True)
        if not deals or self.now - stock.since > self.rules.patience / 2:
            return False
        return stock.cost < deals[0].cost / 2

    async def offer(self, item: str) -> None:
        """Offers all pieces of an item where they bring the most."""
        stock = self.account.stock.get(item)
        if not stock or stock.rest > self.now or self.room(False) < 1:
            return
        self.show(f"套利：卖 {stock.pieces} 个 {spoken(item)}")
        moneys = self.moneys(item, stock.cost * (1 + self.rules.profit))
        # The one that will probably be used comes last, because it is still chosen then.
        way = self.way_out(item, stock) if self.fresh(item) else None
        if way and way.money == CHAOS:
            moneys.reverse()
        await self.look(item, moneys, False)
        way = self.way_out(item, stock)
        if way is None:
            stock.rest = self.now + self.rules.checks
            return
        cost = stock.cost * way.terms.pieces / stock.pieces
        await self.order(item, way, False, cost, stock.since, stock.moved, stock.hurry)

    def way_out(self, item: str, stock: Stock) -> Way | None:
        """How to sell pieces, for no less than they have cost. None if nobody gives that much."""
        account, age = self.account, self.now - stock.since
        # At first some profit is needed, and later none.
        needed = 0.03 if age < HOUR else 0.01 if age < 3 * HOUR else 0.0
        least = stock.cost / stock.pieces * (1 + needed)
        ways = market.ways_out(stock.pieces, self.fresh(item), account.rate)
        waiting, quick = (
            max(
                (way for way in ways if way.at_once == at_once),
                key=lambda way: way.each,
                default=None,
            )
            for at_once in (False, True)
        )
        if quick and quick.each >= least:
            if not waiting or quick.each >= self.rules.quick * waiting.each:
                return quick
        if not waiting:
            # Nobody else sells it, so it can have the price that a purchase has to promise.
            each = stock.cost / stock.pieces * (1 + 2 * self.rules.profit)
            pieces = min(stock.pieces, int(market.fits(CHAOS) / each) or 1)
            amount = max(1, -int(-each * pieces // 1))
            waiting = Way(CHAOS, Terms(pieces, amount), float(amount), False)
        price = waiting.each
        if stock.hurry:
            lowest = max(least, quick.each if quick else 0)
            price -= min(3, stock.hurry) / 3 * max(0, price - lowest)
        if price < least:
            # It waits for better times, unless those are far away.
            if least > 1.2 * waiting.each:
                return None
            price = least
        if price == waiting.each:
            return waiting
        value = account.value(waiting.money)
        amount = max(1, -int(-price * waiting.terms.pieces // value))
        terms = Terms(waiting.terms.pieces, amount)
        return waiting._replace(terms=terms, worth=amount * value)

    # ---- The end

    async def estimate(self) -> tuple[float, float]:
        """What everything that is not sold yet has cost, and what it would bring at once."""
        await self.settle()
        await self.rates()
        account, brings = self.account, 0.0
        pieces = {item: stock.pieces for item, stock in account.stock.items()}
        for deal in account.deals:
            row = self.rows[self.seats[id(deal)]]
            if not deal.buys and deal.item != DIVINE:
                pieces[deal.item] = pieces.get(deal.item, 0) + remaining(deal, row)
        for item, number in pieces.items():
            self.show(f"清仓：看行情 {spoken(item)}")
            way = await self.quickest(item, number)
            brings += way.worth if way else 0.0
        return account.goods, brings

    async def quickest(self, item: str, pieces: int) -> Way | None:
        """How to sell pieces at once, whatever they bring."""
        cost = self.account.known.get(item, Known()).usual * pieces
        pages = await self.look(item, self.moneys(item, cost), False)
        ways = market.ways_out(pieces, pages, self.account.rate)
        quick = [way for way in ways if way.at_once]
        return max(quick, key=lambda way: way.worth, default=None)

    async def pack_up(self) -> None:
        """Takes all orders back. What was bought stays in the account, without an order."""
        await self.settle()
        for deal in list(self.account.deals):
            if deal in self.account.deals:
                self.show(f"套利：撤单 {spoken(deal.item)}")
                if not await self.closed(deal):
                    raise Halt(STUCK)

    async def sell_out(self) -> None:
        """Takes all orders back and sells everything at once, whatever it brings."""
        await self.pack_up()
        await self.rates()
        for item in list(self.account.stock):
            stock = self.account.stock[item]
            self.show(f"清仓：卖 {stock.pieces} 个 {spoken(item)}")
            if not (way := await self.quickest(item, stock.pieces)):
                continue
            cost = stock.cost * way.terms.pieces / stock.pieces
            if await self.order(item, way, False, cost, stock.since):
                await self.settle()


def remaining(deal: Deal, row: Order | None) -> int:
    """How many pieces an order still has to buy or to sell."""
    if row is None:
        return deal.pieces
    if deal.buys:
        return max(1, deal.pieces - (row.bought or 0))
    return max(1, deal.pieces if row.left is None else min(row.left, deal.pieces))


def matched(
    deals: Sequence[Deal], rows: Sequence[Order], others: set[tuple] | None = None
) -> dict[int, int]:
    """Which order in the window belongs to which deal, by the numbers in it, which can have been read wrong.

    `others` are the numbers of orders that belonged to no deal before. A new one that nothing is like belongs to the
    deal that has no other. Without `others`, the player can have placed it in the meantime.
    """
    seats: dict[int, int] = {}

    def exact(deal: Deal, row: Order) -> bool:
        return (row.want, row.have) == (deal.gets, deal.gives)

    def alike(deal: Deal, row: Order) -> bool:
        pairs = (row.want, deal.gets), (row.have, deal.gives)
        close = [_misread(number, real) for number, real in pairs]
        same = [number == real for number, real in pairs]
        return (row.want, row.have) not in (others or ()) and (
            same[0] and close[1] or same[1] and close[0]
        )

    def new(deal: Deal, row: Order) -> bool:
        return others is not None and (row.want, row.have) not in others

    for fits in (exact, alike, new):
        for deal in deals:
            if id(deal) in seats:
                continue
            for place, row in enumerate(rows):
                if place not in seats.values() and fits(deal, row):
                    seats[id(deal)] = place
                    break
    return seats


def _misread(number: int | None, real: int) -> bool:
    """Whether a number can be another one that was not read, or in which a digit was lost or taken for another one."""
    if number is None:
        return True
    text, right = str(number), str(real)
    if len(text) == len(right):
        return len(right) > 2 and sum(map(str.__ne__, text, right)) == 1
    lost = (right[:place] + right[place + 1 :] for place in range(len(right)))
    return text in lost


def result(deal: Deal, row: Order) -> tuple[int, int]:
    """What a finished order has brought, and what is left of what it gave."""
    if row.state == "completed":
        got, rest = row.bought or 0, row.left or 0
        # A digit can have been lost. It can be a little more than was asked for, or something is left.
        if not 0.9 * deal.gets <= got <= 1.5 * deal.gets:
            got = deal.gets
        return got, rest if rest <= deal.gives / 2 else 0
    if row.bought is None and row.left is None:
        # Better too little in the account than too much.
        return 0, 0
    got = min(row.bought or 0, deal.gets)
    rest = deal.gives if row.left is None else min(row.left, deal.gives)
    return got, rest
