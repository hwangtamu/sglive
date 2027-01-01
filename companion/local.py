"""A model that runs on this computer. It is started when somebody asks it something, and stopped when the player goes
into a map, because the game and the reading of the screen need the memory of the graphics card there.
"""

from __future__ import annotations

import asyncio
import contextlib
import subprocess
import sys
import time
from collections.abc import Callable

import httpx

# How long the model may take until it answers, how often it is asked, and how long a server can take to say that it is
# there. After a start that has failed nobody waits for another one so soon.
STARTS, ASKS, ANSWERS, FAILED = 240.0, 1.0, 2.0, 60.0
# How long its script may take to stop it.
STOPS = 60.0

ASLEEP = "模型在刷图时关着，给显卡省内存。回到藏身处再问我。"
STARTING = "模型没开，正在启动，要等一会儿……"
NO_START = "模型没能启动，这次没法回答。原因写在日志里了。"


class Asleep(RuntimeError):
    """The model is not there now. Says so in words for the player."""


class Local:
    """Starts and stops the model with the scripts of the player. Without them it does nothing."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        address: str,
        model: str,
        headers: dict[str, str],
        start: str,
        stop: str,
        show: Callable[[str], None],
        note: Callable[[str], None],
    ) -> None:
        self.http, self.address, self.model = http, address, model
        self.headers = headers
        self.start, self.stop = start.strip(), stop.strip()
        self.show, self.note = show, note
        # Whether the player is in a map or the like, and what stops the model because of that.
        self.outside = False
        self.stopping: asyncio.Task[None] | None = None
        self.failed: float | None = None
        # It is not stopped while it starts, and the other way round.
        self.lock = asyncio.Lock()

    async def there(self) -> bool:
        """Whether a server answers at all."""
        try:
            await self.http.get(
                f"{self.address}/models", headers=self.headers, timeout=ANSWERS
            )
        except httpx.TransportError:
            return False
        return True

    async def answers(self, seconds: float) -> bool:
        """Whether the model says something. A server can be there before its model is."""
        body = {
            "model": self.model,
            "max_tokens": 1,
            "messages": [{"role": "user", "content": "1"}],
        }
        try:
            reply = await self.http.post(
                f"{self.address}/chat/completions",
                json=body,
                headers=self.headers,
                timeout=seconds,
            )
        except httpx.TransportError:
            return False
        return reply.is_success

    async def wake(self) -> None:
        """Makes sure that the model is there, if it is one that can be started."""
        if not self.start:
            return
        async with self.lock:
            if await self.there():
                return
            if self.outside:
                raise Asleep(ASLEEP)
            now = time.monotonic()
            if self.failed is not None and now - self.failed < FAILED:
                raise Asleep(NO_START)
            self.note("本机的模型没开，启动它")
            self.show(STARTING)
            try:
                await self.run(self.start)
                while (left := now + STARTS - time.monotonic()) > 0:
                    if await self.there() and await self.answers(left):
                        taken = time.monotonic() - now
                        self.note(f"本机的模型启动好了，用了 {taken:.0f} 秒")
                        self.failed = None
                        return
                    await asyncio.sleep(ASKS)
                self.note(f"等了 {STARTS:.0f} 秒，本机的模型还没答话")
            except OSError as error:
                self.note(f"启动不了本机的模型：{error!r}")
            self.failed = time.monotonic()
            raise Asleep(NO_START)

    def mind(self, outside: bool) -> None:
        """Takes in where the player is. The model is stopped when they leave the town or the hideout."""
        left, self.outside = outside and not self.outside, outside
        if left and self.stop:
            self.stopping = asyncio.create_task(self.rest())

    async def rest(self) -> None:
        async with self.lock:
            # The player can be back already if it has just been started.
            if not self.outside or not await self.there():
                return
            self.note("进图了，关掉本机的模型，把显存让给游戏和认字")
            try:
                script = await self.run(self.stop)
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(script.wait(), STOPS)
            except OSError as error:
                self.note(f"关不掉本机的模型：{error!r}")

    @staticmethod
    async def run(script: str) -> asyncio.subprocess.Process:
        """Starts a script that goes on without this program, and that Ctrl+C in this window does not end."""
        if sys.platform == "win32":
            apart = {
                "creationflags": subprocess.CREATE_NEW_PROCESS_GROUP
                | subprocess.CREATE_NO_WINDOW
            }
        else:
            apart = {"start_new_session": True}
        nothing = asyncio.subprocess.DEVNULL
        return await asyncio.create_subprocess_exec(
            script, stdin=nothing, stdout=nothing, stderr=nothing, **apart
        )
