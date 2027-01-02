"""What the companion shows over the game on Windows: a few lines of text, and a box to type into.

Both are windows of one thread, which does nothing but look after them. Clicks go through the text to the game, and no
picture of the screen shows either of them, so the companion never reads its own words.
"""

from __future__ import annotations

import ctypes
import functools
import queue
import threading
from collections.abc import Callable
from ctypes import wintypes

from companion import windows
from gateway.bar_image import OVERSAMPLING, scaled_down, wrapped_lines
from PIL import Image, ImageDraw, ImageFont

# Between the stash on the left and the inventory on the right, below the character: the middle and the bottom of the
# text, the middle and the top of the box, and how wide both are, in shares of the game's window.
TEXT_AT, BOX_AT, WIDEST = (0.5, 0.82), (0.5, 0.62), 0.29
# How large the letters are for a window of 1080 lines, and the space around them.
LETTERS, AROUND, CORNER = 21, 14, 10
FONTS = "msyh.ttc", "simhei.ttf", "arial.ttf"
BACKGROUND, WRITING = (12, 14, 18, 215), "#f4f1ea"
MOST_LINES = 7
# A text stays as long as it takes to read it: so many milliseconds, and so many more for each letter.
SHOWN, PER_LETTER, LONGEST = 5000, 170, 25000
TITLE = "要我做什么？  回车发送，Esc 取消"

LAYERED, CLICKED_THROUGH, NEVER_ACTIVE, TOPMOST, NO_BUTTON = (
    0x00080000,
    0x00000020,
    0x08000000,
    0x00000008,
    0x00000080,
)
POPUP, BORDER, CHILD, VISIBLE, SCROLLS = (
    0x80000000,
    0x00800000,
    0x40000000,
    0x10000000,
    0x0080,
)
OUT_OF_PICTURES = 0x11
HIDE, SHOW, SHOW_AS_IT_IS = 0, 5, 8
ACTIVATED, KEY_DOWN, KEY_UP, TIMER, ORDER, SET_FONT = (
    0x0006,
    0x0100,
    0x0101,
    0x0113,
    0x8000,
    0x0030,
)
ALT_DOWN, ALT_UP, SELECT = 0x0104, 0x0105, 0x00B1
ENTER, ESCAPE, ALT = 0x0D, 0x1B, 0x12
ON_TOP, KEEP_SIZE, KEEP_PLACE, NOT_ACTIVE = -1, 0x1, 0x2, 0x10
HAS_ALPHA, BY_ALPHA = 1, 2
EVERY_LETTER, SMOOTH = 1, 5
ARROW_POINTER, WINDOW_COLOUR = 32512, 5

LRESULT = ctypes.c_ssize_t
Procedure = ctypes.WINFUNCTYPE(
    LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)


class WindowClass(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("procedure", Procedure),
        ("class_extra", ctypes.c_int),
        ("window_extra", ctypes.c_int),
        ("instance", wintypes.HINSTANCE),
        ("icon", wintypes.HANDLE),
        ("cursor", wintypes.HANDLE),
        ("background", wintypes.HANDLE),
        ("menu", wintypes.LPCWSTR),
        ("name", wintypes.LPCWSTR),
    ]


class PictureHeader(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("width", wintypes.LONG),
        ("height", wintypes.LONG),
        ("planes", wintypes.WORD),
        ("bits", wintypes.WORD),
        ("compression", wintypes.DWORD),
        ("bytes", wintypes.DWORD),
        ("across", wintypes.LONG),
        ("down", wintypes.LONG),
        ("used", wintypes.DWORD),
        ("important", wintypes.DWORD),
    ]


class Blend(ctypes.Structure):
    _fields_ = [
        ("operation", ctypes.c_ubyte),
        ("flags", ctypes.c_ubyte),
        ("opacity", ctypes.c_ubyte),
        ("format", ctypes.c_ubyte),
    ]


user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


def _declare(library, name: str, result, *arguments) -> None:
    function = getattr(library, name)
    function.restype, function.argtypes = result, arguments


