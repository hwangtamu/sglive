"""Tries everything the companion needs on this computer, one thing after the other, before the game does."""

from __future__ import annotations

import asyncio
import io
import statistics
import sys
import time

import httpx
from companion import atlas, control, exchange, landmarks, ocr, panels, scene
from companion.answer import Adviser
from companion.app import DATABASE, names, save, speech_command, squeezed
from companion.guide import PLAY_PROMPT
from companion.journal import Journal
from companion.keys import KEYS
from companion.log import default_logs, find_log, log_of
from companion.pictures import Shot, prepare
from companion.voice import SILENT_RMS, Microphone, Speaker, loudness, recognize
from gateway.config import Settings
from PIL import Image, ImageDraw

WINDOWS = sys.platform == "win32"
if WINDOWS:
    from companion import windows as desktop
else:
    from companion import macos as desktop

KEY_SECONDS = 15
SPEECH_SECONDS = 4
GAME_SECONDS = 30
PICTURES = DATABASE.with_name("check")
# What the large model is asked to decide, without doing it, and what is shown over the game.
WISH, CAPTION = "打开仓库", "副驾驶的字幕：看得到这行字就好了"
# How long a window of the game takes to open, and how exactly the pointer has to get to where it was sent.
OPENED, NEARBY = 1.0, 0.003


def result(good: bool, text: str) -> None:
    print(f"{'✓' if good else '✗'} {text}", flush=True)


def ask(text: str) -> None:
    print(f"→ {text}", flush=True)


def number_picture(number: int) -> bytes:
    """A picture that can only be described by a model that sees it."""
    image = Image.new("RGB", (480, 240), "white")
    ImageDraw.Draw(image).text((60, 40), str(number), "black", font_size=140)
    output = io.BytesIO()
    image.save(output, "JPEG")
    return output.getvalue()


async def reply(adviser: Adviser, question: str, images: list[bytes]) -> str:
    system = "你看图回答问题，只用一句话。"
    return "".join([piece async for piece in adviser.ask(question, images, (), system)])


def check_log(settings: Settings) -> None:
    path = find_log(settings.companion_log)
    if path is None:
        looked = settings.companion_log or "、".join(map(str, default_logs()))
        result(False, f"日志：找不到 Client.txt，找过 {looked}")
        if not settings.companion_log:
            ask("等会儿切到游戏时，再问一次系统它写在哪里")
        return
    journal = Journal(DATABASE, names(settings.companion_character))
    journal.read_log(path)
    maps = journal.db.execute(
        "SELECT count(*), max(started_at) FROM runs WHERE kind = 'map'"
    ).fetchone()
    journal.close()
    result(maps[0] > 0, f"日志：{path}，读出 {maps[0]} 张图，最近一张在 {maps[1]}")


async def check_key(settings: Settings) -> None:
    key, pressed = KEYS[settings.companion_key], asyncio.Event()
    loop = asyncio.get_running_loop()
    try:
        listener = desktop.KeyListener(
            key, lambda: loop.call_soon_threadsafe(pressed.set), lambda: None
        )
    except RuntimeError as error:
        result(False, f"按键：{error}")
        return
    try:
        ask(f"请在 {KEY_SECONDS} 秒内按一下 {key.label}")
        async with asyncio.timeout(KEY_SECONDS):
            await pressed.wait()
        result(True, f"按键：收到 {key.label}")
    except TimeoutError:
        result(False, f"按键：没收到 {key.label}，可以换一个 companion_key")
    finally:
        listener.stop()


