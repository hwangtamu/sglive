"""What the small models see in a picture of the game, as a numbered list from which the large model chooses.

The game writes on the screen what most things are: the names over the stash, the map device, people and items in the
world, and the titles, tabs, buttons and choices of its windows. A small model on this computer reads all of that in a
fraction of a second and knows to the pixel where it stands. So the large model needs no picture for most decisions, and
it never has to say where something is, only which one it means.
"""

from __future__ import annotations

import functools
import math
import re
import statistics
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from typing import NamedTuple

from companion import ocr, panels, tabs, wishes
from companion.exchange import alike
from companion.icons import Known
from companion.landmarks import FAUSTUS, GUILD_STASH, MAP_DEVICE, STASH, Match, named
from companion.ocr import Word, letters
from companion.panels import Panels, Point
from companion.tabs import Tab
from PIL import Image

Box = tuple[float, float, float, float]

# A picture is read in this height. Larger letters take longer and are read no better.
READ_HEIGHT = 1080

# The parts of the screen: a window on the left, the icons for each kind of map in the map tab of the stash and the maps
# of the chosen one, the tabs of the stash, what is between the windows, what the player has taught and the game writes
# no name over, a window on the right, and the cells of the inventory. They are listed in this order.
LEFT, KINDS, MAPS, TABS = "left", "kinds", "maps", "tabs"
MIDDLE, TAUGHT, RIGHT, BAG = "middle", "taught", "right", "bag"
ORDER = LEFT, KINDS, MAPS, TABS, MIDDLE, TAUGHT, RIGHT, BAG
# These were read, and not measured.
TEXTS = {LEFT, TABS, MIDDLE, RIGHT}
# The model has to know where these are. The others say it with their names.
PLACED = {LEFT, MIDDLE, TAUGHT, RIGHT}
CHOSEN = "（选中的）"

# All places below are measured in heights of the window, because the game draws its windows in proportion to that, and
# those on the right from the right edge.
PANEL_WIDTH, PANEL_BOTTOM = 0.615, 0.86
# Where the title of a window on the left or on the right stands, and how far off it can be. A title bar moves it down.
# Names of things in the world come close to it.
TITLE_AT, TITLE_REACH = (0.307, 0.065), (0.025, 0.035)
# A window over the whole screen, such as the Atlas, has its title at the top in the middle.
WIDE_TITLE_BELOW, WIDE_TITLE_REACH = 0.1, 0.12
# The names of all tabs of the stash stand in a column beside it (tabs.py), which begins here. Some of them stand in a
# row at the top of the stash too, so far below its title.
TABS_FROM, TABS_TO = 0.6, 0.71
TABS_ROW = 0.025, 0.065
# Nothing in the world has one of these names, so they are titles for sure.
TITLES = "WORLD", "SOCIAL", "CHARACTER", "CHALLENGES", "OPTIONS"
# Fewer than this are no column of tabs.
FEWEST_TABS = 3
# The small map in the corner with the area's name, the quests below it, and the chat above the life globe.
MAP_WIDTH, MAP_BOTTOM = 0.27, 0.27
QUESTS_WIDTH, QUESTS_BOTTOM = 0.4, 0.74
# The titles of the quests are written in capitals, like the names in the world. But all of them begin at the same
# distance from the right, and what is to be done stands right below, a little further to the right and behind a small
# sign.
QUESTS_LEFT, QUESTS_REACH, QUEST_LINE, INDENT = 0.369, 0.012, 0.03, 0.03
# A window on the left moves the chat to the side. A long message goes on in the next line.
CHAT_WIDTH, CHAT_TOP, CHAT_LINE, CHAT_INDENT = 0.8, 0.5, 0.028, 0.03
# While somebody writes there, and for a while after that, it reaches higher up. All of its lines begin at its left
# edge, and what comes next in a line stands no further away than this.
CHAT_HIGHEST, CHAT_LEFT, CHAT_NEXT = 0.2, (0.02, 0.075), 0.05
# Life and mana are written above their globes.
STATE_WIDTH, STATE_TOP, STATE_BOTTOM = 0.27, 0.69, 0.81
STATE = re.compile(r"life|shield|mana|ward|reserved|\d", re.IGNORECASE)
# Below this are the flasks, the skills and buttons that are always there. One of them takes a hideout apart.
BAR_TOP = 0.81
BAR_WORDS = frozenset(
    "shop menu edit import export reclaimall hideout reclaim all shift ctrl alt space mouse".split()
)
# What programs that watch the computer write over the game, the tabs of the inventory, and the title of the window.
NO_NAMES = frozenset(
    "gpu cpu fps ms ram latency d3d11 d3d12 vulkan inventory cosmetics pathofexile".split()
)
# What somebody says in the chat: a sign for the channel, a name, and a colon. There can be a small picture before it.
SAID = re.compile(r"^(?:.{0,4}[#$@&]|\W{0,4}%)\s*[^\W\d].*:")
# What the game says there if it does not let the character go somewhere.
REFUSALS = "Portals are disabled here", "You can't go to this area from here"
# The game explains the column of tabs with a sentence when the pointer is on it. No name has so many words.
MOST_WORDS = 6

