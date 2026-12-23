"""The keys that can be held to ask."""

from __future__ import annotations

from dataclasses import dataclass

# Bits of an event's flags on macOS, from IOKit's IOLLEvent.h and Quartz: which side of the keyboard, and either side.
LEFT_CONTROL, RIGHT_CONTROL, CONTROL = 0x1, 0x2000, 1 << 18
LEFT_SHIFT, RIGHT_SHIFT, SHIFT = 0x2, 0x4, 1 << 17
LEFT_OPTION, RIGHT_OPTION, OPTION = 0x20, 0x40, 1 << 19


@dataclass(frozen=True)
class Key:
    label: str
    # A position on the keyboard, or the number of a mouse button.
    code: int
    mouse: bool = False
    # Only for a modifier: its own flag, that of its twin on the left, and the one that covers both.
    flag: int = 0
    twin_flag: int = 0
    either_flag: int = 0

    def held(self, flags: int) -> bool:
        """Whether the flags of an event say that this modifier is down."""
        if flags & (self.flag | self.twin_flag):
            return bool(flags & self.flag)
        # Some keyboards and remappers do not say which side it was.
        return bool(flags & self.either_flag)


# Command is left out on purpose: held together with a skill on Q or W it would quit or close the game.
KEYS = {
    "right_option": Key("右 Option", 61, False, RIGHT_OPTION, LEFT_OPTION, OPTION),
    "right_control": Key("右 Control", 62, False, RIGHT_CONTROL, LEFT_CONTROL, CONTROL),
    "right_shift": Key("右 Shift", 60, False, RIGHT_SHIFT, LEFT_SHIFT, SHIFT),
    "mouse4": Key("鼠标侧键 4", 3, mouse=True),
    "mouse5": Key("鼠标侧键 5", 4, mouse=True),
    "backtick": Key("` 键", 50),
    **{
        f"f{number}": Key(f"F{number}", code)
        for number, code in enumerate(
            (122, 120, 99, 118, 96, 97, 98, 100, 101, 109, 103, 111), 1
        )
    },
}
