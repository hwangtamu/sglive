"""A held key from the press to the answer, with stand-ins for the game, the recognizer and the model."""

from __future__ import annotations

import asyncio
import io
import json
import wave
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from companion import app, local
from companion import journal as journal_module
from companion.app import Companion, names
from companion.journal import Journal
from companion.pictures import NEAR_SIDE, WHOLE_SIDE, prepare
from companion.voice import Speaker
from gateway.config import Settings
from PIL import Image
from tests.poe_log import GameLog

GAME = (501, "Path of Exile com.GGG.PathOfExile")
FRAME = (0.0, 0.0, 800.0, 500.0)


def sound(number: int) -> bytes:
    """A frame of the microphone that is loud and can be told from the others."""
    return (1000 + number).to_bytes(2, "little") * 2048


SILENCE = bytes(4096)


def jpeg(width: int = 800, height: int = 500) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (width, height), "navy").save(output, "JPEG")
    return output.getvalue()


class Voice(Speaker):
    """Takes its time over each sentence, without a program."""

    def __init__(self, show: Callable[[str], None], seconds: float) -> None:
        super().__init__(["say"], show)
        self.seconds = seconds
        self.said: list[str] = []

    async def _speak(self) -> None:
        while self.waiting:
            sentence, text = self.waiting.pop(0)
            self.show(text)
            self.said.append(sentence)
            await asyncio.sleep(self.seconds)


class Stage:
    """The companion and everything around it."""

    def __init__(self, folder: Path, speech_seconds: float = 0, **options) -> None:
        self.log = GameLog(folder / "Client.txt", datetime(2026, 12, 20, 20))
        self.front = GAME
        self.captures: list[int] = []
        self.capture_error: Exception | None = None
        self.places: list[tuple] = []
        self.shown: list[str] = []
        self.heard: list[bytes] = []
        self.bodies: list[dict] = []
        self.transcript = "这张图能打吗？"
        self.sentences = ["能打。", "小心反射。"]
        self.pause = 0.0
        self.trouble: dict[str, httpx.Response | Exception] = {}
        self.journal = Journal(":memory:")
        self.http = httpx.AsyncClient(transport=httpx.MockTransport(self.serve))
        self.voice = Voice(self.shown.append, speech_seconds)
        settings = Settings(companion_log=str(self.log.path), **options)
        self.companion = Companion(
            settings, self.journal, self.http, self, self.voice, self
        )
        self.companion.now = lambda: self.log.now
        self.companion.read_log()

    # companion.macos
    def front_app(self) -> tuple[int, str]:
        return self.front

    def capture(self, process: int) -> object:
        self.captures.append(process)
        if self.capture_error is not None:
            raise self.capture_error
        return SimpleNamespace(jpeg=jpeg(), pointer=(0.5, 0.5), frame=FRAME)

    # companion.captions
    def place(self, frame: tuple) -> None:
        self.places.append(frame)

    async def serve(self, request: httpx.Request) -> httpx.Response:
        body = await request.aread()
        kind = "asr" if request.url.path.endswith("transcriptions") else "model"
        trouble = self.trouble.pop(kind, None)
        if isinstance(trouble, Exception):
            raise trouble
        if trouble is not None:
            return trouble
        if kind == "asr":
            with wave.open(io.BytesIO(body[body.index(b"RIFF") :])) as file:
                self.heard.append(file.readframes(file.getnframes()))
            return httpx.Response(200, json={"text": self.transcript})
        self.bodies.append(json.loads(body))

        async def stream():
            for sentence in self.sentences:
                delta = {"choices": [{"delta": {"content": sentence}}]}
                yield f"data: {json.dumps(delta)}\n\n".encode()
                await asyncio.sleep(self.pause)

        return httpx.Response(200, content=stream())

    @property
    def facts(self) -> str:
        """The text of the last question to the model."""
        return self.bodies[-1]["messages"][-1]["content"][-1]["text"]

    async def hold(self, *frames: bytes) -> None:
        """Holds the key while the microphone delivers these frames."""
        self.companion.press()
        await asyncio.sleep(2 * app.TAP_SECONDS)
        for frame in frames or (sound(1),):
            self.companion.hear(frame)
        self.companion.release()

    async def ask(self, *frames: bytes) -> None:
        await self.hold(*frames)
        await self.companion.question
        while self.voice.busy:
            await asyncio.sleep(0.001)

    def questions(self, columns: str = "question, answer, status") -> list[tuple]:
        rows = self.journal.db.execute(f"SELECT {columns} FROM questions ORDER BY id")
        return [tuple(row) for row in rows]


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app, "TAP_SECONDS", 0.02)
    monkeypatch.setattr(app, "TAIL_SECONDS", 0.02)


