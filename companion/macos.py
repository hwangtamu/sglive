"""What the companion needs of macOS: one held key, the app in front, and one picture of its window.

Nothing here, and nothing this program imports, can press a key or move the pointer. gateway/macos.py and
gateway/macos_input.py can, so the event tap and the capture follow their code but do not import it.
"""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from typing import NamedTuple

import AppKit
import objc
import Quartz as Q
import ScreenCaptureKit as SC
from companion.keys import Key
from PIL import Image

CAPTURE_SECONDS = 3
JPEG_QUALITY = 0.92
# The keys that somebody who plays holds down: the letters, the numbers and the space bar have the first numbers, and
# these are Shift and Ctrl.
PLAYED = *range(50), 56, 60, 59, 62

Frame = tuple[float, float, float, float]


class Picture(NamedTuple):
    jpeg: bytes
    # Where the pointer is in the window, from 0 to 1.
    pointer: tuple[float, float]
    # The window's left, top, width and height on the desktop.
    frame: Frame


class View(NamedTuple):
    """The same for whoever only looks for something in it, and does not keep it."""

    image: Image.Image
    pointer: tuple[float, float]
    frame: Frame


def missing_permissions(key: Key) -> list[str]:
    """What the app that started this program may not do yet. Asking puts that app on the lists in System Settings."""
    missing = []
    if not key.mouse and not Q.CGPreflightListenEventAccess():
        Q.CGRequestListenEventAccess()
        missing.append("输入监听")
    if not Q.CGPreflightScreenCaptureAccess():
        Q.CGRequestScreenCaptureAccess()
        missing.append("屏幕录制")
    return missing


def missing_control_permission() -> list[str]:
    """Sending mouse and keyboard events needs Accessibility."""
    if Q.CGPreflightPostEventAccess():
        return []
    Q.CGRequestPostEventAccess()
    return ["辅助功能"]


class KeyListener:
    """Watches one key on a run loop of its own. The game still gets every event, unchanged."""

    def __init__(
        self, key: Key, pressed: Callable[[], None], released: Callable[[], None]
    ) -> None:
        self.key, self.pressed, self.released = key, pressed, released
        self.is_down = False
        if key.mouse:
            kinds = (Q.kCGEventOtherMouseDown, Q.kCGEventOtherMouseUp)
        elif key.flag:
            # What is typed never comes here: these events are about modifiers only.
            kinds = (Q.kCGEventFlagsChanged,)
        else:
            kinds = (Q.kCGEventKeyDown, Q.kCGEventKeyUp)
        mask = sum(1 << kind for kind in kinds)
        self.tap = Q.CGEventTapCreate(
            Q.kCGSessionEventTap,
            Q.kCGHeadInsertEventTap,
            Q.kCGEventTapOptionListenOnly,
            mask,
            self.receive,
            None,
        )
        if not self.tap:
            Q.CGRequestListenEventAccess()
            raise RuntimeError("不能监听按键：请检查“输入监听”权限，然后重启终端。")
        # macOS can create the tap and silently leave out its keyboard events.
        error, taps, _ = Q.CGGetEventTapList(256, None, None)
        if error or not any(
            tap.tappingProcess == os.getpid() and tap.eventsOfInterest & mask == mask
            for tap in taps
        ):
            Q.CFMachPortInvalidate(self.tap)
            raise RuntimeError("收不到按键：请检查“输入监听”权限，然后重启终端。")
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        if not self.ready.wait(2):
            raise RuntimeError("按键监听没有启动。")

    def run(self) -> None:
        self.loop = Q.CFRunLoopGetCurrent()
        source = Q.CFMachPortCreateRunLoopSource(None, self.tap, 0)
        Q.CFRunLoopAddSource(self.loop, source, Q.kCFRunLoopCommonModes)
        Q.CGEventTapEnable(self.tap, True)
        self.ready.set()
        Q.CFRunLoopRun()

    def receive(self, proxy, kind: int, event: Q.CGEventRef, context) -> None:
        if kind in (
            Q.kCGEventTapDisabledByTimeout,
            Q.kCGEventTapDisabledByUserInput,
        ):
            Q.CGEventTapEnable(self.tap, True)
            # The release can be among the events that were missed.
            down = False
        else:
            field = (
                Q.kCGMouseEventButtonNumber
                if self.key.mouse
                else Q.kCGKeyboardEventKeycode
            )
            if Q.CGEventGetIntegerValueField(event, field) != self.key.code:
                return
            down = (
                self.key.held(Q.CGEventGetFlags(event))
                if self.key.flag
                else kind in (Q.kCGEventKeyDown, Q.kCGEventOtherMouseDown)
            )
        # A held key repeats its event; only a change is a press or a release.
        if down != self.is_down:
            self.is_down = down
            (self.pressed if down else self.released)()

    def stop(self) -> None:
        Q.CFMachPortInvalidate(self.tap)
        Q.CFRunLoopStop(self.loop)
        self.thread.join(timeout=2)


