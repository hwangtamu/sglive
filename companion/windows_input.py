"""Mouse and keyboard on Windows, sent in the way a real mouse and a real keyboard arrive.

A key is sent with its place on the keyboard and with what the keyboard's language makes of it, because a game can ask
for either of them. Nothing here waits: control.py knows how long a key has to be held.
"""

from __future__ import annotations

import ctypes
import functools
import math
from collections.abc import Sequence
from ctypes import wintypes

from companion.control import KEY_CODES, MODIFIERS

# The scan codes of the keys, row by row. Each number is that of the first key.
ROWS = {
    0x02: "1234567890-=",
    0x10: "qwertyuiop[]",
    0x1E: "asdfghjkl;'`",
    0x2B: "\\zxcvbnm,./",
}
NAMED = {
    "backspace": 0x0E,
    "tab": 0x0F,
    "enter": 0x1C,
    "space": 0x39,
    **{f"f{number}": 0x3A + number for number in range(1, 11)},
    "f11": 0x57,
    "f12": 0x58,
}
# These share their numbers with the keys of the number pad, and are told apart by a sign before them.
EXTENDED = {
    "home": 0x47,
    "up": 0x48,
    "pageup": 0x49,
    "left": 0x4B,
    "right": 0x4D,
    "end": 0x4F,
    "down": 0x50,
    "pagedown": 0x51,
    "forwarddelete": 0x53,
}
HELD = {"ctrl": 0x1D, "shift": 0x2A, "alt": 0x38}

# control.py speaks of a key by the number that a Mac gives it. For each of these the scan code, and whether it needs
# the sign.
SCAN_CODES = {
    **{
        KEY_CODES[key]: (first + place, False)
        for first, row in ROWS.items()
        for place, key in enumerate(row)
    },
    **{KEY_CODES[key]: (code, False) for key, code in NAMED.items()},
    **{KEY_CODES[key]: (code, True) for key, code in EXTENDED.items()},
    **{MODIFIERS[key][0]: (code, False) for key, code in HELD.items()},
}

MOUSE, KEYBOARD = 0, 1
MOVE, ABSOLUTE, WHOLE_DESKTOP, WHEEL = 0x0001, 0x8000, 0x4000, 0x0800
# What each step of a click is for the left and for the right button.
BUTTONS = {"Down": (0x0002, 0x0008), "Up": (0x0004, 0x0010)}
# What Windows calls the modifiers of the left side, and the left and the right button.
MODIFIER_KEYS, BUTTON_KEYS = {"alt": 0xA4, "ctrl": 0xA2, "shift": 0xA0}, (0x01, 0x02)
KEY_EXTENDED, KEY_UP, KEY_UNICODE, KEY_SCAN_CODE = 0x1, 0x2, 0x4, 0x8
# One notch of the wheel.
NOTCH = 120
# The left and the top of all screens together, how large they are, and whether the mouse buttons are swapped.
DESKTOP, SWAPPED = (76, 77, 78, 79), 23
# How to ask what the key at a place is, and what is set before the place of those that share theirs.
PLACE_TO_KEY, SHARED = 3, 0xE000
# The messages that switch an input method off in a window of another program, and how long it may take, in milliseconds.
IME_CONTROL, IME_COMMANDS, IME_WAIT = 0x0283, ((0x0006, 0), (0x0002, 0)), 200
ABORT_IF_HUNG = 0x0002


