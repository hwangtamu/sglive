"""Sells essences at Faustus one kind after the other, without asking about the prices first.

It goes as a player does it: the page of the stash with the essences first, so that the exchange counts them, then all
pieces of a kind at the ratio that the game shows. What the order brings is taken at once, and so are the pieces that
nobody took, which are offered again at the new ratio. Before the inventory is full, everything goes into the stash.
What nobody takes now is listed once at the price at which others sell it, and waits there.
"""

from __future__ import annotations

import math
import time
from collections import Counter
from collections.abc import Sequence

from companion import control, exchange, trade, wishes
from companion.desk import Desk
from companion.exchange import HAVE, SHORT, WANT, Order
from companion.market import ESSENCE_STACK, STACK
from companion.trade import AGAIN, PLACES, Lot, Missing, Trader, Trouble
from companion.wishes import ESSENCES, Wish
from PIL import Image

# So many cells the inventory has.
CELLS = 60
# How often a kind is offered while only a part of it finds a buyer.
OFFERS = 4
# How often the list is looked through for what is left. A number in it can have lost a digit.
ROUNDS = 2
# So long before the time for a request is over nothing new is begun, so that there is a report.
SPARE = 90

FULL_PLACES = "浮士德那里 10 个订单位置都占满了，要先等成交，或者取消几个。"
FULL_BAG = "背包放不下了，也没能放进仓库。"
UNCLEAR = "没看清价钱"
STASHING = "把换到的东西放进仓库……"


def direct(wish: Wish) -> bool:
    """Whether a request is carried out in this way. In all other cases the player hears the prices first."""
    return (
        wish.what == "sell"
        and set(wish.kinds) == {ESSENCES}
        and not (wish.items or wish.prices_first or wish.enough)
        and wish.sure
        # A price is always named in Chaos Orbs.
        and not (wish.least and wish.get not in ("", wishes.CHAOS))
    )


