"""The microphone, the recognizer and the voice of the companion, without a Mac."""

from __future__ import annotations

import asyncio
import io
import sys
import wave
from pathlib import Path

import httpx
import pytest
from companion import voice
from companion.voice import (
    Microphone,
    Speaker,
    loudness,
    mandarin_voice,
    only_vocabulary,
    recognize,
)
from gateway import native_client

# A helper as gateway/native_client.py expects it: JSON lines in and out. It sends 10 frames, then breaks once.
HELPER = """#!{python}
import base64, json, pathlib, sys, time
emit = lambda event: print(json.dumps(event), flush=True)
runs = pathlib.Path(__file__).with_suffix(".runs")
runs.write_text(runs.read_text() + "x" if runs.exists() else "x")
for line in sys.stdin:
    request = json.loads(line)
    if request["method"] == "helper.hello":
        emit({{"id": request["id"], "result": {{"protocol": 1}}}})
    elif request["method"] == "capture.start":
        emit({{"method": "capture.started", "params": {{}}}})
        for number in range(10):
            sound = bytes([number]) * 4096
            emit({{"method": "capture.pcm", "params": {{"data": base64.b64encode(sound).decode()}}}})
        if len(runs.read_text()) == 1:
            time.sleep(0.2)
            sys.exit(1)
    elif request["method"] == "capture.stop":
        emit({{"id": "capture", "result": {{"reason": "stopped"}}}})
    elif request["method"] == "helper.shutdown":
        break
"""


def program(path: Path, text: str) -> str:
    path.write_text(text)
    path.chmod(0o755)
    return str(path)


def test_a_microphone_that_is_lost_is_opened_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    helper = program(tmp_path / "helper", HELPER.format(python=sys.executable))
    monkeypatch.setattr(native_client, "NATIVE_CAPTURE_HELPER", helper)
    monkeypatch.setattr(voice, "FIRST_WAIT_SECONDS", 0.05)
    heard: list[bytes] = []
    changes: list[tuple[bool, str]] = []

    async def run() -> None:
        microphone = Microphone(heard.append, lambda *change: changes.append(change))
        task = asyncio.create_task(microphone.keep_open())
        async with asyncio.timeout(10):
            while len(heard) < 20:
                await asyncio.sleep(0.01)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert microphone.process is None

    asyncio.run(run())
    assert heard == [bytes([number]) * 4096 for number in range(10)] * 2
    assert [active for active, _ in changes] == [True, False, True]
    assert "麦克风已断开" in changes[1][1]


def test_sound_that_arrives_after_the_microphone_was_closed_is_dropped() -> None:
    heard: list[bytes] = []

    async def run() -> None:
        microphone = Microphone(heard.append, lambda *change: None)
        await microphone.stop_capture()
        await microphone.send_pcm(b"late")
        microphone.mic_active = True
        await microphone.send_pcm(b"in time")

    asyncio.run(run())
    assert heard == [b"in time"]


def test_a_missing_microphone_is_told_without_the_gateways_advice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(native_client, "NATIVE_CAPTURE_HELPER", None)
    monkeypatch.setattr(native_client.shutil, "which", lambda name: None)
    monkeypatch.setattr(native_client.tempfile, "gettempdir", lambda: "/nonexistent")
    monkeypatch.setattr(native_client.Path, "mkdir", lambda *args, **options: None)
    changes: list[tuple[bool, str]] = []

    async def run() -> None:
        microphone = Microphone(
            lambda pcm: None, lambda *change: changes.append(change)
        )
        await microphone.set_microphone(True)

    asyncio.run(run())
    assert changes == [(False, "未找到原生麦克风组件")]


SAY = """#!{python}
import pathlib, sys, time
log = pathlib.Path({log!r})
text = sys.stdin.read()
with log.open("a") as file: file.write(f"start {{text}}\\n")
time.sleep(0.3)
with log.open("a") as file: file.write(f"end {{text}}\\n")
"""


