"""The held key and the picture of the game, against stand-ins for Quartz and ScreenCaptureKit."""

from __future__ import annotations

import importlib
import io
import os
import sys
import threading
import types
from collections.abc import Iterator
from contextlib import nullcontext
from typing import get_args

import companion
import pytest
from companion.keys import KEYS
from gateway.config import Settings
from PIL import Image

GAME, OTHER = 501, 77
# As IOKit's IOLLEvent.h and Quartz number them.
FLAGS_CHANGED, KEY_DOWN, KEY_UP, OTHER_DOWN, OTHER_UP = 12, 10, 11, 25, 26
TIMEOUT, USER_INPUT = 0xFFFFFFFE, 0xFFFFFFFF
RIGHT_OPTION_DOWN, LEFT_OPTION_DOWN = (1 << 19) | 0x40, (1 << 19) | 0x20


class Struct(types.SimpleNamespace):
    pass


class FakeQuartz(types.ModuleType):
    """Only the calls companion/macos.py makes. A name that is missing here fails the test that needs it."""

    kCGEventFlagsChanged, kCGEventKeyDown, kCGEventKeyUp = (
        FLAGS_CHANGED,
        KEY_DOWN,
        KEY_UP,
    )
    kCGEventOtherMouseDown, kCGEventOtherMouseUp = OTHER_DOWN, OTHER_UP
    kCGEventTapDisabledByTimeout, kCGEventTapDisabledByUserInput = TIMEOUT, USER_INPUT
    kCGSessionEventTap, kCGHeadInsertEventTap, kCGEventTapOptionListenOnly = 1, 0, 1
    kCGKeyboardEventKeycode, kCGMouseEventButtonNumber = "keycode", "button"
    kCFRunLoopCommonModes, kCFRunLoopDefaultMode = "common", "default"
    kCGWindowListOptionOnScreenOnly, kCGWindowListExcludeDesktopElements = 1, 16
    kCGNullWindowID = 0
    kCGEventSourceStateCombinedSessionState = "session"
    kCGMouseButtonLeft, kCGMouseButtonRight, kCGMouseButtonCenter = 0, 1, 2
    kCGImageDestinationLossyCompressionQuality = "quality"

    def __init__(self) -> None:
        super().__init__("Quartz")
        self.allowed = True
        self.taps: list[Struct] = []
        self.dropped_events = 0
        self.asked: list[str] = []
        self.windows: list[dict] = []
        self.pointer = (0.0, 0.0)
        # What the player holds down: "button 0" or "key 13".
        self.held: set[str] = set()
        self.stopped = threading.Event()

    def CGPreflightListenEventAccess(self) -> bool:
        return self.allowed

    def CGPreflightScreenCaptureAccess(self) -> bool:
        return self.allowed

    def CGRequestListenEventAccess(self) -> None:
        self.asked.append("listen")

    def CGRequestScreenCaptureAccess(self) -> None:
        self.asked.append("screen")

    def CGEventTapCreate(self, tap, place, options, mask, callback, context):
        assert options == self.kCGEventTapOptionListenOnly
        if not self.allowed:
            return None
        created = Struct(
            tappingProcess=os.getpid(),
            eventsOfInterest=mask & ~self.dropped_events,
            callback=callback,
            enabled=0,
        )
        self.taps.append(created)
        return created

    def CGGetEventTapList(self, limit, taps, count):
        return 0, self.taps, len(self.taps)

    def CGEventTapEnable(self, tap, enable) -> None:
        tap.enabled += enable

    def CFMachPortInvalidate(self, tap) -> None:
        self.taps.remove(tap)

    def CFMachPortCreateRunLoopSource(self, allocator, tap, order):
        return tap

    def CFRunLoopGetCurrent(self):
        return threading.current_thread()

    def CFRunLoopAddSource(self, loop, source, mode) -> None:
        pass

    def CFRunLoopRun(self) -> None:
        self.stopped.wait()

    def CFRunLoopStop(self, loop) -> None:
        self.stopped.set()

    def CFRunLoopRunInMode(self, mode, seconds, once) -> None:
        assert threading.current_thread() is threading.main_thread()

    def CGEventGetIntegerValueField(self, event, field) -> int:
        return getattr(event, field)

    def CGEventGetFlags(self, event) -> int:
        return event.flags

    def CGEventSourceButtonState(self, state, button) -> bool:
        assert state == "session"
        return f"button {button}" in self.held

    def CGEventSourceKeyState(self, state, key) -> bool:
        assert state == "session"
        return f"key {key}" in self.held

    def CGEventCreate(self, source):
        return Struct(location=self.pointer)

    def CGEventGetLocation(self, event):
        return event.location

    def CGWindowListCopyWindowInfo(self, options, relative):
        return self.windows

    def CGMainDisplayID(self) -> int:
        return 1

    def CGDisplayBounds(self, display):
        return Struct(origin=Struct(x=0, y=0), size=Struct(width=1728, height=1117))

    def CGImageDestinationCreateWithData(self, data, kind, count, options):
        assert kind == "public.jpeg" and count == 1
        return Struct(data=data)

    def CGImageDestinationAddImage(self, encoder, image, options) -> None:
        encoder.data.extend(image)

    def CGImageDestinationFinalize(self, encoder) -> bool:
        return True


