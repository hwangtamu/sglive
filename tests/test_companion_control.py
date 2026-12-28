"""The companion's mouse and keyboard actions, and the screenshot-and-action loop."""

from __future__ import annotations

import asyncio
import io
import json
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from companion import control, landmarks
from companion.app import Companion
from companion.journal import Journal, Question
from gateway.config import Settings
from PIL import Image

FRAME = (100.0, 200.0, 800.0, 600.0)


@pytest.fixture(autouse=True)
def isolate_landmarks(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(landmarks, "FOLDER", tmp_path / "landmarks")


GAME = (501, "Path of Exile com.GGG.PathOfExile")
LOUD = (1500).to_bytes(2, "little") * 2048


def jpeg() -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (800, 600), "navy").save(output, "JPEG")
    return output.getvalue()


def test_a_plain_answer_has_no_actions() -> None:
    actions, plain = control.parse("能打，小心反射。\n第二句。")
    assert actions == [] and plain == "能打，小心反射。\n第二句。"


def test_action_lines_are_separated_from_prose() -> None:
    actions, plain = control.parse(
        "click 500 500 Portal\nkey space\nwait 0.5\ndone 传送门打开了。"
    )
    assert [(action.name, action.args) for action in actions] == [
        ("click", "500 500 Portal"),
        ("key", "space"),
        ("wait", "0.5"),
        ("done", "传送门打开了。"),
    ]
    assert plain == ""


def test_perform_maps_points_and_calls_the_controls(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple] = []

    async def press_key(combo: str) -> None:
        calls.append(("key", combo))

    def key_down(combo: str) -> None:
        calls.append(("down", combo))

    def key_up(combo: str) -> None:
        calls.append(("up", combo))

    def type_text(text: str) -> None:
        calls.append(("type", text))

    def move_pointer(x: float, y: float) -> None:
        calls.append(("move", x, y))

    def scroll_by(dy: int) -> None:
        calls.append(("scroll", dy))

    async def click_at(x: float, y: float, *, right, double, modifiers, flags) -> None:
        calls.append(("click", x, y, right, double, *modifiers))

    async def drag_to(x1: float, y1: float, x2: float, y2: float) -> None:
        calls.append(("drag", x1, y1, x2, y2))

    for name, function in {
        "press_key": press_key,
        "key_down": key_down,
        "key_up": key_up,
        "type_text": type_text,
        "move_pointer": move_pointer,
        "scroll_by": scroll_by,
        "click_at": click_at,
        "drag_to": drag_to,
    }.items():
        monkeypatch.setattr(control, name, function)

    async def run() -> None:
        for line in (
            "key space",
            "hold d",
            "release d",
            "type stash",
            "move 500 500",
            "click 500 500 Enemy",
            "rclick 500 500 Ground",
            "double 500 500 Item",
            "ctrl+click 500 500 Item",
            "drag 250 750 750 250 Map",
            "scroll 3",
            "wait 0",
        ):
            actions, _ = control.parse(line)
            assert await control.perform(actions[0], FRAME) is None
        actions, _ = control.parse("done 好了。")
        assert await control.perform(actions[0], FRAME) == "好了。"

    asyncio.run(run())
    assert calls == [
        ("key", "space"),
        ("down", "d"),
        ("up", "d"),
        ("type", "stash"),
        ("move", 500.0, 500.0),
        ("click", 500.0, 500.0, False, False),
        ("click", 500.0, 500.0, True, False),
        ("click", 500.0, 500.0, False, True),
        ("click", 500.0, 500.0, False, False, "ctrl"),
        ("drag", 300.0, 650.0, 700.0, 350.0),
        ("scroll", 3),
    ]


def test_a_point_outside_the_window_is_refused() -> None:
    with pytest.raises(ValueError):
        control.point(1001, 0, FRAME)
    actions, _ = control.parse("click 1001 0 Item")
    with pytest.raises(ValueError):
        asyncio.run(control.perform(actions[0], FRAME))


