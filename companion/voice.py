"""Ears and mouth: the microphone, the speech recognizer, and the voice that comes with macOS."""

from __future__ import annotations

import array
import asyncio
import io
import re
import wave
from collections.abc import Callable, Sequence

import httpx
from gateway.native_client import NativeDesktopClient

SAMPLE_RATE = 16000
# Quieter than a whisper. A Mac that does not allow the microphone delivers zeros.
SILENT_RMS = 80
# Between two attempts to open a microphone that was lost. It doubles until one attempt lasts.
FIRST_WAIT_SECONDS, LONGEST_WAIT_SECONDS = 1, 30
STEADY_SECONDS = 60


class Microphone(NativeDesktopClient):
    """The gateway's native microphone without the gateway: the sound goes to a function of this process."""

    def __init__(
        self, hear: Callable[[bytes], None], changed: Callable[[bool, str], None]
    ) -> None:
        # Only run() opens this address, and nothing here calls it.
        super().__init__("ws://127.0.0.1")
        self.hear, self.changed = hear, changed
        self.lost = asyncio.Event()

    async def report_mic(self, active: bool, message: str = "") -> None:
        if not active:
            self.lost.set()
        # The gateway also takes typed commands. There is nothing to type here.
        self.changed(active, message.split("；仍可输入文字指令")[0])

    async def send_pcm(self, pcm: bytes) -> None:
        await self.audio_ready.wait()
        if self.mic_active:
            self.hear(pcm)

    async def keep_open(self) -> None:
        """Opens the microphone, and opens it again when it is lost, as it is whenever a headset comes or goes."""
        clock, wait = asyncio.get_running_loop().time, FIRST_WAIT_SECONDS
        try:
            while True:
                opened = clock()
                self.lost.clear()
                await self.set_microphone(True)
                await self.lost.wait()
                if clock() - opened > STEADY_SECONDS:
                    wait = FIRST_WAIT_SECONDS
                await asyncio.sleep(wait)
                wait = min(2 * wait, LONGEST_WAIT_SECONDS)
        finally:
            await self.stop_capture()


def loudness(pcm: bytes) -> float:
    """The root mean square of 16-bit samples: 0 for silence, a few thousand for speech close to a microphone."""
    samples = array.array("h", pcm)
    return (sum(sample * sample for sample in samples) / max(1, len(samples))) ** 0.5


def wav(pcm: bytes) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(SAMPLE_RATE)
        file.writeframes(pcm)
    return output.getvalue()


def only_vocabulary(text: str, vocabulary: str) -> bool:
    """True for a list of names from the vocabulary: Qwen3-ASR reads its prompt back when it hears only noise."""
    terms = {term.strip().casefold() for term in vocabulary.split(",")}
    parts = [part.strip().casefold() for part in re.split(r"[,，、。.]+", text)]
    parts = [part for part in parts if part]
    return len(parts) >= 2 and all(part in terms for part in parts)


async def recognize(
    http: httpx.AsyncClient, base_url: str, model: str, vocabulary: str, pcm: bytes
) -> str:
    """What was said, or an empty string."""
    data = {"model": model}
    if "qwen3-asr" in model.lower():
        # Other models reject a prompt or take it for an instruction.
        data["prompt"] = vocabulary
    reply = await http.post(
        f"{base_url}/audio/transcriptions",
        files={"file": ("question.wav", wav(pcm), "audio/wav")},
        data=data,
    )
    text = (reply.raise_for_status().json().get("text") or "").strip()
    return "" if only_vocabulary(text, vocabulary) else text


def mandarin_voice(listing: str) -> str:
    """The best Mandarin voice in the output of say -v '?', or an empty string."""
    voices = re.findall(r"^(.+?)\s+([a-z]{2}_[A-Z]{2})\s+#", listing, re.M)

    def rank(voice: tuple[str, str]) -> tuple[bool, ...]:
        name, language = voice
        return (
            language != "zh_CN",
            "Premium" not in name,
            "Enhanced" not in name,
            not name.startswith(("Tingting", "Ting-Ting", "婷婷")),
        )

    mandarin = [voice for voice in voices if voice[1] in ("zh_CN", "zh_TW")]
    return min(mandarin, key=rank)[0] if mandarin else ""


class Speaker:
    """Says one sentence after the other, and shows the text that goes with it when its turn has come."""

    def __init__(self, command: Sequence[str], show: Callable[[str], None]) -> None:
        # The program that reads its input aloud; without one, the text is only shown.
        self.command, self.show = command, show
        self.waiting: list[tuple[str, str]] = []
        self.task: asyncio.Task[None] | None = None

    @property
    def busy(self) -> bool:
        return self.task is not None and not self.task.done()

    def say(self, sentence: str, text: str = "") -> None:
        if not self.command:
            self.show(text or sentence)
            return
        self.waiting.append((sentence, text or sentence))
        if not self.busy:
            self.task = asyncio.create_task(self._speak())

    async def _speak(self) -> None:
        while self.waiting:
            sentence, text = self.waiting.pop(0)
            self.show(text)
            # The sentence is no argument, because one that starts with a dash would be an option.
            process = await asyncio.create_subprocess_exec(
                *self.command, stdin=asyncio.subprocess.PIPE
            )
            try:
                await process.communicate(sentence.encode())
            finally:
                if process.returncode is None:
                    process.terminate()

    def stop(self) -> None:
        """Falls silent in the middle of a word."""
        self.waiting.clear()
        if self.task is not None:
            self.task.cancel()
            self.task = None
