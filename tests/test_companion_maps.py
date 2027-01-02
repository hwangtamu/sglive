"""Making maps ready and opening them, in a stand-in for the hideout."""

from __future__ import annotations

import asyncio
import io
import time
from collections.abc import Callable

import pytest

pytest.importorskip("cv2")

from companion import atlas, cards, landmarks, maps, ocr, panels, stow, trade
from companion.atlas import WHITE
from companion.cards import MAGIC, RARE, UNIQUE
from companion.icons import Icons
from companion.maps import (
    ACTIVATE,
    ALCHEMY,
    ALL,
    ATLAS,
    OPEN,
    PLACE,
    PORTAL,
    SCOURING,
    WISDOM,
    VAAL,
    Mapper,
    Order,
    hear,
)
from PIL import Image
from test_companion_exchange import reader  # noqa: F401
from test_companion_stash import STASH_CELLS
from test_companion_trade import Evening, quick  # noqa: F401
from tests.chartroom import (
    BUTTON,
    CHAINS,
    LIFE,
    NO_REGENERATION,
    PLACES,
    REFLECT,
    SLOT,
    TWO_BOSSES,
    Chart,
    Chartroom,
    at_home,
    cell,
)
from tests.hideout import GAME, HEIGHT, WIDTH, Item


class Player:
    """Says what is to be done with maps, and keeps what is answered."""

    def __init__(self, game: Chartroom) -> None:
        self.game, self.log, self.shown, self.begun = game, [], [], 0
        trader = trade.Trader(game, None, self.shown.append, self.log.append)
        trader.in_the_wild = game.in_map
        self.stower = stow.Stower(trader, self.shown.append, self.log.append, Icons())
        self.tier = 0
        self.mapper = Mapper(
            trader,
            self.stower,
            self.shown.append,
            self.log.append,
            lambda: self.tier,
        )

    def begin(self) -> None:
        self.begun += 1

    def says(self, words: str) -> str | None:
        return asyncio.run(self.mapper.answer(words, GAME[0], self.begin))


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch, tmp_path) -> Callable[..., Player]:
    def begin(*charts: Chart) -> Player:
        game = at_home(Chartroom(), monkeypatch, tmp_path)
        game.bag.update(enumerate(charts))
        return Player(game)

    return begin


# What is said when a white map was made ready on the way.
MADE = "洗好了 1 张地图。用了 1 个点金石。"


# ---- What the words ask for

NEVER = cards.NO_REGENERATION


@pytest.mark.parametrize(
    "text, meant",
    [
        # Making them ready.
        ("洗地图", {}),
        ("帮我洗一下地图。", {}),
        ("把背包里的地图洗了", {}),
        ("给地图点金", {}),
        ("用点金石点一下背包里的地图", {}),
        ("把白图点成黄图", {}),
        ("点图", {}),
        ("roll my maps", {}),
        ("把背包里的地图都洗一下", {"count": ALL}),
        ("把这些地图洗一洗", {"count": ALL}),
        ("洗五张T6", {"count": 5, "tier": 6}),
        ("洗三张六级图", {"count": 3, "tier": 6}),
        ("点三张 T6", {"count": 3, "tier": 6}),
        ("洗两张图，别开", {"count": 2}),
        ("roll 5 T6 maps", {"count": 5, "tier": 6}),
        ("从仓库里拿 5 张 T6 地图出来洗", {"count": 5, "tier": 6, "takes": True}),
        ("把这张洗了", {"this": True}),
        ("洗地图，不要反射", {"avoid": (NEVER, "反射伤害")}),
        ("洗地图，反射的不要", {"avoid": (NEVER, "反射伤害")}),
        ("洗地图，不能回复生命和魔力的不要", {}),
        ("洗地图洗到没有反射为止", {"avoid": (NEVER, "反射伤害")}),
        ("洗地图，别有元素要害和脆弱", {"avoid": (NEVER, "元素要害", "脆弱")}),
        ("洗地图，不要反伤，也不要吸血的", {"avoid": (NEVER, "反射伤害", "不能偷取")}),
        ("洗地图，词缀随便", {"avoid": ()}),
        ("洗地图，不能回复也行", {"avoid": ()}),
        ("洗地图，不要冰缓地面", {"rolls": False, "unknown": "冰缓地面"}),
    ],
)
def test_words_about_making_maps_ready(text: str, meant: dict) -> None:
    assert hear(text) == Order(**{"rolls": True, **meant})


@pytest.mark.parametrize(
    "text, meant",
    [
        ("alch and go", {"rolls": True}),
        ("Alch & go", {"rolls": True}),
        ("alch and go 一张 T6", {"rolls": True, "count": 1, "tier": 6}),
        ("洗一张地图然后开", {"rolls": True, "count": 1}),
        ("洗图开图", {"rolls": True}),
        ("洗完直接开", {"rolls": True}),
        ("洗一张地图然后激活", {"rolls": True, "count": 1}),
        ("洗一张图开了进去", {"rolls": True, "count": 1, "enters": True}),
        (
            "洗一张 T6，不要反射，然后开 Burial Chambers",
            {
                "rolls": True,
                "count": 1,
                "tier": 6,
                "area": "Burial Chambers",
                "avoid": (NEVER, "反射伤害"),
            },
        ),
        ("洗五张 T6 然后开一张", {"rolls": True, "count": 5, "tier": 6}),
        ("拿一张 T6 洗了开", {"rolls": True, "count": 1, "tier": 6, "takes": True}),
        ("开图", {}),
        ("开图吧", {}),
        ("用地图装置打开地图", {}),
        ("打开地图传送门", {}),
        ("开一张 T6", {"count": 1, "tier": 6}),
        ("开一张T6，不用洗", {"count": 1, "tier": 6}),
        ("从仓库拿一张 T6 开图", {"count": 1, "tier": 6, "takes": True}),
        ("开一张 T6 的 Strand", {"count": 1, "tier": 6, "area": "Strand"}),
        ("开Strand", {"area": "Strand"}),
        ("把背包里的地图开了", {}),
        ("把这张图开了", {"this": True}),
        ("把这张图打开", {"this": True}),
        ("开图进去", {"enters": True}),
        ("开图，先别进去", {}),
        ("open a T6 map", {"count": 1, "tier": 6}),
        ("open a map and go in", {"count": 1, "enters": True}),
        ("run a T6 Burial Chambers map", {"tier": 6, "area": "Burial Chambers"}),
        ("把地图放进地图装置", {"aim": PLACE}),
        ("放一张 T6 进地图装置", {"aim": PLACE, "count": 1, "tier": 6}),
        ("把这张地图放进装置，先别开", {"aim": PLACE, "this": True}),
        ("激活", {"aim": ACTIVATE}),
        ("点一下激活按钮", {"aim": ACTIVATE}),
        ("打开地图装置", {"aim": ATLAS}),
        ("点一下地图装置", {"aim": ATLAS}),
        ("拿三张 T6", {"aim": "", "takes": True, "count": 3, "tier": 6}),
        ("取出地图", {"aim": "", "takes": True}),
        ("进图", {"aim": "", "enters": True}),
        ("进传送门吧", {"aim": "", "enters": True}),
        ("再来一张", {"aim": "", "count": 1, "again": True}),
        ("再来一个图", {"aim": "", "count": 1, "again": True}),
        ("下一张", {"aim": "", "count": 1, "again": True}),
        ("再开一张", {"count": 1, "again": True}),
        ("继续洗", {"aim": "", "rolls": True, "again": True}),
    ],
)
def test_words_about_opening_maps(text: str, meant: dict) -> None:
    assert hear(text) == Order(**{"aim": OPEN, **meant})


