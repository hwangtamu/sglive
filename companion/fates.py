"""The league of patch 3.30: cards that are called fates make the boss of a map stronger, and what it drops better.

Cauldrons in a map offer some of these cards each, of which the player takes one. Beside the boss the player can invoke
up to three of them. What a card brings is not in its name but in the icons below it, and those differ each time. The
game says what an icon stands for while the pointer is on it, and how many of the same it takes. So everything is read.
"""

from __future__ import annotations

import asyncio
import itertools
import re
from collections import Counter
from collections.abc import Sequence
from typing import TYPE_CHECKING, NamedTuple

from companion import control, ocr
from companion.ocr import Word, letters
from PIL import Image

if TYPE_CHECKING:
    from companion.play import Player

Point = tuple[float, float]

# What is written over a cauldron, and over the witch beside the boss. The windows that these bring up have this button.
POT, WITCH, BUTTON = "selectafate", "invokefates", "confirm"
CHOOSE, INVOKE = "choose", "invoke"
# Everything is measured in heights of the window, from its middle and from that button. The names of the cards that are
# offered are so far above the button, and those of the player's own so far below it.
OFFERED, OWN = (-0.38, -0.31), (0.06, 0.125)
# Cards stand side by side, each half of this to one side of the middle. The icons are so far below the name.
HALF_CARD, OFF, ICONS = 0.0599, 0.012, 0.281
# The player can have four of them, and then the outer ones are so many halves away from the middle.
FARTHEST = 6
# One icon is in the middle of its card, two are so far to both sides, and of three the outer ones are twice as far.
ICON, DISC, BRIGHT = 0.0236, 0.009, 105
# So much of the disc of an icon is light at least.
FILLED = 0.12
# How many cards the player has, out of how many cauldrons in this map, is written above a picture of cards beside the
# skills: so far from the right edge of the window, and between these heights. It is not there before the first card.
COUNTER, COUNTER_HIGH, LARGER = (0.639, 0.5), (0.8333, 0.9167), 4
# The places in the window for invoking.
PLACES, PLACES_UP = (-0.36, 0.0, 0.36), -0.245
MOST = 3
# Where nothing says anything about itself, and how long the game takes to say something and to open a window.
ASIDE = 0.23, 0.5
SAYS_IN, OPENS_IN, TRIES = 0.25, 3.0, 2
# How often the game is asked what an icon stands for.
ASKS = 3

COUNT = re.compile(r"^(\d)\s*/\s*(\d)$")
NUMBERS = {"two": 2, "three": 3, "four": 4, "2": 2, "3": 3, "4": 4}
SAYS = re.compile(r"empowered", re.IGNORECASE)
# Elsewhere in the window the same word stands before what the boss will do to the player.
DROPS = re.compile(r"\bdrops?\b", re.IGNORECASE)
CLAIM = re.compile(r"claim.*?(two|three|four|\d)", re.IGNORECASE)
# What the rewards are worth to the player: a lot of currency and threads, and what is rare. The first one that fits
# counts.
WORTH = (
    (r"divine|mirror|fracturing|hinekora|annulment|exalted", 14),
    (r"valuable currency|currency.*valuable", 12),
    (r"exceptional", 10),
    (r"threads?\b", 7),
    (r"quantity", 7),
    (r"item rarity", 5),
    (r"currency", 7),
    (r"stacked deck|divination", 5),
    (r"gems?\b", 3),
    (r"maps?\b", 2.5),
    (r"unique", 2),
    (r"\brare\b", 0.7),
    (r"gold", 1),
)
# What nobody has thought of is a surprise, and more than so many of something is better.
SURPRISE, MANY = 2.5, 1.6
# How much half a set is worth while there are cauldrons left, for each part of it that is there.
HOPE = 0.5


class Reward(NamedTuple):
    what: str
    needed: int = 1

    @property
    def worth(self) -> float:
        said = self.what.lower()
        worth = next((n for part, n in WORTH if re.search(part, said)), SURPRISE)
        return worth * (MANY if re.search(r"\bmany\b|hoard", said) else 1)


class Card(NamedTuple):
    name: str
    # Where the name stands in the window.
    at: Point
    rewards: tuple[Reward, ...] = ()


class Shown(NamedTuple):
    """One of the two windows, or none of them if `kind` is empty."""

    kind: str = ""
    button: Point = (0.5, 0.5)
    offered: tuple[Card, ...] = ()
    own: tuple[Card, ...] = ()
    # How many cauldrons are left after this one.
    left: int = 1


