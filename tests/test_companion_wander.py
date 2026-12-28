"""The way through areas that nobody has seen yet, by the small map alone."""

from __future__ import annotations

import asyncio
import math
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("cv2")

from companion import areas, play, wander  # noqa: E402
from companion.chart import EXIT, WAYPOINT  # noqa: E402
from companion.play import Stopped  # noqa: E402
from companion.wander import TOWNS, Walk, wished  # noqa: E402
from tests.hideout import Item, eyes, plugged_in  # noqa: E402
from tests.test_companion_play import request  # noqa: E402
from tests.wilds import CELL, HOME, UNIT, Land, Wilds  # noqa: E402

COAST = """
E....    ....
.....  ......
......... ...
  ....W......
  ......  ...
    ....  ..X
"""
FLATS = """
C...
....
 ...  ....
 .........
   ....  .P
"""
ROOM = """
.......
F..S...
.......
"""


def lands() -> dict[str, Land]:
    """Some areas of the campaign, in other shapes than in the game."""
    watch, coast = ("LIONEYE'S WATCH", "1_1_town"), ("THE COAST", "1_1_2")
    flats, passage = ("THE MUD FLATS", "1_1_3"), ("THE SUBMERGED PASSAGE", "1_1_4_1")
    return {
        HOME: Land("Coastal Hideout", ROOM),
        "1_1_town": Land("Lioneye's Watch", ROOM, F=coast),
        "1_1_2": Land("The Coast", COAST, E=watch, X=flats),
        "1_1_2a": Land("The Tidal Island", ROOM, F=coast),
        "1_1_3": Land("The Mud Flats", FLATS, C=coast, P=passage),
        "1_1_4_1": Land("The Submerged Passage", ROOM, F=flats),
    }


@pytest.fixture
def coast(monkeypatch: pytest.MonkeyPatch, tmp_path) -> Wilds:
    """The character has just come into The Coast."""
    game = plugged_in(Wilds(lands(), "1_1_2", "E"), monkeypatch, tmp_path)
    monkeypatch.setattr(wander, "clock", game.clock)
    eyes(game, monkeypatch)
    return game


def moved_to(game: Wilds, area: str, at: str = "S") -> None:
    """The character begins somewhere else."""
    game.enter(area, at)
    game.entered[:], game.loaded = [area], 0.0


def far(game: Wilds, name: str) -> float:
    return math.dist(game.place, game.spots()[name]) / UNIT


# ---- Exits


def test_the_exit_is_found(coast: Wilds) -> None:
    played = request(coast, "找出口", area=coast.area)
    assert played.said.endswith("找到出口了，就在旁边，通到 The Mud Flats。")
    # It stands beside the exit, and has not gone through any.
    assert far(coast, "THE MUD FLATS") < 1
    assert coast.entered == ["1_1_2"]
    assert not coast.leading and not coast.held and not played.asked
    # Nothing was clicked but the ground.
    assert not coast.done
    # The player can look at the chart.
    assert wander.PICTURE.stat().st_size


def test_the_character_goes_through_the_exit(coast: Wilds) -> None:
    played = request(coast, "去 The Mud Flats", area=coast.area)
    assert played.said.endswith("到 The Mud Flats 了。")
    assert coast.entered == ["1_1_2", "1_1_3"] and coast.done == ["THE MUD FLATS"]


def test_the_way_can_lead_through_several_areas(coast: Wilds) -> None:
    played = request(coast, "带我去 submerged passage", area=coast.area)
    assert played.said.endswith("到 The Submerged Passage 了。")
    assert coast.entered == ["1_1_2", "1_1_3", "1_1_4_1"]


def test_the_next_area_is_the_one_where_the_story_goes_on(coast: Wilds) -> None:
    moved_to(coast, "1_1_3", "C")
    played = request(coast, "过图", area=coast.area)
    assert played.said.endswith("到 The Submerged Passage 了。")


def test_plates_that_only_alt_shows_are_read(coast: Wilds) -> None:
    coast.names_with_alt |= {"LIONEYE'S WATCH", "THE MUD FLATS", "WAYPOINT"}
    played = request(coast, "找出口", area=coast.area)
    assert "通到 The Mud Flats" in played.said
    assert not coast.held


