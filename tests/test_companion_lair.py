"""The room of the boss, and the cards that make the boss stronger."""

import asyncio
from types import SimpleNamespace

import pytest

pytest.importorskip("cv2")

from companion import chart, clearing, fates, lair, scene, wander  # noqa: E402
from companion.chart import Sign  # noqa: E402
from companion.fates import Card, Reward, best, pick, said, value  # noqa: E402
from companion.ocr import Word  # noqa: E402
from PIL import Image  # noqa: E402
from tests import wilds  # noqa: E402
from tests.battle import Battle, Monster  # noqa: E402
from tests.hideout import eyes, plugged_in  # noqa: E402
from tests.test_companion_clearing import MAP, NoLoot  # noqa: E402
from tests.test_companion_clearing import clear as clear_with  # noqa: E402
from tests.test_companion_play import Played  # noqa: E402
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
        wilds.HOME: Land("Coastal Hideout", ROOM),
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


def clear(game: Battle, words: str = "清图") -> Played:
    return clear_with(game, words, NoLoot())


def there(game: Battle, area: str, x: float, y: float):
    first = game.lands[area].spots["S"]
    return first[0] + x * CELL, first[1] + y * CELL


def test_the_boss_comes_last(field: Battle) -> None:
    field.monsters.append(Monster(there(field, MAP, 3, 1), life=0.8))
    played = clear(field, "把怪打光")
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


def test_a_window_that_is_open_already_is_used(field: Battle) -> None:
    """A click on the way has hit the cauldron. Then nothing is written over it, as if somebody guarded it."""
    at = there(field, MAP, 3, 1)
    field.pots = {at: [("Rot", (GOLD,)), ("Omen", (THREADS,)), ("Dryad", (GOLD,))]}
    opens, looks = [], field.shown

    def shown() -> dict:
        if not opens and field.off(at) < 0.6 * wander.UNIT:
            opens.append(field.clock())
            field.pot, field.window = at, "choose"
        return looks()

    field.shown = shown
    clear(field)
    assert opens and [name for name, _ in field.own] == ["Omen"] and not field.window


def with_cards(field: Battle) -> None:
    """There is one cauldron, others than the boss are in its room, and the boss comes when the cards are invoked."""
    field.pots = {there(field, MAP, 3, 1): [("Rot", (GOLD,)), ("Omen", (THREADS,))]}
    field.witch = there(field, "arena", 1.6, 1)
    field.guards = [Monster(there(field, "arena", 1.5, 0.5), life=0.5)]
    field.comes = [Monster(there(field, "arena", 3, 1), life=2.0)]


@pytest.mark.parametrize("deaf, silence", [(1, 12.0), (2, 9.0)])
def test_nobody_leaves_before_the_boss_has_come(
    field: Battle, deaf: int, silence: float
) -> None:
    """A click on the witch does nothing, and then she cannot be read for a while."""
    with_cards(field)
    field.deaf, field.silence = deaf, silence
    played = clear(field)
    assert field.invoked == ["Omen"] and field.killed == 2
    assert "召唤了" in played.said


def test_a_witch_who_does_nothing_is_given_up(field: Battle) -> None:
    with_cards(field)
    field.deaf, field.silence = 99, 1.0
    played = clear(field)
    assert field.invoked is None and field.killed == 1
    assert "没召唤成，首领可能还没打" in played.said


def test_nothing_is_invoked_without_a_mercenary(
    field: Battle, monkeypatch, capsys
) -> None:
    """The boss is stronger then, and the character cannot win alone."""
    monkeypatch.setattr(lair, "WAITS_ALONE", 8.0)
    monkeypatch.setattr(lair, "AWAITED", 2.0)
    with_cards(field)
    field.guards = []
    enter = field.enter

    def entered(area: str, at: str = "S") -> None:
        enter(area, at)
        if area == "arena":
            field.linked, field.mana = False, False
            field.mercenary = None
            field.follow = lambda to: None

    field.enter = entered
    clear(field)
    assert field.invoked is None and "没看到佣兵" in capsys.readouterr().out


def test_a_link_that_comes_back_lets_the_fates_be_invoked(field: Battle) -> None:
    with_cards(field)
    enter = field.enter

    def entered(area: str, at: str = "S") -> None:
        enter(area, at)
        if area == "arena":
            field.linked = False

    field.enter = entered
    clear(field)
    assert field.invoked == ["Omen"] and field.linked and field.killed == 2


