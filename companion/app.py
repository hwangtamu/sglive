"""What happens when the key goes down, when it comes up, and when the game writes its log."""

from __future__ import annotations

import asyncio
import collections
import contextlib
import re
import shutil
import signal
import sqlite3
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from companion import (
    arbitrage,
    atlas,
    batch,
    chart,
    combine,
    control,
    landmarks,
    looks,
    loot,
    maps,
    ocr,
    panels,
    places,
    stow,
    trade,
    wander,
)
from companion.answer import (
    READ_ONLY_RULE,
    SYSTEM_PROMPT,
    Adviser,
    Exchange,
    sentences,
    uses_pixels,
    with_facts,
)
from companion.captions import Captions
from companion.icons import Icons
from companion.journal import Journal, Question, wild
from companion.keys import KEYS
from companion.local import Asleep, Local
from companion.log import find_log, log_of
from companion.looks import Looks
from companion.pictures import Shot, panel_unchanged, prepare, size_of
from companion.play import Player, Stopped
from companion.progress import Progress
from companion.voice import (
    SILENT_RMS,
    Microphone,
    Speaker,
    loudness,
    mandarin_voice,
    recognize,
)
from gateway.config import Settings
from PIL import Image

DATABASE = Path(__file__).resolve().parents[1] / "results/companion/poe1.sqlite3"
# A line written here is handled as if the player had asked it by voice (for testing and injecting input).
INJECT_FILE = Path(__file__).resolve().parents[1] / "results/companion/input.txt"
# Words that stop what is being done, and ask for nothing else.
ONLY_STOP = re.compile(
    r"(?:快|先|都)*(?:停(?:下来?|止|手)?|别[动点弄搞]|住手|取消|算了|不用|stop|cancel|abort|halt)[吧了啊！!。.\s]*",
    re.IGNORECASE,
)
STOPPED = "停下来了。"

# People start to speak as they press. A frame lasts 128 ms.
EARLIER_FRAMES = 3
# A shorter press only silences the companion.
TAP_SECONDS = 0.25
# The last syllable is still on its way from the microphone when the key comes up.
TAIL_SECONDS = 0.3
# start.sh starts the recognizer for at most 30 s of speech.
LONGEST_HOLD_SECONDS = 25
# From the release of the key to the end of the reply. A vision model can take tens of seconds on a picture.
ANSWER_SECONDS = 120
# How long one request to the model may wait for its first streamed byte. The screenshot model is shared and
# occasionally sits in a queue for ~30 s, which used to trip httpx's read timeout.
REQUEST_SECONDS = 120
# A control task can take several screenshot-and-action rounds, each of which may be slow.
CONTROL_SECONDS = 600
# So many rounds in a row whose clicks change nothing, and the companion gives up.
MOST_MISSES = 3
# The character walks to a chest or the map device before its window opens.
WALK_SECONDS = 4.0
# What "and that one?" can refer to.
RECENT_QUESTIONS = 4
RECENT_AGE = timedelta(minutes=10)
POLL_SECONDS = 0.5
# As long as the game's log is nowhere, the system is asked so often which one the game has open.
ASK_SECONDS = 20.0


def names(text: str) -> list[str]:
    """The names in a comma-separated setting."""
    return [name.strip() for name in text.replace("，", ",").split(",") if name.strip()]


def note(text: str) -> None:
    print(f"{datetime.now():%m-%d %H:%M:%S} {text}", flush=True)


def squeezed(text: str) -> str:
    return "".join(text.split()).casefold()


async def happens(event: asyncio.Event, seconds: float) -> bool:
    """Whether the event is set within this time."""
    try:
        async with asyncio.timeout(seconds):
            await event.wait()
        return True
    except TimeoutError:
        return False


