"""The mercenaries that stand in a map and can be challenged for one of their things.

Somebody who is peaceful waits in a small camp. A click on them opens a window with all they have, and with a wager in
gold. After a click on TAKE ITEM the player chooses one of their things, and all in their rucksack counts as one. Then
there is a countdown and a fight. Whoever wins it gets that thing, and more gold than the wager. Whoever loses it has
lost the wager.

Next to that button are others that swap the player's own mercenary for this one, or put the fight off. Nothing here
ever clicks them.
"""

from __future__ import annotations

import asyncio
import difflib
import io
import math
import re
from collections.abc import AsyncIterator, Iterable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, NamedTuple

from companion import bars, control, ocr, places
from companion.chart import MERCENARY, UNIT, Goal, Place, Sign, Ways
from companion.lair import LOOKS_ON_FOR_POTS, NEAR, WAY, Lair
from companion.ocr import Word, letters
from companion.wander import BESIDE

if TYPE_CHECKING:
    from PIL import Image

Point = tuple[float, float]

# What is written in the window, and on the button that the first one becomes after a click on it.
TAKE, CANCEL, OTHERS = "takeitem", "cancel", ("rematch", "hire")
WAGER = re.compile(r"wager\D{0,4}([\d.,]+)", re.IGNORECASE)
# The things in the rucksack, seen from the middle of that button in heights of the window: the first one, and how far
# it is from one to the next, to the right and down. What the game says about them stands in this part of the window.
FIRST, STEP, ROWS, COLUMNS = (0.339, -0.411), 0.0435, 2, 2
# What the player has to do is written to the right of that.
SAID = (0.03, -0.82, 0.68, -0.08)
# The name stands above the size of the stack, in the middle of the same box: no farther aside than so many lines high.
SAME_BOX = 3
STACK = re.compile(r"stack\s*size\W*(\d+)", re.IGNORECASE)
# How much one of each is worth, about, the first one that fits. It is only there to choose, so nobody has to know what
# they cost today.
WORTH = (
    (r"mirror|hinekora", 1000),
    (r"divine|fracturing|sacred orb", 100),
    (r"exalted|annulment|awakener", 30),
    (r"thread|scarab|stacked deck", 4),
    (r"ancient orb|harbinger|veiled|valdo|invitation", 6),
    (r"chaos|vaal orb|regal|gemcutter|unmaking|eldritch|ichor|ember", 1),
    (r"scouring|regret|alchemy|fusing|blessed|binding|horizon", 0.3),
    (r"\borb\b|shard|chisel|prism|bauble|scrap|whetstone", 0.1),
    (r"wisdom|portal scroll|transmutation|augmentation", 0.02),
)
# What nobody has thought of. It can be a unique.
SURPRISE = 1.5
# A wager was about 3300 gold at level 73. More than this was read wrong, or it is too much to lose.
MOST_WAGER = 15000

# The name stands over their head, and what they are below it, no farther than so much down and aside. The middle of
# the body is so far below the name.
PLATE, PLATE_ASIDE, BODY = (0.02, 0.045), 0.04, 0.095
NAME = re.compile(r"[A-Z][\w'’-]+(?: [A-Z][\w'’-]+)?, the [A-Z].*")
# Most of them are called nothing more than that. Such a name is only one if what they are is written right below its
# middle, no farther aside than this, and if both are in small letters, unlike the names of things.
PLAIN, KIND, PLAIN_ASIDE = (
    re.compile(r"[A-Z][a-z'’-]+(?: [A-Z][a-z'’-]+){0,2}"),
    re.compile(r"[A-Z][a-z'’-]{3,}(?: [A-Z][a-z'’-]+){0,2}"),
    0.012,
)
# So far from where they have to be, by the small map, the name can stand.
AROUND = 0.35
# The buttons are in this part of the window. No click that is meant for somebody in the world goes there.
BUTTONS = (0.3, 0.75, 0.7, 0.9)
# From so far away they can be clicked, how long it takes until the window is there, how often that is tried, and how
# long the character waits before that for its shield and its link.
REACH, OPENS, TRIES, RESTS, RESTS_UNLINKED = 0.45, 3.0, 3, 3.0, 6.0
# If the window opens when nobody waits for it any longer, it belongs to somebody no farther away than this.
THEIRS = 1.0
# Their window covers the bar over the character, so nobody can tell whether it is fit for a fight. What was seen so
# long before counts then.
WAS_FIT = 8.0
# Where nothing says anything about itself.
ASIDE = 0.12, 0.5
# So long the countdown takes at least and at most. The fight is over when nobody was seen for so long, or when the gold
# came. That is written over the head of the character, and it is looked for so often.
COUNTDOWN, STARTS, OVER, READS = 2.0, 10.0, 5.0, 0.5
WON, WON_AT = re.compile(r"\+\s*([\d.,]+)\D{0,6}g[o0]ld", re.IGNORECASE), (
    0.4,
    0.24,
    0.6,
    0.37,
)