# A description has lines that are centred below each other so exactly, and so close. The two halves of a line can be
# read as two, such as "MAP" and "(TIER 2)". The boxes around them can also overlap by so much.
SAME_CENTRE, NEXT_LINE, NEXT_WORD, OVERLAP = 0.006, 0.05, 0.02, 0.015
FEWEST_LINES = 3
# At least one of its lines has a sign that no name has, or is as long as no name is.
TELLING = re.compile(r"[:%+]|\d+\s*/\s*\d+|\bCLICK\b", re.IGNORECASE)
LONGEST_NAME = 38
MOST_TOLD, LONGEST_TOLD = 16, 600
# How many pieces lie in a cell.
STACK = re.compile(r"stack size\W*([\d.,]+)", re.IGNORECASE)
# A map is called by its tier. A rare one has a name of its own before that.
MAP_TIER = re.compile(r"\bMAP\W+TIER\W*(\d{1,2})\b", re.IGNORECASE)
# How many there are of something, before its name on the ground and behind it in the list.
COUNTED = re.compile(r"^\s*[\d.,]+\s*[x×]\s*|\s*×\s*[\d.,]+\s*$", re.IGNORECASE)
# Somebody who talks offers at least so many things to choose from.
FEWEST_CHOICES = 2

# How much of two texts has to agree if they are readings of the same one, and how little if they surely are not.
ALIKE, UNLIKE = 0.8, 0.5
# Things on one line are not read at exactly the same height.
ROW = 0.012
# By how much a thing can seem to move because it is not read the same every time, and how far another thing with the
# same name is away, as shares of the window.
JITTER, APART = 0.004, 0.06
# So many things are listed at most, so many maps, so many names on the small map, and so many names are told as news.
MOST_LISTED, MOST_MAPS, MOST_AROUND, MOST_NEWS = 200, 24, 12, 8

# What the game writes over the things that the program knows.
WORLD_NAMES = {
    "stash": STASH,
    "guildstash": GUILD_STASH,
    "mapdevice": MAP_DEVICE,
    "faustus": FAUSTUS,
    "faustusthefinancier": FAUSTUS,
}
# These stand in every hideout, and the bars over the character cover some of their letters.
ALWAYS = "STASH", "GUILD STASH", "MAP DEVICE", "WAYPOINT", "FAUSTUS"
# The middle of the small map, from the right edge of the window and from its top. The character stands there.
MAP_MIDDLE = 0.13, 0.14
DIRECTIONS = "右 右下 下 左下 左 左上 上 右上".split()


class Thing(NamedTuple):
    """Something that can be pointed at."""

    text: str
    # Its left, top, right and bottom, as shares of the window from 0 to 1.
    box: Box
    part: str = MIDDLE
    # What lies in a cell, if that is known.
    item: str = ""
    # Whether it is the tab or the kind of maps that is open.
    chosen: bool = False

    @property
    def name(self) -> str:
        return f"{self.item}（{self.text}）" if self.item else self.text

    @property
    def at(self) -> Point:
        left, top, right, bottom = self.box
        return (left + right) / 2, (top + bottom) / 2

    @property
    def in_world(self) -> bool:
        """Whether this can be a thing in the world, to which the character has to walk. The choices of somebody who
        talks are not written in capitals."""
        return self.part == TAUGHT or self.part == MIDDLE and capital(self.text)

    def within(self, words: str) -> Point:
        """Where some words stand in a longer text. The small model reads a row of buttons as one line."""
        whole, part = self.text.casefold(), words.strip().casefold()
        start = whole.find(part)
        if start < 0 or not part:
            return self.at
        left, _, right, _ = self.box
        return left + (right - left) * (start + len(part) / 2) / len(whole), self.at[1]

    def covers(self, at: Point) -> bool:
        left, top, right, bottom = self.box
        return left <= at[0] <= right and top <= at[1] <= bottom


class Scene(NamedTuple):
    """One look at the game."""

    # What can be pointed at. The first one has the number 1.
    things: tuple[Thing, ...] = ()
    # The titles of the windows on the left, over the whole screen, and on the right. Empty if there is none.
    left: str = ""
    wide: str = ""
    right: str = ""
    # The description of what the pointer is on.
    told: tuple[str, ...] = ()
    # Life and mana, if the game shows their numbers.
    state: str = ""
    # The names on the small map, and in which direction from the character they are.
    around: tuple[tuple[str, str], ...] = ()
    # The windows that were measured.
    found: Panels = Panels()

    @property
    def tab(self) -> Thing | None:
        """The tab of the stash that is open, if that can be seen."""
        return next((t for t in self.things if t.part == TABS and t.chosen), None)

    def known(self) -> list[Match]:
        """The things in the world whose names the program knows, of each the one closest to the character."""
        closest: dict[str, Point] = {}
        for thing in () if self.wide else self.things:
            name = WORLD_NAMES.get(letters(thing.text))
            if name and thing.part == MIDDLE and capital(thing.text):
                closest[name] = min(
                    thing.at,
                    closest.get(name, thing.at),
                    key=lambda at: math.dist(at, (0.5, 0.5)),
                )
        return [named(name, at) for name, at in closest.items()]

    def number(self, at: Point) -> int | None:
        """The number of what is at a point."""
        for number, thing in enumerate(self.things, 1):
            if thing.covers(at):
                return number
        return None

    def titled(self, words: str) -> bool:
        """Whether a window with these words as its title is open."""
        wanted = letters(words)
        titles = map(letters, (self.left, self.wide, self.right))
        return bool(wanted) and any(wanted in title for title in titles)

    def find(self, words: str) -> list[Thing]:
        """What can be meant by some words: a thing with the same text, one with more, or one that was misread."""
        wanted = letters(words)
        if not wanted:
            return []
        for fits in (
            lambda text: letters(text) == wanted,
            lambda text: words.strip().casefold() in text.casefold(),
            lambda text: alike(text, words) >= ALIKE,
        ):
            if found := [t for t in self.things if fits(t.item or t.text)]:
                return found
        return []


