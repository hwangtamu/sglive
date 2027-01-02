"""Making many maps in the stash ready at a time, in a stand-in for the hideout."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import pytest

pytest.importorskip("cv2")

from companion import maps, trade
from companion.batch import BLUE, IDENTIFY, ROLL, Batcher, hear
from companion.cards import MAGIC, RARE, UNIQUE
from companion.maps import ALCHEMY, ALL, SCOURING, WISDOM
from test_companion_exchange import reader  # noqa: F401
from test_companion_maps import Player
from test_companion_trade import Evening, quick  # noqa: F401
from tests.chartroom import (
    CHAINS,
    LIFE,
    NO_REGENERATION,
    Chart,
    Chartroom,
    at_home,
)
from tests.hideout import GAME, Item

WHITE, BLUE_ONE = Chart(6), Chart(6, MAGIC, (LIFE,))
READY, BAD = Chart(6, RARE, (LIFE,)), Chart(6, RARE, (LIFE, NO_REGENERATION))
UNREAD = Chart(6, RARE, (CHAINS,), unread=True)


class Batches(Player):
    def says(self, words: str) -> str | None:
        batcher = Batcher(self.mapper)
        return asyncio.run(batcher.answer(words, GAME[0], self.begin))


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch, tmp_path) -> Callable[..., Batches]:
    def begin(*charts: Chart) -> Batches:
        game = at_home(Chartroom(), monkeypatch, tmp_path)
        game.vault = {(6, 0): list(charts)}
        return Batches(game)

    return begin


def lying(player: Batches) -> list[Chart]:
    return sorted(player.game.vault[6, 0])


@pytest.mark.parametrize(
    "text, what, meant",
    [
        ("在仓库里批量洗地图", ROLL, {}),
        ("在仓库里批量洗地图，包括鉴定地图和重铸蓝色地图", ROLL, {}),
        ("把仓库里的 T6 都洗了", ROLL, {"tier": 6}),
        ("洗五十张 T6 放回仓库", ROLL, {"tier": 6, "count": 50}),
        ("批量洗所有等级的地图", ROLL, {"tier": 16, "least": 1}),
        ("bulk roll T6 maps", ROLL, {"tier": 6}),
        ("鉴定仓库里的地图", IDENTIFY, {}),
        ("把仓库里没鉴定的地图鉴定了", IDENTIFY, {}),
        ("identify the maps in my stash", IDENTIFY, {}),
        ("重铸蓝色地图", BLUE, {}),
        ("把仓库里的蓝色地图重铸了", BLUE, {}),
        ("鉴定并重铸蓝色地图", BLUE, {}),
        ("把仓库里的Tier7地图洗一下", ROLL, {"tier": 7}),
        ("把仓库里的 tier 7 地图点金", ROLL, {"tier": 7}),
        ("批量洗Tier7地图", ROLL, {"tier": 7}),
        ("把仓库里的T7地图洗成黄图", ROLL, {"tier": 7}),
    ],
)
def test_words_about_many_maps(text: str, what: str, meant: dict) -> None:
    task = hear(text)
    assert task and task.what == what and not task.here
    assert task.order == maps.Order(**{"rolls": True, "count": ALL, **meant})


@pytest.mark.parametrize(
    "text, what, pages",
    [
        ("把1-6页的Tier7地图洗成稀有地图", ROLL, (1, 6)),
        ("洗仓库第一到三页的 T7 地图", ROLL, (1, 3)),
        ("把第2页的T7地图洗了", ROLL, (2, 2)),
        ("批量洗前两页的 T7 地图", ROLL, (1, 2)),
        ("鉴定仓库里第 3 页的 T7 地图", IDENTIFY, (3, 3)),
        ("roll the T7 maps on page 2 to 4", ROLL, (2, 4)),
    ],
)
def test_words_about_some_pages(text: str, what: str, pages: tuple) -> None:
    task = hear(text)
    assert task and (task.what, task.order.tier) == (what, 7)
    assert (task.first, task.last) == pages and task.order.count == ALL


@pytest.mark.parametrize(
    "text",
    """洗地图|洗五张 T6|从仓库拿五张 T6 洗了|从仓库里拿 5 张 T6 地图出来洗|把背包里的地图都洗了|洗蓝色装备|鉴定装备
    鉴定卷轴在哪|把地图放回仓库|重铸石放回仓库|批量兑换精华|洗地图划算吗|洗一张地图然后开|批量洗地图然后开一张|批量开图""".replace(
        "\n", "|"
    ).split(
        "|"
    ),
)
def test_words_about_something_else(text: str) -> None:
    assert hear(text.strip()) is None


def test_everything_that_needs_it_and_nothing_else(home) -> None:
    corrupted = Chart(6, RARE, (NO_REGENERATION,), corrupted=True)
    legend = Chart(6, UNIQUE, (LIFE,))
    player = home(WHITE, BLUE_ONE, READY, BAD, UNREAD, corrupted, legend, WHITE)
    game = player.game
    game.bag[7] = Item("Boots", lines=("ARMOUR: 12",))
    before = dict(game.purse)
    said = player.says("批量洗 T6 地图")
    assert said == (
        "洗好了 5 张地图。碰到“不能回复生命、魔力”，重洗了 1 次。"
        "用了 1 个知识卷轴、2 个重铸石、4 个点金石。"
        "有 1 张没洗：已经腐化，改不了。有 1 张没洗：是传奇地图。"
        "另外有 1 张不用动。都放回仓库了。"
    )
    read = UNREAD._replace(unread=False)
    assert lying(player) == sorted([READY] * 5 + [read, corrupted, legend])
    assert list(game.bag) == [7] and not game.hand and not game.orb
    spent = {orb: before[orb] - left for orb, left in game.purse.items()}
    assert {orb: n for orb, n in spent.items() if n} == {
        WISDOM: 1,
        SCOURING: 2,
        ALCHEMY: 4,
    }
    # Each orb was taken onto the pointer once for all of them.
    uses = [name for name in game.done if name.startswith("use ")]
    assert uses == [f"use {orb}" for orb in (WISDOM, SCOURING, ALCHEMY)]
    assert "会用掉" in player.shown[0]
    # The second time nothing is left to do, and nothing is spent.
    game.done.clear()
    assert "没有要洗的" in player.says("批量洗 T6 地图")
    assert not any(name.startswith(("ctrl", "use")) for name in game.done)


def test_only_the_blue_ones(home) -> None:
    player = home(WHITE, BLUE_ONE, BAD, BLUE_ONE)
    said = player.says("重铸仓库里的蓝色 T6 地图")
    assert said.startswith("洗好了 2 张地图。用了 2 个重铸石、2 个点金石。")
    assert lying(player) == sorted([WHITE, BAD, READY, READY])


def test_they_are_only_identified(home) -> None:
    blue = BLUE_ONE._replace(unread=True)
    player = home(UNREAD, WHITE, blue)
    said = player.says("鉴定仓库里的 T6 地图")
    assert said.startswith("鉴定了 2 张地图。用了 2 个知识卷轴。")
    assert lying(player) == sorted([UNREAD._replace(unread=False), WHITE, BLUE_ONE])


def test_identified_in_the_inventory(home) -> None:
    player = home()
    player.game.bag = {0: UNREAD, 1: WHITE}
    assert player.says("鉴定背包里的地图").startswith("鉴定了 1 张地图。")
    assert player.game.bag == {0: UNREAD._replace(unread=False), 1: WHITE}


def test_more_than_fit_into_the_inventory(home) -> None:
    """Several loads, and maps on another page too."""
    player = home(*[WHITE] * 5)
    game = player.game
    game.vault[6, 1] = [WHITE] * 2
    game.bag = dict.fromkeys(range(57), Item("Boots", lines=("ARMOUR: 12",)))
    said = player.says("批量洗 T6 地图")
    assert said == "洗好了 7 张地图。用了 7 个点金石。都放回仓库了。"
    assert lying(player) == [READY] * 7 and not game.vault[6, 1]


def test_only_the_pages_that_were_named(home) -> None:
    player = home(WHITE)
    game = player.game
    game.vault |= {(6, page): [WHITE] for page in (1, 2, 3)}
    said = player.says("把2-3页的Tier6地图洗成稀有地图")
    assert "洗好了 2 张地图" in said, said
    # The first and the last page were not touched. What was finished can lie on another page than before.
    assert game.vault[6, 0][0] == WHITE and game.vault[6, 3] == [WHITE]
    everything = [one for those in game.vault.values() for one in those]
    assert sorted(everything) == sorted([WHITE] * 2 + [READY] * 2)


def test_no_more_than_the_player_has_said(home) -> None:
    player = home(*[WHITE] * 4)
    said = player.says("批量洗两张 T6 地图")
    assert said == "洗好了 2 张地图。用了 2 个点金石。都放回仓库了。"
    assert lying(player) == sorted([WHITE] * 2 + [READY] * 2)


def test_the_orbs_run_out(home) -> None:
    """What was taken out goes back all the same."""
    player = home(*[WHITE] * 3)
    player.game.purse[ALCHEMY] = 2
    said = player.says("批量洗 T6 地图")
    assert said.startswith("洗好了 2 张地图。用了 2 个点金石。")
    assert said.endswith(maps.USED_UP.format(orb="点金石"))
    assert lying(player) == sorted([WHITE, READY, READY]) and not player.game.bag


def test_an_orb_that_was_not_taken_moves_the_maps(home) -> None:
    """Then each click puts one map down and picks up the next one. None of them is lost."""
    player = home(*[WHITE] * 3)
    player.game.numb = 1
    said = player.says("批量洗 T6 地图")
    assert said == "洗好了 3 张地图。用了 3 个点金石。都放回仓库了。"
    assert lying(player) == [READY] * 3 and not player.game.hand


def test_what_never_comes_out_right_is_not_tried_again(home) -> None:
    player = home(WHITE)
    game = player.game
    game.purse[SCOURING], game.brings = 20, [(NO_REGENERATION,)] * 30
    said = player.says("批量洗 T6 地图")
    assert "有 1 张没洗：洗了 8 次还是带着不要的词缀。" in said
    assert game.purse[ALCHEMY] == 49 and not game.bag


def test_the_companion_understands_it(
    quick: None, monkeypatch, tmp_path  # noqa: F811
) -> None:
    game = at_home(Chartroom(), monkeypatch, tmp_path)
    game.vault = {(6, 0): [WHITE] * 2}

    async def play() -> None:
        evening = Evening(game)
        evening.journal.state.area_id = "HideoutCoastal"
        said = await evening.ask("洗两张 T6 放回仓库")
        done = "洗好了 2 张地图。用了 2 个点金石。都放回仓库了。"
        assert said == f"{trade.START}{done}" and not evening.asked
        # Another question ends it, with no orb and no map on the pointer.
        game.vault = {(6, 0): [WHITE] * 2}
        game.taken = lambda: evening.companion.press()
        await evening.ask("批量洗 T6 地图")
        assert not game.orb and not game.hand
        assert len(game.bag) + len(game.vault[6, 0]) == 2

    asyncio.run(play())


def test_the_whole_way_read_from_the_picture(
    reader: None, monkeypatch, tmp_path  # noqa: F811
) -> None:
    game = at_home(Chartroom(), monkeypatch, tmp_path, reader=True)
    # The small model needs longer than the stand-in.
    for module, waits in (
        (trade, {"SOON": 6.0, "NAMES_SHOWN": 2.0}),
        (maps, {"LOADS": 3.0, "APPEARS": 4.0, "FOLLOWS": 4.0}),
    ):
        for name, seconds in waits.items():
            monkeypatch.setattr(module, name, seconds)
    game.vault = {(6, 0): [READY, BLUE_ONE, UNREAD]}
    said = Batches(game).says("批量洗 T6 地图")
    assert said == (
        "洗好了 2 张地图。用了 1 个知识卷轴、1 个重铸石、1 个点金石。另外有 1 张不用动。都放回仓库了。"
    )
    read = UNREAD._replace(unread=False)
    assert sorted(game.vault[6, 0]) == sorted([READY, READY, read])
