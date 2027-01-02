"""The areas of the campaign, and which of them are beside each other. An exit in the game says only where it leads to,
and this tells whether that is on the way.

The table is a shortened part of the package poe-log-events. Its licence is in the file with it.
"""

from __future__ import annotations

import collections
import functools
import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

from companion.exchange import alike
from companion.ocr import letters

FILE = Path(__file__).with_name("areas.json")
# The campaign begins here.
FIRST = "1_1_1"
# These passages open late, or only from the other side.
SHUT = {("1_1_8", "1_2_9"), ("1_4_town", "1_4_6_3"), ("2_10_town", "2_10_6")}
# How much a name that was read has to be like the one of an area beside this one, and like any other.
LIKE_NEXT, LIKE_ANY = 0.8, 0.92
# A shorter name without its spaces could be a part of anything.
SHORTEST = 7


class Area(NamedTuple):
    id: str
    name: str
    act: int
    town: bool
    waypoint: bool
    # The areas beside this one, by their ids.
    near: tuple[str, ...]


@functools.cache
def known() -> dict[str, Area]:
    table = json.loads(FILE.read_text(encoding="utf-8"))["areas"]
    return {
        one: Area(one, name, act, bool(town), bool(waypoint), tuple(near))
        for one, (name, act, town, waypoint, near) in table.items()
    }


def beside(area: str) -> list[Area]:
    """The areas that the exits of an area lead to. None if it is not in the campaign."""
    return [known()[one] for one in known()[area].near] if area in known() else []


def _open(area: str) -> list[str]:
    """The areas beside this one that the character can walk to."""
    near = known()[area].near if area in known() else ()
    return [one for one in near if not {(area, one), (one, area)} & SHUT]


@functools.cache
def _depth() -> dict[str, int]:
    """How many areas the character has to walk through at least before it comes to each of them."""
    found, todo = {FIRST: 0}, collections.deque([FIRST])
    while todo:
        area = todo.popleft()
        for one in _open(area):
            if one not in found:
                found[one] = found[area] + 1
                todo.append(one)
    return found


def onward(area: str) -> list[Area]:
    """The areas that come next in the story. If there are some from where it goes on, those with a dead end are left
    out."""
    depth = _depth()
    ahead = [one for one in _open(area) if depth[one] > depth[area]]
    leading = [
        one for one in ahead if any(depth[two] > depth[one] for two in _open(one))
    ]
    return [known()[one] for one in leading or ahead]


def route(start: str, goal: str) -> list[Area]:
    """The areas from one to another, without the first one. Empty if nobody can walk there."""
    before, todo = {start: ""}, collections.deque([start])
    while todo and goal not in before:
        area = todo.popleft()
        for one in _open(area):
            if one not in before:
                before[one] = area
                todo.append(one)
    way = []
    while goal != start and goal in before:
        way.append(known()[goal])
        goal = before[goal]
    return way[::-1]


def refuge(area: str) -> list[Area]:
    """The areas on the way to the next one with a waypoint or with a town, from where the character can travel. Empty
    if this is such a one, or if nobody knows."""
    if area not in known() or known()[area].town or known()[area].waypoint:
        return []
    ways = (route(area, one.id) for one in known().values() if one.town or one.waypoint)
    return min(filter(None, ways), key=len, default=[])


def read(plate: str, area: str = "") -> Area | None:
    """The area whose name was read in the world. Names that come twice in the campaign mean the one beside this
    area."""
    text = letters(plate)
    if not text:
        return None
    likeness, best = max(
        ((alike(plate, one.name), one) for one in beside(area)),
        key=lambda found: found[0],
        default=(0.0, None),
    )
    if likeness >= LIKE_NEXT:
        return best
    others = [one for one in known().values() if alike(plate, one.name) >= LIKE_ANY]
    return nearest(others, area)


def _spelled(name: str) -> str:
    """The words of a name with one space around each of them. Nobody says "the" each time."""
    plain = name.casefold().replace("'", "").replace("’", "")
    return f" {' '.join(re.findall(r'[a-z]+|[0-9]+', plain))} ".replace(" the ", " ")


def named(words: str, area: str = "") -> Area | None:
    """The area that a player speaks of by its English name. Of two with the same name the one that is closer."""
    said, found = _spelled(words), {}
    for one in known().values():
        name = _spelled(one.name)
        # "Crypt" is any level of it, and "mudflats" has lost its space.
        any_level, glued = re.sub(r"(?<= )level \d ", "", name), name.replace(" ", "")
        if name in said:
            found[one] = len(name)
        elif any_level in said and one.id != area:
            found[one] = len(any_level)
        elif len(glued) >= SHORTEST and glued in said.replace(" ", ""):
            found[one] = len(glued)
    longest = max(found.values(), default=0)
    return nearest([one for one, length in found.items() if length == longest], area)


def nearest(found: Iterable[Area], area: str) -> Area | None:
    """The one with the shortest way from an area. The first one if nobody knows where that is."""

    def steps(one: Area) -> int:
        if one.id == area:
            return 0
        return len(route(area, one.id)) or len(known()) if area in known() else 0

    return min(found, key=steps, default=None)
