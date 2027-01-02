"""What the companion needs of Windows: the window in front, a picture of it, and one key that is watched.

It has the same functions as macos.py. All places are pixels of the screen, however large Windows shows its texts.
"""

from __future__ import annotations

import contextlib
import ctypes
import functools
import io
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from pathlib import Path
from typing import NamedTuple

from companion.keys import Key
from PIL import Image, ImageDraw, ImageGrab

CAPTURE_SECONDS = 5
JPEG_QUALITY = 92
# So often is looked whether the key is down. A tap takes at least five times as long.
POLL_SECONDS = 0.01
# Nothing in a picture of the game is brighter than this only if there is no picture. The game shows black for a moment
# when it loads, so it is tried for some time.
BLACK, BLACK_SECONDS = 12, 2.0
# The graphics card gives no picture before the screen changes for the first time. A game changes it all the time.
FIRST_SECONDS = 0.2
# How long a window may take to come to the front. A game that has the whole screen to itself changes the display then.
FRONT_SECONDS = 3.0

QUERY_LIMITED, TOKEN_QUERY, TOKEN_LEVEL, ACCESS_DENIED = 0x1000, 0x0008, 25, 5
PER_MONITOR = -4
NEAREST_MONITOR = 2
# What Windows says while a game has the whole screen to itself, and about a name that somebody else has taken.
EXCLUSIVE_GAME, ALREADY_THERE = 3, 183
# The console stops the program while somebody selects text in it, unless the first of these is off.
SELECTS, WITH_MORE, CONSOLE_INPUT = 0x40, 0x80, -10
RESTORE = 9
ALT, KEY_IS_UP = 0x12, 0x2
# The buttons of the mouse, and the keys that somebody who plays holds down: Shift, Ctrl, the space bar, the numbers and
# the letters.
PLAYED = 1, 2, 4, 5, 6, 0x10, 0x11, 0x20, *range(0x30, 0x3A), *range(0x41, 0x5B)
# The number of the folder for documents, and how long its name can be.
DOCUMENTS, LONGEST_PATH = 5, 260
# The display and the computer stay awake, from now on until this is taken back.
AWAKE, FROM_NOW_ON = 0x1 | 0x2, 0x80000000

# The arrow that is drawn where the pointer is, in pixels.
ARROW = (0, 0), (0, 26), (6, 20), (11, 30), (15, 28), (10, 18), (18, 18)

NO_WINDOW = "找不到游戏窗口"
ONLY_BLACK = "截到的画面是全黑的。在游戏的 Options → Graphics 里把显示模式换成 Windowed Fullscreen 再试"
EXCLUSIVE = (
    "游戏现在独占整个屏幕：字幕看不到，打字的时候游戏还会最小化。"
    "在游戏的 Options → Graphics 里把显示模式换成 Windowed Fullscreen 就好了"
)
HIGHER = (
    "游戏是用管理员身份运行的，Windows 不让我操作它。"
    "要么用普通方式重开游戏，要么也用管理员身份启动我。"
)

Frame = tuple[float, float, float, float]

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32")

WindowSeen = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

user32.SetProcessDpiAwarenessContext.argtypes = (ctypes.c_void_p,)
user32.GetForegroundWindow.restype = wintypes.HWND
user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
user32.GetWindowThreadProcessId.argtypes = (
    wintypes.HWND,
    ctypes.POINTER(wintypes.DWORD),
)
user32.EnumWindows.argtypes = WindowSeen, wintypes.LPARAM
user32.IsWindowVisible.argtypes = user32.IsIconic.argtypes = (wintypes.HWND,)
user32.ShowWindow.argtypes = wintypes.HWND, ctypes.c_int
user32.GetClientRect.argtypes = wintypes.HWND, ctypes.POINTER(wintypes.RECT)
user32.ClientToScreen.argtypes = wintypes.HWND, ctypes.POINTER(wintypes.POINT)
user32.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
user32.MonitorFromWindow.argtypes = wintypes.HWND, wintypes.DWORD
user32.MonitorFromWindow.restype = wintypes.HMONITOR
user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.keybd_event.argtypes = (
    ctypes.c_ubyte,
    ctypes.c_ubyte,
    wintypes.DWORD,
    ctypes.c_size_t,
)
kernel32.OpenProcess.argtypes = wintypes.DWORD, wintypes.BOOL, wintypes.DWORD
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.GetCurrentProcess.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
kernel32.QueryFullProcessImageNameW.argtypes = (
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
)
kernel32.SetThreadExecutionState.argtypes = (wintypes.DWORD,)
kernel32.CreateMutexW.argtypes = ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.GetStdHandle.argtypes = (wintypes.DWORD,)
kernel32.GetStdHandle.restype = wintypes.HANDLE
kernel32.GetConsoleMode.argtypes = wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)
kernel32.SetConsoleMode.argtypes = wintypes.HANDLE, wintypes.DWORD
advapi32.OpenProcessToken.argtypes = (
    wintypes.HANDLE,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.HANDLE),
)
advapi32.GetTokenInformation.argtypes = (
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
)
advapi32.GetSidSubAuthorityCount.argtypes = (ctypes.c_void_p,)
advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
advapi32.GetSidSubAuthority.argtypes = ctypes.c_void_p, wintypes.DWORD
advapi32.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)