async def check_hearing(settings: Settings, http: httpx.AsyncClient) -> None:
    frames: list[bytes] = []
    opened, problem = asyncio.Event(), ""

    def changed(active: bool, message: str) -> None:
        nonlocal problem
        problem = "" if active else message
        opened.set()

    microphone = Microphone(frames.append, changed)
    listening = asyncio.create_task(microphone.keep_open())
    try:
        await opened.wait()
        if problem:
            result(False, f"麦克风：{problem}")
            return
        ask(f"请说一句话，比如“今天刷了几张图”，录 {SPEECH_SECONDS} 秒")
        frames.clear()
        await asyncio.sleep(SPEECH_SECONDS)
        loudest = max(map(loudness, frames), default=0)
    finally:
        listening.cancel()
        await asyncio.gather(listening, return_exceptions=True)
    result(
        loudest >= SILENT_RMS,
        f"麦克风：最大音量 {loudest:.0f}，低于 {SILENT_RMS} 算没声音",
    )
    try:
        started = time.perf_counter()
        text = await recognize(
            http,
            settings.asr_base_url,
            settings.asr_model,
            settings.companion_vocabulary,
            b"".join(frames),
        )
        result(
            bool(text), f"语音识别：“{text}”，{time.perf_counter() - started:.1f} 秒"
        )
    except Exception as error:
        result(False, f"语音识别：{settings.asr_base_url} 出错：{error!r}")


async def check_model(adviser: Adviser) -> None:
    numbers = 731, 482
    try:
        started = time.perf_counter()
        text = await reply(
            adviser, "两张图里各是什么数字？", [number_picture(n) for n in numbers]
        )
        seen = all(str(number) in text for number in numbers)
        result(
            seen,
            f"模型看图：图里是 {numbers}，{adviser.model} 说“{text.strip()}”，"
            f"{time.perf_counter() - started:.1f} 秒",
        )
    except Exception as error:
        result(False, f"模型：{adviser.model} 出错：{error!r}")


def check_panels(picture: desktop.Picture) -> None:
    """Whether open windows, the nodes of the Atlas and taught things are recognized, for the player to compare with
    the screen."""
    found = panels.read(picture.jpeg, picture.frame[3], picture.pointer)
    nodes = atlas.read(picture.jpeg) or []
    # A thing can have several looks.
    taught = list(dict.fromkeys(landmark.label for landmark in landmarks.load()))
    matches = landmarks.match_all(picture.jpeg)
    if found.kinds or nodes or matches:
        path = PICTURES / "panels.jpg"
        marked = panels.mark(picture.jpeg, found, [node.at for node in nodes])
        path.write_bytes(landmarks.annotate(Shot(marked, b""), matches).whole)
        known = (
            f"{panels.summary(found)}{landmarks.summary(matches)}{atlas.summary(nodes)}"
        )
        result(True, f"认东西：{known}。请看看 {path} 里的框对没对准")
    if not found.kinds and not nodes:
        ask("想知道它认不认得出你的地图和星图：打开仓库的地图页或星图，再自检一次")
    if taught:
        ask(f"教过它的有 {'、'.join(taught)}，这张截图里有的都该认出来")
    else:
        ask(
            "想让它自己点地图装置：把鼠标停在装置上，按住键说“记住这个是地图装置”，再自检一次"
        )


def check_exchange(picture: desktop.Picture) -> None:
    """Whether the exchange that Faustus opens is read right, for the player to compare with the screen."""
    if not ocr.ready():
        result(False, f"浮士德的交易所：{ocr.MISSING}")
        return
    image = Image.open(io.BytesIO(picture.jpeg)).convert("RGB")
    found = exchange.read(image) or exchange.choices(image)
    if found is None:
        if exchange.outside(image).name:
            result(True, "浮士德：认出了头顶的名字")
        ask(
            "想知道它看不看得懂浮士德的交易所：打开交易所自检一次，再点开 I HAVE 的物品列表自检一次"
        )
        return
    path = PICTURES / "exchange.jpg"
    exchange.mark(image, found).save(path, quality=90)
    text = str(found)
    if isinstance(found, exchange.Exchange):
        rows = exchange.orders(image, found)
        text += "".join(f"，{row.want}←{row.have} {row.state}" for row in rows)
    result(True, f"浮士德的交易所：{text}。请对照画面看看读得对不对，框在 {path}")


def check_reading(picture: desktop.Picture) -> scene.Scene | None:
    """How quickly the small models read the screen, and the list from which the large one chooses."""
    if not ocr.ready():
        result(False, f"读画面：{ocr.MISSING}")
        return None
    image = Image.open(io.BytesIO(picture.jpeg)).convert("RGB")
    began = time.perf_counter()
    words = scene.words_of(image)
    seconds = time.perf_counter() - began
    found = panels.read(picture.jpeg, picture.frame[3], picture.pointer)
    column = scene.column_of(image, words)
    seen = scene.arrange(words, image.size, found, column=column)
    both = f"（试读一屏：{ocr.speed}）" if ocr.speed else ""
    result(
        bool(seen.things),
        f"读画面：{seconds:.2f} 秒，认出 {len(seen.things)} 样{both}。请对照画面看看：",
    )
    print(scene.describe(seen, image.size), flush=True)
    return seen