# Whoever has lost drops the whole rucksack. The character goes back there until it has something of each kind, or until
# so many looks in a row and so many seconds after the last change have shown nothing more. It gives up after so long.
# A name that was read a little differently is the same one.
EMPTY_LOOKS, PATIENT, SPOILS_LAST, THERE, SAME_NAME = 3, 5.0, 40.0, 0.4, 0.75


class Window(NamedTuple):
    """The window of a mercenary. It is not there if `button` is None."""

    button: Point | None = None
    # Whether the click on that button has worked, so that the next one chooses a thing.
    chooses: bool = False
    wager: int | None = None


class Thing(NamedTuple):
    at: Point
    name: str
    many: int = 1

    @property
    def worth(self) -> float:
        said = self.name.lower()
        one = next((n for part, n in WORTH if re.search(part, said)), SURPRISE)
        return one * self.many


@dataclass
class Duel:
    """A fight that was agreed on."""

    at: Place
    since: float
    what: str
    # When one of the others was seen last, and when it was looked for the gold.
    fought: float = 0.0
    read: float = 0.0
    # The names of what was in the rucksack and was not picked up yet.
    missing: list[str] = field(default_factory=list)


@dataclass
class Spoils:
    """What somebody has dropped who has lost."""

    at: Place
    since: float
    missing: list[str]
    # When something was picked up last or monsters came, and how many looks since then have found nothing.
    changed: float
    empty: int = 0


def number(text: str) -> int:
    return int(re.sub(r"\D", "", text) or 0)


def shown(words: Sequence[Word], size: tuple[int, int]) -> Window:
    """What the window of a mercenary shows, if it is open. The other buttons have to be there too: the same words can
    stand elsewhere."""
    width, height = size
    wager = next((m for word in words if (m := WAGER.search(word.text))), None)
    first = [word for word in words if letters(word.text) in (TAKE, CANCEL)]
    for word in first:
        x, y = word.centre
        row = {
            letters(other.text)
            for other in words
            if abs(other.centre[1] - y) < 0.02 * height and other.centre[0] > x
        }
        if wager and row & set(OTHERS):
            at = x / width, y / height
            return Window(at, letters(word.text) == CANCEL, number(wager[1]))
    return Window()


def rucksack(button: Point, wide: float) -> list[Point]:
    """Where the things in the rucksack are in the window, which is so many times as wide as high."""
    return [
        (
            button[0] + (FIRST[0] + column * STEP) / wide,
            button[1] + FIRST[1] + row * STEP,
        )
        for row in range(ROWS)
        for column in range(COLUMNS)
    ]


def told(words: Sequence[Word], before: Sequence[Word], at: Point) -> Thing | None:
    """What the game says about the thing below the pointer. `before` is what was there without that."""
    known = {letters(word.text) for word in before}
    new = sorted(
        (
            word
            for word in words
            if len(letters(word.text)) > 3 and letters(word.text) not in known
        ),
        key=lambda word: word.centre[1],
    )
    if not new:
        return None
    for n, word in enumerate(new):
        if found := STACK.search(word.text):
            aside = SAME_BOX * (word.bottom - word.top)
            names = [
                one.text.strip()
                for one in new[:n]
                if abs(one.centre[0] - word.centre[0]) < aside
            ]
            return Thing(at, names[-1], max(1, number(found[1]))) if names else None
    return Thing(at, new[0].text.strip())