class _Piece(NamedTuple):
    """A word with its places in heights of the window."""

    text: str
    left: float
    top: float
    right: float
    bottom: float

    @property
    def x(self) -> float:
        return (self.left + self.right) / 2

    @property
    def y(self) -> float:
        return (self.top + self.bottom) / 2


def capital(text: str) -> bool:
    """Whether a text is written in capitals, as names in the world and titles are."""
    return sum(map(str.isupper, text)) > sum(map(str.islower, text))


def _says(text: str) -> bool:
    """Whether a text can be the name of something. Numbers on icons, keys and stray signs cannot."""
    plain = letters(text)
    return (
        re.search("[A-Za-z]{2}", text) is not None
        and len(set(plain)) > 1
        and re.sub(r"\d", "", plain) not in NO_NAMES
        and not SAID.search(text)
    )


def words_of(image: Image.Image) -> list[Word]:
    """All text in a picture of the window, with its places in the pixels of that picture."""
    scale = READ_HEIGHT / image.height
    if scale == 1:
        return ocr.read(image)
    size = max(1, round(image.width * scale)), READ_HEIGHT
    kind = Image.Resampling.BOX if scale < 0.8 else Image.Resampling.BICUBIC
    return [
        Word(word.text, *(side / scale for side in word[1:]))
        for word in ocr.read(image.resize(size, kind))
    ]


def column_of(image: Image.Image, words: Sequence[Word]) -> list[Tab]:
    """The tabs of the stash, if it is open. `words` is what was read in the picture."""
    high = image.height
    for word in words:
        x, y = (at / high for at in word.centre)
        near = abs(x - TITLE_AT[0]) < TITLE_REACH[0]
        if near and abs(y - TITLE_AT[1]) < TITLE_REACH[1]:
            if letters(word.text).endswith("stash"):
                return tabs.read(image, y)
    return []


def arrange(
    words: Sequence[Word],
    size: tuple[int, int],
    found: Panels = Panels(),
    matches: Sequence[Match] = (),
    column: Sequence[Tab] = (),
) -> Scene:
    """Sorts what was read by where it stands, and leaves out what nobody can click. `found`, `matches` and `column` are
    what was measured and recognized in the same picture.

    The chat is left out for another reason: strangers write there, and the large model does what it reads.
    """
    width, height = size
    wide = width / height
    told, pieces = _description(_pieces(words, height))
    has_bag = any(found.bag_cell)
    title = _title(pieces, wide - TITLE_AT[0])
    right = title and alike(title.text, "INVENTORY") >= ALIKE or has_bag
    right = "INVENTORY" if right else ""
    title = _title(pieces, TITLE_AT[0])
    if title and not (right or told or column or _in_use(title, pieces, found)):
        # The name of something in the world can stand there too.
        title = None
    left = title.text if title else ""
    title = title or _wide_title(pieces, wide)
    over = title.text if title and not left else ""
    edge = wide - PANEL_WIDTH if right else wide
    if has_bag:
        edge = min(edge, found.edge * wide)
    rows = _rows(column, pieces, height) if left else {}
    aside = _chat(pieces, bool(left))
    if not right:
        aside += _quest_titles(pieces, edge)
    chat = PANEL_WIDTH if left else 0
    parts: dict[str, list[_Piece]] = {part: [] for part in (LEFT, TABS, MIDDLE, RIGHT)}
    around, state = [], []
    for piece in pieces:
        text, x, y = piece.text, piece.x, piece.y
        corner = x < STATE_WIDTH and not left or x > wide - STATE_WIDTH and not right
        if corner and STATE_TOP < y < STATE_BOTTOM and not capital(text):
            if STATE.match(text) and ":" not in text:
                state.append(piece)
        elif any(row.left < x < row.right and abs(row.y - y) < ROW for row in rows):
            # It was read again by itself.
            continue
        elif left and x < PANEL_WIDTH and TABS_ROW[0] < y - title.y < TABS_ROW[1]:
            # The column has the names of all tabs. A name can be a number, or in any language.
            if not rows and letters(text):
                parts[LEFT].append(piece)
        elif not _says(text) or piece is title or piece in aside:
            continue
        elif left and x < PANEL_WIDTH:
            if y < PANEL_BOTTOM:
                parts[LEFT].append(piece)
        elif left and TABS_FROM < piece.left < TABS_TO and y < BAR_TOP:
            if not rows:
                parts[TABS].append(piece)
            elif capital(text) and len(text.split()) <= MOST_WORDS:
                # Somebody stands behind it.
                parts[MIDDLE].append(piece)
        elif x > edge:
            if y < PANEL_BOTTOM:
                parts[RIGHT].append(piece)
        elif y > BAR_TOP:
            name = letters(text)
            if capital(text) and len(name) > 2 and name not in BAR_WORDS:
                parts[MIDDLE].append(piece)
        elif over or capital(text):
            parts[MIDDLE].append(piece)
        elif x > edge - MAP_WIDTH and y < MAP_BOTTOM:
            around.append(piece)
        elif x > edge - QUESTS_WIDTH and MAP_BOTTOM <= y < QUESTS_BOTTOM:
            continue
        elif not (chat < x < chat + CHAT_WIDTH and y > CHAT_TOP):
            parts[MIDDLE].append(piece)
    if len(parts[TABS]) < FEWEST_TABS:
        parts[MIDDLE] += parts.pop(TABS)
        parts[TABS] = []
    if not over:
        parts[MIDDLE] = [p._replace(text=_spelled(p.text)) for p in parts[MIDDLE]]
    things = [
        Thing(piece.text, _share(piece, wide), part)
        for part in (LEFT, TABS, MIDDLE, RIGHT)
        for piece in _in_rows(parts[part])
    ]
    things += [
        Thing(row.text, _share(row, wide), TABS, chosen=chosen)
        for row, chosen in rows.items()
    ]
    icons = _icons(found)
    things = [
        thing
        for thing in things
        # The numbers on these icons are read badly.
        if not any(icon.covers(thing.at) for icon in icons if icon.part == KINDS)
    ]
    things += icons
    things += _taught(matches, things)
    things += _cells(found.bag or (), found.bag_free, found.bag_cell, BAG)
    # The numbers go up in the list, which goes from one part to the next.
    things.sort(key=lambda thing: ORDER.index(thing.part))
    return Scene(
        tuple(things[:MOST_LISTED]),
        left,
        over,
        right,
        told,
        "，".join(_lines(state)),
        tuple(_directions(around, edge)),
        found,
    )


