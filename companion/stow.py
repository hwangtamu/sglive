"""Puts things from the inventory back into the stash, also those that still lie at Faustus.

Many small icons look alike, and a model that looks at the whole window cannot tell which cell holds what. The program
knows them again by their icons. If one was never seen before, it moves the pointer over it and reads its name in the
description that the game shows then.
"""

from __future__ import annotations

import asyncio
import io
import json
import math
import re
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import NamedTuple

from companion import cards, control, exchange, landmarks, ocr, scene, wishes
from companion.desk import CURRENCY_TABS, LOADS, MOST_TABS, SAME_CELL, Desk, tabs_of
from companion.exchange import Box, Point, alike, number, scan
from companion.icons import Icons, Kind, Known, grouped
from companion.ocr import Word, same
from companion.trade import UNREADABLE, WAITING, Trader, Trouble
from companion.wishes import Wish
from PIL import Image

# How long the whole takes at most.
MOST_SECONDS = 180
# How often a click is tried that did not move anything, and how often a description is looked for. If the stash takes
# none of so many kinds, it takes nothing.
TRIES, MOST_REFUSED = 2, 3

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
ELSE = f"{wishes.INTO}|{wishes.ADVICE}|卖|{wishes.ASKED}|哪|多少|别(?!的)|不"
# How the items have come into the inventory, which says nothing about them.
BROUGHT = (
    "(?:刚刚?|刚才)?(?:换|买|收|赚|拿|捡|打|剩|得)(?:来|到|回来?|出来?|下)的?|别的"
)
STORES_EN = (
    re.compile(
        r"(?:put|move|return|store|stash|deposit|dump|drop|throw|place|send|bring|transfer)\s+(?:back\s+)?"
        r"(?P<items>.+?)\s+(?:back\s+)?(?:in|into|to|inside)\s+(?:the\s+|my\s+)?stash(?:\s+tab)?$",
        re.IGNORECASE,
    ),
    re.compile(r"(?:stash|store|deposit)\s+(?P<items>.+)$", re.IGNORECASE),
)
THEM = r"^(?:it|them|this|that|these|those)$"
BOTH_EN = re.compile(
    r"(?P<first>.+?)[\s,]+(?:and|then)(?:\s+then)?\s+(?P<then>.+)$", re.IGNORECASE
)
# Without one of these, and if no item is named, only what was exchanged last is meant.
EVERYTHING = "所有|全部|全都|东西|通货|每"
# These stay if the player only speaks of all that is there.
KEPT = ("Scroll of Wisdom", "Portal Scroll", "Vaal Orb")

# The line below the name in the description of what can lie in a cell more than once, and what is in it. A line that is
# less like it could be the same one, misread.
STACK, STACK_ALIKE, STACK_PERHAPS = "Stack Size", 0.8, 0.5
AMOUNT = re.compile(r"(\d[\d.,]*)\s*/\s*\d")
# What the icon of a map is called, whatever name of its own the map has.
MAP = "Map (Tier {tier})"
# Maps are put away like anything else: ctrl and a click, and the stash takes them to the page that is for them,
# whichever page is open. The words for them, with the tier if it is said. "这张地图" is the one below the pointer,
# which only the model can see.
MAPS = "地图"
MAPS_SAID = re.compile(
    r"(?<![这那]张)(?:[Tt](\d{1,2})|(\d{1,2}|[零一二两三四五六七八九十]+)级)?\s*地图(?![装页])"
    r"|(?<![这那]张)[Tt](\d{1,2})\s*图(?![装页])"
)
# Where a description stands: above the item if there is room, or else anywhere around it. In heights of the window.
ABOVE, AROUND = (-0.45, -0.6, 0.45, 0.0), (-1.2, -1.0, 1.0, 1.0)