def test_the_character_comes_so_close_that_the_plate_is_in_the_window(coast) -> None:
    """What is below the character leaves the window much sooner than what is above it."""
    coast.lands["1_1_2"] = Land(
        "The Coast",
        "E...\n....\n....\n....\n....\n....\n.X..",
        E=("LIONEYE'S WATCH", "1_1_town"),
        X=("THE MUD FLATS", "1_1_3"),
    )
    moved_to(coast, "1_1_2", "E")
    played = request(coast, "去 The Mud Flats", area=coast.area)
    assert played.said.endswith("到 The Mud Flats 了。")


def test_an_exit_whose_plate_cannot_be_read_is_better_than_none(coast: Wilds) -> None:
    coast.unread = {"THE MUD FLATS"}
    played = request(coast, "找出口", area=coast.area)
    assert "找到一个出口，就在旁边，不过没读出它通到哪里。" in played.said
    assert far(coast, "THE MUD FLATS") < 1


@pytest.mark.parametrize("behind", ["1_1_3", "1_1_2a"])
def test_such_an_exit_is_tried(coast: Wilds, behind: str) -> None:
    """The way that the player wants to go has to lead through it, if there is no other."""
    coast.unread = {"THE MUD FLATS"}
    coast.land.leads["X"] = "THE MUD FLATS", behind
    played = request(coast, "去 The Mud Flats", area=coast.area)
    assert coast.area == behind
    if behind == "1_1_3":
        assert played.said.endswith("到 The Mud Flats 了。")
    else:
        assert "那个出口通到 The Tidal Island，不是 The Mud Flats。" in played.said


@pytest.mark.parametrize(
    "area, wish, answer",
    [
        ("1_2_3", "去下一张图", "往前有"),
        (
            "1_1_2a",
            "去下一张图",
            "The Tidal Island 是尽头，往前没有路了，只能回 The Coast。",
        ),
        ("1_1_2", "去 The Coast", "人就在 The Coast。"),
        ("1_1_2", "去 The Lower Prison", "要走过 5 个区域，太远了，坐传送点去吧。"),
        ("1_1_3", "找传送点", "The Mud Flats 里没有传送点。"),
        ("MapWorldsStrand", "找传送点", "异界地图里没有传送点"),
        (HOME, "找出口", "藏身处没有出口"),
    ],
)
def test_some_wishes_need_no_walk(coast: Wilds, area, wish, answer) -> None:
    room = coast.lands["1_1_2a"]
    coast.lands = {**coast.lands, "1_2_3": room, "MapWorldsStrand": room}
    moved_to(coast, area)
    place = coast.place
    played = request(coast, wish, area=area)
    assert answer in played.said and coast.place == place
    assert not coast.looks


def test_the_large_model_can_send_the_character_there(coast: Wilds) -> None:
    played = request(
        coast,
        "我不想待在这个鬼地方了",
        "# 先找出口\ngoto 出口",
        "done 出口找到了。",
        area=coast.area,
    )
    # It knows which areas are beside this one.
    assert "走得到的区域：Lioneye's Watch、The Tidal Island、The Mud Flats。" in (
        played.text(0)
    )
    assert "剧情往前是 The Mud Flats。" in played.text(0)
    assert "通到 The Mud Flats" in played.text(1)
    assert played.said.endswith("出口找到了。")


@pytest.mark.parametrize("wish", ["找出口", "回城"])
def test_the_way_out_of_a_map_is_a_portal(coast: Wilds, wish: str, capsys) -> None:
    coast.lands["MapWorldsStrand"] = Land("Strand", COAST.replace("X", "."), E=("", ""))
    moved_to(coast, "MapWorldsStrand", "W")
    x, y = coast.land.spots.pop("W")
    # What looks like a waypoint in a map is none, and so nobody has to go there.
    coast.portal, coast.ghosts = (x - 5 * CELL, y), [(x + 1.5 * CELL, y)]
    played = request(coast, wish, area=coast.area)
    if wish == "回城":
        assert played.said.endswith("回到藏身处了。") and coast.area == HOME
        assert "那里什么也没有" not in capsys.readouterr().out
        return
    assert played.said.endswith("找到了，就在旁边，是回城的传送门。")
    assert math.dist(coast.place, coast.portal) < UNIT


