"""The player's item filter, which says how the game writes the names of what lies on the ground.

A filter gives what is valuable a colour of its own, so the program can see from the colours alone what is worth a walk.
Nothing here is specific to one filter: whatever the player has chosen in the game is read.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import NamedTuple

Colour = tuple[int, int, int]
# The colours of the letters and of the ground.
Look = tuple[Colour, Colour]

# Where the game keeps its settings, in the folder for documents, and the file with the name of the filter. Filters that
# somebody else keeps up to date have a folder of their own there.
GAME = Path("My Games/Path of Exile")
SETTINGS, FOLLOWED, ENDING = "production_Config.ini", "OnlineFilters", ".filter"
CHOSEN = re.compile(
    r"^[ \t]*(item_filter|item_filter_loaded_successfully)[ \t]*=[ \t]*(.+?)[ \t]*$",
    re.MULTILINE,
)

# What a rule can be about, as far as it matters here.
UNIQUE, CURRENCY, MAP, OTHER = "unique", "currency", "map", "other"
RARITIES = "Normal", "Magic", "Rare", "Unique"
# "Stackable Currency", "Delve Stackable Socketable Currency", "Currency". For a player maps are currency too, and so is
# what goes into the map device with them: "Maps", "Map Fragments" with all threads and scarabs, "Misc Map Items", and
# "Vault Keys".
MONEY = "currency", "map", "vault key"
# How the game writes something if no rule gives it a colour. Its ground lets the world shine through then.
USUAL_INK = {UNIQUE: (175, 96, 37), CURRENCY: (170, 158, 130)}
# A ground that lets no more of the world through than this has a colour of its own. From 0 to 255.
SOLID = 200

PART = re.compile(r'"([^"]*)"|(\S+)')
OPERATOR = re.compile(r"[<>=!]+")


class Rule(NamedTuple):
    """One rule of a filter that shows something."""

    kind: str
    # The items it is for, by their names or by parts of them. Empty if it is for whole classes.
    bases: tuple[str, ...] = ()
    # The colours of the letters and of the ground. No ground means that the world shines through it.
    ink: Colour | None = None
    ground: Colour | None = None

    @property
    def look(self) -> Look | None:
        """How to know it again. None if its colours do not tell it from the world around it."""
        ink = self.ink or USUAL_INK.get(self.kind)
        if not ink or not self.ground:
            return None
        # The game writes a ground that is nearly black as black, as (20, 20, 0) for the maps of low tiers.
        ground = (0, 0, 0) if max(self.ground) <= 20 else self.ground
        return ink, ground


class Filter(NamedTuple):
    """What a filter shows."""

    rules: tuple[Rule, ...] = ()
    # The names of all currency that it knows.
    money: frozenset[str] = frozenset()


NONE = Filter()


class Reader:
    """Reads the filter that is chosen in the game, and reads it again when the player has chosen another one."""

    def __init__(self, folders: Iterable[Path] | None = None) -> None:
        self.folders = tuple(places() if folders is None else folders)
        self.path: Path | None = None
        self.read_at, self.known = 0.0, NONE

    def now(self) -> Filter:
        """The filter that is in use. It is empty if there is none, or if it is not found."""
        path = chosen(self.folders)
        try:
            changed = path.stat().st_mtime if path else 0.0
            if (path, changed) != (self.path, self.read_at):
                text = path.read_text("utf-8-sig", "replace") if path else ""
                self.known = parse(text) if text else NONE
                self.path, self.read_at = path, changed
        except OSError:
            self.path, self.read_at, self.known = None, 0.0, NONE
        return self.known


def places() -> list[Path]:
    """The folders where the game can keep its settings and the filters."""
    if sys.platform == "win32":
        # Only Windows has what this module needs.
        from companion import windows

        return [windows.documents() / GAME]
    support = Path.home() / "Library/Application Support/Path of Exile"
    return [Path.home() / "Documents" / GAME, support, support / "Preferences"]


def chosen(folders: Iterable[Path]) -> Path | None:
    """The file of the filter that is chosen in the game. None if there is none."""
    folders = list(folders)
    for folder in folders:
        try:
            settings = (folder / SETTINGS).read_text("utf-8-sig", "replace")
        except OSError:
            continue
        # What was loaded last only counts if nothing is said about what is chosen.
        names = dict(CHOSEN.findall(settings))
        name = names.get("item_filter") or names.get("item_filter_loaded_successfully")
        if not name:
            continue
        # A name is no path, whatever the file says.
        name = Path(name.replace("\\", "/")).name
        for place in folders:
            for path in (
                place / name,
                place / f"{name}{ENDING}",
                place / FOLLOWED / name,
            ):
                if path.is_file():
                    return path
    return None


def parse(text: str) -> Filter:
    """The rules of a filter that show something, and what it says about currency."""
    blocks = list(_blocks(text))
    # Some rules for currency only name it.
    money = {
        name
        for _, lines in blocks
        if _about_money(lines)
        for name in _values(lines, "BaseType")
    }
    rules = [
        Rule(
            _kind(lines, money),
            _values(lines, "BaseType"),
            _colour(lines, "SetTextColor"),
            _colour(lines, "SetBackgroundColor", solid=True),
        )
        for shows, lines in blocks
        # A rule that goes on to the next one only adds something to it.
        if shows and "Continue" not in lines
    ]
    return Filter(tuple(rules), frozenset(money))


def _blocks(text: str) -> Iterator[tuple[bool, dict[str, tuple[str, ...]]]]:
    """Each block of a filter: whether it shows something, and its lines by their first words."""
    shows, lines = False, None
    for line in text.splitlines():
        parts = [quoted or plain for quoted, plain in PART.findall(_uncommented(line))]
        if not parts:
            continue
        word = parts[0]
        if word in ("Show", "Hide", "Minimal"):
            if lines is not None:
                yield shows, lines
            shows, lines = word != "Hide", {}
        elif lines is not None:
            lines[word] = tuple(parts[1:])
    if lines is not None:
        yield shows, lines


def _uncommented(line: str) -> str:
    """A line without the remark at its end. A name in quotes can have the sign for it."""
    quoted = False
    for place, sign in enumerate(line):
        if sign == '"':
            quoted = not quoted
        elif sign == "#" and not quoted:
            return line[:place]
    return line


def _values(lines: dict[str, tuple[str, ...]], word: str) -> tuple[str, ...]:
    """What a condition asks for, without the sign before it."""
    parts = lines.get(word, ())
    if parts and OPERATOR.fullmatch(parts[0]):
        # "BaseType != ..." is about everything else.
        parts = () if "!" in parts[0] else parts[1:]
    return parts


def _about_money(lines: dict[str, tuple[str, ...]]) -> bool:
    classes = _values(lines, "Class")
    return bool(classes) and all(
        any(word in name.casefold() for word in MONEY) for name in classes
    )


def _kind(lines: dict[str, tuple[str, ...]], money: set[str]) -> str:
    if _rarities(lines) == {"Unique"}:
        return UNIQUE
    classes = _values(lines, "Class")
    if classes and all(name.casefold() == "maps" for name in classes):
        return MAP
    bases = _values(lines, "BaseType")
    named = "Class" not in lines and bases and money.issuperset(bases)
    return CURRENCY if named or _about_money(lines) else OTHER


def _rarities(lines: dict[str, tuple[str, ...]]) -> set[str]:
    """The rarities that a rule is for."""
    parts = lines.get("Rarity") or RARITIES
    signs = parts[0] if OPERATOR.fullmatch(parts[0]) else ""
    named = {name.capitalize() for name in parts[bool(signs) :]} & set(RARITIES)
    if not named:
        return set(RARITIES)
    if "!" in signs:
        return set(RARITIES) - named
    places = [RARITIES.index(name) for name in named]
    found = set() if signs in ("<", ">") else named
    if "<" in signs:
        found |= set(RARITIES[: max(places)])
    if ">" in signs:
        found |= set(RARITIES[min(places) + 1 :])
    return found


def _colour(
    lines: dict[str, tuple[str, ...]], word: str, solid: bool = False
) -> Colour | None:
    """The colour that a rule sets. With `solid`, one that the world shines through does not count."""
    numbers = [int(part) for part in lines.get(word, ()) if part.isdigit()]
    if len(numbers) < 3 or solid and len(numbers) > 3 and numbers[3] < SOLID:
        return None
    red, green, blue = numbers[:3]
    return red, green, blue