NO_STASH = (
    "没找到仓库。先自己打开仓库，再说一次。想让我自己走过去，"
    "就把鼠标停在仓库箱子上，按住键说“记住这个是仓库”。"
)
IN_THE_WAY = "交易所的窗口关不掉，我先停下来。"
NO_BAG = "看不到背包，我先停下来。"
FULL = "{name}放不进仓库，现在开着的这一页可能满了，或者不收它。换到放得下的那一页，再说一次。"
LEFT = "还有 {cells} 格没放进去：{names}。现在开着的这一页可能满了，或者不收。"
NONE = "背包里没看到{what}。"
UNKNOWN = "有 {cells} 格东西我看不出是什么。"
ONCE_MORE = "我是凭图标认的，要是其实有，再说一遍，我就逐格重新读。"
TOO_BIG = "我只能整格地放，照你说的数量，没有哪一格放得进去，所以没动。"
TOO_LONG = "时间太久了，我先停下来。"
COLLECTED = "从浮士德那里收了 {orders} 单。"
NOTHING_THERE = "浮士德那里没有换好的订单。"
# Cleaning the inventory up: what is said, how long it may take, and what is told then. The scrolls and the Vaal Orbs
# stay, and so do the maps before one is opened.
TIDIES = re.compile(
    r"(?:清理|整理|清|收拾)(?:一下|一?下)?(?:背包|包包|包)|"
    r"clean(?: up)? (?:my |the )?inventory|tidy (?:my |the )?inventory",
    re.IGNORECASE,
)
TIDY_SECONDS = 120
TIDIED = "清理背包：{what}。"
TIDY_NOTHING = "清理背包：没有要放回去的，传送卷轴、知识卷轴和瓦尔宝珠留着。"
READ_FAILED = "认不了字，没清理背包"
# What was picked up by mistake, as gear that is not unique and gems, goes to a page of its own. The player says which
# one. Until then it is one with such a name.
JUNK_SAID = re.compile(
    r"(?:杂物|垃圾|误捡的(?:东西|装备|物品)?)(?:以后)?(?:都|全)?(?:放|存|丢|扔|收)(?:进|到|在|去)*\s*(?:仓库)?(?:里)?的?\s*"
    r"[「“\"']?(?P<page>[^「」“”\"'，。]+?)[」”\"']?\s*(?:这|那)?一?(?:页|标签|tab)\s*(?:里|去|吧)*[。.!！]?$|"
    r"junk (?:goes |go )?(?:in|into|to) (?:the )?[\"']?(?P<tab>[^\"']+?)[\"']? (?:tab|page)[.!]?$",
    re.IGNORECASE,
)
JUNK_FILE = Path(__file__).resolve().parents[1] / "results/companion/junk.json"
JUNK_TABS = r"dump|junk|trash|杂物|垃圾"
JUNK_SET = "记住了：误捡的装备和技能石以后存进「{page}」那一页。说“清理背包”现在就清一次。"
JUNK_DONE = "{cells} 格杂物存进了「{page}」"
JUNK_LEFT = "还有 {cells} 格杂物没存进去，「{page}」可能满了，或者不收它们"
JUNK_NOWHERE = (
    "还有 {cells} 格杂物留在背包里：{why}，说“杂物放进某某页”告诉我放哪一页"
)
JUNK_UNNAMED, JUNK_UNSEEN = "不知道放哪一页", "没看到叫「{page}」的仓库页"
TIDY_FAILED = "清理背包没做成（{why}），先继续。"
UNIDENTIFIED = "Unidentified"
# Some unique items have nothing but a name and what they are made of, which stands right below it: no farther than
# this, and no farther aside, in heights of the window. Neither is shorter than so many letters. What stood at the same
# place, as far apart as this at most, before the pointer was there is no description.
BELOW_NAME, BESIDE_NAME, SHORTEST, STILL = 0.035, 0.006, 4, 0.006
# Pictures of what could not be read, to find out later why, and how many of them are kept.
UNREAD, MOST_UNREAD = JUNK_FILE.with_name("unread-items"), 10


class Tip(NamedTuple):
    """What the game says about the item below the pointer: its name, and how many of it are in the cell. Of what cannot
    lie in a cell more than once only maps have a name."""

    name: str
    count: int
    stacks: bool = True