# Without this, Windows gives other places than the pixels on the screen when its texts are shown larger.
if not user32.SetProcessDpiAwarenessContext(PER_MONITOR):
    user32.SetProcessDPIAware()


class Picture(NamedTuple):
    jpeg: bytes
    # Where the pointer is in the window, from 0 to 1.
    pointer: tuple[float, float]
    # The left, top, width and height of the game's picture on the desktop, without the frame of its window.
    frame: Frame


class View(NamedTuple):
    """The same for whoever only looks for something in it, and does not keep it."""

    image: Image.Image
    pointer: tuple[float, float]
    frame: Frame


def missing_permissions(key: Key) -> list[str]:
    """Windows asks for none."""
    return []


def missing_control_permission() -> list[str]:
    return []


@functools.cache
def first() -> bool:
    """Whether no other companion runs. This one is then known to the others until it ends."""
    ctypes.set_last_error(0)
    kernel32.CreateMutexW(None, False, "sglive companion")
    return ctypes.get_last_error() != ALREADY_THERE


def keep_going() -> None:
    """Has the program go on when somebody clicks into its console."""
    console, mode = kernel32.GetStdHandle(CONSOLE_INPUT), wintypes.DWORD()
    if kernel32.GetConsoleMode(console, ctypes.byref(mode)):
        kernel32.SetConsoleMode(console, mode.value & ~SELECTS | WITH_MORE)


def exclusive() -> bool:
    """Whether a game has the whole screen to itself, so that nothing can be shown over it."""
    state = ctypes.c_int()
    failed = shell32.SHQueryUserNotificationState(ctypes.byref(state))
    return not failed and state.value == EXCLUSIVE_GAME


class KeyListener:
    """Watches one key by asking Windows for its state. The game still gets every press, unchanged."""

    def __init__(
        self, key: Key, pressed: Callable[[], None], released: Callable[[], None]
    ) -> None:
        self.key, self.pressed, self.released = key, pressed, released
        self.is_down = False
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self) -> None:
        while not self.stopped.wait(POLL_SECONDS):
            down = user32.GetAsyncKeyState(self.key.windows) < 0
            if down != self.is_down:
                self.is_down = down
                (self.pressed if down else self.released)()

    def stop(self) -> None:
        self.stopped.set()
        self.thread.join(timeout=2)


def pressing() -> bool:
    """Whether the player holds a button of the mouse or a key of the game, or has pressed one since this was asked
    last."""
    # Windows forgets that a key was pressed when somebody asks for it, so all of them have to be asked.
    return any([user32.GetAsyncKeyState(key) for key in PLAYED])


def documents() -> Path:
    """The folder for documents, which can be anywhere, such as in OneDrive."""
    name = ctypes.create_unicode_buffer(LONGEST_PATH)
    shell32.SHGetFolderPathW(None, DOCUMENTS, None, 0, name)
    return Path(name.value)


@contextlib.contextmanager
def awake() -> Iterator[None]:
    """Keeps the display on. It would go dark while the companion works and nobody touches the mouse."""
    kernel32.SetThreadExecutionState(FROM_NOW_ON | AWAKE)
    try:
        yield
    finally:
        kernel32.SetThreadExecutionState(FROM_NOW_ON)


@contextlib.contextmanager
def _opened(pid: int) -> Iterator[int | None]:
    handle = kernel32.OpenProcess(QUERY_LIMITED, False, pid)
    try:
        yield handle
    finally:
        if handle:
            kernel32.CloseHandle(handle)


def program(pid: int) -> Path | None:
    """The file that a process was started from."""
    with _opened(pid) as process:
        size = wintypes.DWORD(32768)
        name = ctypes.create_unicode_buffer(size.value)
        if process and kernel32.QueryFullProcessImageNameW(
            process, 0, name, ctypes.byref(size)
        ):
            return Path(name.value)
    return None


