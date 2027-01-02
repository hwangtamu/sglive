"""The other players at the Currency Exchange: some list orders, some take what is there, and some do the same as the
companion and are quick about it.

An order wants so many pieces of one item for so many of another one. Whoever agrees to its ratio gets it at that ratio,
the best order first and of two equal ones the older one. All times are in seconds.
"""

from __future__ import annotations

import heapq
import itertools
import math
import random
from dataclasses import dataclass

from companion.exchange import Market, Offer, Side

CHAOS, DIVINE = "Chaos Orb", "Divine Orb"
MINUTE, HOUR = 60, 3600
ME, BOT = "me", "bot"


@dataclass
class Good:
    """An item, and how it is traded."""

    # What it is worth in Chaos Orbs, and how far apart the usual orders are.
    fair: float
    spread: float = 0.2
    # How many players take something in an hour, how many list an order, and how many pieces that are.
    takers: float = 40
    makers: float = 80
    size: float = 20
    # How many others try to be the first in the line, and how little profit is enough for them.
    bots: int = 0
    greed: float = 0.05
    # How the worth changes in an hour, on average and by chance.
    drift: float = 0.0
    noise: float = 0.02
    # How much of the trade is done in Divine Orbs.
    divine: float = 0.3
    # How often in an hour somebody pretends to pay much, and sells to those who offer more.
    tricks: float = 0


@dataclass
class Stand:
    """An order that waits. It wants `ratio` pieces for each one it gives."""

    want: str
    have: str
    ratio: float
    left: float
    owner: str = ""
    at: float = 0.0
    until: float = math.inf
    # Only of an order of the companion: what was asked for, what was given for it, and what has come so far.
    get: int = 0
    give: int = 0
    got: float = 0.0
    closed: bool = False

    @property
    def state(self) -> str:
        if self.closed:
            return "cancelled"
        return "completed" if self.got >= self.get or self.left <= 0 else "listed"


def shown(ratio: float) -> float:
    """The ratio as it can be read in the window."""
    return round(ratio, 2) if ratio >= 1 else 1 / round(1 / ratio, 2)


