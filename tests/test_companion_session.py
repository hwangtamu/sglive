"""An evening of maps with the whole companion: its own processes, servers, database and a log written live.

Only the Mac is missing: the key, the picture and the overlay are stand-ins, and say is a small program.
"""

from __future__ import annotations

import ast
import asyncio
import importlib
import io
import json
import re
import subprocess
import sys
import threading
import time
import types
import wave
from collections.abc import Awaitable, Callable, Iterator
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import companion
import pytest
from companion import app, captions
from companion.journal import Journal
from companion.report import report
from gateway import native_client
from gateway.bar import Bar
from gateway.config import Settings
from PIL import Image
from tests.poe_log import GameLog

ROOT = Path(__file__).resolve().parents[1]
ASKED = "这次刷到第几张了？"
READY = "副驾驶就绪。"

# A microphone that is never silent, with frames ten times as fast as a real one.
MICROPHONE = """#!{python}
import base64, json, sys, threading, time
emit = lambda event: print(json.dumps(event), flush=True)
sound = base64.b64encode((1500).to_bytes(2, "little") * 2048).decode()
def talk():
    while True:
        emit({{"method": "capture.pcm", "params": {{"data": sound}}}})
        time.sleep(0.0128)
for line in sys.stdin:
    request = json.loads(line)
    if request["method"] == "helper.hello":
        emit({{"id": request["id"], "result": {{"protocol": 1}}}})
    elif request["method"] == "capture.start":
        emit({{"method": "capture.started", "params": {{}}}})
        threading.Thread(target=talk, daemon=True).start()
    elif request["method"] == "capture.stop":
        emit({{"id": "capture", "result": {{"reason": "stopped"}}}})
    elif request["method"] == "helper.shutdown":
        break
"""

SAY = """#!{python}
import pathlib, sys, time
if sys.argv[1:] == ["-v", "?"]:
    print("Tingting            zh_CN    # 你好！我叫婷婷。")
    sys.exit()
assert sys.argv[1:] == ["-v", "Tingting"], sys.argv
text = sys.stdin.read()
with pathlib.Path({said!r}).open("a") as file:
    file.write(text + "\\n")
time.sleep(0.01)
"""


class Services(ThreadingHTTPServer):
    """The recognizer and the model. The model answers with the number of the map that it was told."""

    daemon_threads = True

    def __init__(self) -> None:
        self.sounds: list[float] = []
        self.pictures: list[int] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers["content-length"]))
                if self.path == "/v1/audio/transcriptions":
                    with wave.open(io.BytesIO(body[body.index(b"RIFF") :])) as file:
                        outer.sounds.append(file.getnframes() / file.getframerate())
                    return self.reply("application/json", json.dumps({"text": ASKED}))
                content = json.loads(body)["messages"][-1]["content"]
                outer.pictures.append(
                    sum(part["type"] == "image_url" for part in content)
                )
                question = content[-1]["text"]
                if "数字" in question:
                    answer = "是 731 和 482。"
                elif found := re.search(r"第 (\d+) 张图，共死 (\d+) 次", question):
                    answer = f"第 {found[1]} 张，死了 {found[2]} 次。"
                else:
                    answer = "一片海滩。"
                lines = [
                    f"data: {json.dumps({'choices': [{'delta': {'content': part}}]})}\n\n"
                    for part in re.findall(".{1,3}", answer)
                ]
                return self.reply("text/event-stream", "".join(lines))

            def reply(self, kind: str, text: str) -> None:
                self.send_response(200)
                self.send_header("content-type", kind)
                self.end_headers()
                self.wfile.write(text.encode())

            def log_message(self, *arguments: object) -> None:
                pass

        super().__init__(("127.0.0.1", 0), Handler)