def _level(process: int | None) -> int | None:
    """How much a process may do, as the number that Windows compares. None if we are not even allowed to ask."""
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(process, TOKEN_QUERY, ctypes.byref(token)):
        return None if ctypes.get_last_error() == ACCESS_DENIED else 0
    try:
        size = wintypes.DWORD()
        answer = ctypes.create_string_buffer(256)
        if not advapi32.GetTokenInformation(
            token, TOKEN_LEVEL, answer, len(answer), ctypes.byref(size)
        ):
            return 0
        # The answer begins with a pointer to an identifier, whose last part is the number.
        sid = ctypes.c_void_p.from_buffer(answer).value
        last = advapi32.GetSidSubAuthorityCount(sid).contents.value - 1
        return advapi32.GetSidSubAuthority(sid, last).contents.value
    finally:
        kernel32.CloseHandle(token)


@functools.lru_cache(maxsize=8)
def hindrance(pid: int) -> str:
    """What keeps the companion from controlling a program, in words for the player. Windows drops the input for a
    program with higher rights without a word."""
    with _opened(pid) as process:
        if not process:
            return ""
        level, own = _level(process), _level(kernel32.GetCurrentProcess()) or 0
        return HIGHER if level is None or level > own else ""


def front_app() -> tuple[int, str]:
    """The process ID and the program of the window in front. The title of a window can be anything."""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), ctypes.byref(pid))
    path = program(pid.value) if pid.value else None
    return pid.value, path.name if path else ""


def running(apps: Callable[[str], bool]) -> int | None:
    """The process of a program that has a window, by the name of the program."""
    asked: dict[int, bool] = {}
    for _, pid, _ in _windows():
        if pid not in asked:
            path = program(pid)
            asked[pid] = path is not None and apps(path.name)
        if asked[pid]:
            return pid
    return None


def main_display() -> Frame:
    return 0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


def _windows() -> list[tuple[int, int, Frame]]:
    """All windows that can be seen, from the front to the back: their handles, their processes, and what is inside of
    their frames."""
    found = []

    def seen(window: int, _: int) -> bool:
        if user32.IsWindowVisible(window) and not user32.IsIconic(window):
            pid, area, corner = wintypes.DWORD(), wintypes.RECT(), wintypes.POINT()
            user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
            user32.GetClientRect(window, ctypes.byref(area))
            user32.ClientToScreen(window, ctypes.byref(corner))
            if area.right and area.bottom:
                frame = corner.x, corner.y, area.right, area.bottom
                found.append((window, pid.value, frame))
        return True

    # The callback is kept in a variable for as long as the call lasts. Handed over inline, nothing of ours holds
    # it, and if it is collected while Windows is still calling it the process ends without a word.
    callback = WindowSeen(seen)
    user32.EnumWindows(callback, 0)
    return found


def largest_window(pid: int) -> tuple[int, Frame]:
    """The handle and the frame of the largest window of a process."""
    own = [(window, frame) for window, owner, frame in _windows() if owner == pid]
    if not own:
        raise RuntimeError(NO_WINDOW)
    return max(own, key=lambda found: found[1][2] * found[1][3])


def show_app(wanted: Callable[[str], bool]) -> int | None:
    """Brings a program to the front, by its name. Gives its process, or None if it is not there or stays behind."""
    pid = running(wanted)
    return pid if pid is not None and bring_to_front(pid) else None


def bring_to_front(pid: int) -> bool:
    """Shows the window of a process in front of all others, and gives it the keyboard. Gives whether that worked."""
    minimized = []

    def seen(window: int, _: int) -> bool:
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if owner.value == pid and user32.IsIconic(window):
            minimized.append(window)
        return True

    try:
        window, _ = largest_window(pid)
    except RuntimeError:
        # Kept in a variable for the call, as in _windows: inline, nothing holds the callback while Windows
        # calls it.
        callback = WindowSeen(seen)
        user32.EnumWindows(callback, 0)
        if not minimized:
            return False
        window = minimized[0]
        user32.ShowWindow(window, RESTORE)
    return take_keyboard(window)


def front_window() -> int:
    return user32.GetForegroundWindow() or 0


def take_keyboard(window: int) -> bool:
    """Puts a window in front of the others, where it gets the keyboard. Gives whether that worked."""
    for with_alt in (False, True):
        if with_alt:
            # Windows lets nobody take the keyboard away from the player, except right after this key.
            user32.keybd_event(ALT, 0, 0, 0)
        user32.SetForegroundWindow(window)
        if with_alt:
            user32.keybd_event(ALT, 0, KEY_IS_UP, 0)
        until = time.monotonic() + (FRONT_SECONDS if with_alt else 0.3)
        while time.monotonic() < until:
            if front_window() == window:
                return True
            time.sleep(0.02)
    return False


# The interface that copies the screen belongs to the thread that has opened it.
_thread = ThreadPoolExecutor(1, thread_name_prefix="capture")


def _let_go(surface) -> None:
    """Gives back the memory that a picture is copied to, before it gets another size. The package itself gives it back
    once more than it has taken it, and that can end the program. Each of the two gives back its part when it goes.
    """
    surface.width = surface.height = 0
    surface.interface = surface.texture = None