NO_STACK = Tip("", 0, stacks=False)


def hear(text: str, brought: str = "") -> Wish | None:
    """What is to be put into the stash. None if the words are about something else, or not all of them are known. The
    wish is to "collect" it first if it still lies at Faustus.

    `brought` is what the last orders have brought.
    """
    if junk := JUNK_SAID.search(text.strip()):
        return Wish(what="junk", items=(junk["page"] or junk["tab"],), text=text)
    if TIDIES.search(text):
        return Wish(what="clean", text=text)
    collects, plain = wishes.collected(re.sub(POLITE, " ", _english(text)))
    found = STORES.search(plain)
    if not found or re.search(ELSE, plain[: found.start()] + plain[found.end() :]):
        return None
    rest = f"{plain[: found.start()]} {found['items'] or ''} {plain[found.end() :]}"
    rest = re.sub(BROUGHT, " ", rest)
    maps = MAPS_SAID.search(rest)
    if maps:
        rest = f"{rest[: maps.start()]} {rest[maps.end() :]}"
    wish = wishes.about(rest)
    if wish.rest or wish.valuable and not wish.kinds:
        # Only the model has an idea of what is worth something.
        return None
    if maps:
        tier = next((said for said in maps.groups() if said), "")
        if tier:
            wish = wish._replace(
                items=wish.items + (MAP.format(tier=wishes.count(tier)),)
            )
        else:
            wish = wish._replace(kinds=wish.kinds + (MAPS,))
    if collects:
        # Nobody knows yet what that will be.
        wish = wish._replace(what="collect")
    elif wishes.names_nothing(wish) and brought and not re.search(EVERYTHING, rest):
        wish = wish._replace(items=(brought,))
    return wish._replace(text=text)


def _english(text: str) -> str:
    """An English request in the words of a Chinese one."""
    plain = wishes.asked_for(text)
    first, then = "", plain
    if both := BOTH_EN.match(plain):
        # "Collect my chaos orbs and put them into the stash."
        if wishes.COLLECT_EN.match(both["first"]):
            first, then = both["first"], both["then"]
    for pattern in STORES_EN:
        if found := pattern.match(then):
            # "Put them back into the stash" does not say what.
            named = re.sub(THEM, "", found["items"], flags=re.IGNORECASE).strip()
            named = wishes.translated(named) if named else ""
            if first:
                items, _ = wishes.find(wishes.translated(first))
                named = f"收取的{named or '和'.join(items)}"
            return f"把{named}放回仓库"
    return text


def tip(image: Image.Image, at: Point, where: Box = ABOVE) -> Tip | None:
    """The description of the item at a point. None if there is none, or if it was not read well enough."""
    x, y, high = at[0] * image.width, at[1] * image.height, image.height
    left, top, right, bottom = (side * high for side in where)
    words = scan(image, (x + left, y + top, x + right, y + bottom), high)
    likely = {}
    for line in words:
        likely[line] = alike(re.sub(r"[\d.,/]", "", line.text), STACK)
        size = AMOUNT.search(line.text)
        if size and likely[line] >= STACK_ALIKE:
            if name := _heading(words, line):
                return Tip(wishes.known(wishes.written(name)), number(size[1]) or 0)
    if card := cards.among(words, image, x):
        # It can say something about the size of the packs of monsters, which looks like that line.
        return Tip(MAP.format(tier=card.tier), 0, stacks=False)
    told = scene.description(words, high)
    if max(likely.values(), default=1) > STACK_PERHAPS or where != ABOVE:
        # Around an item there is a lot to read that does not belong to it.
        return None
    return NO_STACK if told else None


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