def test_the_chart_is_good_for_the_next_wish_too(coast: Wilds) -> None:
    first = request(coast, "找出口", area=coast.area)
    before, looks = len(first.companion.charted[1].trail), coast.looks

    def remember(companion) -> None:
        companion.charted = first.companion.charted

    played = request(coast, "去 The Mud Flats", area=coast.area, before=remember)
    assert played.said.endswith("到 The Mud Flats 了。")
    # The exit is in view, so there is nothing to look for.
    assert before > 20 and coast.looks - looks < 10


# ---- What can be in the way


def test_a_door_is_opened(coast: Wilds) -> None:
    coast.lands["1_1_2"] = Land(
        "The Coast",
        """
E....   ....
.....   ....
.....D......
.....   ....
.....   ...X
""",
        E=("LIONEYE'S WATCH", "1_1_town"),
        X=("THE MUD FLATS", "1_1_3"),
    )
    moved_to(coast, "1_1_2", "E")
    played = request(coast, "找出口", area=coast.area)
    assert "通到 The Mud Flats" in played.said
    assert coast.done == ["DOOR"]


def test_the_character_goes_around_what_the_map_does_not_show(coast: Wilds) -> None:
    coast.lands["1_1_2"] = Land(
        "The Coast",
        """
E....x....
.....x....
.....x....
.xxxxx....
..........
.........X
""",
        E=("LIONEYE'S WATCH", "1_1_town"),
        X=("THE MUD FLATS", "1_1_3"),
    )
    moved_to(coast, "1_1_2", "E")
    played = request(coast, "找出口", area=coast.area)
    assert "通到 The Mud Flats" in played.said


def test_a_window_that_opens_on_the_way_is_closed(coast: Wilds) -> None:
    coast.then[20] = lambda: setattr(coast, "bag_open", True)
    played = request(coast, "找出口", area=coast.area)
    assert "通到 The Mud Flats" in played.said and not coast.bag_open


@pytest.mark.parametrize("look", [0, 20])
def test_the_large_map_gives_way_to_the_small_one(coast: Wilds, look: int) -> None:
    coast.large_map = not look
    coast.then[look] = lambda: setattr(coast, "large_map", True)
    played = request(coast, "找出口", area=coast.area)
    assert "通到 The Mud Flats" in played.said and not coast.large_map


def test_without_a_small_map_nobody_walks(coast: Wilds) -> None:
    coast.has_map, place = False, coast.place
    played = request(coast, "找出口", area=coast.area)
    assert played.said.endswith(wander.NO_MAP)
    # The large map is as it was.
    assert not coast.large_map and coast.place == place


# ---- When to stop


def hurt(game: Wilds) -> None:
    game.life = "900/4,691"


def killed(game: Wilds) -> None:
    game.talk = ("You have died", "Resurrect in Town", "Resurrect at Checkpoint")


def pulled(game: Wilds) -> None:
    game.pointer = 300.0, 300.0


def taken_away(game: Wilds) -> None:
    game.front = 7, "chrome"


def carried_off(game: Wilds) -> None:
    game.enter("1_1_3", "C")


@pytest.mark.parametrize(
    "happens, answer",
    [
        (hurt, "血量掉得厉害，我先停手"),
        (killed, "角色死了"),
        (pulled, "你动了鼠标，我先停手。"),
        (taken_away, "游戏"),
        (carried_off, "换了区域，现在在 The Mud Flats，我先停下来。"),
    ],
)
def test_the_character_stops(coast: Wilds, happens, answer: str) -> None:
    coast.then[20] = lambda: happens(coast)
    played = request(coast, "找出口", area=coast.area)
    assert answer in played.said
    assert not coast.leading and not coast.held
    ups = [event["kind"] for event in coast.events if "LeftMouse" in event["kind"]]
    assert ups[-1] == "LeftMouseUp"


def test_a_tap_on_the_key_lets_go_of_everything(coast: Wilds) -> None:
    def tap(companion) -> None:
        loop, task = asyncio.get_running_loop(), asyncio.current_task()
        coast.then[20] = lambda: loop.call_soon_threadsafe(task.cancel)

    coast.names_with_alt |= {"LIONEYE'S WATCH", "THE MUD FLATS"}
    with pytest.raises(asyncio.CancelledError):
        request(coast, "找出口", area=coast.area, before=tap)
    assert coast.looks > 15 and not coast.leading and not coast.held


