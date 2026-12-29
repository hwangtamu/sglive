"""Reading what the game says about a map: how rare it is, by the colour of its name, and which properties it has."""

from __future__ import annotations

import io

import pytest

pytest.importorskip("cv2")

from companion import cards, stow
from companion.cards import MAGIC, NO_REGENERATION, NORMAL, RARE, UNIQUE, Card
from companion.ocr import Word
from PIL import Image, ImageDraw
from test_companion_exchange import reader  # noqa: F401
from tests import chartroom
from tests.chartroom import (
    CHAINS,
    INKS,
    LIFE,
    REFLECT,
    TWO_BOSSES,
    Chart,
    Chartroom,
    at_home,
    cell,
)
from tests.hideout import HEIGHT, WIDTH, Item, font

CHARTS = [
    Chart(6),
    Chart(3, MAGIC, (LIFE,)),
    Chart(6, RARE, (LIFE, chartroom.NO_REGENERATION)),
    Chart(16, RARE, (CHAINS, TWO_BOSSES, REFLECT)),
    Chart(10, UNIQUE, (LIFE,)),
    Chart(7, RARE, (LIFE,), unread=True),
    Chart(8, RARE, (LIFE,), corrupted=True),
]


def shown(game: Chartroom, number: int) -> Image.Image:
    """The window with the pointer on a cell of the inventory."""
    game.bag_open = True
    game.pointer = tuple(at * size for at, size in zip(cell(number), (WIDTH, HEIGHT)))
    return Image.open(io.BytesIO(game.capture(0).jpeg)).convert("RGB")


def check(game: Chartroom, chart: Chart) -> None:
    game.bag[7] = chart
    card = cards.read(shown(game, 7), cell(7))
    assert (card.tier, card.rarity) == (chart.tier, chart.rarity)
    assert card.unread == chart.unread
    assert card.fixed == (chart.corrupted or chart.rarity == UNIQUE)
    called = {
        chartroom.NO_REGENERATION: NO_REGENERATION,
        CHAINS: "时空锁链",
        TWO_BOSSES: "两个首领",
        REFLECT: "反射伤害",
    }
    # Nobody can say what an unidentified map has.
    there = {called[mod] for mod in chart.mods if mod in called and not chart.unread}
    assert set(card.bad(cards.MODS)) == there


@pytest.mark.parametrize("chart", CHARTS)
def test_what_the_game_says_about_a_map(chart: Chart, monkeypatch, tmp_path) -> None:
    check(at_home(Chartroom(), monkeypatch, tmp_path), chart)


def test_descriptions_are_read_from_the_picture(
    reader: None, monkeypatch, tmp_path  # noqa: F811
) -> None:
    game = at_home(Chartroom(), monkeypatch, tmp_path, reader=True)
    for chart in CHARTS:
        check(game, chart)
    game.bag[7] = Item("Orb of Alchemy", 3)
    assert cards.read(shown(game, 7), cell(7)) is None


def test_a_map_is_known_by_its_tier(monkeypatch, tmp_path) -> None:
    """ "Monster Pack Size" looks a lot like the line that says how many pieces a stack has."""
    game = at_home(Chartroom(), monkeypatch, tmp_path)
    game.bag[7] = Chart(7, RARE, ("MONSTER PACK SIZE: +15% (AUGMENTED)", LIFE))
    found = stow.tip(shown(game, 7), cell(7))
    assert found == stow.Tip("Map (Tier 7)", 0, stacks=False)
    game.bag[7] = Item("Orb of Alchemy", 3)
    assert stow.tip(shown(game, 7), cell(7)) == stow.Tip("Orb of Alchemy", 3)