class World:
    """The Mac around the companion, with the game in front."""

    def __init__(self, folder: Path, services: Services) -> None:
        self.folder, self.services = folder, services
        # The evening takes 55 minutes in the game and a few seconds here.
        start = datetime.now().replace(microsecond=0) - timedelta(minutes=55)
        self.log = GameLog(folder / "Client.txt", start)
        self.said = folder / "said"
        self.shown: list[str] = []
        self.captures = 0
        self.listeners: list[object] = []
        url = f"http://127.0.0.1:{services.server_port}/v1"
        self.settings = Settings(
            executor_base_url=url,
            asr_base_url=url,
            asr_model="Qwen3-ASR",
            companion_log=str(self.log.path),
        )
        self.macos = types.ModuleType("companion.macos")
        self.macos.missing_permissions = lambda key: []
        self.macos.main_display = lambda: (0, 0, 1728, 1117)
        self.macos.front_app = lambda: (501, "Path of Exile com.GGG.PathOfExile")
        self.macos.capture = self.capture
        world = self

        class KeyListener:
            def __init__(self, key, pressed, released) -> None:
                self.pressed, self.released = pressed, released
                world.listeners.append(self)

            def stop(self) -> None:
                world.listeners.remove(self)

        self.macos.KeyListener = KeyListener

    def capture(self, process: int) -> types.SimpleNamespace:
        assert process == 501
        self.captures += 1
        output = io.BytesIO()
        Image.new("RGB", (1728, 1117), "navy").save(output, "JPEG")
        return types.SimpleNamespace(
            jpeg=output.getvalue(), pointer=(0.5, 0.5), frame=(0, 0, 1728, 1117)
        )

    async def hold(self, seconds: float) -> None:
        """The key, from the thread of its listener."""
        (listener,) = self.listeners
        await asyncio.to_thread(listener.pressed)
        await asyncio.sleep(seconds)
        await asyncio.to_thread(listener.released)

    def sentences(self) -> list[str]:
        return self.said.read_text().splitlines() if self.said.exists() else []


def program(path: Path, text: str) -> Path:
    path.write_text(text)
    path.chmod(0o755)
    return path


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    services = Services()
    threading.Thread(target=services.serve_forever, daemon=True).start()
    world = World(tmp_path, services)
    helper = program(tmp_path / "microphone", MICROPHONE.format(python=sys.executable))
    tools = tmp_path / "bin"
    tools.mkdir()
    program(tools / "say", SAY.format(python=sys.executable, said=str(world.said)))
    monkeypatch.setenv("PATH", str(tools), prepend=":")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr(native_client, "NATIVE_CAPTURE_HELPER", str(helper))
    monkeypatch.setitem(sys.modules, "companion.macos", world.macos)
    monkeypatch.setattr(companion, "macos", world.macos, raising=False)
    monkeypatch.setattr(app, "DATABASE", tmp_path / "data" / "poe1.sqlite3")
    monkeypatch.setattr(app, "TAP_SECONDS", 0.05)
    monkeypatch.setattr(app, "TAIL_SECONDS", 0.03)
    monkeypatch.setattr(app, "POLL_SECONDS", 0.02)
    # The program of the overlay needs a Mac; this one writes down what it is sent.
    drawn = tmp_path / "drawn"

    def draw(arguments: list[str], **options: object) -> subprocess.Popen:
        assert arguments[1:] == ["-m", "gateway.bar_macos", "--controls"]
        code = "import sys, shutil; shutil.copyfileobj(sys.stdin.buffer, open(sys.argv[1], 'wb'))"
        return subprocess.Popen([sys.executable, "-c", code, str(drawn)], **options)

    stand_in = types.SimpleNamespace(
        Popen=draw, PIPE=subprocess.PIPE, DEVNULL=subprocess.DEVNULL
    )
    monkeypatch.setattr(captions, "subprocess", stand_in)
    yield world
    services.shutdown()
    services.server_close()


async def until(condition: Callable[[], object], what: str) -> None:
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline, f"waited too long for {what}"
        await asyncio.sleep(0.005)


async def play(world: World, evening: Callable[[], Awaitable[None]]) -> None:
    """Runs the companion for as long as the evening lasts."""
    ready = world.sentences().count(READY)
    running = asyncio.create_task(app.run(world.settings))
    try:
        await until(
            lambda: running.done() or world.sentences().count(READY) > ready,
            "the start",
        )
        if running.done():
            running.result()
        await evening()
    finally:
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)
    assert running.cancelled() and world.listeners == []