class Stower:
    """Understands what is to be put away, and does it."""

    def __init__(
        self,
        trader: Trader,
        show: Callable[[str], None],
        note: Callable[[str], None],
        icons: Icons,
    ) -> None:
        self.trader, self.show, self.note, self.icons = trader, show, note, icons
        # Where the last description stood, and whether one was seen at all.
        self.where, self.seen = ABOVE, False
        # What was not found the last time among things that were known by their icons.
        self.missed: Wish | None = None

    async def answer(
        self, words: str, process: int, begin: Callable[[], None]
    ) -> str | None:
        """Does what the words ask for, and gives what to say then. None if they are about something else.

        `begin` is called before the first click.
        """
        wish = hear(words, self.trader.got)
        if wish is None:
            return None
        if wish.what == "junk":
            return self.choose_junk(wish.items[0].strip())
        if not await asyncio.to_thread(ocr.ready):
            self.note(ocr.MISSING)
            return UNREADABLE
        self.trader.attach(process)
        begin()
        said = ""
        try:
            async with asyncio.timeout(MOST_SECONDS):
                if wish.what == "clean":
                    return await self.clean()
                if wish.what == "collect":
                    said = await self.collect()
                return said + await self.store(wish)
        except (Trouble, TimeoutError) as trouble:
            said += str(trouble) if isinstance(trouble, Trouble) else TOO_LONG
            self.note(f"放回仓库停下来了：{said} 最后的画面：{self.trader.keep()}")
            return said

    async def collect(self) -> str:
        """Takes what the orders have brought from Faustus. Gives a report."""
        self.show("先去浮士德那里收货……")
        orders, waiting = await self.trader.take_finished()
        said = COLLECTED.format(orders=orders) if orders else NOTHING_THERE
        return said + (WAITING.format(orders=waiting) if waiting else "")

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
        kinds = await asyncio.to_thread(grouped, image, bag.bag, bag.bag_cell)
        self.show("看看背包里有什么……")
        known: list[Known | None] = [None] * len(kinds)
        what = wish._replace(what="", text="")
        if what != self.missed:
            icons = [kind.icon for kind in kinds]
            known = await asyncio.to_thread(lambda: list(map(self.icons.find, icons)))
        self.missed = None
        names = await self.names(image, kinds, known)
        chosen = _chosen(wish, kinds, names)
        if not chosen:
            said = NONE.format(what=_called(wish))
            if unknown := sum(len(k.cells) for k, n in zip(kinds, names) if not n):
                said += UNKNOWN.format(cells=unknown)
            if any(known):
                # A name can have been misread when the icon was seen for the first time.
                self.missed = what
                said += ONCE_MORE
            return said
        lots = {name: await self.part(wish, cells) for name, cells in chosen.items()}
        lots = {name: cells for name, cells in lots.items() if cells}
        if not lots:
            return TOO_BIG
        self.show(f"放回仓库：{'、'.join(map(_spoken, lots))}")
        full = await self.move(lots)
        left = {name: sum(at in full for at in cells) for name, cells in lots.items()}
        done = [
            f"{len(cells) - left[name]} 格{_spoken(name)}"
            for name, cells in lots.items()
            if len(cells) > left[name]
        ]
        text = f"放回仓库了：{'、'.join(done)}。"
        if full:
            stay = "、".join(_spoken(name) for name in lots if left[name])
            text += LEFT.format(cells=len(full), names=stay)
        return text

    async def clean(self, maps: bool = True) -> str:
        """Puts the loot in the inventory away, identifying unique items first. Gives a report.

        The scrolls and the Vaal Orbs stay, and so do the maps if one is about to be opened (`maps` false). What is
        not a unique item and does not stack was picked up by mistake, and goes to a page of its own. Nothing here may
        keep a map from being opened, so a failure is only reported.
        """
        if not await asyncio.to_thread(ocr.ready):
            self.note(f"{READ_FAILED}：{ocr.MISSING}")
            return ""
        try:
            async with asyncio.timeout(TIDY_SECONDS):
                return await self._clean(maps)
        except (Trouble, TimeoutError) as trouble:
            why = str(trouble) if isinstance(trouble, Trouble) else TOO_LONG
            self.note(f"清理背包停下来了：{why} 最后的画面：{self.trader.keep()}")
            return TIDY_FAILED.format(why=why)

    async def _clean(self, maps: bool) -> str:
        trader = self.trader
        self.show("清理背包……")
        await self.reach()
        bag = await trader.bag()
        if bag is None:
            raise Trouble(NO_BAG)
        if bag.bag_free:
            await trader.put_down(bag)
            bag = await trader.bag() or bag
        image = Image.open(io.BytesIO(trader.hands.jpeg)).convert("RGB")
        kinds = await asyncio.to_thread(grouped, image, bag.bag, bag.bag_cell)
        icons = [kind.icon for kind in kinds]
        known = await asyncio.to_thread(lambda: list(map(self.icons.find, icons)))
        names = await self.names(image, kinds, known)
        lots: dict[str, list[Point]] = {}
        wisdom = next(
            (
                kind.cells[0]
                for kind, name in zip(kinds, names, strict=True)
                if name and same(name.name, "Scroll of Wisdom")
            ),
            None,
        )
        identified, junk, uniques, refused, kept = 0, list[Point](), list[str](), list[str](), False
        for kind, name in zip(kinds, names, strict=True):
            what = _tidy(name, maps)
            if what == "stow":
                lots.setdefault(name.name, []).extend(kind.cells)
            elif what == "keep":
                continue
            else:  # Gear, or something nobody could name: look at what the game says about it.
                for cell in kind.cells:
                    if uniques and not bag.item(cell):
                        # It belonged to something large that has gone into the stash by now.
                        continue
                    gear = await self.gear(cell, image)
                    if gear is None and not kept:
                        kept = True
                        self.keep_unread()
                    if gear is None and name is None and not maps:
                        # Nothing at all could be read, so it can be the map that is to be opened.
                        self.note("有一格什么都没读出来，开图前先留着")
                        continue
                    if gear is None or gear[0] != cards.UNIQUE:
                        told = f"{gear[2]}（{gear[0]}）" if gear else "没读出名字的东西"
                        self.note(f"背包里的杂物：{told}")
                        junk.append(cell)
                        continue
                    if gear[1] and wisdom is not None:
                        if await self.identify(wisdom, cell):
                            identified += 1
                            gear = await self.gear(cell, image) or gear
                    # The stash finds the page for it. If there is no room, everything else is put away all the same.
                    called = gear[2] or "暗金装备"
                    if called in refused:
                        # Another cell of the same thing.
                        refused.append(called)
                    elif await self.click([cell]):
                        self.note(f"{called} 放不进仓库，先留着")
                        refused.append(called)
                    else:
                        uniques.append(called)
                        bag = await trader.bag() or bag
        if not lots and not junk and not uniques and not refused:
            return TIDY_NOTHING
        full = set[Point]()
        if lots:
            self.show(f"清理背包，放回仓库：{'、'.join(map(_spoken, lots))}")
            full = await self.move(lots)
        done = [
            f"{len(cells) - sum(at in full for at in cells)} 格{_spoken(name)}"
            for name, cells in lots.items()
            if len(cells) > sum(at in full for at in cells)
        ]
        parts = ([f"鉴定了 {identified} 件暗金"] if identified else []) + done
        parts += [f"暗金 {name}" for name in uniques]
        if full or refused:
            parts.append(f"还有 {len(full) + len(refused)} 格没放进去")
        if junk:
            parts += await self.store_junk(junk)
        return TIDIED.format(what="、".join(parts))

    def choose_junk(self, page: str) -> str:
        """Remembers the page for what was picked up by mistake."""
        JUNK_FILE.parent.mkdir(parents=True, exist_ok=True)
        JUNK_FILE.write_text(
            json.dumps({"page": page}, ensure_ascii=False), encoding="utf-8"
        )
        self.note(f"杂物存进「{page}」")
        return JUNK_SET.format(page=page)

    def junk_page(self) -> str:
        """The page that the player has said. Empty if there is none."""
        try:
            return str(json.loads(JUNK_FILE.read_text(encoding="utf-8"))["page"])
        except (OSError, ValueError, KeyError, TypeError):
            return ""

    async def store_junk(self, cells: Sequence[Point]) -> list[str]:
        """Moves what was picked up by mistake to its page. Several pages can have that name, so if one of them is full,
        the next one is tried. Gives what to say."""
        page, desk = self.junk_page(), Desk(self.trader)
        name = rf"^\W*{re.escape(page)}\W*$" if page else JUNK_TABS
        self.show("把误捡的东西存进仓库……")
        tabs = await asyncio.to_thread(tabs_of, await self.trader.hands.look())
        before = next((tab for tab in tabs if tab.chosen), None)
        left, seen = list(cells), []
        while left and len(seen) < MOST_TABS:
            if not await desk.turn_to(re.compile(name, re.IGNORECASE), seen):
                break
            await asyncio.sleep(LOADS)
            full = await self.click(left)
            left = [at for at in left if at in full]
        if not seen:
            why = JUNK_UNSEEN.format(page=page) if page else JUNK_UNNAMED
            return [JUNK_NOWHERE.format(cells=len(cells), why=why)]
        # The next things must not end up there, so the page that was open before is opened again.
        back = CURRENCY_TABS
        if before and not any(math.dist(before.at, one.at) < SAME_CELL for one in seen):
            back = rf"^{re.escape(before.text)}$"
        if await desk.turn_to(re.compile(back, re.IGNORECASE), []):
            await asyncio.sleep(LOADS)
        said, page = [], page or seen[0].text
        if done := len(cells) - len(left):
            said.append(JUNK_DONE.format(cells=done, page=page))
        if left:
            said.append(JUNK_LEFT.format(cells=len(left), page=page))
        return said

    def keep_unread(self) -> None:
        """Keeps the last picture, to find out later why nothing could be read."""
        if not (jpeg := self.trader.hands.jpeg):
            return
        try:
            UNREAD.mkdir(parents=True, exist_ok=True)
            path = UNREAD / f"{time.strftime('%Y%m%d-%H%M%S')}.jpg"
            path.write_bytes(jpeg)
            for old in sorted(UNREAD.glob("*.jpg"))[:-MOST_UNREAD]:
                old.unlink()
            self.note(f"没读出这一格是什么，存了一张截图：{path.name}")
        except OSError as error:
            self.note(f"没能存下截图：{error!r}")

    async def gear(
        self, cell: Point, before: Image.Image | None = None
    ) -> tuple[str, bool, str] | None:
        """What the game says about the thing in a cell that does not stack: how rare it is, whether nobody knows
        its properties yet, and its name. None if that could not be read. `before` shows the window without that."""
        for tries in range(TRIES):
            self.trader.hands.move(cell, tries)
            await asyncio.sleep(control.SETTLE_SECONDS)
            image = await self.trader.hands.look()
            if found := await asyncio.to_thread(gear_of, image, cell, before):
                return found
        return None

    async def identify(self, wisdom: Point, cell: Point) -> bool:
        """Uses a Scroll of Wisdom on the thing in a cell. Whether it is known afterwards."""
        hands = self.trader.hands
        await hands.click(wisdom, right=True)
        await asyncio.sleep(control.SETTLE_SECONDS)
        await hands.click(cell)
        await asyncio.sleep(control.SETTLE_SECONDS)
        gear = await self.gear(cell)
        if gear is None or gear[1]:
            # The scroll can still hang on the pointer. A click with the right button puts it back.
            await hands.click(wisdom, right=True)
            return False
        return True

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
            await trader.let_go()
        if not await desk.open_stash():
            if trader.walk_to is None:
                raise Trouble(NO_STASH)
            await trader.walk_to(landmarks.STASH)

    async def names(
        self,
        image: Image.Image,
        kinds: Sequence[Kind],
        known: Sequence[Known | None],
        enough: Callable[[Sequence[Known | None]], bool] = lambda names: False,
    ) -> list[Known | None]:
        """What the things in the inventory are. The pointer only goes to those that are not known, until `enough` of
        them are. `image` shows them without it."""
        names, last, read = list(known), None, 0
        for place, kind in enumerate(kinds):
            if known[place]:
                continue
            if enough(names):
                break
            read += 1
            cell = kind.cells[0]
            last = found = await self.described(cell, last)
            if found == NO_STACK and await asyncio.to_thread(tip, image, cell):
                # That stands there anyway, so it says nothing about the item.
                continue
            if found:
                names[place] = Known(found.name, found.stacks)
                await asyncio.to_thread(self.icons.learn, kind.icon, names[place])
        self.note(
            f"背包里有：{[(n.name if n else '?', len(k.cells)) for n, k in zip(names, kinds)]}，"
            f"认出 {len(kinds) - known.count(None)} 种，新读了 {read} 种"
        )
        return names

    async def described(self, cell: Point, last: Tip | None = None) -> Tip | None:
        """What the game says about the item in a cell. `last` is what it has said about the one before."""
        said = None
        for tries in range(TRIES):
            # The game can miss a single jump of the pointer.
            self.trader.hands.move(cell, tries)
            await asyncio.sleep(control.SETTLE_SECONDS)
            image = await self.trader.hands.look()
            places = [self.where]
            if tries and not self.seen:
                # Nobody knows yet where they stand.
                places.append(AROUND)
            for where in places:
                if found := await asyncio.to_thread(tip, image, cell, where):
                    said = found
                    if found != NO_STACK:
                        self.where, self.seen = where, True
                        break
            if said and said not in (last, NO_STACK):
                break
            # It could still be about the last one, and the line that is missing was perhaps only misread.
        return said

    async def part(self, wish: Wish, cells: Sequence[Point]) -> Sequence[Point]:
        """Those of the cells that are to be put away, if the player has said how many pieces. Stacks stay whole."""
        if not (wish.amount or wish.keep or wish.half):
            return cells
        found = [await self.described(cell) for cell in cells]
        # A map lies in a cell by itself, so it counts as one.
        counts = [one.count if one and one.stacks else 1 if one else 0 for one in found]
        most = sum(counts) // 2 if wish.half else sum(counts) - wish.keep
        most = min(wish.amount, most) if wish.amount else most
        part = []
        for cell, count in zip(cells, counts, strict=True):
            if 0 < count <= most:
                part.append(cell)
                most -= count
        return part

    async def move(self, lots: Mapping[str, Sequence[Point]]) -> set[Point]:
        """Moves the items in some cells into the stash. Gives the cells that are still full then."""
        # The first click shows whether the stash takes anything. After that they follow each other quickly.
        refused: set[Point] = set()
        for tries, (name, cells) in enumerate(lots.items(), 1):
            if not await self.click([cells[0]]):
                break
            refused.update(cells)
            if tries == min(len(lots), MOST_REFUSED):
                raise Trouble(FULL.format(name=_spoken(next(iter(lots)))))
        rest = [at for cells in lots.values() for at in cells if at not in refused]
        return refused | await self.click([at for at in rest if at != cells[0]])

    async def click(self, cells: Sequence[Point]) -> set[Point]:
        """Moves what is in these cells. Gives those that nothing has moved from."""
        hands, full = self.trader.hands, list(cells)
        for _ in range(TRIES):
            if not full:
                break
            await hands.click_each(full, "ctrl")
            # If a key was left down, the clicks have opened it. What it covers would look like moved.
            await self.trader.shut_chat()
            bag = await self.trader.bag()
            if bag is None:
                raise Trouble(NO_BAG)
            full = [at for at in full if bag.item(at)]
        return set(full)