def test_the_best_of_four_cards_are_invoked(field: Battle) -> None:
    with_cards(field)
    field.pots = {}
    field.own = [
        ("Omen", (THREADS,)),
        ("Rot", (GOLD,)),
        ("Dryad", (Reward("Unique Helmet"),)),
        ("Tempest", (CURRENCY,)),
    ]
    clear(field)
    assert set(field.invoked) == {"Omen", "Dryad", "Tempest"}


def test_nobody_waits_for_the_shield_for_long(
    field: Battle, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(lair, "WAITS_FOR_HELP", 5.0)
    monkeypatch.setattr(lair, "AWAITED", 2.0)
    with_cards(field)
    field.guards = []
    advance = field.advance

    def hurt() -> None:
        advance()
        if field.land is field.lands["arena"]:
            field.shield = min(field.shield, 0.7)

    field.advance = hurt
    clear(field)
    assert field.invoked and "不再等了" in capsys.readouterr().out


def test_a_far_cauldron_is_no_way_to_go_with_all_cards() -> None:
    work = clearing.Clearing.__new__(clearing.Clearing)
    far, door = Sign((400.0, 0.0)), Sign((0.0, 400.0))
    work.every = work.only_shrines = work.inside = work.mercenaries = False
    work.fates, work.boss = object(), True
    work.pots, work.shunned, work.done_with, work.met, work.no_doors = (
        [],
        [],
        [],
        [],
        [],
    )
    work.all_held = work.all_mercenaries = lambda: []
    work.chart = SimpleNamespace(
        at=(0.0, 0.0),
        seen=lambda kind: [door] if kind == chart.EXIT else [],
        hinted=lambda kind: [far] if kind == chart.FATE else [],
    )
    work.count_of = (2, 3)
    assert [sign for _, sign in work.hints()] == [far]
    work.count_of = (3, 3)
    assert [sign for _, sign in work.hints()] == [door]


def test_who_dies_is_brought_home(field: Battle) -> None:
    field.then[40] = lambda: setattr(field, "dead", True)
    played = clear(field)
    assert field.risen == ["RESURRECT IN TOWN"] and field.area == wilds.HOME
    assert "复活" in played.said and "没打完" in played.said


def test_no_fates_if_the_player_wants_none(field: Battle) -> None:
    field.pots = {there(field, MAP, 3, 1): [("Rot", (GOLD,))]}
    clear(field, "清图，不选命运，别打首领")
    assert field.pots and not field.own and field.land is field.lands[MAP]


def test_those_that_guard_a_cauldron_come_first(field: Battle) -> None:
    field.pots = {there(field, MAP, 3, 1): [("Rot", (THREADS,)), ("Omen", (GOLD,))]}
    field.cauldrons, field.guards_pots = 1, True
    for x, y in ((3, 3), (4.5, 3)):
        field.monsters.append(Monster(there(field, MAP, x, y), life=0.8, moves=False))
    clear(field, "清图，别打首领")
    assert [name for name, _ in field.own] == ["Rot"] and field.killed == 2


def test_with_all_fates_the_boss_is_next(field: Battle, monkeypatch) -> None:
    """There is a lot of the map left then, but nobody walks through all of that, or goes after a monster that is
    not in the way."""
    plan = """
    S......
    .......
     ..B...
     .......................
     .......................
    """
    lines = "\n".join(line[4:] for line in plan.split("\n"))
    land = Land("Strand", lines, B=("ARENA", "arena"))
    field.land = field.lands[MAP] = land
    field.place = land.spots["S"]
    land.uncover(field.place)
    field.pots = {there(field, MAP, 3, 1): [("Rot", (THREADS,)), ("Omen", (GOLD,))]}
    field.cauldrons = 1
    field.monsters.append(Monster(there(field, MAP, 7.5, 3), moves=False))
    farthest, go = [0.0], field.go
    first = land.spots["S"][0]

    def went(*step) -> None:
        go(*step)
        if field.land is land:
            farthest[0] = max(farthest[0], (field.place[0] - first) / CELL)

    monkeypatch.setattr(field, "go", went)
    clear(field, "清图，别打佣兵")
    assert field.land is field.lands["arena"] and field.killed == 1
    assert [name for name, _ in field.own] == ["Rot"] and farthest[0] < 12


@pytest.mark.parametrize(
    "count, since, enough",
    [
        ((3, 3), 0, True),
        ((2, 3), lair.LOOKS_ON + 1, False),
        ((2, 3), lair.LOOKS_ON_FOR_POTS + 1, True),
        (None, 1, False),
        (None, lair.LOOKS_ON + 1, True),
    ],
)
def test_how_long_it_is_looked_for_more(count, since: float, enough: bool) -> None:
    work = lair.Lair.__new__(lair.Lair)
    work.fates, work.count_of, work.valued_at = True, count, 100.0
    work.time, work.all_pots = lambda: 100.0 + since, list
    assert work.enough() == enough
    work.all_pots = lambda: [1]
    assert not work.enough()


@pytest.mark.parametrize(
    "text, count", [("2/3", (2, 3)), ("4/4", (4, 4)), ("5/4", None), ("x", None)]
)
def test_how_many_fates_the_player_has(monkeypatch, text: str, count) -> None:
    monkeypatch.setattr(fates.ocr, "read", lambda image: [Word(text, 0, 0, 1, 1)])
    assert fates.held(Image.new("RGB", (2560, 1440))) == count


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


def test_other_text_beside_the_box_is_no_reward() -> None:
    """The chat goes on behind the window, and the button is below the box."""
    words = [
        Word("Empowered Monster has massively", 500, 0, 700, 10),
        Word("someone: this is bliss", 20, 5, 300, 15),
        Word("increased Item Rarity", 520, 12, 680, 22),
        Word("CONFIRM", 560, 30, 640, 40),
    ]
    lines = fates.in_line(words, 1440)
    assert lines == ["Empowered Monster has massively", "increased Item Rarity"]


def test_rare_equipment_is_worth_next_to_nothing() -> None:
    assert Reward("Rare Boots").worth < GOLD.worth < THREADS.worth
    assert Reward("Rare Boots").worth < Reward("massively increased Item Rarity").worth


def test_how_much_more_is_left_out() -> None:
    line = "Empowered Monster has greatly increased Item Rarity"
    assert said([line]).what == "greatly increased Item Rarity"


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


def test_all_four_cards_of_the_player_are_seen() -> None:
    """The outer ones are farther away from the middle than any that a cauldron offers."""
    names = {"Omen": 762, "Rot": 1107, "Dryad": 1453, "Tempest": 1798}
    words = [word("Invoke Fates", 1280, 86), word("CONFIRM", 1280, 770)]
    words += [word(name, x, 904) for name, x in names.items()]
    now = fates.shown(words, (2560, 1440))
    assert now.kind == fates.INVOKE and [one.name for one in now.own] == [*names]


def test_what_is_written_there() -> None:
    assert lair.ARENA == "arena" and fates.POT == "selectafate"


class Asked(fates.Fates):
    """The game says something about an icon only when it is asked for the so-manieth time."""

    def __init__(self, monkeypatch, silent: int) -> None:
        self.notes, self.moves, self.silent = [], [], silent
        view = SimpleNamespace(image=None)
        super().__init__(
            SimpleNamespace(
                desktop=SimpleNamespace(view=lambda process: view),
                process=1,
                in_front=lambda: None,
                on_screen=lambda at: at,
                note=self.notes.append,
            )
        )
        monkeypatch.setattr(
            fates.control, "move_pointer", lambda *at: self.moves.append(at)
        )
        monkeypatch.setattr(fates, "SAYS_IN", 0)
        monkeypatch.setattr(fates, "icons", lambda image, card: [(0.4, 0.4)])

    def lines(self, image, card=None, at=(0.5, 0.5)) -> list[str]:
        asked = sum(move == (0.4, 0.4) for move in self.moves)
        return ["Empowered Monster will drop Threads"] if asked > self.silent else []


@pytest.mark.parametrize("silent, brings", [(0, 1), (2, 1), (9, 0)])
def test_an_icon_is_asked_again(monkeypatch, silent: int, brings: int) -> None:
    asked = Asked(monkeypatch, silent)
    (read,) = asyncio.run(asked.read([Card("Rot", (0.5, 0.3))]))
    assert read.rewards == (THREADS,) * brings and bool(asked.notes) != bool(brings)
    # Nothing that the game has said before covers the icons when they are looked for.
    assert asked.moves[0] == fates.ASIDE


def test_a_card_that_was_taken_is_not_read_again(monkeypatch) -> None:
    asked = Asked(monkeypatch, 0)
    asked.taken = [Card("Rot", (0.5, 0.3), (GOLD,))]
    one, other = Card("Rot", (0.4, 0.6)), Card("Rot", (0.5, 0.6))
    assert asyncio.run(asked.read([one]))[0].rewards == (GOLD,)
    # With two of the same name nobody knows which is which.
    assert [card.rewards for card in asyncio.run(asked.read([one, other]))] == [
        (THREADS,)
    ] * 2
    asked.unsure.add("Rot")
    assert asyncio.run(asked.read([one]))[0].rewards == (THREADS,)


def test_a_window_that_opens_late_is_no_conversation() -> None:
    word = SimpleNamespace(text="Fates", centre=(500, 60))
    work = lair.Lair.__new__(lair.Lair)
    work.p = SimpleNamespace(
        view=SimpleNamespace(size=(1000, 600), words=[word]), note=lambda text: None
    )

    async def take() -> str:
        return "Rot"

    work.fates, work.chosen = SimpleNamespace(take=take), []
    work.time, work.valued_at, work.counted_at = lambda: 5.0, 0.0, 3.0
    # Nobody waits beside that cauldron any longer: in the game the character stood there until it was stopped.
    work.pots, work.pot, work.pot_tries = [], ((40.0, 50.0), 1.0), 1
    work.guarded = lair.Guarded((41.0, 50.0), 1.0, 2.0)
    assert asyncio.run(work.hush())
    assert work.chosen == ["Rot"] and work.valued_at == 5.0
    assert work.pots == [(41.0, 50.0)] and not work.guarded and not work.pot


def test_the_entrance_of_a_trial_is_no_cauldron(monkeypatch) -> None:
    """Its sign on the small map looks much like that. What is written there tells, and nobody goes in."""
    size, notes = (2560, 1440), []
    words = [
        ("TRIAL OF STINGING DOUBT", 0.219, 0.145),
        ("ASCENDANCY PLAQUE", 0.371, 0.404),
    ]
    boxes = [
        Word(
            text,
            (x - 0.06) * 2560,
            (y - 0.01) * 1440,
            (x + 0.06) * 2560,
            (y + 0.01) * 1440,
        )
        for text, x, y in words
    ]
    work = lair.Lair.__new__(lair.Lair)
    work.p = SimpleNamespace(
        view=SimpleNamespace(
            size=size, words=boxes, scene=scene.arrange(boxes, size), refusals=()
        ),
        note=notes.append,
        companion=SimpleNamespace(show=lambda text: None),
    )
    work.area, work.shunned, work.pots, work.fates = "MapStrand", [], [], object()
    work.count_of = None
    work.time, work.check = lambda: 5.0, lambda state: None
    entrance = Sign((-0.45 * chart.UNIT, -0.2 * chart.UNIT))
    other = Sign((2.0 * chart.UNIT, 0.0))
    work.chart = SimpleNamespace(
        at=(0.0, 0.0), signs={chart.EXIT: []}, seen=lambda kind: [entrance, other]
    )
    work.pot, work.pot_tries, work.guarded = (entrance.at, 1.0), 0, None
    work.invoked, work.inside, work.answered, work.planned = [], False, [], 0.0

    async def press_word(what: str) -> bool:
        return False

    monkeypatch.setattr(work, "press_word", press_word, raising=False)
    assert work.all_pots() == [entrance, other]
    asyncio.run(work.take_card(entrance))
    assert any("Trial Of Stinging Doubt" in note for note in notes)
    assert "那不是坩埚，是试炼的入口" in notes
    assert work.all_pots() == [other] and work.pot is None and not work.guarded


def test_no_cauldron_is_gone_after_with_all_cards_held() -> None:
    """After the chart is begun again the signs of cauldrons that are done with come back. With a card from each
    cauldron held, nobody goes after such a sign again."""
    work = lair.Lair.__new__(lair.Lair)
    sign = Sign((2.0 * chart.UNIT, 0.0))
    work.fates, work.pots, work.shunned = object(), [], []
    work.chart = SimpleNamespace(at=(0.0, 0.0), seen=lambda kind: [sign])
    work.count_of = (2, 3)
    assert work.all_pots() == [sign]
    work.count_of = (3, 3)
    assert work.all_pots() == [] and work.enough()