@pytest.mark.parametrize(
    "text",
    """我刚开了一张图|开了三张图了|我洗了五张图|今天开了几张图|开过几张图|他死在这张图里|我这张图打了多久
    截图|开图形设置|打开地图|打开星图|打开地图页|换到地图页|离开这张图|开传送门回城|把地图放回仓库|把T6放回仓库
    这张图怎么打|这张地图的词缀是什么|帮我看看这张地图|洗地图划算吗|地图怎么洗|地图洗好了吗|这张地图值钱吗
    洗点|重洗天赋|洗装备|洗一下|卖地图|买一张地图|捡地图|从背包拿出点金石|把点金石换成混沌石|从仓库拿一颗点金石
    洗 T6 和 T7|洗三张开两张|去找地图装置|地图装置在哪|激活技能|激活传送点|再来一次|继续|停|开始|地图|T6
    打开 Safari|打开YouTube|Open Safari|open settings|open the inventory|start dictation|Orb of Alchemy
    take me back to my hideout|take me back to Town|go back to my hideout and open a map|activate the portal
    再来一个|再来一次|拿T十六三张|开一张 T19|仓库打开了|仓库开了
    开始自动拾取|打开背包|打开仓库|开个门|开门|把门打开|开一下交易行|开装置旁边的箱子|下单|你好""".replace(
        "\n", "|"
    ).split(
        "|"
    ),
)
def test_words_about_something_else(text: str) -> None:
    assert hear(text.strip()) is None


@pytest.mark.parametrize(
    "last, words, meant",
    [
        # Nobody knows what "再来一张" is about.
        (None, "再来一张", None),
        (None, "再开一张", Order(aim=OPEN)),
        ("alch and go", "再来一张", hear("alch and go")),
        ("洗一张 T6 然后开", "下一张", hear("洗一张 T6 然后开")),
        # The others are still there, and ready.
        ("洗五张 T6 然后开一张", "再来一张", Order(aim=OPEN, tier=6)),
        ("洗五张 T6", "开一张", hear("开一张")),
        ("洗五张 T6，不要反射", "开下一张", hear("开 T6，不要反射")),
        ("洗五张 T6", "继续洗", hear("洗五张 T6")._replace(again=True)),
        ("洗五张 T6", "再来一张", hear("洗一张 T6")._replace(again=True)),
        ("洗五张 T6", "再洗一张", hear("洗一张 T6")._replace(again=True)),
        ("洗一张 T6 然后开", "再洗一张", hear("洗一张 T6")._replace(again=True)),
        ("从仓库拿五张", "再来一张", hear("从仓库拿一张")._replace(again=True)),
    ],
)
def test_words_about_the_last_time(home, last: str, words: str, meant) -> None:
    mapper = home().mapper
    mapper.last = last and hear(last)
    order = hear(words)
    assert (mapper.repeated(order) if order and order.again else order) == meant


# ---- Making maps ready


def test_a_map_is_made_ready_and_opened(home) -> None:
    player = home(Chart(6))
    game = player.game
    said = player.says("alch and go")
    assert said == "洗好了 1 张地图。用了 1 个点金石。开好了：Strand（T6）。"
    # Portal Scrolls and Vaal Orbs are fetched first: the inventory held none.
    assert game.done == [
        "STASH",
        "Currency",
        f"ctrl {PORTAL}",
        f"ctrl {VAAL}",
        f"use {ALCHEMY}",
        "cell 0",
        "MAP DEVICE",
        "ctrl cell 0",
        "activate",
    ]
    assert game.used == [("Strand", Chart(6, RARE, (LIFE,)))]
    assert game.purse[ALCHEMY] == 56
    assert game.bag == {1: Item(PORTAL, 37), 2: Item(VAAL, 20)}
    assert len(game.portals) == 6 and player.begun == 1


@pytest.mark.parametrize("carried", [None, Chart(9, RARE, (LIFE,))])
def test_nobody_goes_to_the_device_without_a_map(home, carried) -> None:
    # Neither with an empty inventory, nor with a map of another tier in it.
    player = home()
    game = player.game
    game.vault[6, 0] = [Chart(6, RARE, (LIFE,))]
    game.bag |= {20: Item(PORTAL, 9), 21: Item(VAAL, 7)}
    if carried:
        game.bag[0] = carried
    said = player.says("开一张 T6 的图")
    assert "开好了：Strand（T6）。" in said, said
    assert game.done.count("MAP DEVICE") == 1
    assert game.done.index("kind 6") < game.done.index("MAP DEVICE")


def test_without_such_a_map_the_device_is_left_alone(home) -> None:
    player = home()
    game = player.game
    game.vault.clear()
    game.bag |= {20: Item(PORTAL, 9), 21: Item(VAAL, 7)}
    said = player.says("开一张 T6 的图")
    assert "MAP DEVICE" not in game.done and "开好了" not in said and said


def test_enough_supplies_are_left_alone(home) -> None:
    player = home(Chart(6))
    game = player.game
    game.bag |= {20: Item(PORTAL, 9), 21: Item(VAAL, 7)}
    assert player.says("alch and go") == "洗好了 1 张地图。用了 1 个点金石。开好了：Strand（T6）。"
    assert game.done == [
        "STASH",
        "Currency",
        f"use {ALCHEMY}",
        "cell 0",
        "MAP DEVICE",
        "ctrl cell 0",
        "activate",
    ]
    assert game.purse[PORTAL] == 37 and game.purse[VAAL] == 23
    assert game.bag[20] == Item(PORTAL, 9) and game.bag[21] == Item(VAAL, 7)


def test_few_portal_scrolls_are_fetched(home) -> None:
    player = home(Chart(6))
    game = player.game
    game.bag |= {20: Item(PORTAL, 2), 21: Item(VAAL, 7)}
    assert "开好了：Strand（T6）。" in player.says("alch and go")
    assert f"ctrl {PORTAL}" in game.done and f"ctrl {VAAL}" not in game.done
    assert game.bag[20] == Item(PORTAL, 39) and game.purse[PORTAL] == 0
    assert len(game.portals) == 6


def test_few_vaal_orbs_are_fetched(home) -> None:
    player = home(Chart(6))
    game = player.game
    game.bag[20] = Item(PORTAL, 9)
    assert "开好了：Strand（T6）。" in player.says("alch and go")
    assert f"ctrl {VAAL}" in game.done and f"ctrl {PORTAL}" not in game.done
    assert Item(VAAL, 20) in game.bag.values() and game.purse[VAAL] == 3
    assert len(game.portals) == 6


def test_no_portal_scrolls_no_map(home) -> None:
    player = home(Chart(6))
    game = player.game
    game.bag[20] = Item(VAAL, 7)
    game.purse[PORTAL] = 0
    said = player.says("alch and go")
    assert "没有开图" in said
    assert not game.used and not game.portals
    assert "activate" not in game.done and f"use {ALCHEMY}" not in game.done
    assert any("补传送卷轴没做成" in line for line in player.log)


def test_no_vaal_orbs_still_opens(home) -> None:
    player = home(Chart(6))
    game = player.game
    game.bag[20] = Item(PORTAL, 9)
    game.purse[VAAL] = 0
    said = player.says("alch and go")
    assert "瓦尔宝珠" in said and "开好了：Strand（T6）。" in said
    assert len(game.portals) == 6


