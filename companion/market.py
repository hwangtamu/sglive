"""What an item costs on both sides of the Currency Exchange, and which order would be the next one to be filled.

Whoever takes what is offered pays the higher price and is paid the lower one. An order that waits gets it the other way
round: it is filled first if it is a little better than those of the others, and what lies between the two prices is the
profit. The gold that an order costs is not counted.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Mapping, Sequence
from typing import NamedTuple

from companion.exchange import Market, Side
from companion.wishes import CHAOS, ESSENCES, ITEMS, belongs

DIVINE = "Divine Orb"
MONEY = CHAOS, DIVINE

# A ratio is written with two decimals, so the real one can be this far away from it.
HALF = 0.00501
# Orders of others that have less than this share of the pieces of an order are gone before they can keep it waiting.
AHEAD = 0.3
# So much worse a price can be if more pieces are exchanged for it. In small whole numbers, not every price can be met.
WASTE = 0.003
# If the sellers ask for more than this many times of what the buyers give, nobody knows what the item is worth. In two
# kinds of money, the prices of the sellers are not that far apart.
WIDEST, APART = 4.0, 1.5
FEWEST = 2
# How many pieces fit into a cell of the inventory, and how many cells an order can fill.
STACK, OTHER_STACK, ESSENCE_STACK = 20, 10, 9
CELLS = 24


class Level(NamedTuple):
    """So many pieces are offered or wanted at a price, which is what one of them costs."""

    price: float
    pieces: float


class Book(NamedTuple):
    """What is asked for an item in one kind of money, the lowest first, and what is given for it, the highest first."""

    asks: Sequence[Level] = ()
    bids: Sequence[Level] = ()
    at: float = 0.0

    @property
    def sound(self) -> bool:
        """Whether enough others trade the item, at prices that are not too far apart."""
        if min(len(self.asks), len(self.bids)) < FEWEST:
            return False
        return self.asks[0].price <= WIDEST * self.bids[0].price

    def __str__(self) -> str:
        sides = (
            " ".join(f"{level.price:.4g}×{level.pieces:.0f}" for level in side)
            for side in (self.bids, self.asks)
        )
        return " | ".join(sides)


class Terms(NamedTuple):
    """What an order says: so many pieces of the item against so much money."""

    pieces: int
    amount: int

    @property
    def price(self) -> float:
        return self.amount / self.pieces


class Way(NamedTuple):
    """One way to buy or to sell an item: at once, or with an order that waits."""

    money: str
    terms: Terms
    # What all of the money is worth in Chaos Orbs.
    worth: float
    at_once: bool

    @property
    def each(self) -> float:
        return self.worth / self.terms.pieces


class Rate(NamedTuple):
    """What a Divine Orb brings at once, and what it costs at once, in Chaos Orbs."""

    brings: float
    costs: float


def book(market: Market, buying: bool, at: float = 0.0) -> Book:
    """The same for whoever looks at an item, from the window in which it is bought or sold."""

    def side(offers: Side, in_money: bool) -> tuple[Level, ...]:
        """The window counts how many wanted pieces there are for one, and the stock in pieces of what is given."""
        prices = [1 / offer.price if buying else offer.price for offer in offers.offers]
        return tuple(
            Level(price, offer.stock / price if in_money else offer.stock)
            for price, offer in zip(prices, offers.offers, strict=True)
        )

    available = side(market.available, in_money=not buying)
    competing = side(market.competing, in_money=buying)
    return Book(available, competing, at) if buying else Book(competing, available, at)


def edge(price: float, up: bool) -> float:
    """The highest price that is written like this one, or the lowest."""
    if price >= 1:
        return price + HALF if up else price - HALF
    return 1 / (1 / price - HALF) if up else 1 / (1 / price + HALF)


def above(price: float, pieces: int, amount: int) -> Terms | None:
    """The cheapest order to buy that is better than one at this price, with so many pieces and so much money at most."""
    least = edge(price, up=True)
    if least >= 1:
        ways = (Terms(n, math.floor(least * n) + 1) for n in range(1, pieces + 1))
    else:
        ways = (Terms(math.ceil(n / least) - 1, n) for n in range(1, amount + 1))
    return _most(
        way for way in ways if 0 < way.pieces <= pieces and way.amount <= amount
    )


def _most(ways: Iterator[Terms]) -> Terms | None:
    """Of the cheapest ways to buy the one with the most pieces."""
    listed = list(ways)
    if not listed:
        return None
    lowest = min(way.price for way in listed) * (1 + WASTE)
    return max((way for way in listed if way.price <= lowest), key=lambda way: way[0])


def below(price: float, pieces: int) -> Terms | None:
    """The dearest order to sell so many pieces that is better than one at this price. If fewer bring as much, the
    others are kept."""
    most = edge(price, up=False)
    amount = math.ceil(most * pieces) - 1
    if amount < 1:
        return None
    return Terms(min(pieces, math.floor(amount / most) + 1), amount)


def rival(levels: Sequence[Level], pieces: float) -> Level | None:
    """The order of the others that has to be beaten, so that so many pieces do not wait for long."""
    ahead = 0.0
    for level in levels:
        ahead += level.pieces
        if ahead >= AHEAD * pieces:
            return level
    return levels[-1] if levels else None


def without(levels: Sequence[Level], own: Terms, left: float) -> list[Level]:
    """The orders of the others. What is left of an order of the companion stands among them in the window."""
    others = []
    for level in levels:
        low, high = edge(level.price, up=False), edge(level.price, up=True)
        if left and low <= own.price <= high:
            level, left = level._replace(pieces=level.pieces - left), 0
            if level.pieces < 0.5:
                continue
        others.append(level)
    return others


def taken(levels: Sequence[Level], pieces: int) -> Terms | None:
    """How many of so many pieces somebody wants at once, and what they bring at least: all of them have the price of
    the last one."""
    ahead = 0.0
    for level in levels:
        ahead += level.pieces
        if ahead >= pieces:
            break
    else:
        pieces = math.floor(ahead)
    amount = math.floor(pieces * level.price + 1e-9) if pieces else 0
    if not amount:
        return None
    return Terms(min(pieces, math.ceil(amount / level.price - 1e-9)), amount)


def fits(item: str) -> int:
    """How many pieces of an item an order can bring, so that there is room for them in the inventory."""
    if belongs(item, ESSENCES):
        return CELLS * ESSENCE_STACK
    known = item in ITEMS or any(belongs(item, kind) for kind in ("圣甲虫", "化石"))
    return CELLS * (STACK if known else OTHER_STACK)


def ways_in(
    item: str, books: Mapping[str, Book], rate: Rate | None, worth: float
) -> list[Way]:
    """How an item can be bought for so much, given in Chaos Orbs."""
    ways = []
    for money, page in books.items():
        costs = _costs(money, rate)
        if not costs or not page.sound:
            continue
        # If nobody wants it, the money comes back.
        amount = min(int(worth / costs), fits(money))
        # Waiting for a seller.
        pieces = min(int(worth / costs / page.bids[0].price) + 1, fits(item))
        if first := rival(page.bids, pieces):
            terms = above(first.price, pieces, amount)
            if terms and terms.price < edge(page.asks[0].price, up=False):
                ways.append(Way(money, terms, terms.amount * costs, False))
        # Taking what is offered.
        price = page.asks[0].price
        pieces = min(int(worth / costs / price), int(page.asks[0].pieces), fits(item))
        amount = math.ceil(edge(price, up=True) * pieces)
        if pieces and amount * costs <= 1.1 * worth:
            pieces = int(amount / price)
            ways.append(Way(money, Terms(pieces, amount), amount * costs, True))
    return ways


def ways_out(pieces: int, books: Mapping[str, Book], rate: Rate | None) -> list[Way]:
    """How so many pieces of an item can be sold."""
    ways = []
    asks = [
        page.asks[0].price * brings
        for money, page in books.items()
        if page.asks and (brings := _brings(money, rate))
    ]
    for money, page in books.items():
        brings = _brings(money, rate)
        if not brings:
            continue
        first = rival(page.asks, pieces)
        if first and page.sound and first.price * brings <= APART * min(asks):
            # No order brings more than that at once in the inventory.
            most = min(pieces, int(fits(money) / first.price)) if first.price else 0
            terms = below(first.price, most) if most else None
            if terms and terms.price > edge(page.bids[0].price, up=True):
                ways.append(Way(money, terms, terms.amount * brings, False))
        # What is taken at once, if it does not bring too much of the money either.
        most = min(pieces, int(fits(money) / page.bids[0].price)) if page.bids else 0
        if terms := taken(page.bids, most):
            ways.append(Way(money, terms, terms.amount * brings, True))
    return ways


def _costs(money: str, rate: Rate | None) -> float:
    return 1.0 if money == CHAOS else rate.costs if rate else 0.0


def _brings(money: str, rate: Rate | None) -> float:
    return 1.0 if money == CHAOS else rate.brings if rate else 0.0