class Sale:
    """One such request, from the first look into the stash to the report."""

    def __init__(self, trader: Trader, wish: Wish) -> None:
        self.trader, self.wish, self.note = trader, wish, trader.note
        self.desk = Desk(trader)
        self.get = wish.get or wishes.CHAOS
        self.until = time.monotonic() + trade.MOST_SECONDS - SPARE
        # The orders that wait since before, by what they ask for and give, and how many wait in all.
        self.older: Counter[tuple] = Counter()
        self.listed = 0
        # So many stacks fit into the inventory, or None if it cannot be seen.
        self.room: int | None = None
        # What was given and what has come of it.
        self.pieces: Counter[str] = Counter()
        self.earned = 0
        # Whether some of it is in the stash already.
        self.stored = False
        self.waiting: list[Lot] = []
        self.cheap: list[str] = []
        self.failed: dict[str, str] = {}
        self.remark = ""

    async def run(self) -> str:
        """Sells everything that is meant. Gives a report, also if it has to stop before the end."""
        trader = self.trader
        if self.wish.amount or self.wish.half:
            # Said once more, it would sell as many again.
            trader.wish = None
        trader.turned = []
        if not await trader.is_open():
            await trader.show_tab(ESSENCES)
        await trader.open()
        await self.desk.unpack()
        self.measure()
        rows = await self.collected()
        # What was finished before is taken along, but does not count.
        self.earned, self.listed = 0, trade._listed(rows)
        self.older.update((row.want, row.have) for row in rows)
        names, self.remark = await trader.meant(self.wish, self.get)
        try:
            await self.sell_all(names)
            trouble = ""
        except Trouble as error:
            trouble = str(error)
        if trouble:
            raise Trouble(self.report() + trouble + (AGAIN if trader.wish else ""))
        if not (self.pieces or self.waiting or self.cheap or self.failed):
            raise trader.nothing(self.wish.kinds, ESSENCES)
        if self.desk.received:
            try:
                await self.put_away(back=False)
            except Trouble as error:
                self.note(f"最后没放进仓库：{error}")
        return self.report()

    async def sell_all(self, names: Sequence[str]) -> None:
        limited = self.wish.amount or self.wish.half or self.wish.keep
        for _ in range(1 if limited else ROUNDS):
            for number, name in enumerate(names, 1):
                if time.monotonic() > self.until:
                    raise Trouble("时间太久了，我先停下来。")
                self.trader.show(f"卖精华 {number}/{len(names)}：{wishes.spoken(name)}")
                try:
                    await self.sell(name)
                except Missing as missing:
                    self.note(str(missing))
                    self.failed[name] = "没选上"
                    # The list can still be open.
                    await self.trader.open()
                if len(self.failed) > 1 and not (self.pieces or self.waiting):
                    raise Trouble("连着两种都没卖成，我先停下来。")
            if limited or not (names := await self.left()):
                return
            self.note(f"还剩下：{names}")

    async def left(self) -> list[str]:
        """What is still in the list although it was to be sold."""
        essences = wishes.valued(self.wish).essences
        settled = {*self.cheap, *self.failed, *(lot.name for lot in self.waiting)}
        return [
            name
            for name in await self.trader.survey(ESSENCES, essences)
            if name not in settled
            and self.trader.counts.get(name)
            and not wishes.stays(name, self.wish.without)
        ]

    # ---- One kind

    async def sell(self, name: str) -> None:
        """Offers all pieces of a kind, and then those that have come back."""
        back = 0
        for _ in range(OFFERS):
            lot = await self.offer(name, back)
            if lot is None:
                return
            self.pieces[name] += lot.pieces
            back = await self.harvest(lot)
            self.pieces[name] -= back
            if not back:
                return
        self.failed[name] = f"还有 {back} 个没卖掉"

    async def offer(self, name: str, back: int) -> Lot | None:
        """Places an order for the pieces of a kind at the ratio of the game. None if there is none to wait for.

        `back` is how many have come back from the last one.
        """
        trader = self.trader
        if trader.near.count == PLACES and len(await self.collected()) == PLACES:
            raise Trouble(FULL_PLACES)
        for _ in range(trade.TRIES):
            await trader.pair(self.get, name)
            await trader.clear()
            pieces = await self.amount(name, back)
            if not pieces:
                self.note(f"{name}：一个也没有")
                return None
            price = await trader.offered(pieces)
            if price is not None or trader.near.unwanted:
                break
        if price is None:
            if trader.near.unwanted:
                await self.list_once(name, pieces)
            else:
                self.failed[name] = UNCLEAR
            return None
        if not price or price / pieces < self.wish.least:
            self.cheap.append(name)
            return None
        pieces = await trader.trimmed(pieces, price)
        lot = Lot(name, pieces, price)
        if (
            self.room is not None
            and self.desk.received
            and self.stacks(lot) > self.room
        ):
            await self.put_away()
            return await self.offer(name, back)
        return lot if await self.place(lot) else None

    async def amount(self, name: str, back: int) -> int:
        """How many pieces are given. The field shows that number then, unless it is 0."""
        trader, wish = self.trader, self.wish
        if not back and (wish.amount or wish.half or wish.keep):
            return await trader.pieces(name, wish)
        # The list says how many there are, and red says if that is too many.
        count = back or trader.counts.get(name)
        if count and (await trader.fill(HAVE, count)).amounts[HAVE].state != SHORT:
            return count
        return await trader.most(count or None)

    async def place(self, lot: Lot) -> bool:
        """Places an order for which the pieces are filled in. False if the window does not show it as it is to be."""
        trader = self.trader
        await trader.fill(WANT, lot.price)
        if problem := await trader.checked(lot, self.get):
            self.note(f"没下单：{lot.name}：{problem}")
            self.failed[lot.name] = problem
            return False
        await trader.submit(lot.name)
        return True

    async def list_once(self, name: str, pieces: int) -> None:
        """Lists what nobody takes now at the price at which others sell it, in whole pieces. It stays there."""
        trader = self.trader
        # The other way round, the game says how many of them one of the wanted item brings.
        each = await trader.worth(self.get, name)
        if not each:
            self.note(f"{name}：反过来也没有价钱")
            self.failed[name] = "现在没人收，也没有价钱可以参考"
            return
        asked = 1 / each + 1e-6
        price = math.floor(asked) * pieces or math.floor(asked * pieces)
        self.note(f"{name}：没人收，别人卖 {asked:.2f}，挂 {price}")
        if not price or price / pieces < self.wish.least:
            self.cheap.append(name)
            return
        lot = Lot(name, pieces, price, waits=True)
        await trader.pair(self.get, name)
        await trader.fill(HAVE, pieces)
        if await self.place(lot):
            self.waiting.append(lot)
            self.listed += 1

    # ---- What it brings

    async def harvest(self, lot: Lot) -> int:
        """Waits until an order is filled, and takes what it has brought. Gives how many pieces have come back."""
        deadline, back = time.monotonic() + trade.FILL, 0
        while True:
            rows = await self.desk.orders()
            place = _finished(rows)
            if place is not None:
                ours = rows[place].want, rows[place].have
                returned = await self.take(rows, place)
                back += returned if ours == (lot.price, lot.pieces) else 0
                continue
            now = trade._listed(rows)
            if now <= self.listed:
                self.listed = now
                return back
            if time.monotonic() > deadline:
                self.listed = now
                self.waiting.append(lot)
                self.pieces[lot.name] -= lot.pieces
                return back
            await self.desk.pause(control.SETTLE_SECONDS)

    async def collected(self) -> list[Order]:
        """Takes everything that is finished. Gives the orders that are left."""
        while (place := _finished(rows := await self.desk.orders())) is not None:
            await self.take(rows, place)
        return rows

    async def take(self, rows: Sequence[Order], place: int) -> int:
        """Takes what one of the orders has brought, or a part of it. Gives how many pieces have come back."""
        row, trader = rows[place], self.trader
        # One click with Ctrl moves a stack.
        spots = [row.buying] * math.ceil((row.bought or 0) / STACK)
        spots += [row.selling] * math.ceil((row.left or 0) / ESSENCE_STACK)
        for tries in range(trade.TRIES):
            if await self.click_out(rows, spots) or await trader.take(rows, row, True):
                break
            if tries or not await self.put_away():
                raise Trouble(FULL_BAG)
        self.desk.received = True
        if self.room is not None:
            self.room = max(0, self.room - max(1, len(spots)))
        after = await self.desk.orders()
        rest = after[place] if len(after) == len(rows) else None
        mine = (row.want, row.have) not in self.older
        got = (row.bought or row.want or 0) - (rest.bought or 0 if rest else 0)
        self.earned += max(0, got) if mine else 0
        for lot in [one for one in self.waiting if not rest]:
            if (lot.price, lot.pieces) == (row.want, row.have):
                # Somebody has bought it in the meantime.
                self.waiting.remove(lot)
                self.pieces[lot.name] += lot.pieces - (row.left or 0)
                break
        self.note(f"收了 {got}，退回 {row.left}，还能放 {self.room} 叠")
        return max(0, (row.left or 0) - (rest.left or 0 if rest else 0))

    async def click_out(self, rows: Sequence[Order], spots: Sequence) -> bool:
        """Clicks once for every stack. False if nothing moves."""
        trader = self.trader
        if not spots:
            return False
        before = [(*row[:3], row.bought, row.left) for row in rows]

        def moved(image: Image.Image) -> bool:
            found = trader.window(image)
            now = exchange.orders(image, found, True) if found else rows
            return [(*row[:3], row.bought, row.left) for row in now] != before

        await trader.hands.click_each(spots, "ctrl")
        trader.park()
        return bool(await trader.until(moved))

    # ---- The inventory

    def stacks(self, lot: Lot) -> int:
        """How many cells an order can need. Another one is for what comes back."""
        return math.ceil(lot.price / STACK) + 1

    def measure(self) -> None:
        own = self.desk.own
        self.room = None if own is None else CELLS - len(own) - self.desk.remaining

    async def put_away(self, back: bool = True) -> bool:
        """Puts everything that has come in into the stash, and comes back to the exchange. False if nothing moves."""
        moved = await self.desk.stow(STASHING, currency=True)
        self.stored = self.stored or moved
        self.measure()
        if back:
            await self.trader.open()
        if back and self.desk.received and not moved:
            raise Trouble(FULL_BAG)
        return moved

    def report(self) -> str:
        """What has been done, for the player."""
        get, text = wishes.spoken(self.get), ""
        carried = self.desk.received
        # So that "放回仓库" is enough to put it away.
        self.trader.got = self.get if carried else ""
        where = "已经放进仓库"
        if carried:
            where = "一部分在仓库里，其余在背包里" if self.stored else "都在背包里"
        sold = {name: number for name, number in self.pieces.items() if number > 0}
        if sold:
            text = (
                f"卖掉了 {len(sold)} 种一共 {sum(sold.values())} 个精华，换到 {self.earned} 个{get}，"
                f"{where}。"
            )
        if self.waiting:
            some = "，".join(
                f"{lot.pieces} 个{wishes.spoken(lot.name)}要 {lot.price} 个"
                for lot in self.waiting[:3]
            )
            text += (
                f"有 {len(self.waiting)} 种现在收的人不够，挂着等人买：{some}{get}"
                f"{' 等' if len(self.waiting) > 3 else ''}。过会儿说“收一下浮士德那里换好的”。"
            )
        if self.cheap:
            text += f"有 {len(self.cheap)} 种太便宜，留着不动。"
        if self.failed:
            some = "；".join(
                f"{wishes.spoken(name)}：{why}"
                for name, why in list(self.failed.items())[:2]
            )
            text += f"有 {len(self.failed)} 种没卖完：{some}。"
        return text + self.remark + ("" if self.trader.can_search else trade.SLOW)


def _finished(rows: Sequence[Order]) -> int | None:
    return next((n for n, row in enumerate(rows) if row.state == "completed"), None)
