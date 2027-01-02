"""What the companion asks the model, and what it makes of the reply."""

from __future__ import annotations

import asyncio
import base64
import json
import threading
from collections.abc import AsyncIterator, Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
import pytest
from companion import answer
from companion.answer import (
    SYSTEM_PROMPT,
    Adviser,
    Exchange,
    sentences,
    with_facts,
)
from companion.pictures import Shot
from gateway.config import Settings


def settings(**values: object) -> Settings:
    defaults = {"executor_base_url": "http://model/v1", "executor_model": "some-model"}
    return Settings(**(defaults | values))


def chunk(**values: object) -> str:
    return f"data: {json.dumps(values)}\n\n"


def text_chunk(text: str) -> str:
    return chunk(choices=[{"delta": {"content": text}}])


def ask(
    options: Settings, reply: httpx.Response, *question: object
) -> tuple[list[str], dict, httpx.Request]:
    """The pieces of the reply, the body of the request, and the request."""
    requests: list[httpx.Request] = []

    def serve(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return reply

    async def run() -> list[str]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as http:
            return [piece async for piece in Adviser(http, options).ask(*question)]

    pieces = asyncio.run(run())
    return pieces, json.loads(requests[0].read()), requests[0]


def test_a_question_goes_out_with_its_pictures_and_what_was_said_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EXECUTOR_API_KEY", " secret ")
    reply = httpx.Response(
        200,
        text=": hello\n\n"
        + chunk(choices=[{"delta": {"role": "assistant"}}])
        + text_chunk("能打。")
        + chunk(choices=[], usage={"total_tokens": 3})
        + "data: [DONE]\n\n",
    )
    pieces, body, request = ask(
        settings(),
        reply,
        "这张图呢？",
        Shot(b"whole", b"near"),
        [Exchange("上一张？", "不能打。")],
    )
    assert "".join(pieces) == "能打。"
    assert str(request.url) == "http://model/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer secret"
    images = [
        {
            "type": "image_url",
            "image_url": {
                "url": f"data:image/jpeg;base64,{base64.b64encode(image).decode()}"
            },
        }
        for image in (b"whole", b"near")
    ]
    assert body["messages"] == [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "上一张？"},
        {"role": "assistant", "content": "不能打。"},
        {"role": "user", "content": [*images, {"type": "text", "text": "这张图呢？"}]},
    ]
    assert body["model"] == "some-model" and body["stream"] is True
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert body["max_tokens"] == 300


def test_a_screenshot_model_of_its_own_gets_its_own_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EXECUTOR_API_KEY", "router")
    monkeypatch.delenv("VISION_API_KEY", raising=False)
    options = settings(
        vision_base_url="http://eyes/v1/", vision_model="eyes", vision_reasoning="low"
    )
    _, body, request = ask(options, httpx.Response(200, text=""), "？")
    assert str(request.url) == "http://eyes/v1/chat/completions"
    # The key of the other server must not leave for this one.
    assert "authorization" not in request.headers
    assert body["reasoning_effort"] == "low" and body["max_tokens"] == 2300
    assert "chat_template_kwargs" not in body


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(401, text="no key"),
        httpx.Response(200, text=chunk(error={"message": "overloaded"})),
    ],
)
def test_a_server_that_fails_raises(reply: httpx.Response) -> None:
    with pytest.raises((httpx.HTTPStatusError, RuntimeError), match="401|overloaded"):
        ask(settings(), reply, "？")


def test_the_model_learns_what_the_program_knows() -> None:
    text = with_facts("能打吗？", "第 3 张图", Shot(b"", b""))
    assert "第 3 张图" in text and "两张" in text and text.endswith("玩家问：能打吗？")
    assert "没截到" in with_facts("能打吗？", "", None)


@pytest.mark.parametrize(
    ("pieces", "said"),
    [
        (
            ["能", "打。小", "心反射，", "你抗性不够。"],
            ["能打。", "小心反射，你抗性不够。"],
        ),
        (["暴击 3.5 倍", "。It is 1.2x. Go"], ["暴击 3.5 倍。", "It is 1.2x.", "Go"]),
        (["“能打。”换图！？"], ["“能打。”", "换图！？"]),
        (["**结论**：能打\n\n- 第一\n- 第二"], ["结论：能打", "第一", "第二"]),
        (["<thi", "nk>先想想。再", "想</think>别", "打。"], ["别打。"]),
        (["<think>没有想完。"], []),
        ([" \n"], []),
    ],
)
def test_a_reply_is_read_sentence_by_sentence(
    pieces: list[str], said: list[str]
) -> None:
    async def reply() -> AsyncIterator[str]:
        for piece in pieces:
            yield piece

    async def run() -> list[str]:
        return [sentence async for sentence in sentences(reply())]

    assert asyncio.run(run()) == said


