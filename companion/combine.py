"""Combines the essences in the stash to their highest tier.

The essence tab has an UPGRADE button below it. Clicking it frames every stack that can be combined, three of a
tier into one of the next, and clicking a framed stack combines one such three. The stacks that grow as others
shrink are framed in their turn, so clicking whatever is framed, again and again, leaves every kind with fewer
than three below its highest tier. Essences without a tier are never framed.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable

from companion import control, exchange, landmarks, scene, wishes
from companion.desk import TAB_NAMES, Desk
from companion.exchange import Point
from companion.trade import Trader, Trouble
from PIL import Image

# How long the whole takes at most, and how many rounds of clicking there can be. A stack of a few hundred takes
# a round for every three of it, and each round can frame the next tier again.
MOST_SECONDS, MOST_ROUNDS = 600, 200
# How often the button is clicked, and how long the game needs to answer it.
TRIES, READY_IN = 2, 0.8

SAID = re.compile(
    r"精华.*(合成|升级|升到|三合一|[到成至]最高)|"
    r"(合成|升级).{0,6}精华|"
    r"(?:upgrade|combine)\s+(?:all\s+)?(?:the\s+)?essences",
    re.IGNORECASE,
)
# Selling or asking about them is something else.
ELSE = re.compile(
    rf"卖|多少|哪|别|不|吗|[?？]|价|有什么|sell|how|{wishes.ADVICE}|{wishes.ASKED}",
    re.IGNORECASE,
)

NO_TAB = "没找到仓库的精华页。先自己打开仓库的精华页，再说一次。"
DONE = "精华合成好了，一共点了 {times} 次，剩下的都不到三个，合不了了。"
NOT_READY = (
    "点了精华页下面的 UPGRADE 没有反应，所以还没合。先自己打开仓库的精华页，再说一次。"
)
NOTHING = "精华都已经是合不了的了，没有三个同级的。"

# Where the cells of the essence tab stand, in pixels of a window 1440 high: the first row, the pitch, and the
# columns of the two halves. The highest tier of a kind is at the outer edge of its half, and the halves are
# mirrored, so no column says which tier it is; the frame the game draws does.
FIRST_ROW, PITCH, ROWS = 241.5, 65.5, 12
COLUMNS = [90.5 + PITCH * column for column in range(7)] + [
    607 + PITCH * column for column in range(4)
]
# The frame stands so far above and below the middle of a cell, and is this pale yellow.
FRAME, REACH = 28, 3
# The UPGRADE button below the tab.
BUTTON = (440, 1084)


def hear(text: str) -> bool:
    """Whether the words ask for the essences to be combined."""
    return bool(SAID.search(text)) and not ELSE.search(text)


def framed(image: Image.Image) -> list[Point]:
    """The cells the game has framed as ones that can be combined, as shares of the window."""
    import numpy as np

    pixels = np.asarray(image.convert("RGB")).astype(np.int16)
    red, green, blue = pixels[:, :, 0], pixels[:, :, 1], pixels[:, :, 2]
    yellow = (
        (red > 180) & (green > 180) & (blue > 70) & (blue < 200) & (red - blue > 50)
    )
    scale = image.height / 1440
    found = []
    for row in range(ROWS):
        middle = (FIRST_ROW + PITCH * row) * scale
        for column in COLUMNS:
            centre = column * scale
            across = slice(int(centre - 16 * scale), int(centre + 16 * scale))
            lines = [
                yellow[int(middle + side * FRAME * scale) + off, across].mean()
                for side in (-1, 1)
                for off in range(-REACH, REACH + 1)
            ]
            if max(lines) > 0.5:
                found.append((centre / image.width, middle / image.height))
    return found


class Combiner:
    """Understands that the essences are to be combined, and does it."""

    def __init__(
        self,
        trader: Trader,
        show: Callable[[str], None],
        note: Callable[[str], None],
    ) -> None:
        self.trader, self.show, self.note = trader, show, note
        self.desk = Desk(trader)

    async def answer(
        self, words: str, process: int, begin: Callable[[], None]
    ) -> str | None:
        """Does what the words ask for, and gives what to say then. None if they are about something else.

        `begin` is called before the first click.
        """
        if not hear(words):
            return None
        self.trader.attach(process)
        begin()
        try:
            async with asyncio.timeout(MOST_SECONDS):
                return await self.combine()
        except (Trouble, TimeoutError) as trouble:
            said = (
                str(trouble)
                if isinstance(trouble, Trouble)
                else "时间太久了，我先停下来。"
            )
            self.note(f"合成精华停下来了：{said} 最后的画面：{self.trader.keep()}")
            return said

    async def combine(self) -> str:
        hands = self.trader.hands
        self.show("去仓库的精华页……")
        turned = await self.reach()
        image = await hands.look()
        if not turned and not await self.combining(image):
            raise Trouble(NO_TAB)
        for _ in range(TRIES):
            if await self.combining(image):
                break
            await hands.click(self.button(image))
            await asyncio.sleep(READY_IN)
            image = await hands.look()
        else:
            # Without the frames it would look as if nothing could be combined.
            if not await self.combining(image):
                raise Trouble(NOT_READY)
        times = 0
        for _ in range(MOST_ROUNDS):
            # The description of the stack below the pointer covers the rows above it.
            hands.move((0.5, 0.5))
            await asyncio.sleep(control.SETTLE_SECONDS)
            cells = framed(await hands.look())
            if not cells:
                break
            self.show(f"合成精华：这一轮有 {len(cells)} 格能合……")
            for cell in cells:
                await hands.click(cell)
                times += 1
                await asyncio.sleep(0.12)
        else:
            raise Trouble("合了很多轮还没合完，我先停下来。")
        # Closing the windows leaves the combining way; Esc is the player's own key and is not pressed for them,
        # and the button does not leave it.
        if await self.combining(await hands.look()):
            await hands.press("space")
            await asyncio.sleep(control.SETTLE_SECONDS)
        self.note(f"合成精华：一共点了 {times} 次")
        return DONE.format(times=times) if times else NOTHING

    async def combining(self, image: Image.Image) -> bool:
        """Whether the game is in the combining way, as the line it writes across the top of the tab says."""
        words = await asyncio.to_thread(scene.words_of, image)
        return any("ESSENCES IN THE STASH" in word.text.upper() for word in words)

    def button(self, image: Image.Image) -> Point:
        """Where the UPGRADE button stands, as shares of the window. It is placed by the height, like the cells."""
        scale = image.height / 1440
        return BUTTON[0] * scale / image.width, BUTTON[1] * scale / image.height

    async def reach(self) -> bool:
        """Opens the essence tab of the stash, whatever is open now. False if no tab is named for essences, in
        which case the page that is open may still be it."""
        trader = self.trader
        if await trader.is_open():
            if not await self.desk.leave():
                raise Trouble("交易所的窗口关不掉，我先停下来。")
            trader.near = None
        if not await asyncio.to_thread(exchange.stash_open, await trader.hands.look()):
            if not await self.desk.open_stash():
                if trader.walk_to is None:
                    raise Trouble(NO_TAB)
                await trader.walk_to(landmarks.STASH)
        names = re.compile(TAB_NAMES["精华"], re.IGNORECASE)
        if await self.desk.turn_to(names, []):
            await asyncio.sleep(1.5)
            return True
        return False