def _tidy(known: Known | None, maps: bool) -> str:
    """What cleaning the inventory does with a thing: "keep" it, "stow" it, or look at it as "gear"."""
    if known is None:
        return "gear"
    if _tier(known.name):
        return "stow" if maps else "keep"
    if not known.stacks:
        return "gear"
    return "keep" if any(same(known.name, kept) for kept in KEPT) else "stow"


def gear_of(image: Image.Image, at: Point, before: Image.Image | None = None) -> tuple[str, bool, str] | None:
    """How rare the thing at a point is, whether it is unidentified, and its name, from its description. The pointer
    rests on it, and in the picture `before` it did not. None if no description could be read."""
    x, high, read = at[0] * image.width, image.height, []
    for where in (ABOVE, AROUND):
        words = _around(image, at, where)
        read.append((where, words))
        lines = scene.description(words, high)
        if not lines or any(alike(re.sub(r"[\d.,/]", "", line), STACK) >= STACK_ALIKE for line in lines):
            # What stacks is known by its name already, and is no gear.
            continue
        rows = cards._rows(words, x, high)
        named = [row for row in rows if " ".join(word.text.strip() for word in row) in lines]
        if not named:
            continue
        return (
            cards._rarity(image, named[0]),
            any(alike(line, UNIDENTIFIED) >= cards.LINE_ALIKE for line in lines),
            lines[0],
        )
    for where, words in read if before else ():
        if name := bare(image, x, words, lambda: _around(before, at, where)):
            return cards.UNIQUE, False, name
    return None


