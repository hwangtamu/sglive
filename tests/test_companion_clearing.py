"""Clearing a map with a character that helps a mercenary to fight."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("cv2")

from companion import bars, clearing, loot, wander  # noqa: E402
from companion.loot import Drop  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402
from tests.battle import GREEN, LOST, RED, SHIELD, Battle, Monster  # noqa: E402
from tests.hideout import eyes, plugged_in  # noqa: E402
from tests.test_companion_play import Played, request  # noqa: E402
from tests.wilds import CELL, Land  # noqa: E402

MAP = "MapWorldsStrand"
FIELD = """
S....
.....
 ....
 ...........
 ...........
     .......
"""


class NoLoot:
    """Nothing lies on the ground."""

    taste, on, task = None, False, None

    def __init__(self, *drops: Drop) -> None:
        self.drops, self.cleared = list(drops), 0
        self.trader = SimpleNamespace(attach=lambda process: None)

    async def answer(self, words: str, process: int, begin) -> None:
        return None

    async def look(self, hands, taste) -> list[Drop]:
        return self.drops

    async def clear(self, taste) -> str:
        self.cleared += 1
        self.drops = []
        return loot.PICKED.format(what="1 个 Chaos Orb")


@pytest.fixture
def field(monkeypatch: pytest.MonkeyPatch, tmp_path) -> Battle:
    game = plugged_in(Battle({MAP: Land("Strand", FIELD)}, MAP), monkeypatch, tmp_path)
    for module in (wander, clearing):
        monkeypatch.setattr(module, "clock", game.clock)
    monkeypatch.setattr(clearing, "LINKS", 0.4)
    monkeypatch.setattr(clearing, "LINK_AGAIN", 0.1)
    monkeypatch.setattr(clearing, "ARRIVES", 0.5)
    monkeypatch.setattr(clearing, "ALONE", 3.0)
    eyes(game, monkeypatch)
    return game


def at(game: Battle, x: float, y: float, **more) -> None:
    """Puts a monster on a letter of the plan."""
    first = game.land.spots["S"]
    game.monsters.append(Monster((first[0] + x * CELL, first[1] + y * CELL), **more))


def clear(
    game: Battle, words: str = "打怪清图", looter: NoLoot | None = None
) -> Played:
    looter = looter or NoLoot()
    return request(
        game,
        words,
        area=game.area,
        before=lambda companion: setattr(companion, "looter", looter),
    )


# ---- The whole way


def test_a_map_is_cleared(field: Battle) -> None:
    for x, y in ((3, 1), (3.4, 1.2), (8, 3), (8.3, 3.5), (9, 4)):
        at(field, x, y, life=0.8, bite=0.05)
    played = clear(field)
    assert field.killed == 5 and not field.monsters
    assert field.linked and field.links == 1
    assert "0 monsters remain." in field.chat
    assert "能走到的地方都走过了" in played.said and "一只怪也没剩" in played.said
    # Nothing stays down, and no model was asked.
    assert not field.right and not field.leading and not field.held and not played.asked


@pytest.mark.parametrize("words", ["清图", "打怪，清图", "clear the map"])
def test_other_words_for_it(field: Battle, words: str) -> None:
    assert "能走到的地方都走过了" in clear(field, words).said


def test_outside_of_a_map_nobody_fights(field: Battle) -> None:
    field.lands["1_1_2"] = Land("The Coast", FIELD)
    field.enter("1_1_2")
    field.loaded = 0.0
    assert clear(field).said.endswith(clearing.NOT_HERE)
    assert not field.links and not field.done


# ---- The link


def test_a_link_that_breaks_is_made_again(field: Battle) -> None:
    at(field, 8, 3, life=1.0)
    field.then[40] = lambda: setattr(field, "linked", False)
    clear(field)
    assert field.linked and field.links == 2 and not field.monsters


def test_nobody_can_be_linked_to_a_pet(field: Battle) -> None:
    field.pet = True
    clear(field)
    assert field.linked and field.links == 2


def test_without_mana_it_stops(field: Battle) -> None:
    field.mana = False
    played = clear(field)
    assert played.said.endswith(clearing.NOT_LINKED)
    assert field.links == clearing.MOST_LINKS


def test_without_a_mercenary_it_stops(field: Battle) -> None:
    field.mercenary = None
    field.follow = lambda to: None
    assert clear(field).said.endswith(clearing.NOBODY)
    assert not field.links


# ---- Trouble


def test_who_is_hurt_gets_away_first(field: Battle) -> None:
    # They stay where they are, and so the shield comes back.
    for x in (7.4, 7.8):
        at(field, x, 3.2, life=2.5, bite=0.45, moves=False)
    played = clear(field)
    assert 0.1 < field.lowest < clearing.WEAK
    assert "能走到的地方都走过了" in played.said or "你来" in played.said
    assert not field.right and not field.leading


def test_it_stops_if_that_does_not_help(field: Battle) -> None:
    at(field, 4, 1, life=60, bite=0.12)
    played = clear(field)
    assert played.said.endswith((clearing.IN_TROUBLE, clearing.TOO_HARD))
    assert not field.right and not field.leading


def test_a_monster_that_cannot_be_hurt_is_left_alone(field: Battle) -> None:
    at(field, 3, 1, life=1e9, moves=False)
    at(field, 9, 4)
    played = clear(field)
    assert field.killed == 1
    assert "还剩 1 只怪" in played.said


def test_the_player_can_stop_it_during_a_fight(field: Battle) -> None:
    at(field, 2, 1, life=1e9)

    def pull() -> None:
        assert field.right
        field.pointer = 1500.0, 300.0

    field.then[25] = pull
    assert clear(field).said.endswith("你动了鼠标，我先停手。")
    assert not field.right


# ---- What lies on the ground


def test_things_are_picked_up_on_the_way(field: Battle) -> None:
    label = SimpleNamespace(at=(0.55, 0.5))
    looter = NoLoot(Drop(label, "currency", "Chaos Orb"))
    clear(field, looter=looter)
    assert looter.cleared == 1


# ---- The bars


def drawn(*those, size=(2560, 1440)) -> bars.Seen:
    """Bars as the game draws them: the place of the middle, the colour, and how much is left."""
    image = Image.new("RGB", size, (60, 70, 90))
    pen = ImageDraw.Draw(image)
    unit = size[1] / 1440
    for x, y, colour, left in those:
        x, y = x - 46 * unit, y - 5 * unit
        end = x + 92 * unit
        pen.rectangle((x - 3, y - 2, end + 3, y + 12 * unit), fill=(25, 14, 10))
        pen.rectangle((x, y, end, y + 10 * unit), fill=LOST)
        pen.rectangle((x, y, x + 92 * unit * left, y + 10 * unit), fill=colour)
    return bars.read(image)


@pytest.mark.parametrize("size", [(2560, 1440), (1920, 1080), (3440, 1440)])
def test_bars_are_told_apart(size) -> None:
    seen = drawn(
        (600, 500, RED, 0.4), (900, 300, GREEN, 1), (1100, 700, RED, 1), size=size
    )
    assert [round(bar.left, 1) for bar in seen.monsters] == [0.4, 1.0]
    assert len(seen.allies) == 1
    x, y = seen.monsters[0].at
    assert abs(x * size[0] - 600) < 5 and abs(y * size[1] - 500) < 5


def test_bars_that_lie_over_each_other(field: Battle) -> None:
    assert len(drawn((600, 500, RED, 0.6), (650, 515, RED, 0.6)).monsters) == 2


def test_blood_is_no_bar() -> None:
    image = Image.new("RGB", (2560, 1440), (60, 70, 90))
    pen = ImageDraw.Draw(image)
    pen.rectangle((300, 300, 700, 700), fill=(120, 20, 20))
    pen.rectangle((900, 300, 992, 310), fill=RED)
    assert not bars.read(image).monsters


@pytest.mark.parametrize("share", [0.2, 0.5, 0.9])
def test_the_shield_of_the_character_is_read(share: float) -> None:
    image = Image.new("RGB", (2560, 1440), (60, 70, 90))
    pen = ImageDraw.Draw(image)
    pen.rectangle((1211, 466, 1349, 477), fill=(70, 160, 85))
    pen.rectangle((1211, 466, 1211 + 138 * share, 468), fill=SHIELD)
    own = bars.read(image).own
    assert own.life > 0.95 and own.shield == pytest.approx(share, abs=0.03)