def test_one_number_that_was_misread_stops_nobody() -> None:
    guide = SimpleNamespace(p=None, area="", remembered=lambda: None)
    walk = Walk(guide, ())
    walk.check("Life 4,000/4,000 Shield 1,000/1,000")
    walk.check("Life 400/4,000 Shield 1,000/1,000")
    walk.check("Life 3,900/4,000 Shield 1,000/1,000")
    walk.check("Life 400/4,000 Shield 1,000/1,000")
    walk.check("nothing to be read")
    with pytest.raises(Stopped, match="血量"):
        walk.check("Life 400/4,000 Shield 1,000/1,000")


def test_a_character_that_was_hurt_before_can_walk() -> None:
    guide = SimpleNamespace(p=None, area="", remembered=lambda: None)
    walk = Walk(guide, ())
    for _ in range(3):
        walk.check("Life 900/4,000")


# ---- Waypoints and towns


def test_the_waypoint_is_found_and_opened(coast: Wilds) -> None:
    played = request(coast, "找传送点", area=coast.area)
    assert played.said.endswith("到传送点了，世界地图已经打开。")
    assert coast.world_open and coast.done == ["WAYPOINT"]


def test_a_waypoint_is_opened_whose_name_cannot_be_read(coast: Wilds) -> None:
    coast.unread = {"WAYPOINT"}
    played = request(coast, "找传送点", area=coast.area)
    assert played.said.endswith("到传送点了，世界地图已经打开。")
    assert coast.world_open and coast.done == ["WAYPOINT"]


@pytest.mark.parametrize("wish", ["找传送点", "回城"])
def test_what_only_looks_like_a_waypoint_does_not_end_the_way(coast, wish) -> None:
    coast.names_with_alt = {"WAYPOINT"}
    moved_to(coast, "1_1_2", "E" if wish == "找传送点" else "X")
    # A little way in from where the character begins.
    x, y = coast.place
    side = 1 if wish == "找传送点" else -1
    coast.ghosts = [(x + side * 0.8 * UNIT, y)]
    played = request(coast, wish, area=coast.area)
    ends = {"找传送点": "世界地图已经打开。", "回城": "回到藏身处了。"}
    assert played.said.endswith(ends[wish]) and coast.done[0] == "WAYPOINT"


def test_signs_of_nothing_do_not_keep_the_character_busy(coast: Wilds) -> None:
    del coast.land.spots["W"]
    x, y = coast.place
    coast.ghosts = [(x + step * UNIT, y + 0.2 * UNIT) for step in (0.8, 1.3, 1.8, 2.3)]
    played = request(coast, "找传送点", area=coast.area)
    assert played.said.endswith("你点一下它。") and not coast.done


def test_a_portal_leads_back_whose_name_cannot_be_read(coast: Wilds) -> None:
    moved_to(coast, "1_1_2a", "F")
    coast.portal = coast.land.spots["S"]
    coast.unread = {"COASTAL HIDEOUT", "THE COAST"}
    played = request(coast, "回城", area=coast.area)
    assert played.said.endswith("回到藏身处了。") and coast.area == HOME


def test_a_scroll_leads_back(coast: Wilds) -> None:
    moved_to(coast, "1_1_2", "X")
    coast.bag = {7: Item("Portal Scroll", 3)}
    played = request(coast, "回城", area=coast.area)
    assert played.said.endswith("回到藏身处了。") and coast.area == HOME
    assert coast.bag[7].count == 2 and not coast.looks


def test_a_scroll_leads_back_on_a_slow_computer(coast: Wilds, monkeypatch) -> None:
    """The first look after the key comes before the inventory opens, and it takes longer to read that than the
    companion waits for something to happen."""

    def read(image) -> list:
        time.sleep(0.3)
        return image.words

    monkeypatch.setattr(play.scene, "words_of", read)
    monkeypatch.setattr(play, "PATIENCE", 0.2)
    at_once = coast.press
    coast.press = lambda key: coast.soon(lambda: at_once(key))
    moved_to(coast, "1_1_2", "X")
    coast.bag, coast.delay = {7: Item("Portal Scroll", 3)}, 0.2
    played = request(coast, "回城", area=coast.area)
    assert played.said.endswith("回到藏身处了。") and coast.bag[7].count == 2


