"""Exchanges many items at Faustus: the way there, the prices, the orders, and what they bring.

The program does every step itself and looks whether it has worked before it takes the next one. A model is only asked
which items are meant when no rule understands the player's words, and it answers with numbers from a list.

How many pieces the player has is found out by typing: the game writes an amount in red if it is more than that. And
what they bring is the amount that the game itself fills in on the other side.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import math
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import TypeVar

from companion import control, exchange, landmarks, ocr, panels, scene, wishes
from companion.exchange import (
    FILLED,
    HAVE,
    SHORT,
    TYPED,
    WANT,
    Amount,
    Beside,
    Choices,
    Entry,
    Exchange,
    Offer,
    Order,
    Place,
    Point,
)
from companion.ocr import same
from companion.panels import Panels
from companion.wishes import Essences, Wish
from PIL import Image

T = TypeVar("T")

# The last picture is kept here if something goes wrong.
FOLDER = Path(__file__).resolve().parents[1] / "results/companion/exchange"

# How long something can take to appear after a click, how long the walk to Faustus takes, and how long an order that
# somebody can fill. A slow computer looks at least so many times.
SOON, WALK, FILL = 3.0, 6.0, 6.0
# How long the names of things in the world take to come up while the key is held.
NAMES_SHOWN = 1.0
FEWEST_LOOKS = 3
PAUSE = 0.1
# The game colours an amount red a moment after it is typed; wait before reading whether it is too much.
COLOR_PAUSE = 0.25
# Between two keys, so that the game does not take them for one.
GAP = 0.02
# How often something that did not work is tried in all.
TRIES = 2
# From the name over the head of Faustus to the body, in heights of the window.
BODY = 0.07
# Opens the inventory, unless the player has chosen another key. The pointer explains nothing between the exchange or
# the stash on the left and the inventory on the right.
INVENTORY_KEY, ASIDE = "i", (0.56, 0.5)

# An order is never placed for less than this share of what a good part of the pieces brings, because only a few players
# can be buying at the moment. It then waits for others.
FAIR, GOOD_PART = 0.9, 0.2
# While the plan was read aloud, the price can have gone down so far without being asked about again.
STILL_GOOD = 0.95
# The first guess of how many pieces there are, if no number could be read. Nobody has more than the last one.
GUESS, MOST_PIECES = 10, 1_000_000
# An amount that cannot be read has at most so many digits and commas.
MOST_SIGNS = 9
# So many kinds are exchanged at once, and there is room for so many orders.
MOST_KINDS, PLACES = 40, 10
# How long the search field takes to show that it has the caret.
CARET = 1.0
# So far the list is scrolled at first, in pixels, and so many times at most.
SCROLL, MOST_SCROLLS = 240, 40
# How long a plan waits for a yes, and how long all that a request needs can take.
PLAN_SECONDS, MOST_SECONDS = 600, 900

# If an item is on the other side already, one of these takes its place there first.
USUAL = wishes.CHAOS, "Divine Orb", "Exalted Orb"
# Words that many names have in common are no use for finding one of them.
COMMON = {"orb", "of", "the", "essence", "scarab", "fossil", "oil", "catalyst", "shard"}
COMMON |= {tier.lower() for tier in wishes.TIERS}
THOUGHT = re.compile(r"<think>.*?</think>", re.DOTALL)

START = "好，先别动鼠标，轻按一下键我就停。"
CONFIRM = "说“下单”我就换，说“算了”就不换。"
AGAIN = "处理好以后说“继续换”，我接着换。"
STASH_IT = "说“放回仓库”我就去放。"
WAITING = "还有 {orders} 单挂着等人买。"
CARRIED = "鼠标上拿着东西，我放不进背包。先把它放下，再说一次。"
SLOW = "搜索框里打不进字，我是一页页翻着找的。把输入法切到英文会快很多。"
STALE = "报价过了十分钟，我重新问了一遍。"
NOT_SURE = "有的词我拿不准，所以先问你一声。"
TOO_LONG = "时间太久了，我先停下来。说“继续换”，我接着换。"
UNREADABLE = "我还看不懂交易所里的字，要先装上认字的组件，命令写在日志里了。"
CHAT_OPEN = "聊天框开着，挡住了背包，我又关不掉。先自己关掉它，再说一次。"
NOT_FOUND = (
    "没找到浮士德。先回藏身处，走到看得见浮士德的地方；还是认不出来，"
    "就把鼠标停在浮士德身上，按住键说“记住这个是浮士德”。"
)
NOTHING = (
    "没看到能换的{kind}。先打开仓库，点一下放它们的那一页，游戏读到以后再跟我说一次。"
)
NOTHING_THERE = "我翻过仓库的{tabs}页了，没看到能换的{kind}。"
NOT_BY_PAGE = "交易所看不出东西放在哪一页，仓库里有的都算上了。"
NOTHING_LEFT = "那就没有要换的了。"
TOO_FEW, GREY = "数量不够了", "下单按钮是灰的，可能金币不够"
NO_PLAN = "现在没有等着下的单。先告诉我要拿什么换什么。"
FOR_WHAT = "要拿什么换{get}？说具体一点，比如“把高价值精华换成混沌石”。"
CHOOSE_SYSTEM = "你帮《流放之路》一代国际服的玩家在通货交易所卖东西。玩家说中文，物品是英文名。严格按要求的格式回答。"
CHOOSE = """\
玩家说：“{words}”
玩家有这些物品：
{names}
挑出玩家要卖的，只回答编号，用逗号分开，例如 1,3,4。
- 说了“除了”“留着”“别卖”“不要”的，就是不卖的，不要挑。
- 说了“只卖”的，就只挑说到的。
- 精华从低级到高级是：{tiers}。名字里没有等级的精华最稀有。
- 一个都不该卖就回答 0。不要写别的话。"""
AMEND = """\
玩家本来要卖这些物品：
{names}
现在玩家又说：“{words}”