def test_sentences_are_said_in_turn_until_the_speaker_is_stopped(
    tmp_path: Path,
) -> None:
    log = tmp_path / "said"
    say = program(tmp_path / "say", SAY.format(python=sys.executable, log=str(log)))
    shown: list[str] = []

    async def until(line: str) -> None:
        async with asyncio.timeout(10):
            while not log.exists() or line not in log.read_text().splitlines():
                await asyncio.sleep(0.01)

    async def run() -> None:
        speaker = Speaker([say], shown.append)
        for number in range(1, 5):
            speaker.say(f"-{number}", f"text {number}")
        await until("start -2")
        assert shown == ["text 1", "text 2"] and speaker.busy
        speaker.stop()
        # The next sentence does not wait for the silenced one.
        speaker.say("5")
        await until("end 5")
        await speaker.task
        assert not speaker.busy

    asyncio.run(run())
    assert log.read_text().splitlines() == [
        "start -1",
        "end -1",
        "start -2",
        "start 5",
        "end 5",
    ]
    assert shown == ["text 1", "text 2", "5"]


def test_without_a_voice_the_text_is_still_shown() -> None:
    shown: list[str] = []
    speaker = Speaker([], shown.append)
    speaker.say("能打。", "能打。")
    speaker.say("小心反射。", "能打。小心反射。")
    assert shown == ["能打。", "能打。小心反射。"] and not speaker.busy


@pytest.mark.parametrize(
    ("model", "answer", "text", "has_prompt"),
    [
        ("mlx/Qwen3-ASR-1.7B-8bit", " 这张图能打吗？ ", "这张图能打吗？", True),
        ("Qwen/Qwen3-ASR-1.7B", "神圣石, 混沌石", "", True),
        ("whisper-large", "神圣石", "神圣石", False),
        ("whisper-large", None, "", False),
    ],
)
def test_speech_is_recognized_with_the_games_names(
    model: str, answer: str | None, text: str, has_prompt: bool
) -> None:
    requests: list[bytes] = []

    def serve(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/audio/transcriptions"
        requests.append(request.read())
        return httpx.Response(200, json={"text": answer})

    async def run() -> str:
        async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as http:
            return await recognize(
                http, "http://asr/v1", model, "神圣石, 混沌石", b"\1\2" * 100
            )

    assert asyncio.run(run()) == text
    (body,) = requests
    assert model.encode() in body
    assert ("神圣石, 混沌石".encode() in body) == has_prompt
    sound = body[body.index(b"RIFF") :]
    with wave.open(io.BytesIO(sound)) as file:
        assert (file.getnchannels(), file.getsampwidth(), file.getframerate()) == (
            1,
            2,
            16000,
        )
        assert file.readframes(100) == b"\1\2" * 100


def test_a_question_with_one_name_is_no_echo_of_the_prompt() -> None:
    assert not only_vocabulary("神圣石", "神圣石, 混沌石")
    assert not only_vocabulary("神圣石，值钱吗", "神圣石, 混沌石")
    assert only_vocabulary("神圣石、混沌石。", "神圣石, 混沌石")


def test_loudness_tells_silence_from_speech() -> None:
    assert loudness(b"") == loudness(bytes(4096)) == 0
    assert loudness((1000).to_bytes(2, "little") * 2048) == 1000


VOICES = """\
Alex                en_US    # Most people recognize me by my voice.
Eddy (中文（中国大陆）)   zh_CN    # 你好！我叫Eddy。
Meijia              zh_TW    # 你好，我叫美佳。
{more}Sinji               zh_HK    # 你好！我叫善怡。
"""


@pytest.mark.parametrize(
    ("more", "voice_name"),
    [
        ("", "Eddy (中文（中国大陆）)"),
        ("Tingting            zh_CN    # 你好！我叫婷婷。\n", "Tingting"),
        (
            "Tingting            zh_CN    # 你好！我叫婷婷。\n"
            "Tingting (Enhanced) zh_CN    # 你好！我叫婷婷。\n",
            "Tingting (Enhanced)",
        ),
        (
            "Tingting (Enhanced) zh_CN    # 你好！我叫婷婷。\n"
            "Yue (Premium)       zh_CN    # 你好！我叫月。\n",
            "Yue (Premium)",
        ),
    ],
)
def test_the_best_mandarin_voice_is_chosen(more: str, voice_name: str) -> None:
    assert mandarin_voice(VOICES.format(more=more)) == voice_name


def test_a_mac_without_a_mandarin_voice_keeps_its_own() -> None:
    assert mandarin_voice("Alex   en_US    # Most people recognize me.\n") == ""