@pytest.mark.parametrize("scrolls", [0, 3])
def test_without_a_portal_the_character_walks_back(coast: Wilds, scrolls: int) -> None:
    """It has no scroll, or the game does not let it open a portal here."""
    if scrolls:
        coast.bag = {7: Item("Portal Scroll", scrolls)}
        coast.no_portals = {"1_1_2"}
    moved_to(coast, "1_1_2", "X")
    played = request(coast, "回城", area=coast.area)
    assert "走着回去" in played.said
    # The waypoint is on the way to the exit to the town.
    assert played.said.endswith("回到藏身处了。") and coast.area == HOME
    assert "WAYPOINT" in coast.done


def test_from_an_area_without_a_waypoint_the_way_leads_to_one(coast: Wilds) -> None:
    moved_to(coast, "1_1_3", "C")
    played = request(coast, "回城", area=coast.area)
    assert played.said.endswith("回到藏身处了。")
    assert coast.entered == ["1_1_3", "1_1_2", HOME]


@pytest.mark.parametrize("area", [HOME, "1_1_town"])
def test_nobody_goes_back_who_is_there(coast: Wilds, area: str) -> None:
    moved_to(coast, area)
    played = request(coast, "回城", area=area)
    assert "不用回城" in played.said and not coast.events


# ---- What the player says


@pytest.mark.parametrize(
    "words, kind, to, through",
    [
        ("回城", TOWNS, "", False),
        ("开个门回城", TOWNS, "", False),
        ("先回最近的城镇吧", TOWNS, "", False),
        ("帮我回城。", TOWNS, "", False),
        ("找路回城", TOWNS, "", False),
        ("找回城的路", TOWNS, "", False),
        ("走路回城", TOWNS, "", False),
        ("take me back to town", TOWNS, "", False),
        ("找出口", EXIT, "", False),
        ("帮我找一下这张图的出口", EXIT, "", False),
        ("找到地图出口", EXIT, "", False),
        ("在野外寻找地图出口", EXIT, "", False),
        ("自动寻路到出口", EXIT, "", False),
        ("自动寻路", EXIT, "", False),
        ("find the exit", EXIT, "", False),
        ("过图", EXIT, "", True),
        ("去下一张图", EXIT, "", True),
        ("下一张图", EXIT, "", True),
        ("继续往前走", EXIT, "", True),
        ("go to the next area", EXIT, "", True),
        ("next area", EXIT, "", True),
        ("找传送点", WAYPOINT, "", False),
        ("去把传送点点亮", WAYPOINT, "", False),
        ("点亮传送点", WAYPOINT, "", False),
        ("find the waypoint", WAYPOINT, "", False),
        ("去 The Mud Flats", EXIT, "1_1_3", True),
        ("带我去 mud flats", EXIT, "1_1_3", True),
        ("找去 The Mud Flats 的出口", EXIT, "1_1_3", False),
        ("take me to the ledge", EXIT, "1_1_5", True),
        ("find the way to the ledge", EXIT, "1_1_5", False),
    ],
)
def test_wishes_are_understood(words: str, kind: str, to: str, through: bool) -> None:
    wish = wished(words, "1_1_2")
    assert wish == (kind, areas.known().get(to), through)


@pytest.mark.parametrize(
    "words, area",
    [
        ("回城把东西存了", "1_1_2"),
        ("找到出口再告诉我", "1_1_2"),
        ("回去", "1_1_2"),
        ("开个传送门", "1_1_2"),
        ("打开仓库", "1_1_2"),
        ("回藏身处", "1_1_2"),
        ("这个出口通到哪里？", "1_1_2"),
        ("传送点是干嘛用的", "1_1_2"),
        ("去 Kirac 那里", "1_1_2"),
        # In a hideout the next map is one that has to be opened first.
        ("去下一张图", HOME),
        ("去 The Coast", HOME),
        # Nobody knows where the character is.
        ("回城", ""),
    ],
)
def test_other_wishes_are_left_to_others(words: str, area: str) -> None:
    assert wished(words, area) is None