def play(stage: Stage, scene: Callable[[], Awaitable[None]]) -> None:
    async def run() -> None:
        async with asyncio.timeout(20), stage.http:
            await scene()

    asyncio.run(run())


def test_a_held_key_is_one_question_and_one_picture(tmp_path: Path) -> None:
    stage = Stage(tmp_path, companion_announce=False)
    stage.log.enter("MapWorldsPit", 2, name="Pit")
    stage.log.dies("Exile", 10)
    stage.companion.read_log()
    play(stage, stage.ask)
    assert stage.captures == [501]
    assert stage.questions("question, answer, status, picture, run_id") == [
        ("这张图能打吗？", "能打。小心反射。", "answered", 1, 1)
    ]
    assert stage.voice.said == ["能打。", "小心反射。"]
    assert stage.shown == ["在听……", "你：这张图能打吗？", "能打。", "能打。小心反射。"]
    assert "这张图里死了 1 次" in stage.facts and "玩家在 Pit" in stage.facts
    content = stage.bodies[0]["messages"][-1]["content"]
    assert [part["type"] for part in content] == ["image_url", "image_url", "text"]
    assert stage.places == [FRAME]
    ((heard, first),) = stage.questions("heard_ms, first_ms")
    assert 20 <= heard <= first


def test_only_the_sound_of_the_question_is_sent(tmp_path: Path) -> None:
    stage = Stage(tmp_path)

    async def scene() -> None:
        for number in range(10):
            stage.companion.hear(sound(number))
        await stage.hold(sound(20), sound(21))
        # The tail, and then something the companion must not hear.
        stage.companion.hear(sound(22))
        await stage.companion.question
        stage.companion.hear(sound(30))
        await stage.ask(sound(40))

    play(stage, scene)
    # The three frames before the key went down, in which people start to speak, and the held ones with the tail.
    first, second = ([7, 8, 9, 20, 21, 22], [21, 22, 30, 40])
    assert stage.heard == [b"".join(map(sound, first)), b"".join(map(sound, second))]
    assert stage.companion.recording is None


def test_a_tap_only_silences(tmp_path: Path) -> None:
    stage = Stage(tmp_path, speech_seconds=5)

    async def scene() -> None:
        stage.voice.say("一段很长的话。")
        await asyncio.sleep(0.01)
        stage.companion.press()
        assert not stage.voice.busy
        stage.companion.release()
        await stage.companion.question

    play(stage, scene)
    assert stage.captures == [] and stage.heard == [] and stage.questions() == []
    assert stage.companion.recording is None


def test_the_key_does_nothing_in_another_app(tmp_path: Path) -> None:
    stage = Stage(tmp_path)
    stage.front = (77, "Safari com.apple.Safari")
    play(stage, stage.ask)
    assert stage.captures == [] and stage.heard == [] and stage.questions() == []
    assert stage.shown == [] and stage.companion.recording is None


def test_the_name_of_the_app_can_be_changed(tmp_path: Path) -> None:
    stage = Stage(tmp_path, companion_apps="Path of Exile， GeForce NOW")
    stage.front = (77, "GeForceNOW com.nvidia.gfnpc.mall")
    play(stage, stage.ask)
    assert stage.captures == [77]


def test_a_new_question_interrupts_the_answer(tmp_path: Path) -> None:
    stage = Stage(tmp_path, speech_seconds=0.05)
    stage.pause = 0.2

    async def scene() -> None:
        await stage.hold()
        while not stage.voice.said:
            await asyncio.sleep(0.001)
        # What the companion was saying is still in the microphone.
        stage.companion.hear(sound(99))
        stage.transcript, stage.sentences = "那这张呢？", ["换图。"]
        await stage.ask(sound(2))

    play(stage, scene)
    assert stage.voice.said == ["能打。", "换图。"]
    assert stage.questions() == [
        ("这张图能打吗？", "能打。", "interrupted"),
        ("那这张呢？", "换图。", "answered"),
    ]
    assert stage.heard[1] == sound(2)
    assert len(stage.captures) == 2