# ---- What is worth what


def rewards(cards: Sequence[Card]) -> Counter[Reward]:
    """How many of each icon these cards bring when they are invoked in this order. The second copy of a card counts for
    nothing, but triples what the first one brings."""
    copies, found = Counter(card.name for card in cards), Counter()
    for card in {card.name: card for card in reversed(cards)}.values():
        for reward in card.rewards:
            found[reward] += 3 if copies[card.name] > 1 else 1
    return found


def value(cards: Sequence[Card], left: int = 0) -> float:
    """What the boss drops for these cards. While there are cauldrons left, a part of a set counts too."""
    total = 0.0
    for reward, count in rewards(cards).items():
        total += reward.worth * (count // reward.needed)
        missing = reward.needed - count % reward.needed
        if count % reward.needed and missing <= left:
            total += HOPE * reward.worth * (count % reward.needed) / reward.needed
    return total


def best(cards: Sequence[Card], left: int = 0) -> tuple[Card, ...]:
    """The cards to invoke, in their order. Of equal ones the most, because each makes it likelier that the boss leaves
    something that only it has."""
    ways = (
        way
        for count in range(min(MOST, len(cards)) + 1)
        for way in itertools.permutations(cards, count)
    )
    return max(ways, key=lambda way: (round(value(way, left), 3), len(way)))


def pick(offered: Sequence[Card], own: Sequence[Card], left: int) -> Card:
    """The card to take."""

    def gain(card: Card) -> tuple[float, float]:
        those = [*own, card]
        return value(best(those, left), left), sum(one.worth for one in card.rewards)

    return max(offered, key=gain)


# ---- Reading


def shown(words: Sequence[Word], size: tuple[int, int]) -> Shown:
    """Which of the two windows is open, and the cards in it without what they bring."""
    width, height = size
    button = next((word for word in words if letters(word.text) == BUTTON), None)
    if button is None:
        return Shown()
    x, y = button.centre
    if abs(x - width / 2) > 0.05 * height:
        return Shown()
    said = {letters(word.text) for word in words if word.centre[1] < y}
    kind = INVOKE if WITCH in said else CHOOSE if "fates" in said else ""
    if not kind:
        return Shown()

    def row(least: float, most: float) -> tuple[Card, ...]:
        cards = []
        for word in words:
            aside = (word.centre[0] - width / 2) / height
            steps = round(aside / HALF_CARD)
            down = (word.centre[1] - y) / height
            if (
                letters(word.text) not in (POT, WITCH)
                and least < down < most
                and abs(steps) <= FARTHEST
                and abs(aside - steps * HALF_CARD) < OFF
                and re.fullmatch(r"[A-Za-z][A-Za-z' -]+", word.text)
            ):
                middle = width / 2 + steps * HALF_CARD * height
                at = middle / width, word.centre[1] / height
                cards.append(Card(word.text, at))
        return tuple(sorted(cards, key=lambda card: card.at))

    counts = [found for word in words if (found := COUNT.match(word.text.strip()))]
    left = max(0, int(counts[0][2]) - int(counts[0][1]) - 1) if counts else 1
    offered = row(*OFFERED) if kind == CHOOSE else ()
    return Shown(kind, (x / width, y / height), offered, row(*OWN), left)


def icons(image: Image.Image, card: Card) -> list[Point]:
    """Where the icons of a card are."""
    import numpy as np

    width, height = image.size
    x, y = card.at[0] * width, (card.at[1] + ICONS) * height
    half = round(DISC * height)

    def filled(steps: int) -> float:
        middle, most = round(x + steps * ICON * height), 0.0
        # The card below the pointer is a little higher.
        for down in (-0.01, -0.005, 0, 0.005, 0.01):
            line = round(y + down * height)
            box = middle - half, line - half, middle + half, line + half
            part = np.asarray(image.crop(box).convert("RGB")).max(axis=-1)
            most = max(most, float((part > BRIGHT).mean()))
        return most

    if min(filled(-1), filled(1)) > FILLED:
        steps = (-1, 1)
    elif min(filled(-2), filled(2), filled(0)) > FILLED:
        steps = (-2, 0, 2)
    else:
        steps = (0,) if filled(0) > FILLED else ()
    return [((x + one * ICON * height) / width, y / height) for one in steps]


def held(image: Image.Image) -> tuple[int, int] | None:
    """How many cards the player has, and out of how many. None if that is not written there."""
    width, height = image.size
    left, right = (round(width - at * height) for at in COUNTER)
    top, bottom = (round(at * height) for at in COUNTER_HIGH)
    part = image.crop((left, top, right, bottom)).convert("RGB")
    size = part.width * LARGER, part.height * LARGER
    for word in ocr.read(part.resize(size, Image.Resampling.BICUBIC)):
        if found := COUNT.match(word.text.strip()):
            many, all_ = int(found[1]), int(found[2])
            if many <= all_:
                return many, all_
    return None


def said(lines: Sequence[str], begins: re.Pattern = SAYS) -> Reward | None:
    """What the game says about an icon: "Empowered Monster will drop an additional Exceptional Gem", and below that "To
    claim this reward, invoke three copies of it"."""
    first = next((n for n, line in enumerate(lines) if begins.search(line)), None)
    if first is None:
        return None
    for n in range(first + 1, min(len(lines), first + 4)):
        if found := CLAIM.search(lines[n]):
            what = " ".join(lines[first:n])
            return Reward(_plain(what), NUMBERS.get(found[1].lower(), 1))
    return Reward(_plain(lines[first]))


def in_line(words: Sequence[Word], height: int) -> list[str]:
    """What the game says about an icon has all its lines in the middle of one box. The chat goes on beside that, and
    the button is below."""
    first = next((word for word in words if SAYS.search(word.text)), None)
    return [
        word.text
        for word in words
        if letters(word.text) != BUTTON
        and (not first or abs(word.centre[0] - first.centre[0]) < 0.03 * height)
    ]


def _plain(what: str) -> str:
    start = r"^.*?\b(?:will\s+(?:drop\s+)?|has\s+(?=(?:\w+ly\s+)?increased))"
    what = re.sub(start, "", what.strip(), flags=re.IGNORECASE)
    return re.sub(r"^(?:an?\s+)?additional\s+", "", what, flags=re.IGNORECASE).strip()


# ---- Doing it


class Fates:
    """What there is to do in both windows."""

    def __init__(self, player: Player) -> None:
        self.p = player
        # The cards that were taken and what they bring, so that nobody has to read that again. And the names of those
        # of which not everything could be read.
        self.taken: list[Card] = []
        self.unsure: set[str] = set()

    async def look(self) -> Shown:
        """What is open. The pointer goes away first, because what the game says about a card covers the names."""
        p = self.p
        p.in_front()
        control.move_pointer(*p.on_screen(ASIDE))
        await asyncio.sleep(SAYS_IN)
        p.view = await p.look()
        return shown(p.view.words, p.view.size)

    async def wait(self, kind: str) -> Shown:
        """Waits until this window is open. The character walks there first."""
        for _ in range(round(OPENS_IN / 0.5)):
            await asyncio.sleep(0.3)
            if (now := await self.look()).kind == kind:
                return now
        return Shown()

    async def read(self, cards: Sequence[Card]) -> list[Card]:
        """The same cards with what they bring."""
        p, found = self.p, []
        if not cards:
            return found
        # What the game says about the last icon would cover others.
        await self.aside()
        view = await asyncio.to_thread(p.desktop.view, p.process)
        for card in cards:
            if known := self.known(card, cards):
                found.append(card._replace(rewards=known))
                continue
            there = icons(view.image, card)
            brings = [reward for at in there if (reward := await self.ask(card, at))]
            if not there or len(brings) < len(there):
                p.note(f"{card.name}：{len(there)} 个奖励图标，读出 {len(brings)} 个")
                self.unsure.add(card.name)
            found.append(card._replace(rewards=tuple(brings)))
        return found

    def known(self, card: Card, cards: Sequence[Card]) -> tuple[Reward, ...]:
        """What one of the player's cards brings, if it was read before and no other one has its name."""
        same = [one for one in self.taken if one.name == card.name]
        alone = sum(one.name == card.name for one in cards) == 1
        alone = alone and card.name not in self.unsure
        return same[0].rewards if alone and len(same) == 1 else ()

    async def aside(self) -> None:
        self.p.in_front()
        control.move_pointer(*self.p.on_screen(ASIDE))
        await asyncio.sleep(SAYS_IN)

    async def ask(self, card: Card, at: Point) -> Reward | None:
        """What an icon stands for. The game can take a while to say so, and then it is asked again."""
        p = self.p
        for tries in range(ASKS):
            if tries:
                await self.aside()
            p.in_front()
            control.move_pointer(*p.on_screen(at))
            await asyncio.sleep(SAYS_IN * (1 + tries))
            now = await asyncio.to_thread(p.desktop.view, p.process)
            lines = await asyncio.to_thread(self.lines, now.image, card, at)
            if reward := said(lines):
                return reward
            # There may be no room for it below the icon.
            lines = await asyncio.to_thread(self.lines, now.image)
            if reward := said(lines, DROPS):
                return reward
        return None

    @staticmethod
    def lines(
        image: Image.Image, card: Card | None = None, at: Point = (0.5, 0.5)
    ) -> list[str]:
        """What stands around an icon, or in the whole window, from top to bottom. Above the name of the card is only
        what the game says about it."""
        width, height = image.size
        box = 0, 0, width, height
        if card:
            box = (
                max(0, at[0] * width - 0.6 * height),
                (card.at[1] + 0.015) * height,
                min(width, at[0] * width + 0.6 * height),
                min(height, (at[1] + 0.13) * height),
            )
        words = ocr.read(image.crop(tuple(map(round, box))))
        return in_line(sorted(words, key=lambda word: word.top), height)

    async def press(self, at: Point) -> None:
        self.p.in_front()
        await control.click_at(*self.p.on_screen(at))
        await asyncio.sleep(control.SETTLE_SECONDS)

    async def confirm(self, now: Shown) -> bool:
        """Clicks the button. Whether the window has closed then."""
        for _ in range(TRIES):
            await self.press(now.button)
            if not (await self.look()).kind:
                return True
        return False

    async def close(self) -> None:
        """Closes the window without taking anything. This key closes all of them, also one that could not be read."""
        self.p.in_front()
        await self.p.press("space")

    async def take(self) -> str:
        """Takes the best card that a cauldron offers. Gives its name, or nothing if that did not work."""
        now = await self.wait(CHOOSE)
        if not now.offered:
            await self.close()
            return ""
        own = await self.read(now.own)
        # A card that is offered can have the name of one of the player's and bring something else.
        taken, self.taken = self.taken, []
        offered = await self.read(now.offered)
        self.taken = taken
        for card in offered:
            self.p.note(f"命运：{told(card)}")
        card = pick(offered, own, now.left)
        for _ in range(TRIES):
            await self.press(card.at[:1] + (card.at[1] + ICONS / 2,))
            if await self.confirm(now):
                self.p.note(f"选了命运：{told(card)}")
                self.taken.append(card)
                return card.name
        await self.close()
        return ""

    async def invoke(self) -> list[str] | None:
        """Invokes the best of the cards that the player has. Gives their names, or None if that did not work."""
        now = await self.wait(INVOKE)
        if not now.kind:
            return None
        cards = best(await self.read(now.own))
        if not cards:
            await self.close()
            return []
        for count, card in enumerate(cards):
            if not await self.place(card, len(now.own) - count, count):
                self.p.note(f"{card.name} 没放上去")
                await self.close()
                return None
        if not await self.confirm(now):
            await self.close()
            return None
        self.p.note(f"用了命运：{'；'.join(map(told, cards))}")
        return [card.name for card in cards]

    async def place(self, card: Card, before: int, count: int) -> bool:
        """Puts a card where it is invoked. The player had so many before, and so many are there already."""
        p = self.p
        at = card.at[0], card.at[1] + ICONS / 2
        await self.press(at)
        if len((await self.look()).own) < before:
            p.note(f"{card.name}：点一下就放上去了")
            return True
        # It may have to be drawn there.
        width, height = p.view.size
        to = 0.5 + PLACES[count] * height / width, 0.535 + PLACES_UP
        p.in_front()
        await control.drag_to(*p.on_screen(at), *p.on_screen(to))
        await asyncio.sleep(control.SETTLE_SECONDS)
        if len((await self.look()).own) < before:
            p.note(f"{card.name}：拖过去放上的")
            return True
        return False


def told(card: Card) -> str:
    """A card in words for the player."""
    brings = "，".join(
        one.what + (f"（要 {one.needed} 个）" if one.needed > 1 else "")
        for one in card.rewards
    )
    return f"{card.name}（{brings or '没读出奖励'}）"
