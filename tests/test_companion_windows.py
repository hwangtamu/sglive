"""What is different on Windows: how input is sent, where the log is, and that the player types instead of talking."""

from __future__ import annotations

import asyncio
import importlib
import json
import sys
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from types import ModuleType, SimpleNamespace

import companion
import httpx
import pytest
from companion import app, control, landmarks, log, looks, ocr, play, windows_input
from companion.control import KEY_CODES, MODIFIERS
from gateway.config import Settings
from tests.hideout import GAME, Hideout, eyes
from tests.poe_log import GameLog

pytest.importorskip("numpy")

DESKTOP = (-1920, 0, 4480, 1440)


# ---- Input


@pytest.mark.parametrize(
    "key, scan, extended",
    [
        ("i", 0x17, False),
        ("1", 0x02, False),
        ("enter", 0x1C, False),
        ("space", 0x39, False),
        ("/", 0x35, False),
        ("f10", 0x44, False),
        ("up", 0x48, True),
        ("forwarddelete", 0x53, True),
    ],
)
def test_a_key_is_sent_by_its_place_on_the_keyboard(key, scan, extended) -> None:
    assert windows_input.SCAN_CODES[KEY_CODES[key]] == (scan, extended)


def test_every_key_and_modifier_has_a_place() -> None:
    codes = {KEY_CODES[key] for key in KEY_CODES} | {
        MODIFIERS[name][0]
        for name in MODIFIERS
        if name not in control.FORBIDDEN_MODIFIERS
    }
    forbidden = {KEY_CODES[key] for key in control.FORBIDDEN_KEYS if key in KEY_CODES}
    assert codes - forbidden <= set(windows_input.SCAN_CODES)


def test_the_pointer_gets_to_the_very_pixel() -> None:
    left, top, width, height = DESKTOP
    for x in range(left, left + width, 7):
        across, down = windows_input.placed(x, x % height, DESKTOP)
        # This is how Windows gets from its units back to pixels.
        assert across * width // 65536 + left == x
        assert down * height // 65536 + top == x % height


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[tuple]:
    """What control.py hands to Windows."""
    events: list[tuple] = []

    def heard(name: str) -> Callable:
        return lambda *values: events.append((name, *values))

    names = "key", "text", "mouse", "wheel", "without_input_method"
    hands = SimpleNamespace(**{name: heard(name) for name in names})
    monkeypatch.setattr(control, "WINDOWS", True)
    monkeypatch.setattr(control, "_windows", lambda: hands)
    monkeypatch.setattr(control, "HOVER_S", 0)
    monkeypatch.setattr(control, "HOLD_S", 0)
    return events


def test_input_goes_to_windows(sent: list[tuple]) -> None:
    ctrl = MODIFIERS["ctrl"][0]
    asyncio.run(control.click_at(30, 40, modifiers=("ctrl",)))
    assert [event[:2] for event in sent if event[0] == "key"] == [
        ("key", ctrl),
        ("key", ctrl),
    ]
    steps = [event[1] if event[0] == "mouse" else event[2] for event in sent]
    assert steps == ["Moved", True, "Down", "Up", False]

    sent.clear()
    asyncio.run(control.press_key("i"))
    control.letters_only()
    control.type_text("找 Dump")
    # Down is three notches of the wheel, and never none.
    control.scroll_by(300)
    control.scroll_by(-10)
    assert sent[:3] == [
        ("key", KEY_CODES["i"], True),
        ("key", KEY_CODES["i"], False),
        ("without_input_method",),
    ]
    assert "".join(event[1] for event in sent if event[0] == "text") == "找 Dump"
    assert sent[-2:] == [("wheel", 3), ("wheel", -1)]


def test_what_was_left_down_is_let_go_of(monkeypatch: pytest.MonkeyPatch) -> None:
    down, events = {0xA4, 0x01}, []
    user32 = SimpleNamespace(
        GetAsyncKeyState=lambda number: -32768 if number in down else 0
    )
    monkeypatch.setattr(windows_input, "_user32", lambda: user32)
    monkeypatch.setattr(
        windows_input, "key", lambda code, down: events.append((code, down))
    )
    monkeypatch.setattr(
        windows_input, "_send", lambda sent: events.append(sent[0].mouse.flags)
    )
    assert windows_input.release_left_over() == ["alt", "mouse"]
    # Only these two go up, and nothing goes down.
    assert events == [(MODIFIERS["alt"][0], False), 0x0004]
    down.clear()
    assert windows_input.release_left_over() == [] and len(events) == 2


