"""A hideout with Faustus and the Currency Exchange, which answers clicks and keys as the game does.

Its parts are at the places that were measured in pictures of the game. Most tests of the trade procedure do not read
them from a picture, but ask this stand-in what the last picture shows. It can also be drawn, for the tests that read.
"""

from __future__ import annotations

import contextlib
import functools
import io
import math
import random
from collections import Counter
from dataclasses import dataclass
from types import SimpleNamespace

from companion import exchange
from companion.control import KEY_CODES
from companion.panels import Panels
from companion.exchange import (
    FILLED,
    HAVE,
    SHORT,
    TYPED,
    WANT,
    Amount,
    Choices,
    Entry,
    Exchange,
    Market,
    Offer,
    Order,
    Outside,
    Place,
    Point,
    Side,
)
from PIL import Image, ImageDraw, ImageFont
from tests.bazaar import Bazaar, Stand

GAME = (501, "Path of Exile com.GGG.PathOfExile")
# A window on a Mac with a title bar that is 28 high.
FRAME = (40.0, 60.0, 1728.0, 1000.0)
BAR = 28
HEIGHT = FRAME[3] - BAR
MIDDLE = FRAME[2] / 2, BAR + 0.16 * HEIGHT
SMALLER = 8
# The list of items is so far from the middle of the exchange, and its search field from where it was in the pictures of
# the game.
OFF, FIELD_OFF = (0.03, 0.02), (-0.04, 0.015)
CLEAR = 0.19, 0.696
CHAOS, DIVINE = "Chaos Orb", "Divine Orb"
TIERS = "Whispering Muttering Weeping Wailing Screaming Shrieking Deafening".split()
MOODS = (
    "Hatred Woe Greed Contempt Sorrow Anger Torment Fear Suffering Rage Wrath Doubt Loathing Zeal Anguish Spite Scorn "
    "Envy Misery Dread"
).split()
ITEMS = {
    **dict.fromkeys((CHAOS, DIVINE, "Exalted Orb", "Vaal Orb"), "currency"),
    **dict.fromkeys(
        ("Orb of Regret", "Orb of Scouring", "Gemcutter's Prism"), "currency"
    ),
    "Eldritch Chaos Orb": "currency",
    **{f"{tier} Essence of {mood}": "essences" for mood in MOODS for tier in TIERS},
    **{
        f"Essence of {mood}": "essences"
        for mood in "Hysteria Insanity Horror Delirium".split()
    },
    **dict.fromkeys(("Breach Scarab of Splintering", "Ambush Scarab"), "scarabs"),
    **dict.fromkeys(("Bound Fossil", "Gilded Fossil"), "delve"),
}
CATEGORIES = "all owned currency essences scarabs delve".split()
CATEGORY_LEFT, CATEGORY_TOP, CATEGORY_PITCH = -0.39, -0.019, exchange.CATEGORY
NAME_LEFT, FIRST_ROW, COLUMN = -0.142, 0.018, 0.2052
ROWS = 15
LEFT_CTRL, LEFT_ALT = 59, 58
LETTERS = {code: key for key, code in KEY_CODES.items() if len(key) == 1}
KEYS = {51: "backspace", 119: "end", 49: "space"}
FAUSTUS = (0.62, 0.45)
# The name over the stash, and how far the exchange moves if the inventory is open.
STASH_NAME, ROOM_FOR_BAG = (0.36, 0.3), -0.296
# The first cell of the inventory, from the right edge and the top of the game's picture, and how far the next one is.
FIRST_CELL, CELL_PITCH = (-622.2 / 1080, 614.7 / 1080), 53 / 1080
CELLS, ROWS_OF_BAG = 60, 5
# The button of the question whether an order is really to be closed.
CONFIRM = (0.0, 0.35)
# So much time passes in the bazaar with every picture that is taken.
LOOK_SECONDS = 0.35
PLACES = [(x, y) for y in exchange.ORDER_ROWS for x in exchange.ORDER_COLUMNS]


@dataclass
class Listing:
    """An order that was placed: what was asked for and given, how much of that is left, and what it has brought."""

    want: str
    have: str
    get: int
    left: float
    bought: float = 0
    each: float = 0
    done: bool = False
    give: int = 0
    closed: bool = False
    # The same order in the bazaar, and what was already taken out of it on both sides.
    stand: Stand | None = None
    taken: tuple[int, int] = (0, 0)

    def __post_init__(self) -> None:
        self.give = self.give or int(self.left)

    def follow(self) -> None:
        """Takes over what has happened in the bazaar."""
        if self.stand:
            self.done = self.stand.state == "completed"
            self.closed = self.stand.closed
            self.bought = self.stand.got - self.taken[0]
            self.left = self.stand.left - self.taken[1]