def test_what_the_player_cannot_play_is_taken_off_again(home) -> None:
    player = home(Chart(6))
    game = player.game
    game.brings = [(LIFE, NO_REGENERATION), (NO_REGENERATION,), (REFLECT, LIFE)]
    said = player.says("洗地图")
    assert said == (
        "洗好了 1 张地图。碰到“不能回复生命、魔力”，重洗了 2 次。用了 3 个点金石、2 个重铸石。"
    )
    assert game.bag == {0: Chart(6, RARE, (REFLECT, LIFE))}
    assert game.purse[ALCHEMY] == 54 and game.purse[SCOURING] == 7
    # Nothing was opened, and nothing else was touched.
    assert not game.used and set(game.done) == {
        "STASH",
        "Currency",
        f"use {ALCHEMY}",
        f"use {SCOURING}",
        "cell 0",
    }


def test_the_player_says_what_else_is_to_be_avoided(home) -> None:
    player = home(Chart(6))
    player.game.brings = [(REFLECT,), (NO_REGENERATION,), (CHAINS,), (LIFE,)]
    said = player.says("洗地图，不要反射，也不要时空锁链")
    assert "碰到“反射伤害、不能回复生命、魔力、时空锁链”，重洗了 3 次。" in said
    assert player.game.bag[0].mods == (LIFE,)


def test_any_property_is_fine_if_the_player_says_so(home) -> None:
    player = home(Chart(6))
    player.game.brings = [(NO_REGENERATION,)]
    assert player.says("洗地图，词缀随便") == "洗好了 1 张地图。用了 1 个点金石。"
    assert player.game.bag[0].mods == (NO_REGENERATION,)


def test_all_maps_in_the_inventory(home) -> None:
    fine, stuck = Chart(6, RARE, (LIFE,)), Chart(
        7, RARE, (NO_REGENERATION,), False, True
    )
    player = home(
        Chart(6),
        Chart(6),
        fine,
        Chart(6, RARE, (LIFE, NO_REGENERATION)),
        stuck,
        Chart(5, UNIQUE, (NO_REGENERATION,)),
        Chart(5, MAGIC, (LIFE,)),
        Chart(6, RARE, (CHAINS,), unread=True),
    )
    game = player.game
    others = {20: Item("Boots", lines=("ARMOUR: 12",)), 33: Item("Portal Scroll", 9)}
    game.bag |= others
    said = player.says("把背包里的地图都洗了")
    assert said == (
        "洗好了 5 张地图。有 1 张本来就能用，没有动。"
        "碰到“不能回复生命、魔力”，重洗了 1 次。用了 4 个点金石、2 个重铸石、1 个知识卷轴。"
        "有 1 张没洗：已经腐化，改不了。有 1 张没洗：是传奇地图。"
    )
    ready = Chart(6, RARE, (LIFE,))
    assert (
        game.bag
        == {
            0: ready,
            1: ready,
            2: fine,
            3: ready,
            4: stuck,
            5: Chart(5, UNIQUE, (NO_REGENERATION,)),
            6: Chart(5, RARE, (LIFE,)),
            7: Chart(6, RARE, (CHAINS,)),
        }
        | others
    )
    assert not game.hand and not game.orb


def test_a_map_that_never_comes_out_right_is_left_alone(home) -> None:
    player = home(Chart(6), Chart(6))
    game = player.game
    game.purse[SCOURING] = 20
    game.brings = [(NO_REGENERATION,)] * 8 + [(LIFE,)]
    said = player.says("洗地图")
    assert "洗好了 1 张地图。" in said and "用了 9 个点金石、7 个重铸石。" in said
    assert said.endswith("有 1 张没洗：洗了 8 次还是带着不要的词缀。")


def test_maps_come_out_of_the_stash(home) -> None:
    player = home(Chart(6), Chart(9))
    game = player.game
    game.vault = {
        (6, 0): [Chart(6)] * 2,
        (6, 1): [Chart(6)] * 5,
        (7, 0): [Chart(7)] * 9,
    }
    game.vault["unique", 0] = [Chart(6, UNIQUE)] * 3
    said = player.says("洗五张 T6")
    # One was there, two lie on the first page of that tier, and the others on the next one.
    assert said == "洗好了 5 张地图。用了 5 个点金石。"
    assert [len(maps) for maps in game.vault.values()] == [0, 3, 9, 3]
    assert sorted(game.bag.values()) == [Chart(6, RARE, (LIFE,))] * 5 + [Chart(9)]
    assert not game.used


def test_maps_that_were_taken_before_are_known() -> None:
    cells = [(at / 10, 0.0) for at in range(5)]
    cell = (0.1, 0.1)
    assert maps._fresh(cells, set(), cell) == cells
    assert maps._fresh(cells, {cells[0], cells[1]}, cell) == cells[2:]
    # The grid is found afresh in every picture, so a cell can stand a little differently.
    assert maps._fresh(cells, {(0.001, 0.002)}, cell) == cells[1:]


@pytest.mark.parametrize("marked", [True, False])
def test_batches_go_on_to_the_next_page(home, monkeypatch, marked: bool) -> None:
    """Putting a batch back fills the page again that it came from. The next one has to come from where nothing was
    taken, and after the last page it begins anew."""
    player = home()
    game = player.game
    game.vault = {(7, 0): [Chart(7)] * 4, (7, 1): [Chart(7)] * 4}
    if not marked:
        # Nobody can tell from the picture which page is shown.
        read = panels.read
        monkeypatch.setattr(
            panels, "read", lambda *those: read(*those)._replace(page=-1)
        )

    def rare() -> int:
        player.stower.trader.attach(GAME[0])
        asyncio.run(player.stower.answer("把 T7 地图放回仓库", GAME[0], player.begin))
        assert sum(map(len, game.vault.values())) == 8
        return sum(one.rarity == RARE for those in game.vault.values() for one in those)

    for _ in range(2):
        assert "洗好了 4 张地图" in player.says("从仓库拿四张 T7 洗了")
        done = rare()
    assert done == 8
    # Everything was taken once. It still gives some.
    assert "有 4 张本来就能用" in player.says("从仓库拿四张 T7 洗了")


def test_taking_maps_goes_on_to_the_next_page(home) -> None:
    # Putting a batch back refills the page it came from. Once every map on that page was taken from once,
    # the next batch comes from the next page, not from the first page again.
    player = home()
    game = player.game
    game.vault = {(7, 0): [Chart(7)] * 9, (7, 1): [Chart(7)] * 9}

    def stow() -> None:
        asyncio.run(player.stower.answer("把 T7 地图放回仓库", GAME[0], player.begin))

    assert player.says("洗九张 T7") == "洗好了 9 张地图。用了 9 个点金石。"
    stow()
    # The first page is all rare now and putting the batch back refilled it; the next batch is the white
    # maps of the second page, not the first page again.
    assert player.says("洗九张 T7") == "洗好了 9 张地图。用了 9 个点金石。"
    assert [one.rarity for one in game.vault[7, 0]] == [RARE] * 9
    assert not game.vault[7, 1]


def test_there_are_fewer_maps_than_asked_for(home) -> None:
    player = home()
    game = player.game
    game.vault = {(6, 0): [Chart(6)] * 2}
    said = player.says("从仓库拿五张 T6 洗了")
    assert said == "仓库里少了 3 张。洗好了 2 张地图。用了 2 个点金石。"
    game.bag = {}
    assert player.says("从仓库拿五张 T6 洗了") == "仓库里没看到 T6 地图了。"


