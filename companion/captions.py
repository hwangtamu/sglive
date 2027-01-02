"""Text over the game, in the subtitles of the gateway's status bar."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from gateway.bar import BarProcess

ROOT = Path(__file__).resolve().parents[1]
# How far down the left edge of the game: below the buffs and the party, above the chat.
DOWN = 0.28

Frame = tuple[float, float, float, float]


class Captions:
    """Each text replaces the one before it and disappears after a few seconds. Clicks go through to the game."""

    def __init__(self, frame: Frame) -> None:
        self.bar = BarProcess(
            subprocess.Popen(
                [sys.executable, "-m", "gateway.bar_macos", "--controls"],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                cwd=ROOT,
            )
        )
        # A locked bar shows none of its buttons, only its subtitles.
        self.bar.send({"type": "pointer_lock", "id": 1})
        self.frame: Frame | None = None
        self.place(frame)

    def place(self, frame: Frame) -> None:
        """Moves the text to the window with this left, top, width and height."""
        if frame == self.frame:
            return
        self.frame = frame
        left, top, width, height = frame
        point = [left + 0.01 * width, top + DOWN * height]
        # The bar takes a new point only when a session starts.
        self.bar.send({"type": "session_state", "connected": False})
        self.bar.send(
            {"type": "session_state", "connected": True, "desktop_point": point}
        )

    def show(self, text: str) -> None:
        self.bar.send({"type": "assistant_message", "kind": "progress", "text": text})

    def close(self) -> None:
        self.bar.close()