def test_twenty_maps_with_a_question_in_each(world: World) -> None:
    log = world.log
    deaths = 0

    async def evening() -> None:
        nonlocal deaths
        log.hideout()
        for number in range(1, 21):
            name = f"Area {number % 7}"
            seed = 1000 + number
            log.enter(f"MapWorldsArea{number % 7}", seed, 60, name=name)
            log.line("#Troll: : Exile has been slain.", 5)
            if number % 5 == 0:
                log.line(": Friend has joined the area.", 5)
                log.dies("Friend", 5)
            if number % 4 == 0:
                # Dies in a side area, comes back through a portal and finishes the map.
                log.enter("MapSideArea1_1", seed, 30, name="Sunken Shingle")
                log.dies("Exile", 10)
                deaths += 1
                log.hideout(5)
                log.enter(f"MapWorldsArea{number % 7}", seed, 20, name=name)
            await until(
                lambda n=number: any(
                    line.startswith(f"第 {n} 张，") for line in world.sentences()
                ),
                f"map {number}",
            )
            await world.hold(0.1)
            answer = f"第 {number} 张，死了 {deaths} 次。"
            await until(lambda a=answer: a in world.sentences(), answer)
            log.hideout(60)
        # A boss and a heist are no maps, and logging out ends the evening.
        log.enter("MapWorldsShapersRealm", 77, 30, level=84)
        log.hideout(60)
        log.enter("HeistDungeon1", 78, 30)
        log.line("Connected to lon01.login.pathofexile.com in 63ms.", 60)
        await asyncio.sleep(0.2)

    asyncio.run(play(world, evening))

    assert deaths == 5
    journal = Journal(app.DATABASE)
    maps = [run for run in journal.session() if run["kind"] == "map"]
    assert len(maps) == 20 and sum(run["deaths"] for run in maps) == deaths
    text = report(journal)
    assert f"共 20 张图，死 {deaths} 次" in text
    assert f"死亡按角色：Exile {deaths} 次" in text
    assert "提问 20 次：答了 20，被打断 0，没听清 0，出错 0" in text
    # One picture for each time the key was held, and both parts of it for the model.
    assert world.captures == 20 and world.services.pictures == [2] * 20
    journal.close()

    # What was drawn over the game: text only, with nothing that takes a click.
    bar = Bar(chinese=True)
    lines = (world.folder / "drawn").read_text().splitlines()
    views = [bar.apply(json.loads(line)) for line in lines]
    assert not any(view.interactive for view in views)
    assert views[-1].cursor_point == pytest.approx((17.28, 312.76))
    drawn = [view.assistant_text for view in views]
    assert "在听……" in drawn and f"你：{ASKED}" in drawn
    assert "第 20 张，死了 5 次。" in drawn
    # The text stays where it is while the game's window does.
    assert sum('"session_state"' in line for line in lines) == 2


def test_the_companion_goes_on_after_a_restart(world: World) -> None:
    log = world.log

    async def first() -> None:
        log.enter("MapWorldsPit", 5, name="Pit")
        await until(lambda: "第 1 张，Pit。" in world.sentences(), "the first map")

    async def second() -> None:
        # The same map again, and then a new one.
        log.enter("MapWorldsPit", 5, 30, name="Pit")
        log.enter("MapWorldsDunes", 6, 60, name="Dunes")
        await until(lambda: "第 2 张，Dunes。" in world.sentences(), "the second map")

    asyncio.run(play(world, first))
    log.dies("Exile", 10)
    log.hideout(20)
    asyncio.run(play(world, second))
    journal = Journal(app.DATABASE)
    assert [
        (run["area_name"], run["entries"], run["deaths"], run["seconds"])
        for run in journal.session()
    ] == [("Pit", 2, 1, 94), ("Dunes", 1, 0, 0)]
    # The history of the first evening is not read aloud again.
    assert world.sentences().count("第 1 张，Pit。") == 1