def test_maps_are_only_taken_out(home) -> None:
    player = home()
    game = player.game
    game.vault = {(7, 0): [Chart(7)] * 9}
    assert player.says("从仓库拿三张 T7") == "拿出来了 3 张地图。"
    assert game.bag == dict.fromkeys(range(3), Chart(7))
    # There is only room for four more.
    boots = Item("Boots", lines=("ARMOUR: 12",))
    game.bag |= dict.fromkeys(range(7, 60), boots)
    said = player.says("从仓库拿五张 T7")
    assert said == "拿出来了 4 张地图。背包放不下，少拿了 1 张。"
    assert len(game.vault[7, 0]) == 2
    assert player.says("从仓库拿五张 T7") == maps.NOT_TAKEN


def test_several_are_made_ready_and_one_is_opened(home) -> None:
    player = home()
    game = player.game
    game.vault = {(6, 0): [Chart(6)] * 9}
    said = player.says("洗三张 T6 然后开一张")
    assert said == (
        "洗好了 3 张地图。用了 3 个点金石。开好了：Strand（T6）。一次只能开一张，打完了说“再开一张”。"
    )
    # Two maps are left, and the Portal Scrolls and Vaal Orbs that were fetched before opening.
    assert len(game.used) == 1 and len(game.bag) == 4
    # The next one is ready already, and the supplies are still enough.
    game.done.clear()
    assert player.says("再开一张") == "开好了：Strand（T6）。"
    assert game.done[-2:] == ["ctrl cell 3", "activate"]
    assert len(game.used) == 2 and len(game.bag) == 3


def test_the_same_once_more(home) -> None:
    player = home(Chart(6))
    player.game.vault = {(6, 0): [Chart(6)] * 9}
    assert player.says("洗一张 T6 然后开").endswith("开好了：Strand（T6）。")
    said = player.says("再来一张")
    assert said == "洗好了 1 张地图。用了 1 个点金石。开好了：Strand（T6）。"
    assert len(player.game.used) == 2


def test_the_tier_that_the_stash_shows(home) -> None:
    player = home()
    player.tier = 6
    game = player.game
    game.vault = {(6, 0): [Chart(6)], (7, 0): [Chart(7)] * 3}
    game.stash_open = game.bag_open = True
    game.page, game.chosen = "Map", 7
    said = player.says("拿两张地图")
    assert said == "拿出来了 2 张地图。你没说几级，拿的是 T7。"
    # Nobody has looked at that one.
    game.stash_open, game.bag = False, {}
    said = player.says("拿一张地图")
    assert said == "拿出来了 1 张地图。你没说几级，拿的是 T6。"


def test_more_maps_than_the_last_time(home) -> None:
    """What was made ready before does not count."""
    player = home(Chart(6))
    game = player.game
    game.vault = {(6, 0): [Chart(6)] * 9}
    assert player.says("洗两张 T6") == "洗好了 2 张地图。用了 2 个点金石。"
    said = player.says("再洗一张")
    assert said == "洗好了 1 张地图。有 1 张本来就能用，没有动。用了 1 个点金石。"
    assert len(game.bag) == 3 and len(game.vault[6, 0]) == 7
    said = player.says("继续洗")
    assert said.startswith("洗好了 1 张地图。")
    assert {chart.rarity for chart in game.bag.values()} == {RARE}
    assert len(game.bag) == 4 and game.purse[ALCHEMY] == 53


# ---- What can go wrong with it


def test_there_is_no_orb_left(home) -> None:
    player = home(Chart(6), Chart(6))
    player.game.purse[ALCHEMY] = 1
    said = player.says("洗地图然后开")
    assert said.startswith("洗好了 1 张地图。用了 1 个点金石。开好了")
    player.game.bag = {0: Chart(6), 20: Item(PORTAL, 9), 21: Item(VAAL, 7)}
    player.game.used = []
    said = player.says("洗地图然后开")
    assert said == maps.USED_UP.format(orb="点金石")
    assert player.game.bag[0] == Chart(6) and not player.game.used


def test_the_page_for_currency_shows_something_else(home) -> None:
    player = home(Chart(6))
    player.game.sheet = "LEAGUE"
    assert player.says("洗地图") == "洗好了 1 张地图。用了 1 个点金石。"
    assert player.game.done[:3] == ["STASH", "Currency", "sheet GENERAL"]


def test_the_orbs_lie_in_another_tab(home) -> None:
    player = home(Chart(6))
    game = player.game
    game.pages = {"通货碎片": [], "Map": [], "通货": []}
    game.currency = "通货"
    assert player.says("洗地图") == "洗好了 1 张地图。用了 1 个点金石。"
    assert game.done[:3] == ["STASH", "通货碎片", "通货"]


def test_orbs_in_the_inventory_come_first(home) -> None:
    player = home(Chart(6), Chart(6), Chart(6))
    game = player.game
    game.bag[9] = Item(ALCHEMY, 2)
    assert player.says("洗地图") == "洗好了 3 张地图。用了 3 个点金石。"
    # The last one came out of the stash.
    assert game.purse[ALCHEMY] == 56
    assert game.done.index("Currency") > game.done.index("cell 1")
    assert game.bag == dict.fromkeys(range(3), Chart(6, RARE, (LIFE,)))


def test_a_missed_click_picks_up_the_map(home) -> None:
    player = home(Chart(6))
    game = player.game
    game.numb = 1
    assert player.says("洗地图") == "洗好了 1 张地图。用了 1 个点金石。"
    # The map was picked up, put back, and only then the orb was used.
    assert game.done == ["STASH", "Currency"] + ["cell 0"] * 2 + [
        f"use {ALCHEMY}",
        "cell 0",
    ]
    assert game.bag == {0: Chart(6, RARE, (LIFE,))} and not game.hand


def test_an_orb_that_does_nothing_is_not_used_for_ever(home) -> None:
    player = home(Chart(6))
    player.game.changed = lambda chart: None
    said = player.says("洗地图")
    assert said == maps.NO_USE.format(orb="点金石")
    assert player.game.purse[ALCHEMY] == 57
    assert not player.game.orb and not player.game.hand


def test_a_missed_second_click_leaves_the_orb_on_the_pointer(home) -> None:
    player = home(Chart(6))
    game = player.game

    def miss() -> None:
        game.deaf, game.taken = 1, lambda: None

    game.taken = miss
    assert player.says("洗地图") == "洗好了 1 张地图。用了 1 个点金石。"
    # The next click with the right button takes it off again, and the map is picked up and put back.
    assert game.done[2:] == [f"use {ALCHEMY}", "cell 0", "cell 0"] + [
        f"use {ALCHEMY}",
        "cell 0",
    ]
    assert game.purse[ALCHEMY] == 56 and not game.hand and not game.orb


@pytest.mark.parametrize("after", [0.0, 0.6])
def test_a_stop_leaves_no_map_on_the_pointer(home, after) -> None:
    """The game has missed the click that takes the orb, so the next one has picked up the map."""
    player = home(Chart(6))
    game = player.game

    async def play() -> None:
        asked = asyncio.create_task(
            player.mapper.answer("洗地图", GAME[0], player.begin)
        )
        while game.numb:
            await asyncio.sleep(0.01)
        await asyncio.sleep(after)
        asked.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asked

    game.numb = 1
    asyncio.run(play())
    game.advance()
    assert game.done[2:] == ["cell 0", "cell 0"]
    assert game.bag == {0: Chart(6)} and not game.hand and not game.orb