@pytest.mark.parametrize("high", [600, 768, 1000, 1080, 1440, 2160])
@pytest.mark.parametrize("quality", [75, 92])
def test_small_letters_lose_their_colour(high: int, quality: int) -> None:
    title = "MAP (TIER 6)"
    for rarity, ink in INKS.items():
        for shift in range(8):
            image = Image.new("RGB", (high, high // 5), (12, 12, 12))
            pen, at = ImageDraw.Draw(image), (
                high / 2 + shift / 4,
                high / 10 + shift / 8,
            )
            pen.text(at, title, ink, font(0.0145 * high), "mm")
            word = Word(title, *pen.textbbox(at, title, font(0.0145 * high), "mm"))
            output = io.BytesIO()
            image.save(output, "JPEG", quality=quality)
            assert cards._rarity(Image.open(output).convert("RGB"), [word]) == rarity


def row(text: str, down: int, across: int = 500, ink: str = "#c8c8c8") -> Word:
    """A line of a description in a picture that is 1000 high."""
    half = 4 * len(text)
    return Word(text, across - half, down - 7, across + half, down + 7)


def told(*words: Word, x: float = 500) -> Card | None:
    return cards.among(words, Image.new("RGB", (1700, 1000), "#c8c8c8"), x)


def test_lines_that_were_read_in_pieces() -> None:
    level, use = row("MONSTER LEVEL: 73", 120), row("TRAVEL TO A MAP OF THIS TIER", 200)
    # The number of the tier is missing.
    pieces = [row("MAP", 101, 460), row("(TIER", 99, 540)]
    assert told(*pieces, level, use) == Card(6, NORMAL, ("MONSTER LEVEL: 73",))
    pieces = [row("(TIER 16)", 99, 540), row("MAP", 101, 460)]
    assert told(*pieces, row("MONSTERLEVEL:B3", 120), use).tier == 16
    # What stands far away, below or beside it is not about the map.
    others = [row("AREA CONTAINS TWO UNIQUE BOSSES", 220), row("LIFE", 130, 800)]
    assert told(*pieces, level, use, *others).lines == ("MONSTER LEVEL: 73",)


def test_the_description_that_belongs_to_the_pointer() -> None:
    maps = [
        word
        for tier, across in ((3, 400), (9, 900))
        for word in (
            row(f"MAP (TIER {tier})", 100, across),
            row(f"MONSTER LEVEL: {tier + 67}", 120, across),
        )
    ]
    assert told(*maps, x=420).tier == 3 and told(*maps, x=880).tier == 9


@pytest.mark.parametrize(
    "words",
    [
        (),
        # There is no name above it, or no number anywhere.
        (row("MONSTER LEVEL: 73", 120),),
        (row("PALE HARVEST", 100), row("MONSTER LEVEL", 120)),
        (row("CHAOS ORB", 100), row("STACK SIZE: 7/20", 120)),
    ],
)
def test_this_is_no_map(words: tuple[Word, ...]) -> None:
    assert told(*words) is None


@pytest.mark.parametrize(
    "line, bad",
    [
        ("PLAYERS CANNOT REGENERATE LIFE, MANA OR ENERGY SHIELD", True),
        ("PLAYERSCANNOTREGENERATELIFE,MANAORENERGYSHIELD", True),
        ("PLAYERS CANN0T REGENERATF LIFE, MANA OR ENERGY SHIELD", True),
        # A line that goes on in the next one.
        ("PLAYERS CANNOT|REGENERATE LIFE", True),
        ("PLAYERS REGENERATE 40% LESS LIFE", False),
        ("MONSTERS CANNOT BE STUNNED", False),
        ("PLAYERS HAVE 60% LESS RECOVERY RATE OF LIFE", False),
    ],
)
def test_a_letter_or_two_can_be_misread(line: str, bad: bool) -> None:
    card = Card(6, RARE, ("MONSTER LEVEL: 73", *line.split("|")))
    assert bool(card.bad(cards.USUAL)) == bad


def test_two_looks_at_the_same_map() -> None:
    lines = "MONSTER LEVEL: 73", "38% MORE MONSTER LIFE", "MONSTERS CANNOT BE STUNNED"
    card = Card(6, RARE, lines)
    assert card.like(Card(6, RARE, ("MONSTERLEVEL:73", *lines[1:])))
    assert not card.like(Card(6, NORMAL, lines)) and not card.like(Card(7, RARE, lines))
    # The description is still coming up.
    assert not card.like(Card(6, RARE, lines[:1]))