_WINDOW, _NUMBER, _HANDLE = wintypes.HWND, ctypes.c_int, wintypes.HANDLE
for library, name, result, *arguments in (
    (kernel32, "GetModuleHandleW", wintypes.HMODULE, wintypes.LPCWSTR),
    (user32, "RegisterClassW", wintypes.ATOM, ctypes.POINTER(WindowClass)),
    (user32, "LoadCursorW", _HANDLE, wintypes.HINSTANCE, ctypes.c_void_p),
    (
        user32,
        "CreateWindowExW",
        _WINDOW,
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        *[_NUMBER] * 4,
        _WINDOW,
        wintypes.HMENU,
        wintypes.HINSTANCE,
        wintypes.LPVOID,
    ),
    (
        user32,
        "DefWindowProcW",
        LRESULT,
        _WINDOW,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ),
    (
        user32,
        "SendMessageW",
        LRESULT,
        _WINDOW,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ),
    (
        user32,
        "PostMessageW",
        wintypes.BOOL,
        _WINDOW,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ),
    (
        user32,
        "GetMessageW",
        _NUMBER,
        ctypes.POINTER(wintypes.MSG),
        _WINDOW,
        wintypes.UINT,
        wintypes.UINT,
    ),
    (user32, "TranslateMessage", wintypes.BOOL, ctypes.POINTER(wintypes.MSG)),
    (user32, "DispatchMessageW", LRESULT, ctypes.POINTER(wintypes.MSG)),
    (user32, "SetWindowDisplayAffinity", wintypes.BOOL, _WINDOW, wintypes.DWORD),
    (user32, "ShowWindow", wintypes.BOOL, _WINDOW, _NUMBER),
    (user32, "DestroyWindow", wintypes.BOOL, _WINDOW),
    (user32, "SetFocus", _WINDOW, _WINDOW),
    (user32, "SetForegroundWindow", wintypes.BOOL, _WINDOW),
    (
        user32,
        "SetWindowPos",
        wintypes.BOOL,
        _WINDOW,
        _WINDOW,
        *[_NUMBER] * 4,
        wintypes.UINT,
    ),
    (
        user32,
        "MoveWindow",
        wintypes.BOOL,
        _WINDOW,
        *[_NUMBER] * 4,
        wintypes.BOOL,
    ),
    (
        user32,
        "SetTimer",
        ctypes.c_size_t,
        _WINDOW,
        ctypes.c_size_t,
        wintypes.UINT,
        ctypes.c_void_p,
    ),
    (user32, "KillTimer", wintypes.BOOL, _WINDOW, ctypes.c_size_t),
    (user32, "GetWindowTextLengthW", _NUMBER, _WINDOW),
    (user32, "GetWindowTextW", _NUMBER, _WINDOW, wintypes.LPWSTR, _NUMBER),
    (user32, "SetWindowTextW", wintypes.BOOL, _WINDOW, wintypes.LPCWSTR),
    (user32, "GetDC", wintypes.HDC, _WINDOW),
    (user32, "ReleaseDC", _NUMBER, _WINDOW, wintypes.HDC),
    (
        user32,
        "UpdateLayeredWindow",
        wintypes.BOOL,
        _WINDOW,
        wintypes.HDC,
        ctypes.POINTER(wintypes.POINT),
        ctypes.POINTER(wintypes.SIZE),
        wintypes.HDC,
        ctypes.POINTER(wintypes.POINT),
        wintypes.COLORREF,
        ctypes.POINTER(Blend),
        wintypes.DWORD,
    ),
    (gdi32, "CreateCompatibleDC", wintypes.HDC, wintypes.HDC),
    (
        gdi32,
        "CreateDIBSection",
        wintypes.HBITMAP,
        wintypes.HDC,
        ctypes.POINTER(PictureHeader),
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p),
        _HANDLE,
        wintypes.DWORD,
    ),
    (gdi32, "SelectObject", wintypes.HGDIOBJ, wintypes.HDC, wintypes.HGDIOBJ),
    (gdi32, "DeleteObject", wintypes.BOOL, wintypes.HGDIOBJ),
    (gdi32, "DeleteDC", wintypes.BOOL, wintypes.HDC),
    (
        gdi32,
        "CreateFontW",
        _HANDLE,
        *[_NUMBER] * 5,
        *[wintypes.DWORD] * 8,
        wintypes.LPCWSTR,
    ),
):
    _declare(library, name, result, *arguments)


@functools.lru_cache(maxsize=4)
def _font(size: int) -> ImageFont.FreeTypeFont:
    for name in FONTS:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def drawn(text: str, scale: float, widest: float) -> Image.Image:
    """A text in light letters on a dark card with round corners."""
    font, around = _font(round(LETTERS * scale)), round(AROUND * scale)
    lines = wrapped_lines(text.strip(), font, widest - 2 * around)
    if len(lines) > MOST_LINES:
        lines = [*lines[: MOST_LINES - 1], lines[MOST_LINES - 1][:-1] + "…"]
    step = round(sum(font.getmetrics()) * 1.12)
    width = round(max(map(font.getlength, lines))) + 2 * around
    height = len(lines) * step + 2 * around
    large = Image.new("RGBA", (width * OVERSAMPLING, height * OVERSAMPLING))
    corners = 0, 0, large.width - 1, large.height - 1
    pen, corner = ImageDraw.Draw(large), CORNER * scale * OVERSAMPLING
    pen.rounded_rectangle(corners, corner, fill=BACKGROUND)
    card = scaled_down(large)
    pen = ImageDraw.Draw(card)
    for number, line in enumerate(lines):
        pen.text((around, around + number * step), line, WRITING, font)
    return card