def test_nobody_comes_between_the_two_clicks(home) -> None:
    """With an orb on the pointer, the next thing that the player clicks on would be changed."""
    player = home(Chart(6, RARE, (NO_REGENERATION,)))
    game = player.game

    async def play() -> None:
        asked = asyncio.create_task(
            player.mapper.answer("洗地图", GAME[0], player.begin)
        )
        game.taken = asked.cancel
        with pytest.raises(asyncio.CancelledError):
            await asked

    asyncio.run(play())
    game.advance()
    time.sleep(0.1)
    game.advance()
    assert game.done[-2:] == [f"use {SCOURING}", "cell 0"]
    assert not game.orb and game.bag == {0: Chart(6)}


@pytest.mark.parametrize("words", ["洗地图", "把这张洗了"])
def test_what_hangs_on_the_pointer_is_put_away_first(home, words: str) -> None:
    player = home(Chart(6))
    game = player.game
    game.hand, game.bag_open = Item("Boots", lines=("ARMOUR: 12",)), True
    point(game, 0)
    assert player.says(words) == "洗好了 1 张地图。用了 1 个点金石。"
    assert not game.hand and "dropped" not in game.done
    assert [item.name for item in game.bag.values()].count("Boots") == 1


def test_what_hangs_on_the_pointer_beside_the_atlas(home) -> None:
    """Without that, the map in the device could not be read."""
    player = home()
    game = player.game
    game.atlas_open = game.bag_open = True
    game.node, game.inside = "Strand", Chart(6)
    game.hand = Item("Boots", lines=("ARMOUR: 12",))
    assert player.says("激活") == "开好了：Strand（T6）。"
    assert not game.hand
    assert [item.name for item in game.bag.values()].count("Boots") == 1


# ---- Opening maps


def test_a_map_is_opened_as_it_is(home) -> None:
    player = home(Chart(6, RARE, (CHAINS, TWO_BOSSES)))
    said = player.says("开图")
    assert said == "开好了：Strand（T6）。注意，这张有：时空锁链、两个首领。"
    assert player.game.done == [
        "STASH",
        "Currency",
        f"ctrl {PORTAL}",
        f"ctrl {VAAL}",
        "MAP DEVICE",
        "ctrl cell 0",
        "activate",
    ]
    assert player.game.purse[ALCHEMY] == 57


@pytest.mark.parametrize(
    "chart, words, why",
    [
        (
            Chart(6, RARE, (NO_REGENERATION,)),
            "开图",
            "地图带着“不能回复生命、魔力”，没有开。",
        ),
        (Chart(6, RARE, (REFLECT,)), "开图，不要反射", "地图带着“反射伤害”，没有开。"),
        (Chart(5, UNIQUE), "开图", "手上只有传奇地图"),
    ],
)
def test_a_map_that_must_not_be_opened(
    home, chart: Chart, words: str, why: str
) -> None:
    player = home(chart)
    assert why in player.says(words)
    # The map stays, and the supplies that were fetched before it was looked at.
    assert not player.game.used
    assert player.game.bag == {0: chart, 1: Item(PORTAL, 37), 2: Item(VAAL, 20)}


@pytest.mark.parametrize(
    "chart, used",
    [
        (Chart(6), [ALCHEMY]),
        (Chart(6, RARE, (LIFE,), unread=True), [WISDOM]),
        (Chart(6, MAGIC, (LIFE,)), [SCOURING, ALCHEMY]),
        (Chart(6, MAGIC, (LIFE,), unread=True), [WISDOM, SCOURING, ALCHEMY]),
    ],
)
def test_a_map_is_made_rare_before_it_is_opened(home, chart: Chart, used) -> None:
    player = home(chart)
    said = player.says("开一张 T6 进去")
    assert "开好了：Strand（T6）。" in said and "用了" in said
    assert [one[4:] for one in player.game.done if one.startswith("use ")] == used
    assert [one.rarity for _, one in player.game.used] == [RARE]


def test_a_rare_map_is_opened_before_others_are_made_rare(home) -> None:
    good = Chart(6, RARE, (LIFE,))
    player = home(Chart(6), good)
    player.says("开一张 T6")
    assert player.game.used == [("Strand", good)] and player.game.purse[ALCHEMY] == 57


def test_without_orbs_another_map_is_taken(home) -> None:
    good = Chart(6, RARE, (LIFE,))
    player = home(Chart(6))
    player.game.purse[ALCHEMY] = 0
    player.game.vault = {(6, 0): [Chart(6), good]}
    player.says("开一张 T6")
    assert player.game.used == [("Strand", good)]


def test_no_map_is_opened_that_cannot_be_made_rare(home) -> None:
    player = home(Chart(6))
    player.game.purse[ALCHEMY] = 0
    assert "手上的地图不是黄图" in player.says("开一张 T6")
    assert not player.game.used


def test_another_map_is_opened_instead(home) -> None:
    good = Chart(6, RARE, (LIFE,))
    player = home(Chart(6, RARE, (NO_REGENERATION,)), Chart(5, UNIQUE), good)
    assert player.says("开一张图") == "开好了：Strand（T6）。"
    assert player.game.used == [("Strand", good)]


def test_a_map_from_the_stash_of_the_tier_that_was_run_last(home) -> None:
    player = home()
    game = player.game
    game.vault = {(6, 0): [Chart(6, RARE, (NO_REGENERATION,)), Chart(6)]}
    assert player.says("开图") == maps.WHICH
    player.tier = 6
    said = player.says("开图")
    # The first one that came out cannot be opened.
    assert said == f"你没说几级，拿的是 T6。{MADE}开好了：Strand（T6）。"
    assert game.used == [("Strand", Chart(6, RARE, (LIFE,)))]
    assert game.bag == {
        0: Item(PORTAL, 37),
        1: Item(VAAL, 20),
        2: Chart(6, RARE, (NO_REGENERATION,)),
    }


def test_a_place_that_the_player_names(home) -> None:
    player = home(Chart(7, RARE, (LIFE,)))
    assert (
        player.says("开一张 T7 的 Burial Chambers") == "开好了：Burial Chambers（T7）。"
    )
    assert "Burial Chambers" in player.game.done
    assert player.says("开 Strand") == maps.WHICH
    player.game.bag[0] = Chart(3, RARE, (LIFE,))
    said = player.says("开 Colosseum")
    assert said == maps.NO_PLACE.format(area="Colosseum")
    assert len(player.game.used) == 1


@pytest.mark.parametrize("marks", ["light", "dark"])
def test_a_place_is_found_with_the_search_box(home, marks: str) -> None:
    player = home(Chart(7, RARE, (LIFE,)), Chart(7, RARE, (LIFE,)))
    game, seen = player.game, []
    game.marks = marks
    about = maps._about

    def looked(image, at, area) -> bool:
        seen.append(at)
        return about(image, at, area)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(maps, "_about", looked)
        # The game's own Chinese name.
        said = player.says("开一张 T7 的旱地墓室")
    assert said == "开好了：Burial Chambers（T7）。"
    # The first one that was looked at was right, and nothing is left in the box.
    assert len(seen) == 1 and not (game.searched or game.focus)
    game.portals.clear()
    assert player.says("开 Atoll") == "开好了：Atoll（T7）。"


def test_the_game_marks_no_place(home) -> None:
    player = home(Chart(7, RARE, (LIFE,)))
    player.game.marks = ""
    assert player.says("开 Burial Chambers") == "开好了：Burial Chambers（T7）。"


@pytest.mark.parametrize("shut, tried", [("shut", ""), ("lit", "b")])
def test_nobody_can_type_into_the_search_box(home, shut: str, tried: str) -> None:
    player = home(Chart(7, RARE, (LIFE,)))
    player.game.shut = shut
    assert player.says("开 Burial Chambers") == "开好了：Burial Chambers（T7）。"
    # The letters would be keys of the game. The program itself has only opened the inventory.
    assert player.game.strays.replace("i", "") == tried