def _around(image: Image.Image, at: Point, where: Box) -> list[Word]:
    x, y, high = at[0] * image.width, at[1] * image.height, image.height
    left, top, right, bottom = (side * high for side in where)
    return scan(image, (x + left, y + top, x + right, y + bottom), high)


def bare(image: Image.Image, x: float, words: Sequence[Word], before: Callable[[], Sequence[Word]]) -> str:
    """The name of a unique item of which the game says nothing else: two lines in the colour of such items, one below
    the other. If there are several it is the one closest to `x`. Empty if there are none, or if they were there
    `before`."""
    high = image.height
    there = [one for one in words if len(re.sub(r"[^A-Za-z]", "", one.text)) >= SHORTEST]
    pairs = [
        (name, below)
        for name in there
        for below in there
        if 0 < below.centre[1] - name.centre[1] < BELOW_NAME * high
        and abs(below.centre[0] - name.centre[0]) < BESIDE_NAME * high
        and all(cards._rarity(image, [one]) == cards.UNIQUE for one in (name, below))
    ]
    old = before() if pairs else ()
    new = [
        name
        for name, below in pairs
        if not any(math.dist(line.centre, other.centre) < STILL * high for line in (name, below) for other in old)
    ]
    return min(new, key=lambda one: abs(one.centre[0] - x)).text.strip() if new else ""


