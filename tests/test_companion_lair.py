"""The room of the boss, and the cards that make the boss stronger."""

from types import SimpleNamespace

import pytest

pytest.importorskip("cv2")

from companion import clearing, fates, lair, wander  # noqa: E402
from companion.fates import Card, Reward, best, pick, said, value  # noqa: E402
from companion.ocr import Word  # noqa: E402
from tests.battle import Battle, Monster  # noqa: E402
from tests.hideout import eyes, plugged_in  # noqa: E402
from tests.test_companion_clearing import MAP, clear  # noqa: E402
from tests.wilds import CELL, Land  # noqa: E402

FIELD = """
S....
.....
 ....
 ........B
 ........
"""
ROOM = """
S....
.....
.....
"""
CURRENCY, VALUABLE = Reward("Currency Items"), Reward("Valuable Currency Items", 3)
THREADS, GOLD = Reward("Threads"), Reward("Gold")


@pytest.fixture
def field(monkeypatch: pytest.MonkeyPatch, tmp_path) -> Battle:
    lands = {
        MAP: Land("Strand", FIELD, B=("ARENA", "arena")),
        "arena": Land("Strand", ROOM),
    }
    game = plugged_in(Battle(lands, MAP), monkeypatch, tmp_path)
    for module in (wander, clearing):
        monkeypatch.setattr(module, "clock", game.clock)
    monkeypatch.setattr(clearing, "LINKS", 0.4)
    monkeypatch.setattr(clearing, "LINK_AGAIN", 0.1)
    monkeypatch.setattr(clearing, "ARRIVES", 0.5)
    eyes(game, monkeypatch)
    monkeypatch.setattr(fates.ocr, "read", game.read)
    game.guards = [Monster(there(game, "arena", 3, 1), life=2.0)]
    return game


def there(game: Battle, area: str, x: float, y: float):
    first = game.lands[area].spots["S"]
    return first[0] + x * CELL, first[1] + y * CELL


def test_the_boss_comes_last(field: Battle) -> None:
    field.monsters.append(Monster(there(field, MAP, 3, 1), life=0.8))
    played = clear(field)
    assert field.land is field.lands["arena"] and field.killed == 2
    assert "进过首领房" in played.said and not played.asked


@pytest.mark.parametrize(
    "words", ["清图，别打首领", "清图，不进首领房", "clear the map without the boss"]
)
def test_the_player_can_leave_the_boss_alone(field: Battle, words: str) -> None:
    clear(field, words)
    assert field.land is field.lands[MAP] and not field.killed


def test_another_exit_is_left_alone(field: Battle) -> None:
    land = field.land = field.lands[MAP] = Land(
        "Strand", FIELD, B=("SIDE AREA", "arena")
    )
    field.place = land.spots["S"]
    land.uncover(field.place)
    played = clear(field)
    assert field.land is land and "没进去" in played.said


def test_fates_are_chosen_and_invoked(field: Battle) -> None:
    field.pots = {
        there(field, MAP, 3, 1): [
            ("Rot", (GOLD,)),
            ("Alchemist", (THREADS, GOLD)),
            ("Sanguine", (GOLD,)),
        ],
        there(field, MAP, 3, 4): [
            ("Rot", (GOLD,)),
            ("Blood Moon", (CURRENCY, GOLD, GOLD)),
        ],
    }
    field.witch = there(field, "arena", 1.6, 1)
    played = clear(field)
    assert {name for name, _ in field.own} == {"Alchemist", "Blood Moon"}
    assert set(field.invoked) == {"Alchemist", "Blood Moon"} and field.killed == 1
    assert "选了 2 张命运" in played.said and not played.asked


def test_no_fates_if_the_player_wants_none(field: Battle) -> None:
    field.pots = {there(field, MAP, 3, 1): [("Rot", (GOLD,))]}
    clear(field, "清图，不选命运，别打首领")
    assert field.pots and not field.own and field.land is field.lands[MAP]