class Claude(HTTPServer):
    """Answers like the Messages API, as far as a streamed text needs it."""

    def __init__(self) -> None:
        self.bodies: list[dict] = []
        self.stop_reason = "end_turn"
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                size = int(self.headers["content-length"])
                outer.bodies.append(json.loads(self.rfile.read(size)))
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.end_headers()
                usage = {"input_tokens": 1, "output_tokens": 1}
                message = {
                    "id": "msg_1",
                    "type": "message",
                    "role": "assistant",
                    "model": outer.bodies[-1]["model"],
                    "content": [],
                    "stop_reason": None,
                    "stop_sequence": None,
                    "usage": usage,
                }
                for event in (
                    {"type": "message_start", "message": message},
                    {
                        "type": "content_block_start",
                        "index": 0,
                        "content_block": {"type": "text", "text": ""},
                    },
                    {
                        "type": "content_block_delta",
                        "index": 0,
                        "delta": {"type": "text_delta", "text": "能打。"},
                    },
                    {"type": "content_block_stop", "index": 0},
                    {
                        "type": "message_delta",
                        "delta": {
                            "stop_reason": outer.stop_reason,
                            "stop_sequence": None,
                        },
                        "usage": usage,
                    },
                    {"type": "message_stop"},
                ):
                    line = f"event: {event['type']}\ndata: {json.dumps(event)}\n\n"
                    self.wfile.write(line.encode())

            def log_message(self, *arguments: object) -> None:
                pass

        super().__init__(("127.0.0.1", 0), Handler)


@pytest.fixture
def claude(monkeypatch: pytest.MonkeyPatch) -> Iterator[Claude]:
    server = Claude()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    yield server
    server.shutdown()
    server.server_close()


async def ask_claude(model: str) -> str:
    async with httpx.AsyncClient() as http:
        adviser = Adviser(http, settings(vision_model=model))
        recent = [Exchange("上一张？", "不能打。")]
        images = Shot(b"whole", b"near")
        return "".join([piece async for piece in adviser.ask("？", images, recent)])


@pytest.mark.parametrize(
    ("model", "speed"),
    [
        ("claude-opus", {"output_config": {"effort": "low"}}),
        ("claude-sonnet", {"output_config": {"effort": "low"}}),
        ("claude-haiku", {"thinking": {"type": "disabled"}}),
    ],
)
def test_claude_is_asked_through_its_own_library(
    claude: Claude, model: str, speed: dict
) -> None:
    assert asyncio.run(ask_claude(model)) == "能打。"
    (body,) = claude.bodies
    assert body["model"] == model and body["system"] == SYSTEM_PROMPT
    assert [message["role"] for message in body["messages"]] == [
        "user",
        "assistant",
        "user",
    ]
    whole, near, text = body["messages"][-1]["content"]
    assert base64.b64decode(whole["source"]["data"]) == b"whole"
    assert base64.b64decode(near["source"]["data"]) == b"near"
    assert text == {"type": "text", "text": "？"}
    sent = {key: body[key] for key in ("thinking", "output_config") if key in body}
    assert sent == speed


def test_a_question_claude_declines_is_an_error(claude: Claude) -> None:
    claude.stop_reason = "refusal"
    with pytest.raises(RuntimeError, match="declined"):
        asyncio.run(ask_claude("claude-opus"))


def test_a_slow_first_piece_is_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(answer, "FIRST_PIECE_SECONDS", 0.05)
    requests: list[httpx.Request] = []

    def serve(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) == 1:
            async def slow():
                await asyncio.sleep(0.5)
                yield text_chunk("太慢了。").encode()

            return httpx.Response(200, content=slow())
        return httpx.Response(200, text=text_chunk("能打。") + "data: [DONE]\n\n")

    async def run() -> list[str]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as http:
            return [piece async for piece in Adviser(http, settings()).ask("？")]

    assert asyncio.run(run()) == ["能打。"]
    assert len(requests) == 2


def test_the_last_try_waits_longer_than_the_watchdog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(answer, "FIRST_PIECE_SECONDS", 0.05)
    requests: list[httpx.Request] = []

    def serve(request: httpx.Request) -> httpx.Response:
        requests.append(request)

        async def slow():
            await asyncio.sleep(0.12)
            yield text_chunk("慢慢来。").encode()
            yield b"data: [DONE]\n\n"

        return httpx.Response(200, content=slow())

    async def run() -> list[str]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as http:
            return [piece async for piece in Adviser(http, settings()).ask("？")]

    assert asyncio.run(run()) == ["慢慢来。"]
    assert len(requests) == 3
