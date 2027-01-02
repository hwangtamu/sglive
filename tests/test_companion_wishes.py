"""What the player wants from the Currency Exchange, in the words that a speech recognizer writes."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from companion import wishes
from companion.wishes import CHAOS, SPECIAL, Essences, Wish
from gateway.config import Settings
from tests.items import KINDS, REAL

DIVINE, ESSENCES = "Divine Orb", wishes.ESSENCES
UPPER, BEST = ("Shrieking", "Deafening", SPECIAL), ("Deafening",)
VALUED = "Deafening", SPECIAL


def understood(text: str, **options) -> dict | None:
    """Only what differs from a request for Chaos Orbs that says nothing else."""
    wish = wishes.hear(text, **options)
    plain = Wish("sell", text)
    if wish and wish.get == CHAOS:
        wish = wish._replace(get="")
    return wish and {
        name: value
        for name, value in wish._asdict().items()
        if value != getattr(plain, name)
    }


@pytest.mark.parametrize(
    "text, wish",
    [
        ("把高价值精华换成混沌石", {"kinds": (ESSENCES,), "valuable": True}),
        ("帮我去浮士德那里把高价值的精华都换成混沌石。", {"kinds": (ESSENCES,), "valuable": True}),
        ("能不能帮我把所有的精华卖成混沌石", {"kinds": (ESSENCES,)}),
        ("把精华卖了换神圣石", {"kinds": (ESSENCES,), "get": DIVINE}),
        ("把尖啸以上的精华换成神圣石", {"kinds": (ESSENCES,), "essences": ((UPPER, ()),), "get": DIVINE}),
        ("把六级以上的精华卖了", {"kinds": (ESSENCES,), "essences": ((UPPER, ()),)}),
        ("尖啸以上的都换成混沌石", {"kinds": (ESSENCES,), "essences": ((UPPER, ()),)}),
        ("把破空精华卖掉", {"kinds": (ESSENCES,), "essences": ((("Deafening",), ()),)}),
        ("把咆哮和尖啸精华处理掉", {"kinds": (ESSENCES,), "essences": ((("Screaming", "Shrieking"), ()),)}),
        ("把哀嚎以下的精华卖了", {"kinds": (ESSENCES,), "essences": ((tuple(wishes.TIERS)[:4], ()),)}),
        ("把圣甲虫卖了", {"kinds": ("圣甲虫",)}),
        ("换掉这些圣油", {"kinds": ("圣油",)}),
        # Items by their names, with what the recognizer makes of them.
        ("把 2 个神圣石换成混沌石", {"items": (DIVINE,), "amount": 2}),
        ("把两个神圣时换成混沌时", {"items": (DIVINE,), "amount": 2}),
        ("用两百个混沌石换神圣石", {"items": (CHAOS,), "get": DIVINE, "amount": 200}),
        ("把混沌石换成D，留一百个", {"items": (CHAOS,), "get": DIVINE, "keep": 100}),
        ("把Divine Orb换成Chaos Orb", {"items": (DIVINE,)}),
        ("把后悔石和重铸石换成混沌石", {"items": ("Orb of Scouring", "Orb of Regret")}),
        # How many stay, and what a single one has to bring.
        ("每种精华留五个，剩下的卖成混沌石", {"kinds": (ESSENCES,), "keep": 5}),
        ("单价两个混沌石以上的精华都卖了", {"kinds": (ESSENCES,), "least": 2}),
        ("把单价 3c 以上的圣甲虫换成混沌", {"kinds": ("圣甲虫",), "least": 3}),
        ("单价超过十二个混沌石的圣甲虫卖掉", {"kinds": ("圣甲虫",), "least": 12}),
        ("直接把精华换成混沌石", {"kinds": (ESSENCES,), "at_once": True}),
        ("把精华换成混沌石，不用问", {"kinds": (ESSENCES,), "at_once": True}),
        ("亏也把精华卖了", {"kinds": (ESSENCES,), "any_price": True}),
        # What no rule knows is kept for the model.
        ("把圣甲虫卖了，裂隙的留着", {"kinds": ("圣甲虫",), "rest": "裂隙留着"}),
        # The essences by what they are of, as their Chinese names say it.
        ("把憎恨和悲痛精华换成混沌石", {"kinds": (ESSENCES,), "essences": (((), ("Hatred", "Woe")),)}),
        ("把憎恨换成混沌石", {"kinds": (ESSENCES,), "essences": (((), ("Hatred",)),)}),
        ("把五个高价值的憎恨换成混沌石", {"kinds": (ESSENCES,), "essences": (((), ("Hatred",)),), "amount": 5, "valuable": True}),
        ("把憎恨之破空精华换成混沌石", {"kinds": (ESSENCES,), "essences": ((BEST, ("Hatred",)),)}),
        ("破空憎恨和尖啸悲痛换成混沌石", {"kinds": (ESSENCES,), "essences": ((BEST, ("Hatred",)), (("Shrieking",), ("Woe",)))}),
        ("把憎恨之破空、悲痛之尖啸换成混沌石", {"kinds": (ESSENCES,), "essences": ((BEST, ("Hatred",)), (("Shrieking",), ("Woe",)))}),
        ("破空的憎恨和悲痛精华都卖了", {"kinds": (ESSENCES,), "essences": ((BEST, ("Hatred", "Woe")),)}),
        ("尖啸和破空的憎恨都卖了", {"kinds": (ESSENCES,), "essences": ((UPPER[:2], ("Hatred",)),)}),
        ("憎恨和破空悲痛精华都卖了", {"kinds": (ESSENCES,), "essences": (((), ("Hatred",)), (BEST, ("Woe",)))}),
        ("把破空精华和憎恨精华换成混沌石", {"kinds": (ESSENCES,), "essences": ((BEST, ()), ((), ("Hatred",)))}),
        ("把破空和极恐精华换成混沌石", {"kinds": (ESSENCES,), "essences": (((), ("Horror",)), (BEST, ()))}),
        ("把没有等级的精华换成混沌石", {"kinds": (ESSENCES,), "essences": (((SPECIAL,), ()),)}),
        ("把特殊的极恐精华换成混沌石", {"kinds": (ESSENCES,), "essences": (((), ("Horror",)),)}),
        ("把啼泣精华卖了", {"kinds": (ESSENCES,), "essences": ((("Weeping",), ()),)}),
        # These are other items, which only the model knows.
        ("把凡人的愤怒换成混沌石", {"rest": "凡人愤怒"}),
        ("把贪婪圣甲虫换成混沌石", {"kinds": ("圣甲虫",), "rest": "贪婪"}),
        ("把精华圣甲虫换成混沌石", {"kinds": ("圣甲虫",), "rest": "精"}),
        # A piece of an orb is no orb, and there is one whose name ends like that of another.
        ("把崇高石碎片换成混沌石", {"items": ("Exalted Shard",)}),
        ("把混沌碎片和混沌石换成神圣石", {"items": ("Chaos Shard", CHAOS), "get": DIVINE}),
        ("把高阶点金石换成混沌石", {"items": ("Orb of Binding",)}),
        ("把点金石换成高阶点金石", {"items": ("Orb of Alchemy",), "get": "Orb of Binding"}),
        ("把裂隙碎片换成混沌石", {"rest": "裂隙碎片"}),
        ("把精华换成无瑕之石吧", {"kinds": (ESSENCES,), "called": "无瑕之石"}),
        ("把精华换成钱", {"kinds": (ESSENCES,)}),
        # Several kinds, and what is not to be given.
        ("把精华、圣甲虫和化石都换成神圣石", {"kinds": (ESSENCES, "圣甲虫", "化石"), "get": DIVINE}),
        ("把精华和圣甲虫分别换成混沌石", {"kinds": (ESSENCES, "圣甲虫")}),
        ("把圣甲虫和尖啸精华换成混沌石", {"kinds": (ESSENCES, "圣甲虫"), "essences": ((("Shrieking",), ()),)}),
        ("把神圣石和憎恨精华换成混沌石", {"items": (DIVINE,), "kinds": (ESSENCES,), "essences": (((), ("Hatred",)),)}),
        ("不换精华了，把圣甲虫换成混沌石", {"kinds": ("圣甲虫",), "without": (ESSENCES,)}),
        ("精华换成神圣石圣甲虫别动", {"kinds": (ESSENCES,), "without": ("圣甲虫",), "get": DIVINE}),
        ("精华全换成混沌石，咆哮精华别卖", {"kinds": (ESSENCES,), "without": ((("Screaming",), ()),)}),
        ("把精华换成混沌石，哀嚎以下的留着", {"kinds": (ESSENCES,), "without": ((tuple(wishes.TIERS)[:4], ()),)}),
        ("除了咆哮精华都换成混沌石", {"kinds": (ESSENCES,), "without": ((("Screaming",), ()),)}),
        ("除了神圣石和圣甲虫都换成混沌石", {"without": (DIVINE, "圣甲虫")}),
        ("除了憎恨的精华都换成混沌石", {"kinds": (ESSENCES,), "without": (((), ("Hatred",)),)}),
        ("憎恨以外的精华都卖了", {"kinds": (ESSENCES,), "without": (((), ("Hatred",)),)}),
        ("除憎恨外的精华都卖了", {"kinds": (ESSENCES,), "without": (((), ("Hatred",)),)}),
        ("精华全换成混沌石破空憎恨留着", {"kinds": (ESSENCES,), "without": ((BEST, ("Hatred",)),)}),
        ("把精华换成混沌石但是去掉憎恨的", {"kinds": (ESSENCES,), "without": (((), ("Hatred",)),)}),
        ("都换成混沌石，破空的别卖", {"kinds": (ESSENCES,), "without": ((BEST, ()),)}),
        # These are not all of the scarabs.
        ("把精华换成混沌石，裂隙圣甲虫别卖", {"kinds": (ESSENCES,), "rest": "裂隙"}),
        ("把精华换成混沌石，精华圣甲虫别卖", {"kinds": (ESSENCES,), "rest": "精"}),
        ("只卖破空精华，其他精华别动", {"kinds": (ESSENCES,), "essences": ((("Deafening",), ()),)}),
        ("神圣石留下五个，其他的换成混沌石", {"items": (DIVINE,), "keep": 5}),
        # How many are wanted.
        ("用混沌石换十个神圣石", {"items": (CHAOS,), "get": DIVINE, "enough": 10}),
        ("把 2 个神圣石换成 300 个混沌石", {"items": (DIVINE,), "amount": 2, "enough": 300}),
        ("把圣甲虫换成十个无瑕之石", {"kinds": ("圣甲虫",), "called": "无瑕之石", "enough": 10}),
        ("把一半混沌石换成神圣石", {"items": (CHAOS,), "get": DIVINE, "half": True}),
        ("把精华换成混沌石，每种留一半", {"kinds": (ESSENCES,), "half": True}),
        ("把精华换成一些混沌石", {"kinds": (ESSENCES,)}),
        ("精华有多少卖多少，换成混沌石", {"kinds": (ESSENCES,)}),
        ("把几个神圣石换成混沌石", {"items": (DIVINE,), "rest": "几个"}),
        # This is no amount.
        ("在浮士德那里把第二个卖掉", {"rest": "第二个"}),
        ("把不值钱的精华换成混沌石", {"kinds": (ESSENCES,), "rest": "不值钱"}),
        ("帮我批量兑换通货", {}),
        # What is taken to Faustus is not fetched from there.
        (
            "帮我把仓库里的高价值精华全部拿去浮士德那里换成混沌石",
            {"kinds": (ESSENCES,), "valuable": True},
        ),
        ("拿出精华去浮士德那里换点混沌石", {"kinds": (ESSENCES,)}),
        ("从仓库里取出精华，去浮士德那里换成混沌石", {"kinds": (ESSENCES,)}),
        ("去浮士德那里拿精华换混沌石", {"kinds": (ESSENCES,)}),
        # Only what is wanted.
        ("不要换成混沌石，换成神圣石", {"get": DIVINE}),
        ("还是换神圣石吧", {"get": DIVINE}),
        ("都换成混沌石", {}),
        ("把值钱的通货换成混沌石", {"valuable": True}),
        ("帮我在浮士德批量兑换通货", {}),
        # Other things that can be done there.
        ("打开浮士德的交易所", {"what": "open"}),
        ("去浮士德那里", {"what": "open"}),
        ("收一下浮士德那里换好的", {"what": "collect"}),
        ("收取混沌石", {"what": "collect"}),
        ("去收货", {"what": "collect"}),
        ("交易行里有成交的，去领一下", {"what": "collect"}),
        ("帮我把换好的混沌石拿出来", {"what": "collect"}),
        ("去浮士德那里把换到的神圣石拿回来", {"what": "collect"}),
        ("把浮士德那里的混沌石取出来", {"what": "collect"}),
        ("收一下卖精华的钱", {"what": "collect"}),
        ("浮士德那边精华行情怎么样？", {"what": "ask", "kinds": (ESSENCES,)}),
        ("浮士德那里神圣石能换多少混沌石", {"what": "ask", "items": (DIVINE,)}),
        ("浮士德那里后悔石多少钱", {"what": "ask", "items": ("Orb of Regret",)}),
        ("在浮士德那里精华能换多少混沌石", {"what": "ask", "kinds": (ESSENCES,)}),
    ],
)  # fmt: skip
def test_requests(text: str, wish: dict) -> None:
    assert understood(text) == wish


@pytest.mark.parametrize(
    "text",
    [
        "帮我换一张 T16 地图",
        "换一件装备",
        "把背包里的垃圾卖了",
        "刷了几张图了",
        "这张图能不能打",
        "浮士德怎么解锁",
        "要不要把神圣石换成混沌石",
        "这个精华值多少混沌石",
        "混沌石有多少",
        "我还剩几个神圣石",
        "把混沌抗性换成别的",
        "我后悔换了这个",
        "把瓦尔宝石换了",
        "有机会换一个",
        # These are skills, and ordinary words.
        "把愤怒换成憎恨",
        "太折磨了，换一个打法",
        "记住这个是浮士德",
        "下单",
        "卖了吗",
        "算了，不换了",
        "精华别卖",
        "裂隙圣甲虫别卖",
        "先别换成混沌石",
        "混沌石收取了吗",
        "怎么收货",
        "领取任务奖励",
        "收取仓库里的混沌石",
    ],
)
@pytest.mark.parametrize("open_already", [False, True])
def test_what_is_not_meant_for_the_exchange(text: str, open_already: bool) -> None:
    here = {
        "把背包里的垃圾卖了",
        "我后悔换了这个",
        "有机会换一个",
        "把混沌抗性换成别的",
        "把瓦尔宝石换了",
        "把愤怒换成憎恨",
        "太折磨了，换一个打法",
    }
    if open_already and text in here:
        # Who says this with the exchange open means it, and the model finds out what.
        assert wishes.hear(text, open_already)
    else:
        assert wishes.hear(text, open_already) is None


@pytest.mark.parametrize(
    "text, wish",
    [
        ("神圣石现在能换多少混沌石？", {"what": "ask", "items": (DIVINE,)}),
        ("后悔石什么价", {"what": "ask", "items": ("Orb of Regret",)}),
        ("只卖憎恨的", {"kinds": (ESSENCES,), "essences": (((), ("Hatred",)),)}),
        ("只卖裂隙的", None),
        ("都换完了吗", None),
    ],
)
def test_with_the_exchange_open_less_has_to_be_said(
    text: str, wish: dict | None
) -> None:
    assert understood(text) is None
    assert understood(text, open_already=True) == wish


@pytest.mark.parametrize(
    "text, meant",
    [
        *((yes, True) for yes in ("下单", "好的，下单。", "可以", "嗯", "行，那就下单吧", "换吧，都换了", "OK")),
        *((yes, True) for yes in ("都卖掉吧", "继续换", "没问题", "好了", "就换吧")),
        *((no, False) for no in ("算了", "先不换了", "不要", "取消", "别卖了", "算了，不换了", "都别卖", "停")),
        *((other, None) for other in ("把憎恨留着", "刷了几张图", "不对", "卖了吗", "等一下", "", "先")),
    ],
)  # fmt: skip
def test_yes_and_no(text: str, meant: bool | None) -> None:
    assert wishes.answer(text) is meant


# The stash shows another page then, and that is asked for with the words of an exchange.
@pytest.mark.parametrize(
    "text",
    [
        "把仓库换到通货那一页",
        "把仓库换到通货",
        "把仓库换到 Dump 那一页",
        "仓库换到精华页",
        "换到神圣石那页",
        "换到混沌石那一页",
        "换一页",
        "换到第二页",
        "换成通货页",
        "切换到通货标签",
        "切换仓库页到化石",
        "打开仓库然后换到精华页看看",
        "换到卖东西的那页看看",
        "帮我换到放精华的那一页",
        "switch to the currency tab",
        "switch the stash to the currency tab",
        "change the stash tab to currency",
        "swap to the essence tab",
        "go to the currency tab",
        "exchange tab",
    ],
)
def test_another_tab_of_the_stash_is_no_exchange(text: str) -> None:
    assert wishes.turns(text)
    for open_already in (False, True):
        assert wishes.hear(text, open_already=open_already) is None
    assert wishes.change(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "换个角色",
        "换一下武器",
        "换个地方",
        "换到大厅",
        "找商人卖东西",
        "把垃圾卖给商人",
        "去找基拉克，我要卖东西",
    ],
)
def test_other_things_are_changed_and_sold_too(text: str) -> None:
    assert wishes.hear(text, open_already=True) is None


@pytest.mark.parametrize(
    "text, wish",
    [
        ("把这一页的精华都换成混沌石", {"kinds": (ESSENCES,)}),
        ("把通货页里的精华换成混沌石", {"kinds": (ESSENCES,)}),
        ("把仓库里的精华换到神圣石", {"kinds": (ESSENCES,), "get": DIVINE}),
        ("把混沌石换到神圣石", {"items": (CHAOS,), "get": DIVINE}),
        ("从仓库里拿出精华去换混沌石", {"kinds": (ESSENCES,)}),
        ("把Dump页里的精华换成混沌石", {"kinds": (ESSENCES,)}),
        ("把仓库第二页的化石换成神圣石", {"kinds": ("化石",), "get": DIVINE}),
        ("把那页的圣甲虫卖了", {"kinds": ("圣甲虫",)}),
        ("把一页精华换成混沌石", {"kinds": (ESSENCES,)}),
        ("把精华页里的神圣石换成混沌石", {"items": (DIVINE,)}),
        # Only the name of the page says what is meant.
        ("把精华页的东西都卖了换混沌石", {"kinds": (ESSENCES,)}),
        # These are amounts.
        ("从第三页拿两个神圣石换成混沌石", {"items": (DIVINE,), "amount": 2}),
        ("把这一页的精华换成混沌石，每种留两个", {"kinds": (ESSENCES,), "keep": 2}),
        ("把混沌石换到二十个神圣石", {"items": (CHAOS,), "get": DIVINE, "enough": 20}),
        ("exchange the essences in my currency tab for chaos orbs", {"kinds": (ESSENCES,)}),
    ],
)  # fmt: skip
def test_an_exchange_can_name_a_page_of_the_stash(text: str, wish: dict) -> None:
    assert not wishes.turns(text) and understood(text) == wish
    assert wishes.on_page(text) == bool(re.search("页|tab", text))


@pytest.mark.parametrize(
    "text, essences",
    [
        # As it was typed.
        ("只把defeaning精华换成混沌石", ((BEST, ()),)),
        ("把Deafening精华换成混沌石", ((BEST, ()),)),
        ("把 deafening essence 换成混沌石", ((BEST, ()),)),
        ("把尖啸精华换成chaos", ((("Shrieking",), ()),)),
        ("把shreiking精华换成混沌石", ((("Shrieking",), ()),)),
        ("把Essence of Hatred换成混沌石", (((), ("Hatred",)),)),
        ("把Deafening Essence of Hatred换成混沌石", ((BEST, ("Hatred",)),)),
        ("把Deafening Essence of Hatred and Woe换成混沌石", ((BEST, ("Hatred", "Woe")),)),
        ("把essence换成混沌石", ()),
    ],
)  # fmt: skip
def test_english_names_of_essences_in_a_chinese_sentence(
    text: str, essences: tuple
) -> None:
    wish = {"kinds": (ESSENCES,)} | ({"essences": essences} if essences else {})
    assert understood(text) == wish


@pytest.mark.parametrize(
    "text, get",
    [
        ("把精华换成chaos", ""),
        ("把精华换成div", DIVINE),
        ("把精华换成ex", "Exalted Orb"),
        ("把精华换成Exalted吧", "Exalted Orb"),
    ],
)
def test_short_names_of_what_is_wanted(text: str, get: str) -> None:
    wanted = {"get": get} if get else {}
    assert understood(text) == {"kinds": (ESSENCES,)} | wanted


def test_the_kind_of_an_item() -> None:
    assert wishes.kind("Deafening Essence of Woe") == ESSENCES
    assert wishes.kind("Essence Scarab of Ascent") == "圣甲虫"
    assert wishes.kind("Gilded Fossil") == "化石"
    assert wishes.kind(CHAOS) == wishes.kind("Maven's Chisel of Scarabs") == ""


def test_other_words_about_a_plan() -> None:
    assert all(map(wishes.again, ("再试一次", "重新问价", "从头再来", "再来一遍吧")))
    assert not any(map(wishes.again, ("再说吧", "重新开一张图", "再把圣油换了")))
    assert all(
        map(
            wishes.amends,
            ("憎恨的别卖", "除了憎恨的", "除憎恨外都卖", "只卖破空的", "圣油留着"),
        )
    )
    assert not any(map(wishes.amends, ("下单", "把圣油换了", "分别换成混沌石")))
    assert wishes.whole("把精华换成混沌石，憎恨的别卖")
    assert not any(map(wishes.whole, ("憎恨的留着，其他的换成混沌石", "只卖破空的")))
    assert wishes.adds("圣甲虫也换了") and not wishes.adds("把圣甲虫换了")
    assert wishes.orders("换吧") and not wishes.orders("好")


def test_words_about_the_amounts_of_a_plan() -> None:
    for words, change in (
        ("每种留五个", {"keep": 5}),
        ("留一半", {"half": True}),
        ("只卖一半", {"half": True}),
        ("每种卖十个", {"amount": 10}),
        ("便宜的也卖了", {"any_price": True}),
        ("单价两个混沌石以上的才卖", {"least": 2}),
        ("一半能换多少", {"what": "ask", "half": True}),
    ):
        assert wishes.limits(words), words
        found = wishes.change(words)
        assert found == Wish("sell", found.text)._replace(**change), words
    for words in (
        "我血只剩一半了",
        "我血只剩一半了怎么办",
        "等我两分钟",
        "刷了几张图",
        "圣甲虫也换了",
        "憎恨的别卖",
        "再来一个",
        "下单",
        "这个怪怎么打",
    ):
        assert not wishes.limits(words), words


@pytest.mark.parametrize(
    "text, number",
    [("19", 19), ("十", 10), ("十五", 15), ("二十", 20), ("一百二十三", 123), ("两百零五", 205), ("一万两千", 12000)],
)  # fmt: skip
def test_numbers(text: str, number: int) -> None:
    assert wishes.count(text) == number


def test_kinds_and_tiers_of_items() -> None:
    assert wishes.tier("Deafening Essence of Hatred") == wishes.BEST_TIER
    assert wishes.tier("Essence of Horror") == SPECIAL
    for name in KINDS[ESSENCES]:
        # Every one has its own name in Chinese, which is understood again.
        tier, mood = name.split(" ")[0], name.split(" ")[-1]
        wish = wishes.hear(f"把{wishes.spoken(name)}换成混沌石")
        assert wish.essences == (((tier,) if tier in wishes.TIERS else (), (mood,)),)
        assert wish.sure and wish.means(name)
    assert wishes.belongs("Golden Oil", "圣油") and not wishes.belongs("Coil", "圣油")
    for name in REAL:
        kinds = [kind for kind in wishes.KINDS if wishes.belongs(name, kind)]
        assert kinds == [kind for kind, names in KINDS.items() if name in names], name


@pytest.mark.parametrize("tier", wishes.TIERS)
def test_a_misread_letter_makes_no_essence_dearer(tier: str) -> None:
    for place in range(len(tier)):
        name = f"{tier[:place]}1{tier[place + 1 :]} Essence of Woe"
        assert wishes.tier(name) == tier
        assert wishes.tier(name.replace(tier[:3], "", 1)) != SPECIAL
    assert wishes.tier("Essenco of Horror") == SPECIAL and wishes.tier("") == ""
    assert wishes.belongs(f"{tier} Essenco of Woe", ESSENCES)
    assert not wishes.belongs(f"{tier} Presents of Woe", ESSENCES)


def test_the_mood_of_an_essence() -> None:
    assert wishes.mood("Deafening Essence of Hatrod") == "Hatred"
    assert wishes.mood("Essence of Horror") == "Horror"
    assert wishes.mood("Deafening Essence of Joy") == wishes.mood("") == ""


@pytest.mark.parametrize(
    "text, essences",
    [
        ("把高价值精华换掉", (Essences(VALUED),)),
        ("把高价值的憎恨和悲痛精华换掉", (Essences(VALUED, ("Hatred", "Woe")),)),
        # A tier that was said is not another one.
        ("把高价值的尖啸精华换掉", (Essences(("Shrieking",)),)),
        ("把精华换掉", ()),
        ("把高价值圣甲虫换掉", ()),
    ],
)
def test_what_a_valuable_essence_is(text: str, essences: tuple) -> None:
    assert wishes.valued(wishes.hear(text)).essences == essences


def test_what_a_request_means() -> None:
    wish = wishes.hear("把神圣石、圣甲虫和憎恨精华换成混沌石")
    assert all(
        map(wish.means, (DIVINE, "Ambush Scarab", "Deafening Essence of Hatred"))
    )
    assert not any(map(wish.means, (CHAOS, "Golden Oil", "Deafening Essence of Woe")))


def test_words_that_find_some_essences() -> None:
    hatred, upper = Essences(("Deafening",), ("Hatred",)), Essences(UPPER[:2])
    assert wishes.distinctive([hatred, upper]) == ["Hatred", *UPPER[:2]]
    assert wishes.distinctive([Essences((), ("Horror",))]) == ["Horror"]
    # Those without a tier have no word of their own.
    assert wishes.distinctive([hatred, Essences(VALUED)]) == []
    assert wishes.distinctive([]) == []


def test_names_that_are_read_aloud() -> None:
    assert wishes.spoken(CHAOS) == "混沌石"
    assert wishes.spoken("Mirror Shard") == "卡兰德的魔镜碎片"
    assert wishes.spoken("Deafening Essence of Hatred") == "憎恨之破空精华"
    assert wishes.spoken("Essence of Horror") == "极恐精华"
    for name in ("Ambush Scarab", "Loud Essence of Woe", "Deafening Essence of Joy"):
        assert wishes.spoken(name) == name


def test_what_stays() -> None:
    screaming, hatred = Essences(("Screaming",)), Essences(UPPER, ("Hatred",))
    stay = (screaming, hatred, "圣甲虫", DIVINE)
    for name in (
        "Screaming Essence of Woe",
        "Deafening Essence of Hatred",
        "Ambush Scarab",
        DIVINE,
        # In doubt it is not given.
        "Scraning Essence of Woe",
        "Deafening Essence of Hdfred",
    ):
        assert wishes.stays(name, stay), name
    for name in (
        "Shrieking Essence of Woe",
        "Wailing Essence of Hatred",
        "Golden Oil",
        CHAOS,
    ):
        assert not wishes.stays(name, stay), name
    # But what cannot be read is not given for something else either.
    assert not hatred.has("Deafening Essence of Hdfred")
    assert not screaming.has("Scraning Essence of Woe")


def test_the_guide_has_only_words_that_are_understood() -> None:
    guide = Path(__file__).parents[1] / "docs/COMPANION.md"
    guide = guide.read_text(encoding="utf-8")
    said = []
    for title in ("卖精华", "批量换别的通货"):
        _, _, text = guide.partition(f"- **{title}：**")
        some = re.findall("“(.+?)”", text.partition("\n- **")[0])
        assert len(some) > 5, title
        said += some
    for words in said:
        wish = wishes.change(words)
        known = wishes.answer(words) is not None or wishes.again(words)
        assert known or wish and not (wish.rest or wish.called), words


def test_no_order_comes_from_noise() -> None:
    # The recognizer can read one of these names back when nothing was said.
    for name in Settings().companion_vocabulary.split(","):
        assert wishes.answer(name) is None and not wishes.again(name)
        assert wishes.hear(name, open_already=True) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Help me trade essences for chaos orbs.", {"kinds": (ESSENCES,)}),
        (
            "Trade all the deafening tier essences to chaos orbs.",
            {
                "kinds": (ESSENCES,),
                "essences": ((("Deafening",), ()),),
                "at_once": True,
            },
        ),
        ("Trade all the high-tier essences.", {"kinds": (ESSENCES,), "valuable": True, "at_once": True}),
        (
            "Exchange my high-tier essences for chaos orbs through Faustus.",
            {"kinds": (ESSENCES,), "valuable": True},
        ),
        ("convert all essences into chaos orbs", {"kinds": (ESSENCES,), "at_once": True}),
        (
            "help me sell my shrieking essences for divine orbs",
            {
                "kinds": (ESSENCES,),
                "essences": ((("Shrieking",), ()),),
                "get": DIVINE,
            },
        ),
        (
            "exchange scarabs and fossils for divine orbs via Faustus",
            {"kinds": ("圣甲虫", "化石"), "get": DIVINE},
        ),
        ("sell all my essences for chaos orbs please", {"kinds": (ESSENCES,), "at_once": True}),
        (
            "Trade the deafening essence of hatred to chaos orbs.",
            {"kinds": (ESSENCES,), "essences": ((("Deafening",), ("Hatred",)),)},
        ),
        (
            "sell my shrieking essence of anger and deafening essences of fear and woe for chaos orbs",
            {
                "kinds": (ESSENCES,),
                "essences": (
                    (("Shrieking",), ("Anger",)),
                    (("Deafening",), ("Fear", "Woe")),
                ),
            },
        ),
        (
            "exchange all my essences except hatred for chaos orbs",
            {
                "kinds": (ESSENCES,),
                "without": (((), ("Hatred",)),),
                "at_once": True,
            },
        ),
        (
            "sell half of my scarabs for chaos orbs",
            {"kinds": ("圣甲虫",), "half": True},
        ),
        (
            "trade my fossils for chaos orbs but keep ten",
            {"kinds": ("化石",), "keep": 10},
        ),
        (
            "Trade two thousand five hundred chaos orbs for divine orbs.",
            {"items": (CHAOS,), "amount": 2500, "get": DIVINE},
        ),
        (
            "swap 1,000 chaos for divine",
            {"items": (CHAOS,), "amount": 1000, "get": DIVINE},
        ),
        ("trade everything for divine orbs", {"get": DIVINE}),
    ],
)
def test_english_trade_requests(text: str, expected: dict) -> None:
    assert understood(text) == expected


@pytest.mark.parametrize(
    "text, what, items",
    [
        ("How much is a divine orb worth at Faustus?", "ask", (DIVINE,)),
        ("How many chaos orbs is a divine orb at Faustus?", "ask", (DIVINE,)),
        ("What's the price of divine orbs at the currency exchange", "ask", (DIVINE,)),
        ("Please collect my orders at Faustus.", "collect", ()),
        ("Pick up what I sold.", "collect", ()),
        ("Go to Faustus.", "open", ()),
        ("Can you open the currency exchange?", "open", ()),
    ],
)
def test_other_english_requests(text: str, what: str, items: tuple) -> None:
    wish = wishes.hear(text)
    assert (wish.what, tuple(wish.items), wish.rest) == (what, items, "")


@pytest.mark.parametrize(
    "text",
    [
        "How do I get to Faustus?",
        "How much life does the boss have?",
        "What is the price of a Mageblood?",
        "Grab my essences and trade them for chaos orbs.",
        "Don't touch the lava.",
        "Swap my rage for anger.",
        "Is hatred better than wrath?",
    ],
)
def test_english_words_about_something_else(text: str) -> None:
    assert wishes.hear(text) is None and not wishes.amends(text)


@pytest.mark.parametrize(
    "text, enough, amount",
    [
        ("用混沌石买十个神圣石", 10, None),
        ("花五百混沌石去买神圣石", 0, 500),
        ("Buy ten divine orbs with chaos orbs.", 10, None),
        ("Can you use my chaos orbs to buy 3 divine orbs", 3, None),
        ("Get me a divine orb for chaos orbs at Faustus", 0, None),
    ],
)
def test_buying_is_an_exchange_too(text: str, enough: int, amount: int | None) -> None:
    wish = wishes.hear(text)
    assert (wish.what, wish.items, wish.get) == ("sell", (CHAOS,), DIVINE)
    assert (wish.enough, wish.amount, wish.rest) == (enough, amount, "")


@pytest.mark.parametrize(
    "text",
    [
        "用神圣石买这把弓行不行",
        "花两个神圣石买这个，划算吗",
        "Buy a bow with divine orbs.",
        "Get out of here with fear.",
    ],
)
def test_other_things_are_not_bought_at_the_exchange(text: str) -> None:
    assert wishes.hear(text) is None


def test_english_answers_and_order_words() -> None:
    assert wishes.answer("yes") is True and wishes.answer("no") is False
    assert wishes.answer("order") is True and wishes.places("order")
    assert wishes.orders("place the order") and not wishes.places("do not order")
    for words in (
        "Yes, please.",
        "OK, go ahead.",
        "Sure, place the order.",
        "Continue",
        "Yes, sell them all.",
        "Trade them.",
        "All right, do it.",
        "Place the orders",
    ):
        assert wishes.answer(words) is True, words
    for words in (
        "No, thanks.",
        "Never mind.",
        "Don't order.",
        "Do not do it",
        "Stop",
        "No, don't sell them.",
        "Not now",
        "Cancel the order.",
        "Forget it.",
    ):
        assert wishes.answer(words) is False, words
    for words in (
        "I don't know",
        "Now what?",
        "Go left",
        "Not sure",
        "Go right",
        "Sell the scarabs",
        "Not the hatred ones",
        "Do it later",
    ):
        assert wishes.answer(words) is None, words
    # A sentence begins with a capital letter.
    assert wishes.orders("Order.") and wishes.orders("Sell them.")


def test_english_changes_of_a_plan() -> None:
    for words, change in {
        "Don't sell the scarabs.": {"without": ("圣甲虫",)},
        "OK, but leave out the fossils": {"without": ("化石",)},
        "only the deafening essences": {
            "kinds": (ESSENCES,),
            "essences": ((("Deafening",), ()),),
        },
    }.items():
        assert wishes.amends(words), words
        wish = wishes.change(words)
        assert {name: getattr(wish, name) for name in change} == change
        assert wish.what == "sell" and not wish.rest
    # In front of a plan these names are essences. Otherwise they are ordinary words.
    for words in ("Leave out the hatred ones.", "Without hatred", "Not the hatred ones"):
        assert wishes.amends(words) and wishes.hear(words) is None, words
        assert wishes.change(words).without == (((), ("Hatred",)),)
    assert wishes.change("Only the deafening ones").essences == ((("Deafening",), ()),)
    assert wishes.adds("Sell the scarabs too.")
    assert wishes.change("Sell the scarabs too.").kinds == ("圣甲虫",)
    assert wishes.limits("Keep at least five of each.")
    assert wishes.change("Keep at least five of each.").keep == 5
    assert wishes.adds("also sell the scarabs") and wishes.adds("add the scarabs")
    for words in ("Only one enemy is left.", "Keep the boss away from me."):
        assert not wishes.amends(words) and not wishes.limits(words), words


def test_english_numbers() -> None:
    for words, digits in {
        "five hundred": "500",
        "a thousand": "1000",
        "twelve hundred": "1200",
        "two thousand and five": "2005",
        "forty-two orbs": "42 orbs",
        "1,500 chaos": "1500 chaos",
        "2k chaos": "2000 chaos",
        "someone": "someone",
    }.items():
        assert wishes.in_digits(words) == digits