def description(words: Sequence[Word], height: float) -> tuple[str, ...]:
    """The lines of an item's description among some words. `height` is how high the window is."""
    return _description(_pieces(words, height))[0]


def _pieces(words: Sequence[Word], height: float) -> list[_Piece]:
    return [
        _Piece(word.text.strip(), *(side / height for side in word[1:]))
        for word in words
        if word.text.strip()
    ]


def _rows(
    column: Sequence[Tab], pieces: Sequence[_Piece], height: int
) -> dict[_Piece, bool]:
    """The rows of the column, and whether each one is chosen. Those that the chat covers are left out: what strangers
    write there crosses the edge of the column."""
    rows = {}
    for tab in column:
        row = _Piece(tab.text, *(side / height for side in tab[1:5]))
        if not any(
            piece.left < row.right < piece.right - ROW and abs(piece.y - row.y) < ROW
            for piece in pieces
        ):
            rows[row] = tab.chosen
    return rows


def _quest_titles(pieces: Iterable[_Piece], edge: float) -> list[_Piece]:
    left = edge - QUESTS_LEFT
    quests = [
        piece
        for piece in pieces
        if -QUESTS_REACH < piece.left - left < INDENT and piece.y > MAP_BOTTOM
    ]
    return [
        title
        for title in quests
        if capital(title.text)
        and title.left - left < QUESTS_REACH
        and any(
            0 < line.y - title.y < QUEST_LINE and not capital(line.text)
            for line in quests
        )
    ]


def _chat(pieces: Sequence[_Piece], beside: bool) -> list[_Piece]:
    """What others say, with the lines in which a long message goes on, and what the game says between them. `beside` is
    whether a window on the left has moved all that to the side, where the names of the tabs can be.
    """
    said: list[_Piece] = []
    for piece in sorted(pieces, key=lambda piece: piece.y):
        goes_on = any(
            0 < piece.y - line.y < CHAT_LINE
            and abs(piece.left - line.left) < CHAT_INDENT
            for line in said
        )
        at_edge = (
            CHAT_LEFT[0] < piece.left < CHAT_LEFT[1]
            and piece.y > CHAT_HIGHEST
            and not (beside or capital(piece.text))
        )
        if goes_on or at_edge or SAID.search(piece.text):
            said.append(piece)
    for piece in sorted(pieces, key=lambda piece: piece.left):
        # An item in a message has another colour, and is read by itself.
        if piece not in said and any(
            abs(piece.y - line.y) < ROW and -ROW < piece.left - line.right < CHAT_NEXT
            for line in said
        ):
            said.append(piece)
    return said


def refusals(words: Iterable[Word]) -> Counter[str]:
    """How often each of the sentences can be read with which the game does not let the character go."""
    return Counter(
        known
        for word in words
        for known in REFUSALS
        # "Failed to use item: Portals are disabled here."
        if alike(word.text.split(":")[-1], known) >= ALIKE
    )


def _spelled(text: str) -> str:
    """A name in the world as the game writes it, if a letter of it was covered or misread."""
    return next((name for name in ALWAYS if alike(text, name) >= ALIKE), text)


def _share(piece: _Piece, wide: float) -> Box:
    return piece.left / wide, piece.top, piece.right / wide, piece.bottom