def pressing() -> bool:
    """Whether the player holds a button of the mouse or a key of the game."""
    source = Q.kCGEventSourceStateCombinedSessionState
    buttons = Q.kCGMouseButtonLeft, Q.kCGMouseButtonRight, Q.kCGMouseButtonCenter
    return any(Q.CGEventSourceButtonState(source, button) for button in buttons) or any(
        Q.CGEventSourceKeyState(source, key) for key in PLAYED
    )


@contextlib.contextmanager
def awake() -> Iterator[None]:
    """Keeps the display on. It would go dark while the companion works and nobody touches the mouse."""
    keeper = subprocess.Popen(["caffeinate", "-di", "-w", str(os.getpid())])
    try:
        yield
    finally:
        keeper.terminate()
        keeper.wait()


def front_app() -> tuple[int, str]:
    """The process ID and the names of the app in front. Only the main thread sees changes of it."""
    Q.CFRunLoopRunInMode(Q.kCFRunLoopDefaultMode, 0, False)
    app = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
    if app is None:
        return 0, ""
    return app.processIdentifier(), f"{app.localizedName()} {app.bundleIdentifier()}"


def main_display() -> Frame:
    bounds = Q.CGDisplayBounds(Q.CGMainDisplayID())
    return bounds.origin.x, bounds.origin.y, bounds.size.width, bounds.size.height


def largest_window(pid: int) -> tuple[int, Frame]:
    """The number and the frame of the app's largest window on the screen."""
    windows = Q.CGWindowListCopyWindowInfo(
        Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements,
        Q.kCGNullWindowID,
    )
    found = []
    for window in windows or []:
        if window["kCGWindowOwnerPID"] == pid:
            bounds = window["kCGWindowBounds"]
            frame = bounds["X"], bounds["Y"], bounds["Width"], bounds["Height"]
            found.append((window["kCGWindowNumber"], frame))

    def area(window: tuple[int, Frame]) -> float:
        _, (_, _, width, height) = window
        return width * height

    # The list is in order from front to back, and the first of two equals wins.
    largest = max(found, key=area, default=None)
    if largest is None or not area(largest):
        raise RuntimeError("找不到游戏窗口")
    return largest


def capture(pid: int, cursor: bool = True) -> Picture:
    """The app's window at full resolution, without anything that lies over it or beside it.

    The cursor can be left out, because it hides what is below it.
    """
    deadline = time.monotonic() + CAPTURE_SECONDS

    def wait(result: Future) -> object:
        value, error = result.result(timeout=max(0, deadline - time.monotonic()))
        if error or value is None:
            raise RuntimeError(f"截图失败：{error}")
        return value

    with objc.autorelease_pool():
        number, frame = largest_window(pid)
        left, top, width, height = frame
        content: Future = Future()
        SC.SCShareableContent.getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(
            True, True, lambda value, error: content.set_result((value, error))
        )
        window = next(
            (item for item in wait(content).windows() if item.windowID() == number),
            None,
        )
        if window is None:
            raise RuntimeError("找不到游戏窗口")
        only_window = SC.SCContentFilter.alloc().initWithDesktopIndependentWindow_(
            window
        )
        config = SC.SCStreamConfiguration.new()
        scale = only_window.pointPixelScale()
        config.setWidth_(round(width * scale))
        config.setHeight_(round(height * scale))
        config.setShowsCursor_(cursor)
        config.setIgnoreShadowsSingleWindow_(True)
        # An empty event, which is read and never posted, knows where the pointer is.
        x, y = Q.CGEventGetLocation(Q.CGEventCreate(None))
        image: Future = Future()
        SC.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_(
            only_window,
            config,
            lambda value, error: image.set_result((value, error)),
        )
        output = AppKit.NSMutableData.data()
        encoder = Q.CGImageDestinationCreateWithData(output, "public.jpeg", 1, None)
        Q.CGImageDestinationAddImage(
            encoder,
            wait(image),
            {Q.kCGImageDestinationLossyCompressionQuality: JPEG_QUALITY},
        )
        if not Q.CGImageDestinationFinalize(encoder):
            raise RuntimeError("截图失败：不能编码")
        pointer = (x - left) / width, (y - top) / height
        return Picture(bytes(output), pointer, frame)


def view(pid: int) -> View:
    """The app's window at full resolution, without the pointer."""
    picture = capture(pid, False)
    with Image.open(io.BytesIO(picture.jpeg)) as image:
        return View(image.convert("RGB"), picture.pointer, picture.frame)


def corner(pid: int, share: float) -> tuple[Image.Image, tuple[float, float]]:
    """The square in the upper right corner of the app's window, so many heights of the window wide, and where the
    pointer is in the window."""
    picture = capture(pid, False)
    with Image.open(io.BytesIO(picture.jpeg)) as image:
        side = round(image.height * share)
        square = image.crop((image.width - side, 0, image.width, side)).convert("RGB")
    return square, picture.pointer
