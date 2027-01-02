"""Writes a Client.txt the way Path of Exile 1 does, for the companion's tests."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

HIDEOUT = "HideoutCourts"


class GameLog:
    """A log with a clock of its own. Every line is written `after` seconds after the one before it."""

    def __init__(self, path: Path, now: datetime = datetime(2026, 12, 20, 20)) -> None:
        self.path = path
        self.now = now
        path.touch()

    def raw(self, text: str) -> None:
        with open(self.path, "a", encoding="utf-8", newline="") as file:
            file.write(text)

    def line(self, message: str, after: float = 0, level: str = "INFO") -> None:
        self.now += timedelta(seconds=after)
        stamp = f"{self.now:%Y/%m/%d %H:%M:%S}"
        self.raw(f"{stamp} 76768828 2caa233f [{level} Client 29396] {message}\r\n")

    def open_client(self, after: float = 0) -> None:
        self.now += timedelta(seconds=after)
        self.raw(f"{self.now:%Y/%m/%d %H:%M:%S} ***** LOG FILE OPENING *****\r\n")

    def enter(
        self,
        area_id: str,
        seed: int,
        after: float = 0,
        level: int = 83,
        name: str | None = None,
    ) -> None:
        self.line(
            f'Generating level {level} area "{area_id}" with seed {seed}',
            after,
            "DEBUG",
        )
        if name:
            self.line(f": You have entered {name}.", 2)

    def hideout(self, after: float = 0) -> None:
        self.enter(HIDEOUT, 1, after, 20, "Elegant Hideout")

    def dies(self, name: str, after: float = 0) -> None:
        self.line(f": {name} has been slain.", after)
