"""Picking things up from the ground, in a stand-in for the wild."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from types import SimpleNamespace

import pytest

pytest.importorskip("cv2")

from companion import filters, loot, ocr, trade
from companion.labels import Label
from companion.loot import FOLLOW, ONCE, STOP, TOLD, Looter, hear
from tests.ground import (
    BEST,
    BLACK,
    BROWN,
    DIM,
    GOOD_MAP,
    LOW_MAP,
    MONEY,
    NIGHT,
    PLAIN,
    SCRAP,
    THREAD,
    UNIQUE,
    Ground,
    at,
    lies,
    outside,
)
from tests.hideout import GAME, HEIGHT, WIDTH
from test_companion_exchange import reader  # noqa: F401
from test_companion_trade import Evening, quick  # noqa: F401

BOTH = "通货、地图和暗金装备"


class Player:
    """Says what is to be picked up, and keeps what is answered."""

    def __init__(self, game: Ground, folder) -> None:
        self.game, self.log, self.shown = game, [], []
        self.area, self.asking, self.begun = "MapWorldsStrand", False, 0
        trader = trade.Trader(game, None, self.shown.append, self.log.append)
        trader.in_the_wild = lambda: self.area.startswith("Map")
        self.looter = Looter(
            trader,
            self.shown.append,
            self.log.append,
            self.playing,
            filters.Reader([folder]),
        )

    def playing(self) -> tuple[int, str] | None:
        if self.asking or self.game.front != GAME or not self.area.startswith("Map"):
            return None
        return GAME[0], self.area

    def begin(self) -> None:
        self.begun += 1

    async def says(self, words: str) -> str | None:
        return await self.looter.answer(words, GAME[0], self.begin)

    def once(self, words: str) -> str | None:
        return asyncio.run(self.says(words))

    def plays(
        self, words: str = "自动拾取", until: Callable = lambda: False, seconds=3.0
    ) -> str:
        """Switches it on, and plays until something is true, or for so long. Gives the last report."""

        async def play() -> str:
            assert "自动拾取开了" in await self.says(words)
            ends = time.monotonic() + seconds
            while time.monotonic() < ends and not until() and self.looter.on:
                await asyncio.sleep(0.01)
            said = await self.says("停止自动拾取")
            await asyncio.gather(self.looter.task, return_exceptions=True)
            return said

        return asyncio.run(play())


@pytest.fixture
def wild(monkeypatch: pytest.MonkeyPatch, tmp_path) -> Callable[..., Player]:
    def begin(*lying) -> Player:
        return Player(outside(Ground(*lying), monkeypatch, tmp_path), tmp_path)

    return begin


# ---- What the words ask for


@pytest.mark.parametrize(
    "text, what, taste",
    [
        ("捡一下", ONCE, BOTH),
        ("拾取", ONCE, BOTH),
        ("把地上的东西捡起来", ONCE, BOTH),
        ("帮我把地上的通货和暗金装备都捡了", ONCE, "通货和暗金装备"),
        ("把地上的通货捡起来。", ONCE, "通货"),
        ("捡起地上的混沌石", ONCE, "混沌石"),
        ("捡暗金", ONCE, "暗金装备"),
        ("捡地图", ONCE, "地图"),
        ("只捡混沌石和神圣石", ONCE, "混沌石和神圣石"),
        ("捡圣甲虫", ONCE, "圣甲虫"),
        ("所有的精华都捡起来，除了恐惧精华", ONCE, "精华（你说的精华除外）"),
        ("pick up everything from the ground", ONCE, BOTH),
        ("loot", ONCE, BOTH),
        ("pick up the divine orbs", ONCE, "神圣石"),
        ("自动拾取", FOLLOW, BOTH),
        ("开始自动拾取", FOLLOW, BOTH),
        ("自动拾取地面上的通货和暗金装备", FOLLOW, "通货和暗金装备"),
        ("边打边捡", FOLLOW, BOTH),
        ("打开自动拾取，只捡通货", FOLLOW, "通货"),
        ("看到通货就捡起来", FOLLOW, "通货"),
        ("自动捡精华和暗金", FOLLOW, "精华和暗金装备"),
        (
            "自动拾取，除了传送卷轴和智慧卷轴",
            FOLLOW,
            f"{BOTH}（知识卷轴、传送卷轴除外）",
        ),
        ("自动拾取，不要传送卷轴", FOLLOW, f"{BOTH}（传送卷轴除外）"),
        ("auto loot", FOLLOW, BOTH),
        ("start auto pickup", FOLLOW, BOTH),
        ("keep picking up currency and uniques", FOLLOW, "通货和暗金装备"),
        ("自动捡通货和地图", FOLLOW, "通货和地图"),
        ("只捡地图和丝线", ONCE, "丝线和地图"),
        ("自动捡地图和混沌石", FOLLOW, "混沌石和地图"),
        ("pick up maps and threads", ONCE, "丝线和地图"),
    ],
)
def test_words_that_ask_to_pick_up(text: str, what: str, taste: str) -> None:
    order = hear(text)
    assert (order.what, str(order.taste)) == (what, taste)


@pytest.mark.parametrize(
    "text",
    "停止自动拾取,别捡了,不捡了,不要捡了,自动拾取关掉,把自动拾取关了,停止捡东西,"
    "stop looting,turn off auto loot,stop picking up items".split(","),
)
def test_words_that_end_it(text: str) -> None:
    assert hear(text).what == STOP


@pytest.mark.parametrize("text", ["捡到什么了", "捡了多少混沌石", "都捡到了哪些"])
def test_words_that_ask_what_was_picked_up(text: str) -> None:
    assert hear(text).what == TOLD


@pytest.mark.parametrize(
    "text",
    "怎么自动拾取,哪些值得捡,要不要捡这个,收拾一下背包,把捡来的东西放回仓库,捡完地上的通货放进仓库,不要捡混沌石,"
    "有什么捡漏的机会,我背包满了捡不了,捡稀有装备,把捡到的混沌石换成神圣石,去捡地上那个戒指,打开仓库,把混沌石换成神圣石,"
    "捡起任务物品,停,go to the stash,拿一张地图,不要捡地图,除了地图都捡,捡地图里的通货,从仓库捡地图".split(
        ","
    ),
)
def test_words_about_something_else(text: str) -> None:
    assert hear(text) is None


# ---- When the player asks for it


def test_everything_that_is_wanted_is_picked_up(wild) -> None:
    player = wild(
        lies("4X CHAOS ORB", MONEY, 0.4, 0.1),
        lies("LEATHER BELT", BEST, -0.5, -0.2),
        lies("3X ARMOURER'S SCRAP", SCRAP, 0.1, 0.05),
        # A corpse has the same colours as the scraps, and a ring those of the scrolls. This one is somebody's name.
        lies("BLOATED CORPSE", SCRAP, 0.3, -0.2),
        lies("FAUSTUS", DIM, 0.0, -0.1),
    )
    said = player.once("把地上的东西捡起来")
    game = player.game
    # The nearest first, and from there the nearest again.
    assert game.taken == ["3X ARMOURER'S SCRAP", "4X CHAOS ORB", "LEATHER BELT"]
    assert said == "捡起来的有：3 个护甲片、4 个混沌石、1 件暗金 Leather Belt。"
    # It had to go back for the belt.
    assert [name for name in game.done if name != "ground"] == game.taken
    assert player.begun == 1
    assert [thing.text for thing in game.lying] == ["BLOATED CORPSE", "FAUSTUS"]


def test_the_next_thing_is_clicked_after_one_more_look(wild) -> None:
    """The picture that shows that one thing is gone shows that the next one stands still."""
    player = wild(
        lies("4X CHAOS ORB", MONEY, 0.05, 0.1),
        lies("3X ARMOURER'S SCRAP", SCRAP, 0.4, 0.0),
    )
    looks, look = [], player.looter.look

    async def counted(hands, taste, sure=False):
        looks.append((sure, len(player.game.taken)))
        return await look(hands, taste, sure)

    player.looter.look = counted
    player.once("把地上的东西捡起来")
    assert len(player.game.taken) == 2
    assert looks.count((True, 0)) == 2 and looks.count((True, 1)) == 1
    assert sum("看准" in line for line in player.log) == 2


def heap() -> list:
    """Things that lie together at the feet of the character, with something else between them."""
    return [
        lies("4X CHAOS ORB", MONEY, 0.03, 0.1),
        lies("3X ARMOURER'S SCRAP", SCRAP, -0.02, 0.05),
        lies("BLOATED CORPSE", SCRAP, 0.0, 0.0),
        lies("2X CHAOS ORB", MONEY, 0.02, -0.05),
        lies("DIVINE ORB", MONEY, -0.03, -0.1),
    ]


def test_what_lies_at_the_feet_is_clicked_in_a_row(wild) -> None:
    player = wild(*heap())
    said = player.once("把地上的东西捡起来")
    assert sorted(player.game.taken) == sorted(
        ["4X CHAOS ORB", "3X ARMOURER'S SCRAP", "2X CHAOS ORB", "DIVINE ORB"]
    )
    assert "6 个混沌石" in said and "3 个护甲片" in said and "1 个神圣石" in said
    assert "BLOATED CORPSE" not in player.game.done
    assert any("连着捡起来了" in line for line in player.log)


def test_no_click_while_the_character_walks(wild) -> None:
    """The click would end the walk, and the first thing would stay there."""
    player = wild(*heap())
    player.game.speed = 250
    player.once("把地上的东西捡起来")
    game = player.game
    assert len(game.taken) == 4 and len(game.done) == 4


def test_a_slow_look_does_not_end_a_walk(wild, monkeypatch) -> None:
    """The picture is from before the character went, and reading it has taken longer than that."""
    player = wild(*heap())
    game, rows = player.game, loot.ocr.rows
    game.speed = 250

    def slow(parts):
        time.sleep(0.12)
        return rows(parts)

    monkeypatch.setattr(loot.ocr, "rows", slow)
    monkeypatch.setattr(loot.control, "HOVER_S", 0.0)
    player.once("把地上的东西捡起来")
    assert len(game.taken) == 4 and len(game.done) == 4


def test_names_that_change_places_are_looked_at_again(wild) -> None:
    """When one is gone, something that nobody wants stands under the pointer."""
    player = wild(*heap())
    game = player.game

    def changes() -> None:
        names = [one.text for one in game.lying]
        corpse = names.index("BLOATED CORPSE")
        scrap = next((at for at, name in enumerate(names) if "SCRAP" in name), None)
        if scrap is not None:
            one, other = game.lying[corpse], game.lying[scrap]
            game.lying[corpse] = one._replace(at=other.at)
            game.lying[scrap] = other._replace(at=one.at)

    game.then = {look: changes for look in range(3, 12, 3)}
    player.once("把地上的东西捡起来")
    assert "BLOATED CORPSE" not in game.done and len(game.taken) == 4


def test_what_stays_is_clicked_on_its_own(wild) -> None:
    player = wild(*heap())
    player.game.large = {"DIVINE ORB"}
    said = player.once("把地上的东西捡起来")
    assert len(player.game.taken) == 3 and "神圣石捡不起来" in said


def test_maps_are_picked_up(wild) -> None:
    player = wild(
        lies("STRAND MAP", ((255, 255, 255), NIGHT), 0.3, 0.1),
        lies("EXALTED ORB", MONEY, -0.3, 0.1),
    )
    assert player.once("捡一下") == "捡起来的有：1 个崇高石、1 张Strand Map 地图。"
    assert set(player.game.done) == {"STRAND MAP", "EXALTED ORB"}


def test_a_map_that_shares_its_colours_with_gold_is_picked_up(wild) -> None:
    player = wild(
        lies("STRAND MAP", ((255, 255, 255), NIGHT), 0.3, 0.1),
        lies("500X GOLD", ((255, 255, 255), NIGHT), -0.3, 0.1),
    )
    assert player.once("捡一下") == "捡起来的有：1 张Strand Map 地图。"
    assert [thing.text for thing in player.game.lying] == ["500X GOLD"]


def test_the_character_goes_back_for_what_is_out_of_view(wild) -> None:
    player = wild(
        lies("CHAOS ORB", MONEY, 0.6, 0.0), lies("LEATHER BELT", BEST, -0.7, 0.1)
    )
    assert player.once("捡一下") == "捡起来的有：1 个混沌石、1 件暗金 Leather Belt。"
    assert set(player.game.done) == {"CHAOS ORB", "ground", "LEATHER BELT"}


@pytest.mark.parametrize(
    ("name", "look"),
    [("RUBY RING", ((255, 255, 119), NIGHT)), ("BLOATED CORPSE", SCRAP)],
)
def test_the_way_back_leads_over_no_other_name(wild, name, look) -> None:
    """A click on the ground would pick that up."""
    away = [lies(name, look, 0.6 - 0.3 * step, 0.0) for step in (1, 2, 3)]
    player = wild(
        lies("CHAOS ORB", MONEY, 0.6, 0.0), lies("LEATHER BELT", BEST, -0.7, 0.0), *away
    )
    assert player.once("捡一下") == "捡起来的有：1 个混沌石、1 件暗金 Leather Belt。"
    assert set(player.game.done) == {"CHAOS ORB", "ground", "LEATHER BELT"}


def test_what_is_not_found_again_is_told(wild) -> None:
    player = wild(
        lies("CHAOS ORB", MONEY, 0.6, 0.0), lies("LEATHER BELT", BEST, -0.7, 0.1)
    )
    game = player.game

    def gone() -> None:
        # Somebody else has picked it up.
        game.lying = [thing for thing in game.lying if "BELT" not in thing.text]

    game.soon(gone, 0.4)
    said = player.once("捡一下")
    assert said == (
        "捡起来的有：1 个混沌石。刚才还看到暗金 Leather Belt，走开以后没再找到。"
    )
    assert game.done.count("ground") <= loot.STEPS


def test_what_does_not_fit_leads_away_from_the_rest(wild) -> None:
    """The character has walked to it all the same, and then the other thing is out of view."""
    things = lies("LEATHER BELT", BEST, -0.6, 0.1), lies("CHAOS ORB", MONEY, 0.7, 0.0)
    player = wild(*things)
    player.game.large = {"LEATHER BELT"}
    assert player.once("捡一下") == (
        "捡起来的有：1 个混沌石。暗金 Leather Belt捡不起来，背包可能放不下了。"
    )
    player = wild(*things)
    game = player.game
    game.large = {"LEATHER BELT"}
    game.soon(lambda: game.lying.remove(things[1]), 0.6)
    assert player.once("捡一下") == (
        "暗金 Leather Belt捡不起来，背包可能放不下了。"
        "刚才还看到混沌石，走开以后没再找到。"
    )
    assert game.done.count("ground") <= loot.STEPS


def test_only_what_is_named_is_picked_up(wild) -> None:
    things = (
        lies("CHAOS ORB", MONEY, 0.3, 0.1),
        lies("ORB OF ALCHEMY", MONEY, 0.1, 0.1),
        lies("LEATHER BELT", BEST, -0.3, -0.2),
    )
    player = wild(*things)
    assert player.once("把地上的混沌石捡起来") == "捡起来的有：1 个混沌石。"
    assert player.once("捡暗金") == "捡起来的有：1 件暗金 Leather Belt。"
    assert player.once("捡暗金") == "地上没看到暗金装备。"
    assert player.game.done == ["CHAOS ORB", "LEATHER BELT"]


def test_a_pile_is_picked_up_with_the_pointer_on_it(wild) -> None:
    """A name is brighter while the pointer is on it. It is no other name then, and it is not gone."""
    names = "WAILING ESSENCE OF DOUBT", "WAILING ESSENCE OF RAGE", "CHAOS ORB"
    player = wild(
        *(lies(name, MONEY, 0.1, 0.05 * row) for row, name in enumerate(names))
    )
    # The pointer rests on one of them before anything is clicked.
    player.game.pointer = WIDTH / 2 + 0.1 * HEIGHT, HEIGHT / 2 + 0.05 * HEIGHT
    # The first click does nothing.
    player.game.deaf = 1
    said = player.once("捡一下")
    assert sorted(player.game.taken) == sorted(names)
    # Each of them is told once.
    assert said.count("1 个") == 3 and "2 个" not in said


def test_a_name_under_the_pointer_is_not_gone(wild) -> None:
    player = wild(lies("CHAOS ORB", MONEY, 0.1, 0.05))
    player.game.deaf = 9
    assert player.once("捡一下") == "混沌石捡不起来，背包可能放不下了。"


def test_several_of_the_same_are_counted(wild) -> None:
    player = wild(
        *(lies("CHAOS ORB", MONEY, 0.2, 0.04 * row) for row in range(4)),
        lies("2X CHAOS ORB", MONEY, -0.4, 0.1),
    )
    assert player.once("捡一下") == "捡起来的有：6 个混沌石。"
    assert len(player.game.done) == 5


def test_more_of_the_same_comes_and_goes_on_the_way(wild) -> None:
    """How many of them can be seen does not tell whether one was picked up."""
    player = wild(
        lies("CHAOS ORB", MONEY, -0.5, 0.0), lies("CHAOS ORB", MONEY, -1.1, 0.0)
    )
    assert player.once("捡一下") == "捡起来的有：2 个混沌石。"
    player = wild(
        lies("CHAOS ORB", MONEY, -0.5, 0.0), lies("CHAOS ORB", MONEY, 0.7, 0.0)
    )
    player.game.room = 0
    assert player.once("捡一下") == "混沌石捡不起来，背包可能放不下了。"
    assert player.game.done == ["CHAOS ORB"] * 2
    # The same while the player plays.
    player = wild(
        lies("CHAOS ORB", MONEY, -0.5, 0.0), lies("CHAOS ORB", MONEY, 0.7, 0.0)
    )
    player.game.room = 0
    assert player.plays(until=lambda: player.looter.refused) == loot.STOPPED


@pytest.mark.parametrize(
    ("before", "now", "last", "step"),
    [
        # All of them have moved, one has gone, and another one has come.
        ([(0.2, 0.2), (0.4, 0.3)], [(0.25, 0.2), (0.45, 0.3)], (0, 0), (0.05, 0)),
        (
            [(0.2, 0.2), (0.4, 0.3), (0.5, 0.6)],
            [(0.35, 0.3), (0.45, 0.6)],
            (0, 0),
            (-0.05, 0),
        ),
        (
            [(0.2, 0.2), (0.4, 0.3)],
            [(0.3, 0.2), (0.5, 0.3), (0.2, 0.2)],
            (0, 0),
            (0.1, 0),
        ),
        # The one that is left was one of two. It goes on as before.
        ([(0.2, 0.2), (0.5, 0.2)], [(0.24, 0.2)], (0.05, 0), (0.04, 0)),
        ([(0.2, 0.2), (0.5, 0.2)], [(0.46, 0.2)], (-0.05, 0), (-0.04, 0)),
        # A name that is so far away is another one.
        ([(0.2, 0.2)], [(0.8, 0.2)], (0.05, 0), None),
        ([(0.2, 0.2)], [], (0.05, 0), None),
    ],
)
def test_how_far_everything_has_moved(before, now, last, step) -> None:
    def names(places) -> list[loot.Drop]:
        boxes = [(x - 0.05, y - 0.01, x + 0.05, y + 0.01) for x, y in places]
        return [
            loot.Drop(Label(box, MONEY), filters.CURRENCY, "Chaos Orb") for box in boxes
        ]

    hands = SimpleNamespace(frame=(0, 0, 1600, 900))
    found = loot.shift(names(before), names(now), last, hands)
    assert found == (step and pytest.approx(step, abs=1e-9))


def test_a_name_that_jumps_is_still_there(wild) -> None:
    """On the way the game puts the names of things that lie together into another order."""
    player = wild(
        lies("CHAOS ORB", MONEY, 0.4, 0.0),
        lies("LEATHER BELT", BEST, 0.4, 0.05),
        lies("IRON FLASK", UNIQUE, 0.4, 0.1),
    )
    game = player.game
    first, game.room = game.lying[0], 0
    game.soon(lambda: game.lying.append(first._replace(at=at(0.4, 0.15))), 0.4)
    game.soon(lambda: game.lying.remove(first), 0.4)
    assert player.once("只捡混沌石") == "混沌石捡不起来，背包可能放不下了。"


def test_what_goes_out_of_view_was_not_picked_up(wild) -> None:
    player = wild(lies("LEATHER BELT", BEST, -0.6, 0.1))
    game = player.game
    # Something else leads the character away, soon after the click.
    game.speed, game.then[5] = 900, lambda: game.walk(at(0.7, 0.0), 0, None)
    assert player.once("捡一下") == "捡起来的有：1 件暗金 Leather Belt。"
    assert game.done.count("LEATHER BELT") == 2 and "ground" in game.done


@pytest.mark.parametrize(
    ("known", "seen", "left"),
    [
        ([(0.5, 0.5)], [(0.5, 0.5)], []),
        ([(0.5, 0.5)], [], [(0.5, 0.5)]),
        # Another one is there, or comes.
        ([(0.5, 0.5), (0.5, 0.6)], [(0.5, 0.6)], [(0.5, 0.5)]),
        ([(0.5, 0.5)], [(0.9, 0.5)], [(0.5, 0.5)]),
        # It has jumped. If two of them could have done that, the closer one has.
        ([(0.5, 0.5)], [(0.5, 0.64)], []),
        ([(0.5, 0.5), (0.5, 0.55)], [(0.5, 0.64)], [(0.5, 0.5)]),
    ],
)
def test_which_of_the_same_things_is_gone(known, seen, left) -> None:
    hands = SimpleNamespace(frame=(0, 0, 1600, 900))
    assert loot.without_partner(known, seen, hands) == left


def test_maps_and_what_goes_with_them_are_currency_too(wild) -> None:
    player = wild(
        lies("MAP (TIER 7)", GOOD_MAP, 0.3, 0.1),
        # That is how the reader has seen it at times.
        lies("MAP (ER 5)", LOW_MAP, 0.1, 0.2),
        lies("3X LEGION THREAD", THREAD, -0.1, 0.1),
        lies("VAAL REGALIA", THREAD, -0.2, -0.1),
        lies("FATED CLAW (TIER 4)", LOW_MAP, 0.2, -0.2),
    )
    said = player.once("捡一下")
    assert sorted(player.game.taken) == [
        "3X LEGION THREAD",
        "MAP (ER 5)",
        "MAP (TIER 7)",
    ]
    assert "3 个Legion Thread" in said and "1 张 T7 地图" in said


def test_only_maps_are_picked_up(wild) -> None:
    player = wild(
        lies("MAP (TIER 7)", GOOD_MAP, 0.3, 0.1),
        lies("LEGION THREAD", THREAD, -0.1, 0.1),
        lies("CHAOS ORB", MONEY, 0.1, 0.2),
    )
    assert player.once("只捡地图") == "捡起来的有：1 张 T7 地图。"
    assert player.game.taken == ["MAP (TIER 7)"]


def test_names_that_nobody_knows(wild) -> None:
    """The colours say that it is currency, so its name does not matter. On a dark ground it does."""
    player = wild(
        lies("ORB OF NOVELTY", MONEY, 0.3, 0.1),
        lies("SCROLL OF NOVELTY", DIM, 0.1, 0.2),
        lies("SCROLL OF WISDOM", DIM, -0.1, 0.1),
        lies("WAILING ESSENCE OF DOUBT", DIM, -0.2, -0.1),
    )
    said = player.once("捡一下")
    assert said == "捡起来的有：1 个疑惑之哀嚎精华、1 个知识卷轴、1 个Orb of Novelty。"


def test_an_inventory_without_room(wild) -> None:
    player = wild(
        lies("LEATHER BELT", BEST, 0.1, 0.1), lies("CHAOS ORB", MONEY, 0.5, 0.1)
    )
    player.game.room = 0
    said = player.once("捡一下")
    assert said == "暗金 Leather Belt、混沌石捡不起来，背包可能放不下了。"
    # Each was tried twice.
    assert len(player.game.done) == 4 and len(player.game.lying) == 2


def test_a_lost_click_is_made_again(wild) -> None:
    player = wild(lies("CHAOS ORB", MONEY, 0.3, 0.1))
    player.game.deaf = 1
    assert player.once("捡一下") == "捡起来的有：1 个混沌石。"
    assert player.game.done == ["CHAOS ORB"] * 2


def test_nothing_is_clicked_while_the_inventory_is_open(wild) -> None:
    """What is picked up then hangs on the pointer."""
    player = wild(lies("CHAOS ORB", MONEY, -0.3, 0.1))
    player.game.bag_open = True
    assert player.once("捡一下") == loot.COVERED
    assert player.game.done == player.game.carried == []
    # With nothing to pick up, the window does not matter.
    player.game.lying.clear()
    assert player.once("捡一下") == "地上没看到通货、地图和暗金装备。"


def test_a_character_on_its_way_arrives_first(wild) -> None:
    player = wild(lies("CHAOS ORB", MONEY, 0.3, 0.1))
    game = player.game
    game.speed = 900
    game.walk(at(-0.4, 0.2), 0, None)
    assert player.once("捡一下") == "捡起来的有：1 个混沌石。"
    assert game.done == ["CHAOS ORB"]


def test_a_picture_that_never_rests(wild, monkeypatch) -> None:
    monkeypatch.setattr(loot, "SETTLES", 0.3)
    player = wild(lies("CHAOS ORB", MONEY, 0.0, 0.1))
    # Slow enough that it stays in view for some seconds.
    player.game.speed = 250
    player.game.walk(at(5, 0.4), 0, None)
    assert player.once("捡一下") == loot.UNSTEADY
    assert player.game.done == []


def test_what_lies_under_the_buttons_is_left(wild) -> None:
    player = wild(
        lies("CHAOS ORB", MONEY, 0.1, 0.42), lies("CHAOS ORB", MONEY, 0.75, -0.35)
    )
    assert "没看到" in player.once("捡一下") and player.game.done == []


def test_without_a_filter_everything_is_read(wild, tmp_path) -> None:
    player = wild(
        lies("CHAOS ORB", (PLAIN, BLACK), 0.3, 0.1),
        lies("LEATHER BELT", (BROWN, BLACK), -0.3, 0.1),
        lies("IRON RING", ((200, 200, 200), BLACK), 0.1, 0.1),
        lies("FAUSTUS", (PLAIN, BLACK), 0.0, -0.1),
    )
    (tmp_path / "production_Config.ini").unlink()
    said = player.once("捡一下")
    assert said == "捡起来的有：1 个混沌石、1 件暗金 Leather Belt。"
    assert "没找到" in player.log[0]


def test_without_the_reader(wild, monkeypatch) -> None:
    player = wild(lies("CHAOS ORB", MONEY, 0.3, 0.1))
    monkeypatch.setattr(ocr, "ready", lambda: False)
    # The model can do that, too.
    assert player.once("捡一下") is None
    assert player.once("自动拾取") == loot.NO_READER
    assert not player.looter.on and player.game.done == []


def test_the_game_goes_away(wild) -> None:
    player = wild(lies("CHAOS ORB", MONEY, 0.3, 0.1))
    player.game.then[2] = lambda: setattr(player.game, "front", (7, "Safari"))
    assert player.once("捡一下") == "游戏不在最前面了，我先停下来。"
    assert player.game.done == []


# ---- While the player plays


def test_things_are_picked_up_while_the_player_rests(wild) -> None:
    player = wild(
        lies("CHAOS ORB", MONEY, 0.1, 0.1), lies("LEATHER BELT", BEST, 0.7, 0.1)
    )
    game = player.game
    game.pointer = 700.0, 300.0
    said = player.plays(until=lambda: len(game.taken) == 2)
    assert game.taken == ["CHAOS ORB", "LEATHER BELT"]
    # The pointer is where the player has left it.
    assert game.pointer == pytest.approx((700, 300), abs=1)
    assert said.startswith("自动拾取关了。")
    assert player.begun == 0


def test_the_report_of_a_walk(wild) -> None:
    player = wild(lies("2X CHAOS ORB", MONEY, 0.1, 0.1))
    said = player.plays(until=lambda: player.looter.got)
    assert said == "自动拾取关了。捡起来的有：2 个混沌石。"
    assert player.once("捡到什么了") == "捡起来的有：2 个混沌石。"
    assert player.once("停止自动拾取") == "自动拾取本来就没开。"
    assert "自动捡起来了：2 个混沌石" in player.log


def test_only_what_is_near_until_the_player_rests_longer(wild, monkeypatch) -> None:
    monkeypatch.setattr(loot, "LONG_REST", 60)
    player = wild(
        lies("CHAOS ORB", MONEY, 0.1, 0.1), lies("ORB OF ALCHEMY", MONEY, 0.6, 0.1)
    )
    player.plays(seconds=0.8)
    assert player.game.taken == ["CHAOS ORB"]


def test_a_moving_pointer_is_no_rest(wild) -> None:
    """The player aims at something far away. What lies near is still picked up."""
    player = wild(
        lies("CHAOS ORB", MONEY, 0.05, 0.1), lies("ORB OF ALCHEMY", MONEY, 0.7, 0.1)
    )
    game = player.game

    def moves() -> bool:
        x, y = game.pointer
        game.pointer = 500 + (x - 460) % 400, y
        return False

    game.hand = moves
    player.plays(seconds=1.2)
    assert game.taken == ["CHAOS ORB"]


def test_hands_that_are_busy_are_left_alone(wild) -> None:
    player = wild(lies("CHAOS ORB", MONEY, 0.1, 0.1))
    player.game.hand = lambda: True
    player.plays(seconds=0.6)
    # Nobody has even looked.
    assert player.game.done == [] and player.game.views == 0


def test_somebody_who_goes_on_at_once_has_it_anyway(wild) -> None:
    player = wild(lies("CHAOS ORB", MONEY, 0.1, 0.1))
    game = player.game
    # The player walks on as soon as it is taken.
    game.hand = lambda: bool(game.taken)
    said = player.plays(until=lambda: game.taken and player.looter.got)
    assert said == "自动拾取关了。捡起来的有：1 个混沌石。"


def test_the_player_takes_over_on_the_way(wild) -> None:
    player = wild(lies("CHAOS ORB", MONEY, 0.7, 0.1))
    game = player.game
    game.speed = 200
    game.hand = lambda: bool(game.done)
    player.plays(seconds=1.5)
    # It was clicked once, and then the player went somewhere else.
    assert game.done == ["CHAOS ORB"] and game.taken == []
    assert not player.looter.refused


@pytest.mark.parametrize("why", ["asking", "town", "elsewhere"])
def test_it_waits_while_nobody_plays(wild, why: str) -> None:
    player = wild(lies("CHAOS ORB", MONEY, 0.1, 0.1))
    if why == "asking":
        player.asking = True
    elif why == "town":
        player.area = "HideoutCoastal"
    else:
        player.game.front = 7, "Safari"
    player.plays(seconds=0.4)
    assert player.game.views == 0
    # It goes on as soon as the player does.
    player.asking, player.area, player.game.front = False, "MapWorldsStrand", GAME
    player.plays(until=lambda: player.game.taken)
    assert player.game.taken == ["CHAOS ORB"]


def test_it_says_where_it_will_begin(wild) -> None:
    player = wild()
    assert loot.LATER not in asyncio.run(answered(player, "自动拾取"))
    player.area = "HideoutCoastal"
    assert loot.LATER in asyncio.run(answered(player, "自动拾取"))


async def answered(player: Player, words: str) -> str:
    said = await player.says(words)
    player.looter.task.cancel()
    return said


def test_a_pointer_outside_of_the_game(wild) -> None:
    player = wild(lies("CHAOS ORB", MONEY, 0.1, 0.1))
    player.game.pointer = WIDTH + 200.0, 300.0
    player.plays(seconds=0.4)
    assert player.game.done == [] and player.game.views


def test_an_open_inventory_stops_it_for_a_while(wild) -> None:
    player = wild(lies("CHAOS ORB", MONEY, -0.1, 0.1))
    game = player.game
    game.bag_open = True
    player.plays(seconds=0.5)
    assert game.done == game.carried == []
    game.bag_open = False
    player.plays(until=lambda: game.taken)
    assert game.taken == ["CHAOS ORB"]


def test_things_that_do_not_fit_are_left(wild) -> None:
    player = wild(
        lies("LEATHER BELT", BEST, 0.1, 0.1), lies("CHAOS ORB", MONEY, 0.0, 0.2)
    )
    game, room = player.game, player.game.room
    game.room = 0
    game.then[1] = lambda: None

    def refused() -> bool:
        if player.looter.refused:
            game.room = room
        return bool(game.taken)

    player.plays(until=refused)
    [name] = player.looter.refused
    assert len(game.done) == 3 and len(game.taken) == 1
    assert any("捡不起来" in said for said in player.shown)
    # In another area it is tried again.
    player.area = "MapWorldsMesa"
    player.plays(until=lambda: len(game.taken) == 2)
    assert len(game.taken) == 2


def test_a_full_inventory_ends_it(wild) -> None:
    names = "LEATHER BELT", "PROPHET CROWN", "ONYX AMULET", "IRON FLASK"
    player = wild(
        *(lies(name, BEST, 0.1, 0.04 * row) for row, name in enumerate(names))
    )
    player.game.room = 0
    said = player.plays(seconds=8)
    assert said == loot.NOT_ON and player.shown[-1] == loot.FULL
    assert len(player.game.done) == 6


def test_errors_do_not_last(wild, monkeypatch) -> None:
    player = wild(lies("CHAOS ORB", MONEY, 0.1, 0.1))
    game, errors = player.game, []

    def fails() -> None:
        errors.append(1)
        game.then[game.views + 1] = fails
        raise ValueError("odd")

    game.then[1] = fails
    said = player.plays(seconds=5)
    # A picture that cannot be taken is no error: the game shows nothing while it loads.
    assert said.startswith("自动拾取关了") and len(errors) > 5
    monkeypatch.setattr(loot.plates, "find", lambda *args: 1 / 0)
    game.then.clear()
    said = player.plays(seconds=5)
    assert said == loot.NOT_ON and player.shown[-1] == loot.FAILING
    assert sum("自动拾取出错" in line for line in player.log) == loot.MOST_ERRORS


def test_another_wish_changes_what_is_picked_up(wild) -> None:
    player = wild(
        lies("CHAOS ORB", MONEY, 0.1, 0.1), lies("LEATHER BELT", BEST, 0.1, 0.2)
    )
    game = player.game

    async def play() -> None:
        assert "暗金装备。" in await player.says("自动捡暗金")
        first = player.looter.task
        while not game.taken:
            await asyncio.sleep(0.01)
        assert game.taken == ["LEATHER BELT"]
        assert "我会捡通货。" in await player.says("自动拾取，只捡通货")
        # The same task goes on.
        assert player.looter.task is first
        while len(game.taken) < 2:
            await asyncio.sleep(0.01)
        player.looter.stop()

    asyncio.run(asyncio.wait_for(play(), 5))
    assert game.taken == ["LEATHER BELT", "CHAOS ORB"]


# ---- With the reader


# ---- In the companion


@pytest.fixture
def evening(quick, monkeypatch: pytest.MonkeyPatch, tmp_path):  # noqa: F811
    """The whole companion, while the player is in a map."""

    def begin(*lying) -> Evening:
        evening = Evening(outside(Ground(*lying), monkeypatch, tmp_path))
        evening.companion.looter.reader = filters.Reader([tmp_path])
        evening.journal.state.area_id = "MapWorldsStrand"
        return evening

    return begin


async def happens(condition: Callable[[], object], seconds: float = 5.0) -> None:
    async with asyncio.timeout(seconds):
        while not condition():
            await asyncio.sleep(0.01)


def test_the_companion_picks_up_beside_everything_else(evening) -> None:
    async def play() -> None:
        player = evening(lies("CHAOS ORB", MONEY, 0.1, 0.1))
        game, companion = player.game, player.companion
        assert (await player.ask("自动拾取")).startswith("自动拾取开了")
        await happens(lambda: game.taken == ["CHAOS ORB"])
        # What the player asks for comes first, and nobody else moves the mouse until it is done.
        waits, asked = asyncio.Event(), companion.trader.answer

        async def slowly(*args) -> str:
            game.lying.append(lies("DIVINE ORB", MONEY, 0.0, 0.2))
            await asyncio.sleep(0.3)
            assert game.taken == ["CHAOS ORB"]
            waits.set()
            return "好了。"

        companion.trader.answer = slowly
        assert await player.ask("把混沌石换成神圣石") == "好了。" and waits.is_set()
        companion.trader.answer = asked
        await happens(lambda: len(companion.looter.got) == 2)
        assert await player.ask("捡到什么了") == "捡起来的有：1 个混沌石、1 个神圣石。"
        # One word is enough to end it.
        said = await player.ask("停")
        assert said == "自动拾取关了。捡起来的有：1 个混沌石、1 个神圣石。"
        assert not companion.looter.on and not player.asked

    asyncio.run(play())


def test_a_no_is_meant_for_the_plan_that_waits(evening) -> None:
    async def play() -> None:
        player = evening()
        companion = player.companion
        await player.ask("自动拾取")

        async def refused(*args) -> str:
            companion.trader.attentive = 0.0
            return "那就不换了。"

        companion.trader.answer = refused
        companion.trader.attentive = time.monotonic() + 60
        assert await player.ask("取消") == "那就不换了。" and companion.looter.on
        assert (await player.ask("取消")).startswith("自动拾取关了")

    asyncio.run(play())


def test_only_a_player_in_the_wild_plays(evening) -> None:
    async def play() -> None:
        player = evening()
        companion, state = player.companion, player.journal.state
        assert companion.playing() == (GAME[0], "MapWorldsStrand")
        for area in ("HideoutElegant", "1_1_town", ""):
            state.area_id = area
            assert companion.playing() is None, area
        state.area_id = "1_1_2"
        assert companion.playing()
        player.game.front = 77, "Safari"
        assert companion.playing() is None
        player.game.front = GAME
        companion.question = asyncio.create_task(asyncio.sleep(60))
        assert companion.playing() is None
        await player.companion.end()
        assert companion.question.cancelled() and companion.playing()

    asyncio.run(play())


def test_it_ends_with_the_companion(evening) -> None:
    async def play() -> None:
        player = evening()
        await player.companion.end()
        await player.ask("自动拾取")
        assert player.companion.looter.on
        await player.companion.end()
        assert not player.companion.looter.on

    asyncio.run(play())


def test_names_are_read_from_the_picture(
    reader: None, monkeypatch: pytest.MonkeyPatch, tmp_path  # noqa: F811
) -> None:
    rows, ready = ocr.rows, ocr.ready
    game = outside(
        Ground(
            lies("4X CHAOS ORB", MONEY, 0.4, 0.1),
            lies("LEATHER BELT", BEST, -0.5, -0.2),
            lies("PROPHET CROWN", UNIQUE, -0.2, 0.1),
            lies("SCROLL OF WISDOM", DIM, 0.1, 0.05),
            lies("FAUSTUS", (PLAIN, NIGHT), 0.0, -0.1),
        ),
        monkeypatch,
        tmp_path,
    )
    monkeypatch.setattr(ocr, "rows", rows)
    monkeypatch.setattr(ocr, "ready", ready)
    player = Player(game, tmp_path)
    game.bag_open, game.lying[0] = True, lies("4X CHAOS ORB", MONEY, -0.1, 0.2)
    assert player.once("捡一下") == loot.COVERED
    game.bag_open = False
    said = player.once("捡一下")
    assert sorted(said.removeprefix("捡起来的有：").rstrip("。").split("、")) == [
        "1 个知识卷轴",
        "1 件暗金 Leather Belt",
        "1 件暗金 Prophet Crown",
        "4 个混沌石",
    ]
    assert game.done and "FAUSTUS" not in game.done