听了这句话，还要卖的是哪些？只回答编号，用逗号分开，例如 1,3,4。
- 说了“别卖”“不要”“留着”“去掉”的，就不卖了，其余的还是要卖。
- 说了“只卖”的，就只剩说到的。
- 一个都不卖了就回答 0。不要写别的话。"""
NAME = """\
玩家想把东西换成“{called}”。它在《流放之路》一代英文客户端里叫什么？
只回答这个物品完整的英文名，例如 Chaos Orb。不认识就回答 0。"""


class Trouble(Exception):
    """Why it cannot go on, in words for the player."""


class Missing(Trouble):
    """The same for a single item that cannot be chosen. It can go on with the others."""


class Away(Trouble):
    """The game cannot be seen any more."""


@dataclass(frozen=True)
class Lot:
    """An order that is to be placed: so many pieces of an item, and what they are to bring together."""

    name: str
    pieces: int
    price: int
    gold: int = 0
    # Nobody takes all of them at this price now, so a part of them waits for a buyer.
    waits: bool = False


@dataclass
class Plan:
    """What the player is asked to agree to."""

    # The request it was made for, and the item that is wanted.
    wish: Wish
    get: str
    lots: list[Lot] = field(default_factory=list)
    # The items that are not worth a single piece of the wanted one, those that nobody takes now, and those whose price
    # could not be read.
    cheap: list[str] = field(default_factory=list)
    unwanted: list[str] = field(default_factory=list)
    unclear: list[str] = field(default_factory=list)
    # How the words of the player were taken, if more than one thing could be meant.
    remark: str = ""
    made: float = field(default_factory=time.monotonic)

    @property
    def fresh(self) -> bool:
        return time.monotonic() - self.made < PLAN_SECONDS

    def again(self, change: Wish | None = None) -> Wish:
        """The request for what is left of it, with what the words of the player change about the amounts and the wanted
        item. Nothing is sold a second time without asking."""
        items = [lot.name for lot in self.lots]
        wish = self.wish._replace(
            kinds=(),
            essences=(),
            without=(),
            valuable=False,
            rest="",
            get=self.get,
            called="",
            at_once=False,
        )
        # A number can mean something else if not all of the words are known.
        known = change if change and not change.rest else Wish("sell", "")
        if known.amount or known.keep or known.half or known.enough:
            wish = wish._replace(
                amount=known.amount,
                keep=known.keep,
                half=known.half,
                enough=known.enough,
            )
        if known.least or known.any_price:
            wish = wish._replace(least=known.least, any_price=known.any_price)
            items += self.cheap
        if change and (change.get or change.called):
            wish = wish._replace(get=change.get, called=change.called)
        return wish._replace(items=tuple(items))

    def changed_by(self, wish: Wish | None, words: str) -> bool:
        """Whether the words change this plan and are no request of their own. `wish` is what they would ask for
        then."""
        amends = wishes.amends(words)
        if wish is None:
            return amends or wishes.limits(words)
        if wish.what != "sell":
            return False
        if wish.items or wish.kinds:
            # "不换精华了，把圣甲虫换成混沌石" is a request, and "只卖破空精华" is not.
            return amends and self.sells(wish) and not wishes.whole(words)
        return amends or wishes.names_nothing(wish)

    def sells(self, wish: Wish) -> bool:
        """Whether a request is about what is in the plan already."""
        return any(wish.means(lot.name) for lot in self.lots)

    def join(self, other: Plan) -> None:
        """Takes in what another plan has. What matters most is done first."""
        names = {lot.name for lot in self.lots}
        self.lots += [
            lot
            for lot in other.lots
            if lot.name not in names and not wishes.stays(lot.name, self.wish.without)
        ]
        self.lots.sort(key=lambda lot: lot.price, reverse=True)
        self.made = min(self.made, other.made)

    def __str__(self) -> str:
        """The plan as it is read aloud."""
        get = wishes.spoken(self.get)
        lots = sorted(self.lots, key=lambda lot: lot.price, reverse=True)
        if not lots:
            text = f"看了一遍，没有值得换成{get}的。"
        elif len(lots) <= 2:
            text = "，".join(
                f"{lot.pieces} 个 {wishes.spoken(lot.name)} 能换 {lot.price} 个{get}"
                for lot in lots
            )
            text += "。"
        else:
            pieces, price = sum(lot.pieces for lot in lots), sum(
                lot.price for lot in lots
            )
            best = lots[0]
            text = (
                f"{len(lots)} 种一共 {pieces} 个，能换 {price} 个{get}。最值钱的是 "
                f"{wishes.spoken(best.name)}，{best.pieces} 个换 {best.price} 个。"
            )
        if waits := sum(lot.waits for lot in lots):
            text += f"其中 {waits} 种现在收的人少，要挂着等人买。"
        text += self.left_out
        if gold := sum(lot.gold for lot in lots):
            text += f"要 {_gold(gold)}金币。"
        return text + self.remark

    @property
    def left_out(self) -> str:
        """What stays although it was meant."""
        text = ""
        if self.cheap:
            text += f"有 {len(self.cheap)} 种太便宜，留着不动。"
        if self.unwanted:
            text += f"有 {len(self.unwanted)} 种现在没人收，也不动。"
        if self.unclear:
            text += f"有 {len(self.unclear)} 种没看清价钱，也不动。"
        return text


def _gold(number: int) -> str:
    return f"{number / 10000:.1f} 万" if number >= 10000 else f"{number} "


def chat_button(image: Image.Image) -> Point | None:
    """Where the open chat is closed, in a picture of the window. None if it is shut."""
    return scene.chat_button(scene.words_of(image), image.size)


class Hands:
    """The mouse, the keyboard and the pictures of the game's window. Points are shares of it, from 0 to 1.

    `desktop` is companion.macos.
    """

    def __init__(self, desktop, process: int) -> None:
        self.desktop, self.process = desktop, process
        self.frame = 0.0, 0.0, 1.0, 1.0
        # The last picture, as it came from the screen, and where the pointer was.
        self.jpeg, self.pointer = b"", (0.0, 0.0)
        # Whether somebody has made sure that the chat is shut.
        self.chat_shut = False

    def check(self) -> None:
        if self.desktop.front_app()[0] != self.process:
            raise Away("游戏不在最前面了，我先停下来。")

    async def look(self) -> Image.Image:
        self.check()
        for tries in range(1, TRIES + 1):
            try:
                # The cursor would hide a part of what is to be read.
                picture = await asyncio.to_thread(
                    self.desktop.capture, self.process, False
                )
                break
            except Exception as error:
                if tries == TRIES:
                    raise Away("截不到游戏画面，我先停下来。") from error
        self.jpeg, self.frame = picture.jpeg, picture.frame
        self.pointer = picture.pointer
        return await asyncio.to_thread(
            lambda: Image.open(io.BytesIO(picture.jpeg)).convert("RGB")
        )

    async def glance(self) -> Image.Image:
        """The window as it is now, for whoever looks many times a second. It is not kept in `jpeg`."""
        self.check()
        try:
            seen = await asyncio.to_thread(self.desktop.view, self.process)
        except Exception as error:
            # The game shows nothing while it loads.
            raise Away("截不到游戏画面，我先停下来。") from error
        self.frame, self.pointer = seen.frame, seen.pointer
        return seen.image

    def on_screen(self, at: Point) -> Point:
        if not all(0 < share < 1 for share in at):
            raise Trouble("要点的地方不在游戏窗口里，我先停下来。")
        left, top, width, height = self.frame
        return left + at[0] * width, top + at[1] * height

    async def click(
        self,
        at: Point,
        *modifiers: str,
        right: bool = False,
        double: bool = False,
        hover: bool = True,
    ) -> None:
        self.check()
        await control.click_at(
            *self.on_screen(at),
            right=right,
            double=double,
            modifiers=modifiers,
            hover=hover,
        )

    async def click_each(self, spots: Sequence[Point], *modifiers: str) -> None:
        """Clicks on one place after the other, with the modifiers down all the while."""
        await control.click_each(map(self.on_screen, spots), modifiers, self.check)

    def move(self, at: Point, aside: int = 0) -> None:
        """Moves the pointer to a place, or so many points beside it."""
        self.check()
        x, y = self.on_screen(at)
        control.move_pointer(x + aside, y)

    async def press(self, key: str) -> None:
        self.check()
        await control.press_key(key)

    async def write(self, text: str) -> None:
        """Types with the keys themselves, as the game expects of a player."""
        control.letters_only()
        for character in text.lower():
            await self.press("space" if character == " " else character)
            await asyncio.sleep(GAP)

    async def scroll(self, at: Point, pixels: int) -> None:
        self.move(at)
        await asyncio.sleep(control.HOVER_S)
        control.scroll_by(pixels)
        await asyncio.sleep(control.SETTLE_SECONDS)


class Trader:
    """Does what the player asks for at the exchange. The plan stays until the player has agreed to it or not."""

    def __init__(
        self,
        desktop,
        consult: Callable[[str, str], Awaitable[str]],
        show: Callable[[str], None],
        note: Callable[[str], None],
        walk_to: Callable[[str], Awaitable[None]] | None = None,
    ) -> None:
        # `consult` asks the model a question under some rules. `show` is a caption, and `note` writes the log.
        self.desktop, self.consult, self.show, self.note = desktop, consult, show, note
        # Walks to the stash and opens it, or to where Faustus can be seen, by the name of the landmark. It raises
        # Trouble if that is not found.
        self.walk_to = walk_to
        self.hands = Hands(desktop, 0)
        self.plan: Plan | None = None
        # The last request, as long as there is nothing to show for it.
        self.wish: Wish | None = None
        # What the last orders have brought, and whether the player knows that it can be put away with a word.
        self.got, self.offered_to_stash = "", False
        # Whether the character is where neither Faustus nor the stash can be.
        self.in_the_wild: Callable[[], bool] = lambda: False
        # Until when a mere "yes" is meant for the exchange. No longer once something else was talked about.
        self.attentive = 0.0
        # Whether the plan is the last thing that was said about the exchange, so that a yes is meant for it.
        self.told = False
        # The exchange as it was seen last, for which of its boxes the list of items is open, and how that looked for
        # each of them when it was opened first.
        self.near: Exchange | None = None
        self.side = ""
        self.lists: dict[str, Choices] = {}
        # Where the exchange was then.
        self.base: Place | None = None
        # How many the player has of some items, as the list says. A digit can be missing.
        self.counts: dict[str, int] = {}
        # Where the list shows them, if it does.
        self.beside: Beside | None = None
        # How much of the place where the pointer rests is covered if nothing hangs on it, and how much was so last.
        self.bare = self.covered = 0.0
        # Whether letters arrive in the search field. An input method can keep them for itself.
        self.can_search = True
        # The tabs of the stash that were opened for a request.
        self.turned: list[str] = []

    def attach(self, process: int) -> None:
        """Gets ready to look at the window of a process. Nothing is clicked yet."""
        self.hands, self.can_search = Hands(self.desktop, process), True

    async def answer(
        self, words: str, process: int, begin: Callable[[], None]
    ) -> str | None:
        """Does what the words ask for, and gives what to say then. None if they are about something else.

        `begin` is called before the first click.
        """
        self.attach(process)
        if wishes.turns(words):
            # "换到通货那一页" is about the stash, also if a plan waits.
            self.attentive = 0.0
            return None
        plan = self.plan if self.plan and self.plan.lots else None
        last = self.wish or (plan.again() if plan else None)
        about = time.monotonic() < self.attentive or wishes.orders(words)
        agreed = wishes.answer(words) if last and about else None
        if agreed is False:
            self.plan = self.wish = None
            return "好，不换了。"
        stale = bool(agreed and plan and not plan.fresh)
        if stale or agreed and not plan or last and about and wishes.again(words):
            wish, agreed = last, None
        else:
            amends = wishes.amends(words) or wishes.limits(words)
            amends = bool(plan and about and amends)
            wish = None if agreed else await self.heard(words, amends)
        changes = bool(plan and about and wish is not last) and not agreed
        changes = changes and plan.changed_by(wish, words)
        if not (agreed or wish or changes):
            self.attentive = 0.0
            return NO_PLAN if not last and wishes.places(words) else None
        if agreed and not self.told:
            return self.asking()
        if wish and wish.plans and wishes.names_nothing(wish) and not changes:
            # Nobody has to walk to Faustus for that.
            self.wish, self.attentive = wish, time.monotonic() + PLAN_SECONDS
            get = wish.called or wishes.spoken(wish.get or wishes.CHAOS)
            return FOR_WHAT.format(get=get)
        if not await asyncio.to_thread(ocr.ready):
            self.note(ocr.MISSING)
            return UNREADABLE
        try:
            async with asyncio.timeout(MOST_SECONDS):
                more = None
                if changes:
                    change = wishes.change(words) or Wish("sell", words, rest=words)
                    if change.without or not wishes.names_nothing(change):
                        await self.amend(plan, change)
                    if not plan.lots:
                        return NOTHING_LEFT
                    wish = plan.again(change)
                    if wish == plan.again():
                        return self.asking()
                elif plan and plan.fresh and wishes.adds(words):
                    more = plan
                begin()
                if agreed:
                    return await self.carry_out(plan)
                if not wish.plans:
                    self.told = False
                elif not more:
                    # If something is added to a plan, it stays in any case.
                    self.plan = None
                self.wish = wish
                said = await self.do(wish, more)
                self.wish = None
                return f"{STALE if stale else ''}{said}"
        except (Trouble, TimeoutError) as trouble:
            said = str(trouble) if isinstance(trouble, Trouble) else TOO_LONG
            self.note(f"停下来了：{said} 最后的画面：{self.keep()}")
            return said
        finally:
            self.attentive = time.monotonic() + PLAN_SECONDS

    async def heard(self, words: str, amends: bool) -> Wish | None:
        """What the words want from the exchange. If they can also change a plan, only a whole request counts."""
        wish = wishes.hear(words)
        if self.wish and wishes.names_nothing(self.wish):
            # "要拿什么换混沌石？" can be answered with a few words, but not with any.
            some = None if wish else wishes.change(words)
            if some and some.what == "sell" and (some.items or some.kinds):
                wish = some
            if wish and wish.what == "sell" and not (wish.get or wish.called):
                known = {
                    name: getattr(self.wish, name)
                    for name in ("get", "called", "enough", "at_once")
                }
                wish = wish._replace(text=words, **known)
        if wish or amends:
            return wish
        # Without a word about Faustus, a question for a price is only meant for the exchange if that is open.
        wish = wishes.hear(words, open_already=True)
        if wish is None or not await asyncio.to_thread(ocr.ready):
            return None
        try:
            found = await asyncio.to_thread(self.window, await self.hands.look())
        except Trouble:
            return None
        return wish if found else None

    async def do(self, wish: Wish, more: Plan | None = None) -> str:
        """Does what is wanted, or tells what it would bring, together with what another plan has."""
        if wish.what == "open":
            await self.open()
            return "交易所打开了。"
        if wish.what == "collect":
            return await self.fetch()
        if not wish.plans:
            return await self.rates(wish)
        # The sale is built on this module.
        from companion import sale

        if sale.direct(wish) and not more:
            return await sale.Sale(self, wish).run()
        self.plan = await self.quotes(wish)
        if more and more.get == self.plan.get:
            self.plan.join(more)
        # From here on there is a plan to go on with.
        self.wish = None
        if wish.at_once and wish.what == "sell" and self.plan.lots:
            if wish.sure:
                self.told, plan = True, self.plan
                return await self.carry_out(plan) + plan.left_out + plan.remark
            self.plan.remark += NOT_SURE
        return self.asking()

    def asking(self) -> str:
        """The plan, and what the player can say to it."""
        self.told = True
        return f"{self.plan}{CONFIRM if self.plan.lots else ''}"

    def keep(self) -> Path:
        """Saves the last picture for whoever looks for the reason."""
        path = FOLDER / f"{datetime.now():%m%d-%H%M%S}.jpg"
        if self.hands.jpeg:
            FOLDER.mkdir(parents=True, exist_ok=True)
            path.write_bytes(self.hands.jpeg)
        return path

    # ---- Looking

    async def until(
        self, see: Callable[[Image.Image], T | None], seconds: float | None = None
    ) -> T | None:
        """Looks again and again, until `see` finds something in a picture."""
        seconds = SOON if seconds is None else seconds
        deadline, looks = time.monotonic() + seconds, 0
        while True:
            image = await self.hands.look()
            if found := await asyncio.to_thread(see, image):
                return found
            looks += 1
            if time.monotonic() > deadline and looks >= FEWEST_LOOKS:
                return None
            await asyncio.sleep(PAUSE)

    async def settled(
        self,
        read: Callable[[Image.Image], T | None],
        fits: Callable[[T], bool] = lambda found: True,
        seconds: float | None = None,
    ) -> T | None:
        """What `read` finds, as soon as two pictures show the same and it is as it should be.

        What it gives tells with `like` whether another one shows the same.
        """
        last = None

        def see(image: Image.Image) -> T | None:
            nonlocal last
            before, last = last, read(image)
            steady = before is not None and last is not None and last.like(before)
            return last if steady and fits(last) else None

        found = await self.until(see, seconds)
        self.note(f"{'看到' if found else '没等到要的样子，最后看到'} {last}")
        return found

    def window(self, image: Image.Image) -> Exchange | None:
        return exchange.read(image, self.near.place if self.near else None)

    async def ready(
        self, fits: Callable[[Exchange], bool] = lambda found: True
    ) -> Exchange | None:
        """The open exchange, as soon as it is as it should be."""
        if found := await self.settled(self.window, fits):
            self.near = found
        return found

    def park(self) -> None:
        """Moves the pointer to where it hides nothing."""
        self.hands.move(self.near.place.at(exchange.PARKED))

    # ---- The way there

    async def open(self) -> None:
        """Opens the exchange, if it is not open."""
        if await self.is_open():
            self.park()
            return
        self.show("去找浮士德……")
        async for at, *modifiers in self.ways():
            await self.hands.click(at, *modifiers)
            if await self.arrive():
                self.park()
                return
        raise Trouble(NOT_FOUND)

    async def is_open(self) -> bool:
        """Whether the exchange is open. The list of items in front of it is closed."""
        image = await self.hands.look()
        self.near = await asyncio.to_thread(self.window, image)
        if self.near is None:
            if listed := await asyncio.to_thread(exchange.choices, image):
                await self.hands.click(listed.place.at(exchange.LIST_CLOSE))
                self.near = await self.until(exchange.read)
        return self.near is not None

    async def arrive(self) -> bool:
        """Waits until the exchange opens. If a conversation begins instead, it is chosen there."""

        def see(image: Image.Image) -> Exchange | Point | None:
            return exchange.read(image) or exchange.outside(image).option

        for _ in range(TRIES + 1):
            found = await self.until(see, WALK)
            if isinstance(found, Exchange):
                self.near = found
                self.note(f"交易所开了：{found}")
                return True
            if found is None:
                break
            await self.hands.click(found)
        return False

    async def ways(self) -> AsyncIterator[tuple]:
        """Where to click to get to Faustus and with which keys held, one way after the other.

        Each is looked for when it is its turn, because the character can have walked since the last one.
        """
        away = self.walk_to is not None and self.in_the_wild()
        for step in ("walk",) if away else ("look", "uncover", "walk"):
            if step == "uncover":
                # Windows such as the stash can hide Faustus.
                await self.hands.press("space")
                await asyncio.sleep(control.SETTLE_SECONDS)
            elif step == "walk":
                if self.walk_to is None:
                    break
                await self.let_go()
                await self.walk_to(landmarks.FAUSTUS)
            # A click on the name over the head does as well as one on the body.
            for lower in (0, BODY):
                name, option, _ = await self.until(exchange.outside)
                self.note(f"浮士德的名字：{name}，对话选项：{option}")
                if option:
                    yield (option,)
                elif name:
                    yield (name[0], name[1] + lower), "ctrl"
                else:
                    break
            for lower, *modifiers in ((BODY, "ctrl"), (0, "ctrl", "alt")):
                name = await self.labelled(lambda image: exchange.outside(image).name)
                self.note(f"按住 Alt 看到浮士德的名字：{name}")
                if not name:
                    break
                yield (name[0], name[1] + lower), *modifiers
            for match in await asyncio.to_thread(landmarks.match_all, self.hands.jpeg):
                if match.landmark.name == landmarks.FAUSTUS:
                    yield match.at, "ctrl"

    async def labelled(self, see: Callable[[Image.Image], T | None]) -> T | None:
        """What `see` finds while the key is held that shows the names of everything."""
        self.hands.check()
        control.key_down("alt")
        try:
            await asyncio.sleep(control.SETTLE_SECONDS)
            return await self.until(see, NAMES_SHOWN)
        finally:
            control.key_up("alt")

    async def show_tab(self, kind: str) -> bool:
        """Lets the game show the tabs of the stash with the items of a kind, and comes back to the exchange. False if
        there are none.

        The exchange only counts what the game has shown since the character came into the area.
        """
        # The desk is built on this module.
        from companion.desk import Desk

        turned = await Desk(self).show_tabs(kind)
        self.turned += turned
        return bool(turned)

    def nothing(self, kinds: Sequence[str], other: str) -> Trouble:
        """That there is nothing to be exchanged, and what can be done about it."""
        kind = "、".join(kinds) or other
        if self.turned:
            tabs = "、".join(f"“{name}”" for name in dict.fromkeys(self.turned))
            return Trouble(NOTHING_THERE.format(tabs=tabs, kind=kind))
        return Trouble(NOTHING.format(kind=kind))

    # ---- The list of items

    @property
    def open_list(self) -> Choices:
        """The list that is open, where it was found."""
        return self.lists[self.side]

    async def unfold(self, side: str) -> None:
        """Opens the list of items for one of the two boxes."""
        for tries in range(TRIES + 1):
            if tries:
                # The list can be open after all.
                before = self.near.names
                await self.open()
                await self.free_pointer(self.near.names != before or tries == TRIES)
            if await self.opens(side):
                return
        raise Trouble("物品列表没打开，我先停下来。")

    async def opens(self, side: str) -> bool:
        """Clicks on one of the two boxes. False if its list does not open."""
        place = self.near.place
        if self.base is None or not self.base.near(place):
            # The lists are where they were only as long as the exchange is. It makes room for the inventory.
            self.lists.clear()
        self.base, known = place, self.lists.get(side)

        def see(image: Image.Image) -> Choices | None:
            if known:
                return known if exchange.unfolded(image, known) else None
            return exchange.choices(image)

        await self.hands.click(place.at(exchange.CHOOSE[side]))
        self.hands.move((known.place if known else place).at(exchange.LIST_PARKED))
        found = await self.until(see)
        if known and not found:
            # It can be elsewhere now.
            found = await self.until(exchange.choices, 0)
        if found:
            self.side, self.lists[side] = side, found
        return bool(found)

    async def free_pointer(self, sure: bool = False) -> None:
        """Puts what hangs on the pointer into the inventory. If nobody is `sure` that something does, looks first.

        A click on one of the two boxes chooses it, and no list opens. A click into the world would drop it there.
        """
        if not sure:
            self.park()
            await asyncio.sleep(control.SETTLE_SECONDS)
            if not await asyncio.to_thread(self.hangs, await self.hands.look()):
                return
        self.note(f"鼠标上拿着东西：{self.near}，画面：{self.keep()}")
        async with self.unpacked() as bag:
            if not bag or not bag.bag_free:
                raise Trouble(CARRIED)
            if not await self.put_down(bag):
                # It is something else. From now on it counts as nothing.
                self.bare = max(self.bare, self.covered)

    async def let_go(self) -> None:
        """Puts what hangs on the pointer into the inventory, before the character walks somewhere."""
        async with self.unpacked() as bag:
            if bag and bag.bag_free:
                await self.put_down(bag)

    async def put_down(self, bag: Panels) -> bool:
        """Puts what hangs on the pointer into a free cell of the open inventory. False if nothing does.

        With something on the pointer, the cell below it looks filled. Without, a click could pick up what lies there.
        """
        at = bag.roomiest()
        found = await self.bag(at)
        held = found is not None and found.item(at) is not None
        self.note(f"鼠标上{'有东西，放进背包' if held else '没有东西'}")
        if held:
            await self.hands.click(bag.room())
        return held

    def hangs(self, image: Image.Image) -> bool:
        """Whether something seems to hang on the pointer while it is parked."""
        self.covered = exchange.covered(image, self.near)
        return self.covered > self.bare + exchange.HANGS

    # ---- The inventory

    async def shut_chat(self) -> bool:
        """Closes the chat, which covers a part of the inventory and keeps all keys. False if it was not open.

        What stands in its input line is deleted first, so that it is never sent together with a command.
        """
        for tries in range(TRIES + 1):
            image = await self.hands.look()
            button = await asyncio.to_thread(chat_button, image)
            if button is None:
                self.hands.chat_shut = True
                return tries > 0
            if tries == TRIES:
                break
            self.note("聊天框开着，清空输入框，把它关掉")
            if freed := control.release_left_over():
                # With alt down, a click that should move an item writes its name into the chat.
                self.note(f"有键没松开，现在松开了：{'、'.join(freed)}")
            for key in control.EMPTIES:
                await self.hands.press(key)
            await self.hands.click(button)
            await asyncio.sleep(control.SETTLE_SECONDS)
        raise Trouble(CHAT_OPEN)

    async def bag(self, pointer: Point = ASIDE) -> Panels | None:
        """The filled and the free cells of the inventory, with the pointer at a place. None if it is closed."""
        if not self.hands.chat_shut:
            await self.shut_chat()
        self.hands.move(pointer)
        await asyncio.sleep(control.SETTLE_SECONDS)
        await self.hands.look()
        # The cursor is not in the pictures, so it hides nothing.
        found = await asyncio.to_thread(
            panels.read, self.hands.jpeg, self.hands.frame[3], ASIDE
        )
        return None if found.bag is None else found

    @contextlib.asynccontextmanager
    async def unpacked(self) -> AsyncIterator[Panels | None]:
        """Opens the inventory beside the exchange for a while. Gives None if it cannot be seen."""
        bag = await self.bag()
        if closed := bag is None:
            await self.hands.press(INVENTORY_KEY)
            bag = await self.bag()
        yield bag
        if closed:
            await self.hands.press(INVENTORY_KEY)
            await asyncio.sleep(control.SETTLE_SECONDS)
        # The exchange makes room for the inventory, and moves back.
        if self.near and not await self.ready():
            await self.open()

    async def listed(self) -> Choices:
        """What the open list shows."""
        self.hands.move(self.open_list.place.at(exchange.LIST_PARKED))
        found = await self.settled(
            lambda image: exchange.choices(image, self.open_list), seconds=SOON * 2
        )
        if found is None:
            raise Trouble("物品列表看不清，我先停下来。")
        if not found.place.near(self.open_list.place):
            self.lists[self.side] = found
        self.beside = found.beside or self.beside
        return found

    async def whole(self) -> Choices:
        """What the open list shows without a word in its search field. The last one can still be there."""
        listed = await self.listed()
        for _ in range(TRIES):
            if not listed.typed:
                break
            await self.unsearch()
            listed = await self.listed()
        return listed

    async def tab(self, listed: Choices, name: str) -> Choices:
        """Chooses one of the categories on the left, if it is there."""
        if name not in listed.categories:
            return listed
        await self.hands.click(listed.categories[name])
        return await self.listed()

    async def search(self, word: str) -> bool:
        """Filters the list by a word. False if the word does not arrive in the search field."""
        if not self.can_search:
            return False
        kept = 0
        for _ in range(TRIES):
            if not await self.unsearch(kept):
                break
            await self.hands.write(word)
            self.hands.move(self.open_list.place.at(exchange.LIST_PARKED))
            field = await self.until(
                lambda image: exchange.arrived(image, self.open_list, word)
            )
            if field:
                self.lists[self.side] = self.open_list._replace(field=field)
                return True
            kept = len(word)
        self.note(f"搜索框里没打进 {word}")
        self.can_search = False
        if kept:
            await self.unsearch(kept)
        return False

    async def unsearch(self, kept: int = 0) -> bool:
        """Clears the search field. The caret stays in it. False if it does not get there, because then every letter
        would be a key of the game, and some of them open other windows.

        An input method can have kept so many letters, which it would put into the next field.
        """
        image, listed = await self.hands.look(), self.open_list
        shown = await asyncio.to_thread(exchange.typed, image, listed.field)
        await self.hands.click(listed.field.at(exchange.SEARCH))
        if not await self.until(
            lambda image: exchange.has_caret(image, listed.place), seconds=CARET
        ):
            self.note(f"点了搜索框，光标没进去：{listed.place}，{listed.field}")
            return False
        if signs := max(len(shown), kept):
            await self.hands.press("end")
            for _ in range(signs + 1):
                await self.hands.press("backspace")
        return True

    async def pages(self, listed: Choices) -> AsyncIterator[Choices]:
        """The pages of the list down to its end. How far the game moves it at once is found out on the way."""
        yield listed
        pixels, factors = SCROLL, (1, 4, 16)
        for _ in range(MOST_SCROLLS):
            if not listed.full:
                return
            middle = listed.entries[len(listed.entries) // 2].at
            known = listed.entries
            for factor in factors:
                await self.hands.scroll(middle, factor * pixels)
                after = await self.listed()
                if not after.like(listed):
                    break
            else:
                # The end, or the list cannot be moved.
                return
            left = sum(1 for one in known if _matched(one, after.entries))
            new = sum(1 for one in after.entries if not _matched(one, known))
            # By now it is known how far the list moves, and one of them can be lost.
            factors = (1, 2)
            if not left:
                # Rows were left out. Back, and then less far.
                await self.hands.scroll(middle, -factor * pixels)
                pixels = max(1, factor * pixels // 3)
                continue
            pixels *= factor
            if 3 * new < len(known):
                # Most of it was there before.
                pixels *= 2
            listed = after
            yield listed

    async def pair(self, want: str, have: str) -> None:
        """Puts two items into the boxes. What is taken out of an order can change what is in them, and so can a list
        that does not open."""
        for _ in range(TRIES):
            sides = [(WANT, want), (HAVE, have)]
            now = self.near.names
            if same(now[HAVE], want) and not same(now[WANT], have):
                # As long as it is on the other side, it cannot be chosen.
                sides.reverse()
            for side, name in sides:
                await self.choose(side, name)
            if all(same(self.near.names[side], name) for side, name in sides):
                return
        raise Missing(f"没能选上 {wishes.spoken(want)}，我先停下来。")

    async def choose(self, side: str, name: str) -> None:
        """Puts an item into one of the two boxes."""

        def chosen(found: Exchange) -> bool:
            return same(found.names[side], name)

        if chosen(self.near):
            return
        other = WANT if side == HAVE else HAVE
        if same(self.near.names[other], name):
            # Nothing can be exchanged for itself.
            taken = name, self.near.names[side]
            free = (one for one in USUAL if not any(same(one, it) for it in taken))
            await self.choose(other, next(free))
        for _ in range(TRIES):
            entry = await self.entry(side, name)
            if entry is None:
                raise Missing(f"列表里没找到 {wishes.spoken(name)}，我先停下来。")
            if entry.count:
                self.counts[name] = entry.count
            await self.hands.click(entry.at)
            self.park()
            if await self.ready(chosen):
                return
            # The list is still open, or something else was chosen.
            await self.open()
            if chosen(self.near):
                return
        raise Missing(f"没能选上 {wishes.spoken(name)}，我先停下来。")

    async def entry(self, side: str, name: str) -> Entry | None:
        """Where an item stands in the list for one of the boxes, which stays open."""
        await self.unfold(side)
        words = re.findall("[A-Za-z]+", name)
        rare = [word for word in words if word.lower() not in COMMON]
        if await self.search(max(rare or words, key=len)):
            # The name can be misread once.
            for _ in range(TRIES):
                if found := (await self.listed()).find(name):
                    return found
        # Page by page, beginning where there are the fewest of them.
        likely = [exchange.OWNED] * (side == HAVE)
        likely += [
            category
            for kind, (*_, category) in wishes.KINDS.items()
            if wishes.belongs(name, kind)
        ]
        likely += ["currency"] * (name in wishes.ITEMS) + ["all"]
        listed = await self.whole()
        for category in likely:
            if category in listed.categories:
                async for page in self.pages(await self.tab(listed, category)):
                    if found := page.find(name):
                        return found
        return listed.find(name)

    async def survey(self, kind: str, essences: Sequence[Essences]) -> list[str]:
        """What the player has of a kind, or everything they have. How many there are is kept in `counts`."""
        self.show("看看有哪些能换……")
        await self.unfold(HAVE)
        listed = await self.whole()
        owned = exchange.OWNED in listed.categories
        if not (owned or kind):
            raise Trouble("要换的是哪一类？请说精华、圣甲虫、化石这样的名字。")
        listed = await self.tab(listed, exchange.OWNED if owned else "all")
        names: dict[str, int] = {}
        async for page in self.shelves(listed, kind, essences):
            fits = [
                entry
                for entry in page.entries
                if not kind or wishes.fits(entry.name, kind, essences)
            ]
            image = await self.hands.look()
            for entry in await asyncio.to_thread(
                exchange.counted, image, fits, self.open_list.place, self.beside
            ):
                # The next page can begin with rows of this one.
                name = next((one for one in names if same(one, entry.name)), None)
                if name is None:
                    name = wishes.known(entry.name)
                if names.get(name) is None:
                    names[name] = entry.count
        self.note(f"列表里有：{names}")
        self.note(f"数字在图标旁的位置：{self.beside}")
        await self.hands.click(self.open_list.place.at(exchange.LIST_CLOSE))
        if not await self.ready():
            await self.open()
        # The list has everything there is, and a number where the player has some of it. What could not be read may be
        # there or not, so it comes last.
        found = sorted(
            (name for name, count in names.items() if count != 0),
            key=lambda name: names[name] is None,
        )
        self.counts.update({name: names[name] or 0 for name in found})
        return found

    async def shelves(
        self, listed: Choices, kind: str, essences: Sequence[Essences]
    ) -> AsyncIterator[Choices]:
        """The pages on which the items of a kind are, as few as possible. `listed` is the first page of everything."""
        starts, owned = [listed], exchange.OWNED in listed.categories
        if kind and (listed.full or not owned):
            _, word, category = wishes.KINDS[kind]
            if not await self.search(word):
                starts = [listed if owned else await self.tab(listed, category)]
            else:
                starts = [await self.listed()]
                if starts[0].full and essences:
                    # All of a tier fit on one page, and so do all of a mood.
                    starts = wishes.distinctive(essences) or starts
        for start in starts:
            if isinstance(start, str):
                if not await self.search(start):
                    continue
                start = await self.listed()
            async for page in self.pages(start):
                yield page

    # ---- Amounts and prices

    async def erase(self, side: str, double: bool = False) -> None:
        """Clears the field of an amount. The caret stays in it."""
        shown, state = self.near.amounts[side]
        signs = MOST_SIGNS if state and shown is None else len(f"{shown or 0:,}") + 1
        await self.hands.click(self.near.place.at(exchange.FIELDS[side]), double=double)
        await self.hands.press("end")
        for _ in range(signs):
            await self.hands.press("backspace")

    async def clear(self) -> None:
        """Makes the game fill in the wanted amount, which it only does if nothing was typed there."""
        if self.near.amounts[WANT].state not in (FILLED, ""):
            await self.erase(WANT)
            # The game fills nothing in before something else is typed, even if the other amount is right already.
            given = self.near.amounts[HAVE].number
            amounts = {WANT: Amount(None, ""), HAVE: Amount(given, "")}
            self.near = self.near._replace(amounts=amounts)

    async def fill(self, side: str, number: int) -> Exchange:
        """Types an amount, and gives what the window shows then."""

        def entered(found: Exchange) -> bool:
            amount = found.amounts[side]
            return amount.number == number and amount.state in (TYPED, SHORT)

        for tries in range(TRIES):
            if entered(self.near):
                return self.near
            await self.erase(side, double=tries > 0)
            await self.hands.write(str(number))
            # The game only locks the typed number, updates the other amount and colours an over-typed one red after
            # a click elsewhere in the window.
            await self.hands.click(self.near.place.at(exchange.PARKED))
            await asyncio.sleep(COLOR_PAUSE)
            if found := await self.ready(entered):
                return found
        raise Trouble(f"数量 {number} 没能输进去，我先停下来。")

    async def most(self, hint: int | None) -> int:
        """How many pieces the player has, which the field shows then. `hint` is what the list says, 0 if there may be
        none, or None."""
        # The number lies between these two, and the second one is too many.
        least, more = 0, 0
        guess = GUESS if hint is None else hint + 1
        while not more or more - least > 1:
            amount = (await self.fill(HAVE, guess)).amounts[HAVE]
            if amount.state == SHORT:
                more = guess
            else:
                least = guess
            if least > MOST_PIECES:
                raise Trouble("数不出有多少个，我先停下来。")
            if not more:
                guess = max(GUESS, 4 * least)
            elif hint and least < hint < more:
                guess = hint
            else:
                guess = (least + more) // 2
        if least:
            await self.fill(HAVE, least)
        return least

    async def pieces(self, name: str, wish: Wish) -> int:
        """How many pieces are to be given. The field shows that number, unless it is 0."""
        if wish.amount and not wish.keep:
            amount = (await self.fill(HAVE, wish.amount)).amounts[HAVE]
            if amount.state != SHORT:
                return wish.amount
        number = self.counts[name] = await self.most(self.counts.get(name))
        part = (number + 1) // 2 if wish.half else number
        part = max(0, part - wish.keep)
        if 0 < part < number:
            await self.fill(HAVE, part)
        return part

    async def offered(self, pieces: int) -> int | None:
        """How many of the wanted item the game fills in for so many pieces. None if the ratio does not agree with
        it."""

        def priced(found: Exchange) -> bool:
            give, get = found.amounts[HAVE].number, found.amounts[WANT].number
            return give == pieces and exchange.agrees(found.market, pieces, get or 0)

        found = await self.ready(priced)
        return found.amounts[WANT].number or 0 if found else None

    async def offers(self, price: float) -> list[Offer]:
        """What other players offer. `price` is about how much one piece brings."""
        found = self.near
        listed: list[Offer] = []
        for spot in exchange.RATIO_SPOTS:
            self.hands.move(found.place.at(spot))
            listed = await self.until(
                lambda image: exchange.offers(image, found, price), seconds=0
            )
            if listed:
                break
        self.park()
        self.note(
            f"别人的出价：{[(round(price, 3), stock) for price, stock in listed or ()]}"
        )
        return listed or []

    async def quote(
        self, name: str, get: str, wish: Wish, enough: int = 0
    ) -> Lot | str:
        """What can be had for the pieces of an item, or for so many of them that they bring `enough`. If there is no
        lot to make of it, "none", "unwanted", "cheap" or "unclear"."""
        await self.pair(get, name)
        await self.clear()
        pieces = await self.pieces(name, wish)
        if not pieces:
            return "none"
        if self.near.unwanted:
            return "unwanted"
        price = await self.offered(pieces)
        if price and 0 < enough < price:
            pieces = math.ceil(enough * pieces / price)
            await self.fill(HAVE, pieces)
            price = await self.offered(pieces)
        if price is None:
            return "unclear"
        each, waits, gold = price / pieces, False, self.near.gold or 0
        if price and not wish.any_price and not wish.at_once:
            # A direct bulk trade takes the game's own ratio, so it skips the market-table quote for every item.
            usual = going_rate(await self.offers(each), pieces) or each
            if fair := math.floor(FAIR * usual * pieces):
                waits = price < fair
                price = max(price, fair)
        if not price or price / pieces < wish.least:
            return "cheap"
        if not waits:
            pieces = await self.trimmed(pieces, price)
        return Lot(name, pieces, price, gold, waits)

    async def trimmed(self, pieces: int, price: int) -> int:
        """The fewest pieces that bring as much. Of 50 pieces at 28 for one, 22 would be given for nothing."""
        ratio = exchange.meant(self.near.market, price / pieces)
        needed = math.ceil(price / ratio - 0.01) if ratio else pieces
        if needed >= pieces:
            return pieces
        await self.fill(HAVE, needed)
        if await self.offered(needed) == price:
            return needed
        await self.fill(HAVE, pieces)
        return pieces

    # ---- What is meant

    async def pick(
        self, words: str, names: Sequence[str], remarks: Sequence[str] = ()
    ) -> list[int]:
        """Lets the model choose from a list what the words mean. Gives the places in the list.

        With `remarks` about each of them, the player was about to sell them all.
        """
        listing = ""
        for number, name in enumerate(names, 1):
            more = [wishes.spoken(name)] * (wishes.spoken(name) != name)
            more += remarks[number - 1 : number]
            beside = "，".join(more)
            listing += f"{number}. {name}" + (f"（{beside}）" if beside else "") + "\n"
        tiers = "、".join(
            f"{tier} {called.split('|')[0]}" for tier, called in wishes.TIERS.items()
        )
        question = (AMEND if remarks else CHOOSE).format(
            words=words, names=listing, tiers=tiers
        )
        reply = THOUGHT.sub("", await self.consult(question, CHOOSE_SYSTEM)).strip()
        self.note(f"模型挑的：{reply[:200]!r}")
        numbers: set[int] = set()
        for first, last in re.findall(r"(\d+)(?:\s*[-~～—至到]\s*(\d+))?", reply):
            numbers.update(range(int(first), min(int(last or first), 999) + 1))
        if not numbers or max(numbers) > len(names):
            raise Trouble(
                "没听懂要换哪些，换个说法再说一次，比如“把尖啸以上的精华换成混沌石”。"
            )
        return [n - 1 for n in sorted(numbers) if n]

    async def wanted(self, wish: Wish) -> str:
        """The English name of the item that is wanted."""
        if not wish.called:
            return wish.get or wishes.CHAOS
        called = wish.called
        reply = await self.consult(NAME.format(called=called), CHOOSE_SYSTEM)
        name = THOUGHT.sub("", reply).strip().strip("。.\"'“”`*")
        self.note(f"模型说 {called} 是 {name!r}")
        if not re.fullmatch(r"[A-Za-z][A-Za-z' ,-]{2,50}", name):
            raise Trouble(f"不知道“{called}”的英文名是什么，请直接说英文名。")
        return name

    async def meant(self, wish: Wish, get: str) -> tuple[list[str], str]:
        """The items a request is about, and a remark about how it was taken."""
        names, found, missing, remark = list(wish.items), [], [], ""
        essences = wishes.valued(wish).essences
        if essences != wish.essences:
            remark = "高价值的精华我按破空和没有等级的算。"
        # Without a kind, everything the player has is looked through.
        for kind in wish.kinds or [""] * (not names):
            some = []
            for look in (True, False):
                some = await self.survey(
                    kind, essences if kind == wishes.ESSENCES else ()
                )
                if some or not (look and await self.show_tab(kind)):
                    break
            found += some
            missing += [kind] * (not some)
        if not names and not found:
            raise self.nothing(wish.kinds, "东西")
        if missing:
            remark += f"没看到能换的{'、'.join(missing)}。"
        found = [
            name
            for name in found
            if not (same(name, get) or wishes.stays(name, wish.without))
        ]
        if found and (wish.rest or not wish.kinds):
            found = [found[place] for place in await self.pick(wish.text, found)]
        elif len(wish.rest) > 1:
            remark += f"“{wish.rest}”我没听懂，没有管它。"
        names = [name for name in names if not same(name, get)] + found
        if not names:
            raise Trouble("按你说的挑下来，没有要换的。")
        if wishes.on_page(wish.text):
            remark += NOT_BY_PAGE
        if len(names) > MOST_KINDS:
            remark += f"种类太多，这次只看了 {MOST_KINDS} 种，换完可以再说一次。"
        return names[:MOST_KINDS], remark

    # ---- What the player can ask for

    async def quotes(self, wish: Wish) -> Plan:
        """Finds out what there is to exchange, and asks for the prices."""
        await self.open()
        get = await self.wanted(wish)
        if wish.valuable and set(wish.kinds) != {wishes.ESSENCES}:
            wish = wish._replace(least=max(1, wish.least))
        plan, least, enough = Plan(wish, get), wish.least, wish.enough
        if least and not same(get, wishes.CHAOS):
            # It was named in Chaos Orbs.
            if not (each := await self.worth(get, wishes.CHAOS)):
                raise Trouble(f"{wishes.spoken(get)}的价钱没看清，我先停下来。")
            least /= each
        if wish.amount and enough:
            # "把 2 个神圣石换成 300 个混沌石" names a price.
            least, enough = max(least, enough / wish.amount), 0
        wish = wish._replace(least=least, enough=enough)
        await self.choose(WANT, get)
        self.turned = []
        names, plan.remark = await self.meant(wish, get)
        looked = False
        for number, name in enumerate(names, 1):
            self.show(f"问价 {number}/{len(names)}：{wishes.spoken(name)}")
            try:
                lot = await self.quote(name, get, wish, enough)
                if lot == "none" and wish.items and not looked:
                    looked = True
                    if await self.show_tab(wishes.kind(name)):
                        lot = await self.quote(name, get, wish, enough)
            except Missing as missing:
                self.note(str(missing))
                lot = "unclear"
                # The list can still be open.
                await self.open()
            self.note(f"{name}：{lot}")
            if isinstance(lot, Lot):
                plan.lots.append(lot)
                if wish.enough and (enough := enough - lot.price) <= 0:
                    break
            elif lot == "cheap":
                plan.cheap.append(name)
            elif lot == "unwanted":
                plan.unwanted.append(name)
            elif lot == "unclear":
                plan.unclear.append(name)
                if len(plan.unclear) > 1 and not (
                    plan.lots or plan.cheap or plan.unwanted
                ):
                    raise Trouble("价钱一种都没看清，我先停下来。")
        if not (plan.lots or plan.cheap or plan.unwanted or plan.unclear):
            raise self.nothing(wish.kinds, "这些东西")
        if plan.lots and enough > 0:
            plan.remark += f"凑不够 {wish.enough} 个。"
        # What matters most is done first.
        plan.lots.sort(key=lambda lot: lot.price, reverse=True)
        plan.remark += "" if self.can_search else SLOW
        plan.made = time.monotonic()
        return plan

    async def amend(self, plan: Plan, change: Wish) -> None:
        """Takes out what the player does not want to give after all."""
        change = wishes.valued(change)
        only = "只" in change.text and not wishes.names_nothing(change)
        # Which of the others are worth a lot, no rule can tell.
        unsure = change.rest or change.valuable and not change.essences
        if not unsure and (only or change.without):
            plan.lots = [
                lot
                for lot in plan.lots
                if not wishes.stays(lot.name, change.without)
                and (not only or change.means(lot.name))
            ]
            return
        kept = await self.pick(
            change.text.removeprefix(wishes.HERE),
            [lot.name for lot in plan.lots],
            [f"{lot.pieces} 个换 {lot.price} 个" for lot in plan.lots],
        )
        plan.lots = [plan.lots[place] for place in kept]

    async def worth(self, name: str, get: str) -> float | None:
        """What one piece of an item brings now."""
        await self.pair(get, name)
        await self.clear()
        # More than the player has can be typed too, and the game still says what it would bring.
        for pieces in (1, 100, 10000):
            await self.fill(HAVE, pieces)
            if price := await self.offered(pieces):
                return exchange.meant(self.near.market, price / pieces)
        return None

    async def rates(self, wish: Wish) -> str:
        """What a single piece of some items brings now."""
        await self.open()
        get = await self.wanted(wish)
        said = []
        for name in wish.items:
            if same(name, get):
                continue
            each = await self.worth(name, get)
            item, wanted = wishes.spoken(name), wishes.spoken(get)
            if not each:
                said.append(f"{item}的价钱没看清")
            elif each >= 1:
                said.append(f"1 个{item}现在能换 {each:.4g} 个{wanted}")
            else:
                said.append(f"{1 / each:.4g} 个{item}现在换 1 个{wanted}")
        if not said:
            raise Trouble("要拿什么换什么？比如“浮士德那里神圣石能换多少混沌石”。")
        return "，".join(said) + "。"

    async def carry_out(self, plan: Plan) -> str:
        """Places the orders of a plan, one after the other, and takes what they bring. What is left of the plan can be
        done later. Gives a report."""
        await self.open()
        listed = _listed(await self.rows())
        placed: list[Lot] = []
        failed: list[str] = []
        lots, trouble, waiting, taken = len(plan.lots), "", 0, True
        looked = False
        try:
            while plan.lots:
                number, name = lots - len(plan.lots) + 1, plan.lots[0].name
                self.show(f"下单 {number}/{lots}：{wishes.spoken(name)}")
                try:
                    lot, problem = await self.place(plan)
                except Missing as missing:
                    self.note(str(missing))
                    lot, problem = None, "没选上"
                    await self.open()
                if lot:
                    placed.append(lot)
                    continue
                self.note(f"没下单：{plan.lots[0].name}：{problem}")
                if problem == TOO_FEW and not looked:
                    # The player was somewhere else since the prices were asked for.
                    looked = True
                    if await self.show_tab(wishes.kind(plan.lots[0].name)):
                        continue
                failed.append(f"{wishes.spoken(plan.lots.pop(0).name)}：{problem}")
                if len(failed) > 1 and not placed and plan.lots:
                    raise Trouble("连着两种都没下成，我先停下来。")
        except Trouble as error:
            trouble = str(error) + (AGAIN if plan.lots else "")
        if placed:
            self.got = plan.get
            try:
                waiting = await self.gather(listed)
            except Trouble as error:
                trouble, taken = trouble or str(error), False
        said = _report(plan.get, placed, waiting, taken, failed, trouble)
        return said + (self.stash_it() if placed and taken and not waiting else "")

    def stash_it(self) -> str:
        """That what has come in can be put away too. It is only said once."""
        known, self.offered_to_stash = self.offered_to_stash, True
        return "" if known else STASH_IT

    async def place(self, plan: Plan) -> tuple[Lot | None, str]:
        """Places the first order of a plan, which it then no longer has. If that cannot be done, gives the reason."""
        lot = plan.lots[0]
        if self.near.count == PLACES and len(await self.collect()) == PLACES:
            raise Trouble(
                "浮士德那里 10 个订单位置都占满了，要先等成交，或者取消几个。"
            )
        await self.pair(plan.get, lot.name)
        await self.clear()
        await self.fill(HAVE, lot.pieces)
        now = await self.offered(lot.pieces) or 0
        # An order is filled at its price or a better one. The new price is taken if it is about as good.
        price = now if now >= STILL_GOOD * lot.price else lot.price
        await self.fill(WANT, price)
        lot = replace(lot, price=price)
        if problem := await self.checked(lot, plan.get):
            return None, problem
        # From here on it counts as done, so that it is never placed twice.
        plan.lots.pop(0)
        await self.submit(lot.name)
        return lot, ""

    async def checked(self, lot: Lot, get: str) -> str:
        """Waits until the window shows an order as it is to be placed. Otherwise gives the reason why it does not."""
        if await self.ready(lambda found: not wrong(found, lot, get)):
            return ""
        seen = await self.until(self.window)
        return wrong(seen, lot, get) if seen else "窗口不见了"

    async def submit(self, name: str) -> None:
        """Places the order that the window shows."""
        found = self.near
        self.note(f"下单：{found}")
        await self.hands.click(found.place.at(exchange.BUTTON))
        self.park()

        def placed(after: Exchange) -> bool:
            if found.count is None or after.count is None:
                return after.amounts != found.amounts
            return after.count > found.count

        if not await self.ready(placed):
            raise Trouble(
                f"点了下单，但没看到 {wishes.spoken(name)} 的订单，请看看画面上有没有提示。"
            )

    # ---- What the orders bring

    async def rows(self, closely: bool = False) -> list[Order]:
        """The orders in the window below."""
        self.park()
        if await self.ready() is None:
            raise Trouble("交易所的窗口不见了，我先停下来。")
        image = await self.hands.look()
        if await asyncio.to_thread(self.hangs, image):
            await self.free_pointer(sure=True)
            image = await self.hands.look()
        rows = await asyncio.to_thread(exchange.orders, image, self.near, closely)
        self.note(f"订单：{[(row.want, row.have, row.state) for row in rows]}")
        return rows

    async def collect(self) -> list[Order]:
        """Moves what finished orders have brought into the inventory. Gives the orders that are left."""
        while True:
            rows = await self.rows()
            done = next((row for row in rows if row.state == "completed"), None)
            if done is None:
                return rows
            if not await self.take(rows, done):
                raise Trouble(
                    "换到的东西没能全收进背包，可能背包满了。清一清再说“收一下浮士德那里换好的”。"
                )

    async def take(
        self, rows: Sequence[Order], done: Order, closely: bool = False
    ) -> bool:
        """Moves what is in one of the orders into the inventory, or a part of it. False if nothing moves.

        Where something is left of what was given, that only shows if the orders are looked at `closely`.
        """

        def shown(rows: Sequence[Order]) -> list[tuple]:
            return [(*row[:3], row.bought, row.left) for row in rows]

        def moved(image: Image.Image) -> bool:
            """Whether there is an order less, or less in one of them."""
            found = self.window(image)
            now = exchange.orders(image, found, closely) if found else rows
            return shown(now) != shown(rows)

        # What is left of the items that were given lies on the other side.
        sides = (done.buying, done.bought), (done.selling, done.left)
        spots = [at for at, number in sides if number != 0] or [at for at, _ in sides]
        # The right button moves all stacks and the left one a single stack.
        for right in (True, False):
            for at in spots:
                await self.hands.click(at, "ctrl", right=right)
                self.park()
                if await self.until(moved):
                    return True
        return False

    async def gather(self, listed: int) -> int:
        """Collects until no more orders are listed than before, or it is no use to wait. Gives how many more there
        are, which wait for a buyer."""
        self.show("收货……")
        deadline = time.monotonic() + FILL
        while True:
            waiting = _listed(await self.collect()) - listed
            if waiting <= 0 or time.monotonic() > deadline:
                return max(0, waiting)
            await asyncio.sleep(control.SETTLE_SECONDS)

    async def fetch(self) -> str:
        """Collects what is finished, because the player has asked for it."""
        taken, waiting = await self.take_finished()
        text = (
            f"收了 {taken} 单，东西在背包里。{self.stash_it()}"
            if taken
            else "现在没有换好的订单。"
        )
        return text + (WAITING.format(orders=waiting) if waiting else "")

    async def take_finished(self) -> tuple[int, int]:
        """Collects what is finished. Gives how many orders that were, and how many still wait for a buyer."""
        await self.open()
        before = len(await self.rows())
        rows = await self.collect()
        taken = before - len(rows)
        if taken:
            # Nobody has read what it is.
            self.got = ""
        return taken, _listed(rows)


def going_rate(offers: Sequence[Offer], pieces: int) -> float | None:
    """What one piece brings where players take a good part of so many pieces. The best offers can be for a few only."""
    taken = 0.0
    for price, stock in offers:
        taken += stock / price
        if taken >= GOOD_PART * pieces:
            return price
    return offers[-1].price if offers else None


def wrong(found: Exchange, lot: Lot, get: str) -> str:
    """What speaks against placing the order that the window shows. Empty if everything is as it was agreed."""
    give, want = found.amounts[HAVE], found.amounts[WANT]
    if not same(found.names[HAVE], lot.name) or not same(found.names[WANT], get):
        return "选中的物品不对"
    if give.state == SHORT:
        return TOO_FEW
    if (give.number, want.number) != (lot.pieces, lot.price):
        return "数量没填对"
    if not exchange.agrees(found.own, lot.pieces, lot.price):
        return "比例和数量对不上"
    if (give.state, want.state) != (TYPED, TYPED) or not found.lit:
        return GREY
    return ""


def _matched(one: Entry, entries: Sequence[Entry]) -> bool:
    """Whether an entry is still on the list, allowing for a misread letter."""
    return any(same(one.name, entry.name) for entry in entries)


def _listed(rows: Sequence[Order]) -> int:
    return sum(row.state == "listed" for row in rows)


def _report(
    get: str,
    placed: Sequence[Lot],
    waiting: int,
    taken: bool,
    failed: Sequence[str],
    trouble: str,
) -> str:
    """What has been done, for the player. An order never brings less than it asks for, but it can bring more.

    `taken` is whether everything has fitted into the inventory.
    """
    text, total = "", sum(lot.price for lot in placed)
    if placed and not taken:
        text = f"下了 {len(placed)} 单，全成交至少是 {total} 个{wishes.spoken(get)}。"
    elif placed and not waiting:
        text = f"换好了，{len(placed)} 单至少换到 {total} 个{wishes.spoken(get)}，都在背包里。"
    elif placed:
        done = "成交的已经收进背包，" if waiting < len(placed) else ""
        text = (
            f"下了 {len(placed)} 单，全成交至少是 {total} 个{wishes.spoken(get)}。{done}"
            f"还有 {waiting} 单挂着等人买，过会儿说“收一下浮士德那里换好的”。"
        )
    if failed:
        text += f"有 {len(failed)} 种没换：{'；'.join(failed[:2])}。"
    return text + trouble or "没有要下的单。"