class Bazaar:
    def __init__(self, goods: dict[str, Good], divine: float = 200, seed: int = 1):
        self.dice = random.Random(seed)
        self.goods = {
            DIVINE: Good(divine, 0.01, takers=600, makers=1500, size=5, noise=0.005),
            **goods,
        }
        self.now = 0.0
        # All orders that wait, by what they want and what they give, the best and oldest first.
        self.stands: dict[tuple[str, str], list[Stand]] = {}
        self.events: list[tuple[float, int, str, tuple]] = []
        self.count = itertools.count()
        for item, good in self.goods.items():
            for money in (CHAOS,) if item == DIVINE else (CHAOS, DIVINE):
                share = 1.0
                if item != DIVINE:
                    share = good.divine if money == DIVINE else 1 - good.divine
                for what, rate in (("maker", good.makers), ("taker", good.takers)):
                    if rate * share:
                        self.plan(what, HOUR / (rate * share), item, money)
                for bot in range(good.bots if share else 0):
                    self.plan("bot", 90, item, money, f"{BOT}{bot}")
            if good.tricks:
                self.plan("trick", HOUR / good.tricks, item)
            self.plan("move", MINUTE, item)
        # The orders that were there before.
        for _ in range(40):
            for item, good in self.goods.items():
                for money in (CHAOS,) if item == DIVINE else (CHAOS, DIVINE):
                    if good.divine or money == CHAOS:
                        self.maker(item, money)

    def plan(self, what: str, mean: float, *about) -> None:
        """Something happens again after a while."""
        wait = mean if what == "move" else self.dice.expovariate(1 / mean)
        event = self.now + wait, next(self.count), what, (mean, *about)
        heapq.heappush(self.events, event)

    def advance(self, seconds: float) -> None:
        end = self.now + seconds
        while self.events and self.events[0][0] <= end:
            self.now, _, what, (mean, *about) = heapq.heappop(self.events)
            getattr(self, what)(*about)
            if mean:
                self.plan(what, mean, *about)
        self.now = end

    # ---- What the others do

    def worth(self, item: str, money: str = CHAOS) -> float:
        fair = 1.0 if item == CHAOS else self.goods[item].fair
        return fair if money == CHAOS else fair / self.goods[DIVINE].fair

    def size(self, item: str) -> float:
        return max(
            1, round(self.goods[item].size * self.dice.lognormvariate(-0.3, 0.8))
        )

    def move(self, item: str) -> None:
        good = self.goods[item]
        hours = MINUTE / HOUR
        change = good.drift * hours + good.noise * math.sqrt(hours) * self.dice.gauss()
        good.fair *= math.exp(change)

    def maker(self, item: str, money: str) -> None:
        """Somebody lists an order at a price that suits them, and takes it back some time later."""
        buys = self.dice.random() < 0.5
        away = self.goods[item].spread * (0.5 + self.dice.expovariate(4))
        price = self.worth(item, money) * math.exp(-away if buys else away)
        until = self.now + self.dice.expovariate(1 / HOUR)
        self.enter(item, money, buys, price, self.size(item), until=until)

    def taker(self, item: str, money: str) -> None:
        """Somebody takes what there is, unless it is far too expensive."""
        buys = self.dice.random() < 0.5
        away = self.goods[item].spread * (0.6 + self.dice.expovariate(2))
        price = self.worth(item, money) * math.exp(away if buys else -away)
        self.enter(item, money, buys, price, self.size(item), stays=False)

    def bot(self, item: str, money: str, name: str) -> None:
        """Somebody who wants to be the first in both lines, as long as that brings a profit."""
        for buys in (True, False):
            line = self.line(item, money, buys)
            others = [stand for stand in line if stand.owner != name]
            if not others or line[0].owner == name:
                continue
            opposite = self.line(item, money, not buys)
            if not opposite:
                continue
            best, against = self.price(others[0], item), self.price(opposite[0], item)
            step = 0.01 * (best if best < 1 else 1)
            price = best + step if buys else best - step
            low, high = (price, against) if buys else (against, price)
            fair = self.worth(item, money)
            if high < low * (1 + self.goods[item].greed) or not (
                0.5 * fair < price < 2 * fair
            ):
                continue
            line[:] = [stand for stand in line if stand.owner != name]
            self.enter(item, money, buys, price, 3 * self.size(item), name)

    def trick(self, item: str) -> None:
        """Somebody lists a large order far above the others for some minutes, and then sells to whoever has followed."""
        fair, size = self.worth(item), 10 * self.goods[item].size
        until = self.now + 600
        self.enter(item, CHAOS, True, 1.5 * fair, size, "trick", until=until)
        event = until + 1, next(self.count), "dump", (0, item)
        heapq.heappush(self.events, event)

    def dump(self, item: str) -> None:
        fair, size = self.worth(item), 10 * self.goods[item].size
        self.enter(item, CHAOS, False, 1.2 * fair, size, "trick", stays=False)

    # ---- The orders

    def line(self, item: str, money: str, buys: bool) -> list[Stand]:
        """Those who buy or sell an item, the next one to be served first."""
        key = (item, money) if buys else (money, item)
        line = self.stands.setdefault(key, [])
        if any(stand.until < self.now for stand in line):
            line[:] = [stand for stand in line if stand.until >= self.now]
        return line

    def price(self, stand: Stand, item: str) -> float:
        """What a piece of the item costs in this order."""
        return 1 / stand.ratio if stand.want == item else stand.ratio

    def enter(
        self,
        item: str,
        money: str,
        buys: bool,
        price: float,
        pieces: float,
        owner: str = "",
        until: float = math.inf,
        stays: bool = True,
    ) -> None:
        """An order of another player."""
        if buys:
            stand = Stand(item, money, 1 / price, pieces * price, owner)
        else:
            stand = Stand(money, item, price, pieces, owner)
        stand.at, stand.until = self.now, until
        self.match(stand)
        if stays and stand.left > 1e-9:
            self.queue(stand)

    def queue(self, stand: Stand) -> None:
        line = self.stands.setdefault((stand.want, stand.have), [])
        line.append(stand)
        line.sort(key=lambda stand: (stand.ratio, stand.at))

    def match(self, new: Stand) -> None:
        """Those who agree to the ratio of a new order, or to a better one, trade with it at their own ratio."""
        line = self.line(new.have, new.want, True)
        for stand in list(line):
            # The other one gives so many wanted pieces for each one.
            gives = 1 / stand.ratio
            if gives < new.ratio - 1e-12 or new.left <= 1e-9:
                break
            part = min(new.left, stand.left / gives)
            if ME in (stand.owner, new.owner):
                part = self.whole(new, stand, part)
                if not part:
                    continue
            new.left -= part
            new.got += part * gives
            stand.left -= part * gives
            stand.got += part
            if stand.owner == ME:
                stand.got = round(stand.got)
                stand.left = stand.give - math.floor(stand.got * stand.give / stand.get)
            if stand.left <= 1e-9 or stand.owner == ME and stand.state == "completed":
                line.remove(stand)

    def whole(self, new: Stand, stand: Stand, part: float) -> float:
        """The companion only gets and gives whole pieces."""
        if stand.owner == ME:
            return math.floor(min(part, stand.get - stand.got) + 1e-9)
        return part

    # ---- What the companion does

    def place(self, want: str, get: int, have: str, give: int) -> Stand:
        stand = Stand(want, have, get / give, give, ME, self.now, get=get, give=give)
        self.match(stand)
        stand.left, stand.got = round(stand.left), math.floor(stand.got + 1e-6)
        if stand.state == "listed":
            self.queue(stand)
        return stand

    def close(self, stand: Stand) -> None:
        line = self.stands.get((stand.want, stand.have), [])
        if stand in line:
            line.remove(stand)
        stand.closed = stand.state == "listed"

    def view(self, want: str, have: str) -> Market:
        """What the window shows while the pointer is on the ratio."""
        return Market(
            self.side(have, want, lambda stand: 1 / stand.ratio),
            self.side(want, have, lambda stand: stand.ratio),
        )

    def side(self, want: str, have: str, ratio) -> Side:
        self.line(want, have, True)
        rows: dict[float, float] = {}
        for stand in self.stands.get((want, have), []):
            each = shown(ratio(stand))
            rows[each] = rows.get(each, 0) + stand.left
        offers = [Offer(each, round(stock)) for each, stock in rows.items()]
        offers = [offer for offer in offers if offer.stock]
        return Side(tuple(offers[:5]), sum(stock for _, stock in offers[5:]))

    def price_of(self, want: str, have: str, give: int) -> float | None:
        """At which ratio the last one of so many pieces can be exchanged."""
        line, rest = self.line(have, want, True), float(give)
        for stand in line:
            rest -= stand.left * stand.ratio
            if rest <= 1e-9:
                return 1 / stand.ratio
        return 1 / line[-1].ratio if line else None

    def at_once(self, want: str, have: str, give: int) -> int:
        """How many wanted pieces the game fills in for so many."""
        return math.floor(give * (self.price_of(want, have, give) or 0) + 1e-9)