def test_the_button_stays_down_while_the_character_is_led(sent: list[tuple]) -> None:
    asyncio.run(control.hold_button(30, 40))
    control.lead_to(35, 40)
    control.lead_to(40, 45)
    control.let_go(40, 45)
    assert [event[1:4] for event in sent] == [
        ("Moved", 30, 40),
        ("Down", 30, 40),
        ("Dragged", 35, 40),
        ("Dragged", 40, 45),
        ("Up", 40, 45),
    ]


# ---- The game's log


def test_the_log_is_found_in_every_library_of_steam(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    listed = tmp_path / "steamapps/libraryfolders.vdf"
    listed.parent.mkdir()
    listed.write_text(
        '"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"C:\\\\Program Files (x86)\\\\Steam"\n\t}\n'
        '\t"1"\n\t{\n\t\t"path"\t\t"D:\\\\Games"\n\t\t"label"\t\t""\n\t}\n}\n',
        encoding="utf-8",
    )
    places = [str(place) for place in log.steam_libraries(tmp_path)]
    assert places == [str(tmp_path), r"C:\Program Files (x86)\Steam", r"D:\Games"]

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(log, "steam_folder", lambda: tmp_path)
    logs = log.default_logs()
    assert logs[0] == tmp_path / "steamapps/common/Path of Exile/logs/Client.txt"
    monkeypatch.setattr(log, "steam_folder", lambda: None)
    assert [path.name for path in log.default_logs()] == ["Client.txt"] * 2


# ---- Typing instead of talking


class Box:
    """The captions and the box to type into."""

    hidden = True

    def __init__(self, frame: tuple, typed: Callable[[str], None]) -> None:
        self.typed, self.open = typed, False
        self.shown: list[str] = []
        self.asked = 0

    def place(self, frame: tuple) -> None:
        pass

    def show(self, text: str) -> None:
        self.shown.append(text)

    def ask(self) -> None:
        self.asked += 1
        self.open = not self.open

    def close(self) -> None:
        self.open = False


class Desk(Hideout):
    """The stand-in for the game, with what companion.windows has besides."""

    EXCLUSIVE = "exclusive"

    def without_input_method(self) -> None:
        pass

    def send_key(self, code: int, down: bool) -> None:
        self.CGEventPost("", self.CGEventCreateKeyboardEvent(None, code, down))

    def mouse(self, step: str, x: float, y: float, right: bool) -> None:
        side = "Right" if right else "Left"
        self.CGEventPost("", {"kind": side + "Mouse" + step, "at": (x, y)})

    def __init__(self) -> None:
        super().__init__()
        self.alone, self.reachable, self.why = True, True, ""
        self.key: SimpleNamespace | None = None

    def KeyListener(self, key, pressed, released) -> SimpleNamespace:
        self.key = SimpleNamespace(
            pressed=pressed, released=released, stop=lambda: None
        )
        return self.key

    def main_display(self) -> tuple:
        return 0, 0, 2560, 1440

    def largest_window(self, process: int) -> tuple:
        return 7, (0, 0, 2560, 1440)

    def first(self) -> bool:
        return self.alone

    def exclusive(self) -> bool:
        return False

    def hindrance(self, process: int) -> str:
        return self.why

    def show_app(self, wanted: Callable[[str], bool]) -> int | None:
        assert wanted(GAME[1])
        if not self.reachable:
            return None
        self.front = GAME
        return GAME[0]


class World(SimpleNamespace):
    """A running companion."""

    async def until(self, condition: Callable[[], object], what: str) -> None:
        for _ in range(1000):
            if condition():
                return
            await asyncio.sleep(0.005)
        raise AssertionError(f"waited too long for {what}")

    async def tap(self) -> None:
        self.desk.key.pressed()
        await asyncio.sleep(0.02)
        self.desk.key.released()
        await asyncio.sleep(0.02)

    def play(self, evening: Callable[[], Awaitable[None]]) -> None:
        """Runs the companion for as long as the evening lasts."""

        async def run() -> None:
            running = asyncio.create_task(self.typed.run(self.settings))
            await self.until(lambda: running.done() or self.desk.key, "the start")
            await asyncio.sleep(0.02)
            try:
                await evening()
            finally:
                running.cancel()
                await asyncio.gather(running, return_exceptions=True)
            # Nothing goes on after the end.
            assert asyncio.all_tasks() == {asyncio.current_task()}

        asyncio.run(run())

    @property
    def box(self) -> Box:
        return self.boxes[-1]


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[World]:
    desk = Desk()
    world = World(
        desk=desk, boxes=[], asked=[], reply="done\n好。", pause=0.0, left_over=[]
    )
    overlay = ModuleType("companion.windows_overlay")

    def box(frame: tuple, typed: Callable[[str], None]) -> Box:
        world.boxes.append(Box(frame, typed))
        return world.box

    overlay.Overlay = box
    for name, module in {"windows": desk, "windows_overlay": overlay}.items():
        monkeypatch.setitem(sys.modules, f"companion.{name}", module)
        monkeypatch.setattr(companion, name, module, raising=False)
    monkeypatch.delitem(sys.modules, "companion.typed", raising=False)
    world.typed = importlib.import_module("companion.typed")
    monkeypatch.setattr(world.typed, "listen", lambda write: None)
    monkeypatch.setattr(control, "WINDOWS", True)
    inputs = SimpleNamespace(
        key=desk.send_key,
        mouse=desk.mouse,
        release_left_over=lambda: world.left_over,
        without_input_method=desk.without_input_method,
    )
    monkeypatch.setattr(control, "_windows", lambda: inputs)
    eyes(desk, monkeypatch)
    monkeypatch.setattr(ocr, "ready", lambda: True)
    monkeypatch.setattr(landmarks, "FOLDER", tmp_path / "landmarks")
    monkeypatch.setattr(looks, "FOLDER", tmp_path / "looks")
    monkeypatch.setattr("companion.icons.FOLDER", tmp_path / "icons")
    monkeypatch.setattr(play, "ROUNDS", tmp_path / "rounds.jsonl")
    monkeypatch.setattr(play, "PATIENCE", 0.5)
    monkeypatch.setattr(app, "INJECT_FILE", tmp_path / "input.txt")
    monkeypatch.setattr(world.typed, "DATABASE", tmp_path / "poe1.sqlite3")

    async def serve(request: httpx.Request) -> httpx.Response:
        text = json.loads(await request.aread())["messages"][-1]["content"][-1]["text"]
        world.asked.append(text)
        await asyncio.sleep(world.pause)
        reply = world.reply(text) if callable(world.reply) else world.reply
        data = json.dumps({"choices": [{"delta": {"content": reply}}]})
        return httpx.Response(200, content=f"data: {data}\n\n".encode())

    client = httpx.AsyncClient
    monkeypatch.setattr(
        world.typed.httpx,
        "AsyncClient",
        lambda **options: client(transport=httpx.MockTransport(serve)),
    )
    (tmp_path / "Client.txt").touch()
    world.settings = Settings(
        executor_base_url="http://model/v1",
        executor_model="local",
        companion_control=True,
        companion_log=str(tmp_path / "Client.txt"),
    )
    yield world
    sys.modules.pop("companion.typed", None)


def opens_the_stash(text: str) -> str:
    listed = text[text.rindex("最新画面的清单") :]
    if "开着「STASH」" in listed:
        return "done\n仓库打开了。"
    number = next(
        part.split()[0] for part in listed.split("；") if part.split()[1:2] == ["STASH"]
    )
    return f"click {number} STASH"


def test_what_is_typed_into_the_box_is_done(world: World) -> None:
    world.reply = opens_the_stash

    async def evening() -> None:
        await world.tap()
        assert world.box.open and world.box.asked == 1
        # The box had the keyboard, so that another window was in front of the game.
        world.box.open, world.desk.front = False, (9, "python.exe")
        world.box.typed("打开仓库")
        await world.until(lambda: "仓库打开了。" in world.box.shown, "the answer")
        assert world.desk.stash_open and world.desk.done == ["STASH"]

    world.play(evening)


def test_a_tap_stops_what_is_being_done(world: World) -> None:
    world.pause = 5

    async def evening() -> None:
        world.box.typed("打开仓库")
        await world.until(lambda: world.asked, "the question")
        await world.tap()
        # The box would take the keyboard away from the player, who may need it now.
        assert not world.box.open and "停下来了" in world.box.shown[-1]
        await world.tap()
        assert world.box.open and not world.desk.done

    world.play(evening)


def test_picking_up_goes_on_until_the_end(world: World) -> None:
    async def evening() -> None:
        world.box.typed("自动拾取")
        await world.until(
            lambda: any("自动拾取开了" in text for text in world.box.shown), "the start"
        )
        # The player is at home.
        assert "进了地图才开始捡" in "".join(world.box.shown)
        await asyncio.sleep(0.2)
        assert not world.desk.done and not world.asked

    world.play(evening)


@pytest.mark.parametrize("words", ["停", "停下来！", "取消", "stop"])
def test_a_word_is_enough_to_stop(world: World, words: str) -> None:
    world.pause = 5

    async def evening() -> None:
        world.box.typed("打开仓库")
        await world.until(lambda: world.asked, "the question")
        world.box.typed(words)
        await asyncio.sleep(0.05)
        assert world.box.shown[-1] == "停下来了。"
        assert len(world.asked) == 1 and not world.desk.done

    world.play(evening)


def test_new_words_take_the_place_of_the_old_ones(world: World) -> None:
    world.pause = 0.3

    async def evening() -> None:
        world.box.typed("打开仓库")
        await world.until(lambda: world.asked, "the question")
        world.box.typed("附近有没有地图装置")
        await world.until(lambda: "好。" in world.box.shown, "the answer")
        assert [("打开仓库" in text) for text in world.asked] == [True, False]

    world.play(evening)


def test_the_key_does_nothing_outside_of_the_game(world: World) -> None:
    async def evening() -> None:
        world.desk.front = (9, "chrome.exe")
        await world.tap()
        assert not world.box.asked
        # It went down elsewhere, and the player is back in the game when it comes up.
        world.desk.key.pressed()
        await asyncio.sleep(0.02)
        world.desk.front = GAME
        world.desk.key.released()
        await asyncio.sleep(0.02)
        assert not world.box.asked

    world.play(evening)


def test_nothing_is_done_without_the_game(world: World) -> None:
    async def evening() -> None:
        world.desk.front, world.desk.reachable = (9, "chrome.exe"), False
        world.box.typed("打开仓库")
        await world.until(lambda: "没找到游戏" in world.box.shown[-1], "the advice")
        world.desk.reachable, world.desk.why = True, "管理员"
        world.box.typed("打开仓库")
        await world.until(lambda: world.box.shown[-1] == "管理员", "the advice")
        assert not world.asked and not world.desk.captures

    world.play(evening)


def test_the_player_hears_why_there_is_no_picture(world: World) -> None:
    async def evening() -> None:
        def black(process: int, cursor: bool = True) -> None:
            raise RuntimeError("截到的画面是全黑的")

        world.desk.capture = black
        world.box.typed("打开仓库")
        await world.until(lambda: "全黑" in world.box.shown[-1], "the advice")
        assert not world.asked

    world.play(evening)


def test_one_wish_is_done_from_the_command_line(
    world: World, capsys: pytest.CaptureFixture
) -> None:
    world.reply, world.left_over = opens_the_stash, ["alt"]
    asyncio.run(world.typed.run(world.settings, ["打开仓库"]))
    assert world.desk.stash_open and world.box.shown[-1] == "仓库打开了。"
    assert "上次没松开的键，现在松开了：alt" in capsys.readouterr().out


def test_command_line_follows_the_log_through_a_portal(
    world: World, monkeypatch
) -> None:
    desk = world.desk
    logbook = GameLog(Path(world.settings.companion_log))
    logbook.enter("MapWorldsPit", 42)
    desk.things = {"ELEGANT HIDEOUT": (100, -100)}
    click = desk.click

    def enter(ctrl):
        if desk.target() == "ELEGANT HIDEOUT":
            desk.done.append("portal")
            logbook.hideout()
            desk.things = {"STASH": (-1040, -100), "WAYPOINT": (100, -80)}
        else:
            click(ctrl)

    monkeypatch.setattr(desk, "click", enter)
    asyncio.run(world.typed.run(world.settings, ["打开仓库"]))
    assert desk.done == ["portal", "ground", "STASH"]
    assert desk.stash_open and not desk.held and not world.asked


def test_there_is_only_one_companion(world: World) -> None:
    world.desk.alone = False
    with pytest.raises(RuntimeError, match="已经开着"):
        asyncio.run(world.typed.run(world.settings))
    assert not world.boxes


def test_the_last_logs_are_kept(
    world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys
) -> None:
    monkeypatch.setattr(world.typed, "LOG", tmp_path / "logs/companion.log")
    for number in range(8):
        # Puts the real one back at the end.
        monkeypatch.setattr(sys, "stdout", sys.__stdout__)
        monkeypatch.setattr(sys, "stderr", sys.__stderr__)
        world.typed.keep_log()
        print(f"第 {number} 次")
        sys.stdout.file.close()
    logs = {path.name: path for path in (tmp_path / "logs").iterdir()}
    names = ["companion.log", *(f"companion.{number}.log" for number in range(1, 6))]
    assert sorted(logs) == sorted(names)
    texts = [logs[name].read_text(encoding="utf-8").strip() for name in names]
    assert texts == [f"第 {number} 次" for number in (7, 6, 5, 4, 3, 2)]