def test_the_model_is_reminded_of_the_last_answers(tmp_path: Path) -> None:
    stage = Stage(tmp_path)

    async def scene() -> None:
        await stage.ask()
        stage.log.now += timedelta(minutes=9)
        await stage.ask()
        stage.log.now += timedelta(minutes=2)
        await stage.ask()

    play(stage, scene)
    assert [len(body["messages"]) for body in stage.bodies] == [2, 4, 4]


@pytest.mark.parametrize("frames", [(SILENCE,), ()])
def test_a_silent_microphone_is_told(tmp_path: Path, frames: tuple) -> None:
    stage = Stage(tmp_path)

    async def scene() -> None:
        stage.companion.press()
        await asyncio.sleep(2 * app.TAP_SECONDS)
        for frame in frames:
            stage.companion.hear(frame)
        stage.companion.release()
        await stage.companion.question
        await stage.voice.task

    play(stage, scene)
    assert stage.voice.said == ["没听到声音，请检查麦克风。"]
    assert stage.heard == [] and stage.questions() == [("", "", "unheard")]


def test_words_that_were_not_understood_are_asked_for_again(tmp_path: Path) -> None:
    stage = Stage(tmp_path)
    stage.transcript = ""
    play(stage, stage.ask)
    assert stage.voice.said == ["没听清，请按住再说一次。"]
    assert stage.bodies == [] and stage.questions() == [("", "", "unheard")]


@pytest.mark.parametrize(
    ("kind", "trouble", "told"),
    [
        ("asr", httpx.ConnectError("refused"), "语音识别出错了，这次没能回答。"),
        ("model", httpx.Response(500), "模型出错了，这次没能回答。"),
        ("model", httpx.Response(200, text=""), "模型出错了，这次没能回答。"),
    ],
)
def test_after_an_error_the_next_question_is_answered(
    tmp_path: Path, kind: str, trouble: httpx.Response | Exception, told: str
) -> None:
    stage = Stage(tmp_path)
    stage.trouble[kind] = trouble

    async def scene() -> None:
        await stage.ask()
        await stage.ask()

    play(stage, scene)
    assert stage.voice.said == [told, "能打。", "小心反射。"]
    assert [status for (status,) in stage.questions("status")] == ["failed", "answered"]


def test_a_model_that_hangs_is_given_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app, "ANSWER_SECONDS", 0.2)
    stage = Stage(tmp_path)
    stage.pause = 60
    play(stage, stage.ask)
    assert stage.voice.said == ["能打。", "模型出错了，这次没能回答。"]
    assert stage.questions() == [("这张图能打吗？", "能打。", "failed")]


def test_without_a_picture_the_question_is_still_answered(tmp_path: Path) -> None:
    stage = Stage(tmp_path)
    stage.capture_error = RuntimeError("declined")
    play(stage, stage.ask)
    assert stage.questions("status, picture") == [("answered", 0)]
    assert "没截到" in stage.facts
    assert len(stage.bodies[0]["messages"][-1]["content"]) == 1


def test_a_key_that_never_comes_up_ends_the_question(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app, "LONGEST_HOLD_SECONDS", 0.1)
    stage = Stage(tmp_path)

    async def scene() -> None:
        stage.companion.press()
        stage.companion.hear(sound(1))
        await stage.companion.question

    play(stage, scene)
    assert stage.questions("status") == [("answered",)]


