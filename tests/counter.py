"""A floor for the broker: the market of `bazaar` without a window, so that a day of trade takes a second."""

from __future__ import annotations

from companion.broker import Deal, Full, Refused
from companion.exchange import Market, Order
from tests.bazaar import CHAOS, DIVINE, Bazaar, Stand

# How long the companion takes for each thing in the game, in seconds.
LOOK, CHOOSE, PLACE, CLOSE, TAKE = 1.0, 4.0, 5.0, 2.0, 3.0
# What an order costs in gold for each piece that it asks for.
GOLD, OTHER_GOLD = {CHAOS: 20, DIVINE: 250}, 90


class Counter:
    def __init__(self, bazaar: Bazaar, owned: dict[str, int], room: int = 60) -> None:
        self.bazaar, self.owned, self.room = bazaar, dict(owned), room
        self.orders_placed: list[Stand] = []
        self.gold, self.chosen = 10**9, ("", "")
        # Whether there is room for what the orders bring, and whether it can be made.
        self.full, self.tidies = False, False
        self.least_owned = dict(owned)
        self.refuses, self.closes = "", True

    def now(self) -> float:
        # A day after the beginning of time, because 0 stands for never.
        return self.bazaar.now + 86400

    async def pause(self, seconds: float) -> None:
        self.bazaar.advance(seconds)

    async def orders(self) -> list[Order]:
        self.bazaar.advance(LOOK)
        return [self.row(stand) for stand in self.orders_placed]

    def row(self, stand: Stand) -> Order:
        line = self.bazaar.stands.get((stand.want, stand.have), [])
        best = min((other.ratio for other in line), default=stand.ratio)
        listed = stand.state == "listed"
        return Order(
            stand.get,
            stand.give,
            stand.state,
            (0, 0),
            (0, 0),
            (0, 0),
            int(stand.got),
            int(stand.left),
            best if listed else None,
        )

    async def market(self, want: str, have: str) -> Market | None:
        self.choose(want, have)
        self.bazaar.advance(LOOK)
        return self.bazaar.view(want, have)

    def choose(self, want: str, have: str) -> None:
        changes = sum(a != b for a, b in zip(self.chosen, (want, have)))
        self.chosen = want, have
        self.bazaar.advance(CHOOSE * changes)

    async def prepare(self, deal: Deal) -> tuple[int, int]:
        self.choose(deal.want, deal.have)
        self.bazaar.advance(PLACE)
        assert deal.gives > 0 and deal.gets > 0
        if self.refuses:
            raise Refused(self.refuses)
        if self.owned.get(deal.have, 0) < deal.gives:
            raise Refused("short")
        gets = deal.gets
        if deal.at_once:
            gets = self.bazaar.at_once(deal.want, deal.have, deal.gives)
            if gets < 0.98 * deal.gets:
                raise Refused("changed")
        assert len(self.orders_placed) < 10
        cost = GOLD.get(deal.want, OTHER_GOLD) * gets
        if cost > self.gold:
            raise Refused("dark")
        return gets, cost

    async def submit(self, deal: Deal) -> None:
        self.gold -= GOLD.get(deal.want, OTHER_GOLD) * deal.gets
        self.owned[deal.have] -= deal.gives
        self.least_owned[deal.have] = min(
            self.owned[deal.have], self.least_owned.get(deal.have, 0)
        )
        self.orders_placed.append(
            self.bazaar.place(deal.want, deal.gets, deal.have, deal.gives)
        )

    async def close(self, place: int, row: Order) -> bool:
        self.bazaar.advance(CLOSE)
        stand = self.orders_placed[place]
        if not self.closes or stand.state != "listed":
            return False
        self.bazaar.close(stand)
        return True

    async def tidy(self) -> bool:
        self.bazaar.advance(20)
        self.full = self.full and not self.tidies
        return self.tidies

    async def take(self, place: int, row: Order) -> None:
        self.bazaar.advance(TAKE)
        if self.full:
            raise Full
        stand = self.orders_placed.pop(place)
        assert stand.state != "listed"
        for item, number in ((stand.want, stand.got), (stand.have, stand.left)):
            self.owned[item] = self.owned.get(item, 0) + int(number)

    async def count(self, item: str, hint: int | None) -> int:
        self.choose("", item)
        self.bazaar.advance(PLACE)
        return self.owned.get(item, 0)