def test_the_search_box_is_emptied(home) -> None:
    player = home(Chart(7, RARE, (LIFE,)), Chart(7, RARE, (LIFE,)))
    game = player.game
    game.searched = "strand"
    said = player.says("开 Colosseum")
    assert said == maps.NO_PLACE.format(area="Colosseum")
    assert not (game.searched or game.focus)
    # The windows close with Space again.
    asyncio.run(player.mapper.close())
    assert not game.atlas_open


@pytest.mark.parametrize("stiff", [False, True])
def test_the_atlas_comes_without_the_inventory(home, stiff: bool) -> None:
    player = home(Chart(7, RARE, (LIFE,)))
    player.game.shy, player.game.stiff = True, stiff
    said = player.says("把 T7 的 Burial Chambers 放进地图装置")
    assert said == maps.PLACED
    assert player.game.node == "Burial Chambers" and player.game.inside


def test_the_inventory_hides_the_place(home) -> None:
    player = home(Chart(7, RARE, (LIFE,)))
    assert player.says("开 Shore") == "开好了：Shore（T7）。"


def test_the_best_of_several_tiers(home) -> None:
    player = home(Chart(5, RARE, (LIFE,)), Chart(7, RARE, (LIFE,)))
    game = player.game
    game.vault = {(14, 0): [Chart(14, RARE, (LIFE,))], (13, 0): [Chart(13, RARE, (LIFE,))]}
    assert player.says("开一张 T4 到 T8 的图") == "开好了：Strand（T7）。"
    assert player.says("从仓库拿两张 T13 到 T14") == "拿出来了 2 张地图。"
    assert sorted(one.tier for one in game.bag.values() if isinstance(one, Chart)) == [
        5,
        13,
        14,
    ]
    assert player.says("从仓库拿一张 T11 到 T12") == maps.NONE_LEFT.format(
        tier="T11 到 T12"
    )
    # What the player has is not the best there is.
    game.vault = {(16, 0): [Chart(16, RARE, (LIFE,))]}
    assert player.says("开一张最高级的图") == "开好了：Strand（T16）。"


def test_a_name_that_can_mean_two_places(home) -> None:
    player = home(Chart(7))
    said = player.says("开海滩图")
    assert "Beach" in said and "Shore" in said
    assert not (player.game.used or player.game.done)


@pytest.mark.parametrize(
    "text, meant",
    [
        ("开暮色沙丘", {"area": "Dunes"}),
        ("开沙丘图", {"area": "Dunes"}),
        ("开一张 T14 的墓地", {"count": 1, "tier": 14, "area": "Cemetery"}),
        ("开装备库", {"area": "Armoury"}),
        ("开广场图", {"area": "Plaza"}),
        ("开濱海山丘", {"area": "Atoll"}),
        (
            "开一张 T6 的 Maze of the Minotaur",
            {"count": 1, "tier": 6, "area": "Maze of the Minotaur"},
        ),
        ("开一张 T14 到 T16 的图", {"count": 1, "tier": 16, "least": 14}),
        ("开一张 16 到 14 级的图", {"count": 1, "tier": 16, "least": 14}),
        ("开一张 T14 或者 T16 的图", {"count": 1, "tier": 16, "least": 14}),
        ("开一张十四级以上的图", {"count": 1, "tier": 16, "least": 14}),
        ("开一张 T17", {"count": 1, "tier": 17}),
        ("开一张 T6 以下的图", {"count": 1, "tier": 6, "least": 1}),
        ("至少 T14 的图开一张", {"count": 1, "tier": 16, "least": 14}),
        (
            "开一张最高级的图",
            {"count": 1, "tier": 16, "least": 1, "takes": True},
        ),
        (
            "开一张背包里最高级的图",
            {"count": 1, "tier": 16, "least": 1},
        ),
        ("open a T14 or higher map", {"tier": 16, "least": 14}),
    ],
)
def test_names_and_tiers(text: str, meant: dict) -> None:
    assert hear(text) == Order(**{"aim": OPEN, **meant})


@pytest.mark.parametrize(
    "text",
    [
        "开核心",
        "开装备",
        "开神庙",
        "开宝库",
        "打开仓库",
        "价格最高的图是哪张",
        "洗图，最高级的词缀",
    ],
)
def test_what_is_no_name_of_a_place(text: str) -> None:
    assert hear(text) is None


def test_a_place_that_asks_for_a_higher_tier(home) -> None:
    player = home(Chart(6, RARE, (LIFE,)))
    player.game.last_node = "Dunes"
    said = player.says("开图")
    # Another one is taken that surely takes the map.
    [(name, chart)] = player.game.used
    assert said == f"开好了：{name}（T6）。" and PLACES[name][2] == WHITE


def test_the_map_that_is_in_the_device_already(home) -> None:
    player = home(Chart(6))
    game = player.game
    game.inside = Chart(5, RARE, (LIFE,))
    assert player.says("开图") == MADE + "开好了：Strand（T5）。"
    assert game.used == [("Strand", Chart(5, RARE, (LIFE,)))]
    # One that must not be opened is taken out first.
    game.inside = bad = Chart(6, RARE, (NO_REGENERATION,))
    assert player.says("开图") == "开好了：Strand（T6）。"
    assert game.used[-1] == ("Strand", Chart(6, RARE, (LIFE,))) and bad in game.bag.values()


def test_the_map_is_only_put_in(home) -> None:
    player = home(Chart(6))
    game = player.game
    assert player.says("把地图放进地图装置") == maps.PLACED
    assert game.inside == Chart(6) and not game.used
    assert player.says("激活") == "开好了：Strand（T6）。"
    assert game.used == [("Strand", Chart(6))] and player.begun == 2
    # Without the Atlas it can be about anything.
    assert player.says("激活") is None and player.begun == 2


def test_a_dangerous_map_is_not_activated(home) -> None:
    player = home()
    game = player.game
    game.atlas_open = game.bag_open = True
    game.node = "Strand"
    assert player.says("激活") == maps.EMPTY
    game.inside = Chart(6, RARE, (NO_REGENERATION,))
    assert player.says("激活") == maps.BAD_INSIDE.format(names="不能回复生命、魔力")
    # Nobody knows whether this one is.
    game.inside = Chart(6, RARE, (NO_REGENERATION,), unread=True)
    assert player.says("激活") == maps.UNREAD_INSIDE
    assert not game.used


def test_the_button_does_nothing(home) -> None:
    player = home(Chart(6, RARE, (LIFE,)))
    player.game.broken = True
    assert player.says("开图") == maps.NOT_ACTIVATED
    assert player.game.done.count("activate") == maps.TRIES


def test_the_names_of_the_portals_cannot_be_read(home) -> None:
    player = home(Chart(6, RARE, (LIFE,)))
    player.game.blurred = True
    assert player.says("开图") == f"开好了：Strand（T6）。{maps.UNSEEN}"


def test_through_the_portal(home) -> None:
    player = home(Chart(6, RARE, (LIFE,)))
    game = player.game
    x, y = game.things["MAP DEVICE"]
    game.portals = [("STRAND (COMPLETED)", (x, y + 60))]
    assert player.says("进图") is None
    assert player.says("开图然后进去") == "开好了：Strand（T6）。进图了。"
    assert game.area == "MapWorldsStrand"
    # Later through another one.
    game.area, game.place, game.done = "Hideout", (0.0, 0.0), []
    assert player.says("进图") == "进图了。" and game.done[-1].startswith("portal")
    game.area, game.portals = "Hideout", [("STRAND (COMPLETED)", (x, y + 60))]
    game.place = 0.0, 0.0
    assert player.says("进图") == "没看到 Strand 的传送门。"