def _title(pieces: Iterable[_Piece], middle: float) -> _Piece | None:
    """The title of the window on one side, if there is one."""
    for piece in pieces:
        if (
            capital(piece.text)
            and len(letters(piece.text)) > 2
            and abs(piece.x - middle) < TITLE_REACH[0]
            and abs(piece.y - TITLE_AT[1]) < TITLE_REACH[1]
        ):
            return piece
    return None


def _wide_title(pieces: Iterable[_Piece], wide: float) -> _Piece | None:
    """The title of a window over the whole screen. The names of bosses stand there too."""
    for piece in pieces:
        text = letters(piece.text)
        known = text.startswith(("atlas", "world")) or "skilltree" in text
        near = abs(piece.x - wide / 2) < WIDE_TITLE_REACH
        if known and near and piece.y < WIDE_TITLE_BELOW:
            return piece
    return None


def _in_use(title: _Piece, pieces: Iterable[_Piece], found: Panels) -> bool:
    """Whether there is a window on the left, and not only something with a name where its title would be."""
    known = any(alike(title.text, name) >= ALIKE for name in TITLES)
    return (
        known
        or bool(found.kinds)
        or any(
            piece.x < PANEL_WIDTH
            and BAR_TOP < piece.y < PANEL_BOTTOM
            and letters(piece.text).startswith(("highlight", "typekeywords"))
            for piece in pieces
        )
    )


def _in_rows(pieces: Sequence[_Piece]) -> Iterator[_Piece]:
    """From the top to the bottom, and from the left to the right in each row."""
    rows: list[list[_Piece]] = []
    for piece in sorted(pieces, key=lambda piece: piece.y):
        if rows and piece.y - rows[-1][0].y < ROW:
            rows[-1].append(piece)
        else:
            rows.append([piece])
    for row in rows:
        yield from sorted(row, key=lambda piece: piece.left)


def _lines(pieces: Sequence[_Piece]) -> list[str]:
    """What stands side by side, as one text for each line."""
    lines: list[list[_Piece]] = []
    for piece in _in_rows(pieces):
        last = lines[-1][-1] if lines else None
        if last and abs(last.y - piece.y) < ROW and piece.left - last.right < 0.1:
            lines[-1].append(piece)
        else:
            lines.append([piece])
    return [" ".join(piece.text for piece in line) for line in lines]


def _description(pieces: Sequence[_Piece]) -> tuple[tuple[str, ...], list[_Piece]]:
    """The text in the box that comes up beside an item, and everything else."""
    halves = {_joined(one, two): (one, two) for one, two in _side_by_side(pieces)}
    lines = sorted([*pieces, *halves], key=lambda piece: piece.y)
    best: list[_Piece] = []
    for start, first in enumerate(lines):
        column = [first]
        for piece in lines[start + 1 :]:
            further = piece.y - column[-1].y
            if further > NEXT_LINE:
                break
            if abs(piece.x - first.x) < SAME_CENTRE and further > ROW:
                column.append(piece)
        if len(column) > len(best) and _telling(column):
            best = column
    if len(best) < FEWEST_LINES:
        return (), list(pieces)
    used = [part for piece in best for part in halves.get(piece, (piece,))]
    others = [piece for piece in pieces if piece not in used]
    return tuple(piece.text for piece in best), others


def _side_by_side(pieces: Sequence[_Piece]) -> Iterator[tuple[_Piece, _Piece]]:
    lines = sorted(pieces, key=lambda piece: piece.y)
    for start, first in enumerate(lines):
        for piece in lines[start + 1 :]:
            if piece.y - first.y > ROW / 2:
                break
            one, two = sorted((first, piece), key=lambda piece: piece.left)
            if -OVERLAP < two.left - one.right < NEXT_WORD:
                yield one, two


def _joined(one: _Piece, two: _Piece) -> _Piece:
    top, bottom = min(one.top, two.top), max(one.bottom, two.bottom)
    return _Piece(f"{one.text} {two.text}", one.left, top, two.right, bottom)


def _telling(column: Sequence[_Piece]) -> bool:
    """Whether lines below each other say something about an item. The names of tabs and drops do not."""
    return any(
        capital(piece.text)
        and (TELLING.search(piece.text) or len(piece.text) > LONGEST_NAME)
        for piece in column
    )


def _directions(names: Sequence[_Piece], edge: float) -> Iterator[tuple[str, str]]:
    """The names on the small map, and where they are from the middle of it."""
    x, y = edge - MAP_MIDDLE[0], MAP_MIDDLE[1]
    for piece in names:
        turned = math.degrees(math.atan2(piece.y - y, piece.x - x))
        yield piece.text, DIRECTIONS[round(turned / 45) % 8]


def _taught(matches: Sequence[Match], things: Sequence[Thing]) -> list[Thing]:
    """What the player has taught, unless its name can be read anyway."""
    read = {
        WORLD_NAMES.get(letters(thing.text))
        for thing in things
        if thing.part == MIDDLE and capital(thing.text)
    }
    return [
        Thing(match.landmark.label, _around(match.at, (0.01, 0.02)), TAUGHT)
        for match in matches
        if match.landmark.name not in read
        # What was found by its name is in the list already.
        and (match.points or not any(thing.covers(match.at) for thing in things))
    ]


