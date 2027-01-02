"""Taking a map out of the stash: the companion plays against a drawn map tab that answers clicks as the game does."""

from __future__ import annotations

import asyncio
import functools
import importlib
import io
import json
import re
import sys
import time
import types
from collections.abc import Callable, Sequence
from datetime import datetime
from types import SimpleNamespace

import companion
import httpx
import pytest
from companion import control, guide, ocr, panels
from companion.answer import uses_pixels
from companion.app import MOST_MISSES, Companion
from companion.journal import Journal, Question
from companion.keys import CONTROL, LEFT_CONTROL, LEFT_SHIFT, SHIFT
from companion.landmarks import Landmark, Match, hint
from companion.pictures import WHOLE_SIDE, panel_unchanged
from companion.progress import Progress, wanted
from gateway.config import Settings
from PIL import Image, ImageDraw

GAME = (501, "Path of Exile com.GGG.PathOfExile")
LOUD = (1500).to_bytes(2, "little") * 2048
# A window of the game on a Mac with a title bar 28 high, and where the map tab has its parts in it.
FRAME = (40.0, 60.0, 1728.0, 1000.0)
MAPS_FRAME, BAG_FRAME = (27, 426, 572, 712), (1138, 555, 1721, 800)
TIERS = {
    tier: (65 + 60 * ((tier - 1) % 9), 198 + 62 * ((tier - 1) // 9))
    for tier in range(1, 17)
}
SPECIAL = {"special": (484, 260), "unique": (545, 260)}
STASH_CELLS = {
    (column, row): (59 + 43.7 * column, 463 + 43.5 * row)
    for column in range(12)
    for row in range(6)
}
BAG_CELLS = {
    (column, row): (1170 + 47.8 * column, 580 + 48.2 * row)
    for column in range(12)
    for row in range(5)
}
LEFT_CTRL, RIGHT_CTRL = 59, 62
FRAME_SECONDS = 1 / 60


ROMAN = "I II III IV V VI VII VIII IX X XI XII XIII XIV XV XVI".split()


@functools.cache
def icon(item: int | str, size: int) -> Image.Image:
    """A map with its tier on it, or something else, drawn large and made smaller as the game does it."""
    image = Image.new("RGBA", (400, 400))
    draw = ImageDraw.Draw(image)
    if isinstance(item, int):
        draw.ellipse((5, 5, 395, 395), (60, 60, 60), "silver", 50)
        number = ROMAN[item - 1]
        draw.text(
            (200, 200),
            number,
            (210, 40, 40),
            anchor="mm",
            font_size=190,
            stroke_width=6,
        )
    else:
        draw.rectangle((5, 5, 395, 395), (70, 110, 60))
        draw.polygon(((200, 5), (395, 200), (140, 395)), "wheat")
    return image.resize((size, size), Image.Resampling.LANCZOS)


def draw_item(
    image: Image.Image, x: float, y: float, item: int | str, size: int
) -> None:
    drawn = icon(item, size)
    image.paste(drawn, (round(x - size / 2), round(y - size / 2)), drawn)


class MapTab:
    """Gets its input as Quartz events. Only the left Ctrl key moves an item, as in the Mac client."""

    def __init__(self) -> None:
        self.tier, self.stash = 1, {}
        # The tiers of the maps, and the names of other things.
        self.bag: list[int | str] = []
        self.on_pointer: int | None = None
        self.pointer = (900.0, 500.0)
        self.ctrl_since = self.pressed_at = float("inf")
        self.events: list[dict] = []
        self.choose(1)

    # What companion.control uses of Quartz. Every constant is its own name.
    def __getattr__(self, name: str) -> str:
        if name.startswith("kCG"):
            return name.removeprefix("kCGEvent")
        raise AttributeError(name)

    def CGEventCreateKeyboardEvent(self, source, code: int, down: bool) -> dict:
        return {"kind": "KeyDown" if down else "KeyUp", "code": code}

    def CGEventCreateMouseEvent(self, source, kind: str, at, button) -> dict:
        return {"kind": kind, "at": at}

    def CGEventSetFlags(self, event: dict, flags: int) -> None:
        event["flags"] = flags

    def CGEventSetIntegerValueField(self, event: dict, field: str, value: int) -> None:
        event[field] = value

    def CGEventPost(self, tap: str, event: dict) -> None:
        now = time.perf_counter()
        self.events.append({**event, "time": now})
        if event.get("code") == LEFT_CTRL:
            self.ctrl_since = now if event["kind"] == "KeyDown" else float("inf")
        elif "at" in event:
            self.pointer = event["at"][0] - FRAME[0], event["at"][1] - FRAME[1]
            if event["kind"] == "LeftMouseDown":
                self.pressed_at = now
            elif (
                event["kind"] == "LeftMouseUp" and now - self.pressed_at > FRAME_SECONDS
            ):
                self.click(ctrl=self.pressed_at - self.ctrl_since > FRAME_SECONDS)

    def choose(self, tier: int) -> None:
        self.tier = tier
        self.stash = dict.fromkeys(list(STASH_CELLS)[: 3 * tier], tier)

    def under_pointer(self, places: dict, half: float):
        x, y = self.pointer
        return next(
            (
                name
                for name, at in places.items()
                if abs(x - at[0]) < half and abs(y - at[1]) < half
            ),
            None,
        )

    def click(self, ctrl: bool) -> None:
        if tier := self.under_pointer(TIERS, 26):
            self.choose(tier)
        elif item := self.stash.pop(self.under_pointer(STASH_CELLS, 21), None):
            if ctrl:
                self.bag.append(item)
            else:
                self.on_pointer = item

    def picture(self) -> bytes:
        image = Image.new("RGB", (1728, 1000), (30, 30, 34))
        draw = ImageDraw.Draw(image)
        for frame, colour, places in (
            (MAPS_FRAME, (150, 200, 20), STASH_CELLS),
            (BAG_FRAME, (150, 140, 130), BAG_CELLS),
        ):
            draw.rectangle(frame, outline=colour, width=2)
            # The metal edge inside of it, and the lines between the cells.
            inner = frame[0] + 8, frame[1] + 8, frame[2] - 8, frame[3] - 8
            draw.rectangle(inner, outline=(120, 115, 110), width=2)
            for x, y in places.values():
                cell = x - 22, y - 22, x + 22, y + 22
                draw.rectangle(cell, outline=(90, 78, 60), width=2)
        for tier, (x, y) in {**TIERS, **SPECIAL}.items():
            fill = (230, 170, 60) if tier == self.tier else (20, 20, 20)
            draw.rectangle((x - 25, y - 25, x + 25, y + 25), fill=fill)
            draw_item(image, x, y, tier, 38)
        # As large as their cells allow.
        for cell, item in self.stash.items():
            draw_item(image, *STASH_CELLS[cell], item, 38)
        for (x, y), item in zip(BAG_CELLS.values(), self.bag, strict=False):
            draw_item(image, x, y, item, 42)
        # The world between the panels is never still.
        shade = len(self.events) % 200
        draw.rectangle((610, 30, 1120, 900), fill=(shade, 90, 200 - shade))
        x, y = self.pointer
        draw.polygon(((x, y), (x, y + 30), (x + 20, y + 22)), fill="white")
        output = io.BytesIO()
        image.save(output, "JPEG", quality=92)
        return output.getvalue()

    # What the companion uses of companion.macos.
    def front_app(self) -> tuple[int, str]:
        return GAME

    def capture(self, process: int) -> SimpleNamespace:
        x, y = self.pointer
        pointer = x / FRAME[2], y / FRAME[3]
        return SimpleNamespace(jpeg=self.picture(), pointer=pointer, frame=FRAME)


class Speaker:
    busy = False

    def __init__(self) -> None:
        self.said: list[str] = []
        self.shown: list[str] = []

    def say(self, sentence: str, text: str = "") -> None:
        self.said.append(sentence)

    def show(self, text: str) -> None:
        self.shown.append(text)

    def stop(self) -> None:
        pass


@pytest.fixture
def tab(monkeypatch: pytest.MonkeyPatch, tmp_path) -> MapTab:
    tab = MapTab()
    monkeypatch.setitem(sys.modules, "Quartz", tab)
    monkeypatch.setattr("companion.landmarks.FOLDER", tmp_path / "landmarks")
    monkeypatch.setattr("companion.looks.FOLDER", tmp_path / "looks")
    monkeypatch.setattr("companion.icons.FOLDER", tmp_path / "icons")
    monkeypatch.setattr(control, "SETTLE_SECONDS", 0.0)
    # With the small model that reads, the program does all of this by itself.
    monkeypatch.setattr(ocr, "ready", lambda: False)
    return tab


class Played(SimpleNamespace):
    """One request after it was carried out."""

    asked: list[dict]
    speaker: Speaker
    question: Question

    def text(self, turn: int) -> str:
        return self.asked[turn]["messages"][-1]["content"][-1]["text"]


def play(
    tab: MapTab,
    model: str,
    replies: list[str] | Callable[[str], str],
    *questions: str,
) -> Played:
    """Plays the model's replies, repeating the last one, until the companion has done with all questions."""
    played = Played(asked=[], speaker=Speaker())
    spoken = questions or ("拿一张 T16 地图",)
    heard = iter(spoken)

    def serve(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("transcriptions"):
            return httpx.Response(200, json={"text": next(heard)})
        played.asked.append(json.loads(request.read()))
        if callable(replies):
            reply = replies(played.text(-1))
        else:
            reply = replies[min(len(played.asked), len(replies)) - 1]
        data = {"choices": [{"delta": {"content": reply}}]}
        return httpx.Response(200, content=f"data: {json.dumps(data)}\n\n".encode())

    async def run() -> None:
        settings = Settings(
            executor_base_url="http://model/v1",
            executor_model=model,
            asr_base_url="http://model/v1",
            asr_model="asr",
            companion_control=True,
            companion_max_steps=8,
            companion_speech=False,
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as http:
            companion = Companion(
                settings, Journal(":memory:"), http, tab, played.speaker, None
            )
            for _ in spoken:
                played.question = Question(datetime.now())
                look = asyncio.create_task(companion.look(GAME[0]))
                await companion.answer(
                    played.question, [LOUD], look, time.perf_counter(), GAME[0]
                )

    asyncio.run(run())
    return played


def looked_at(tab: MapTab) -> panels.Panels:
    picture = tab.capture(GAME[0])
    return panels.read(picture.jpeg, picture.frame[3], picture.pointer)


def as_pixels(at: tuple[float, float]) -> str:
    """The way DeepSeek and Claude point: the pixels of the first picture."""
    return " ".join(f"{side * WHOLE_SIDE / 1728:.0f}" for side in at)


def as_grid(at: tuple[float, float]) -> str:
    return f"{at[0] / 1.728:.0f} {at[1]:.0f}"


@pytest.mark.parametrize(
    ("model", "point"),
    [
        ("DeepSeek-V4.1-Flash", as_pixels),
        ("deepseek-ai/DeepSeek-V4.1-Flash", as_pixels),
        ("Qwen/Qwen3.8-27B", as_grid),
    ],
)
def test_a_map_of_the_wanted_tier_ends_up_in_the_inventory(
    tab: MapTab, model: str, point
) -> None:
    played = play(
        tab,
        model,
        [
            f"# 仓库开着，要 T16，先点 XVI\nclick {point(TIERS[16])} XVI",
            f"# 格子里是 T16 了\nctrl+click {point(STASH_CELLS[0, 0])}\n"
            f"ctrl+click {point(STASH_CELLS[1, 2])}",
            "# 背包多了两张\ndone 拿到两张 T16。",
        ],
    )
    assert tab.tier == 16 and tab.bag == [16, 16] and tab.on_pointer is None
    assert played.speaker.said == ["拿到两张 T16。"]
    assert played.question.status == "answered"
    # The player sees what it is about to do, and the model what it has done.
    assert "格子里是 T16 了" in played.speaker.shown
    assert (
        "第 1 轮：仓库开着，要 T16，先点 XVI；"
        f"做了 click {point(TIERS[16])} XVI；结果：格子换成了 T16\n"
        "第 2 轮：格子里是 T16 了；"
        f"做了 ctrl+click {point(STASH_CELLS[0, 0])}；"
        f"做了 ctrl+click {point(STASH_CELLS[1, 2])}；结果：背包多了 2 格\n\n"
    ) in played.text(2)


@pytest.mark.parametrize("model", ["DeepSeek-V4.1-Flash", "Qwen/Qwen3.8-27B"])
def test_the_measured_places_can_be_copied(tab: MapTab, model: str) -> None:
    """A model that sees nothing and only copies what the program has measured gets its map."""

    def copy(text: str) -> str:
        if "结果：背包多了 1 格" in text:
            return "done 拿到一张 T14。"
        if "现在放的是 T14" in text:
            return re.search(r"取 T14，一个动作取一张：(ctrl\+click \d+ \d+)", text)[1]
        return re.search(r"T14：(click \d+ \d+)", text)[1]

    played = play(tab, model, copy)
    assert tab.bag == [14] and played.speaker.said == ["拿到一张 T14。"]
    assert "这一页有 42 张" in played.text(1) and "这一页有 41 张" in played.text(2)
    # The end of the text holds what the player wants against what has been reached.
    assert "新的一轮" not in played.text(0)
    for turn, reached in (
        (1, "背包和开始时一样多，还差 1 张"),
        (2, "背包比开始时多了 1 格，要的张数已经取够"),
    ):
        asked = f"玩家要的是“拿一张 T16 地图”，到现在{reached}。"
        assert asked in played.text(turn).splitlines()[-1]
    # The tier that is shown is no longer offered.
    assert "T14：click" not in played.text(1) and "T1：click" in played.text(1)


@pytest.mark.parametrize(
    ("question", "count"),
    [("取出地图", 1), ("拿三张 T16 地图", 3), ("把 T16 全拿出来", 24)],
)
def test_as_many_maps_are_offered_as_are_wanted(
    tab: MapTab, question: str, count: int
) -> None:
    """A small model takes all that it is offered. If the number is not clear it is offered 12 at a time."""
    tab.choose(16)

    def greedy(text: str) -> str:
        if "不要再取" in text or len(tab.bag) == 24:
            return "done 好了。"
        return "\n".join(re.findall(r"ctrl\+click \d+ \d+", text.split("量出来的")[1]))

    played = play(tab, "DeepSeek", greedy, question)
    assert len(tab.bag) == count and played.speaker.said == ["好了。"]


@pytest.mark.parametrize(
    ("question", "count"),
    [
        ("拿一张T16地图", 1),
        ("帮我拿 3 张 T14", 3),
        ("拿T14两张", 2),
        ("取两张T16和一张T15", 3),
        ("来十二个", 12),
        ("给我二十张", 20),
        ("取出地图", 1),
        ("拿这张", 1),
        ("拿第三张", 1),
        ("拿第 13 张", 1),
        ("拿第十二张", 1),
        ("拿三四张T16", None),
        ("拿T十六三张", None),
        ("拿 100 张", None),
        ("把这三张全拿出来", None),
        ("拿几张T14", None),
        ("进下一张图", None),
        ("我要打开背包", None),
        ("取消", None),
        ("仓库里T16有几张", None),
    ],
)
def test_the_number_of_maps_that_is_asked_for(question: str, count: int | None) -> None:
    assert wanted(question) == count


def test_maps_that_were_used_at_once_are_not_missing_again(tab: MapTab) -> None:
    tab.choose(16)

    def use(text: str) -> str:
        if tab.bag:
            tab.bag.clear()
            return "wait 0"
        offered = re.search(r"取 T16，一个动作取一张：(ctrl\+click \d+ \d+)", text)
        return offered[1] if offered else "done 好了。"

    played = play(tab, "DeepSeek", use, "拿两张 T16")
    assert len(played.asked) == 5 and len(tab.stash) == 46
    assert "到现在背包和开始时一样多，还差 1 张。" in played.text(2)
    assert "到现在背包和开始时一样多，要的张数已经取够。" in played.text(4)


def test_the_progress_is_counted_from_the_first_inventory_that_is_seen() -> None:
    progress = Progress("拿四张 T14")
    seen = []
    for cells in (None, 5, 6, None, 7, 9, 8):
        bag = None if cells is None else [(0.0, 0.0)] * cells
        progress.see(panels.Panels(bag=bag))
        seen.append(str(progress))
    assert seen == [
        "",
        "背包和开始时一样多，还差 4 张",
        "背包比开始时多了 1 格，还差 3 张",
        "背包比开始时多了 1 格，还差 3 张",
        "背包比开始时多了 2 格，还差 2 张",
        "背包比开始时多了 4 格，要的张数已经取够",
        "背包比开始时多了 3 格，要的张数已经取够",
    ]
    putting_away = Progress("把这两张拿回仓库")
    for cells in (3, 1):
        putting_away.see(panels.Panels(bag=[(0.0, 0.0)] * cells))
    assert str(putting_away) == "背包比开始时少了 2 格"


def test_nothing_is_done_with_places_that_are_gone(tab: MapTab) -> None:
    tier, cell = as_pixels(TIERS[16]), as_pixels(STASH_CELLS[2, 5])
    replies = [f"click {tier} XVI\nctrl+click {cell}\ndone 好了。", "done 再说。"]
    played = play(tab, "DeepSeek", replies)
    assert tab.tier == 16 and tab.bag == []
    assert (
        f"第 1 轮：做了 click {tier} XVI；画面会变，后面的动作没有执行；结果："
    ) in played.text(1)
    # The same again: now the click changes nothing, and the place is still right.
    played = play(tab, "DeepSeek", replies)
    assert tab.bag == [16] and "没有执行" not in played.text(1)
    # There is nothing to tell if the rest was only the answer.
    tab.choose(1)
    played = play(tab, "DeepSeek", [f"click {tier} XVI\ndone 好了。", "done 再说。"])
    assert "没有执行" not in played.text(1)


def test_the_place_the_player_points_at_is_given(tab: MapTab) -> None:
    tab.choose(16)
    tab.pointer = STASH_CELLS[2, 3]
    at = as_pixels(tab.pointer)

    def copy(text: str) -> str:
        offered = re.search(r"取指针指着的这张：(ctrl\+click \d+ \d+)", text)
        return offered[1] if offered else "done 拿好了。"

    played = play(tab, "DeepSeek", copy)
    assert tab.bag == [16] and (2, 3) not in tab.stash
    assert all(f"玩家按下键时鼠标指针在 {at}，" in played.text(n) for n in (0, 1))
    # An item shows its description over the other maps while the pointer is on it.
    assert "鼠标指针正指着其中一张" in played.text(0)
    assert "这一页有 47 张" in played.text(1)
    tab.pointer = (-5.0, 400.0)
    assert "鼠标指针在" not in play(tab, "DeepSeek", ["好的。"]).text(0)


def test_this_one_is_taken_even_if_its_description_hides_the_grid(
    tab: MapTab, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab.choose(16)
    tab.pointer = STASH_CELLS[2, 3]
    monkeypatch.setattr("companion.panels.read", lambda *_: panels.Panels())

    def copy(text: str) -> str:
        offered = re.search(r"拿它就写 (ctrl\+click \d+ \d+)", text)
        return offered[1] if offered else "done 拿好了。"

    assert "拿它就写" not in play(tab, "DeepSeek", ["好的。"]).text(0)
    played = play(tab, "DeepSeek", copy, "拿这张")
    assert tab.bag == [16] and (2, 3) not in tab.stash
    # Once is enough: the place is empty now.
    assert len(played.asked) == 2 and "鼠标指针在" in played.text(1)


def test_the_prompt_asks_for_the_coordinates_that_are_used(tab: MapTab) -> None:
    system = [
        play(tab, model, ["好的。"]).asked[0]["messages"][0]["content"]
        for model in ("DeepSeek-V4.1-Flash", "Qwen/Qwen3.8-27B")
    ]
    corner = f"({WHOLE_SIDE - 1},{round(WHOLE_SIDE * 1000 / 1728) - 1})"
    assert f"右下 {corner}" in system[0] and "0-1000" not in system[0]
    assert "0-1000" in system[1] and "像素" not in system[1]
    assert all(guide.STASH_GUIDE in text for text in system)


@pytest.mark.parametrize(
    "model",
    ["DeepSeek-V4.1-Flash", "deepseek-ai/x", "claude-opus", "Qwen/Qwen3.8-27B", "gpt"],
)
def test_the_companion_and_the_gateway_point_the_same_way(model: str) -> None:
    from gateway.executor import uses_pixel_coordinates

    assert uses_pixels(model) == uses_pixel_coordinates(model)


def test_holding_ctrl_moves_an_item_too(tab: MapTab) -> None:
    tab.choose(16)
    cell = as_pixels(STASH_CELLS[0, 0])
    play(tab, "DeepSeek", [f"hold Ctrl\nclick {cell}\nrelease ctrl", "done 好了。"])
    assert tab.bag == [16]
    assert tab.events[-1]["code"] == LEFT_CTRL and tab.events[-1]["flags"] == 0


def test_a_ctrl_click_looks_like_the_left_key_and_leaves_nothing_held(
    tab: MapTab,
) -> None:
    at = as_grid(STASH_CELLS[0, 0])
    actions, _ = control.parse(f"ctrl+shift+click {at}")
    asyncio.run(control.perform(actions[0], FRAME))
    ctrl, shift = CONTROL | LEFT_CONTROL, SHIFT | LEFT_SHIFT
    assert [
        (event["kind"], event.get("code"), event.get("flags")) for event in tab.events
    ] == [
        ("MouseMoved", None, None),
        ("KeyDown", 59, ctrl),
        ("KeyDown", 56, ctrl | shift),
        ("LeftMouseDown", None, ctrl | shift),
        ("LeftMouseUp", None, ctrl | shift),
        ("KeyUp", 56, ctrl),
        ("KeyUp", 59, 0),
    ]


def test_a_shortcut_is_held_long_enough_to_be_seen(tab: MapTab) -> None:
    asyncio.run(control.press_key("ctrl+f"))
    kinds = [(event["kind"], event["code"]) for event in tab.events]
    assert kinds == [("KeyDown", 59), ("KeyDown", 3), ("KeyUp", 3), ("KeyUp", 59)]
    times = [event["time"] for event in tab.events]
    assert all(b - a > 2 * FRAME_SECONDS for a, b in zip(times, times[1:]))
    assert tab.events[1]["flags"] == CONTROL | LEFT_CONTROL
    assert tab.events[-1]["flags"] == 0


def test_ctrl_and_the_button_are_let_go_when_the_player_interrupts(tab: MapTab) -> None:
    async def interrupt() -> None:
        actions, _ = control.parse(f"ctrl+click {as_grid(STASH_CELLS[0, 0])}")
        click = asyncio.create_task(control.perform(actions[0], FRAME))
        while not click.done() and (
            not tab.events or tab.events[-1]["kind"] != "LeftMouseDown"
        ):
            await asyncio.sleep(0.005)
        assert click.cancel()
        await asyncio.gather(click, return_exceptions=True)

    asyncio.run(interrupt())
    assert [event["kind"] for event in tab.events[-2:]] == ["LeftMouseUp", "KeyUp"]
    assert tab.events[-1]["flags"] == 0


def test_a_click_without_effect_is_told_and_repeated_ones_end_the_request(
    tab: MapTab,
) -> None:
    empty = as_pixels(STASH_CELLS[11, 5])
    played = play(tab, "DeepSeek", [f"# 拿这张\nctrl+click {empty}"])
    assert len(played.asked) == MOST_MISSES
    assert f"做了 ctrl+click {empty}；画面没有变化" in played.text(1)
    assert played.speaker.said == ["点了几次画面都没有变化，我先停下来。"]
    assert tab.bag == []


def test_a_click_that_worked_starts_the_count_again(tab: MapTab) -> None:
    empty, tier = as_pixels(STASH_CELLS[11, 5]), as_pixels(TIERS[16])
    replies = [f"click {empty}"] * 2 + [f"click {tier}"] + [f"click {empty}"] * 2
    played = play(tab, "DeepSeek", [*replies, "done 没找到。"])
    assert played.speaker.said == ["没找到。"]
    assert played.text(5).count("画面没有变化") == 4


def test_a_note_without_an_action_is_not_read_aloud(tab: MapTab) -> None:
    played = play(tab, "DeepSeek", ["# 仓库开着，先点 XVI", "done 好了。"])
    assert played.speaker.said == ["好了。"]
    assert "第 1 轮：仓库开着，先点 XVI\n" in played.text(1)


def near(found: Sequence[tuple[float, float]], places: list) -> bool:
    """Whether the places, given from 0 to 1, are those in the window to 3 pixels."""
    return len(found) == len(places) and all(
        abs(x * FRAME[2] - at[0]) < 3 and abs(y * FRAME[3] - at[1]) < 3
        for (x, y), at in zip(found, places, strict=True)
    )


@pytest.mark.parametrize("tier", [1, 9, 16])
def test_the_panels_are_measured(tab: MapTab, tier: int) -> None:
    tab.choose(tier)
    tab.bag = [1] * 7
    found = looked_at(tab)
    assert found.chosen == f"T{tier}"
    assert near(list(found.kinds.values()), [*TIERS.values(), *SPECIAL.values()])
    assert near(found.maps, list(STASH_CELLS.values())[: 3 * tier])
    assert near(found.bag, list(BAG_CELLS.values())[:7])
    assert (
        panels.summary(found) == f"地图页选中 T{tier}，格子里 {3 * tier} 张，背包 7 格"
    )


@pytest.mark.parametrize(
    ("bar", "scale"), [(28, 0.7), (28, 2), (0, 1), (37, 1), (37, 2)]
)
def test_the_panels_are_measured_in_windows_of_any_kind(
    tab: MapTab, bar: int, scale: float
) -> None:
    """Without a title bar, with the strip beside the camera above the game, and on a screen with more pixels."""
    tab.choose(16)
    game = Image.open(io.BytesIO(tab.picture())).crop((0, 28, 1728, 1000))
    window = Image.new("RGB", (1728, 972 + bar))
    window.paste(game, (0, bar))
    window = window.resize((round(1728 * scale), round((972 + bar) * scale)))
    output = io.BytesIO()
    window.save(output, "JPEG", quality=92)
    found = panels.read(output.getvalue(), 972 + bar, (0.5, 0.9))
    in_window = [(x, y * (972 + bar) - bar + 28) for x, y in found.maps]
    assert near([(x, y / 1000) for x, y in in_window], list(STASH_CELLS.values())[:48])
    assert found.chosen == "T16" and found.bag == []


@pytest.mark.parametrize("rows", [5, 3])
def test_an_item_beside_the_frame_does_not_hide_the_inventory(
    tab: MapTab, rows: int
) -> None:
    """In the game the ground of an item covers the line at the left of its cell."""
    tab.bag = [16] * rows
    window = Image.open(io.BytesIO(tab.picture()))
    draw = ImageDraw.Draw(window)
    left, top, right, bottom = BAG_FRAME
    for number in range(rows):
        x, y = BAG_CELLS[0, number]
        draw.rectangle((left - 4, y - 24, x - 18, y + 24), fill=(60, 58, 60))
    output = io.BytesIO()
    window.save(output, "JPEG", quality=92)
    found = panels.read(output.getvalue(), 1000, (0.5, 0.9))
    assert near(found.bag, list(BAG_CELLS.values())[:rows])
    # One side of a frame is not enough without the lines between the cells.
    draw.rectangle((left - 4, top + 4, right - 4, bottom - 4), fill=(60, 58, 60))
    output = io.BytesIO()
    window.save(output, "JPEG", quality=92)
    assert panels.read(output.getvalue(), 1000, (0.5, 0.9)).bag is None


def test_a_full_inventory_is_counted(tab: MapTab) -> None:
    """Full of maps, the items hide the left line of the frame and the lines between them are dark.

    Measured in the game: the left line stood out by 13 of the 15 a line needs, and 0.27 of the lines between the
    cells stood out by 8. The inventory was not counted at all, and rolling and stowing stopped.
    """
    tab.bag = [16] * 60
    window = Image.open(io.BytesIO(tab.picture()))
    draw = ImageDraw.Draw(window)
    left, top, right, bottom = BAG_FRAME
    draw.rectangle((left - 4, top, left + 8, bottom), fill=(30, 30, 34))
    for column in range(11):
        x = (BAG_CELLS[column, 0][0] + BAG_CELLS[column + 1, 0][0]) / 2
        if column % 3:
            draw.rectangle((x - 3, top, x + 3, bottom), fill=(30, 30, 34))
    for row in range(4):
        y = (BAG_CELLS[0, row][1] + BAG_CELLS[0, row + 1][1]) / 2
        draw.rectangle((left, y - 3, right, y + 3), fill=(30, 30, 34))
    output = io.BytesIO()
    window.save(output, "JPEG", quality=92)
    found = panels.read(output.getvalue(), 1000, (0.5, 0.9))
    assert near(found.bag, list(BAG_CELLS.values()))


@pytest.mark.parametrize(("others", "chosen"), [(30, 152), (85, 244)])
def test_the_chosen_kind_has_a_brighter_ground(
    tab: MapTab, others: int, chosen: int
) -> None:
    """In the game, and on a photo of the screen. The ground does not reach as far as the button does."""
    tab.choose(16)
    window = Image.open(io.BytesIO(tab.picture()))
    draw = ImageDraw.Draw(window)
    for tier, (x, y) in {**TIERS, **SPECIAL}.items():
        level = chosen if tier == 16 else others
        for across, down in ((-1, -1), (-1, 1), (1, -1), (1, 1)):
            corner = x + across * 21, y + down * 21
            for half, shade in ((6, 20), (3.5, level)):
                box = [side + way * half for way in (-1, 1) for side in corner]
                draw.rectangle(box, fill=(shade, shade - 10, shade - 20))
    output = io.BytesIO()
    window.save(output, "JPEG", quality=92)
    assert panels.read(output.getvalue(), 1000, (0.5, 0.9)).chosen == "T16"


@pytest.mark.parametrize("up", [0, 110, -40])
def test_the_maps_are_found_higher_and_lower_too(tab: MapTab, up: int) -> None:
    """The unique maps have icons of their own above the grid, and the other kinds may need less room."""
    tab.choose(16)
    window = Image.open(io.BytesIO(tab.picture()))
    draw = ImageDraw.Draw(window)
    left, top, right, bottom = MAPS_FRAME
    around = (left - 9, top - 9, right + 9, bottom + 9)
    grid = window.crop(around)
    draw.rectangle(around, fill=(30, 30, 34))
    window.paste(grid, (left - 9, top - 9 - up))
    # Two lines as far apart as those of the grid, but the lines between the cells do not fit them.
    for y in (top, bottom):
        draw.rectangle((left, y - up - 13, right, y - up - 12), fill=(150, 200, 20))
    output = io.BytesIO()
    window.save(output, "JPEG", quality=92)
    found = panels.read(output.getvalue(), 1000, (0.5, 0.9))
    cells = [(x, y - up) for x, y in STASH_CELLS.values()]
    assert found.chosen == "T16" and near(found.maps, cells[:48])
    assert near(list(found.kinds.values()), [*TIERS.values(), *SPECIAL.values()])
    assert near(found.pages[:1], [(163.5, 412 - up)])


def test_only_what_can_be_seen_is_counted(tab: MapTab) -> None:
    tab.choose(16)
    # The pointer hides much of the empty cell it is on and of the maps beside it.
    del tab.stash[2, 2]
    tab.pointer = STASH_CELLS[2, 2]
    assert len(looked_at(tab).maps) == 47
    # On a map it brings up the description.
    tab.pointer = STASH_CELLS[1, 1]
    found = looked_at(tab)
    assert found.maps is None and near([found.pointed], [STASH_CELLS[1, 1]])
    assert found.bag == []
    # And here it hides a whole cell.
    x, y = STASH_CELLS[4, 4]
    tab.pointer = x - 16, y - 16
    assert looked_at(tab).maps is None and looked_at(tab).pointed is None
    tab.pointer = BAG_CELLS[0, 0]
    tab.bag = [16]
    assert looked_at(tab).bag is None and len(looked_at(tab).maps) == 47


def test_no_places_are_given_for_anything_else(tab: MapTab) -> None:
    whole = Image.open(io.BytesIO(tab.picture()))
    # Another tab with a frame at the same place, the same window mirrored, and a picture without windows.
    other = whole.copy()
    ImageDraw.Draw(other).rectangle((28, 160, 580, 300), fill=(30, 30, 34))
    world = Image.effect_noise((432, 250), 90).resize((1728, 1000)).convert("RGB")
    for picture in (other, whole.transpose(Image.Transpose.FLIP_LEFT_RIGHT), world):
        output = io.BytesIO()
        picture.save(output, "JPEG", quality=92)
        found = panels.read(output.getvalue(), 1000, (0.5, 0.5))
        assert found.kinds == {} and found.maps is None
        assert "地图" not in panels.describe(found, (1280, 741))
    assert found.bag is None
    assert panels.describe(found, (1280, 741)) == ""
    assert panels.change(found, looked_at(tab)) == "地图页打开了"


def test_an_empty_page_and_the_changes_are_told(tab: MapTab) -> None:
    empty = looked_at(tab)
    tab.stash, tab.bag, tab.tier = {}, [1, 1], 2
    two = looked_at(tab)
    text = panels.describe(two, (1280, 741))
    pages = re.search(r"这一页有 0 张.*换分页，(.*?)\n", text, re.S)[1].split("；")
    assert len(pages) == 6 and pages[0] == "1：click 121 306"
    assert text.endswith("- 背包 60 格里有 2 格放着东西。")
    assert panels.change(empty, two) == "格子换成了 T2，背包多了 2 格"
    assert panels.change(two, empty) == "格子换成了 T1，背包少了 2 格"
    assert panels.change(two, two) == ""


def the_check(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """The module that tries everything on a Mac, without the Mac. Its pictures go into a folder of the test."""
    macos = types.ModuleType("companion.macos")
    monkeypatch.setitem(sys.modules, "companion.macos", macos)
    monkeypatch.setattr(companion, "macos", macos, raising=False)
    monkeypatch.delitem(sys.modules, "companion.check", raising=False)
    check = importlib.import_module("companion.check")
    monkeypatch.setattr(check, "PICTURES", tmp_path)
    return check


def test_the_check_shows_what_it_recognizes(
    tab: MapTab, monkeypatch: pytest.MonkeyPatch, tmp_path, capsys
) -> None:
    check = the_check(monkeypatch, tmp_path)
    tab.choose(16)
    check.check_panels(tab.capture(GAME[0]))
    shown = capsys.readouterr().out
    assert "✓ 认东西：地图页选中 T16，格子里 48 张，背包 0 格。" in shown
    assert "→ 想让它自己点地图装置" in shown
    marked = Image.open(tmp_path / "panels.jpg").convert("RGB")
    for (x, y), colour in ((TIERS[16], 0), (STASH_CELLS[7, 5], 2)):
        # The box around a place is 12 to each side in the window, and the picture is smaller.
        x, y = (round(side * panels.MARKED_SIDE / 1728) for side in (x - 12, y))
        line = [marked.getpixel((at, y)) for at in range(x - 2, x + 3)]
        assert max(pixel[colour] - pixel[2 - colour] for pixel in line) > 80
    # There is nothing to compare when the map tab is closed.
    monkeypatch.setattr("companion.panels.MAPS", panels.BAG)
    check.check_panels(tab.capture(GAME[0]))
    assert capsys.readouterr().out.startswith("→ 想知道")


def test_the_check_knows_the_inventory_by_its_title_too(
    tab: MapTab, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    check = the_check(monkeypatch, tmp_path)
    look = tab.capture(GAME[0])
    assert check.bag_open(look)
    # Without the grid it takes what is written above it.
    monkeypatch.setattr(check.panels, "read", lambda *look: panels.Panels())
    words = [check.ocr.Word("INVENTORY", 1370, 80, 1480, 100)]
    monkeypatch.setattr(check.ocr, "ready", lambda: True)
    monkeypatch.setattr(check.scene, "words_of", lambda image: words)
    assert check.bag_open(look)
    words.clear()
    assert not check.bag_open(look)
    monkeypatch.setattr(check.ocr, "ready", lambda: False)
    assert not check.bag_open(look)


def panel(cells: list[tuple[int, int]], pointer: tuple[int, int]) -> bytes:
    """A window of 1280x741 with maps in some cells, and the pointer."""
    image = Image.new("RGB", (1280, 741), (30, 30, 34))
    draw = ImageDraw.Draw(image)
    for x, y in cells:
        draw.ellipse((x - 14, y - 14, x + 14, y + 14), fill="gray")
    x, y = pointer
    draw.polygon(((x, y), (x, y + 24), (x + 16, y + 18)), fill="white")
    output = io.BytesIO()
    image.save(output, "JPEG", quality=85)
    return output.getvalue()


@pytest.mark.parametrize(
    ("before", "after", "at", "unchanged"),
    [
        # Only the pointer went from one place to the other.
        ([(44, 342)], [(44, 342)], (200, 400), True),
        # The map under the pointer is gone.
        ([(44, 342)], [], (44, 342), False),
        # Something else in the same panel changed.
        ([(44, 342)], [(300, 200)], (100, 400), False),
        # The change is in the other panel.
        ([(1000, 400)], [], (100, 400), True),
        # In the world between the panels there is nothing to compare, nor among the flasks and skills.
        ([(44, 342)], [(44, 342)], (640, 400), False),
        ([(44, 342)], [(44, 342)], (100, 700), False),
    ],
)
def test_whether_a_click_changed_its_panel(before, after, at, unchanged) -> None:
    start = (500, 300)
    pointers = [(x / 1280, y / 741) for x, y in (start, at)]
    seen = panel_unchanged(
        panel(before, start), panel(after, at), pointers[1], pointers
    )
    assert seen is unchanged


def test_a_window_of_another_size_is_not_compared() -> None:
    small = Image.new("RGB", (640, 370))
    output = io.BytesIO()
    small.save(output, "JPEG")
    assert not panel_unchanged(panel([], (9, 9)), output.getvalue(), (0.1, 0.5), [])


def test_a_landmark_is_given_in_the_coordinates_of_the_picture(tmp_path) -> None:
    match = Match(Landmark("stash", "仓库", tmp_path, (0.5, 0.5)), (0.5, 0.4), 90)
    assert "- 红框 1：仓库，click 500 400" in hint([match], control.GRID)
    assert "- 红框 1：仓库，click 640 296" in hint([match], (1280, 741))
    # It is no help to a model that may only look.
    assert hint([match]).endswith("- 红框 1：仓库")


@pytest.mark.parametrize(
    ("line", "name", "modifiers", "numbers"),
    [
        ("ctrl+click 59 462 T16", "click", ("ctrl",), [59, 462]),
        ("Ctrl-Click (59, 462)", "click", ("ctrl",), [59, 462]),
        ("ctrl click 59，462", "click", ("ctrl",), [59, 462]),
        ("2. `ctrl+shift+rclick 59 462`", "rclick", ("ctrl", "shift"), [59, 462]),
        ("click T16 59 462", "click", (), [59, 462]),
        ("click 59.6 462.2", "click", (), [59, 462]),
    ],
)
def test_the_ways_to_write_a_click(line: str, name: str, modifiers, numbers) -> None:
    [action], plain = control.parse(line)
    assert (action.name, action.modifiers, plain) == (name, modifiers, "")
    assert control._numbers(action.args, 2) == numbers


@pytest.mark.parametrize("line", ["cmd+click 500 500", "hold cmd", "key ctrl+cmd+q"])
def test_command_is_refused_with_a_click_as_well(tab: MapTab, line: str) -> None:
    [action], _ = control.parse(line)
    with pytest.raises(ValueError, match="禁止"):
        asyncio.run(control.perform(action, FRAME))
    assert not [event for event in tab.events if event["kind"] != "MouseMoved"]


@pytest.mark.parametrize(
    "text", ["Control panel is open.", "doubled it", "ctrl 键按住再点。", "keys"]
)
def test_words_are_not_taken_for_actions(text: str) -> None:
    assert control.parse(text) == ([], text)


def test_done_and_wait_without_a_space_or_with_a_unit() -> None:
    actions, plain = control.parse("done好了，拿到一张。")
    assert (actions[0].name, actions[0].args, plain) == ("done", "好了，拿到一张。", "")
    actions, _ = control.parse("wait 0.1秒")
    started = time.perf_counter()
    asyncio.run(control.perform(actions[0], FRAME))
    assert 0.1 <= time.perf_counter() - started < 0.4


def test_every_action_the_prompt_offers_is_understood() -> None:
    offered = control.prompt().split("每行一个：\n")[1].split("\n坐标")[0].splitlines()
    names = [line.split()[0] for line in offered]
    assert names[0] == "click" and "ctrl+click" in names and names[-1] == "done"
    for name in names:
        assert len(control.parse(f"{name} 1 2 3 4")[0]) == 1, name


def test_the_model_is_reminded_of_what_it_did_and_not_of_its_remarks() -> None:
    [action], _ = control.parse(
        "Ctrl+Click 34 462 [Map]   按住 Ctrl 点击地图格子，把它搬到背包里去 -> 已执行，但画面没有变化"
    )
    assert control.brief(action).startswith("ctrl+click 34 462 [Map]")
    assert "已执行" not in control.brief(action)