class FakeScreenCapture(types.ModuleType):
    """Delivers its results on another thread, as macOS does."""

    def __init__(self) -> None:
        super().__init__("ScreenCaptureKit")
        self.windows: list[int] = []
        self.image = b"jpeg"
        self.error: str | None = None
        self.shots: list[tuple[int, dict]] = []
        outer = self

        class SCShareableContent:
            @staticmethod
            def getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(
                exclude, only, done
            ) -> None:
                windows = [
                    Struct(windowID=lambda number=number: number)
                    for number in outer.windows
                ]
                content = Struct(windows=lambda: windows)
                threading.Thread(target=done, args=(content, None)).start()

        class SCContentFilter:
            @classmethod
            def alloc(cls):
                return cls()

            def initWithDesktopIndependentWindow_(self, window):
                self.window = window.windowID()
                return self

            def pointPixelScale(self) -> float:
                return 2.0

        class SCStreamConfiguration:
            @classmethod
            def new(cls):
                return cls()

            def __getattr__(self, name: str):
                assert name.startswith("set") and name.endswith("_"), name
                return lambda value: self.__dict__.update({name[3:-1]: value})

        class SCScreenshotManager:
            @staticmethod
            def captureImageWithFilter_configuration_completionHandler_(
                content, config, done
            ) -> None:
                outer.shots.append((content.window, dict(vars(config))))
                image = None if outer.error else outer.image
                threading.Thread(target=done, args=(image, outer.error)).start()

        self.SCShareableContent, self.SCContentFilter = (
            SCShareableContent,
            SCContentFilter,
        )
        self.SCStreamConfiguration = SCStreamConfiguration
        self.SCScreenshotManager = SCScreenshotManager