class Companion:
    """Reads the log at all times. Listens and looks while the key is held."""

    def __init__(
        self,
        settings: Settings,
        journal: Journal,
        http: httpx.AsyncClient,
        desktop,
        speaker: Speaker,
        captions: Captions | None,
    ) -> None:
        self.settings, self.journal, self.http = settings, journal, http
        # companion.macos: the app in front, and a picture of its window.
        self.desktop = desktop
        self.speaker, self.show, self.captions = speaker, speaker.show, captions
        self.adviser = Adviser(http, settings)
        self.local = Local(
            http,
            self.adviser.base_url,
            self.adviser.model,
            self.adviser.headers,
            settings.companion_model_start,
            settings.companion_model_stop,
            speaker.show,
            note,
        )
        if settings.companion_model_start:
            self.adviser.wake = self.wake_model
        self.trader = trade.Trader(
            desktop, self.consult, speaker.show, note, self.walk_to
        )
        self.trader.in_the_wild = lambda: wild(journal.state.area_id)
        self.arbitrage = arbitrage.Arbitrage(self.trader, speaker.show, note)
        # What lies in the inventory, as the icons tell.
        self.icons = Icons()
        self.stower = stow.Stower(self.trader, speaker.show, note, self.icons)
        self.looter = loot.Looter(self.trader, speaker.show, note, self.playing)
        self.combiner = combine.Combiner(self.trader, speaker.show, note)
        self.mapper = maps.Mapper(
            self.trader, self.stower, speaker.show, note, journal.last_tier
        )
        self.batcher = batch.Batcher(self.mapper)
        # Where the stash and Faustus are, as the small map tells.
        self.places = places.Places()
        # The chart of the last walk through unknown land, and in which area that was.
        self.charted: tuple[tuple[str, str], chart.Chart] | None = None
        self.looks = Looks()
        # Whether the text on the screen can be read here. The model then chooses from a list, and needs no picture.
        self.reads = False
        # The last thing that was moved out of the inventory beside the Atlas, and the node that was clicked before.
        self.moved: tuple[Image.Image, tuple[float, float] | None] | None = None
        self.apps = [squeezed(name) for name in names(settings.companion_apps)]
        self.now = datetime.now
        self.log: Path | None = None
        self.log_error = ""
        # Why there is no picture for the last question.
        self.blind = ""
        # The log that the game in front has open, if there is none at the usual places, and when that was asked last.
        self.opened: Path | None = None
        self.asked: float | None = None
        # The latest sound, and the sound of the question while the key is held. No other sound is kept.
        self.earlier: collections.deque[bytes] = collections.deque(
            maxlen=EARLIER_FRAMES
        )
        self.recording: list[bytes] | None = None
        self.released = asyncio.Event()
        self.question: asyncio.Task[None] | None = None
        # When the current question has to be answered.
        self.limit: asyncio.Timeout | None = None
        self.recent: collections.deque[tuple[datetime, Exchange]] = collections.deque(
            maxlen=RECENT_QUESTIONS
        )

    def hear(self, pcm: bytes) -> None:
        self.earlier.append(pcm)
        if self.recording is not None:
            self.recording.append(pcm)

    def press(self) -> None:
        """The key went down: the companion falls silent, whatever comes next."""
        was_speaking = self.speaker.busy
        self.speaker.stop()
        if self.question is not None:
            self.question.cancel()
        # The companion's own voice is no part of the question.
        self.recording = [] if was_speaking else list(self.earlier)
        self.released = asyncio.Event()
        self.question = asyncio.create_task(self.ask(self.recording, self.released))

    def release(self) -> None:
        self.released.set()

    def is_game(self, app: str) -> bool:
        return any(name in squeezed(app) for name in self.apps)

    async def ask(self, recording: list[bytes], released: asyncio.Event) -> None:
        """One question, from the held key to the last sentence of the answer."""
        tapped = await happens(released, TAP_SECONDS)
        process, app = self.desktop.front_app()
        if tapped or not self.is_game(app):
            if not tapped:
                note(f"没有理会按键：前台是 {app}，不是游戏")
            self.recording = None
            return
        question = Question(self.now())
        self.show("在听……")
        look = asyncio.create_task(self.look(process))
        await happens(released, LONGEST_HOLD_SECONDS)
        released_at = time.perf_counter()
        try:
            await asyncio.sleep(TAIL_SECONDS)
            self.recording = None
            async with asyncio.timeout(
                CONTROL_SECONDS if self.settings.companion_control else ANSWER_SECONDS
            ) as self.limit:
                await self.answer(question, recording, look, released_at, process)
        # The player is in the middle of a game: whatever went wrong is told, and the next question gets its chance.
        except Exception as error:
            question.status = "failed"
            stage = "模型" if question.question else "语音识别"
            note(f"{stage}出错：{error!r}")
            self.speaker.say(
                str(error)
                if isinstance(error, Asleep)
                else f"{stage}出错了，这次没能回答。"
            )
        finally:
            self.journal.add_question(question)
            note(
                f"问（{question.status}）：{question.question} | 答：{question.answer} | "
                f"松手后 {question.heard_ms} 毫秒听完，{question.first_ms} 毫秒开口"
            )

    def halt(self) -> bool:
        """Falls silent and drops what is being done. Gives whether there was something."""
        self.speaker.stop()
        busy = self.question is not None and not self.question.done()
        if busy:
            self.question.cancel()
        return busy

    def playing(self) -> tuple[int, str] | None:
        """The process of the game and the area, while the player plays outside of a town and has asked for nothing."""
        if self.question is not None and not self.question.done():
            return None
        area = self.journal.state.area_id
        process, app = self.desktop.front_app()
        return (process, area) if wild(area) and self.is_game(app) else None

    async def end(self) -> None:
        """Lets go of everything that is being done."""
        tasks = [task for task in (self.question, self.looter.task) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def write(self, text: str) -> None:
        """Words that the player has typed. Like a new question, they take the place of what is being done."""
        busy, before = self.halt(), self.question
        if busy and ONLY_STOP.fullmatch(text.strip()):
            note(f"打字：{text}")
            self.show(STOPPED)
            return

        async def begin() -> None:
            if before is not None:
                # It still has to let go of the keys that it holds.
                await asyncio.gather(before, return_exceptions=True)
            await self.say_text(text)

        note(f"打字：{text}")
        self.question = asyncio.create_task(begin())

    async def game_in_front(self) -> int | None:
        """The process of the game, if it can be controlled. What is typed in another window has taken the keyboard away
        from it, and only the module for Windows knows how to bring it back."""
        process, app = self.desktop.front_app()
        if not self.is_game(app):
            bring = getattr(self.desktop, "show_app", None)
            process = await asyncio.to_thread(bring, self.is_game) if bring else None
            if process is None:
                note(f"没有理会这句话：前台是 {app or '空的'}，不是游戏")
                self.show("没找到游戏，或者切不过去。先打开游戏，点一下它的窗口再说。")
                return None
        hindrance = getattr(self.desktop, "hindrance", None)
        if hindrance and (why := await asyncio.to_thread(hindrance, process)):
            note(why)
            self.show(why)
            return None
        return process

    async def say_text(self, text: str) -> None:
        """Handles words as if they had been heard, keeping the same state as a spoken question."""
        process = await self.game_in_front()
        if process is None:
            return
        self.speaker.stop()
        question = Question(self.now())
        question.question = text
        self.show("在听……")
        look = asyncio.create_task(self.look(process))
        released_at = time.perf_counter()
        try:
            async with asyncio.timeout(
                CONTROL_SECONDS if self.settings.companion_control else ANSWER_SECONDS
            ) as self.limit:
                await self.answer(
                    question, [], look, released_at, process, transcript=text
                )
        except Exception as error:
            question.status = "failed"
            note(f"模型出错：{error!r}")
            self.speaker.say(
                str(error)
                if isinstance(error, Asleep)
                else "模型出错了，这次没能回答。"
            )
        finally:
            self.journal.add_question(question)
            note(
                f"问（{question.status}）：{question.question} | 答：{question.answer} | "
                f"注入输入，{question.first_ms} 毫秒开口"
            )

    async def injected(self) -> None:
        """Takes a question written into INJECT_FILE, as if the player had asked it by voice."""
        while True:
            if INJECT_FILE.exists():
                try:
                    text = INJECT_FILE.read_text(encoding="utf-8").strip()
                    INJECT_FILE.unlink(missing_ok=True)
                except OSError:
                    text = ""
                if text:
                    note(f"注入输入：{text}")
                    task = asyncio.create_task(self.say_text(text))
                    self.question = task
                    await asyncio.gather(task, return_exceptions=True)
            await asyncio.sleep(POLL_SECONDS)

    async def answer(
        self,
        question: Question,
        recording: list[bytes],
        look: asyncio.Task[
            tuple[Shot, tuple[float, float, float, float], object] | None
        ],
        released_at: float,
        process: int,
        transcript: str | None = None,
    ) -> None:
        def elapsed_ms() -> int:
            return round((time.perf_counter() - released_at) * 1000)

        if transcript is None:
            if max(map(loudness, recording), default=0) < SILENT_RMS:
                question.status = "unheard"
                self.speaker.say("没听到声音，请检查麦克风。")
                return
            question.question = await recognize(
                self.http,
                self.settings.asr_base_url,
                self.settings.asr_model,
                self.settings.companion_vocabulary,
                b"".join(recording),
            )
            question.heard_ms = elapsed_ms()
            if not question.question:
                question.status = "unheard"
                self.speaker.say("没听清，请按住再说一次。")
                return
        else:
            question.question = transcript
            question.heard_ms = 0
        self.show(f"你：{question.question}")
        looked = await look
        if looked is None and transcript is not None and self.settings.companion_control:
            question.status = "failed"
            self.speaker.say(f"截不到游戏画面，这次没法操作。{self.blind}")
            return
        shot = looked[0] if looked is not None else None
        question.picture = shot is not None
        now = self.now()
        if looked is not None and (name := landmarks.parse_remember(question.question)):
            _, frame, picture = looked
            try:
                found = await asyncio.to_thread(
                    panels.read, picture.jpeg, frame[3], picture.pointer
                )
                saved = await asyncio.to_thread(
                    landmarks.remember, name, picture.jpeg, picture.pointer, found.edge
                )
                text = f"记住了，这是{saved.label}。"
                note(f"记住物体：{saved.label} -> {saved.crop}")
            except ValueError as error:
                text = str(error)
            question.answer = text
            question.status = "answered"
            self.speaker.say(text, text)
            self.recent.append((now, Exchange(question.question, text)))
            return
        if self.settings.companion_control and looked is not None:
            # A plan that waits for a yes or a no comes first.
            waits = max(self.arbitrage.attentive, self.trader.attentive)
            stops = ONLY_STOP.fullmatch(question.question.strip())
            if stops and self.looter.on and time.monotonic() > waits:
                said = self.looter.stop()
            else:
                said = await self.arbitrage.answer(
                    question.question, process, self.begin_trade
                )
            if said is None:
                self.arbitrage.attentive = 0.0
                said = await self.batcher.answer(
                    question.question, process, self.begin_trade
                )
            if said is None:
                said = await self.stower.answer(
                    question.question, process, self.begin_trade
                )
            if said is None:
                said = await self.looter.answer(
                    question.question, process, self.begin_trade
                )
            if said is None:
                said = await self.combiner.answer(
                    question.question, process, self.begin_trade
                )
            if said is None:
                said = await self.mapper.answer(
                    question.question, process, self.begin_trade
                )
            # A short answer such as "go on" is meant for what was talked about last.
            if said is not None:
                self.trader.attentive = 0.0
            else:
                said = await self.trader.answer(
                    question.question, process, self.begin_trade
                )
            if said is not None:
                await self.speak_answer(question, said, now, elapsed_ms)
                return
            await self.control(
                question, shot, looked[1], looked[2], process, now, elapsed_ms
            )
        else:
            await self.respond(
                question,
                shot,
                now,
                elapsed_ms,
                SYSTEM_PROMPT + "\n" + READ_ONLY_RULE,
                picture=looked[2] if looked is not None else None,
            )

    def begin_trade(self, said: str = trade.START) -> None:
        """The companion is about to take the mouse, for longer than for other tasks. The trader has its own limit."""
        if self.limit is not None:
            self.limit.reschedule(None)
        self.speaker.say(said)

    async def wake_model(self) -> None:
        """Waits for the model on this computer. That does not count as time for the answer."""
        limit, began = self.limit, asyncio.get_running_loop().time()
        until = limit.when() if limit is not None else None
        if until is not None:
            limit.reschedule(None)
        try:
            await self.local.wake()
        finally:
            if until is not None:
                limit.reschedule(until + asyncio.get_running_loop().time() - began)

    async def consult(self, question: str, system: str) -> str:
        """What the model says to a question without a picture."""
        pieces = self.adviser.ask(question, (), (), system)
        return "".join([piece async for piece in pieces])

    async def respond(
        self,
        question: Question,
        shot: Shot | None,
        now: datetime,
        elapsed_ms,
        system: str,
        picture=None,
    ) -> None:
        extra = ""
        if picture is not None:
            matches = await asyncio.to_thread(landmarks.match_all, picture.jpeg)
            if matches and shot is not None:
                shot = await asyncio.to_thread(landmarks.annotate, shot, matches)
            extra = landmarks.hint(matches)
        pieces = self.adviser.ask(
            with_facts(question.question, self.journal.situation(now), shot) + extra,
            shot or (),
            self.lately(now),
            system=system,
        )
        async for sentence in sentences(pieces):
            question.first_ms = question.first_ms or elapsed_ms()
            question.answer += sentence
            self.speaker.say(sentence, question.answer)
        if not question.answer:
            raise RuntimeError("the reply was empty")
        question.status = "answered"
        self.recent.append((now, Exchange(question.question, question.answer)))

    def lately(self, now: datetime) -> list[Exchange]:
        """What was talked about just now."""
        return [exchange for at, exchange in self.recent if now - at < RECENT_AGE]

    async def walk_to(self, goal: str) -> None:
        """Walks to the stash and opens it, or to where Faustus or the map device can be seen, for those who did not
        find them nearby.

        Nothing can hang on the pointer. A click on the ground would drop it.
        """
        process = self.trader.hands.process
        looked = await self.look(process) if self.reads else None
        if looked is None:
            missing = {
                landmarks.STASH: stow.NO_STASH,
                landmarks.MAP_DEVICE: maps.NO_DEVICE,
            }
            raise trade.Trouble(missing.get(goal, trade.NOT_FOUND))
        player = Player(self, "", looked[2], process, note)
        try:
            await wander.Wanderer(player).reach(goal, force=True)
        except Stopped as error:
            raise trade.Trouble(str(error)) from error

    async def control(
        self,
        question: Question,
        shot: Shot,
        frame: tuple[float, float, float, float],
        picture,
        process: int,
        now: datetime,
        elapsed_ms,
    ) -> None:
        """Runs action lines and looks again, until the model answers or the step cap is reached."""
        if self.reads:
            player = Player(self, question.question, picture, process, note)
            try:
                said = await wander.Wanderer(player).answer(question.question)
                said = said or await player.play(now)
            except Stopped as error:
                said = str(error)
            await self.speak_answer(question, said, now, elapsed_ms)
            return
        # A line for each round: what the model meant to do, what was done, and what came of it.
        history: list[str] = []
        held: list[str] = []
        aborted = ""
        misses = 0
        pixels = uses_pixels(self.adviser.model)
        # Where "this" was when the player pressed the key.
        pressed_at = picture.pointer
        progress = Progress(question.question, picture.pointer)
        # What may have been clicked in the last round though it was never taught, in which picture and where.
        guess: tuple[str, bytes, tuple[float, float]] | None = None
        try:
            for turn in range(1, self.settings.companion_max_steps + 1):
                size = size_of(shot.whole) if pixels else control.GRID
                sight = await self.identify(picture, frame[3], progress)
                if news := progress.see(*sight):
                    history[-1] += f"；结果：{news}"
                if guess and progress.opened(guess[0]):
                    await asyncio.to_thread(self.learn, *guess)
                if progress.placed and progress.in_world:
                    # The map was used up.
                    self.moved = None
                found, matches = progress.found, progress.needed()
                step = progress.next_step(size)
                if progress.repeated == MOST_MISSES:
                    aborted = "同一步试了几次都没成，我先停下来。"
                    if progress.placed:
                        # All is done, and the model only waits for the portals. Or the button does nothing.
                        aborted = progress.result
                    if progress.unknown:
                        thing = landmarks.KNOWN[progress.unknown][0]
                        aborted = (
                            f"没找到{thing}。把鼠标停在它上面，按住键说“记住这个是{thing}”，"
                            "以后我就认得了。"
                        )
                    note(aborted)
                    break
                marked = (
                    await asyncio.to_thread(landmarks.annotate, shot, matches)
                    if matches
                    else shot
                )
                pieces = self.adviser.ask(
                    # The past comes before the present: what stands last weighs most.
                    with_facts(question.question, self.journal.situation(now), marked)
                    + control.pointed(
                        pressed_at,
                        size,
                        "" if history or progress.this else question.question,
                    )
                    + control.so_far(history)
                    + landmarks.hint(matches, size)
                    + panels.describe(found, size, progress.missing)
                    + (
                        control.next_round(question.question, str(progress))
                        if history
                        else ""
                    )
                    + step,
                    marked or (),
                    self.lately(now),
                    system=control.prompt(size if pixels else None),
                )
                reply = "".join([piece async for piece in pieces])
                note(f"模型：{reply.strip()[:300]!r}")
                actions, plain = control.parse(reply)
                record = []
                if thought := control.thought(reply):
                    self.show(thought)
                    if not progress.goal:
                        # Where the program knows the way, an old thought only leads a small model back to it.
                        record.append(thought)
                if not actions and (plain or not thought):
                    await self.speak_answer(question, plain or reply, now, elapsed_ms)
                    return
                if len(actions) == 1 and actions[0].name == "done":
                    said = actions[0].args or plain or progress.result
                    await self.speak_answer(question, said, now, elapsed_ms)
                    return
                # Where this round's clicks went.
                clicks: list[tuple[float, float]] = []
                settle = control.SETTLE_SECONDS
                for number, action in enumerate(actions, 1):
                    if action.name == "done":
                        # A done written with other actions waits for a fresh screenshot.
                        continue
                    current, front = self.desktop.front_app()
                    if current != process:
                        note(
                            f"前台已切换：{front!r}（pid {current}），游戏 pid {process}，停止操作"
                        )
                        aborted = "游戏不在前台或窗口已关闭，已停止操作。"
                        break
                    try:
                        await control.perform(action, frame, size, held)
                        note(f"动作：{action.line}")
                        key = action.args.lower()
                        if action.name == "hold":
                            held.append(key)
                        elif action.name == "release" and key in held:
                            held.remove(key)
                        elif action.name == "key":
                            progress.pressed(key)
                        at = control.clicked(action, size)
                        if at:
                            clicks.append(at)
                            if progress.in_atlas and found.item(at):
                                look = await asyncio.to_thread(
                                    looks.item, picture.jpeg, at, found
                                )
                                self.moved = look, progress.node
                            ctrl = control.moves_items((*action.modifiers, *held))
                            progress.clicked(at, ctrl)
                        record.append(f"做了 {control.brief(action)}")
                        turns = at and (
                            found.turns(at)
                            or progress.node == at
                            or any(match.covers(at) for match in matches)
                        )
                        if turns or progress.closing and not progress.in_world:
                            # The places the model has seen are gone, and the game takes a moment to show the new ones.
                            settle *= 2
                            if any(
                                later.name not in ("done", "wait")
                                for later in actions[number:]
                            ):
                                record.append("画面会变，后面的动作没有执行")
                            break
                    except Exception as error:
                        note(f"动作失败：{action.line}：{error}")
                        record.append(f"{control.brief(action)} 失败了：{error}")
                        break
                history.append(f"第 {turn} 轮：" + "；".join(record))
                if aborted:
                    note(aborted)
                    break
                await asyncio.sleep(settle)
                fresh = await self.look(process)
                if fresh is None:
                    aborted = "找不到游戏窗口，已停止操作。"
                    note(aborted)
                    break
                walks = any(
                    match.landmark.name in landmarks.IN_WORLD and match.covers(at)
                    for match in matches
                    for at in clicks
                )
                guess = None
                if progress.unknown and len(clicks) == 1:
                    guess, walks = (progress.unknown, picture.jpeg, clicks[0]), True
                if walks:
                    fresh, opened = await self.arrive(
                        process, fresh, picture.jpeg, clicks[-1], found
                    )
                    if fresh is None:
                        aborted = "找不到游戏窗口，已停止操作。"
                        note(aborted)
                        break
                    if not opened:
                        progress.entering = False
                        history[-1] += f"；等了 {WALK_SECONDS:.0f} 秒，没看到窗口打开"
                pointers = picture.pointer, fresh[2].pointer
                missed = [
                    panel_unchanged(shot.whole, fresh[0].whole, at, pointers)
                    for at in clicks
                ]
                if missed and all(missed):
                    misses += 1
                    history[-1] += "；画面没有变化，没点中或点了没用"
                    note("点击没有效果")
                elif clicks:
                    misses = 0
                shot, frame, picture = fresh
                if misses == MOST_MISSES:
                    aborted = "点了几次画面都没有变化，我先停下来。"
                    note(aborted)
                    break
            else:
                await self.speak_answer(question, "这一轮操作先到这里。", now, elapsed_ms)
                return
            await self.speak_answer(question, aborted, now, elapsed_ms)
        finally:
            # Never leave a held key down if the request stops early.
            for key in held:
                try:
                    control.key_up(key)
                except Exception:
                    pass

    async def find(self, picture, height: float):
        """The open windows in a screenshot, what the player has taught, and the nodes of the Atlas."""
        return await asyncio.gather(
            asyncio.to_thread(panels.read, picture.jpeg, height, picture.pointer),
            asyncio.to_thread(landmarks.match_all, picture.jpeg),
            asyncio.to_thread(atlas.read, picture.jpeg),
        )

    async def identify(self, picture, height: float, progress: Progress):
        """What `find` gives, with the maps in the inventory and the Activate button, and whether that was found."""
        found, matches, nodes = await self.find(picture, height)
        if not progress.seen or progress.found.chosen == found.chosen:
            # Right after a click on another kind the grid can still show the one before.
            await asyncio.to_thread(self.looks.learn, picture.jpeg, found)
        maps = await asyncio.to_thread(self.looks.maps, picture.jpeg, found)
        found, button = found._replace(bag_maps=maps), None
        # Maps also lie in the small cells of other windows.
        if self.moved and (nodes or progress.entered):
            button = await asyncio.to_thread(
                atlas.button, picture.jpeg, *self.moved, found.edge
            )
        if button:
            activate = landmarks.named(landmarks.ACTIVATE, button)
            others = [m for m in matches if m.landmark.name != landmarks.ACTIVATE]
            matches = [*others, activate]
        note(
            f"画面：{panels.summary(found)}{landmarks.summary(matches)}{atlas.summary(nodes)}"
        )
        return found, matches, nodes, button is not None

    def learn(self, name: str, jpeg: bytes, at: tuple[float, float]) -> None:
        """Remembers what a thing looked like that was not recognized, but whose click has opened its window."""
        try:
            saved = landmarks.remember(name, jpeg, at, again=True)
        except ValueError as error:
            note(f"没记住物体：{error}")
        else:
            note(f"自己记住了物体：{saved.label} -> {saved.crop}")

    async def arrive(
        self,
        process: int,
        looked,
        jpeg: bytes,
        at: tuple[float, float],
        before: panels.Panels,
    ):
        """Looks again until a click on a thing in the world has opened its window. Gives the last look, and whether it
        has.

        The click was at a point of the picture `jpeg`, with the windows `before`. They can stay open for a while.
        """
        until = time.perf_counter() + WALK_SECONDS
        spot = await asyncio.to_thread(landmarks.spot, jpeg, at, before.edge)
        while looked is not None:
            _, frame, picture = looked
            found, _, nodes = await self.find(picture, frame[3])
            opened = (
                bool(nodes)
                or bool(found.kinds) > bool(before.kinds)
                or any(found.bag_cell) > any(before.bag_cell)
                # Another window covers the world, such as an Atlas with a few nodes.
                or not await asyncio.to_thread(landmarks.in_sight, spot, picture.jpeg)
            )
            if opened or time.perf_counter() > until:
                return looked, opened
            await asyncio.sleep(control.SETTLE_SECONDS)
            looked = await self.look(process)
        return None, False

    async def speak_answer(
        self, question: Question, text: str, now: datetime, elapsed_ms
    ) -> None:
        async def pieces():
            yield text

        async for sentence in sentences(pieces()):
            question.first_ms = question.first_ms or elapsed_ms()
            question.answer += sentence
            self.speaker.say(sentence, question.answer)
        if not question.answer:
            raise RuntimeError("the reply was empty")
        question.status = "answered"
        self.recent.append((now, Exchange(question.question, question.answer)))

    async def look(
        self, process: int
    ) -> tuple[Shot, tuple[float, float, float, float], object] | None:
        """The one picture that goes with a held key: the game's window, and nothing else of the screen."""
        try:
            picture = await asyncio.to_thread(self.desktop.capture, process)
            shot = await asyncio.to_thread(prepare, picture.jpeg, picture.pointer)
            if self.captions is not None:
                self.captions.place(picture.frame)
            if self.settings.dump_dir:
                save(shot, Path(self.settings.dump_dir))
            return shot, picture.frame, picture
        # A question without a picture can still be answered.
        except Exception as error:
            note(f"截图出错：{error!r}")
            self.blind = str(error)
            return None

    def microphone_changed(self, active: bool, message: str) -> None:
        if active:
            key = KEYS[self.settings.companion_key].label
            note(f"就绪：游戏里按住 {key} 说话，松开等回答，轻按一下让它闭嘴")
            self.speaker.say("副驾驶就绪。")
        elif message:
            note(f"麦克风断开，稍后重试：{message}")
            self.show(f"麦克风断开：{message}")

    async def follow_log(self) -> None:
        while True:
            self.read_log()
            self.local.mind(wild(self.journal.state.area_id))
            if self.log is None and not self.settings.companion_log:
                await self.ask_for_log()
            await asyncio.sleep(POLL_SECONDS)

    async def ask_for_log(self) -> None:
        """Asks the system where the game in front writes its log. Not every copy of the game does it at the same place."""
        process, app = self.desktop.front_app()
        due = self.asked is None or time.monotonic() > self.asked + ASK_SECONDS
        if not due or not self.is_game(app):
            return
        if path := await asyncio.to_thread(log_of, process):
            note(f"游戏正在写 {path}。先读以前的，第一次可能要十几秒")
            # Whatever goes wrong here is told by `read_log`.
            with contextlib.suppress(OSError, sqlite3.Error):
                while self.journal.catch_up(path):
                    # The key works meanwhile.
                    await asyncio.sleep(0)
        self.opened, self.asked = path, time.monotonic()

    def read_log(self) -> None:
        """Takes in what the game has written, and announces a new map."""
        problem = ""
        try:
            path = find_log(self.settings.companion_log) or self.opened
            if path is None and self.asked is None:
                problem = "找不到 Client.txt，等游戏写日志"
            elif path is None:
                problem = "找不到 Client.txt，前台的游戏也没有开着它。请把它的路径填进 companion_log"
            else:
                news = self.journal.read_log(path)
        except (OSError, sqlite3.Error) as error:
            problem = f"读日志出错：{error!r}"
        if problem:
            if problem != self.log_error:
                note(problem)
            self.log_error = problem
            return
        self.log_error = ""
        if path != self.log:
            # Everything up to here is history.
            self.log = path
            note(f"日志：{path}")
        elif news.runs:
            self.announce(news.runs[-1])

    def announce(self, run_id: int) -> None:
        run = self.journal.run(run_id)
        if run["kind"] != "map":
            return
        session = self.journal.session(self.now())
        count = sum(run["kind"] == "map" for run in session)
        text = f"第 {count} 张，{run['area_name']}。"
        times, deaths = self.journal.record(run)
        if deaths:
            text += f"以前打过 {times} 次，死过 {deaths} 次。"
        note(text)
        asking = self.question is not None and not self.question.done()
        if self.settings.companion_announce and not asking:
            self.speaker.say(text)


def save(shot: Shot, folder: Path) -> None:
    """Keeps the pictures as the model gets them."""
    folder.mkdir(parents=True, exist_ok=True)
    for part, jpeg in shot._asdict().items():
        (folder / f"{datetime.now():%Y%m%d-%H%M%S}-{part}.jpg").write_bytes(jpeg)


def speech_command(settings: Settings) -> list[str]:
    """The macOS program that reads its input aloud, with the voice to use. Empty when nothing is to be said."""
    if not settings.companion_speech or shutil.which("say") is None:
        return []
    voice = settings.companion_voice
    if not voice:
        listing = subprocess.run(
            ["say", "-v", "?"], capture_output=True, encoding="utf-8", timeout=10
        ).stdout
        voice = mandarin_voice(listing)
    command = ["say"]
    if voice:
        command += ["-v", voice]
    if settings.companion_rate:
        command += ["-r", str(settings.companion_rate)]
    return command


async def run(settings: Settings) -> None:
    """The companion, until it is stopped."""
    # Only a Mac has what this module needs.
    from companion import macos

    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)
    key = KEYS[settings.companion_key]
    missing = macos.missing_permissions(key)
    if settings.companion_control:
        missing += macos.missing_control_permission()
    for permission in missing:
        note(
            f"缺少权限：{permission}。在 系统设置 → 隐私与安全性 里允许终端，然后重启终端。"
        )
    journal = Journal(DATABASE, names(settings.companion_character))
    captions = Captions(macos.main_display()) if settings.status_bar else None
    async with httpx.AsyncClient(timeout=httpx.Timeout(REQUEST_SECONDS, connect=10.0)) as http:
        speaker = Speaker(
            speech_command(settings), captions.show if captions else lambda text: None
        )
        companion = Companion(settings, journal, http, macos, speaker, captions)
        if settings.companion_control:
            companion.reads = await asyncio.to_thread(ocr.ready)
            if not companion.reads:
                note(f"{ocr.MISSING}。没有它就不能兑换，每一步也都要传截图，会慢很多。")
        microphone = Microphone(companion.hear, companion.microphone_changed)
        note("正在读游戏日志，第一次可能要十几秒")
        companion.read_log()
        listener = macos.KeyListener(
            key,
            lambda: loop.call_soon_threadsafe(companion.press),
            lambda: loop.call_soon_threadsafe(companion.release),
        )
        try:
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(microphone.keep_open())
                tasks.create_task(companion.follow_log())
                tasks.create_task(companion.injected())
        finally:
            listener.stop()
            speaker.stop()
            await companion.end()
            if captions is not None:
                await asyncio.to_thread(captions.close)
            journal.close()