class Game:
    """Gets its input as Quartz events, and is the desktop of the companion too.

    The market never moves, unless there is a bazaar.
    """

    def __init__(self, bazaar: Bazaar | None = None) -> None:
        self.bazaar = bazaar
        # What Faustus knows of: what the player carries, and the stash tabs that were opened.
        self.owned: dict[str, int] = {CHAOS: 100}
        # What one piece brings, in Chaos Orbs, and how many of these are there at that price. The best comes first.
        self.market: dict[str, list[tuple[float, int]]] = {DIVINE: [(157.5, 100000)]}
        self.gold, self.gold_each = 1_000_000, 25
        self.orders: list[Listing] = []
        # How many stacks of 20 fit into the inventory, and what has been taken there.
        self.room, self.bag = 60, Counter()
        # "world", "talk", "exchange" or "list".
        self.shown = "world"
        self.names_shown, self.ctrl_opens, self.stash_open = True, True, False
        self.owned_tab, self.counts_shown = True, True
        # An input method can keep the letters. The next digit then only chooses one of its proposals.
        self.letters_arrive, self.kept = True, ""
        # So many pixels move the list by a row.
        self.pitch = 100
        # Whether the list still has the last word in its search field when it is opened again, and the last category of
        # that side, and whether it shows its categories while there is a word.
        self.word_stays, self.tab_stays, self.tabs_stay = False, False, True
        self.last_tab: dict[str, str] = {}
        # Items that cannot be chosen, those that are not in the list any more, and all that were chosen there.
        self.stuck: set[str] = set()
        self.absent: set[str] = set()
        self.picked: set[str] = set()
        # The words that the list was filtered by.
        self.searched: set[str] = set()
        # Whether something keeps the order from being placed.
        self.refuses = False
        # Whether the cross closes an order at once if it is clicked with Ctrl, and the order that the game asks about.
        self.ctrl_closes, self.asks_about = True, None
        # Whether Alt shows both sides of the market.
        self.alt_shows = True
        # The cells of the inventory with something in them, whether it is open, and the key that opens it.
        self.filled: dict[int, tuple[str, int]] = {}
        self.inventory, self.bag_key = False, "i"
        # Whether an order takes what it gives from the stash before it takes it from the inventory, whether the name of
        # the stash can be seen, and whether its open page takes what is moved there.
        self.stash_first, self.stash_named, self.stash_takes = True, True, True
        # How many stacks of what an order has brought the right button takes, and whether a better price than the one
        # that was asked for leaves some pieces instead of bringing more.
        self.right_takes, self.gives_back = 99, False
        # Whether the list also has what is on the other side.
        self.shows_both = False
        self.side, self.tab, self.word, self.scrolled = "", "all", "", 0
        self.chosen = {WANT: "", HAVE: ""}
        self.typed = {WANT: "", HAVE: ""}
        self.focus = ""
        self.front = GAME
        self.pointer = (0.0, 0.0)
        self.held: set[int] = set()
        self.selected = False
        # Keys that went to the world, where they are skills and flasks, and clicks in a window that hit nothing.
        self.stray: list[str] = []
        self.lost: list[tuple] = []
        self.placed: list[tuple] = []
        # Every event that was sent, and how many pictures were taken.
        self.events: list[dict] = []
        self.captures = 0
        # What the last picture shows. A test can change it before it is read.
        self.seen = self.snapshot()
        self.blur = lambda seen: seen
        # Whether the pictures are drawn, for a reader that looks at them.
        self.drawn = False

    # ---- companion.macos

    def front_app(self) -> tuple[int, str]:
        return self.front

    def capture(self, process: int) -> SimpleNamespace:
        self.captures += 1
        self.pass_time(LOOK_SECONDS)
        self.searched |= {self.word} - {""}
        self.seen = self.blur(self.snapshot())
        picture = jpeg(draw(self.seen)) if self.drawn else BLANK
        return SimpleNamespace(jpeg=picture, pointer=(0.5, 0.5), frame=FRAME)

    @contextlib.contextmanager
    def awake(self):
        self.events.append({"kind": "awake"})
        yield
        self.events.append({"kind": "asleep"})

    def pass_time(self, seconds: float) -> None:
        if self.bazaar:
            self.bazaar.advance(seconds)
            for order in self.orders:
                order.follow()

    # ---- What companion.control uses of Quartz. Every constant is its own name.

    def __getattr__(self, name: str) -> str:
        if name.startswith("kCG"):
            return name.removeprefix("kCGEvent")
        raise AttributeError(name)

    def CGEventCreateKeyboardEvent(self, source, code: int, down: bool) -> dict:
        return {"kind": "KeyDown" if down else "KeyUp", "code": code}

    def CGEventCreateMouseEvent(self, source, kind: str, at, button) -> dict:
        return {"kind": kind, "at": at}

    def CGEventCreateScrollWheelEvent(self, source, unit, wheels, amount) -> dict:
        return {"kind": "Scroll", "amount": amount}

    def CGEventSetFlags(self, event: dict, flags: int) -> None:
        event["flags"] = flags

    def CGEventSetIntegerValueField(self, event: dict, field: str, value: int) -> None:
        event[field] = value

    def CGEventPost(self, tap: str, event: dict) -> None:
        kind, code = event["kind"], event.get("code")
        self.events.append(event)
        if "at" in event:
            left, top, _, _ = FRAME
            # From the middle of MARKET RATIO, in heights of the game, as everything is measured.
            self.pointer = (
                (event["at"][0] - left - MIDDLE[0]) / HEIGHT - self.shift()[0],
                (event["at"][1] - top - MIDDLE[1]) / HEIGHT,
            )
            if kind in ("LeftMouseUp", "RightMouseUp"):
                double = event.get("kCGMouseEventClickState") == 2
                self.click(kind.startswith("Right"), LEFT_CTRL in self.held, double)
        elif kind == "Scroll":
            if self.shown == "list":
                lines = len(self.rows()) - ROWS
                self.scrolled -= int(event["amount"] / self.pitch)
                self.scrolled = max(0, min(self.scrolled, lines))
        elif kind == "KeyDown":
            self.held.add(code)
            if code not in (LEFT_CTRL, LEFT_ALT):
                self.press(LETTERS.get(code) or KEYS.get(code, str(code)))
        else:
            self.held.discard(code)

    # ---- Input

    def over(self, box: tuple[float, float, float, float]) -> bool:
        (x, y), (left, top, right, bottom) = self.pointer, box
        return left < x < right and top < y < bottom

    def near(self, spot: tuple[float, float], reach: float = 0.015) -> bool:
        return math.dist(self.pointer, spot) < reach

    def shift(self) -> Point:
        """The exchange makes room for the inventory."""
        moves = self.inventory and self.shown in ("exchange", "list")
        return (ROOM_FOR_BAG if moves else 0.0), 0.0

    def click(self, right: bool, ctrl: bool, double: bool) -> None:
        self.focus = "" if self.shown != "list" else self.focus
        at = self.pointer
        if (
            self.inventory
            and (index := self.cell_at(both(at, self.shift()))) is not None
        ):
            if self.stash_open and ctrl and not right and self.stash_takes:
                self.filled.pop(index, None)
            return
        if not getattr(self, f"click_{self.shown}")(right, ctrl, double):
            self.lost.append((self.shown, at))

    def cell_at(self, spot: Point) -> int | None:
        """The cell of the inventory at a place that is measured from the middle of MARKET RATIO."""
        x, y = share(spot)
        near = (0.4 * CELL_PITCH * HEIGHT / side for side in FRAME[2:])
        wide, high = near
        return next(
            (
                index
                for index in range(CELLS)
                for at in [cell(index)]
                if abs(at[0] - x) < wide and abs(at[1] - y) < high
            ),
            None,
        )

    def person(self) -> Point:
        """Where Faustus stands."""
        return self.seen_from_the_middle(FAUSTUS)

    def seen_from_the_middle(self, at: Point) -> Point:
        """A share of the window, measured from the middle of MARKET RATIO instead."""
        x, y = at[0] * FRAME[2], at[1] * FRAME[3]
        return (x - MIDDLE[0]) / HEIGHT, (y - MIDDLE[1]) / HEIGHT

    # Each of these tells whether something was hit.

    def click_world(self, right: bool, ctrl: bool, double: bool) -> bool:
        x, y = self.person()
        named = self.labelled() and self.near((x, y - 0.07), 0.02)
        if not self.stash_open and (named or self.near((x, y), 0.03)):
            self.shown = "exchange" if ctrl and self.ctrl_opens else "talk"
        elif self.labelled() and self.near(self.seen_from_the_middle(STASH_NAME), 0.02):
            self.stash_open = self.inventory = True
        # The character only walks there.
        return True

    def click_talk(self, right: bool, ctrl: bool, double: bool) -> bool:
        if self.near((0.0, 0.3), 0.03):
            self.shown = "exchange"
        return self.shown == "exchange"

    def click_exchange(self, right: bool, ctrl: bool, double: bool) -> bool:
        if self.near(exchange.PARKED, 0.03):
            # An empty place in the window locks what was typed.
            return True
        for side in (WANT, HAVE):
            left, top, end, bottom = exchange.AMOUNTS[side]
            if self.over((left, top, end + 0.005, bottom)):
                self.focus, self.selected = side, double
                return True
            left, top, end, bottom = exchange.NAMES[side]
            if self.over((left - 0.035, top, end, bottom)):
                self.shown, self.side, self.focus = "list", side, "search"
                self.tab, self.scrolled = "all", 0
                if self.tab_stays:
                    self.tab = self.last_tab.get(side, "all")
                self.word = self.word if self.word_stays else ""
                return True
        if self.asks_about:
            if self.near(CONFIRM, 0.03):
                self.close(self.asks_about)
            self.asks_about = None
            return True
        if self.over(exchange.BUTTON_BOX) and self.lit():
            self.place()
            return True
        for order, (x, y) in zip(self.orders, PLACES):
            if self.near((x + exchange.ORDER_CLOSE[0], y + exchange.ORDER_CLOSE[1])):
                if self.state(order) == "listed":
                    if ctrl and self.ctrl_closes:
                        self.close(order)
                    else:
                        self.asks_about = order
                return True
            for which, spot in (
                ("bought", exchange.ORDER_BUYING),
                ("left", exchange.ORDER_SELLING),
            ):
                if self.near((x + spot[0], y + spot[1])) and ctrl:
                    self.take(order, which, right)
                    return True
        return False

    def click_list(self, right: bool, ctrl: bool, double: bool) -> bool:
        field = (
            -0.05 + FIELD_OFF[0],
            0.68 + FIELD_OFF[1],
            0.18 + FIELD_OFF[0],
            0.712 + FIELD_OFF[1],
        )
        self.pointer = self.pointer[0] - OFF[0], self.pointer[1] - OFF[1]
        if self.near(exchange.LIST_CLOSE):
            self.shown, self.focus = "exchange", ""
            return True
        if self.over(field):
            self.focus = "search"
            return True
        for number, tab in enumerate(self.tabs()):
            middle = CATEGORY_TOP + CATEGORY_PITCH * number
            if self.over((CATEGORY_LEFT, middle - 0.015, -0.22, middle + 0.015)):
                self.tab, self.scrolled, self.focus = tab, 0, ""
                self.last_tab[self.side] = tab
                return True
        for name, (x, y) in self.cells():
            if self.over((x - 0.04, y - 0.02, x + 0.16, y + 0.02)):
                if name not in self.stuck:
                    self.chosen[self.side], self.shown = name, "exchange"
                    self.focus = ""
                    self.picked.add(name)
                return True
        return False

    def press(self, key: str) -> None:
        if self.kept and (key == "backspace" or key.isdigit()):
            self.stray += [key] * key.isdigit()
            self.kept = self.kept[:-1] if key == "backspace" else ""
        elif not self.letters_arrive and key.isalpha() and len(key) == 1:
            self.kept += key
        elif self.focus == "search" and self.shown == "list":
            if key == "backspace":
                self.word = self.word[:-1]
            elif key != "end":
                self.word, self.scrolled = (
                    self.word + (" " if key == "space" else key),
                    0,
                )
        elif self.focus and self.shown == "exchange":
            text = "" if self.selected and key != "end" else self.typed[self.focus]
            self.selected = self.selected and key == "end"
            if key == "backspace":
                self.typed[self.focus] = text[:-1]
            elif key.isdigit():
                self.typed[self.focus] = text + key
        elif key == "space":
            self.stash_open = self.inventory = False
            self.shown = "world"
        elif key == self.bag_key:
            self.inventory = not self.inventory
        else:
            self.stray.append(key)

    # ---- The market

    def sides(self) -> Market:
        """What is offered for the two chosen items, and what others want for the same."""
        want, have = self.chosen[WANT], self.chosen[HAVE]
        if self.bazaar:
            return self.bazaar.view(want, have)
        available = [Offer(*offer) for offer in self.offers_for(want, have)]
        # Those who want the same ask for a tenth more.
        competing = [
            Offer(1.1 * price, math.ceil(stock / price)) for price, stock in available
        ]
        return Market(
            Side(tuple(available[: exchange.OFFERS])),
            Side(tuple(reversed(competing[: exchange.OFFERS]))),
        )

    def offers_for(self, want: str, have: str) -> list[tuple[float, int]]:
        """What one piece brings, and how many pieces of the wanted item there are. The best comes first."""
        if self.bazaar:
            return [
                tuple(offer) for offer in self.bazaar.view(want, have).available.offers
            ]
        if want == CHAOS:
            return self.market.get(have, [])
        price = self.market.get(want, [(0.0, 0)])[0][0]
        if have == CHAOS:
            return [(1 / price, 1000)] if price else []
        return [
            (each / price, math.ceil(stock / price))
            for each, stock in self.market.get(have, [])
            if price
        ]

    def ratio(self) -> float | None:
        """At what price somebody takes the last one of the typed pieces."""
        if self.bazaar:
            pieces = int(self.typed[HAVE] or 0) or 1
            return self.bazaar.price_of(self.chosen[WANT], self.chosen[HAVE], pieces)
        offers = self.offers_for(self.chosen[WANT], self.chosen[HAVE])
        rest = int(self.typed[HAVE] or 1)
        for price, stock in offers:
            rest -= stock / price
            if rest <= 0:
                return price
        return offers[-1][0] if offers else None

    def numbers(self) -> dict[str, int | None]:
        """The two amounts, with those that the game fills in."""
        numbers = {
            side: int(text) if text else None for side, text in self.typed.items()
        }
        price = self.ratio()
        if price is None:
            return numbers
        if numbers[HAVE] is None and numbers[WANT] is None:
            numbers[HAVE] = max(1, math.ceil(1 / price))
        if numbers[WANT] is None:
            numbers[WANT] = math.floor(numbers[HAVE] * price + 1e-9)
        elif numbers[HAVE] is None:
            numbers[HAVE] = math.ceil(numbers[WANT] / price)
        return numbers

    def cost(self) -> int:
        return self.gold_each * (self.numbers()[WANT] or 0)

    def lit(self) -> bool:
        have = self.typed[HAVE]
        return bool(
            all(self.chosen.values())
            and all(self.typed.values())
            and int(have) <= self.owned.get(self.chosen[HAVE], 0)
            and self.cost() <= self.gold
            and len(self.orders) < 10
        )

    def place(self) -> None:
        if self.refuses:
            return
        give, get = int(self.typed[HAVE]), int(self.typed[WANT])
        self.gold -= self.cost()
        have, want = self.chosen[HAVE], self.chosen[WANT]
        self.use(have, give)
        self.owned[have] -= give
        self.placed.append((have, give, want, get))
        order = Listing(want, have, get, give, each=get / give)
        self.orders.append(order)
        self.typed = {WANT: "", HAVE: ""}
        if self.bazaar:
            order.stand = self.bazaar.place(want, get, have, give)
            order.follow()
            return
        # Those who offer as much or more take a part each.
        offers = self.offers_for(want, have)
        for number, (price, stock) in enumerate(offers):
            if price < order.each - 1e-9 or not order.left:
                break
            part = min(order.left, stock / price)
            if self.gives_back:
                part = min(part, (order.get - order.bought) / price)
            order.left -= part
            order.bought += part * price
            if want == CHAOS:
                self.market[have][number] = price, stock - part * price
        order.left, order.bought = round(order.left), math.floor(order.bought + 1e-6)

    def use(self, item: str, number: int) -> None:
        """Takes what an order gives out of the inventory, as far as it does not come from the stash."""
        inside = sum(some for name, some in self.filled.values() if name == item)
        stashed = self.owned[item] - inside
        rest = max(0, number - stashed) if self.stash_first else min(number, inside)
        for index, (name, some) in list(self.filled.items()):
            if name == item and rest:
                part = min(rest, some)
                rest -= part
                self.filled[index] = name, some - part
                if part == some:
                    del self.filled[index]

    def state(self, order: Listing) -> str:
        if order.closed:
            return "cancelled"
        if not order.stand:
            order.done = order.done or not order.left or order.bought >= order.get
        return "completed" if order.done else "listed"

    def close(self, order: Listing) -> None:
        if order.stand:
            self.bazaar.close(order.stand)
        order.closed = True

    def best(self, order: Listing) -> float:
        """The ratio of the best order like this one, or the one at which it was filled."""
        if self.state(order) != "listed" or not self.bazaar:
            return order.get / order.give
        line = self.bazaar.line(order.want, order.have, True)
        return min(stand.ratio for stand in line) if line else order.get / order.give

    def take(self, order: Listing, which: str, right: bool) -> None:
        """Moves as many stacks as there is room for, or a single one with the left button."""
        if self.state(order) == "listed":
            return
        number = getattr(order, which)
        most = self.right_takes if right else 1
        stacks = min(math.ceil(number / 20), self.room, CELLS - len(self.filled), most)
        part = min(number, 20 * stacks)
        self.room -= stacks
        if part:
            item = order.want if which == "bought" else order.have
            self.bag[item] += part
            free = (index for index in range(CELLS) if index not in self.filled)
            for stack, index in zip(range(stacks), list(free)):
                self.filled[index] = item, min(20, int(part) - 20 * stack)
            if self.bazaar:
                # What is in the inventory can be given again.
                self.owned[item] = self.owned.get(item, 0) + int(part)
        setattr(order, which, number - part)
        got, rest = order.taken
        order.taken = (got + part, rest) if which == "bought" else (got, rest + part)
        if not order.left and not order.bought:
            self.orders.remove(order)

    # ---- What can be seen

    def labelled(self) -> bool:
        return self.names_shown or LEFT_ALT in self.held

    def tabs(self) -> list[str]:
        if self.word and not self.tabs_stay:
            return []
        owned = self.owned_tab and self.side == HAVE
        return [tab for tab in CATEGORIES if tab != "owned" or owned]

    def rows(self) -> list[list[str]]:
        names = [
            name
            for name, category in ITEMS.items()
            if self.tab in ("all", category)
            or self.tab == "owned"
            and self.owned.get(name)
        ]
        # What is on the other side cannot be chosen.
        other = self.chosen[WANT if self.side == HAVE else HAVE]
        gone = self.absent | {"" if self.shows_both else other}
        names = [
            name for name in names if self.word in name.lower() and name not in gone
        ]
        return [names[start : start + 3] for start in range(0, len(names), 3)]

    def cells(self) -> list[tuple[str, tuple[float, float]]]:
        """The items on the page, and where their names begin. A row that is not full stands in the middle."""
        return [
            (
                name,
                (
                    NAME_LEFT + COLUMN * (number + (3 - len(row)) / 2),
                    FIRST_ROW + exchange.ROW * line,
                ),
            )
            for line, row in enumerate(
                self.rows()[self.scrolled : self.scrolled + ROWS]
            )
            for number, name in enumerate(row)
        ]

    def spots(self, place: Point) -> list[Point]:
        """The two icons of an order and its cross, as shares of the window."""
        return [
            share(both(place, spot), self.shift())
            for spot in (
                exchange.ORDER_BUYING,
                exchange.ORDER_SELLING,
                exchange.ORDER_CLOSE,
            )
        ]

    def hovers(self) -> bool:
        return self.shown == "exchange" and self.over((-0.078, -0.015, 0.078, 0.035))

    def snapshot(self) -> SimpleNamespace:
        numbers = self.numbers() if self.shown == "exchange" else {}
        states = {}
        for side, text in self.typed.items():
            short = side == HAVE and int(text or 0) > self.owned.get(
                self.chosen[HAVE], 0
            )
            states[side] = SHORT if text and short else TYPED if text else FILLED
        chosen = all(self.chosen.values())
        return SimpleNamespace(
            shown=self.shown,
            side=self.side,
            names=dict(self.chosen),
            amounts={
                side: Amount(number, states[side] if number is not None else "")
                for side, number in numbers.items()
            },
            market=written(self.ratio()) if chosen else "Select currency...",
            own=(
                written(numbers[WANT] / numbers[HAVE])
                if numbers.get(HAVE) and numbers.get(WANT)
                else ""
            ),
            gold=self.cost() if chosen and numbers.get(WANT) is not None else None,
            lit=self.lit() if self.shown == "exchange" else False,
            orders=[
                Order(
                    *(order.get, order.give, self.state(order), *self.spots(place)),
                    *(int(order.bought), int(order.left), self.best(order)),
                )
                for order, place in zip(self.orders, PLACES)
            ],
            offers=self.offers_for(*self.chosen.values()) if self.hovers() else [],
            both=(
                self.sides()
                if chosen and self.hovers() and self.alt_shows and LEFT_ALT in self.held
                else None
            ),
            asks=self.asks_about is not None,
            shift=self.shift(),
            stash_open=self.stash_open,
            bag=[cell(index) for index in self.filled] if self.inventory else None,
            cells=self.cells() if self.shown == "list" else [],
            full=self.shown == "list" and len(self.rows()[self.scrolled :]) >= ROWS - 1,
            owned=dict(self.owned),
            counts=self.counts_shown,
            tabs=self.tabs(),
            word=self.word,
            labelled=self.shown == "world" and self.labelled() and not self.stash_open,
        )

    # ---- companion.exchange, for the last picture

    def where(self, image: Image.Image, off: Point = (0, 0)) -> Place:
        off = both(off, self.seen.shift)
        x, y = (part + HEIGHT * more for part, more in zip(MIDDLE, off))
        return Place((x / SMALLER, y / SMALLER), HEIGHT / SMALLER, image.size)

    def read(self, image: Image.Image, near=None) -> Exchange | None:
        seen = self.seen
        if seen.shown != "exchange":
            return None
        return Exchange(
            self.where(image),
            seen.names,
            seen.amounts,
            seen.market,
            seen.own,
            seen.gold,
            seen.lit,
            len(seen.orders),
        )

    def unfolded(self, image: Image.Image, known: Choices) -> bool:
        return self.seen.shown == "list"

    def written(self, image: Image.Image, field: Place) -> str:
        return self.seen.word

    def arrived(self, image: Image.Image, listed: Choices, word: str) -> Place | None:
        return listed.field if self.seen.word == word.lower() else None

    def choices(self, image: Image.Image, known=None) -> Choices | None:
        seen = self.seen
        if seen.shown != "list":
            return None
        counts = seen.owned if seen.counts and seen.side == HAVE else {}
        off = both(OFF, seen.shift)
        return Choices(
            self.where(image, OFF),
            self.where(image, both(OFF, FIELD_OFF)),
            seen.side,
            [
                Entry(
                    name,
                    counts.get(name),
                    share((x + 0.05, y), off),
                    share((x - 0.02, y), off),
                )
                for name, (x, y) in seen.cells
            ],
            {
                tab: share(
                    (CATEGORY_LEFT + 0.04, CATEGORY_TOP + CATEGORY_PITCH * number), off
                )
                for number, tab in enumerate(seen.tabs)
            },
            seen.word,
            seen.full,
        )

    def counted(self, image: Image.Image, entries, place: Place) -> list[Entry]:
        return entries

    def offered(self, image: Image.Image, found: Exchange, price: float) -> list[Offer]:
        return [Offer(*offer) for offer in self.seen.offers[: exchange.OFFERS]]

    def ordered(
        self, image: Image.Image, found: Exchange, closely: bool = False
    ) -> list[Order]:
        return self.seen.orders

    def market_read(self, image: Image.Image, found: Exchange) -> Market | None:
        return self.seen.both

    def agreement(self, image: Image.Image) -> Point | None:
        return share(CONFIRM, self.seen.shift) if self.seen.asks else None

    def panels_read(self, jpeg: bytes, height: float, pointer: Point) -> Panels:
        """companion.panels, for the last picture."""
        return Panels(bag=self.seen.bag)

    def chest_open(self, image: Image.Image) -> bool:
        return self.seen.stash_open

    def outside(self, image: Image.Image) -> Outside:
        person = FAUSTUS[0], FAUSTUS[1] - 0.07 * HEIGHT / FRAME[3]
        return Outside(
            person if self.seen.labelled else None,
            share((0.0, 0.3)) if self.seen.shown == "talk" else None,
            STASH_NAME if self.seen.labelled and self.stash_named else None,
        )