@dataclass
class Speaker:
    busy: bool = False
    said: list[str] | None = None
    shown: list[str] | None = None

    def __post_init__(self) -> None:
        self.said = []
        self.shown = []

    def say(self, sentence: str, text: str) -> None:
        self.said.append(sentence)

    def stop(self) -> None:
        self.busy = False

    def show(self, text: str) -> None:
        self.shown.append(text)


class Desktop:
    def __init__(self) -> None:
        self.captures: list[int] = []

    def front_app(self) -> tuple[int, str]:
        return GAME

    def capture(self, process: int) -> SimpleNamespace:
        self.captures.append(process)
        return SimpleNamespace(jpeg=jpeg(), pointer=(0.5, 0.5), frame=FRAME)


class Model:
    def __init__(self, replies: list[str], transcript: str = "帮我打开传送门") -> None:
        self.replies = list(replies)
        self.transcript = transcript
        self.questions: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("transcriptions"):
            return httpx.Response(200, json={"text": self.transcript})
        body = json.loads(request.read())
        self.questions.append(body)

        async def stream():
            text = self.replies.pop(0)
            for part in (text[: max(1, len(text) // 2)], text[max(1, len(text) // 2) :]):
                data = {"choices": [{"delta": {"content": part}}]}
                yield f"data: {json.dumps(data)}\n\n".encode()

        return httpx.Response(200, content=stream())


def make_companion(
    tmp_path: Path, model: Model, *, control_on: bool = True
) -> tuple[Companion, Desktop, Speaker]:
    settings = Settings(
        executor_base_url="http://model/v1",
        executor_model="model",
        asr_base_url="http://model/v1",
        asr_model="asr",
        companion_log=str(tmp_path / "Client.txt"),
        companion_control=control_on,
        companion_max_steps=4,
        companion_speech=False,
    )
    desktop, speaker = Desktop(), Speaker()
    journal = Journal(":memory:")
    http = httpx.AsyncClient(transport=httpx.MockTransport(model))
    companion = Companion(settings, journal, http, desktop, speaker, None)
    return companion, desktop, speaker


def run_answer(companion: Companion, model: Model) -> Question:
    async def run() -> Question:
        question = Question(datetime.now())
        look = asyncio.create_task(companion.look(GAME[0]))
        await companion.answer(question, [LOUD], look, time.perf_counter(), GAME[0])
        await companion.http.aclose()
        return question

    return asyncio.run(run())


def test_actions_run_and_a_second_screenshot_follows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(control, "SETTLE_SECONDS", 0.01)
    calls: list[tuple] = []

    async def press_key(combo: str) -> None:
        calls.append(("key", combo))

    async def click_at(x: float, y: float, *, right, double, modifiers, flags) -> None:
        calls.append(("click", x, y, right, double))

    monkeypatch.setattr(control, "press_key", press_key)

    monkeypatch.setattr(control, "click_at", click_at)
    model = Model(["click 500 500 Portal\nkey space\n", "done 传送门打开了。"])
    companion, desktop, speaker = make_companion(tmp_path, model)
    question = run_answer(companion, model)
    assert calls == [
        ("click", 500.0, 500.0, False, False),
        ("key", "space"),
    ]
    assert desktop.captures == [501, 501]
    assert len(model.questions) == 2
    assert "第 1 轮：做了 click 500 500 Portal；做了 key space\n" in (
        model.questions[1]["messages"][-1]["content"][-1]["text"]
    )
    assert speaker.said == ["传送门打开了。"]
    assert question.status == "answered" and question.answer == "传送门打开了。"


def test_a_question_without_actions_just_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    called = []

    async def press_key(combo: str) -> None:
        called.append(combo)

    monkeypatch.setattr(control, "press_key", press_key)
    model = Model(["能打，小心反射。"])
    companion, desktop, speaker = make_companion(tmp_path, model)
    question = run_answer(companion, model)
    assert called == [] and desktop.captures == [501]
    assert speaker.said == ["能打，小心反射。"]
    assert question.status == "answered"


def test_without_control_the_actions_are_not_offered(tmp_path: Path) -> None:
    model = Model(["能打。"])
    companion, _, speaker = make_companion(tmp_path, model, control_on=False)
    run_answer(companion, model)
    system = model.questions[0]["messages"][0]["content"]
    assert "不能替玩家操作" in system and "动作行" not in system
    assert speaker.said == ["能打。"]


def test_numbered_and_fenced_action_lines_are_still_actions() -> None:
    actions, plain = control.parse(
        "```\n1. click 500 500 Stash\n- `key h`\n```\ndone 好了。"
    )
    assert [(action.name, action.args) for action in actions] == [
        ("click", "500 500 Stash"),
        ("key", "h"),
        ("done", "好了。"),
    ]


def test_what_is_said_at_the_end_has_no_leading_comma() -> None:
    for text in ("done，窗口都关了。", "done: 窗口都关了。", "done 窗口都关了。"):
        assert control.parse(text)[0][0].args == "窗口都关了。"


def test_done_written_with_actions_waits_for_a_fresh_screenshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(control, "SETTLE_SECONDS", 0.01)
    calls = []

    async def press_key(combo: str) -> None:
        calls.append(combo)

    monkeypatch.setattr(control, "press_key", press_key)
    model = Model(["key space\ndone 打开了。\n", "done 这次真的打开了。"])
    companion, desktop, speaker = make_companion(tmp_path, model)
    question = run_answer(companion, model)
    assert calls == ["space"]
    assert desktop.captures == [501, 501]
    assert len(model.questions) == 2
    assert speaker.said == ["这次真的打开了。"]
    assert question.answer == "这次真的打开了。"


@pytest.mark.parametrize("line", ["key escape", "key esc", "key cmd+q", "key command+w"])
def test_dangerous_keys_are_refused(line: str) -> None:
    actions, _ = control.parse(line)
    with pytest.raises(ValueError):
        asyncio.run(control.perform(actions[0], FRAME))


def test_clicks_near_the_title_bar_are_refused() -> None:
    for line in ("click 500 20", "rclick 500 69", "drag 500 500 500 10"):
        actions, _ = control.parse(line)
        with pytest.raises(ValueError):
            asyncio.run(control.perform(actions[0], FRAME))


def test_control_stops_when_the_game_is_no_longer_in_front(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    called = []

    async def press_key(combo: str) -> None:
        called.append(combo)

    monkeypatch.setattr(control, "press_key", press_key)
    model = Model(["key space\n"])
    companion, desktop, speaker = make_companion(tmp_path, model)
    desktop.front_app = lambda: (999, "Terminal com.apple.Terminal")
    question = run_answer(companion, model)
    assert called == []
    assert question.status == "answered"
    assert question.answer == "游戏不在前台或窗口已关闭，已停止操作。"


@pytest.mark.parametrize("control_on", [True, False])
def test_remember_command_saves_the_hovered_crop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, control_on: bool
) -> None:
    pytest.importorskip("cv2")
    noise = io.BytesIO()
    Image.effect_noise((160, 120), 90).resize((800, 600)).save(noise, "PNG")
    model = Model([], transcript="记住这个是仓库")
    companion, desktop, speaker = make_companion(tmp_path, model, control_on=control_on)
    monkeypatch.setattr(
        desktop,
        "capture",
        lambda process: SimpleNamespace(
            jpeg=noise.getvalue(), pointer=(0.5, 0.5), frame=FRAME
        ),
    )
    question = run_answer(companion, model)
    assert (tmp_path / "landmarks" / "stash.png").exists()
    assert (tmp_path / "landmarks" / "stash.json").exists()
    assert model.questions == []
    assert speaker.said == ["记住了，这是仓库。"]
    assert question.status == "answered"


def test_a_remember_command_of_no_use_is_told(tmp_path: Path) -> None:
    pytest.importorskip("cv2")
    model = Model([], transcript="记住这个是仓库")
    companion, _, speaker = make_companion(tmp_path, model)
    question = run_answer(companion, model)
    assert speaker.said == [question.answer] and "太平了" in question.answer
    assert question.status == "answered" and model.questions == []
    assert not (tmp_path / "landmarks").exists()
