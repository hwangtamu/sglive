"""The model on this computer, which is only there while somebody needs it."""

from __future__ import annotations

import asyncio
import stat
import sys
from pathlib import Path

import httpx
import pytest
from companion import local
from companion.answer import Adviser
from companion.local import ASLEEP, NO_START, Asleep, Local
from gateway.config import Settings


class Server:
    """A model that is there once its script has run, and has to get ready first."""

    def __init__(self, up: bool = False, loads: int = 2) -> None:
        self.up, self.loads, self.works = up, loads, True
        self.ran: list[str] = []
        self.said: list[str] = []
        self.notes: list[str] = []
        self.http = httpx.AsyncClient(transport=httpx.MockTransport(self.serve))
        self.local = Local(
            self.http,
            "http://model/v1",
            "some-model",
            {},
            "start",
            "stop",
            self.said.append,
            self.notes.append,
        )
        self.local.run = self.run

    async def serve(self, request: httpx.Request) -> httpx.Response:
        if not self.up:
            raise httpx.ConnectError("nobody there")
        if request.url.path.endswith("completions") and self.loads:
            self.loads -= 1
            return httpx.Response(503)
        text = 'data: {"choices": [{"delta": {"content": "Yes."}}]}\n\n'
        return httpx.Response(200, text=text)

    async def run(self, script: str) -> object:
        self.ran.append(script)
        if script == "start":
            self.up = self.works
        else:
            self.up = False

        class Script:
            async def wait(self) -> int:
                return 0

        return Script()


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(local, "ASKS", 0.01)
    monkeypatch.setattr(local, "STARTS", 0.3)


def test_it_is_started_for_a_question_and_waited_for() -> None:
    async def run() -> None:
        server = Server()
        options = Settings(executor_base_url="http://model/v1", executor_model="m")
        adviser = Adviser(server.http, options)
        adviser.wake = server.local.wake
        assert [piece async for piece in adviser.ask("?")] == ["Yes."]
        assert server.ran == ["start"] and server.loads == 0 and server.said
        # It is there now.
        assert [piece async for piece in adviser.ask("?")] == ["Yes."]
        assert server.ran == ["start"]

    asyncio.run(run())


def test_it_is_stopped_once_when_the_player_goes_into_a_map() -> None:
    async def run() -> None:
        server = Server(up=True)
        server.local.mind(False)
        assert server.local.stopping is None
        server.local.mind(True)
        await server.local.stopping
        server.local.mind(True)
        await server.local.stopping
        assert server.ran == ["stop"]
        # Nobody starts it there.
        with pytest.raises(Asleep, match=ASLEEP):
            await server.local.wake()
        server.local.mind(False)
        await server.local.wake()
        assert server.ran == ["stop", "start"]

    asyncio.run(run())


def test_nothing_is_stopped_that_is_not_there() -> None:
    async def run() -> None:
        server = Server()
        server.local.mind(True)
        await server.local.stopping
        assert server.ran == []

    asyncio.run(run())


def test_a_start_that_fails_is_not_tried_again_at_once() -> None:
    async def run() -> None:
        server = Server()
        server.works = False
        for _ in range(2):
            with pytest.raises(Asleep, match=NO_START):
                await server.local.wake()
        assert server.ran == ["start"]

    asyncio.run(run())


def test_without_scripts_nothing_changes() -> None:
    async def run() -> None:
        server = Server()
        server.local.start = server.local.stop = ""
        await server.local.wake()
        server.local.mind(True)
        assert server.ran == [] and server.local.stopping is None

    asyncio.run(run())


@pytest.mark.skipif(sys.platform == "win32", reason="the script is one for a shell")
def test_a_real_script_is_run(tmp_path: Path) -> None:
    script, made = tmp_path / "start.sh", tmp_path / "made"
    script.write_text(f"#!/bin/sh\ntouch '{made}'\n")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)

    async def run() -> None:
        assert await (await Local.run(str(script))).wait() == 0

    asyncio.run(run())
    assert made.exists()
