"""What happens when the key goes down, when it comes up, and when the game writes its log."""

from __future__ import annotations

import asyncio
import collections
import shutil
import signal
import sqlite3
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from companion import control, landmarks, panels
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
from companion.journal import Journal, Question
from companion.keys import KEYS
from companion.log import find_log
from companion.pictures import Shot, panel_unchanged, prepare, size_of
from companion.voice import (
    SILENT_RMS,
    Microphone,
    Speaker,
    loudness,
    mandarin_voice,
    recognize,
)
from gateway.config import Settings

DATABASE = Path(__file__).resolve().parents[1] / "results/companion/poe1.sqlite3"

# People start to speak as they press. A frame lasts 128 ms.
EARLIER_FRAMES = 3
# A shorter press only silences the companion.
TAP_SECONDS = 0.25
# The last syllable is still on its way from the microphone when the key comes up.
TAIL_SECONDS = 0.3
# start.sh starts the recognizer for at most 30 s of speech.
LONGEST_HOLD_SECONDS = 25
# From the release of the key to the end of the reply. Nobody waits longer in a fight.
ANSWER_SECONDS = 30
# A control task can take several screenshot-and-action rounds.
CONTROL_SECONDS = 180
# So many rounds in a row whose clicks change nothing, and the companion gives up.
MOST_MISSES = 3
# What "and that one?" can refer to.
RECENT_QUESTIONS = 4
RECENT_AGE = timedelta(minutes=10)
POLL_SECONDS = 0.5


def names(text: str) -> list[str]:
    """The names in a comma-separated setting."""
    return [name.strip() for name in text.replace("，", ",").split(",") if name.strip()]