class MouseInput(ctypes.Structure):
    _fields_ = [
        ("x", wintypes.LONG),
        ("y", wintypes.LONG),
        ("data", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("extra", ctypes.c_size_t),
    ]


class KeyInput(ctypes.Structure):
    _fields_ = [
        ("key", wintypes.WORD),
        ("scan", wintypes.WORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("extra", ctypes.c_size_t),
    ]


class _Either(ctypes.Union):
    _fields_ = [("mouse", MouseInput), ("key", KeyInput)]


class Input(ctypes.Structure):
    _anonymous_ = ("either",)
    _fields_ = [("kind", wintypes.DWORD), ("either", _Either)]


@functools.cache
def _user32():
    # Only opened when something is sent, so that the tests need no Windows.
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendInput.argtypes = wintypes.UINT, ctypes.POINTER(Input), ctypes.c_int
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
    user32.GetAsyncKeyState.restype = ctypes.c_short
    user32.SendMessageTimeoutW.argtypes = (
        wintypes.HWND,
        wintypes.UINT,
        ctypes.c_size_t,
        ctypes.c_ssize_t,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.c_void_p,
    )
    return user32


def _send(events: Sequence[Input]) -> None:
    """Sends events in one piece, so that nothing the player does comes between them."""
    sent = _user32().SendInput(
        len(events), (Input * len(events))(*events), ctypes.sizeof(Input)
    )
    if sent != len(events):
        raise OSError("Windows 没有收下键鼠操作，可能正被锁屏或管理员窗口挡着")


def _key(scan: int, flags: int, code: int = 0) -> Input:
    return Input(KEYBOARD, _Either(key=KeyInput(code, scan, flags, 0, 0)))


def _mouse(x: int, y: int, data: int, flags: int) -> Input:
    return Input(MOUSE, _Either(mouse=MouseInput(x, y, data & 0xFFFFFFFF, flags, 0, 0)))


def key(code: int, down: bool) -> None:
    """Presses or releases a key, by the number that control.py has for it."""
    scan, extended = SCAN_CODES[code]
    place = scan | (SHARED if extended else 0)
    named = _user32().MapVirtualKeyW(place, PLACE_TO_KEY)
    flags = (KEY_EXTENDED if extended else 0) | (0 if named else KEY_SCAN_CODE)
    _send([_key(scan, flags | (0 if down else KEY_UP), named)])


def release_left_over() -> list[str]:
    """Lets go of the keys and buttons that still count as down, by their names. A program that was ended while it held
    one leaves it like that."""
    user32, freed = _user32(), []

    def down(key: int) -> bool:
        return user32.GetAsyncKeyState(key) < 0

    for name, number in MODIFIER_KEYS.items():
        if down(number):
            key(MODIFIERS[name][0], False)
            freed.append(name)
    for number, up in zip(BUTTON_KEYS, BUTTONS["Up"], strict=True):
        if down(number):
            _send([_mouse(0, 0, 0, up)])
            freed.append("mouse")
    return freed


def text(words: str) -> None:
    """Types letters of any language. No input method gets to see them, because they belong to no key."""
    units = words.encode("utf-16-le")
    codes = [
        int.from_bytes(units[at : at + 2], "little") for at in range(0, len(units), 2)
    ]
    for code in codes:
        _send([_key(code, KEY_UNICODE), _key(code, KEY_UNICODE | KEY_UP)])


def placed(x: float, y: float, desktop: tuple[int, int, int, int]) -> tuple[int, int]:
    """A pixel of the screen in the units of an event, which has 65536 of them from one end of all screens to the
    other."""
    left, top, width, height = desktop
    return (
        math.ceil((round(x) - left) * 65536 / width),
        math.ceil((round(y) - top) * 65536 / height),
    )


def mouse(step: str, x: float, y: float, right: bool = False) -> None:
    """Moves the pointer, and does one step of a click there: "Moved", "Dragged", "Down" or "Up"."""
    user32 = _user32()
    desktop = tuple(user32.GetSystemMetrics(number) for number in DESKTOP)
    events = [_mouse(*placed(x, y, desktop), 0, MOVE | ABSOLUTE | WHOLE_DESKTOP)]
    if step in BUTTONS:
        # For those who have swapped the buttons, the left one is the right one here too.
        side = right != bool(user32.GetSystemMetrics(SWAPPED))
        events.append(_mouse(0, 0, 0, BUTTONS[step][side]))
    _send(events)


def wheel(notches: int) -> None:
    """Turns the wheel, down for a positive number."""
    _send([_mouse(0, 0, -notches * NOTCH, WHEEL)])


def without_input_method() -> None:
    """Switches the input method off in the window in front. In Chinese it would keep the letters of a key press, and
    show words to choose from."""
    user32, imm32 = _user32(), ctypes.WinDLL("imm32")
    imm32.ImmGetDefaultIMEWnd.argtypes = (wintypes.HWND,)
    imm32.ImmGetDefaultIMEWnd.restype = wintypes.HWND
    window = imm32.ImmGetDefaultIMEWnd(user32.GetForegroundWindow())
    for command, value in IME_COMMANDS if window else ():
        user32.SendMessageTimeoutW(
            window, IME_CONTROL, command, value, ABORT_IF_HUNG, IME_WAIT, None
        )