def test_through_a_portal_that_was_there_before(home) -> None:
    """The program was started after the map was opened, or the player has opened another one."""
    player = home()
    game = player.game
    x, y = game.things["MAP DEVICE"]
    game.portals = [("DUNES (COMPLETED)", (x, y + 60)), ("STRAND", (x + 90, y + 60))]
    assert player.says("进入传送门") == "进图了。"
    assert game.area == "MapWorldsStrand"
    game.area, game.place = "Hideout", (0.0, 0.0)
    game.portals = [("DUNES", (x, y + 60))]
    assert player.says("进图") == "进图了。" and game.area == "MapWorldsDunes"


def test_the_atlas_is_opened(home) -> None:
    player = home()
    assert player.says("打开地图装置") == maps.SHOWN
    assert player.game.atlas_open and player.game.done == ["MAP DEVICE"]
    # It is open already.
    assert player.says("打开地图装置") == maps.SHOWN
    assert player.game.done == ["MAP DEVICE"]


def test_the_map_device_is_far_away(home) -> None:
    player = home(Chart(6, RARE, (LIFE,)))
    game = player.game
    game.place = -900.0, 0.0

    async def nothing(**_) -> str:
        return ""

    # Otherwise the character goes to the stash first, and that is close enough.
    player.mapper.supplies = player.mapper.stower.clean = nothing
    assert player.says("把地图放进地图装置") == maps.NO_DEVICE
    walked = []

    async def walk_to(goal: str) -> None:
        walked.append(goal)
        game.place = 0.0, 0.0

    player.mapper.trader.walk_to = walk_to
    assert player.says("把地图放进地图装置") == maps.PLACED
    assert walked == [landmarks.MAP_DEVICE]


# ---- The map that the player points at


def point(game: Chartroom, number: int) -> None:
    game.pointer = tuple(at * size for at, size in zip(cell(number), (WIDTH, HEIGHT)))


def test_this_map(home) -> None:
    player = home(Chart(6), Chart(6), Chart(7, UNIQUE))
    game = player.game
    game.bag_open = game.stash_open = True
    point(game, 1)
    assert player.says("把这张洗了") == "洗好了 1 张地图。用了 1 个点金石。"
    assert game.bag[0] == Chart(6) and game.bag[1].rarity == RARE
    point(game, 2)
    # Only then a map with a name of its own is opened.
    assert player.says("把这张图开了") == "开好了：Strand（T7）。"
    assert game.used == [("Strand", Chart(7, UNIQUE))]
    game.pointer = 900.0, 940.0
    assert player.says("洗这张地图") == maps.NOT_POINTED


def test_this_map_in_the_stash(home) -> None:
    player = home()
    game = player.game
    game.vault = {(7, 0): [Chart(7), Chart(7, RARE, (CHAINS,))]}
    game.bag_open = game.stash_open = True
    game.chosen, game.pointer = 7, tuple(STASH_CELLS.values())[1]
    said = player.says("把这张开了")
    assert said == "开好了：Strand（T7）。注意，这张有：时空锁链。"
    assert game.vault == {(7, 0): [Chart(7)]}


# ---- Whatever is not meant for it


def test_a_property_that_nobody_here_knows(home) -> None:
    player = home(Chart(6))
    said = player.says("洗地图，不要冰缓地面")
    assert "我还不认得“冰缓地面”" in said and "反射伤害" in said
    assert not player.begun and not player.game.events


def test_nothing_is_done_without_the_small_model(home, monkeypatch) -> None:
    player = home(Chart(6))
    monkeypatch.setattr(ocr, "ready", lambda: False)
    assert player.says("洗地图") is None and not player.game.events


def test_the_player_looks_at_something_else(home) -> None:
    player = home(Chart(6))
    game = player.game
    spend = game.spend

    def leave() -> None:
        spend()
        game.front = (7, "Browser")

    game.spend = leave
    said = player.says("洗一张地图然后开")
    # Nothing more happened after that.
    assert said and not game.used and game.done[-1] == "cell 0"


# ---- What is seen


def look(game: Chartroom) -> Image.Image:
    return Image.open(io.BytesIO(game.capture(0).jpeg)).convert("RGB")


def seen_there(game: Chartroom) -> None:
    """Checks what is found in pictures of the hideout, of the stash and of the Atlas."""
    game.portals = [
        ("STRAND (COMPLETED)", (-200.0, 90.0)),
        ("STRAND", (200.0, 200.0)),
        ("STRAND", (60.0, 200.0)),
    ]
    world = look(game)
    assert atlas.window(world) is None and not atlas.is_open(world)
    x, y = maps.device_in(world)
    assert (x * WIDTH, y * HEIGHT) == pytest.approx((1194, 600), abs=9)
    near, far = maps.portals_in(world, "Strand")
    assert near[0] * WIDTH == pytest.approx(924, abs=9) and far[0] > near[0]
    assert not maps.portals_in(world, "Strand", 3) and not maps.portals_in(
        world, "Dunes"
    )
    # One of the pages in there has the same name.
    game.stash_open = game.bag_open = True
    game.page = game.currency
    stash = look(game)
    assert not atlas.is_open(stash) and atlas.window(stash) is None
    assert maps._general(stash)[0] * WIDTH == pytest.approx(144, abs=9)
    game.stash_open, game.atlas_open = False, True
    bare = look(game)
    assert atlas.is_open(bare) and atlas.window(bare) is None
    game.node = "Burial Chambers"
    dark = atlas.window(look(game))
    assert dark.name.upper() == "BURIAL CHAMBERS" and not dark.lit
    for at, there in ((dark.slot, SLOT), (dark.button, BUTTON)):
        pixels = at[0] * WIDTH, at[1] * HEIGHT
        assert pixels == pytest.approx((there[0] * 972, 28 + there[1] * 972), abs=6)
    game.inside = Chart(7)
    assert atlas.window(look(game)).lit and atlas.window(look(game), dark).lit


def test_what_is_seen(home) -> None:
    seen_there(home().game)


def test_what_is_read_from_the_picture(
    reader: None, monkeypatch, tmp_path  # noqa: F811
) -> None:
    seen_there(at_home(Chartroom(), monkeypatch, tmp_path, reader=True))


def test_the_whole_way_read_from_the_picture(
    reader: None, monkeypatch, tmp_path  # noqa: F811
) -> None:
    game = at_home(Chartroom(), monkeypatch, tmp_path, reader=True)
    # The small model needs longer than the stand-in.
    for module, waits in (
        (trade, {"SOON": 6.0, "NAMES_SHOWN": 2.0}),
        (maps, {"LOADS": 3.0, "APPEARS": 4.0, "FOLLOWS": 4.0, "OPENS_IN": 10.0}),
    ):
        for name, seconds in waits.items():
            monkeypatch.setattr(module, name, seconds)
    game.bag, game.brings = {3: Chart(6)}, [(NO_REGENERATION, LIFE), (CHAINS,)]
    said = Player(game).says("洗一张地图然后开")
    assert said == (
        "洗好了 1 张地图。碰到“不能回复生命、魔力”，重洗了 1 次。用了 2 个点金石、1 个重铸石。"
        "开好了：Strand（T6）。注意，这张有：时空锁链。"
    )
    assert game.used == [("Strand", Chart(6, RARE, (CHAINS,)))]


# ---- The whole companion