def both(off: Point, more: Point) -> Point:
    return off[0] + more[0], off[1] + more[1]


def cell(index: int) -> Point:
    """The middle of a cell of the inventory as a share of the window. It is measured from the right edge."""
    column, row = divmod(index, ROWS_OF_BAG)
    x, y = FIRST_CELL[0] + CELL_PITCH * column, FIRST_CELL[1] + CELL_PITCH * row
    return 1 + x * HEIGHT / FRAME[2], (BAR + y * HEIGHT) / FRAME[3]


def share(spot: Point, off: Point = (0, 0)) -> Point:
    """A place that was measured from the middle of MARKET RATIO as a share of the window."""
    return (
        (MIDDLE[0] + (spot[0] + off[0]) * HEIGHT) / FRAME[2],
        (MIDDLE[1] + (spot[1] + off[1]) * HEIGHT) / FRAME[3],
    )


def written(price: float | None) -> str:
    """A ratio as the game writes it."""
    if not price:
        return "N/A"
    side = f"{max(price, 1 / price):,.2f}".removesuffix(".00")
    return f"{side}:1" if price >= 1 else f"1:{side}"


def jpeg(image: Image.Image) -> bytes:
    output = io.BytesIO()
    image.save(output, "JPEG", quality=90)
    return output.getvalue()


