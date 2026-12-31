"""The companion on Windows, where the player types what they want: into a box over the game, or into the console.

One tap on the companion's key opens the box. While the companion is at work, the same tap stops it.
"""

from __future__ import annotations

import asyncio
import faulthandler
import sys
import threading
import time
import traceback
from collections.abc import Callable, Sequence
from pathlib import Path

import httpx
from companion import control, ocr, windows
from companion.app import (
    DATABASE,
    REQUEST_SECONDS,
    STOPPED,
    Companion,
    names,
    note,
)
from companion.journal import Journal
from companion.keys import KEYS
from companion.voice import Speaker
from companion.windows_overlay import Overlay
from gateway.config import Settings

# What is printed also goes here, and so many of the older ones stay, because a restart often follows what went wrong.
# The log of the Mac has another name: whoever keeps that one in git would get the two mixed up.
LOG = Path(__file__).resolve().parents[1] / "logs/windows.log"
OLD_LOGS = 5
# Whoever holds the key longer than this uses it in the game.
LONGEST_TAP = 0.5


class Both:
    """Writes to the console and to the log."""

    def __init__(self, console, file) -> None:
        self.console, self.file = console, file
        self.encoding = "utf-8"

    def write(self, text: str) -> int:
        if self.console is not None:
            self.console.write(text)
        return self.file.write(text)

    def flush(self) -> None:
        if self.console is not None:
            self.console.flush()
        self.file.flush()

    def isatty(self) -> bool:
        return self.console is not None and self.console.isatty()


def keep_log() -> None:
    """Has everything that is printed written down as well."""
    LOG.parent.mkdir(exist_ok=True)
    older = [LOG.with_suffix(f".{number}.log") for number in range(1, OLD_LOGS + 1)]
    for old, new in reversed(list(zip([LOG, *older], older))):
        if old.exists():
            old.replace(new)
    file = LOG.open("w", encoding="utf-8", buffering=1)
    sys.stdout, sys.stderr = Both(sys.stdout, file), Both(sys.stderr, file)
    # A crash in native code, a ctypes callback say, ends the process without a Python error. This way the log
    # at least holds where it happened, instead of just stopping.
    faulthandler.enable(file=file)


def listen(take: Callable[[str], None]) -> None:
    """Hands over each line that is typed into the console, from a thread of its own."""

    def read() -> None:
        try:
            # What Python makes of the console is locked while somebody waits for a line, and Python cannot end then.
            console = open("CONIN$", "rb", buffering=0)
        except OSError:
            return
        windows.keep_going()
        while line := console.read(4096):
            if text := line.decode("utf-8", "replace").strip():
                take(text)

    threading.Thread(target=read, daemon=True).start()


class Tap:
    """The companion's key: it stops what is being done, or opens the box."""

    def __init__(self, companion: Companion, overlay: Overlay | None) -> None:
        self.companion, self.overlay = companion, overlay
        self.label = KEYS[companion.settings.companion_key].label
        self.at, self.idle = 0.0, False

    def pressed(self) -> None:
        self.at, self.idle = time.monotonic(), not self.companion.halt()
        if not self.idle:
            note("按键：停下来了")
            self.companion.show(f"{STOPPED}再按一下 {self.label} 可以打字。")
            return
        # A key that goes down elsewhere can come up in the game, for example when the player switches to it.
        self.idle = self.in_game()

    def released(self) -> None:
        tapped = time.monotonic() - self.at < LONGEST_TAP
        if self.overlay is None or not (tapped and self.idle and self.in_game()):
            return
        if not self.overlay.open:
            if windows.exclusive():
                note(windows.EXCLUSIVE)
            self.overlay.place(windows.largest_window(windows.front_app()[0])[1])
        self.overlay.ask()

    def in_game(self) -> bool:
        if self.overlay is not None and self.overlay.open:
            return True
        return self.companion.is_game(windows.front_app()[1])


async def run(settings: Settings, wishes: Sequence[str] = ()) -> None:
    """The companion, until it is stopped. If there are wishes, it does these and ends."""
    if not windows.first():
        # Two of them would both do what the player says.
        raise RuntimeError("副驾驶已经开着了，不用再开一个。")
    loop = asyncio.get_running_loop()
    key = KEYS[settings.companion_key]
    journal = Journal(DATABASE, names(settings.companion_character))
    timeout = httpx.Timeout(REQUEST_SECONDS, connect=10.0)
    async with httpx.AsyncClient(timeout=timeout) as http:

        def write(text: str) -> None:
            loop.call_soon_threadsafe(companion.write, text)

        overlay = None
        if settings.status_bar:
            overlay = Overlay(windows.main_display(), write)
            if not overlay.hidden:
                note(
                    "这个 Windows 不能把字幕排除在截图之外，所以不显示字幕，只在这里写"
                )
        # Nothing is read aloud here so far.
        speaker = Speaker([], overlay.show if overlay else lambda text: None)
        companion = Companion(settings, journal, http, windows, speaker, overlay)
        if settings.companion_control:
            if freed := control.release_left_over():
                note(f"上次没松开的键，现在松开了：{'、'.join(freed)}")
            companion.reads = await asyncio.to_thread(ocr.ready)
            if not companion.reads:
                note(f"{ocr.MISSING}。没有它就不能兑换，每一步也都要传截图，会慢很多。")
            elif ocr.speed:
                note(f"读一屏字：{ocr.speed}，用快的那个")
                ocr.tell = note
        else:
            note(
                "只看不动：sglive.yaml 里的 companion_control 没有打开，我只回答问题，不操作"
            )
        note("正在读游戏日志，第一次可能要十几秒")
        companion.read_log()
        tap = Tap(companion, overlay)
        listener = windows.KeyListener(
            key,
            lambda: loop.call_soon_threadsafe(tap.pressed),
            lambda: loop.call_soon_threadsafe(tap.released),
        )
        listen(write)
        note(
            f"就绪：在游戏里按一下 {key.label}，打字说要做什么，回车发送。也可以直接在这个窗口里打字。"
            f"我在操作的时候，再按一下 {key.label} 就停"
        )
        companion.show(f"副驾驶就绪。按一下 {key.label} 打字告诉我要做什么。")
        try:
            async with asyncio.TaskGroup() as tasks:
                following = tasks.create_task(companion.follow_log())
                if wishes:
                    # A portal can change the area during a command-line request too.
                    for wish in wishes:
                        companion.write(wish)
                        # What went wrong is written down, not swallowed: an end without a word in the log
                        # looks like a crash, and nobody can tell afterwards what it was.
                        for error in await asyncio.gather(
                            companion.question, return_exceptions=True
                        ):
                            if isinstance(error, Exception):
                                note(f"这件事没做成：{error!r}")
                                traceback.print_exception(error)
                    following.cancel()
                else:
                    tasks.create_task(companion.injected())
        finally:
            listener.stop()
            speaker.stop()
            await companion.end()
            if overlay is not None:
                await asyncio.to_thread(overlay.close)
            journal.close()
