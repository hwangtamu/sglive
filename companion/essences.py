"""Monsters that essences hold prisoner.

They stand still, are of a pale blue, and have no bar over the head. The small map shows a sign of crystals where one
is, and what the game says about the monster below the pointer lists its essences. Each click breaks some of the
crystals. After three of them the monster is free, and those around it too. It drops all these essences when it dies.

A Vaal Orb can change them first, once. That can go wrong too: the monster gets out at once and stronger.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Iterable, Sequence
from typing import NamedTuple

from companion import wishes

# The last line of what the game says: "The monster is imprisoned by powerful Essences."
HELD = re.compile("impris")
ESSENCE = re.compile(f"({'|'.join(map(str.lower, wishes.TIERS))})?essenceof([a-z]+)")
# The purple ones. Only out of these a Vaal Orb can make one of those without a tier, which are found nowhere else.
PURPLE = {"Misery", "Envy", "Dread", "Scorn"}
ALIKE = 0.7


class Essence(NamedTuple):
    tier: str
    mood: str

    @property
    def spoken(self) -> str:
        return wishes.spoken(f"{self.tier} Essence of {self.mood}".strip())


def told(lines: Iterable[str]) -> list[Essence] | None:
    """The essences in what the game says about the monster below the pointer. None if it is not held by any."""
    plain = [re.sub("[^a-z]", "", line.lower()) for line in lines]
    if not any(map(HELD.search, plain)):
        return None
    moods = {mood.lower(): mood for mood in (*wishes.MOODS, *wishes.ALONE)}
    found = []
    for line in plain:
        for tier, mood in ESSENCE.findall(line):
            if known := difflib.get_close_matches(mood, moods, 1, ALIKE):
                found.append(Essence(tier.capitalize(), moods[known[0]]))
    return found


def together(*readings: Sequence[Essence]) -> list[Essence]:
    """All essences of the same monster that any of these readings has. No monster has two of the same kind."""
    found: dict[str, Essence] = {}
    for one in (one for reading in readings for one in reading):
        if one.mood not in found or not found[one.mood].tier:
            found[one.mood] = one
    return list(found.values())


def is_last(line: str) -> bool:
    """Whether this is the last line of what the game says about such a monster."""
    return HELD.search(re.sub("[^a-z]", "", line.lower())) is not None


def worth_a_vaal_orb(essences: Sequence[Essence]) -> bool:
    """Whether a Vaal Orb is used on a monster with these. One that has an essence without a tier was corrupted already,
    and then nothing can change it any more."""
    moods = {one.mood for one in essences}
    return bool(moods & PURPLE) and not moods & set(wishes.ALONE)