def _around(at: Point, half: Point) -> Box:
    return at[0] - half[0], at[1] - half[1], at[0] + half[0], at[1] + half[1]


def _icons(found: Panels) -> list[Thing]:
    """What the map tab of the stash shows: the icons for the kinds of maps, the tabs of the pages, and the maps."""
    if not found.kinds:
        return []
    places = list(found.kinds.items())
    places += [(f"第{number}页", at) for number, at in enumerate(found.pages, 1)]
    icons = [
        Thing(name, _around(at, found.tile), KINDS, chosen=name == found.chosen)
        for name, at in places
    ]
    maps = _cells(found.maps or (), (), found.cell, MAPS)
    return icons + maps[:MOST_MAPS]


def _cells(
    filled: Sequence[Point], free: Sequence[Point], cell: Point, part: str
) -> list[Thing]:
    """The cells of a grid with something in them, row by row."""
    wide, high = cell
    every = [*filled, *free]
    columns = _steps([x for x, _ in every], wide / 2)
    rows = _steps([y for _, y in every], high / 2)
    cells = sorted((_step(rows, y), _step(columns, x), x, y) for x, y in filled)
    return [
        Thing(f"{row}行{column}列", _around((x, y), (wide / 2, high / 2)), part)
        for row, column, x, y in cells
    ]


def _steps(places: Iterable[float], apart: float) -> list[float]:
    steps: list[float] = []
    for place in sorted(places):
        if not steps or place - steps[-1] > apart:
            steps.append(place)
    return steps


def _step(steps: Sequence[float], place: float) -> int:
    return min(range(len(steps)), key=lambda i: abs(steps[i] - place)) + 1


def describe(scene: Scene, size: tuple[int, int]) -> str:
    """The list for the large model. `size` is what the coordinates of its answers run to."""

    def listed(number: int, thing: Thing) -> str:
        if thing.part in (MAPS, BAG):
            return f"#{number}={thing.text}{f' {thing.item}' if thing.item else ''}{meaning(thing.item)}"
        chosen = CHOSEN if thing.chosen else ""
        if thing.part == TABS:
            # Many players give their tabs numbers.
            return f"#{number}「{thing.text}」{chosen}"
        x, y = thing.at
        place = f" ({round(x * size[0])},{round(y * size[1])})"
        said = meaning(thing.text) if thing.part == MIDDLE else chosen
        return f"#{number} {thing.text}{said}{place if thing.part in PLACED else ''}"

    windows = ("左边", scene.left), ("整个屏幕", scene.wide), ("右边", scene.right)
    open_windows = [f"{side}开着「{title}」" for side, title in windows if title]
    lines = ["窗口：" + ("，".join(open_windows) or "两边都没有打开的窗口")]
    kind, maps = scene.found.chosen or "选中的那种", len(scene.found.maps or ())
    names = {
        LEFT: "左边窗口里",
        KINDS: "地图页的等级图标和分页，点一下就换",
        MAPS: f"下面格子里的地图都是 {kind}，这一页有 {maps} 张",
        TABS: "仓库的各页，点名字就换到那一页",
        MIDDLE: "窗口里" if scene.wide else "中间（世界里的名字牌，中间的窗口）",
        TAUGHT: "玩家教你认过的",
        RIGHT: "右边窗口里",
        BAG: f"背包 60 格里有 {len(scene.found.bag or ())} 格放着东西",
    }
    for part, name in names.items():
        found = [
            listed(number, thing)
            for number, thing in enumerate(scene.things, 1)
            if thing.part == part
        ]
        if part == BAG:
            named = [bool(thing.item) for thing in scene.things if thing.part == BAG]
            if not any(named):
                name += "，是什么要用 read 读"
            elif not all(named):
                name += "，没写名字的要用 read 读"
        if found:
            lines.append(f"{name}：" + "；".join(found))
    if scene.right and not scene.found.bag:
        empty = scene.found.bag is not None
        lines.append("背包是空的" if empty else "背包开着，但是没数清哪些格子有东西")
    if scene.told:
        told = " / ".join(scene.told[:MOST_TOLD])[:LONGEST_TOLD]
        lines.append(f"鼠标指着的东西的说明：{told}")
    here = {letters(thing.text) for thing in scene.things}
    away = [
        f"{name} 在{side}"
        for name, side in scene.around
        if not any(letters(name) in text for text in here)
    ]
    if away:
        named_there = "，".join(away[:MOST_AROUND])
        lines.append(f"小地图上还有（画面里没有，点不到）：{named_there}")
    if scene.state:
        lines.append(f"状态：{scene.state}")
    return "\n".join(lines)


def moved(before: Scene, after: Scene) -> Point | None:
    """How far the world has moved between two looks, because the character walks. None if nobody can tell."""

    def places(scene: Scene) -> dict[str, Point]:
        """The names that stand there only once."""
        found: dict[str, list[Point]] = {}
        for thing in scene.things:
            if thing.part == MIDDLE and capital(thing.text):
                found.setdefault(letters(thing.text), []).append(thing.at)
        return {name: at[0] for name, at in found.items() if len(at) == 1}

    first, second = places(before), places(after)
    ways = [
        (second[name][0] - first[name][0], second[name][1] - first[name][1])
        for name in first.keys() & second.keys()
    ]
    if not ways:
        return None
    # The words of a window in the middle stay where they are while the world moves behind it.
    going = [way for way in ways if math.hypot(*way) > JITTER]
    if len(going) * 3 < len(ways):
        return 0.0, 0.0
    return tuple(statistics.median(way[axis] for way in going) for axis in (0, 1))