def test_the_companion_makes_a_map_ready_and_opens_it(
    quick: None, monkeypatch, tmp_path  # noqa: F811
) -> None:
    game = at_home(Chartroom(), monkeypatch, tmp_path)
    game.vault = {(6, 0): [Chart(6)] * 3}

    async def play() -> None:
        evening = Evening(game)
        evening.journal.state.area_id = "HideoutCoastal"
        assert await evening.ask("开图") == f"{trade.START}{maps.WHICH}"
        # The last map that was run has this tier.
        evening.journal.last_tier = evening.companion.mapper.last_tier = lambda: 6
        said = await evening.ask("alch and go")
        assert said == (
            f"{trade.START}你没说几级，拿的是 T6。洗好了 1 张地图。用了 1 个点金石。开好了：Strand（T6）。"
        )
        assert len(game.used) == 1 and not evening.asked
        # What it cannot do is left to the model.
        assert await evening.ask("这张图能打吗") == "能打。"
        assert await evening.ask("激活") == "能打。" and len(evening.asked) == 2
        # Another question ends what is being done.
        game.done.clear()
        game.taken = lambda: evening.companion.press()
        await evening.ask("再来一张")
        assert not game.orb and len(game.used) == 1

    asyncio.run(play())


@pytest.mark.parametrize(
    ("wish", "said", "typed"),
    [
        ("打开地图装置", maps.SHOWN, ["/hideout"]),
        ("把地图放进地图装置", maps.PLACED, ["/hideout"]),
        (
            "alch and go",
            "洗好了 1 张地图。用了 1 个点金石。开好了：Strand（T6）。",
            ["/hideout"],
        ),
        ("洗三张 T6", "洗好了 3 张地图。用了 3 个点金石。", []),
    ],
)
def test_a_wish_in_a_town(
    quick: None, monkeypatch, tmp_path, wish: str, said: str, typed: list  # noqa: F811
) -> None:
    """The stash of the town will do, but for the map device the character goes home."""
    game = at_home(Chartroom(), monkeypatch, tmp_path)
    game.bag, game.vault = {7: Chart(6)}, {(6, 0): [Chart(6)] * 3}
    hideout, game.things = game.things, {
        "LILLY ROTH": (200.0, -350.0),
        "WAYPOINT": (900.0, -900.0),
        "STASH": (500.0, 300.0),
    }
    game.home = lambda: game.travel("HideoutCoastal", hideout)

    async def play() -> None:
        evening = Evening(game)
        evening.companion.reads = True
        game.journal, state = evening.journal, evening.journal.state
        state.area_id, state.area_name = "2_11_endgame_town", "Oriath"
        assert await evening.ask(wish) == f"{trade.START}{said}"
        assert game.sent == typed and state.area_id.startswith("Hideout") == bool(typed)
        assert not evening.asked and not game.held

    asyncio.run(play())


def test_what_comes_out_late_is_not_taken_twice(home, monkeypatch) -> None:
    """The first look after the click does not show the map yet."""
    player = home()
    player.game.vault = {(6, 0): [Chart(6), Chart(6), Chart(6)]}
    looks, new = [], maps._new

    def late(page, before):
        looks.append(page)
        return [] if len(looks) == 1 else new(page, before)

    monkeypatch.setattr(maps, "_new", late)
    assert player.says("从仓库拿一张 T6") == "拿出来了 1 张地图。"
    assert len(player.game.bag) == 1


def test_too_many_maps_are_not_called_too_few() -> None:
    mapper = Mapper.__new__(Mapper)
    mapper.assumed, mapper.missing, mapper.full = 0, -1, False
    mapper.done = mapper.fine = 0
    mapper.removed = mapper.spent = mapper.left = {}
    assert mapper.told() == maps.MORE.format(count=1)


def test_a_wrong_place_is_not_called_used_up(home, monkeypatch) -> None:
    """There are enough of them, but not where they are looked for."""
    player = home(Chart(6))
    player.game.bag[20] = Item(PORTAL, 9)
    monkeypatch.setitem(maps.SPOTS, VAAL, ((0.2922, 0.2556),))
    assert "开好了：Strand（T6）。" in player.says("alch and go")
    assert any(maps.NO_ORB.format(orb="瓦尔宝珠") in line for line in player.log)


BOOTS = Item("Iron Greaves", lines=("ARMOUR: 12",))
GEM = Item("Frostbolt", lines=("LEVEL: 1",))


@pytest.fixture
def junk(home, monkeypatch, tmp_path) -> Callable[[], Player]:
    monkeypatch.setattr(stow, "JUNK_FILE", tmp_path / "junk.json")

    def begin() -> Player:
        player = home()
        player.game.bag |= {
            3: BOOTS,
            4: GEM,
            20: Item(PORTAL, 9),
            21: Item(VAAL, 7),
        }
        return player

    return begin


def tidied(player: Player, words: str = "清理背包") -> str:
    stower = player.mapper.stower
    return asyncio.run(stower.answer(words, GAME[0], lambda: None))


def test_what_was_picked_up_by_mistake_goes_to_its_page(junk) -> None:
    player = junk()
    said = tidied(player)
    game = player.game
    assert "2 格杂物存进了「Dump」" in said, player.log
    assert [one.name for one in game.pages["Dump"]] == [BOOTS.name, GEM.name]
    assert {one.name for one in game.bag.values()} == {PORTAL, VAAL}
    # What comes next must not end up there: the page is open again that was open before.
    asyncio.run(player.mapper.trader.hands.look())
    assert game.page == "Map", game.done


def test_the_page_that_was_open_is_opened_again(junk) -> None:
    player = junk()
    game = player.game
    game.page, game.stash_open, game.bag_open = "Currency", True, True
    assert "2 格杂物存进了「Dump」" in tidied(player), player.log
    asyncio.run(player.mapper.trader.hands.look())
    assert game.page == "Currency", game.done


def test_a_map_that_cannot_be_read_stays_before_it_is_opened(junk, monkeypatch) -> None:
    async def nothing(self, *_) -> None:
        return None

    player = junk()
    monkeypatch.setattr(stow.Stower, "gear", nothing)
    monkeypatch.setattr(stow.Stower, "described", nothing)
    player.mapper.trader.attach(GAME[0])
    asyncio.run(player.mapper.stower.clean(maps=False))
    assert len(player.game.bag) == 4 and not player.game.pages["Dump"]


def test_the_player_says_which_page(junk) -> None:
    player = junk()
    game = player.game
    game.pages["14"] = []
    assert "「14」" in tidied(player, "杂物放进 14 页")
    assert "2 格杂物存进了「14」" in tidied(player), player.log
    assert len(game.pages["14"]) == 2 and not game.pages["Dump"]


def test_without_such_a_page_it_stays(junk) -> None:
    player = junk()
    tidied(player, "把误捡的东西都存到仓库的「没有的」那一页")
    said = tidied(player)
    assert "没看到叫「没有的」的仓库页" in said
    assert BOOTS in player.game.bag.values() and GEM in player.game.bag.values()


@pytest.mark.parametrize(
    "words, page",
    [
        ("杂物放进14页", "14"),
        ("把杂物存到仓库的「dump 2」这一页", "dump 2"),
        ("垃圾以后都放到 Z 页", "Z"),
        ("junk goes to the Dump tab", "Dump"),
        ("清理背包", None),
        ("把地图放回仓库", None),
    ],
)
def test_words_about_the_page_for_junk(words: str, page: str | None) -> None:
    wish = stow.hear(words)
    assert (wish.items[0] if wish.what == "junk" else None) == page