@pytest.fixture
def mac(monkeypatch: pytest.MonkeyPatch) -> Iterator[Struct]:
    quartz, capture = FakeQuartz(), FakeScreenCapture()
    front = Struct(
        processIdentifier=lambda: GAME,
        localizedName=lambda: "Path of Exile",
        bundleIdentifier=lambda: "com.GGG.PathOfExile",
    )
    appkit = types.ModuleType("AppKit")
    appkit.NSWorkspace = Struct(
        sharedWorkspace=lambda: Struct(frontmostApplication=lambda: appkit.front)
    )
    appkit.front = front
    appkit.NSMutableData = Struct(data=bytearray)
    objc = types.ModuleType("objc")
    objc.autorelease_pool = nullcontext
    for name, module in {
        "Quartz": quartz,
        "ScreenCaptureKit": capture,
        "AppKit": appkit,
        "objc": objc,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.delitem(sys.modules, "companion.macos", raising=False)
    monkeypatch.setattr(companion, "macos", None, raising=False)
    macos = importlib.import_module("companion.macos")
    yield Struct(macos=macos, quartz=quartz, capture=capture, appkit=appkit)
    quartz.stopped.set()
    sys.modules.pop("companion.macos", None)


class Presses:
    """A listener for one key, and what it reported."""

    def __init__(self, mac: Struct, name: str) -> None:
        self.seen: list[str] = []
        self.mac = mac
        self.listener = mac.macos.KeyListener(
            KEYS[name],
            lambda: self.seen.append("down"),
            lambda: self.seen.append("up"),
        )
        self.tap = mac.quartz.taps[-1]

    def event(self, kind: int, code: int, flags: int = 0) -> None:
        # Quartz only delivers what the tap asked for.
        if kind in (TIMEOUT, USER_INPUT) or self.tap.eventsOfInterest & (1 << kind):
            event = Struct(keycode=code, button=code, flags=flags)
            self.tap.callback(None, kind, event, None)


def test_the_right_option_key_is_told_from_the_left_one(mac: Struct) -> None:
    presses = Presses(mac, "right_option")
    presses.event(FLAGS_CHANGED, 58, LEFT_OPTION_DOWN)
    assert presses.seen == []
    presses.event(FLAGS_CHANGED, 61, LEFT_OPTION_DOWN | RIGHT_OPTION_DOWN)
    assert presses.seen == ["down"]
    # The left one is still down when the right one comes up.
    presses.event(FLAGS_CHANGED, 61, LEFT_OPTION_DOWN)
    assert presses.seen == ["down", "up"]


def test_a_keyboard_that_does_not_tell_sides_apart_works(mac: Struct) -> None:
    presses = Presses(mac, "right_option")
    presses.event(FLAGS_CHANGED, 61, 1 << 19)
    presses.event(FLAGS_CHANGED, 61, 0)
    assert presses.seen == ["down", "up"]


def test_typing_never_reaches_a_listener_for_a_modifier(mac: Struct) -> None:
    presses = Presses(mac, "right_option")
    assert presses.tap.eventsOfInterest == 1 << FLAGS_CHANGED


def test_a_held_function_key_repeats_but_is_pressed_once(mac: Struct) -> None:
    presses = Presses(mac, "f5")
    presses.event(KEY_DOWN, 0)
    for _ in range(5):
        presses.event(KEY_DOWN, 96)
    presses.event(KEY_UP, 0)
    presses.event(KEY_UP, 96)
    assert presses.seen == ["down", "up"]


def test_only_the_chosen_side_button_counts(mac: Struct) -> None:
    presses = Presses(mac, "mouse4")
    for button in (2, 4, 3):
        presses.event(OTHER_DOWN, button)
        presses.event(OTHER_UP, button)
    assert presses.seen == ["down", "up"]


@pytest.mark.parametrize("reason", [TIMEOUT, USER_INPUT])
def test_a_listener_macos_switched_off_is_switched_on_again(
    mac: Struct, reason: int
) -> None:
    presses = Presses(mac, "f5")
    presses.event(KEY_DOWN, 96)
    enabled = presses.tap.enabled
    presses.event(reason, 0)
    # The release may have been missed, and the recording must not run on.
    assert presses.seen == ["down", "up"]
    assert presses.tap.enabled == enabled + 1
    presses.event(KEY_DOWN, 96)
    assert presses.seen == ["down", "up", "down"]


def test_missing_permissions_are_named_and_asked_for(mac: Struct) -> None:
    assert mac.macos.missing_permissions(KEYS["f5"]) == []
    mac.quartz.allowed = False
    assert mac.macos.missing_permissions(KEYS["f5"]) == ["输入监听", "屏幕录制"]
    assert mac.quartz.asked == ["listen", "screen"]
    with pytest.raises(RuntimeError, match="输入监听"):
        Presses(mac, "f5")


def test_a_tap_without_its_keyboard_events_is_an_error(mac: Struct) -> None:
    mac.quartz.dropped_events = 1 << KEY_UP
    with pytest.raises(RuntimeError, match="输入监听"):
        Presses(mac, "f5")
    assert mac.quartz.taps == []


def test_the_listener_stops(mac: Struct) -> None:
    presses = Presses(mac, "f5")
    presses.listener.stop()
    assert mac.quartz.taps == [] and not presses.listener.thread.is_alive()


def window(owner: int, number: int, *frame: float) -> dict:
    bounds = dict(zip(("X", "Y", "Width", "Height"), frame, strict=True))
    return {
        "kCGWindowOwnerPID": owner,
        "kCGWindowNumber": number,
        "kCGWindowBounds": bounds,
    }


def test_only_the_games_own_window_is_captured(mac: Struct) -> None:
    mac.quartz.windows = [
        window(OTHER, 1, 0, 0, 3000, 2000),
        window(GAME, 2, 0, 0, 50, 20),
        window(GAME, 3, 100, 50, 1600, 900),
        # Behind it, and as large.
        window(GAME, 4, 100, 50, 1600, 900),
    ]
    mac.capture.windows = [1, 2, 3, 4]
    mac.quartz.pointer = (900, 275)
    picture = mac.macos.capture(GAME)
    assert picture == (b"jpeg", (0.5, 0.25), (100, 50, 1600, 900))
    ((captured, config),) = mac.capture.shots
    assert captured == 3
    assert config == {
        "Width": 3200,
        "Height": 1800,
        "ShowsCursor": True,
        "IgnoreShadowsSingleWindow": True,
    }
    # Whoever reads small letters does without the pointer in front of them.
    mac.macos.capture(GAME, cursor=False)
    assert mac.capture.shots[1] == (3, {**config, "ShowsCursor": False})


@pytest.mark.parametrize("trouble", ["no window", "gone", "refused"])
def test_a_picture_that_fails_says_why(mac: Struct, trouble: str) -> None:
    if trouble != "no window":
        mac.quartz.windows = [window(GAME, 3, 100, 50, 1600, 900)]
    if trouble == "refused":
        mac.capture.windows, mac.capture.error = [3], "declined"
    with pytest.raises(
        RuntimeError, match="declined" if trouble == "refused" else "找不到游戏窗口"
    ):
        mac.macos.capture(GAME)


def test_a_view_is_a_picture_to_look_at(mac: Struct) -> None:
    output = io.BytesIO()
    Image.new("RGB", (8, 6), "white").save(output, "JPEG")
    mac.capture.windows, mac.capture.image = [3], output.getvalue()
    mac.quartz.windows = [window(GAME, 3, 100, 50, 400, 300)]
    mac.quartz.pointer = (200, 125)
    seen = mac.macos.view(GAME)
    assert seen.image.size == (8, 6) and seen.image.getpixel((4, 3)) == (255,) * 3
    assert seen.pointer == (0.25, 0.25) and seen.frame == (100, 50, 400, 300)
    [(_, config)] = mac.capture.shots
    assert not config["ShowsCursor"]


@pytest.mark.parametrize(
    "held, busy",
    [
        ("", False),
        ("button 0", True),
        ("button 1", True),
        # W, 1, the space bar, Shift and Ctrl.
        ("key 13", True),
        ("key 18", True),
        ("key 49", True),
        ("key 56", True),
        ("key 59", True),
        # Option, which the companion can listen to, and the Caps Lock key that can stay on.
        ("key 61", False),
        ("key 57", False),
    ],
)
def test_the_players_hands(mac: Struct, held: str, busy: bool) -> None:
    mac.quartz.held = {held}
    assert mac.macos.pressing() == busy


def test_the_app_in_front_is_named(mac: Struct) -> None:
    assert mac.macos.front_app() == (GAME, "Path of Exile com.GGG.PathOfExile")
    mac.appkit.front = None
    assert mac.macos.front_app() == (0, "")
    assert mac.macos.main_display() == (0, 0, 1728, 1117)


def test_every_key_can_be_chosen_in_the_settings() -> None:
    assert get_args(Settings.model_fields["companion_key"].annotation) == tuple(KEYS)
