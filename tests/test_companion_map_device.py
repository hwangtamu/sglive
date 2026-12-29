"""Opening a map: the companion plays against a drawn hideout whose stash, map device and Atlas answer clicks."""

from __future__ import annotations

import io
import re
import sys
import time
from collections.abc import Sequence
from pathlib import Path

import pytest
from companion import app, atlas, control, guide, landmarks, looks, ocr, panels
from companion.atlas import OTHER, RED, WHITE, YELLOW, Node
from companion.landmarks import Landmark, Match, Point
from companion.pictures import WHOLE_SIDE
from companion.progress import Progress, area, goal, tiers
from PIL import Image, ImageDraw
from test_companion_atlas import draw_node
from test_companion_landmarks import ground, jpeg
from test_companion_stash import (
    BAG_CELLS,
    BAG_FRAME,
    STASH_CELLS,
    TIERS,
    MapTab,
    as_pixels,
    draw_item,
    looked_at,
    play,
    the_check,
)

pytest.importorskip("cv2")

SPACE = 49
WINDOW = (1728, 1000)
WORLD = ground(1, (2400, 1500))
PAPER = ground(2, (1130, 1000)).convert("L").point(lambda level: 40 + level // 2)
# In the world, and on the Atlas with the colours of their tiers. The device never looks the same twice: its rings turn.
DEVICE = (1300, 800)
RINGS = ground(3, (400, 400))
NODES = {
    "Atoll": (250, 220, RED),
    "Beach": (420, 380, WHITE),
    "Canyon": (560, 250, RED),
    "Dunes": (560, 440, RED),
    "Estuary": (640, 560, YELLOW),
    "Fields": (760, 340, YELLOW),
    "Glacier": (300, 560, OTHER),
    "Haven": (900, 260, RED),
    "Iceberg": (900, 620, WHITE),
    "Jungle": (400, 700, RED),
}
# The small window that opens beside a node, with the measures of the game: where the map goes, which is so wide, the
# threads, and the button.
SLOT, SLOT_WIDTH, BUTTON = (-80, 50), 23, (-80, 129)
THREADS = [(-135, 98), (-80, 98), (-25, 98)]
# The crosses of the two windows beside each other.
CROSSES = [(567, 86), (1696, 85)]


class Hideout(MapTab):
    """The stash, the hideout behind it with a map device, and the Atlas that opens when the device is clicked."""

    def __init__(self) -> None:
        super().__init__()
        # "stash", "world" or "atlas".
        self.shows = "stash"
        # The ground of the hideout, and where the player stands, as the left top corner of what the camera shows.
        self.ground = WORLD
        self.camera = (500, 300)
        # Whether the hideout is seen between the stash and the inventory.
        self.between = False
        self.node: str | None = None
        self.in_device: int | None = None
        self.portals = 0
        # Whether Space closes the windows. The player can have given it to a skill.
        self.space = True
        # How far the rings of the map device have turned.
        self.turned = 0
        # How long the character walks to the map device, and when it gets there.
        self.walk = 0.0
        self.arrives = float("inf")
        # What was used up, and what was done in which order.
        self.used: list[int] = []
        self.done: list[str] = []

    def CGEventPost(self, tap: str, event: dict) -> None:
        if event.get("code") == SPACE and event["kind"] == "KeyDown" and self.space:
            self.shows, self.node = "world", None
            self.done.append("closed")
        super().CGEventPost(tap, event)

    @property
    def device(self) -> tuple[float, float]:
        return DEVICE[0] - self.camera[0], DEVICE[1] - self.camera[1]

    def beside_node(self, offset: tuple[int, int]) -> tuple[float, float]:
        x, y, _ = NODES[self.node or "Dunes"]
        return x + offset[0], y + offset[1]

    def click(self, ctrl: bool) -> None:
        cell = self.under_pointer(BAG_CELLS, 21)
        n = list(BAG_CELLS).index(cell) if cell else len(self.bag)
        if self.shows == "stash":
            if self.under_pointer(dict(enumerate(CROSSES)), 12) is not None:
                self.shows = "world"
                self.done.append("closed")
            super().click(ctrl)
            if self.between:
                self.click_world()
        elif self.shows == "world":
            self.click_world()
        elif self.on_pointer is not None:
            # A click puts it down, in the inventory or in the small window.
            if cell:
                self.bag.append(self.on_pointer)
                self.done.append("put back")
            elif self.node and self.under_pointer({0: self.beside_node(SLOT)}, 12) == 0:
                self.in_device = self.on_pointer
                self.done.append("placed")
            self.on_pointer = None
        elif n < len(self.bag):
            if not ctrl:
                self.on_pointer = self.bag.pop(n)
                self.done.append("picked up")
            elif self.node and isinstance(self.bag[n], int):
                self.in_device = self.bag.pop(n)
                self.done.append("placed")
        elif self.node and self.under_pointer({0: self.beside_node(BUTTON)}, 8) == 0:
            if self.in_device is not None:
                self.used.append(self.in_device)
                self.in_device, self.portals = None, 6
                self.shows = "world"
                self.done.append("activated")
        elif node := self.under_pointer(
            {name: (x, y) for name, (x, y, _) in NODES.items()}, 14
        ):
            self.node = node
            self.done.append(node)

    def click_world(self) -> None:
        if self.under_pointer({"device": self.device}, 60):
            self.arrives = time.perf_counter() + self.walk
            self.done.append("device")

    def world(self) -> Image.Image:
        left, top = self.camera
        image = self.ground.crop((left, top, left + WINDOW[0], top + WINDOW[1]))
        x, y = self.device
        self.turned += 50
        rings = RINGS.rotate(self.turned).crop((60, 60, 340, 340))
        disc = Image.new("L", rings.size)
        ImageDraw.Draw(disc).ellipse((0, 0, 279, 279), 255)
        image.paste(rings, (round(x) - 140, round(y) - 140), disc)
        draw = ImageDraw.Draw(image)
        for portal in range(self.portals):
            at = x - 150 + 60 * portal
            draw.ellipse((at - 20, y - 160, at + 20, y - 90), fill=(90, 140, 255))
        return image

    def picture(self) -> bytes:
        if time.perf_counter() > self.arrives:
            self.shows, self.arrives = "atlas", float("inf")
        if self.shows == "stash":
            beside = super().picture()
            if not self.between:
                return beside
            image, box = Image.open(io.BytesIO(beside)), (610, 0, 1120, WINDOW[1])
            image.paste(self.world().crop(box), box)
            return jpeg(image)
        image = self.world()
        draw = ImageDraw.Draw(image)
        if self.shows == "atlas":
            image.paste(PAPER, (0, 0))
            for x, y, colour in NODES.values():
                draw_node(image, (x, y), colour)
            if self.node:
                x, y = self.beside_node((-80, 65))
                draw.rectangle((x - 90, y - 75, x + 60, y + 75), (25, 22, 20), "tan")
                draw.text((x - 80, y - 70), self.node, "white", font_size=18)
                for thread in THREADS:
                    x, y = self.beside_node(thread)
                    draw.ellipse((x - 18, y - 18, x + 18, y + 18), (35, 30, 25), "tan")
                    draw.ellipse((x - 13, y - 13, x + 13, y + 13), (120, 20, 20))
                    draw.line((x - 8, y + 6, x + 8, y - 8), "lightblue", 3)
                x, y = self.beside_node(SLOT)
                draw.ellipse((x - 30, y - 30, x + 30, y + 30), (60, 50, 35), "tan")
                draw.rectangle((x - 12, y - 12, x + 12, y + 12), (15, 15, 50))
                if self.in_device is not None:
                    # As much of its square as in the inventory.
                    draw_item(image, x, y, self.in_device, round(SLOT_WIDTH * 42 / 48))
                x, y = self.beside_node(BUTTON)
                draw.rectangle((x - 21, y - 8, x + 21, y + 8), (90, 40, 20), "tan")
                draw.text((x, y), "ACTIVATE", "wheat", anchor="mm", font_size=8)
            self.draw_bag(image)
        x, y = self.pointer
        draw.polygon(((x, y), (x, y + 30), (x + 20, y + 22)), fill="white")
        return jpeg(image)

    def draw_bag(self, image: Image.Image) -> None:
        """The inventory on the right half, as it is beside the stash."""
        beside = Image.open(io.BytesIO(super().picture()))
        box = BAG_FRAME[0] - 8, 0, WINDOW[0], WINDOW[1]
        image.paste(beside.crop(box), box[:2])


@pytest.fixture
def hideout(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Hideout:
    hideout = Hideout()
    monkeypatch.setitem(sys.modules, "Quartz", hideout)
    monkeypatch.setattr(landmarks, "FOLDER", tmp_path / "landmarks")
    monkeypatch.setattr(looks, "FOLDER", tmp_path / "looks")
    monkeypatch.setattr("companion.icons.FOLDER", tmp_path / "icons")
    monkeypatch.setattr(control, "SETTLE_SECONDS", 0.0)
    # With the small model that reads, the program does all of this by itself.
    monkeypatch.setattr(ocr, "ready", lambda: False)
    return hideout


def teach(hideout: Hideout, *names: str) -> None:
    """The player points at the things once, standing somewhere else than later."""
    before = hideout.camera, hideout.shows, hideout.node, hideout.pointer
    for name in names:
        hideout.camera, hideout.shows, hideout.node = (700, 200), "atlas", None
        if name == "地图装置":
            hideout.shows, hideout.pointer = "world", hideout.device
        else:
            hideout.pointer = NODES["Jungle"][:2]
        played = play(hideout, "DeepSeek", ["done"], f"记住这个是{name}")
        assert played.speaker.said == [f"记住了，这是{name}。"] and played.asked == []
    hideout.camera, hideout.shows, hideout.node, hideout.pointer = before


def is_at(numbers: str, place: tuple[float, float]) -> bool:
    """Whether two numbers for DeepSeek are this place of the window."""
    given = [int(number) * WINDOW[0] / WHOLE_SIDE for number in numbers.split()]
    return all(abs(a - b) < 4 for a, b in zip(given, place, strict=True))


def step_in(text: str) -> str:
    """What the program says comes next, at the very end of the text for the model. Empty if it says nothing."""
    found = re.search(r"程序看下来，(.*)。和截图对不上就按截图来。$", text)
    return found[1] if found else ""


def copying(text: str) -> str:
    """A model that sees nothing. It does what the program says comes next."""
    actions = re.findall(
        r"(?:ctrl\+)?click \d+ \d+|move \d+ \d+|key \w+", step_in(text)
    )
    return "\n".join(actions) or "done 好了。"


@pytest.mark.parametrize("model", ["DeepSeek-V4.1-Flash", "Qwen/Qwen3.8-27B"])
def test_a_map_is_opened_from_the_stash_to_the_portals(
    hideout: Hideout, model: str
) -> None:
    """A model that sees nothing gets six portals by copying what the program finds and measures."""
    teach(hideout, "地图装置")
    hideout.choose(14)
    hideout.bag = ["junk", "ore"]
    hideout.walk = 0.4
    played = play(hideout, model, copying, "开一张 T16")
    # All nodes can be run with such a map, and this one is in the middle.
    way = ["closed", "device", "Dunes", "placed", "activated"]
    assert hideout.tier == 16 and hideout.done == way
    assert hideout.used == [16] and hideout.portals == 6
    assert hideout.bag == ["junk", "ore"]
    assert played.speaker.said == ["好了。"]
    texts = [played.text(turn) for turn in range(len(played.asked))]
    assert "到现在要用的地图在背包里，还没放进装置。" in texts[2]
    assert "到现在地图已经放进装置。" in texts[-1]
    # The character was on its way when the first picture after the click was taken.
    assert not any("没看到窗口打开" in text for text in texts)


def test_a_map_is_only_put_in_when_that_is_all_that_was_asked(hideout: Hideout) -> None:
    teach(hideout, "地图装置")
    hideout.choose(9)
    # This is how the companion gets to know what a map looks like.
    play(hideout, "DeepSeek", ["done"], "你好")
    hideout.bag, hideout.shows = ["junk", 9], "world"
    played = play(hideout, "DeepSeek", copying, "把地图放进地图装置")
    # The yellow nodes have tiers up to 10, so a white one is taken.
    assert hideout.done == ["device", "Beach", "placed"]
    assert hideout.in_device == 9 and hideout.used == [] and hideout.portals == 0
    texts = [played.text(turn) for turn in range(len(played.asked))]
    # What would use the map up is not even shown.
    assert not any("激活按钮，click" in text for text in texts)
    assert "到现在地图已经放进装置。" in texts[-1]
    assert step_in(texts[-1]) == ("地图已经在装置里，玩家只要放进去，不要激活，写 done")


def test_the_node_that_the_player_has_taught_comes_first(hideout: Hideout) -> None:
    teach(hideout, "地图装置", "开图节点")
    hideout.choose(16)
    play(hideout, "DeepSeek", ["done"], "你好")
    hideout.bag, hideout.shows = [16], "world"
    play(hideout, "DeepSeek", copying, "把地图放进地图装置")
    assert hideout.done == ["device", "Jungle", "placed"]
    # It is one of the tiers 11 to 16.
    hideout.choose(9)
    hideout.shows, hideout.node = "stash", None
    play(hideout, "DeepSeek", ["done"], "你好")
    hideout.bag, hideout.shows, hideout.done = [9], "world", []
    play(hideout, "DeepSeek", copying, "把地图放进地图装置")
    assert hideout.done == ["device", "Beach", "placed"]


def test_a_map_that_is_already_there_is_used(hideout: Hideout) -> None:
    def next_step(question: str) -> str:
        return step_in(play(hideout, "DeepSeek", ["done"], question).text(0))

    hideout.choose(14)
    play(hideout, "DeepSeek", ["done"], "你好")
    hideout.bag = ["junk", 14]
    assert "key space 关掉窗口" in next_step("开图")
    # It is of no use when another tier or one from the stash is asked for.
    step = next_step("开一张 T16")
    assert step.endswith("（换到 T16），等新截图再取")
    assert is_at(re.search(r"click (\d+ \d+)", step)[1], TIERS[16])
    step = next_step("拿一张 T14 开图")
    assert step.endswith("（取一张 T14）")
    assert is_at(re.search(r"ctrl\+click (\d+ \d+)", step)[1], STASH_CELLS[0, 0])


def test_this_map_in_the_inventory_is_opened(hideout: Hideout) -> None:
    teach(hideout, "地图装置")
    for tier in (14, 16):
        hideout.choose(tier)
        play(hideout, "DeepSeek", ["done"], "你好")
    hideout.bag = [16, 14]
    hideout.pointer = list(BAG_CELLS.values())[1]
    played = play(hideout, "DeepSeek", copying, "拿这张开图")
    # None is taken out of the stash. The red nodes can be above this one, and Beach is the nearest of the others.
    way = ["closed", "device", "Beach", "placed", "activated"]
    assert hideout.done == way and hideout.used == [14] and hideout.bag == [16]
    # With the stash open, that would put it away.
    assert "拿它就写" not in played.text(0)
    # With all windows closed the model has to find out what is meant, and the thing in this cell is not.
    hideout.shows, hideout.pointer = "world", list(BAG_CELLS.values())[0]
    hideout.bag, hideout.portals = ["junk", 14], 0
    device = f"click {as_pixels(hideout.device)}"

    def replies(text: str) -> str:
        return copying(text) if step_in(text) else device

    play(hideout, "DeepSeek", replies, "开这张图")
    assert hideout.used == [14, 14]


def test_the_map_that_was_just_taken_is_used_first(hideout: Hideout) -> None:
    teach(hideout, "地图装置")
    hideout.choose(16)
    hideout.bag = [16, "junk"]
    played = play(hideout, "DeepSeek", copying, "拿一张 T16 开图")
    assert hideout.used == [16]
    steps = [step_in(played.text(turn)) for turn in range(len(played.asked))]
    put = next(step for step in steps if "放进小窗" in step)
    offered = re.search(r"ctrl\+click (\d+ \d+)", put)[1]
    assert is_at(offered, list(BAG_CELLS.values())[2])


def test_the_maps_in_the_inventory_are_told_apart(hideout: Hideout) -> None:
    hideout.bag = ["junk", 13, "ore", 16, 14, 5]
    for tier in (13, 14, 16):
        hideout.choose(tier)
        play(hideout, "DeepSeek", ["done"], "你好")
    hideout.shows = "atlas"
    found = looked_at(hideout)
    # They are still known after a start.
    maps = looks.Looks().maps(hideout.picture(), found)
    kinds = [(found.bag.index(at), kind) for at, kind in maps]
    assert (1, "T13") in kinds and (3, "T16") in kinds and (4, "T14") in kinds
    # This tier was never seen, so it is a map at most, and the others are none.
    assert not {(5, "T13"), (5, "T14"), (5, "T16")} & set(kinds)
    assert {n for n, _ in kinds} <= {1, 3, 4, 5}

    def put(question: str) -> str:
        node = f"click {as_pixels(NODES['Dunes'][:2])}"
        return step_in(play(hideout, "DeepSeek", [node, "done"], question).text(1))

    step = put("放一张 T14 进去")
    assert step.endswith("（把背包里的T14地图放进小窗）")
    offered = re.search(r"ctrl\+click (\d+ \d+)", step)[1]
    assert is_at(offered, list(BAG_CELLS.values())[4])
    # There is no such map, but one that was never seen.
    step = put("放一张 T5 进去")
    cells = re.search(r"可能是地图的格子有 ([\d ；]*)，", step)[1].split("；")
    assert len(cells) == 1 and is_at(cells[0], list(BAG_CELLS.values())[5])


def test_a_map_is_fetched_if_there_is_none(hideout: Hideout) -> None:
    hideout.choose(16)
    play(hideout, "DeepSeek", ["done"], "你好")
    hideout.bag, hideout.shows = ["junk", 16], "atlas"
    played = play(hideout, "DeepSeek", ["key space", "done"], "放一张 T14 进去")
    assert step_in(played.text(0)) == (
        "背包里没有能用的地图，下一步是 key space 关掉窗口，再去仓库取一张"
    )
    assert step_in(played.text(1)) == "要用的地图还没拿，下一步是 打开仓库的地图页"


def test_windows_are_closed_by_their_crosses_if_space_does_not(
    hideout: Hideout,
) -> None:
    hideout.choose(16)
    play(hideout, "DeepSeek", ["done"], "你好")
    hideout.bag, hideout.space = [16], False
    played = play(hideout, "DeepSeek", copying, "开图")
    assert step_in(played.text(0)).startswith("下一步是 key space 关掉窗口")
    crosses = re.findall(r"click (\d+ \d+)", step_in(played.text(1)))
    assert all(map(is_at, crosses, CROSSES)) and len(crosses) == 2
    assert hideout.done == ["closed"] and hideout.shows == "world"
    # The map device was not taught, and the companion asks for that.
    assert "记住这个是地图装置" in step_in(played.text(2))


def test_a_map_on_the_pointer_is_put_back_first(hideout: Hideout) -> None:
    hideout.choose(16)
    play(hideout, "DeepSeek", ["done"], "你好")
    hideout.bag, hideout.shows, hideout.node = ["junk", 16], "atlas", "Dunes"
    cell = as_pixels(list(BAG_CELLS.values())[1])
    replies = iter([f"click {cell}"])
    played = play(
        hideout,
        "DeepSeek",
        lambda text: next(replies, None) or copying(text),
        "把地图放进地图装置",
    )
    assert "到现在地图拿在鼠标上，还没放进装置。" in played.text(1)
    assert step_in(played.text(1)).startswith("地图粘在鼠标上了，下一步是 click")
    assert hideout.done == ["picked up", "put back", "Dunes", "placed"]


def share(at: Sequence[float]) -> tuple[float, float]:
    return at[0] / WINDOW[0], at[1] / WINDOW[1]


@pytest.mark.parametrize("node", ["Canyon", "Glacier", "Jungle"])
def test_the_button_is_found_below_the_map(hideout: Hideout, node: str) -> None:
    hideout.shows, hideout.node, hideout.bag = "atlas", node, ["junk", 16]
    picture, found = hideout.picture(), looked_at(hideout)
    item = looks.item(picture, found.bag[1], found)

    def button(near: tuple[float, float] | None) -> tuple[float, float] | None:
        picture = hideout.picture()
        return atlas.button(picture, item, near, found.edge)

    hideout.bag, places = ["junk"], [share(NODES[node][:2]), None]
    # Neither the empty window nor a node looks like a map.
    assert [button(near) for near in places] == [None, None]
    hideout.in_device = 16
    x, y = share(hideout.beside_node(BUTTON))
    # The window can also be on the other side of a node.
    for near in (*places, (x - 0.06, y - 0.13)):
        at = button(near)
        assert abs(at[0] - x) * WINDOW[0] < 6 and abs(at[1] - y) * WINDOW[1] < 5
    # There is no map around this place.
    assert button((0.9 * found.edge, 0.9)) is None


def test_the_button_is_not_found_without_opencv(
    hideout: Hideout, monkeypatch: pytest.MonkeyPatch
) -> None:
    hideout.shows, hideout.node, hideout.in_device = "atlas", "Dunes", 16
    monkeypatch.setitem(sys.modules, "cv2", None)
    assert atlas.button(hideout.picture(), Image.new("RGB", (48, 48))) is None


def test_the_button_is_only_looked_for_in_the_atlas(
    hideout: Hideout, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Maps lie in the cells of other windows too."""
    hideout.choose(16)
    play(hideout, "DeepSeek", ["done"], "你好")
    hideout.bag, hideout.shows = [16, 16], "atlas"
    find_button, looked = atlas.button, []

    def button(*args) -> tuple[float, float] | None:
        looked.append(hideout.shows)
        return find_button(*args)

    monkeypatch.setattr(atlas, "button", button)
    node = f"click {as_pixels(NODES['Dunes'][:2])}"
    cell = f"ctrl+click {as_pixels(list(BAG_CELLS.values())[0])}"
    play(hideout, "DeepSeek", [node, cell, "key space", "done"], "放进装置")
    assert hideout.done == ["Dunes", "placed", "closed"] and looked == ["atlas"]


def test_a_map_that_an_earlier_request_put_in_is_used_up(hideout: Hideout) -> None:
    teach(hideout, "地图装置")
    hideout.choose(16)
    play(hideout, "DeepSeek", ["done"], "你好")
    hideout.bag, hideout.shows = ["junk", 16, 16], "world"
    played = play(hideout, "DeepSeek", copying, "把地图放进地图装置", "好，开图吧")
    assert hideout.done == ["device", "Dunes", "placed", "activated"]
    assert hideout.used == [16] and hideout.bag == ["junk", 16]
    first, last = (step_in(played.text(turn)) for turn in (-2, -1))
    assert first.startswith("下一步是 click") and first.endswith("（激活按钮）")
    # The map device is left alone now, though there is another map.
    assert last == "放地图的窗口已经关上，看到传送门就办到了，写 done"


def test_the_map_device_is_remembered_once_it_opened_the_atlas(
    hideout: Hideout,
) -> None:
    hideout.shows, hideout.bag, hideout.walk = "world", [16], 0.3
    at = as_pixels(hideout.device)
    played = play(hideout, "DeepSeek", [f"move {at}", f"click {at}", "done"], "开图")
    # The character was on its way for a while.
    assert "没看到窗口打开" not in played.text(-1)
    assert step_in(played.text(-1)).startswith("星图开着")
    assert [thing.name for thing in landmarks.load()] == [landmarks.MAP_DEVICE]
    # Next time the program finds it, wherever the player stands.
    hideout.shows, hideout.camera = "world", (700, 200)
    step = step_in(play(hideout, "DeepSeek", ["done"], "开图").text(0))
    assert is_at(re.search(r"click (\d+ \d+)", step)[1], hideout.device)


def test_only_what_opened_its_window_is_remembered(
    hideout: Hideout, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app, "WALK_SECONDS", 0.0)
    hideout.shows = "world"
    play(hideout, "DeepSeek", ["click 300 300", "done"], "开图")
    # Two clicks leave open which of them it was.
    at = as_pixels(hideout.device)
    play(hideout, "DeepSeek", [f"click 300 300\nclick {at}", "done"], "开图")
    assert hideout.shows == "atlas" and landmarks.load() == []
    # The player may have shown something else. That is kept, and what the click has opened is one more look of it.
    hideout.shows, hideout.camera, hideout.pointer = "world", (0, 0), (300, 300)
    play(hideout, "DeepSeek", ["done"], "记住这个是地图装置")
    crop = landmarks.load()[0].crop
    shown = crop.read_bytes()
    hideout.camera = (600, 500)
    at = as_pixels(hideout.device)
    play(hideout, "DeepSeek", [f"click {at}", "done"], "开图")
    assert hideout.shows == "atlas" and crop.read_bytes() == shown
    assert [thing.name for thing in landmarks.load()] == [landmarks.MAP_DEVICE] * 2
    hideout.shows = "world"
    step = step_in(play(hideout, "DeepSeek", ["done"], "开图").text(0))
    assert is_at(re.search(r"click (\d+ \d+)", step)[1], hideout.device)


@pytest.mark.parametrize("shows", ["world", "stash"])
def test_a_map_is_opened_in_a_new_league(
    hideout: Hideout, monkeypatch: pytest.MonkeyPatch, shows: str
) -> None:
    """With a few nodes the Atlas is known by the click on the map device, and the model has to find a node."""
    teach(hideout, "地图装置")
    hideout.choose(16)
    play(hideout, "DeepSeek", ["done"], "你好")
    hideout.bag, hideout.shows = [16, 16], shows
    # Between the windows the map device stands right beside the inventory, which stays open.
    hideout.between, hideout.camera = True, (270, 300)
    for name in NODES.keys() - {"Beach", "Dunes", "Haven"}:
        monkeypatch.delitem(NODES, name)

    def replies(text: str) -> str:
        if "下一步是 点一个等级不高于这张地图的节点" in text:
            return f"click {as_pixels(NODES['Dunes'][:2])}"
        return copying(text)

    played = play(hideout, "DeepSeek", replies, "开图")
    assert hideout.done == ["device", "Dunes", "placed", "activated"]
    # Such a picture alone could be of any window with maps in it.
    hideout.shows, hideout.node, hideout.in_device = "atlas", "Dunes", None
    questions = "放进装置", "接下来呢"
    node = f"click {as_pixels(NODES['Dunes'][:2])}"
    cell = f"ctrl+click {as_pixels(list(BAG_CELLS.values())[0])}"
    played = play(hideout, "DeepSeek", [node, cell, "done"], *questions)
    assert hideout.in_device == 16 and "激活按钮" not in played.text(-1)


def test_old_thoughts_are_left_out_where_the_way_is_known(hideout: Hideout) -> None:
    for question, kept in (("开图", False), ("看看这些", True)):
        replies = ["# 先点节点\nmove 100 300", "done"]
        played = play(hideout, "DeepSeek", replies, question)
        assert ("先点节点" in played.text(1)) == kept


def test_the_same_step_is_not_tried_for_ever(hideout: Hideout) -> None:
    # Above the maps in the stash, and beside the map device.
    hideout.shows, aside = "world", f"move {as_pixels((135, 405))}"
    played = play(hideout, "DeepSeek", [aside], "开图")
    assert len(played.asked) == app.MOST_MISSES
    assert "".join(played.speaker.said).startswith("没找到地图装置。把鼠标停在它上面")
    # Whoever says that must also be understood.
    asked = re.search("“(.*)”", "".join(played.speaker.said))[1]
    assert landmarks.parse_remember(asked) == landmarks.MAP_DEVICE
    # The map is not taken out of the stash.
    hideout.shows = "stash"
    hideout.choose(16)
    played = play(hideout, "DeepSeek", [aside], "开一张 T16")
    assert len(played.asked) == app.MOST_MISSES
    assert "".join(played.speaker.said) == "同一步试了几次都没成，我先停下来。"
    # Without a map to open, moving the pointer is as good as anything.
    played = play(hideout, "DeepSeek", [aside], "看看这些地图")
    assert len(played.asked) == 8


def test_waiting_for_what_is_done_is_no_failure(hideout: Hideout) -> None:
    teach(hideout, "地图装置")
    hideout.choose(16)
    play(hideout, "DeepSeek", ["done"], "你好")
    hideout.bag, hideout.shows = [16], "world"

    def replies(text: str) -> str:
        return "wait 0" if "写 done" in step_in(text) else copying(text)

    questions = "把地图放进地图装置", "激活"
    played = play(hideout, "DeepSeek", replies, *questions)
    assert hideout.done == ["device", "Dunes", "placed", "activated"]
    assert played.speaker.said == ["地图放进去了，还没激活。", "传送门开了。"]


def test_two_steps_that_undo_each_other_come_to_an_end(hideout: Hideout) -> None:
    teach(hideout, "地图装置")
    hideout.bag, hideout.shows = ["junk"], "world"
    device = f"click {as_pixels(hideout.device)}"
    played = play(hideout, "DeepSeek", [device, "key space"] * 6, "开图")
    assert hideout.done == ["device", "closed"] * app.MOST_MISSES
    assert "".join(played.speaker.said) == "同一步试了几次都没成，我先停下来。"


def test_the_check_shows_the_nodes(
    hideout: Hideout, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys
) -> None:
    check = the_check(monkeypatch, tmp_path)
    teach(hideout, "地图装置")
    play(hideout, "DeepSeek", ["done"], "你好")
    # It has two looks, but it is one thing.
    hideout.shows = "world"
    place = hideout.device[0] / WINDOW[0], hideout.device[1] / WINDOW[1]
    landmarks.remember(landmarks.MAP_DEVICE, hideout.picture(), place, again=True)
    hideout.shows = "atlas"
    check.check_panels(hideout.capture(0))
    shown = capsys.readouterr().out
    assert "教过它的有 地图装置，这张截图里有的都该认出来" in shown
    assert "，星图上 10 个节点（白 2、黄 2、红 5）。请看看" in shown
    assert "再自检一次" not in shown.partition("→ 想让它自己点地图装置")[0]
    marked = Image.open(tmp_path / "panels.jpg").convert("RGB")
    for x, y, _ in NODES.values():
        x, y = (round(side * panels.MARKED_SIDE / 1728) for side in (x - 12, y))
        line = [marked.getpixel((at, y)) for at in range(x - 3, x + 4)]
        # Paper and gold are never greener than they are red.
        assert max(green - max(red, blue) for red, green, blue in line) > 40


def test_nothing_is_done_blindly_after_a_click_that_opens_a_window(
    hideout: Hideout,
) -> None:
    teach(hideout, "地图装置")
    hideout.shows = "world"
    device = f"click {as_pixels(hideout.device)}"
    replies = [f"{device}\nwait 1.5\nclick 600 600", f"{device}\nwait 1.5", "done"]
    played = play(hideout, "DeepSeek", replies, "开图")
    assert hideout.shows == "atlas" and hideout.done == ["device"]
    assert "；画面会变，后面的动作没有执行" in played.text(1)
    # The place of the map device is on the paper of the Atlas now.
    assert "后面的动作没有执行" not in played.text(2).partition("第 2 轮")[2]
    # What lies under the windows is not seen before they are closed.
    hideout.shows, hideout.done = "stash", []
    blind = f"key space\nwait 0\n{device}"
    played = play(hideout, "DeepSeek", [blind, blind, "done"], "看看装置")
    assert "；画面会变，后面的动作没有执行" in played.text(1)
    # In the world the key can be a skill.
    assert hideout.done == ["closed", "closed", "device"]


def test_a_window_that_does_not_open_is_reported(
    hideout: Hideout, monkeypatch: pytest.MonkeyPatch
) -> None:
    teach(hideout, "地图装置")
    hideout.shows, hideout.walk = "world", 60
    monkeypatch.setattr(app, "WALK_SECONDS", 0.0)
    device = f"click {as_pixels(hideout.device)}"
    played = play(hideout, "DeepSeek", [device, "done"], "开图")
    assert "；等了 0 秒，没看到窗口打开" in played.text(1)
    assert hideout.shows == "world"


def test_the_windows_before_are_not_what_a_click_opens(hideout: Hideout) -> None:
    """The map device can stand beside the stash. The windows stay open while the character walks to it."""
    hideout.choose(16)
    hideout.between, hideout.bag, hideout.walk = True, [16], 0.5
    hideout.pointer = hideout.device
    play(hideout, "DeepSeek", ["done"], "记住这个是地图装置")
    # What the windows hide is no part of its place.
    free = Image.open(landmarks.load()[0].crop).getchannel("A")
    assert [free.getpixel((x, 300)) for x in (5, 432, 859)] == [0, 255, 0]
    hideout.camera = (560, 260)
    played = play(hideout, "DeepSeek", copying, "用背包里的地图开图")
    assert hideout.done == ["device", "Dunes", "placed", "activated"]
    assert "没看到窗口打开" not in played.text(1)


def test_a_map_device_that_is_not_recognized_for_a_moment_is_no_open_atlas(
    hideout: Hideout, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app, "WALK_SECONDS", 0.0)
    teach(hideout, "地图装置")
    # In another hideout only the device itself is known, and only until it turns.
    hideout.shows, hideout.ground, hideout.walk = "world", ground(9, WORLD.size), 60
    hideout.turned = 0
    device = f"click {as_pixels(hideout.device)}"
    played = play(hideout, "DeepSeek", [device, "done"], "开图")
    assert "（地图装置）" in step_in(played.text(0))
    assert step_in(played.text(1)).startswith("没认出地图装置，也没认出星图")


def test_a_look_is_not_learned_while_the_grid_may_show_the_maps_before(
    hideout: Hideout,
) -> None:
    hideout.choose(14)
    click = f"click {as_pixels(TIERS[16])}"
    play(hideout, "DeepSeek", [click, "done"], "换到 T16")
    assert hideout.tier == 16
    known = {path.stem for path in looks.FOLDER.glob("*.png")}
    assert known == {"T14"}
    play(hideout, "DeepSeek", ["wait 0", "done"], "看看")
    assert {path.stem for path in looks.FOLDER.glob("*.png")} == {"T14", "T16"}


def test_without_opencv_the_model_is_left_to_the_guide(
    hideout: Hideout, monkeypatch: pytest.MonkeyPatch
) -> None:
    hideout.bag, hideout.shows = ["junk", 16], "atlas"
    monkeypatch.setitem(sys.modules, "cv2", None)
    text = play(hideout, "DeepSeek", ["done"], "把地图放进装置").text(0)
    assert "程序看下来" not in text and "背包 60 格里有 2 格放着东西" in text


@pytest.mark.parametrize(
    ("question", "wish"),
    [
        ("开图", "open"),
        ("开一张 T16 的图", "open"),
        ("开张 T16", "open"),
        ("帮我开个 T14", "open"),
        ("帮我打开地图传送门", "open"),
        ("你能不能帮我开张地图", "open"),
        ("打开一张 T14 地图", "open"),
        ("塞张 T16 进去，再点激活", "open"),
        ("把这张地图放进去，打开传送门", "open"),
        ("拿一张 T16 开图", "open"),
        ("把地图放进装置然后激活", "open"),
        ("把地图放进地图装置", "place"),
        ("把这张图放到装置里", "place"),
        ("把地图放进装置，先别激活", "place"),
        ("把地图装进装置里，别急着帮我开图", "place"),
        ("放张图进去就行，激活我自己来", "place"),
        ("放进去，不要开图", "place"),
        ("放一张 T14 进去", "place"),
        ("从仓库拿一张 T16 塞进装置里", "place"),
        ("把背包里的地图放进去", "place"),
        ("打开仓库的地图页", ""),
        ("打开仓库拿一张 T16", ""),
        ("开仓库拿张地图", ""),
        ("打开地图", ""),
        ("点一下开图节点", ""),
        ("这张图刷完了，开个传送门", ""),
        # These can be about a map that is in the device already.
        ("激活", "activate"),
        ("激活这个祭坛", "activate"),
        ("先别激活", ""),
        ("打开星图", ""),
        ("打开地图装置", ""),
        ("离开这张图", ""),
        ("拿三张开过的图", ""),
        ("开个传送门回城", ""),
        ("把背包里的东西放进仓库", ""),
        ("把这些地图放进仓库", ""),
        ("把 T16 放到背包", ""),
        ("把地图放回去", ""),
        # This can also be meant for the stash.
        ("把这个放进去", ""),
        ("地图装置在哪", ""),
        ("拿三张 T14 的地图", ""),
        ("这张图难不难", ""),
    ],
)
def test_what_is_to_become_of_a_map(question: str, wish: str) -> None:
    assert goal(question) == wish


@pytest.mark.parametrize(
    ("question", "wished"),
    [
        ("开一张 T16", {"T16"}),
        ("开一张t 9", {"T9"}),
        ("开张 T十六", {"T16"}),
        ("开一张十四级的图", {"T14"}),
        ("拿三张 5 阶地图", {"T5"}),
        ("两张 T14，一张 T16", {"T14", "T16"}),
        ("开张 T17", {"T17"}),
        ("开张图", set()),
        ("拿个等级高的", set()),
        # This is the level of a character or an area.
        ("我 95 级了，开张图", set()),
    ],
)
def test_the_tiers_that_are_asked_for(question: str, wished: set[str]) -> None:
    assert tiers(question) == wished


@pytest.mark.parametrize(
    ("question", "name"),
    [
        ("开一张 Dunes", "Dunes"),
        ("用 T16 开 Jungle Valley。", "Jungle Valley"),
        ("去Pharaoh's Tomb开图", "Pharaoh's Tomb"),
        ("开一张 T16 map", ""),
        ("点 Map Device，然后 activate", ""),
        ("开张图，OK？", ""),
    ],
)
def test_the_area_that_is_asked_for(question: str, name: str) -> None:
    assert area(question) == name


def test_a_named_area_is_left_to_the_model() -> None:
    progress = Progress("开一张 Dunes")
    progress.see(seen(2, "T16"), [find(landmarks.ATLAS_NODE, 0.2, 0.2)], [NODE])
    step = progress.next_step((1000, 1000))
    assert "点 Dunes 的节点" in step and "type Dunes" in step
    # No other node is offered.
    assert not re.search(r"click \d+ \d+", step)
    # The search box is none.
    progress.clicked((0.52, 0.1), ctrl=False)
    progress.see(seen(2, "T16"), [], [NODE])
    assert progress.next_step((1000, 1000)) == step
    progress.clicked((0.52, 0.2), ctrl=False)
    progress.see(seen(2, "T16"), [], [NODE])
    assert "下一步是 ctrl+click 700 600" in progress.next_step((1000, 1000))


def seen(cells: int | None, *maps: str, stash: bool = False) -> panels.Panels:
    """An inventory with so many filled cells, the first of them with maps. None if it is closed."""
    if cells is None:
        return panels.Panels()
    bag = [(0.7 + 0.02 * n, 0.6) for n in range(cells)]
    return panels.Panels(
        kinds={"T14": (0.1, 0.1), "T16": (0.2, 0.1)} if stash else {},
        chosen="T16" if stash else "",
        maps=[(0.1, 0.5)] if stash else None,
        bag=bag,
        bag_cell=(0.02, 0.04),
        bag_maps=list(zip(bag, maps, strict=False)),
    )


def test_the_way_of_a_map_is_followed() -> None:
    progress = Progress("开一张 T16")
    told = [str(progress)]
    for found in (
        seen(3, "T14", stash=True),
        seen(4, "T14", "T16", stash=True),
        seen(None),
        seen(4, "T14", "T16"),
        seen(3, "T14"),
        # The player takes it back.
        seen(4, "T14", "T16"),
    ):
        progress.see(found)
        told.append(str(progress))
    ready = "要用的地图在背包里，还没放进装置"
    assert told == [
        "地图还没放进装置",
        "地图还没放进装置",
        ready,
        ready,
        ready,
        "地图已经放进装置",
        ready,
    ]
    # Putting things away is not opening a map.
    progress = Progress("开图")
    for found in (seen(3, stash=True), seen(2, stash=True)):
        progress.see(found)
    assert not progress.placed


def test_which_map_is_used() -> None:
    def used(question: str, *found: panels.Panels, at: Point = (0, 0)) -> list[str]:
        progress = Progress(question, at)
        for each in found:
            progress.see(each, [], [])
        progress.see(found[-1]._replace(kinds={}, maps=None), [], [NODE])
        progress.clicked((0.3, 0.3), ctrl=False)
        return re.findall(r"ctrl\+click (\d+) 600（", progress.next_step((1000, 1000)))

    full = seen(3, "T14", "T16")
    assert used("开图", full) == ["700"] and used("开 T16", full) == ["720"]
    # A unique map looks like no other.
    before, after = seen(2, "T16", stash=True), seen(3, "T16", stash=True)
    assert used("拿这张开图", before, after) == ["740"]
    assert used("拿一张 T14 开图", before, after) == ["740"]
    # This one was taken by mistake.
    wrong = seen(3, "T14", "junk", "T16", stash=True)
    assert used("拿一张 T14 开图", before, wrong) == ["700"]
    # The player points at the second one, or at the third, which looks like nothing that is known.
    second, third = full.bag[1:]
    pointed = full._replace(bag=None, bag_maps=None, bag_pointed=second)
    assert used("开这张", pointed, full, at=second) == ["720"]
    assert used("开图", pointed, full, at=second) == ["700"]
    pointed = pointed._replace(bag_pointed=third)
    assert used("开这张", pointed, full, at=third) == ["740"]
    # Its description hides the inventory. It can also have been closed, and then the place says little.
    pointed = seen(0, stash=True)._replace(bag=None, bag_cell=(0, 0))
    assert used("开这张", pointed, full, at=third) == ["740"]
    assert used("开这张", seen(None), full, at=second) == ["720"]
    assert used("开这张", seen(None), full, at=third) == ["700"]


def test_what_the_player_points_at_comes_first() -> None:
    def steps(question: str, at: Point, found: panels.Panels, *nodes: Node) -> list:
        """What is said first, and what then if nothing has changed."""
        progress, told = Progress(question, at), []
        for _ in range(2):
            progress.see(found, [MAP_DEVICE], nodes)
            told.append(progress.next_step((1000, 1000)))
        return told

    # The program does not know whether this is a map in another tab, or nothing at all.
    first, then = steps("开这张", (0.2, 0.5), seen(2, "T16"))
    assert first == "" and "click 500 400（地图装置）" in then
    first, _ = steps("开图", (0.2, 0.5), seen(2, "T16"))
    assert "click 500 400（地图装置）" in first
    # On the Atlas it is a node, also if it is none that was completed.
    first, then = steps("开这张图", (0.2, 0.5), seen(2, "T16"), NODE)
    assert "下一步是 click 200 500（玩家指着的节点）" in first and then == first


def test_taking_one_map_after_the_other_is_no_repetition() -> None:
    progress = Progress("拿五张 T16 开图")
    for cells in range(5):
        progress.see(seen(cells, stash=True), [], [])
        assert "（取一张 T16）" in progress.next_step((1000, 1000))
        assert progress.repeated == 0
    progress.see(seen(4, stash=True), [], [])
    progress.next_step((1000, 1000))
    assert progress.repeated == 1


def test_the_taught_node_is_not_offered_if_it_does_not_fit() -> None:
    favourite = find(landmarks.ATLAS_NODE, 0.3, 0.3)
    for question, kind, fits in (
        ("开图", "T16", True),
        ("开图", "T9", False),
        ("开一张 Dunes", "T16", False),
        # Whatever is asked about it.
        ("这是什么", "T9", True),
    ):
        progress = Progress(question)
        progress.see(seen(2, kind), [favourite], [NODE])
        assert (favourite in progress.needed()) == fits


def find(name: str, *at: float) -> Match:
    label = landmarks.KNOWN[name][0]
    return Match(Landmark(name, label, Path("x.png"), (0.5, 0.5)), at, 30)


STASH = find(landmarks.STASH, 0.4, 0.3)
MAP_DEVICE = find(landmarks.MAP_DEVICE, 0.5, 0.4)
ACTIVATE = find(landmarks.ACTIVATE, 0.3, 0.7)
NODE = Node((0.3, 0.3), RED)


@pytest.mark.parametrize(
    ("question", "found", "matches", "nodes", "step"),
    [
        # The player says that a map is in the inventory, and nothing speaks against it.
        (
            "开图",
            seen(None),
            [STASH, MAP_DEVICE],
            [],
            "下一步是 click 500 400（地图装置）",
        ),
        (
            "拿张图开图",
            seen(None),
            [STASH, MAP_DEVICE],
            [],
            "下一步是 click 400 300（仓库）",
        ),
        ("开图", seen(0), [STASH, MAP_DEVICE], [], "下一步是 click 400 300（仓库）"),
        ("开图", seen(0), [MAP_DEVICE], [], "下一步是 打开仓库的地图页"),
        ("开图", seen(2, "T9"), [MAP_DEVICE], [], "下一步是 click 500 400（地图装置）"),
        ("开图", seen(2, "T9"), [], [], "下一步是 key space 关掉窗口"),
        ("开图", seen(None), [], [], "记住这个是地图装置"),
        ("开图", seen(2, stash=True), [], [], "ctrl+click 100 500（取一张 T16）"),
        ("开 T14", seen(2, stash=True), [], [], "click 100 100（换到 T14）"),
        # The program does not know the place of these in the stash.
        ("开 T17", seen(2, stash=True), [], [], ""),
        ("开图", seen(2, "T16"), [], [NODE], "下一步是 click 300 300（等级合适的节点"),
        ("开图", seen(2), [], [NODE], "背包里没有能用的地图"),
        (
            "开图",
            seen(2, "T16"),
            [ACTIVATE],
            [],
            "ctrl+click 700 600（把背包里的T16地图",
        ),
        ("拿三张 T16", seen(2, stash=True), [], [], ""),
        ("地图装置在哪", seen(None), [MAP_DEVICE], [], ""),
    ],
)
def test_the_next_step(question: str, found, matches, nodes, step: str) -> None:
    progress = Progress(question)
    progress.see(found, matches, nodes)
    told = progress.next_step((1000, 1000))
    assert step in told and bool(step) == bool(told)


def test_activate_alone_is_about_the_map_in_the_device() -> None:
    progress = Progress("激活")
    progress.see(seen(2, "T16"), [ACTIVATE], [NODE])
    # The player can have put one there, or mean something else.
    assert (
        progress.next_step((1000, 1000)) == "" and str(progress) == "背包和开始时一样多"
    )
    assert progress.needed() == [ACTIVATE]
    progress = Progress("激活")
    progress.see(seen(2, "T16"), [ACTIVATE], [NODE], inside=True)
    assert "下一步是 click 300 700（激活按钮）" in progress.next_step((1000, 1000))
    progress.clicked(ACTIVATE.at, ctrl=False)
    progress.see(seen(None), [MAP_DEVICE], [])
    assert "看到传送门就办到了，写 done" in progress.next_step((1000, 1000))
    assert progress.result == "传送门开了。"


def test_what_the_player_is_told_when_the_model_says_nothing(hideout: Hideout) -> None:
    hideout.choose(16)
    played = play(hideout, "DeepSeek", ["done"], "开图")
    assert "".join(played.speaker.said) == "我先停在这里：地图还没放进装置。"
    played = play(hideout, "DeepSeek", ["done"], "拿两张 T16")
    said = "我先停在这里：背包和开始时一样多，还差 2 张。"
    assert "".join(played.speaker.said) == said
    assert play(hideout, "DeepSeek", ["done"], "你好").speaker.said == ["好了。"]
    # So far there was no map in the inventory, and now one has left it.
    for question, windows, said in (
        ("放进装置", [NODE], "地图放进去了，还没激活。"),
        ("开图", [NODE], "地图放进去了，还没激活。"),
        ("开图", [], "传送门开了。"),
        # Nobody has counted.
        ("开图", None, "好了。"),
    ):
        progress = Progress(question)
        if windows is not None:
            progress.see(seen(2, "T16"), [], [NODE])
            progress.see(seen(1), [], [NODE])
        progress.see(seen(1) if windows else seen(None), [], windows)
        assert progress.result == said


def test_what_is_not_recognized_in_the_world_is_named() -> None:
    def unknown(question: str, found: panels.Panels, *matches: Match) -> str:
        progress = Progress(question)
        progress.see(found, matches, [])
        progress.next_step((1000, 1000))
        return progress.unknown

    assert unknown("开图", seen(None)) == landmarks.MAP_DEVICE
    assert unknown("开图", seen(None), MAP_DEVICE) == ""
    assert unknown("拿张图开图", seen(None), MAP_DEVICE) == landmarks.STASH
    assert unknown("拿张图开图", seen(None), STASH) == ""
    # What a window can hide is not missing, and without a map to open nothing is.
    assert unknown("开图", seen(2, "T16")) == unknown("看看", seen(None)) == ""
    progress = Progress("开图")
    progress.see(seen(2, stash=True), [], [])
    opened = [progress.opened(name) for name in (landmarks.STASH, landmarks.MAP_DEVICE)]
    assert opened == [True, False]
    progress.see(seen(2), [], [NODE])
    opened = [progress.opened(name) for name in (landmarks.STASH, landmarks.MAP_DEVICE)]
    assert opened == [False, True]


def test_the_pointer_is_moved_away_if_it_hides_the_inventory() -> None:
    progress = Progress("放进装置")
    crosses = [(0.33, 0.09), (0.98, 0.09)]
    hidden = seen(2, "T16")._replace(bag=None, bag_maps=None, edge=0.66)
    progress.see(hidden._replace(crosses=crosses), [], [NODE])
    # The title of the inventory is free.
    assert "下一步是 move 830 90" in progress.next_step((1000, 1000))
    assert not progress.placed


def test_the_model_looks_for_a_map_that_the_program_does_not_know() -> None:
    progress = Progress("放进装置")
    unknown = seen(2)._replace(bag_maps=None)
    progress.see(unknown, [], [NODE])
    progress.clicked((0.3, 0.3), ctrl=False)
    progress.see(unknown, [], [NODE])
    step = progress.next_step((1000, 1000))
    assert "可能是地图的格子有 700 600；720 600，哪个是要看图认" in step


def test_an_atlas_with_few_nodes_is_known_by_the_click_that_opened_it() -> None:
    progress = Progress("开图")

    def step(*matches: Match, stash: bool = False) -> str:
        progress.see(seen(2, "T16", stash=stash), matches, [])
        return progress.next_step((1000, 1000))

    progress.see(seen(None), [MAP_DEVICE], [])
    progress.clicked(MAP_DEVICE.at, ctrl=False)
    assert "下一步是 点一个等级不高于这张地图的节点" in step()
    progress.clicked((0.3, 0.3), ctrl=False)
    assert "ctrl+click 700 600（把背包里的T16地图放进小窗）" in step()
    # Space closes it, whether the map device is in sight then or not.
    progress.pressed("space")
    assert "新截图里再找地图装置" in step()
    assert "下一步是 click 500 400（地图装置）" in step(MAP_DEVICE)
    # While the map device can be seen, the click has opened nothing, and neither has one on something else.
    progress.clicked(MAP_DEVICE.at, ctrl=False)
    assert "下一步是 click 500 400（地图装置）" in step(MAP_DEVICE)
    progress.clicked((0.1, 0.1), ctrl=False)
    assert "新截图里再找地图装置" in step()
    progress.clicked(MAP_DEVICE.at, ctrl=False)
    assert "星图开着" not in step(stash=True)


def test_the_last_step_is_told_by_what_was_asked() -> None:
    for question, sees, step in (
        ("放进装置", [ACTIVATE], "不要激活，写 done"),
        ("开图", [ACTIVATE], "下一步是 click 300 700（激活按钮）"),
        ("开图", [], "下一步是 点小窗最下面的 ACTIVATE"),
    ):
        progress = Progress(question)
        progress.see(seen(2, "T16"), sees, [NODE])
        progress.clicked((0.7, 0.6), ctrl=True)
        progress.see(seen(1), sees, [NODE])
        assert step in progress.next_step((1000, 1000))
        # What would use the map up is not offered if it was not asked for.
        assert (ACTIVATE in progress.needed()) == (bool(sees) and question == "开图")
    progress.see(seen(None), [MAP_DEVICE], [])
    assert "看到传送门就办到了，写 done" in progress.next_step((1000, 1000))
    assert progress.needed() == []


def test_the_guide_tells_the_way_and_when_to_stop(hideout: Hideout) -> None:
    system = play(hideout, "DeepSeek", ["done"], "开图").asked[0]["messages"][0]
    text = system["content"]
    assert guide.STASH_GUIDE in text and guide.MAP_GUIDE in text
    steps = re.findall(r"^\d\. .*$", guide.MAP_GUIDE, re.M)
    for step, word in zip(
        steps, ("背包", "Map Device", "节点", "ctrl+click", "ACTIVATE"), strict=True
    ):
        assert word in step
    # Whatever the prompt tells the model to write must be understood.
    for line in re.findall(r"key space|wait 1\.5", guide.MAP_GUIDE):
        actions, plain = control.parse(line)
        assert len(actions) == 1 and not plain
        if actions[0].name == "key":
            assert control._combo(actions[0].args)[1] == SPACE