def walked(before: Scene, after: Scene) -> bool:
    """Whether the character is somewhere else now, as far as anybody can tell."""
    way = moved(before, after)
    return way is not None and math.hypot(*way) > JITTER


def again(thing: Thing, before: Scene, after: Scene) -> Thing | None:
    """The same thing in a later look, wherever it is now. None if it is gone."""
    if thing.part in (BAG, MAPS, KINDS):
        # Each of them has a name of its own.
        names = {t.text: t for t in after.things if t.part == thing.part}
        return names.get(thing.text)
    across, down = 0.0, 0.0
    if thing.part in (MIDDLE, TAUGHT):
        across, down = moved(before, after) or (0.0, 0.0)
    if thing.part == TAUGHT:
        # It takes longer to recognize, so not every look has it. It moves with the names around it.
        left, top, right, bottom = thing.box
        box = left + across, top + down, right + across, bottom + down
        return thing._replace(box=box)
    same = [
        other
        for other in after.things
        if other.part == thing.part and alike(other.text, thing.text) >= ALIKE
    ]
    if not same:
        return None
    at = thing.at[0] + across, thing.at[1] + down
    nearest = min(same, key=lambda other: math.dist(other.at, at))
    # The one that is left of several is not the one that is gone.
    several = sum(alike(other.text, thing.text) >= ALIKE for other in before.things) > 1
    return None if several and math.dist(nearest.at, at) > APART else nearest


def still(one: Scene, two: Scene) -> bool:
    """Whether the game stands still between two looks: no window opens, and nobody walks."""
    if _windows(one) != _windows(two) or bool(one.told) != bool(two.told):
        return False
    if walked(one, two):
        return False
    first, second = (
        {letters(thing.text) for thing in scene.things if thing.part in TEXTS}
        for scene in (one, two)
    )
    return len(first & second) * 2 >= max(len(first), len(second))


def opened(before: Scene, after: Scene) -> bool:
    """Whether a window has come up."""
    pairs = zip(_windows(before), _windows(after), strict=True)
    return any(now and not was for was, now in pairs)


def covered(scene: Scene) -> bool:
    """Whether a window covers a part of the world."""
    return any(_windows(scene))


def titled(scene: Scene) -> bool:
    """Whether a window with a title is open. A conversation has none, and it cannot be told from the names of people
    who stand together, or from what the game says about a monster."""
    return bool(scene.left or scene.wide or scene.right)


# The entries of the menu that Escape opens. It stands in the middle and has no title, so neither `covered` nor
# `titled` sees it, but the keyboard belongs to it while it is there: Enter opens no chat behind it.
MENU = {"continue", "options", "exittocharacterselection", "exitpathofexile"}


def menu(scene: Scene) -> Thing | None:
    """The CONTINUE of that menu, if it is open. One entry alone can be a name in the world, so another one of them
    has to stand in the middle too."""
    entries = {
        letters(thing.text): thing
        for thing in scene.things
        if thing.part == MIDDLE
        and letters(thing.text) in MENU
        and 0.3 < thing.at[0] < 0.7
    }
    return entries.get("continue") if len(entries) > 1 else None


# The tabs above the open chat, from the left. So many have to be read in one row, which is that high in windows.
CHAT_TABS = "local", "global", "party", "whispers", "trade", "guild"
FEWEST_CHAT_TABS, CHAT_ROW = 4, 0.01


def draft(words: Iterable[Word], size: tuple[int, int], text: str) -> bool:
    """Whether `text` stands in the chat's input line, at the lower left above the life globe. What strangers say
    stands higher up, and what was sent is gone from there, so this tells whether typing has landed in the chat.
    """
    width, height = size
    return any(
        alike(word.text, text) >= ALIKE
        and word.centre[0] < width / 2
        and 0.68 * height < word.centre[1] < 0.9 * height
        for word in words
    )


def chat_button(words: Iterable[Word], size: tuple[int, int]) -> Point | None:
    """The button that closes the chat, as shares of the window. None if the chat is not open. Only then its tabs stand
    side by side, always equally far apart, and the button is where the next one would be.
    """
    width, height = size
    tabs = [
        (CHAT_TABS.index(name), word.centre)
        for word in words
        if (name := re.sub("[^a-z]", "", word.text.lower())) in CHAT_TABS
    ]
    for _, (_, y) in tabs:
        row = sorted(tab for tab in tabs if abs(tab[1][1] - y) < CHAT_ROW * height)
        (first, (left, _)), (last, (right, _)) = row[0], row[-1]
        if len({place for place, _ in row}) < FEWEST_CHAT_TABS:
            continue
        step = (right - left) / (last - first)
        if all(
            abs(x - left - (place - first) * step) < 0.2 * step for place, (x, _) in row
        ):
            return (left + (len(CHAT_TABS) - first) * step) / width, y / height
    return None