async def check_decision(
    adviser: Adviser, seen: scene.Scene, size: tuple[int, int]
) -> None:
    """What the large model would do for an easy wish, from the list alone. Nothing of that is done."""
    system = PLAY_PROMPT.format(most=1, right=size[0] - 1, bottom=size[1] - 1)
    question = f"最新画面的清单：\n{scene.describe(seen, size)}\n\n玩家说：{WISH}"
    began = time.perf_counter()
    try:
        text = "".join([piece async for piece in adviser.ask(question, (), (), system)])
    except Exception as error:
        result(False, f"大模型决策：{adviser.model} 出错：{error!r}")
        return
    actions, said = control.parse(text)
    chosen = "；".join(action.line for action in actions) or said
    result(
        bool(chosen),
        f"大模型决策：想了 {time.perf_counter() - began:.1f} 秒。要是说“{WISH}”，它会：{chosen}（这里只问不做）",
    )


def bag_open(look: desktop.Picture) -> bool:
    """Whether the inventory is open. Its grid can be hidden by what lies in it, and its title cannot."""
    if panels.read(look.jpeg, look.frame[3], look.pointer).bag is not None:
        return True
    if not ocr.ready():
        return False
    image = Image.open(io.BytesIO(look.jpeg)).convert("RGB")
    return bool(scene.arrange(scene.words_of(image), image.size).right)


async def check_input(process: int) -> None:
    """Whether the game gets what the companion sends: the pointer goes where it should, and the inventory opens."""
    ask("会把鼠标移到窗口中间，再按两下 i：背包应该打开又关上")
    left, top, width, height = desktop.capture(process, False).frame
    control.move_pointer(left + width / 2, top + height / 2)
    looks = []
    for _ in range(2):
        looks.append(await asyncio.to_thread(desktop.capture, process, False))
        await control.press_key("i")
        await asyncio.sleep(OPENED)
    reached = all(abs(share - 0.5) < NEARBY for share in looks[0].pointer)
    result(reached, f"鼠标：到了 {looks[0].pointer[0]:.3f}, {looks[0].pointer[1]:.3f}")
    before, after = [await asyncio.to_thread(bag_open, look) for look in looks]
    result(
        before != after,
        "键盘：背包开关了一次" if before != after else "键盘：按了 i，背包没有动静",
    )


async def check_overlay(process: int, frame: desktop.Frame) -> None:
    """Whether the player can see the captions, and the pictures of the game leave them out. Only Windows needs that."""
    from companion.windows_overlay import TEXT_AT, Overlay

    overlay = Overlay(frame, lambda text: None)
    try:
        overlay.show(CAPTION)
        await asyncio.sleep(1)
        picture = await asyncio.to_thread(desktop.capture, process, False)
        image = Image.open(io.BytesIO(picture.jpeg)).convert("RGB")
        across, down = TEXT_AT[0] * image.width, TEXT_AT[1] * image.height
        spot = image.crop(
            (
                round(across - 0.15 * image.width),
                round(down - 0.08 * image.height),
                round(across + 0.15 * image.width),
                round(down),
            )
        )
        words = "".join(word.text for word in ocr.read(spot)) if ocr.ready() else ""
        hidden = overlay.hidden and "字幕" not in words
        result(hidden, f"字幕：{'不会' if hidden else '会'}出现在截图里")
        ask(f"游戏画面中间偏下，应该正显示着“{CAPTION}”")
        await asyncio.sleep(3)
    finally:
        await asyncio.to_thread(overlay.close)


