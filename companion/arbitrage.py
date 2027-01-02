"""Lets the companion trade at the Currency Exchange on its own: buy what is cheap, and sell it again for more.

The player says how much of their money it may use, and it goes on until the time is over or the key is tapped. The
account is kept in a file, so that it always knows which orders are its own and what they have cost.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from companion import broker, ocr, wishes
from companion.broker import Account, Broker, Halt
from companion.desk import CATEGORIES, Desk
from companion.market import DIVINE
from companion.trade import (
    PLAN_SECONDS,
    UNREADABLE,
    Away,
    Trader,
    Trouble,
)
from companion.wishes import CHAOS, COUNTED, KINDS, NUMBER, Essences, spoken

LEDGER = Path(__file__).resolve().parents[1] / "results/companion/arbitrage.json"

HOUR = 3600.0
# How long it goes on if the player does not say it, and at most.
USUAL_HOURS, MOST_HOURS = 3.0, 12.0
# After so many days the list of items is read again, because a new league has others.
LIST_DAYS = 7
# It stops if so many things in a row went wrong.
PROBLEMS = 3
# If selling everything at once brings less than this share of what it has cost, the player is asked first.
CHEAP = 0.9

# What it is called, with what the speech recognizer makes of it.
CALLED = (
    "[套淘讨](?:一[轮次把遍]|一?会儿?)?[利力立例粒离丽历]|倒买倒卖|倒卖|倒货|倒腾|搬砖|低买高卖|"
    "(?:赚|吃|做|搞)(?:个|一?点儿?|些)?差价|炒(?:货|通货|股)"
)
SELL_OUT, PACK_UP = "清仓|平仓|liquidate", "收摊|撤摊"
# The same about what was bought, if it is called by its name.
SOLD = "(?:货|东西|买的|剩下的|存货).{0,6}(?:卖|清|出)(?:掉|光|了|完)"
CLOSED = "(?:撤|取消|关).{0,6}单|单.{0,4}(?:撤|取消|关)"
FORGET = "重置|清零|清空|重来|忘掉|忘了|作废"
HOW_MUCH = (
    "[赚亏](?:了|到)|(?:多少|几)(?:单|个|钱)?了|"
    "情况|进度|战绩|收益|成绩|结果|账|怎么样|咋样|如何了"
)
STOPS = "(?<![别不])停|别(?!停)|不(?!停|断|限|管|考虑|算|计)|结束|取消|算了"
GOES_ON = "继续|接着|再(?=套|来|跑|倒)|恢复"
ONCE = "一轮|一次|一遍|一把|一圈"
# These ask something about it that only the model can answer, and this only sounds like it.
QUESTION = f"{wishes.ADVICE}|多少|会不会|是不是|有没有|能赚|风险|封号"
ALL_IT_BRINGS = "能?赚多少(?:就|是)?(?:赚|算|是)多少"
WHOLE, HALF = "全部|所有|全都|都|剩下", "一半|半数"
ENDLESS = "一直|不停|通宵|整晚|一晚上?|一整?[天夜]"
# What the player pays with: the pattern of its name, without which a number means nothing.
MONEYS = {CHAOS: "混沌STONE?|c(?:haos)?", DIVINE: "神圣STONE?|d(?:ivine|iv)?"}
MONEYS = {
    money: words.replace("STONE", wishes.STONE) for money, words in MONEYS.items()
}

# The same in English, as the words that the rules know. An earlier line can take a part of a later one with it.
ENGLISH = [
    (re.compile(rf"\b(?:{pattern})\b", re.IGNORECASE), chinese)
    for pattern, chinese in (
        (
            r"arbitra(?!ri|ry)\w*|(?:currency|orb)\s+flipping|flip(?:ping)?\s+(?:some\s+)?(?:currency|currencies|orbs)",
            "套利",
        ),
        (r"(?:an?|one|1)\s+hour\s+and\s+a\s+half", "1个半小时"),
        (r"(\d+)\s+and\s+a\s+half\s+hours?", r"\1个半小时"),
        (r"half\s+an\s+hour", "半小时"),
        (r"an\s+hour", "1小时"),
        (r"hours?", "小时"),
        (r"min(?:ute)?s?", "分钟"),
        (r"all\s+(?:night|day)|nonstop|forever", "一直"),
        (r"(?:only\s+)?(?:one|a\s+single|1)\s+(?:round|time)|once", "一轮"),
        (
            r"(?:sell|cash)\s+(?:it\s+|them\s+)?(?:everything|all|out|off)(?:\s+off)?|liquidate",
            "清仓",
        ),
        (r"(?:pack|wrap)(?:ing)?\s+(?:it\s+|things\s+)?up", "收摊"),
        (r"cancel|close|remove", "取消"),
        (r"orders?", "单"),
        (r"reset|start\s+over|forget", "重置"),
        (
            r"(?:do\s+not|don't|dont|never)\s+(?:touch|trade|buy|use|sell)|without|except(?:\s+for)?|excluding|leave\s+out",
            "别碰",
        ),
        (r"do\s+not|don't|dont|never", "别"),
        (
            r"how\s+much\s+(?:did|has|have|was|is|are)|how(?:'s|\s+is|\s+are|\s+did|\s+was)|status|report|profits?|earn(?:ed|ings)?|progress|results?",
            "赚了多少",
        ),
        (
            r"what(?:'s|\s+is|\s+are)?|why|how|should|is\s+it|worth|risk\w*|ban(?:ned|s)?|explain|safe",
            "是什么",
        ),
        (r"all(?:\s+of)?(?:\s+(?:the|my))?|everything", "全部"),
        (r"half(?:\s+of)?(?:\s+(?:the|my))?", "一半"),
        (r"continue|resume|go\s+on|keep\s+(?:going|on)|carry\s+on|again", "继续"),
        (r"stop|quit|end|halt|pause", "停"),
        (r"and", "和"),
    )
]

FIRST = "说“用五百混沌石套利”我就开始。"
HOW_MANY = "拿多少去套利？比如“用五百混沌石套利”，我最多只动这么多。"
GO_ON = "说“继续套利”我就接着做。"
NOTHING = "看了 {kinds} 种，没有差价够大的。"
IN_BAG = "换到的东西还在背包里，没能放回仓库。"
NO_MONEY = (
    "没看到能用的{money}。先打开仓库，点一下放通货的那一页，游戏读到以后再跟我说一次。"
)
LOSES = "现在全卖掉只能收回 {brings} 个混沌石，比本钱少 {less} 个。说“清仓”我就卖，说“算了”就留着。"


class Errand(NamedTuple):
    """What the player wants from the arbitrage."""

    # "start", "go on", "report", "stop", "sell out", "pack up", "forget", or "no" as the answer to a question.
    what: str
    # How much of each money can be used. None means all of it, and a share is that part of it.
    budget: dict[str, int | float | None] = {}
    # What to trade: kinds and items. Everything if there are none. And what not to trade.
    kinds: tuple[str, ...] = ()
    items: tuple[str, ...] = ()
    without: tuple[str | Essences, ...] = ()
    # How long, or a single round.
    hours: float = 0.0
    once: bool = False
    # Whether the player was asked about it and has agreed.
    sure: bool = False


def _english(text: str) -> str:
    """What was said in English, as the words that the rules know. What they do not know does not matter to them."""
    if not re.search("[A-Za-z]{2}", text):
        return text
    text = wishes.in_digits(text.replace("’", "'"))
    for pattern, chinese in ENGLISH:
        text = pattern.sub(chinese, text)
    # The rules want what belongs together without a space.
    return re.sub(
        r"(?<=[\d\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", wishes.in_chinese(text)
    )


def hear(text: str) -> Errand | None:
    """What the words want from the arbitrage. None if they are about something else."""
    # In English, only its name tells whether the other orders and items of the player are meant.
    named = re.search(f"{SELL_OUT}|{PACK_UP}", text, re.IGNORECASE)
    text = _english(text)
    called = re.search(CALLED, text)
    if not called and not named:
        return None
    rest = re.sub(CALLED, " ", text)
    if called and not re.search(r"\w", rest):
        # The name alone can come from noise, and nothing is bought because of that.
        return Errand("report")
    if re.search(wishes.INTO, rest):
        # What it has brought is to be exchanged for something else.
        return None
    if re.search(FORGET, rest):
        return Errand("forget")
    if re.search(f"(?:{STOPS}).{{0,3}}(?:{SELL_OUT}|{PACK_UP})", rest):
        return Errand("no")
    if re.search(f"{SELL_OUT}|{SOLD}", rest):
        return Errand("sell out")
    if re.search(f"{PACK_UP}|{CLOSED}", rest):
        return Errand("pack up")
    without, wanted = wishes.left_out(
        re.sub("(?<=[别不])(?:再|要|去)?[买倒做]", "碰", rest)
    )
    budget, wanted = _budget(wanted)
    if not budget and re.search(HOW_MUCH, wanted):
        return Errand("report")
    if re.search(QUESTION, re.sub(ALL_IT_BRINGS, " ", wanted)):
        return None
    if not budget and re.search(STOPS, wanted):
        return Errand("stop")
    hours, wanted = _hours(wanted)
    items, wanted = wishes.find(wanted)
    kinds = [kind for kind, (words, *_) in KINDS.items() if re.search(words, wanted)]
    return Errand(
        "go on" if re.search(GOES_ON, wanted) and not budget else "start",
        budget,
        tuple(kinds),
        tuple(item for item in items if item not in MONEYS),
        without,
        hours,
        bool(re.search(ONCE, text)),
    )


def amount(text: str) -> dict[str, int | float | None]:
    """How much can be used, if the player only answers with that."""
    text = _english(text)
    budget, _ = _budget(text)
    if not budget:
        if re.search(HALF, text):
            budget = {CHAOS: 0.5}
        elif re.search(WHOLE, text):
            budget = {CHAOS: None}
        elif found := re.search(NUMBER, text):
            budget = {CHAOS: wishes.count(found[1])}
    return budget


def _budget(text: str) -> tuple[dict[str, int | float | None], str]:
    """The money that a text names, and the rest of it."""
    budget: dict[str, int | float | None] = {}
    for money, words in MONEYS.items():
        name = f"(?:{words})(?![a-z])"
        for pattern, value in (
            (f"{NUMBER}{COUNTED}\\s*{name}", lambda found: wishes.count(found[1])),
            (f"(?:{HALF})的?\\s*{name}|{name}的?(?:{HALF})", lambda found: 0.5),
            (
                f"(?:{WHOLE})的?\\s*{name}|{name}(?:{WHOLE})|有多少{name}.{{0,2}}多少",
                lambda found: None,
            ),
        ):
            if found := re.search(pattern, text, re.IGNORECASE):
                budget[money] = value(found)
                text = f"{text[: found.start()]} {text[found.end() :]}"
                break
    return {money: some for money, some in budget.items() if some != 0}, text


def _hours(text: str) -> tuple[float, str]:
    """How long the player wants it to go on, and the rest of the text. 0 if that is not said."""
    if re.search(ENDLESS, text):
        return MOST_HOURS, re.sub(ENDLESS, " ", text)
    found = re.search(f"(?:{NUMBER}个?|(半)个?)(半)?(?:小时|钟头)", text)
    if found:
        hours = (wishes.count(found[1]) if found[1] else 0.5) + 0.5 * bool(found[3])
    elif found := re.search(f"{NUMBER}分钟?", text):
        hours = wishes.count(found[1]) / 60
    else:
        return 0.0, text
    return min(hours, MOST_HOURS), f"{text[: found.start()]} {text[found.end() :]}"


class Arbitrage:
    """Understands what the player says about it, lets the broker trade, and tells what has come of it."""

    def __init__(
        self,
        trader: Trader,
        show: Callable[[str], None],
        note: Callable[[str], None],
        ledger: Path = LEDGER,
    ) -> None:
        self.trader, self.show, self.note, self.ledger = trader, show, note, ledger
        self.account: Account | None = None
        # What the player was asked about, and until when a short answer is meant for that.
        self.asked: Errand | None = None
        self.attentive = 0.0
        # What was earned, how often something was sold, and the gold for it, before it began to trade this time.
        self.before: tuple[float, int, int] | None = None

    async def answer(
        self, words: str, process: int, begin: Callable[[str], None]
    ) -> str | None:
        """Does what the words ask for, and gives what to say then. None if they are about something else.

        `begin` is called with what to say before the first click.
        """
        order, self.asked = self.heard(words), None
        if order is None:
            return None
        if self.account is None:
            self.account = await asyncio.to_thread(Account.load, self.ledger)
        account = self.account
        if order.what == "no":
            return "好，那就不动。"
        if order.what == "forget":
            self.account = Account()
            self.save()
            return f"套利的账清掉了，以前挂的单我就不管了。{FIRST}"
        if order.what in ("report", "stop"):
            return self.report()
        if order.what in ("sell out", "pack up") and account.idle:
            return "套利没有挂着的单，也没有没卖掉的货。"
        if order.what in ("start", "go on") and not (order.budget or account.budget):
            return self.ask(order._replace(what="start"), HOW_MANY)
        if not await asyncio.to_thread(ocr.ready):
            self.note(ocr.MISSING)
            return UNREADABLE
        self.trader.attach(process)
        self.before = None
        begin(self.beginning(order))
        said = ""
        try:
            with self.awake():
                said = await self.do(order)
        except (Trouble, Halt) as trouble:
            said = str(trouble)
            self.note(f"套利停下来了：{said} 最后的画面：{self.trader.keep()}")
        finally:
            # Also if the player has tapped the key.
            self.save()
            self.attentive = time.monotonic() + PLAN_SECONDS
            self.show(self.summary())
        return f"{said}{self.report(self.before)}" if self.before else said

    def heard(self, words: str) -> Errand | None:
        """What the words ask for, which can be the answer to a question or only "go on"."""
        order, asked = hear(words), self.asked
        if time.monotonic() > self.attentive:
            return order
        if asked and asked.what == "sell out":
            agrees = wishes.answer(words) or order and order.what == asked.what
            if agrees:
                return asked._replace(sure=True)
        if order:
            return order
        if asked and wishes.answer(words) is False:
            return Errand("no")
        if asked and asked.what == "start" and (budget := amount(words)):
            return asked._replace(budget=budget)
        plain = re.sub(wishes.SPACE, "", _english(words))
        if re.fullmatch(f"(?:{GOES_ON}|来|跑|做|吧|啊|了)+", plain) and not asked:
            return Errand("go on") if self.account and self.account.budget else None
        return None

    def ask(self, order: Errand, question: str) -> str:
        self.asked, self.attentive = order, time.monotonic() + PLAN_SECONDS
        return question

    def awake(self) -> contextlib.AbstractContextManager:
        """Keeps the display on for as long as it takes."""
        return self.trader.desktop.awake()

    def save(self) -> None:
        self.account.save(self.ledger)

    # ---- What it does

    def beginning(self, order: Errand) -> str:
        """What is said before the first click."""
        if order.what in ("sell out", "pack up"):
            return "好，先别动鼠标，轻按一下键我就停。"
        parts = [
            {None: "全部", 0.5: "一半"}.get(some, f" {some} 个") + spoken(money)
            for money, some in (order.budget or self.account.budget).items()
        ]
        hours = _long(order.hours or USUAL_HOURS)
        long = "只跑一轮" if order.once else f"最多跑 {hours}"
        return f"好，用{'和'.join(parts)}套利，{long}。先别动鼠标，轻按一下键我就停。"

    async def do(self, order: Errand) -> str:
        """Does what is wanted, and gives what there is to say besides the result."""
        desk, account, remark = Desk(self.trader), self.account, ""
        traded = Broker(desk, account, self.show, self.note, self.save)
        await self.trader.open()
        # What an exchange has brought before is not all that comes in now.
        self.trader.got = ""
        # Nothing has been typed yet, so that the key for the inventory is not taken for text.
        await desk.unpack()
        if order.what in ("start", "go on"):
            remark = await self.allow(desk, order)
            await self.choose_items(desk, order)
        elif order.what == "sell out" and not order.sure:
            cost, brings = await traded.estimate()
            if brings < CHEAP * cost:
                less = round(cost - brings)
                return self.ask(order, LOSES.format(brings=round(brings), less=less))
        self.before = account.earned, len(account.sales), account.gold
        if order.what == "sell out":
            await traded.sell_out()
        elif order.what == "pack up":
            await traded.pack_up()
        else:
            until = desk.now() + HOUR * (order.hours or USUAL_HOURS)
            await self.trade(traded, until, order.once)
            if account.idle and len(account.sales) == self.before[1]:
                remark += NOTHING.format(kinds=len(traded.again))
        if desk.received and not await desk.stow("套利：把换到的东西放回仓库……"):
            remark += IN_BAG
        return remark

    async def trade(self, traded: Broker, until: float, once: bool) -> None:
        """Lets the broker work, and starts it again if something small has gone wrong."""
        problems, standing = 0, traded.standing
        while True:
            try:
                return await traded.run(until, once)
            except Away:
                raise
            except Trouble as trouble:
                self.note(f"出了点问题：{trouble} 画面：{self.trader.keep()}")
                if traded.standing != standing:
                    problems, standing = 0, traded.standing
                problems += 1
                if problems == PROBLEMS:
                    raise
                await self.trader.open()

    async def allow(self, desk: Desk, order: Errand) -> str:
        """Sets how much can be used. The player can have less than that."""
        if not order.budget:
            return ""
        account, budget, remark = self.account, {}, ""
        for money, some in order.budget.items():
            hint = some if isinstance(some, int) else None
            there = await desk.count(money, hint)
            if not account.idle:
                # What the account says is among them.
                there = max(0, there - account.cash.get(money, 0)) + account.budget.get(
                    money, 0
                )
            if some is None:
                some = there
            elif isinstance(some, float):
                some = int(some * there)
            elif some > there:
                remark += f"{spoken(money)}只有 {there} 个，就用这些。"
                some = there
            if some:
                budget[money] = some
        if not budget:
            names = "和".join(spoken(money) for money in order.budget)
            raise Trouble(NO_MONEY.format(money=names))
        account.allow(budget)
        self.save()
        return remark

    async def choose_items(self, desk: Desk, order: Errand) -> None:
        """Lists what is to be traded, if that was not done lately."""
        account, now = self.account, desk.now()
        named = [*order.kinds, *order.items, *map(str, order.without)]
        old = now - account.watched > LIST_DAYS * 24 * HOUR
        if account.watch and named == account.kinds and not (old and not named):
            return
        if account.kinds and not named and not order.budget:
            # The same as the last time.
            return
        watch = list(order.items)
        if order.kinds or not order.items:
            self.show("套利：看看有哪些能做……")
            categories = [KINDS[kind][2] for kind in order.kinds] or CATEGORIES
            watch += await desk.listing(list(dict.fromkeys(categories)), order.kinds)
        watch = [
            item
            for item in dict.fromkeys(watch)
            if item not in MONEYS and not wishes.stays(item, order.without)
        ]
        if not watch:
            raise Trouble("列表里没找到能套利的东西，我先停下来。")
        account.watch, account.kinds, account.watched = watch, named, now
        self.save()

    # ---- What has come of it

    def report(self, before: tuple[float, int, int] | None = None) -> str:
        """The result for the player, and with `before` also that of the last hours alone."""
        account = self.account
        if not account.budget and account.idle:
            return f"还没有套利过。{FIRST}"
        earned = account.earned
        text = ""
        if before:
            now, sales, gold = before
            sold, gold = len(account.sales) - sales, account.gold - gold
            if sold:
                text = f"这次{_result(earned - now)}，卖出 {sold} 批"
            elif gold:
                text = "这次还没卖出东西"
            if text:
                text += f"，用了 {_many(gold)}金币。" if gold else "。"
        if not before or abs(earned - before[0]) < abs(earned) - 0.5:
            text += f"一共{_result(earned)}{self.in_divines(earned)}。"
        if left := [
            *[f"还挂着 {len(account.deals)} 单"] * bool(account.deals),
            *[f"没卖掉的货本钱是 {account.goods:.0f} 个混沌石"]
            * (account.goods >= 0.5),
        ]:
            text += f"{'，'.join(left)}。{GO_ON}"
        best = max(
            account.known.items(), key=lambda known: known[1].earned, default=None
        )
        if not before and best and best[1].earned >= 1:
            text += f"最赚的是{spoken(best[0])}，赚了 {best[1].earned:.0f} 个。"
        return text

    def in_divines(self, chaos: float) -> str:
        rate = self.account.rate
        if not rate or abs(chaos) < rate.brings:
            return ""
        return f"，约 {abs(chaos) / rate.brings:.1f} 个神圣石"

    def summary(self) -> str:
        """The result as a caption."""
        account = self.account
        return f"套利停了：一共{_result(account.earned)}，挂着 {len(account.deals)} 单"


def _result(chaos: float) -> str:
    if abs(chaos) < 0.5:
        return "不赚不亏"
    return f"{'赚' if chaos > 0 else '亏'}了 {abs(chaos):.0f} 个混沌石"


def _many(number: int) -> str:
    return f"{number / 10000:.1f} 万" if number >= 10000 else f"{number} "


def _long(hours: float) -> str:
    if hours < 1:
        return f"{round(60 * hours)} 分钟"
    return f"{hours:g} 小时"