def _windows(scene: Scene) -> tuple[bool, ...]:
    # A mercenary's name and rank float together anywhere in the world.
    # A conversation has choices besides the name.
    lines = [t for t in scene.things if t.part == MIDDLE and not capital(t.text)]
    names = [t.at for t in lines if re.search(r",\s*the\s", t.text, re.IGNORECASE)]
    small = sum(
        not any(abs(t.at[0] - x) < 0.015 and 0 <= t.at[1] - y < 0.046 for x, y in names)
        for t in lines
    )
    return (
        bool(scene.left),
        bool(scene.wide),
        bool(scene.right),
        bool(scene.found.kinds),
        small >= FEWEST_CHOICES,
    )


def news(before: Scene, after: Scene) -> list[str]:
    """What has changed between two looks, in words for the large model. Empty if nothing did, as far as can be seen."""
    said = []
    for side, was, now in (
        ("左边", before.left, after.left),
        ("整个屏幕", before.wide, after.wide),
        ("右边", before.right, after.right),
    ):
        if now and not was:
            said.append(f"{side}打开了窗口「{now}」")
        elif was and not now:
            said.append(f"{side}的窗口「{was}」关上了")
        elif was and alike(was, now) < ALIKE:
            said.append(f"{side}的窗口从「{was}」换成了「{now}」")
    if measured := panels.change(before.found, after.found):
        said.append(measured)
    said += _turned(before, after)
    if on_the_way := walked(before, after):
        said.append("角色走动了")
    if after.told and after.told != before.told:
        said.append("出现了说明：" + " / ".join(after.told[:2]))
    parts = set()
    if bool(before.left) == bool(after.left):
        parts.add(LEFT)
    if bool(before.wide) == bool(after.wide):
        parts.add(MIDDLE)
    if bool(before.right) == bool(after.right):
        parts.add(RIGHT)
    for change, here, there in (
        ("新出现了", after, before),
        ("不见了", before, after),
    ):
        names = [
            thing.text
            for thing in here.things
            if thing.part in parts
            # Other names come into view on the way. What somebody offers to talk about does not.
            and not (on_the_way and thing.in_world) and not _has(there, thing)
        ]
        if names:
            more = f" 等 {len(names)} 个" if len(names) > MOST_NEWS else ""
            said.append(f"{change} " + "、".join(names[:MOST_NEWS]) + more)
    return said


def _turned(before: Scene, after: Scene) -> list[str]:
    """Whether another tab of the stash is open, or the column shows other ones."""
    first, second = (
        [letters(thing.text) for thing in scene.things if thing.part == TABS]
        for scene in (before, after)
    )
    if not (first and second):
        return []
    as_before = sum(map(str.__eq__, first, second))
    scrolled = as_before * 2 < max(len(first), len(second))
    one, two = before.tab, after.tab
    if one and two:
        elsewhere = math.dist(one.at, two.at) > JITTER and not scrolled
        if one.text != two.text or elsewhere:
            return [f"仓库从「{one.text}」页换到了「{two.text}」页"]
    return ["那列仓库页滚动了"] if scrolled else []


def _has(scene: Scene, thing: Thing) -> bool:
    return any(
        other.part == thing.part and alike(other.text, thing.text) >= ALIKE
        for other in scene.things
    )


def item_name(told: Sequence[str]) -> str:
    """The name of an item and how many there are, from its description. Empty if that cannot be told."""
    names = []
    for line in told[:2]:
        if TELLING.search(line) or len(line) > LONGEST_NAME:
            break
        names.append(line)
    stack = next((found[1] for line in told if (found := STACK.search(line))), "")
    return " ".join(names) + (f" ×{stack}" if names and stack else "")


@functools.lru_cache(maxsize=1000)
def meaning(name: str) -> str:
    """What the player calls an item of currency, in brackets. Empty for everything else.

    A small model does not know that 神圣石 is a Divine Orb, or that a sword is no currency.
    """
    name = wishes.known(COUNTED.sub("", name).strip())
    if name in wishes.ITEMS:
        return f"（通货，{wishes.spoken(name)}）"
    kind = next((kind for kind in wishes.KINDS if wishes.belongs(name, kind)), "")
    return f"（{kind}）" if kind else ""


def by_icon(name: str) -> Known | None:
    """What everything with the same icon is, from the name of one of them. None if that cannot be said: the names of
    two rings are different."""
    plain = COUNTED.sub("", name).strip()
    if tier := MAP_TIER.search(plain):
        return Known(f"Map (Tier {int(tier[1])})", stacks=False)
    if plain != name.strip() or meaning(plain):
        return Known(wishes.known(wishes.written(plain)))
    return None


def with_items(scene: Scene, items: Mapping[str, str]) -> Scene:
    """The look with the items that are known, by the names of their cells in the inventory."""
    return scene._replace(
        things=tuple(
            (
                thing._replace(item=items.get(thing.text, ""))
                if thing.part == BAG
                else thing
            )
            for thing in scene.things
        )
    )


def summary(scene: Scene) -> str:
    """What was read, for the log."""
    names = "、".join(thing.text for thing in scene.things if thing.part == MIDDLE)
    windows = "、".join(filter(None, (scene.left, scene.wide, scene.right))) or "没有"
    return f"读到 {len(scene.things)} 样，窗口 {windows}，中间 {names[:200]}"