def test_a_fight_is_no_time_on_the_way() -> None:
    now, kept = [0.0], []
    work = lair.Lair.__new__(lair.Lair)
    work.time = lambda: now[0]
    work.fates, work.invoked, work.witch, work.witch_since = True, None, (9, 9), 0.5
    work.pot, work.asked_at = None, 0.0
    work.give_up_witch = kept.append
    ways = SimpleNamespace(to=lambda at, reach: at)
    for now[0] in (1.0, 2.0, 80.0, 82.0):
        assert work.to_lair(ways) == (9, 9) and not kept
    work.all_pots = list
    for now[0] in range(83, 140):
        work.to_lair(ways)
    assert kept


# ---- What is worth what


def card(name: str, *rewards: Reward) -> Card:
    return Card(name, (0.5, 0.5), rewards)


def test_currency_and_threads_come_before_gold() -> None:
    offered = [
        card("Rot", GOLD),
        card("Dryad", CURRENCY),
        card("Sanguine", Reward("Unique Helmet")),
    ]
    assert pick(offered, [], 1).name == "Dryad"


def test_a_set_that_is_nearly_complete_is_completed() -> None:
    own = [card("Rot", VALUABLE), card("Dryad", VALUABLE)]
    offered = [card("Tempest", CURRENCY), card("Sanguine", VALUABLE)]
    assert pick(offered, own, 0).name == "Sanguine"
    # Nobody begins one that cannot be completed any more.
    assert pick(offered, [], 0).name == "Tempest"


def test_a_second_copy_triples_the_first_one() -> None:
    poor, rich = card("Rot", GOLD), card("Rot", CURRENCY)
    assert (
        value([rich, poor]) == 3 * CURRENCY.worth
        and value([poor, rich]) == 3 * GOLD.worth
    )
    assert best([poor, rich])[0] == rich
    # One card with such an icon is enough for the whole set then.
    assert value([card("Rot", VALUABLE), poor]) == VALUABLE.worth


def test_no_more_than_three_are_invoked() -> None:
    cards = [card(name, GOLD) for name in ("Rot", "Dryad", "Tempest", "Sanguine")]
    assert len(best(cards)) == 3 and best([]) == ()


@pytest.mark.parametrize(
    ("lines", "reward"),
    [
        (
            [
                "Empowered Monster will drop an additional Exceptional Gem",
                "To claim this reward, invoke three copies of it",
            ],
            Reward("Exceptional Gem", 3),
        ),
        (
            ["Empowered Monster will drop additional Threads", "CONFIRM"],
            Reward("Threads"),
        ),
        (["Creates boiling cauldrons", "of blood"], None),
    ],
)
def test_what_the_game_says_about_an_icon(lines, reward) -> None:
    assert said(lines) == reward


def test_what_the_boss_will_do_is_no_reward() -> None:
    lines = [
        "Empowered Monster will have 40% increased Maximum Life",
        "Empowered Monster will drop an additional Exceptional Gem",
        "To claim this reward, invoke three copies of it",
    ]
    assert said(lines, fates.DROPS) == Reward("Exceptional Gem", 3)
    assert said(lines[:1], fates.DROPS) is None


def word(text: str, x: float, y: float) -> Word:
    return Word(text, x - 20, y - 10, x + 20, y + 10)


def test_the_names_of_the_cards_are_told_from_the_rest() -> None:
    words = [
        word("Fates", 1280, 82),
        word("Rot", 935, 189),
        word("Alchemist", 1280, 217),
        word("Deathbringer", 1625, 218),
        word("2/3", 1093, 694),
        word("CONFIRM", 1280, 700),
        word("Gravewalker", 1108, 843),
        word("Blood Moon", 1452, 843),
        # What lies on the ground, and what somebody says.
        word("19 GOLD", 1280, 843),
        word("Pain is purpose", 400, 843),
        word("Creates boiling cauldrons", 1280, 494),
    ]
    now = fates.shown(words, (2560, 1440))
    assert now.kind == fates.CHOOSE and now.left == 0
    assert [one.name for one in now.offered] == ["Rot", "Alchemist", "Deathbringer"]
    assert [one.name for one in now.own] == ["Gravewalker", "Blood Moon"]
    # What stands over the witch is no window.
    assert not fates.shown([word("INVOKE FATES", 1500, 1010)], (2560, 1440)).kind


def test_what_is_written_there() -> None:
    assert lair.ARENA == "arena" and fates.POT == "selectafate"