# A picture that nobody looks at. It is small, because it is taken very often.
BLANK = jpeg(Image.new("RGB", (int(FRAME[2] / SMALLER), int(FRAME[3] / SMALLER))))

GOLD, TAN, GREY, WHITE, RED = "#c8a45c", "#a38d6d", "#6f6f6f", "#f2f2f2", "#d2281e"
PANEL, FIELD, SLOT = "#120e0a", "#060505", "#2b2118"
INKS = {TYPED: WHITE, FILLED: GREY, SHORT: RED, "": GREY}
STATES = {"listed": "ORDER LISTED", "completed": "ORDER COMPLETED"}


@functools.cache
def font(text: str, width: float) -> ImageFont.FreeTypeFont:
    """The size in which a text has the width that it has in the game, in heights of it."""
    probe = ImageFont.load_default(100)
    return ImageFont.load_default(width * HEIGHT / probe.getlength(text) * 100)


TITLE, SMALL_TITLE = font("MARKET RATIO", 0.137), font("ORDER LISTED", 0.082)
NAME, FIGURE = font("Chaos Orb", 0.078), font("55", 0.021)
TINY, HEAD, TAB = font("55", 0.0145), font("I HAVE", 0.055), font("CURRENCY", 0.082)
LABEL = font("FAUSTUS", 0.054)