def plate(words: Sequence[Word], size: tuple[int, int], near: Point) -> Point | None:
    """Where in the window the body of the mercenary is, whose name stands about there."""
    width, height = size
    found = []
    for word in words:
        x, y = word.centre
        far = math.hypot((x / width - near[0]) * width / height, y / height - near[1])
        below = [
            other
            for other in words
            if PLATE[0] * height < other.centre[1] - y < PLATE[1] * height
            and abs(other.centre[0] - x) < PLATE_ASIDE * height
        ]
        named = below and NAME.fullmatch(word.text.strip())
        if PLAIN.fullmatch(word.text.strip()):
            named = any(
                KIND.fullmatch(other.text.strip())
                and abs(other.centre[0] - x) < PLAIN_ASIDE * height
                for other in below
            )
        if far < AROUND and named:
            found.append((far, (x / width, y / height + BODY)))
    return min(found)[1] if found else None


def on_buttons(at: Point) -> bool:
    left, top, right, bottom = BUTTONS
    return left < at[0] < right and top < at[1] < bottom


class Duels(Lair):
    """What `Clearing` does about them."""

    def __init__(self, *args, mercenaries: bool = True, **more) -> None:
        super().__init__(*args, **more)
        self.mercenaries = mercenaries
        # The places of those that are done with, which is next and since when, how often it was not reached, and since
        # when the character waits beside it.
        self.met: list[Place] = []
        # Those of them whose window did not open, and what could be seen when their name could not be read.
        self.unopened: list[Place] = []
        self.unread: Image.Image | None = None
        self.other: tuple[Place, float] | None = None
        self.other_tries = 0
        self.waits_since: float | None = None
        # When the character was seen to be fit for a fight last.
        self.fit_at = -math.inf
        self.duel: Duel | None = None
        self.spoils: Spoils | None = None
        # What the fights were for, how many are won for sure, and how many mercenaries were left alone.
        self.fights: list[str] = []
        self.won = self.unchallenged = 0

    # ---- What is known elsewhere

    seen: bars.Seen
    linked: bool

    def left_to_do(self, kind: str, done: list[Place]) -> list[Sign]:
        raise NotImplementedError

    def on_map(self, sign: Sign, kind: str) -> bool:
        raise NotImplementedError

    def well(self) -> bool:
        raise NotImplementedError

    def fight_comes(self) -> None:
        raise NotImplementedError

    async def picture(self) -> Image.Image | None:
        raise NotImplementedError

    def around(self, sign: Sign, asides: Sequence[Point]) -> AsyncIterator:
        raise NotImplementedError

    async def collect(self) -> bool:
        raise NotImplementedError

    # ---- The way there

    def all_mercenaries(self) -> list[Sign]:
        if not self.mercenaries:
            return []
        return self.left_to_do(MERCENARY, self.met)

    def to_mercenary(self, ways: Ways) -> Goal | None:
        now, pause = self.time(), self.pause(MERCENARY)
        if self.other:
            self.other = self.other[0], self.other[1] + pause
        for sign in self.all_mercenaries():
            goal = ways.to(sign.at, NEAR)
            if goal is None:
                continue
            if not self.other or math.dist(self.other[0], sign.at) > BESIDE * UNIT:
                self.other, self.other_tries = (sign.at, now), 0
                self.p.note("小地图上有可以挑战的佣兵，走过去")
            elif now - self.other[1] > WAY:
                self.pass_mercenary(sign, "走不到那个佣兵", later=True)
                continue
            return goal
        return None

    def beside_mercenary(self) -> Sign | None:
        for sign in self.all_mercenaries():
            if math.dist(sign.at, self.chart.at) < REACH * UNIT:
                return sign
        return None

    def pass_mercenary(self, sign: Sign, why: str = "", later: bool = False) -> None:
        """Is done with somebody. With `later` they can still be challenged if their window opens after all."""
        if later:
            self.unopened.append(sign.at)
        if why:
            self.p.note(f"{why}，先不管这个佣兵")
            self.unchallenged += 1
        self.met.append(sign.at)
        self.other, self.other_tries, self.waits_since = None, 0, None

    def enough(self) -> bool:
        """The player can have made sure that there is one in each map. So it is worth looking for a while longer."""
        if self.all_mercenaries():
            return False
        if not super().enough():
            return False
        if not self.mercenaries or self.met:
            return True
        now = self.time()
        self.valued_at = self.valued_at or now
        return now - self.valued_at > LOOKS_ON_FOR_POTS

    def begin_again(self, why: str) -> None:
        super().begin_again(why)
        self.met.clear()
        self.unopened.clear()
        self.other, self.other_tries, self.waits_since = None, 0, None
        self.spoils = None
        if self.duel:
            self.duel.at = self.chart.at

    # ---- The window

    async def read_window(self) -> Window:
        self.p.in_front()
        await self.read_now()
        return shown(self.p.view.words, self.p.view.size)

    async def close_window(self) -> None:
        self.p.in_front()
        await self.p.press("space")
        self.planned = 0.0

    def theirs(self) -> Sign | None:
        """Who has opened a window, if they were not challenged yet."""
        those = [*self.all_mercenaries(), *map(Sign, self.unopened)]
        near = [one for one in those if self.off(one) < THEIRS * UNIT]
        return min(near, key=self.off, default=None)

    def off(self, sign: Sign) -> float:
        return math.dist(sign.at, self.chart.at)

    async def late_window(self) -> bool:
        """The window can open after nobody has waited for it any longer, or by a step that has hit somebody. If there
        is still something to win from them, that is as good as a click on them."""
        p = self.p
        window = shown(p.view.words, p.view.size)
        if window.button is None:
            return await super().late_window()
        # The next step must not begin there again.
        self.answered.append(self.clicked)
        self.halt()
        self.planned = 0.0
        sign = self.theirs() if self.mercenaries and not self.duel else None
        if sign is None or self.time() - self.fit_at > WAS_FIT:
            p.note("佣兵的窗口开着，关掉")
            await self.close_window()
            return True
        p.note(f"佣兵的窗口现在才打开，赌注 {window.wager} 金币")
        if sign.at in self.unopened:
            self.unopened.remove(sign.at)
            self.unchallenged -= 1
        if why := await self.agree(window, sign):
            await self.close_window()
            self.pass_mercenary(sign, why)
        return True

    async def challenge(self, sign: Sign) -> None:
        """Opens the window of a mercenary, chooses the best thing in the rucksack, and lets the fight begin."""
        p = self.p
        self.halt()
        now = self.time()
        self.waits_since = self.waits_since or now
        waited = now - self.waits_since
        if not self.well() and waited < RESTS:
            return
        if not self.linked:
            # The own mercenary wins without the link too, but the character does not fight alone.
            if waited <= RESTS_UNLINKED:
                return
            if not self.accompanied():
                self.pass_mercenary(sign, "没看到自己的佣兵，不敢开打", later=True)
                return
        p.companion.show("挑战佣兵……")
        self.shown = ""
        window = await self.open_window(sign)
        self.planned = 0.0
        if window.button is None:
            self.other_tries += 1
            if self.other_tries >= TRIES:
                self.pass_mercenary(sign, "点了几次，佣兵的窗口都没打开", later=True)
                self.keep_unread()
            return
        p.note(f"佣兵的窗口开了，赌注 {window.wager} 金币")
        why = await self.agree(window, sign)
        if why:
            await self.close_window()
            self.pass_mercenary(sign, why)

    def keep_unread(self) -> None:
        """Keeps what the window showed when no name could be read there, to find out later why."""
        image, self.unread = self.unread, None
        if image is not None:
            file = io.BytesIO()
            image.convert("RGB").save(file, "JPEG", quality=90)
            self.keep("unread", file.getvalue(), "没读出佣兵的名字")

    async def open_window(self, sign: Sign) -> Window:
        p = self.p
        await self.stand()
        if (window := await self.read_window()).button:
            return window
        wide = p.view.size[0] / p.view.size[1]
        way = tuple((a - b) / UNIT for a, b in zip(sign.at, self.chart.at, strict=True))
        x, y = places.window(way, wide)
        at = plate(p.view.words, p.view.size, (x, y - 2 * BODY))
        if at is None:
            # The name comes when the pointer is on them.
            asides = ((0, -0.06), (0, -0.12), (0.05, -0.08), (-0.05, -0.08))
            async for spot, image in self.around(sign, asides):
                words = await asyncio.to_thread(ocr.read, image)
                self.unread = image
                if at := plate(words, image.size, (x, y - 2 * BODY)):
                    break
                at = None
        if at is None:
            p.note("没看到佣兵的名字")
            return Window()
        if on_buttons(at) or not 0.02 < at[1] < 0.9:
            # The window could open right below the pointer.
            p.note("佣兵站得太靠下，点不了")
            return Window()
        self.unread = None
        p.in_front()
        self.pointed = at
        await control.click_at(*p.on_screen(at))
        until = self.time() + OPENS
        while self.time() < until:
            await asyncio.sleep(control.SETTLE_SECONDS)
            # The first click lets the character walk to them.
            await self.stand()
            if (window := await self.read_window()).button:
                return window
        return Window()

    async def agree(self, window: Window, sign: Sign) -> str:
        """Chooses a thing. Gives why that did not work, or nothing if the fight begins."""
        p = self.p
        if not window.wager or window.wager > MOST_WAGER:
            return f"赌注读出来是 {window.wager}，太高或者没读准"
        things = await self.things(window.button)
        if not things:
            return "佣兵背包里的东西一样也没读出来"
        said = "、".join(f"{thing.name}×{thing.many}" for thing in things)
        best = max(things, key=lambda thing: thing.worth)
        p.note(f"佣兵背包：{said}；选 {best.name}")
        for _ in range(2):
            if not window.chooses:
                await self.press_at(window.button)
                await self.point_aside()
                window = await self.read_window()
            if window.button is None:
                break
            if window.chooses:
                await self.press_at(best.at)
                await self.point_aside()
                window = await self.read_window()
                if window.button is None:
                    break
        if window.button:
            return "点了 TAKE ITEM 和物品，但没有开打，金币可能不够"
        now = self.time()
        self.duel = Duel(sign.at, now, best.name)
        self.duel.missing = [thing.name for thing in things]
        self.fights.append(best.name)
        self.pass_mercenary(sign)
        self.fight_comes()
        self.valued_at = now
        p.companion.show("和佣兵决斗……")
        p.note(f"和佣兵开打，赢了拿 {best.name}")
        return ""

    async def press_at(self, at: Point) -> None:
        self.p.in_front()
        self.pointed = at
        await control.click_at(*self.p.on_screen(at))
        await asyncio.sleep(control.SETTLE_SECONDS)

    async def point_aside(self) -> None:
        self.p.in_front()
        self.pointed = ASIDE
        control.move_pointer(*self.p.on_screen(ASIDE))
        await asyncio.sleep(control.HOVER_S)

    async def things(self, button: Point) -> list[Thing]:
        """What is in the rucksack, as the game says when the pointer is on it."""
        p, found = self.p, []
        wide = p.view.size[0] / p.view.size[1]
        await self.point_aside()
        before = await self.said(button)
        for at in rucksack(button, wide):
            p.in_front()
            self.pointed = at
            control.move_pointer(*p.on_screen(at))
            await asyncio.sleep(control.HOVER_S)
            if thing := told(await self.said(button), before, at):
                found.append(thing)
        return found

    async def said(self, button: Point) -> list[Word]:
        image = await self.picture()
        if image is None:
            return []
        width, height = image.size
        x, y = button[0] * width, button[1] * height
        left, top, right, bottom = (n * height for n in SAID)
        box = x + left, max(0, y + top), min(width, x + right), y + bottom
        return await asyncio.to_thread(ocr.read, image.crop(tuple(map(round, box))))

    # ---- The fight

    async def mind_duel(self, image: Image.Image) -> None:
        """Takes in how the fight goes."""
        duel, now = self.duel, self.time()
        if self.linked and self.well():
            self.fit_at = now
        if self.spoils and self.seen.monsters:
            self.spoils.changed, self.spoils.empty = now, 0
        if duel is None or now - duel.since < COUNTDOWN:
            return
        if self.seen.monsters:
            duel.fought = now
        if duel.fought and now - duel.read > READS:
            duel.read = now
            width, height = image.size
            left, top, right, bottom = WON_AT
            box = left * width, top * height, right * width, bottom * height
            part = image.crop(tuple(map(round, box)))
            for word in await asyncio.to_thread(ocr.read, part):
                if found := WON.search(word.text):
                    self.won += 1
                    self.p.note(f"赢了佣兵，得到 {number(found[1])} 金币")
                    self.end_duel()
                    return

    def end_duel(self) -> None:
        """What they had lies there now."""
        duel, self.duel, now = self.duel, None, self.time()
        self.valued_at = now
        if duel.fought:
            self.spoils = Spoils(self.chart.at, now, duel.missing, now)

    # ---- What they have dropped

    def at_spoils(self) -> bool:
        """Whether the character is where that lies, and stays there for it."""
        spoils = self.spoils
        if spoils is None or self.sees_far():
            return False
        if self.time() - spoils.since > SPOILS_LAST:
            self.end_spoils()
            return False
        return math.dist(spoils.at, self.chart.at) < THERE * UNIT

    def to_spoils(self, ways: Ways) -> Goal | None:
        """The way back there."""
        if self.spoils is None:
            return None
        goal = ways.to(self.spoils.at, THERE / 2)
        if goal is None or self.time() - self.spoils.since > SPOILS_LAST:
            self.end_spoils()
            return None
        return goal

    def picked_up(self, names: Iterable[str]) -> None:
        """Takes in what the character has now."""
        one = self.spoils or self.duel
        if one is None:
            return
        for name in map(letters, names):
            one.missing[:] = [
                other
                for other in one.missing
                if difflib.SequenceMatcher(None, name, letters(other)).ratio()
                < SAME_NAME
            ]
        if self.spoils:
            self.spoils.changed, self.spoils.empty = self.time(), 0

    def no_spoils(self, looked: float) -> None:
        """Takes in that a look at the ground, which began at this time, has found nothing."""
        spoils, now = self.spoils, self.time()
        if not self.at_spoils() or looked < spoils.changed:
            return
        spoils.empty += 1
        waited = now - spoils.changed
        if not spoils.missing or spoils.empty >= EMPTY_LOOKS and waited >= PATIENT:
            self.end_spoils()

    def end_spoils(self) -> None:
        spoils, self.spoils = self.spoils, None
        self.valued_at = self.time()
        if spoils.missing:
            self.p.note(f"佣兵背包里的这些没捡到：{'、'.join(spoils.missing)}")

    async def at_duel(self) -> bool:
        """Waits for the fight to begin, and for what it brings. False if there is something else to do."""
        duel, now = self.duel, self.time()
        if duel is None or self.sees_far():
            return False
        if not duel.fought:
            if now - duel.since < STARTS:
                self.halt()
                return True
            self.p.note("没看到佣兵开打")
            self.end_duel()
            return False
        if now - duel.fought < OVER:
            self.halt()
            await self.collect()
            return True
        self.p.note("和佣兵打完了，没读到输赢")
        self.end_duel()
        return False

    def dueled(self) -> str:
        """What the player is told about that at the end."""
        said = ""
        if self.fights:
            said = f"和 {len(self.fights)} 个佣兵决斗（{'、'.join(self.fights)}），"
            said += f"确认赢了 {self.won} 场。"
        missed = self.unchallenged + len(self.all_mercenaries())
        return said + (f"还有 {missed} 个佣兵没挑战成。" if missed else "")