class Overlay:
    """Takes the place of `Captions`. All of its methods can be called from any thread."""

    def __init__(self, frame: windows.Frame, typed: Callable[[str], None]) -> None:
        # `typed` gets what the player has written, in the thread of the windows.
        self.frame, self.typed = frame, typed
        self.orders: queue.SimpleQueue[Callable[[], None]] = queue.SimpleQueue()
        self.text = self.box = self.label = self.field = 0
        self.font: int | None = None
        # Whether the box is open, whether Enter or Esc went down in it, and the window that had the keyboard before.
        self.open, self.pressed, self.before = False, 0, 0
        self.error: BaseException | None = None
        started = threading.Event()
        self.thread = threading.Thread(target=self._run, args=(started,), daemon=True)
        self.thread.start()
        started.wait()
        if self.error is not None:
            raise RuntimeError("字幕的窗口没能打开") from self.error

    # ---- From any thread

    def place(self, frame: windows.Frame) -> None:
        """Moves everything to the window with this left, top, width and height."""
        self.frame = frame

    def show(self, text: str) -> None:
        """Shows a text in place of the one before it."""
        self._order(functools.partial(self._show, text))

    def ask(self) -> None:
        """Opens the box, or closes it if it is open."""
        self._order(self._ask)

    def close(self) -> None:
        self._order(self._close)
        self.thread.join(timeout=2)

    def _order(self, order: Callable[[], None]) -> None:
        self.orders.put(order)
        user32.PostMessageW(self.text, ORDER, 0, 0)

    # ---- In the thread of the windows

    def _run(self, started: threading.Event) -> None:
        try:
            self._create()
        except Exception as error:
            self.error = error
            return
        finally:
            started.set()
        message = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            if not self._takes(message):
                user32.TranslateMessage(ctypes.byref(message))
                user32.DispatchMessageW(ctypes.byref(message))

    def _create(self) -> None:
        instance = kernel32.GetModuleHandleW(None)
        # Python must not throw the function away as long as there are windows.
        self.procedure = Procedure(self._happens)
        name = f"companion-{id(self)}"
        kind = WindowClass(
            procedure=self.procedure,
            instance=instance,
            cursor=user32.LoadCursorW(None, ARROW_POINTER),
            background=WINDOW_COLOUR + 1,
            name=name,
        )
        if not user32.RegisterClassW(ctypes.byref(kind)):
            raise ctypes.WinError(ctypes.get_last_error())

        def window(looks: int, kind: str, words: str, style: int, parent: int = 0):
            found = user32.CreateWindowExW(
                looks,
                kind,
                words,
                style,
                *[0] * 4,
                parent or None,
                None,
                instance,
                None,
            )
            if not found:
                raise ctypes.WinError(ctypes.get_last_error())
            return found

        through = LAYERED | CLICKED_THROUGH | NEVER_ACTIVE | TOPMOST | NO_BUTTON
        self.text = window(through, name, "", POPUP)
        self.box = window(TOPMOST | NO_BUTTON, name, "", POPUP | BORDER)
        self.label = window(0, "STATIC", TITLE, CHILD | VISIBLE, self.box)
        writing = CHILD | VISIBLE | BORDER | SCROLLS
        self.field = window(0, "EDIT", "", writing, self.box)
        self.hidden = all(
            user32.SetWindowDisplayAffinity(window, OUT_OF_PICTURES)
            for window in (self.text, self.box)
        )

    def _happens(self, window: int, message: int, first: int, second: int) -> int:
        """What Windows calls for each message to one of the windows."""
        if message == ORDER:
            while not self.orders.empty():
                self.orders.get()()
            return 0
        if message == TIMER:
            user32.KillTimer(window, first)
            user32.ShowWindow(window, HIDE)
            return 0
        if message == ACTIVATED and window == self.box and not first & 0xFFFF:
            # The player has clicked elsewhere. What they have written waits for the next time.
            self._hide()
        return user32.DefWindowProcW(window, message, first, second)

    def _takes(self, message: wintypes.MSG) -> bool:
        """Whether a message was one of the keys that end the writing, and is dealt with.

        An input method that is still at work on a word keeps Enter and Esc to itself. Only the release of the key ends
        it, because the game would take a key that is still down for one of its own.
        """
        if message.hWnd != self.field:
            return False
        key = message.wParam
        if message.message in (ALT_DOWN, ALT_UP) and key == ALT:
            # It would open a menu that is not there, and the next key would be lost.
            return True
        if key not in (ENTER, ESCAPE):
            return False
        if message.message == KEY_DOWN:
            self.pressed = key
        elif message.message == KEY_UP and self.pressed == key:
            self._finish(key == ENTER)
        else:
            return message.message == KEY_UP
        return True

    def _show(self, text: str) -> None:
        if not text.strip() or not self.hidden:
            # Text that is in the pictures would be read as a part of the game.
            user32.ShowWindow(self.text, HIDE)
            return
        left, top, width, height = self.frame
        card = drawn(text, height / 1080, WIDEST * width)
        across, down = TEXT_AT
        at = (
            round(left + across * width - card.width / 2),
            round(top + down * height - card.height),
        )
        self._paint(card, at)
        user32.ShowWindow(self.text, SHOW_AS_IT_IS)
        front = KEEP_SIZE | KEEP_PLACE | NOT_ACTIVE
        user32.SetWindowPos(self.text, ON_TOP, 0, 0, 0, 0, front)
        long = min(SHOWN + PER_LETTER * len(text), LONGEST)
        user32.SetTimer(self.text, 1, long, None)

    def _paint(self, card: Image.Image, at: tuple[int, int]) -> None:
        """Hands a picture with an opacity of its own for every pixel to the window of the text."""
        width, height = card.size
        header = PictureHeader(
            size=ctypes.sizeof(PictureHeader),
            width=width,
            # The first row is at the top, as in the picture.
            height=-height,
            planes=1,
            bits=32,
        )
        screen = user32.GetDC(None)
        memory, pixels = gdi32.CreateCompatibleDC(screen), ctypes.c_void_p()
        bitmap = gdi32.CreateDIBSection(
            memory, ctypes.byref(header), 0, ctypes.byref(pixels), None, 0
        )
        previous = gdi32.SelectObject(memory, bitmap)
        # Windows wants blue first, and every colour already multiplied by its opacity.
        data = card.convert("RGBa").tobytes("raw", "BGRa")
        ctypes.memmove(pixels, data, len(data))
        user32.UpdateLayeredWindow(
            self.text,
            screen,
            ctypes.byref(wintypes.POINT(*at)),
            ctypes.byref(wintypes.SIZE(width, height)),
            memory,
            ctypes.byref(wintypes.POINT(0, 0)),
            0,
            ctypes.byref(Blend(0, 0, 255, HAS_ALPHA)),
            BY_ALPHA,
        )
        gdi32.SelectObject(memory, previous)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(memory)
        user32.ReleaseDC(None, screen)

    def _ask(self) -> None:
        if self.open:
            self._finish(False)
            return
        self.before, self.open, self.pressed = windows.front_window(), True, 0
        left, top, width, height = self.frame
        scale, across = height / 1080, round(WIDEST * width)
        line, around = round(LETTERS * scale * 1.9), round(AROUND * scale)
        down = 2 * line + 3 * around
        middle, upper = BOX_AT
        self._write_with(round(LETTERS * scale))
        inside = across - 2 * around - 2
        user32.MoveWindow(self.label, around, around, inside, line, True)
        user32.MoveWindow(self.field, around, 2 * around + line, inside, line, True)
        user32.SetWindowPos(
            self.box,
            ON_TOP,
            round(left + middle * width - across / 2),
            round(top + upper * height),
            across,
            down,
            NOT_ACTIVE,
        )
        user32.ShowWindow(self.box, SHOW)
        windows.take_keyboard(self.box)
        user32.SetFocus(self.field)
        # What was left there is written over by the first letter.
        user32.SendMessageW(self.field, SELECT, 0, -1)

    def _write_with(self, size: int) -> None:
        font = gdi32.CreateFontW(
            -size,
            0,
            0,
            0,
            400,
            0,
            0,
            0,
            EVERY_LETTER,
            0,
            0,
            SMOOTH,
            0,
            "Microsoft YaHei UI",
        )
        for window in (self.label, self.field):
            user32.SendMessageW(window, SET_FONT, font, 1)
        if self.font:
            gdi32.DeleteObject(self.font)
        self.font = font

    def _finish(self, send: bool) -> None:
        """Hands over what was written, gives the keyboard back, and closes the box."""
        size = user32.GetWindowTextLengthW(self.field) + 1
        words = ctypes.create_unicode_buffer(size)
        user32.GetWindowTextW(self.field, words, size)
        user32.SetWindowTextW(self.field, "")
        if send and words.value.strip():
            self.typed(words.value.strip())
        # As long as the box is in front, it may choose who is next. It cannot wait for that, because this thread has to
        # answer Windows in the meantime.
        if self.before:
            user32.SetForegroundWindow(self.before)
        self._hide()

    def _hide(self) -> None:
        self.open = False
        user32.ShowWindow(self.box, HIDE)

    def _close(self) -> None:
        for window in (self.text, self.box):
            user32.DestroyWindow(window)
        user32.PostQuitMessage(0)