def test_new_maps_are_counted_aloud(tmp_path: Path) -> None:
    stage = Stage(tmp_path)

    async def scene() -> None:
        stage.log.enter("MapWorldsPit", 2, name="Pit")
        stage.companion.read_log()
        stage.log.dies("Exile", 10)
        stage.log.hideout(60)
        stage.log.enter("MapWorldsShapersRealm", 3, 60, level=84)
        stage.log.hideout(60)
        stage.companion.read_log()
        stage.log.enter("MapWorldsPit", 4, 60, name="Pit")
        stage.companion.read_log()
        # A portal back into the same map is no new one.
        stage.log.hideout(60)
        stage.log.enter("MapWorldsPit", 4, 60, name="Pit")
        stage.companion.read_log()
        while stage.voice.busy:
            await asyncio.sleep(0.001)

    play(stage, scene)
    assert stage.voice.said == [
        "第 1 张，Pit。",
        "第 2 张，Pit。以前打过 1 次，死过 1 次。",
    ]


def test_a_new_map_does_not_talk_over_a_question(tmp_path: Path) -> None:
    stage = Stage(tmp_path)

    async def scene() -> None:
        stage.companion.press()
        stage.log.enter("MapWorldsPit", 2, name="Pit")
        stage.companion.read_log()
        stage.companion.release()
        await stage.companion.question
        assert not stage.voice.busy

    play(stage, scene)
    assert stage.voice.said == []


def test_counting_aloud_can_be_switched_off(tmp_path: Path) -> None:
    stage = Stage(tmp_path, companion_announce=False)
    stage.log.enter("MapWorldsPit", 2, name="Pit")
    stage.companion.read_log()
    assert stage.voice.said == [] and len(stage.journal.session()) == 1


def test_what_the_log_already_held_is_taken_in_silently(tmp_path: Path) -> None:
    log = GameLog(tmp_path / "Client.txt", datetime(2026, 12, 20, 19))
    log.enter("MapWorldsPit", 2, name="Pit")
    stage = Stage(tmp_path)
    assert len(stage.journal.session()) == 1 and stage.voice.said == []