@functools.cache
def world() -> Image.Image:
    """An uneven floor in the dark."""
    dice = random.Random(1)
    small = Image.new("RGB", (48, 28))
    levels = [dice.randrange(12, 60) for _ in range(48 * 28)]
    small.putdata([(level, level * 3 // 4, level * 2 // 3) for level in levels])
    return small.resize((round(FRAME[2]), round(FRAME[3])), Image.Resampling.BICUBIC)


def draw(seen: SimpleNamespace) -> Image.Image:
    """The picture of the window for what is seen."""
    image = world().copy()
    pen = ImageDraw.Draw(image)

    off = both(OFF if seen.shown == "list" else (0, 0), seen.shift)

    def at(x: float, y: float) -> Point:
        return MIDDLE[0] + (x + off[0]) * HEIGHT, MIDDLE[1] + (y + off[1]) * HEIGHT

    def box(left: float, top: float, right: float, bottom: float, fill: str) -> None:
        pen.rectangle((*at(left, top), *at(right, bottom)), fill, "#4a3c28")

    def text(x: float, y: float, words: str, size, ink: str = TAN, anchor="mm") -> None:
        pen.text(at(x, y), words, ink, size, anchor)

    def name(x: float, y: float, words: str, pitch: float) -> None:
        """A name in one line, or in two if it is long."""
        first, second = words, ""
        while NAME.getlength(first) > 0.163 * HEIGHT:
            first, _, last = first.rpartition(" ")
            second = f"{last} {second}".strip()
        shift = pitch / 2 if second else 0
        text(x, y - shift, first, NAME, anchor="lm")
        text(x, y + shift, second, NAME, anchor="lm")

    pen.rectangle((0, 0, FRAME[2], BAR), "#d8d8d8")
    pen.text((FRAME[2] / 2, BAR / 2), "Path of Exile", "#202020", TINY, "mm")
    if seen.shown in ("world", "talk"):
        if seen.labelled:
            x, y = FAUSTUS[0] * FRAME[2], FAUSTUS[1] * FRAME[3] - 0.07 * HEIGHT
            pen.rectangle((x - 34, y - 11, x + 34, y + 11), "black")
            pen.text((x, y), "FAUSTUS", WHITE, LABEL, "mm")
        if seen.shown == "talk":
            box(-0.2, 0.18, 0.2, 0.4, PANEL)
            for line, words in enumerate(
                ("Discuss Kingsmarch", "Currency Exchange", "Goodbye")
            ):
                text(0, 0.255 + 0.045 * line, words, NAME)
    elif seen.shown == "exchange":
        box(-0.36, -0.075, 0.36, 0.76, PANEL)
        text(0, -0.038, "CURRENCY EXCHANGE", TITLE, GOLD)
        text(0, 0, "MARKET RATIO", TITLE)
        text(-0.231, 0.022, "I WANT", HEAD)
        text(0.232, 0.022, "I HAVE", HEAD)
        text(0, 0.02, seen.market, FIGURE, WHITE)
        for side, icon, words in ((WANT, -0.327, -0.292), (HAVE, 0.138, 0.17)):
            box(icon - 0.02, 0.041, icon + 0.2, 0.083, SLOT)
            pen.ellipse((*at(icon - 0.015, 0.047), *at(icon + 0.015, 0.077)), GOLD)
            name(words, 0.062, seen.names[side] or "Click to Select", 0.0178)
            left, top, right, bottom = exchange.AMOUNTS[side]
            box(left, top, right, bottom, FIELD)
            number, state = seen.amounts[side]
            if state:
                text(left + 0.007, 0.0625, str(number), FIGURE, INKS[state], "lm")
        text(0, 0.0625, seen.own, FIGURE)
        if seen.gold is not None:
            text(0, 0.108, f"{seen.gold:,}", FIGURE, GOLD)
        box(*exchange.BUTTON_BOX, "#7c1408" if seen.lit else "#1d1714")
        text(-0.002, 0.137, "PLACE ORDER", SMALL_TITLE, WHITE if seen.lit else GREY)
        text(0.322, 0.147, f"{len(seen.orders)}/10", TINY)
        for order, (x, y) in zip(seen.orders, PLACES):
            box(x - 0.155, y - 0.04, x + 0.155, y + 0.063, SLOT)
            for number, spot in ((order.want, -0.119), (order.have, 0.119)):
                corners = *at(x + spot - 0.018, y), *at(x + spot + 0.018, y + 0.036)
                pen.ellipse(corners, GOLD)
                text(x + spot * 0.4, y, f"{number}", FIGURE, WHITE)
            text(x, y + 0.05, STATES[order.state], SMALL_TITLE)
        if seen.offers:
            box(-0.08, 0.036, 0.075, 0.19, FIELD)
            text(-0.005, exchange.TABLE_HEADS[0], "Ratio     Stock", TINY)
            for row, (price, stock) in enumerate(seen.offers[: exchange.OFFERS]):
                y = exchange.TABLE_ROWS[0] + exchange.TABLE_PITCH * row
                text(-0.041, y, written(price), TINY, WHITE)
                text(0.034, y, f"{stock:,}", TINY, WHITE)
    else:
        box(*exchange.LIST_BOX, PANEL)
        text(0, -0.068, f"I {seen.side.upper()}", HEAD, GOLD)
        text(0.404, -0.066, "x", HEAD)
        for line, tab in enumerate(seen.tabs):
            y = CATEGORY_TOP + CATEGORY_PITCH * line
            text(CATEGORY_LEFT + 0.022, y, tab.upper(), TAB, anchor="lm")
        for item, (x, y) in seen.cells:
            pen.ellipse(
                (*at(x - 0.036, y - 0.015), *at(x - 0.006, y + 0.015)), "#6b5a35"
            )
            name(x, y, item, 0.0204)
            if seen.side == HAVE and seen.counts and seen.owned.get(item):
                text(x - 0.04, y - 0.012, f"{seen.owned[item]}", TINY, WHITE, "lm")
        off = both(off, FIELD_OFF)
        box(-0.05, 0.68, 0.2, 0.712, FIELD)
        words = seen.word or "Type keywords here..."
        text(
            exchange.SEARCH_LEFT, 0.696, words, NAME, WHITE if seen.word else GREY, "lm"
        )
        text(*CLEAR, "x", NAME)
    return image