def _chosen(
    wish: Wish, kinds: Sequence[Kind], names: Sequence[Known | None]
) -> dict[str, list[Point]]:
    """The cells that are to be put away, by the names of what is in them."""
    chosen: dict[str, list[Point]] = {}
    for kind, known in zip(kinds, names, strict=True):
        # Of what does not stack, only maps are known by name, and only they are put away.
        if known and (known.stacks or _tier(known.name)) and _meant(wish, known.name):
            chosen.setdefault(known.name, []).extend(kind.cells)
    return chosen


def _meant(wish: Wish, name: str) -> bool:
    """Whether an item is one of those that are to be put away."""
    if wishes.stays(name, wish.without):
        return False
    if MAPS in wish.kinds and _tier(name):
        return True
    if wish.items or wish.kinds:
        return wish.means(name)
    # Maps only go if they are named: those in the inventory can be ready to be opened.
    return not _tier(name) and not any(same(name, kept) for kept in KEPT)


def _tier(name: str) -> int:
    """The tier of a map, as its icon is called. Nothing for anything else."""
    found = re.fullmatch(r"Map \(Tier (\d+)\)", name)
    return int(found[1]) if found else 0


def _spoken(name: str) -> str:
    """What to call an item when it is read aloud."""
    return f"T{_tier(name)} {MAPS}" if _tier(name) else wishes.spoken(name)


def _called(wish: Wish) -> str:
    """What the player has asked for, as it is read aloud."""
    names = [_spoken(item) for item in wish.items] + list(wish.kinds)
    return "和".join(names) or "能放回去的东西"