@functools.cache
def _camera(monitor: int):
    """What copies one monitor straight from the graphics card, and the place of that monitor. None if it cannot."""
    try:
        import dxcam

        # The package has no public way to ask which of its numbers belongs to which monitor.
        outputs = dxcam.__dict__["__factory"].outputs
        for device, found in enumerate(outputs):
            for number, output in enumerate(found):
                if output.hmonitor == monitor:
                    corner = output.desc.DesktopCoordinates
                    camera = dxcam.create(device, number, output_color="RGB")
                    surface = camera._stagesurf
                    surface.release = functools.partial(_let_go, surface)
                    return camera, (corner.left, corner.top), output.resolution
    except Exception:
        return None
    return None


def _copied(window: int, frame: Frame) -> Image.Image | None:
    """What the graphics card shows of a part of the desktop, or None. This also sees games that Windows itself has no
    picture of, and it takes a hundredth of the time."""
    found = _camera(
        user32.MonitorFromWindow(window, NEAREST_MONITOR) or 0,
    )
    if found is None:
        return None
    camera, (left, top), (width, height) = found
    x, y = round(frame[0]) - left, round(frame[1]) - top
    if x < 0 or y < 0 or x + frame[2] > width or y + frame[3] > height:
        # A part of the window is beside the monitor.
        return None
    try:
        region = x, y, x + round(frame[2]), y + round(frame[3])
        until = time.monotonic() + FIRST_SECONDS
        pixels = camera.grab(region, new_frame_only=False)
        while pixels is None and time.monotonic() < until:
            # Nothing has changed since the last one, and that was of another part of the window.
            time.sleep(0.005)
            pixels = camera.grab(region, new_frame_only=False)
    except Exception:
        # The next one is a new one only if this one is given back.
        with contextlib.suppress(Exception):
            camera.release()
        _camera.cache_clear()
        return None
    return None if pixels is None else Image.fromarray(pixels)


def _black(image: Image.Image) -> bool:
    small = image.resize((64, 36), Image.Resampling.BOX).convert("L")
    return small.getextrema()[1] < BLACK


# How the last picture was taken, for the player to see.
way = ""


def _grab(window: int, frame: Frame, patience: float = BLACK_SECONDS) -> Image.Image:
    """What is to be seen there. If that is black, it is tried again for so many seconds."""
    global way
    left, top, width, height = map(round, frame)
    until = time.monotonic() + patience
    while True:
        image, way = _copied(window, frame), "显卡"
        if image is None or _black(image):
            box = left, top, left + width, top + height
            image, way = ImageGrab.grab(box, all_screens=True), "GDI"
        if not _black(image):
            return image
        if time.monotonic() > until:
            raise RuntimeError(ONLY_BLACK)
        time.sleep(0.05)


def capture(pid: int, cursor: bool = True) -> Picture:
    """The app's window at full resolution, with what lies over it.

    The cursor can be left out, because it hides what is below it.
    """
    window, frame = largest_window(pid)
    pointer = _pointer(frame)
    image = _thread.submit(_grab, window, frame).result(timeout=CAPTURE_SECONDS)
    if cursor:
        # The pointer is no part of what the graphics card shows.
        x, y = pointer[0] * frame[2], pointer[1] * frame[3]
        arrow = [(x + across, y + down) for across, down in ARROW]
        ImageDraw.Draw(image).polygon(arrow, "white", "black")
    output = io.BytesIO()
    image.save(output, "JPEG", quality=JPEG_QUALITY)
    return Picture(output.getvalue(), pointer, frame)


def view(pid: int) -> View:
    """The app's window at full resolution, without the pointer. It takes a fraction of the time of `capture`. A black
    one is not waited for."""
    window, frame = largest_window(pid)
    image = _thread.submit(_grab, window, frame, 0).result(timeout=CAPTURE_SECONDS)
    return View(image, _pointer(frame), frame)


def corner(pid: int, share: float) -> tuple[Image.Image, tuple[float, float]]:
    """The square in the upper right corner of the app's window, so many heights of the window wide, and where the
    pointer is in the window. Nothing else is copied, so this can be done many times a second. A black one is not waited
    for."""
    window, frame = largest_window(pid)
    left, top, width, height = frame
    side = round(height * share)
    square = left + width - side, top, side, side
    image = _thread.submit(_grab, window, square, 0).result(timeout=CAPTURE_SECONDS)
    return image, _pointer(frame)


def _pointer(frame: Frame) -> tuple[float, float]:
    """Where the pointer is in the game's picture, from 0 to 1."""
    at = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(at))
    left, top, width, height = frame
    return (at.x - left) / width, (at.y - top) / height