async def check_play(process: int, picture: desktop.Picture, adviser: Adviser) -> None:
    """The closed loop, piece by piece: looking, reading, deciding, and acting."""
    taken = []
    for _ in range(5):
        began = time.perf_counter()
        await asyncio.to_thread(desktop.capture, process, False)
        taken.append(time.perf_counter() - began)
    way = f"，用{desktop.way}" if WINDOWS else ""
    result(True, f"截图速度：{statistics.median(taken) * 1000:.0f} 毫秒{way}")
    seen = await asyncio.to_thread(check_reading, picture)
    if seen is not None:
        size = Image.open(io.BytesIO(picture.jpeg)).size
        await check_decision(adviser, seen, size)
    if desktop.front_app()[0] != process:
        result(False, "键鼠：游戏不在最前面，没有试")
        return
    await check_input(process)
    if WINDOWS:
        await check_overlay(process, picture.frame)


async def check_picture(settings: Settings, adviser: Adviser) -> None:
    apps = [squeezed(name) for name in names(settings.companion_apps)]

    def is_game(app: str) -> bool:
        return any(name in squeezed(app) for name in apps)

    if WINDOWS:
        # Whoever started this has another window in front.
        await asyncio.to_thread(desktop.show_app, is_game)
    ask(f"请在 {GAME_SECONDS} 秒内切到游戏，会截一张图；没开游戏就等它跳过")
    deadline = time.monotonic() + GAME_SECONDS
    while True:
        process, app = desktop.front_app()
        if is_game(app):
            break
        if time.monotonic() > deadline:
            result(False, f"截图：跳过，最前面一直是 {app}")
            return
        await asyncio.sleep(0.5)
    if WINDOWS and (hindrance := desktop.hindrance(process)):
        result(False, hindrance)
    if WINDOWS and desktop.exclusive():
        result(False, desktop.EXCLUSIVE)
    if not settings.companion_log and find_log("") is None:
        if path := await asyncio.to_thread(log_of, process):
            result(True, f"日志：游戏正在写 {path}")
        else:
            ask(
                "游戏没有开着 Client.txt：找到它，把路径填进 sglive.yaml 的 companion_log"
            )
    try:
        picture = await asyncio.to_thread(desktop.capture, process)
        shot = prepare(picture.jpeg, picture.pointer)
        save(shot, PICTURES)
        size = Image.open(io.BytesIO(picture.jpeg)).size
        result(True, f"截图：{app}，{size[0]}×{size[1]}，存在 {PICTURES}")
        if settings.companion_control:
            check_panels(picture)
            await asyncio.to_thread(check_exchange, picture)
            await check_play(process, picture, adviser)
    except Exception as error:
        result(False, f"截图：{error!r}")
        return
    try:
        text = await reply(adviser, "这个游戏画面里正在发生什么？", list(shot))
        result(True, f"模型看游戏：“{text.strip()}”（请你判断对不对）")
    except Exception as error:
        result(False, f"模型看游戏出错：{error!r}")


async def check(settings: Settings) -> None:
    check_log(settings)
    if WINDOWS:
        # There are no permissions to ask for, and nothing is heard or read aloud here so far.
        await check_key(settings)
        async with httpx.AsyncClient(timeout=60) as http:
            adviser = Adviser(http, settings)
            await check_model(adviser)
            await check_picture(settings, adviser)
        return
    missing = desktop.missing_permissions(KEYS[settings.companion_key])
    if settings.companion_control:
        missing += desktop.missing_control_permission()
    result(not missing, f"权限：{'缺 ' + '、'.join(missing) if missing else '齐了'}")
    if missing:
        ask("在 系统设置 → 隐私与安全性 里允许终端，然后重启终端再来")
    await check_key(settings)
    async with httpx.AsyncClient(timeout=60) as http:
        adviser = Adviser(http, settings)
        await check_hearing(settings, http)
        await check_model(adviser)
        await check_picture(settings, adviser)
    command = speech_command(settings)
    speaker = Speaker(command, lambda text: None)
    speaker.say("副驾驶检查完了，祝你掉落神圣石。")
    if speaker.task is not None:
        await speaker.task
    result(
        "-v" in command, f"朗读：{' '.join(command) or '已关闭'}（刚才应该听到一句话）"
    )
    if command and "-v" not in command:
        ask("没有中文语音：在 系统设置 → 辅助功能 → 朗读内容 里下载一个")