def fresh_check(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """companion.check, imported with the stand-in for macOS that this test uses."""
    monkeypatch.delitem(sys.modules, "companion.check", raising=False)
    return importlib.import_module("companion.check")


def test_the_check_tries_everything(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    check = fresh_check(monkeypatch)
    monkeypatch.setattr(check, "SPEECH_SECONDS", 0.2)
    monkeypatch.setattr(check, "PICTURES", world.folder / "check")
    monkeypatch.setattr(check, "DATABASE", app.DATABASE)
    world.log.enter("MapWorldsPit", 5, name="Pit")

    async def run() -> None:
        checking = asyncio.create_task(check.check(world.settings))
        await until(lambda: world.listeners, "the listener")
        await world.hold(0)
        await checking

    asyncio.run(run())
    output = capsys.readouterr().out
    marks = [line for line in output.splitlines() if line[0] in "✓✗"]
    assert len(marks) == 9 and all(line.startswith("✓") for line in marks), output
    for part in ("读出 1 张图", ASKED, "731 和 482", "1728×1117", "say -v Tingting"):
        assert part in output
    assert len(list((world.folder / "check").iterdir())) == 2


def test_the_check_names_what_is_missing(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    check = fresh_check(monkeypatch)

    def refuse(*arguments: object) -> None:
        raise RuntimeError("收不到按键")

    monkeypatch.setattr(check, "SPEECH_SECONDS", 0.1)
    monkeypatch.setattr(check, "GAME_SECONDS", 0)
    monkeypatch.setattr(check, "DATABASE", app.DATABASE)
    monkeypatch.setattr(native_client, "NATIVE_CAPTURE_HELPER", "/nonexistent/helper")
    world.macos.KeyListener = refuse
    world.macos.missing_permissions = lambda key: ["屏幕录制"]
    world.macos.front_app = lambda: (77, "Terminal com.apple.Terminal")
    settings = world.settings.model_copy(
        update={
            "companion_log": str(world.folder / "missing.txt"),
            "executor_base_url": "http://127.0.0.1:1/v1",
            "vision_base_url": "http://127.0.0.1:1/v1",
            "companion_speech": False,
        }
    )
    asyncio.run(check.check(settings))
    output = capsys.readouterr().out
    failed = [line for line in output.splitlines() if line.startswith("✗")]
    for part in (
        "missing.txt",
        "屏幕录制",
        "收不到按键",
        "麦克风",
        "ConnectError",
        "Terminal",
        "已关闭",
    ):
        assert any(part in line for line in failed), output


# What could send input, or change it on its way to the game.
FORBIDDEN_MODULES = {
    "gateway.executor",
    "gateway.server",
    "gateway.desktop",
    "gateway.macos",
    "gateway.macos_input",
    "gateway.windows",
    "playwright",
    "pyautogui",
    "pynput",
}
FORBIDDEN_NAMES = re.compile(
    r"CGEventPost|CGEventCreate(Keyboard|Mouse|Scroll)|CGWarpMouse|CGPostMouse|CGPostKeyboard|"
    r"kCGEventTapOptionDefault|AXUIElementPerformAction|AXUIElementSet|osascript|System Events|"
    r"SendInput|mouse_event|keybd_event"
)
# The companion itself, the overlay, which is a program of its own, and the microphone, which is one in Swift.
PROGRAMS = [*(ROOT / "companion").glob("*.py"), ROOT / "gateway/bar_macos.py"]
MICROPHONE_SOURCE = ROOT / "gateway/native_mic.swift"


def reachable(waiting: list[Path]) -> tuple[set[Path], set[str]]:
    """The project's files that these can ever import, inside functions too, and the names of all they import."""
    files: set[Path] = set()
    modules: set[str] = set()
    while waiting:
        path = waiting.pop()
        if path in files:
            continue
        files.add(path)
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                found = [name.name for name in node.names]
            elif isinstance(node, ast.ImportFrom):
                found = [
                    node.module,
                    *(f"{node.module}.{name.name}" for name in node.names),
                ]
            else:
                continue
            modules.update(found)
            places = [ROOT / f"{name.replace('.', '/')}.py" for name in found]
            waiting += [place for place in places if place.exists()]
    return files, modules


def test_nothing_in_the_program_can_press_a_key_or_move_the_pointer() -> None:
    files, modules = reachable(PROGRAMS.copy())
    assert {"macos.py", "native_client.py", "bar_pointer.py"} <= {
        path.name for path in files
    }
    assert not FORBIDDEN_MODULES & modules
    for path in (*files, MICROPHONE_SOURCE):
        assert not FORBIDDEN_NAMES.search(path.read_text()), path


def test_the_search_for_input_finds_it_in_the_gateway() -> None:
    files, modules = reachable([ROOT / "gateway/server.py"])
    assert FORBIDDEN_MODULES & modules
    assert any(FORBIDDEN_NAMES.search(path.read_text()) for path in files)


@pytest.mark.parametrize("command", [["report"], ["check"], []])
def test_the_program_starts_from_the_command_line(
    tmp_path: Path, command: list[str]
) -> None:
    log = GameLog(tmp_path / "Client.txt", datetime.now() - timedelta(hours=9))
    log.enter("MapWorldsPit", 5, name="Pit")
    log.hideout(60)
    config = tmp_path / "config.yaml"
    config.write_text(f"companion_log: {log.path}\ncompanion_key: f5\n")
    code = (
        "import pathlib, runpy, sys, companion.app;"
        f"companion.app.DATABASE = pathlib.Path({str(tmp_path / 'poe1.sqlite3')!r});"
        f"sys.argv = ['companion', *{command!r}, '--config', {str(config)!r}];"
        "runpy.run_module('companion', run_name='__main__')"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True
    )
    if command == ["report"]:
        assert done.returncode == 0, done.stderr
        assert "共 1 张图，死 0 次，平均每张 1 分 2 秒" in done.stdout
        assert "T16" in done.stdout
    elif sys.platform != "darwin":
        assert done.returncode == 1 and "macOS 14" in done.stderr
