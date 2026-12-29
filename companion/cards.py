"""Reads what the game says about a map: its tier, how rare it is, and what makes it dangerous.

A white map and a rare one of the same tier have the same icon. Only the description tells them apart, and in it the
colour of the name. It comes up while the pointer rests on the map.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from difflib import SequenceMatcher
from typing import NamedTuple

from companion import scene
from companion.exchange import Point, alike, scan
from companion.ocr import Word, letters
from PIL import Image

# How rare an item is. The game writes its name in grey, blue, yellow or brown.
NORMAL, MAGIC, RARE, UNIQUE = "normal", "magic", "rare", "unique"
# The brightest pixels of a word show its colour best. The others lie at the edges of the letters or between them.
BRIGHTEST = 0.93
# Small letters lose a lot of their colour in a picture that was made smaller. What is left of it still says enough: if
# red, green and blue are closer together than this it is grey, and in brown there is less green than so much of the
# red.
GREY, YELLOW = 0.9, 0.89
# Where the description stands: above the map if there is room, or else anywhere around it. Its lines are all in its
# middle and reach no further than so far to both sides, and two pieces of one line stand no lower than this. In heights
# of the window.
ABOVE, AROUND = (-0.45, -0.6, 0.45, 0.0), (-1.2, -1.0, 1.0, 1.0)
WIDE, SAME_LINE = 0.21, 0.007
# The first line below the name, and the one below which stands how a map is used. The name itself is easily misread:
# "Map" and "(Tier 6)" stand far apart in it. The monsters of the first tier have the level after this one.
LEVEL, USE = "Monster Level", "Travel to a Map of this tier"
BEFORE_FIRST = 67
# These stand on a line of their own. A map that is corrupted cannot be changed any more.
UNIDENTIFIED, CORRUPTED = "Unidentified", "Corrupted"
# How much a line is like one of these, and how much a part of the text is like a property.
LINE_ALIKE, PART_ALIKE = 0.8, 0.84

# What can be avoided: what players call it, and what the game writes.
LIFE = "生命|魔力|能量护盾|血|蓝|盾"
NO_REGENERATION = "不能回复生命、魔力"
MODS = {
    NO_REGENERATION: (
        f"(?:回复|恢复|再生|回(?={LIFE}))(?:{LIFE})*(?:(?:和|与|跟|或|、|/)(?:{LIFE}))*|regen\\w*",
        "cannot Regenerate",
    ),
    "反射伤害": ("反射(?:伤害)?|反伤|反弹|reflect\\w*", "Monsters reflect"),
    "不能偷取": ("偷取|吸血|吸蓝|leech\\w*", "cannot be Leeched"),
    "时空锁链": (
        "时空(?:锁链)?|时链|temporal(?: chains)?",
        "Cursed with Temporal Chains",
    ),
    "元素要害": (
        "元素(?:要害|弱点)|elemental weakness",
        "Cursed with Elemental Weakness",
    ),
    "脆弱": ("脆弱|vulnerability", "Cursed with Vulnerability"),
    "两个首领": (
        "(?:两|双|2)个?(?:首领|老大|王|boss(?:es)?)|two bosses",
        "two Unique Bosses",
    ),
}
# What this player never wants to have.
USUAL = (NO_REGENERATION,)


class Card(NamedTuple):
    """What the game says about a map."""

    tier: int
    rarity: str
    # The lines below its name, up to how it is used.
    lines: tuple[str, ...] = ()

    @property
    def unread(self) -> bool:
        """Whether nobody knows its properties yet."""
        return self._line(UNIDENTIFIED)

    @property
    def fixed(self) -> bool:
        """Whether no orb can change it any more."""
        return self.rarity == UNIQUE or self._line(CORRUPTED)

    def bad(self, avoid: Iterable[str]) -> list[str]:
        """Which of these properties it has."""
        text = letters("".join(self.lines))
        return [name for name in avoid if _within(text, letters(MODS[name][1]))]

    def like(self, other: Card) -> bool:
        """Whether both say the same. No line is read the same every time."""
        same = (self.tier, self.rarity) == (other.tier, other.rarity)
        return same and alike("".join(self.lines), "".join(other.lines)) >= PART_ALIKE

    def _line(self, words: str) -> bool:
        return any(alike(line, words) >= LINE_ALIKE for line in self.lines)

    def __str__(self) -> str:
        return f"T{self.tier} {self.rarity}：{' / '.join(self.lines)}"


def read(image: Image.Image, at: Point) -> Card | None:
    """What stands about the map at a point, on which the pointer rests. None if nothing does."""
    x, y, high = at[0] * image.width, at[1] * image.height, image.height
    for left, top, right, bottom in (ABOVE, AROUND):
        box = x + left * high, y + top * high, x + right * high, y + bottom * high
        if card := among(scan(image, box, high), image, x):
            return card
    return None


def among(words: Sequence[Word], image: Image.Image, x: float) -> Card | None:
    """The map whose description is among some words of a picture. If there are several, it is the one that is closest
    to this place across it, in pixels."""
    levels = [
        word
        for word in words
        if alike(re.sub(r"\d", "", word.text), LEVEL) >= LINE_ALIKE
    ]
    if not levels:
        return None
    level = min(levels, key=lambda word: abs(word.centre[0] - x))
    rows = _rows(words, level.centre[0], image.height)
    lines = [" ".join(word.text.strip() for word in row) for row in rows]
    first = next(n for n, row in enumerate(rows) if level in row)
    if not first:
        return None
    if tier := scene.MAP_TIER.search(lines[first - 1]):
        tier = int(tier[1])
    elif number := re.search(r"(\d+)\D*$", lines[first]):
        tier = int(number[1]) - BEFORE_FIRST
    else:
        return None
    uses = (n for n, line in enumerate(lines) if _begins(line, USE))
    last = next(uses, len(lines))
    return Card(tier, _rarity(image, rows[first - 1]), tuple(lines[first:last]))


def _begins(line: str, words: str) -> bool:
    return alike(line[: len(words)], words) >= LINE_ALIKE


def _rows(words: Sequence[Word], middle: float, high: float) -> list[list[Word]]:
    """The lines of a description from the top down. Each can have been read in several pieces."""
    rows = list[list[Word]]()
    for word in sorted(words, key=lambda word: word.centre[1]):
        if max(middle - word.left, word.right - middle) > WIDE * high:
            continue
        if rows and word.centre[1] - rows[-1][0].centre[1] < SAME_LINE * high:
            rows[-1].append(word)
        else:
            rows.append([word])
    return [sorted(row, key=lambda word: word.left) for row in rows]


def _rarity(image: Image.Image, name: Sequence[Word]) -> str:
    """How rare something is, by the colour of its name."""
    import numpy as np

    parts = [image.crop([round(side) for side in word[1:]]) for word in name]
    pixels = np.concatenate(
        [np.asarray(part, dtype=np.float32).reshape(-1, 3) for part in parts]
    )
    bright = pixels.sum(axis=1)
    ink = np.median(pixels[bright >= np.quantile(bright, BRIGHTEST)], axis=0)
    red, green, blue = map(float, ink)
    if min(ink) > GREY * max(ink):
        return NORMAL
    if blue > max(red, green):
        return MAGIC
    return RARE if green > YELLOW * red else UNIQUE


def _within(text: str, part: str) -> bool:
    """Whether something like the part stands in a text. A letter or two can be misread."""
    if part in text:
        return True
    matcher = SequenceMatcher(None, "", part, autojunk=False)
    for start in range(len(text) - len(part) + 1):
        matcher.set_seq1(text[start : start + len(part)])
        if (
            matcher.real_quick_ratio() >= PART_ALIKE
            and matcher.quick_ratio() >= PART_ALIKE
            and matcher.ratio() >= PART_ALIKE
        ):
            return True
    return False