def test_a_log_that_appears_later_is_found(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stage = Stage(tmp_path)
    stage.companion.log = None
    text = stage.log.path.read_bytes()
    stage.log.path.unlink()
    for _ in range(3):
        stage.companion.read_log()
    assert capsys.readouterr().out.count("找不到 Client.txt") == 1
    stage.log.path.write_bytes(text)
    stage.companion.read_log()
    assert stage.companion.log == stage.log.path


def test_a_log_at_an_unusual_place_is_asked_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    stage = Stage(tmp_path)
    companion, asked = stage.companion, []
    companion.settings = companion.settings.model_copy(update={"companion_log": ""})
    companion.log, stage.front = None, (7, "Finder com.apple.finder")
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setattr(app, "POLL_SECONDS", 0.001)
    monkeypatch.setattr(app, "ASK_SECONDS", 0.05)
    # The log goes far back, and is not taken in at once.
    monkeypatch.setattr(journal_module, "BLOCK_BYTES", 500)
    for seed in range(5):
        stage.log.enter("MapWorldsDunes", 10 + seed, 60, name="Dunes")
        stage.log.hideout(60)
    parts, catch_up = [], stage.journal.catch_up

    def log_of(process: int) -> Path | None:
        """The game opens its log a little after its window."""
        asked.append(process)
        return stage.log.path if len(asked) == 3 else None

    def part(path: Path) -> bool:
        parts.append(turns[0])
        return catch_up(path)

    monkeypatch.setattr(app, "log_of", log_of)
    monkeypatch.setattr(stage.journal, "catch_up", part)
    turns = [0]

    async def others() -> None:
        while True:
            turns[0] += 1
            await asyncio.sleep(0)

    async def scene() -> None:
        tasks = [asyncio.create_task(companion.follow_log())]
        await asyncio.sleep(0.1)
        assert not asked
        stage.front = GAME
        tasks.append(asyncio.create_task(others()))
        while companion.log is None:
            await asyncio.sleep(0.001)
        # A map that is entered from now on is told.
        stage.log.enter("MapWorldsPit", 2, 60, name="Pit")
        await asyncio.sleep(0.1)
        for task in tasks:
            task.cancel()

    asyncio.run(asyncio.wait_for(scene(), 10))
    assert companion.log == stage.log.path and asked == [GAME[0]] * 3
    # Everything else had its turn between two parts, such as the key.
    assert len(set(parts)) == len(parts) > 3
    said = capsys.readouterr().out
    assert said.count("等游戏写日志") == said.count("也没有开着它") == 1
    assert stage.voice.said == ["第 6 张，Pit。"]


def test_the_pictures_can_be_kept(tmp_path: Path) -> None:
    stage = Stage(tmp_path, dump_dir=str(tmp_path / "shots"))
    play(stage, stage.ask)
    kept = sorted((tmp_path / "shots").iterdir())
    assert [path.stem.split("-")[-1] for path in kept] == ["near", "whole"]


@pytest.mark.parametrize(
    ("size", "pointer", "corner"),
    [
        ((2560, 1600), (0.5, 0.5), (704, 320)),
        ((2560, 1600), (0.0, 0.0), (0, 0)),
        ((2560, 1600), (1.0, 1.0), (1408, 640)),
        # The pointer can be on another display.
        ((2560, 1600), (-3.0, 5.0), (0, 640)),
        ((640, 400), (0.5, 0.5), (176, 80)),
    ],
)
def test_the_part_around_the_pointer_keeps_its_pixels(
    size: tuple[int, int], pointer: tuple[float, float], corner: tuple[int, int]
) -> None:
    # Red tells the column and green the row, in steps the JPEG keeps.
    width, height = size
    image = Image.merge(
        "RGB",
        [
            Image.linear_gradient("L").rotate(90).resize(size),
            Image.linear_gradient("L").resize(size),
            Image.new("L", size),
        ],
    )
    output = io.BytesIO()
    image.save(output, "PNG")
    shot = prepare(output.getvalue(), pointer)
    whole, near = (Image.open(io.BytesIO(part)) for part in shot)
    assert max(whole.size) == min(WHOLE_SIDE, width)
    assert near.size == (round(width * 0.45), round(height * 0.6))
    red, green, _ = near.getpixel((0, 0))
    assert red / 255 * width == pytest.approx(corner[0], abs=width * 0.02)
    assert green / 255 * height == pytest.approx(corner[1], abs=height * 0.02)


def test_a_very_large_screen_is_made_smaller() -> None:
    shot = prepare(jpeg(5120, 2880), (0.5, 0.5))
    sizes = [Image.open(io.BytesIO(part)).size for part in shot]
    assert sizes == [
        (WHOLE_SIDE, round(WHOLE_SIDE * 2880 / 5120)),
        (NEAR_SIDE, round(NEAR_SIDE * 1728 / 2304)),
    ]


def test_names_are_separated_by_either_comma() -> None:
    assert names(" Exile，Exile_Two, ,Third ") == ["Exile", "Exile_Two", "Third"]
    assert names("") == []


def test_the_model_is_only_there_outside_of_maps(tmp_path: Path, monkeypatch) -> None:
    stage = Stage(
        tmp_path,
        companion_announce=False,
        companion_model_start="start",
        companion_model_stop="stop",
    )
    companion, ran, up = stage.companion, [], [True]
    serve = stage.serve

    async def maybe(request: httpx.Request) -> httpx.Response:
        if not up[0] and not request.url.path.endswith("transcriptions"):
            raise httpx.ConnectError("nobody there")
        return httpx.Response(200) if request.method == "GET" else await serve(request)

    async def run(script: str) -> SimpleNamespace:
        ran.append(script)
        up[0] = script == "start"
        return SimpleNamespace(wait=lambda: asyncio.sleep(0))

    http = httpx.AsyncClient(transport=httpx.MockTransport(maybe))
    companion.http = companion.adviser.http = companion.local.http = http
    companion.local.run = run
    monkeypatch.setattr(app, "POLL_SECONDS", 0.01)

    async def until(script: str) -> None:
        while ran[-1:] != [script]:
            await asyncio.sleep(0.01)

    async def scene() -> None:
        following = asyncio.create_task(companion.follow_log())
        await asyncio.sleep(0.05)
        stage.log.enter("MapWorldsPit", 2, name="Pit")
        await until("stop")
        await stage.ask()
        assert stage.voice.said == [local.ASLEEP] and ran == ["stop"]
        stage.log.enter("HideoutFelled", 3, name="Felled Hideout")
        await asyncio.sleep(0.05)
        await stage.ask()
        assert ran == ["stop", "start"] and stage.voice.said[1:] == stage.sentences
        following.cancel()

    play(stage, scene)