def note(text: str) -> None:
    print(f"{datetime.now():%H:%M:%S} {text}", flush=True)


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
        self.apps = [squeezed(name) for name in names(settings.companion_apps)]
        self.now = datetime.now
        self.log: Path | None = None
        self.log_error = ""
        # The latest sound, and the sound of the question while the key is held. No other sound is kept.
        self.earlier: collections.deque[bytes] = collections.deque(
            maxlen=EARLIER_FRAMES
        )
        self.recording: list[bytes] | None = None
        self.released = asyncio.Event()
        self.question: asyncio.Task[None] | None = None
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

    async def ask(self, recording: list[bytes], released: asyncio.Event) -> None:
        """One question, from the held key to the last sentence of the answer."""
        tapped = await happens(released, TAP_SECONDS)
        process, app = self.desktop.front_app()
        if tapped or not any(name in squeezed(app) for name in self.apps):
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
            ):
                await self.answer(question, recording, look, released_at, process)
        # The player is in the middle of a game: whatever went wrong is told, and the next question gets its chance.
        except Exception as error:
            question.status = "failed"
            stage = "模型" if question.question else "语音识别"
            note(f"{stage}出错：{error!r}")
            self.speaker.say(f"{stage}出错了，这次没能回答。")
        finally:
            self.journal.add_question(question)
            note(
                f"问（{question.status}）：{question.question} | 答：{question.answer} | "
                f"松手后 {question.heard_ms} 毫秒听完，{question.first_ms} 毫秒开口"
            )

    async def answer(
        self,
        question: Question,
        recording: list[bytes],
        look: asyncio.Task[
            tuple[Shot, tuple[float, float, float, float], object] | None
        ],
        released_at: float,
        process: int,
    ) -> None:
        def elapsed_ms() -> int:
            return round((time.perf_counter() - released_at) * 1000)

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
        self.show(f"你：{question.question}")
        looked = await look
        shot = looked[0] if looked is not None else None
        question.picture = shot is not None
        now = self.now()
        if looked is not None and (name := landmarks.parse_remember(question.question)):
            saved = await asyncio.to_thread(
                landmarks.remember, name, looked[2].jpeg, looked[2].pointer
            )
            text = f"记住了，这是{saved.label}。"
            note(f"记住物体：{saved.label} -> {saved.crop}")
            question.answer = text
            question.status = "answered"
            self.speaker.say(text, text)
            self.recent.append((now, Exchange(question.question, text)))
            return
        if self.settings.companion_control and looked is not None:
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
            [exchange for at, exchange in self.recent if now - at < RECENT_AGE],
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
        # A line for each round: what the model meant to do, what was done, and what came of it.
        history: list[str] = []
        held: list[str] = []
        aborted = ""
        misses = 0
        pixels = uses_pixels(self.adviser.model)
        # Where "this" was when the player pressed the key.
        pressed_at = picture.pointer
        before: panels.Panels | None = None
        progress = panels.Progress(question.question)
        try:
            for turn in range(1, self.settings.companion_max_steps + 1):
                size = size_of(shot.whole) if pixels else control.GRID
                matches, found = await asyncio.gather(
                    asyncio.to_thread(landmarks.match_all, picture.jpeg),
                    asyncio.to_thread(
                        panels.read, picture.jpeg, frame[3], picture.pointer
                    ),
                )
                note(f"画面：{panels.summary(found)}")
                if before is not None and (news := panels.change(before, found)):
                    history[-1] += f"；结果：{news}"
                before = found
                progress.see(found)
                marked = (
                    await asyncio.to_thread(landmarks.annotate, shot, matches)
                    if matches
                    else shot
                )
                pieces = self.adviser.ask(
                    # The past comes before the present: what stands last weighs most.
                    with_facts(question.question, self.journal.situation(now), marked)
                    + control.pointed(
                        pressed_at, size, "" if history else question.question
                    )
                    + control.so_far(history)
                    + landmarks.hint(matches, size)
                    + panels.describe(found, size, progress.missing)
                    + (
                        control.next_round(question.question, str(progress))
                        if history
                        else ""
                    ),
                    marked or (),
                    [exchange for at, exchange in self.recent if now - at < RECENT_AGE],
                    system=control.prompt(size if pixels else None),
                )
                reply = "".join([piece async for piece in pieces])
                note(f"模型：{reply.strip()[:300]!r}")
                actions, plain = control.parse(reply)
                record = []
                if thought := control.thought(reply):
                    self.show(thought)
                    record.append(thought)
                if not actions and (plain or not thought):
                    await self.speak_answer(question, plain or reply, now, elapsed_ms)
                    return
                if len(actions) == 1 and actions[0].name == "done":
                    await self.speak_answer(
                        question, actions[0].args or plain or "好了。", now, elapsed_ms
                    )
                    return
                # Where this round's clicks went.
                clicks: list[tuple[float, float]] = []
                settle = control.SETTLE_SECONDS
                for number, action in enumerate(actions, 1):
                    if action.name == "done":
                        # A done written with other actions waits for a fresh screenshot.
                        continue
                    if self.desktop.front_app()[0] != process:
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
                        at = control.clicked(action, size)
                        if at:
                            clicks.append(at)
                        record.append(f"做了 {control.brief(action)}")
                        if at and found.turns(at):
                            # The places the model has seen are gone, and the game takes a moment to show the new ones.
                            settle *= 2
                            if any(later.name != "done" for later in actions[number:]):
                                record.append("格子里换了地图，后面的动作没有执行")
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
            await asyncio.sleep(POLL_SECONDS)

    def read_log(self) -> None:
        """Takes in what the game has written, and announces a new map."""
        problem = ""
        try:
            path = find_log(self.settings.companion_log)
            if path is None:
                problem = "找不到 Client.txt，等游戏写日志"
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
    async with httpx.AsyncClient(timeout=ANSWER_SECONDS) as http:
        speaker = Speaker(
            speech_command(settings), captions.show if captions else lambda text: None
        )
        companion = Companion(settings, journal, http, macos, speaker, captions)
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
        finally:
            listener.stop()
            speaker.stop()
            if companion.question is not None:
                companion.question.cancel()
                await asyncio.gather(companion.question, return_exceptions=True)
            if captions is not None:
                await asyncio.to_thread(captions.close)
            journal.close()
