"""What the player wants from the Currency Exchange, taken from the words they said.

The usual requests are understood by rules, so that a small model cannot sell the wrong thing. Words that no rule knows
are kept, and the model reads them together with the list of what the player has.
"""

from __future__ import annotations

import difflib
import functools
import re
from collections.abc import Sequence
from typing import NamedTuple

from companion import ocr

CHAOS = "Chaos Orb"
# The names of the game's English client, and what players call them. Some of those are ordinary words without their 石.
# The first one that fits is taken.
ORBS = {
    "Orb of Binding": ("高阶点金石", "高阶点金石?"),
    CHAOS: ("混沌石", "混沌(?!抗|伤)石?|(?<![a-z])c(?![a-z])"),
    "Divine Orb": ("神圣石", "神圣石?|(?<![a-z])d(?![a-z])"),
    "Exalted Orb": ("崇高石", "崇高石?"),
    "Mirror of Kalandra": ("卡兰德的魔镜", "卡兰德的魔镜|魔镜"),
    "Orb of Annulment": ("剥离石", "剥离石?"),
    "Orb of Alchemy": ("点金石", "点金石?"),
    "Orb of Fusing": ("链结石", "[链连][结接]石"),
    "Orb of Alteration": ("改造石", "改造石"),
    "Orb of Scouring": ("重铸石", "重铸石"),
    "Orb of Regret": ("后悔石", "后悔石"),
    "Orb of Chance": ("机会石", "机会石"),
    "Orb of Transmutation": ("蜕变石", "蜕变石"),
    "Orb of Augmentation": ("增幅石", "增幅石"),
    "Chromatic Orb": ("幻色石", "幻色石"),
    "Jeweller's Orb": ("工匠石", "工匠石"),
    "Regal Orb": ("富豪石", "富豪石"),
    "Blessed Orb": ("祝福石", "祝福石"),
    "Ancient Orb": ("远古石", "远古石"),
    "Vaal Orb": ("瓦尔宝珠", "瓦尔(?:宝珠|石)|瓦尔(?!宝石|技能|之)"),
    "Gemcutter's Prism": ("宝石匠的棱镜", "宝石匠的?棱镜|棱镜"),
    "Cartographer's Chisel": ("制图钉", "制图钉"),
    "Orb of Horizons": ("平行石", "平行石"),
    "Harbinger's Orb": ("先驱石", "先驱石"),
    "Engineer's Orb": ("制箱岩", "制箱岩"),
    "Blacksmith's Whetstone": ("磨刀石", "磨刀石"),
    "Armourer's Scrap": ("护甲片", "护甲片"),
    "Glassblower's Bauble": ("玻璃弹珠", "玻璃弹珠"),
    "Scroll of Wisdom": ("知识卷轴", "知识卷轴|智慧卷轴|鉴定卷轴"),
    "Portal Scroll": ("传送卷轴", "传送卷轴"),
}
# Some of them also come in pieces, which are items of their own.
SHARDS = {
    "Chaos Shard": CHAOS,
    "Exalted Shard": "Exalted Orb",
    "Mirror Shard": "Mirror of Kalandra",
    "Annulment Shard": "Orb of Annulment",
    "Ancient Shard": "Ancient Orb",
    "Regal Shard": "Regal Orb",
    "Alchemy Shard": "Orb of Alchemy",
    "Alteration Shard": "Orb of Alteration",
    "Transmutation Shard": "Orb of Transmutation",
    "Binding Shard": "Orb of Binding",
    "Horizon Shard": "Orb of Horizons",
    "Harbinger's Shard": "Harbinger's Orb",
    "Engineer's Shard": "Engineer's Orb",
}
ITEMS = {
    shard: (f"{ORBS[orb][0]}碎片", f"(?:{ORBS[orb][1]})的?碎片")
    for shard, orb in SHARDS.items()
} | ORBS
# What players call them in English.
SHORT_NAMES = {"chaos": CHAOS, "div": "Divine Orb", "divine": "Divine Orb", "ex": "Exalted Orb", "exalted": "Exalted Orb"}
# What the speech recognizer makes of 石.
STONE = "(?:石头?|时|实|食|是)"
# The kinds of items: what players call them, a word that is in all of their names, and the category in the game's list.
KINDS = {
    "精华": ("精华|精化|菁华", "Essence", "essences"),
    "圣甲虫": ("圣甲虫|甲虫", "Scarab", "scarabs"),
    "化石": ("化石", "Fossil", "delve"),
    "共振器": ("共振器|共鸣器", "Resonator", "delve"),
    "圣油": ("圣油|油瓶", "Oil", "oils"),
    "催化剂": ("催化剂", "Catalyst", "catalysts"),
    "纹身": ("纹身", "Tattoo", "tattoos"),
    "预兆": ("预兆", "Omen", "omens"),
}
ESSENCES = "精华"
# An Essence Scarab is a scarab, and which one of them only the model can tell.
ESSENCE_SCARAB = f"(?:{KINDS[ESSENCES][0]})(?=的?圣?甲虫)"
# From the worst to the best.
TIERS = {
    "Whispering": "低语",
    "Muttering": "呢喃",
    "Weeping": "啼泣|啜泣",
    "Wailing": "哀嚎|哀号",
    "Screaming": "咆哮",
    "Shrieking": "尖啸|尖叫|尖笑",
    "Deafening": "破空|震耳",
}
BEST_TIER = "Deafening"
# Essences without a tier are only found in corrupted monsters.
SPECIAL = "special"
# What an essence is of, for example the Essence of Hatred, as the Chinese client of the game calls it.
MOODS = {
    "Hatred": "憎恨",
    "Woe": "悲痛",
    "Greed": "贪婪",
    "Contempt": "轻视",
    "Sorrow": "哀惜|爱惜",
    "Anger": "愤怒",
    "Torment": "折磨",
    "Fear": "恐惧",
    "Suffering": "苦难",
    "Rage": "肆虐",
    "Wrath": "雷霆",
    "Doubt": "疑惑",
    "Loathing": "厌恶",
    "Zeal": "热情",
    "Anguish": "煎熬",
    "Spite": "刻毒",
    "Scorn": "傲视|傲世",
    "Envy": "忌妒|嫉妒",
    "Misery": "凄惨",
    "Dread": "忌惮",
}
# The ones without a tier.
ALONE = {
    "Horror": "极恐",
    "Hysteria": "浮夸",
    "Insanity": "错乱",
    "Delirium": "谵妄|瞻望",
}
# In a word that is not longer, a wrong letter makes too much of a difference: Oil is no Coil.
SHORT_WORD = 4
# A word that a player typed is one of the names of the essences if it is so much like it. Two of them are 0.67 alike.
MISSPELLED = 0.85
VALUABLE = "高价值|高价|值钱|贵重|昂贵|高级|高等级|高阶|顶级|贵"
# The opposite of that. Only the model can tell which ones are meant then.
WORTHLESS = f"[不没](?:太|怎么|那么|是很|是)?(?:{VALUABLE})"

DIGITS = dict(zip("零一二两三四五六七八九", (0, 1, 2, 2, 3, 4, 5, 6, 7, 8, 9)))
UNITS = {"十": 10, "百": 100, "千": 1000, "万": 10000}
NUMBER = r"(\d+|[零一二两三四五六七八九十百千万]+)"
COUNTED = r"\s*(?:个|颗|块|枚|只|瓶|张|份)?"

# Where it is done, and what is done there.
PLACE = "浮士德|福士德|佛士德|弗士德|浮世德|福斯特|faustus|交易所|交易行|通货交易|通货兑换|currency exchange"
TURN = "兑换|兑|换|卖|出售|出掉|处理掉?|清理?掉"
# What comes after the first of these is what the player wants. After the second it is only if it is an item.
INTO = "(?:兑换|兑|换|卖|变|转)(?:成|为|作)"
SWAP = "(?:兑换|兑|换)到?"
# "用混沌石买十个神圣石" is an exchange too. Anything but an item is bought from a merchant or another player.
BUYS = "(?:用|拿|花)(?P<give>.{1,20}?)(?:来|去)?买(?P<get>.+)"
# As if it were said there.
HERE = "在交易所卖，"
# These ask for a price only, or tell the companion to go on without asking.
ASKS = "多少钱?|什么价钱?|啥价|价格|行情|(?<=[换兑卖值成到得])几个"
PRICE = "价|钱|行情|值|比例|汇率"
# This is no question: "精华有多少卖多少".
ALL_THERE_IS = f"有多少(?:就|都)?({TURN})多少"
# What the pointer is on. Only the model can see that.
THIS = "这个|这颗|这瓶|这块|这种"
AT_ONCE = "直接|马上|立刻|不用问|不用确认|别问"
# Who wants to hear the prices before anything is sold.
PRICES_FIRST = re.compile(
    "先(?:帮我|给我)?(?:[报问看查]一?[下个]?|告诉我)价[格钱]?|[报问]一?[下个]价[格钱]?|先(?:别|不要|不)(?:急着)?(?:[卖换]|下单)|"
    r"\b(?:(?:give|tell|show)\s+me\s+)?(?:a\s+|the\s+)?(?:quotes?|prices?)\s+first\b",
    re.IGNORECASE,
)
ANY_PRICE = "不管价|多少都|亏也|便宜的?也|硬卖|强行"
# What was exchanged, and what is done with it. "拿精华去浮士德那里换" gives something instead.
DONE = f"{PLACE}|[换卖兑][^,，。]{{0,6}}的|[换卖]好|成交|订单|挂单"
COLLECT = re.compile(
    f"(?:收(?!购)|领).{{0,12}}(?:{DONE})|(?:{DONE}).{{0,12}}(?:收(?!购)|领)",
    re.IGNORECASE,
)
# What the orders have brought lies there until somebody takes it. The first of these words mean nothing else. The
# others do only if the place is named too, or if an order is: where it is, what has come of it, and how somebody gets
# it.
TAKES = "收取|领取|收下|收货|领货|取货|提货"
THERE = f"(?:去|到|在|从|找)?(?:{PLACE})(?:那里|那儿|那边|里面?|处|手[里上])?的?"
ORDERED = "[换卖买]好|成交|订单|挂单"
GAINED = f"(?:有|待|已经?)*(?:{ORDERED}|完成|得到|给|[换买卖赚][到来])了?的?"
# Somebody who asks whether it is done does not want it to be done.
ASKED = "[了过]吗|没有|没$"
GETS = "(?:收(?!购)|领|取|拿)(?:一?下|回来?|过来|出来?|了|走|完|好)*(?!(?:进|到|入|回|在)*仓库)"
FETCH = re.compile(
    f"[拿取](?:一?下|回|走|出|了|完).{{0,12}}(?:{DONE})|(?:{DONE}).{{0,12}}(?:取|拿)",
    re.IGNORECASE,
)
# These belong to the stash and the map device, or ask for advice.
OTHER = "地图|一张|张图|开图|传送门|星图|装备|技能|天赋|记住"
ADVICE = "怎么(?!样(?:$|\\W))|如何|为什么|为啥|要不要|该不该|应不应该|划算|划得来|值得|在哪|是什么|什么是"
# With the exchange open, an item that no rule knows is meant for it. But none of these is one.
ELSEWHERE = "商人|npc|角色|武器|姿势|地方|大厅|频道|个图|找(?![出到来])"
# Another tab of the stash is opened with the same words: "换到通货那一页", "切换仓库页到化石", "把仓库换到通货", "switch to
# the currency tab". What is said about the items on a page is something else: "把这一页的精华换成混沌石".
GOES = "(?:切换|[换切翻转跳])"
TAB = r"(?:页|标签|(?<![A-Za-z])tabs?(?![A-Za-z]))(?!里?的)"
TAB_EN = r"(?:tab|page)s?\b"
TURNS = re.compile(
    rf"{GOES}[到去回成至][^,，。;；!！?？]{{0,12}}?{TAB}|"
    rf"{GOES}(?:一?下)?(?:仓库的?)?另?[上下前后]?一?个?{TAB}(?:[到去回成至][^,，。;；!！?？]{{1,12}}|(?=\W|[吧了看再然]|$))|"
    rf"仓库[里的]?{GOES}[到去回至](?!的)[^,，。;；!！?？]{{1,12}}|"
    r"\b(?:switch|change|go|turn|swap|flip|move|jump)(?:\s+(?:the|my|over|back|stash|tabs?|page))*\s+to\s+"
    rf"(?:[\w']+\s+){{0,4}}?{TAB_EN}|"
    rf"\b(?:switch|change|swap|exchange|next|previous|other)\s+(?:(?:the|my|stash)\s+)*{TAB_EN}(?:\s+to\s+[\w' ]{{1,20}})?",
    re.IGNORECASE,
)
# What names a page of the stash says nothing about the items, and "这一页" is no amount: "把这一页的精华换成混沌石", "把
# Dump 页里的精华卖了". Only "把精华页的东西都卖了" says with the name of the page what is meant.
ON_PAGE = re.compile(
    r"(?:[这那第上下前后][^,，。;；、的]{0,3}?|(?P<name>[^\s,，。;；、的里把从将在用拿和跟与以及]{0,12}?))\s*"
    r"(?:页|标签)(?:[里上中]面?)?的?|(?<![A-Za-z])(?:in|on|from|of|at)[A-Za-z' ]{0,30}?(?:tab|page)s?(?![A-Za-z])",
    re.IGNORECASE,
)
ALL_ON_IT = "\\s*(?:东西|物品|全|所有|都|$|[,，。])"
# What a yes or a no can be made of, and what can stand between.
YES = re.compile(
    "(?:嗯|好|行|可以|对|是|没问题|没错|确认|确定|下单?|开始|继续|成交|卖|换|来|走起|冲|ok|okay|yes|go|order|confirm|buy|do\\s*it|"
    "yeah|yep|sure|fine|all?right|soundsgood|goahead|goon|goforit|continue|proceed|keepgoing|place(?=order)|orders|"
    "do(?:that|so)?|(?:order|confirm|buy)(?:it|that|them|all)*|(?:sell|trade|exchange|swap)(?:it|that|them|all)+)+",
    re.IGNORECASE,
)
NO = re.compile(
    "(?:(?:不|别|不用|不要|不必)(?:换|卖|下单?|要)*|算|取消|停下?|no|cancel|"
    "nope|(?:don['’]?t|donot)(?:do|place|order|buy|sell|trade|it|that|them)*|nevermind|not(?:yet|today)?|"
    "(?:stop|cancel|forget)(?:it|that|them|all|everything|orders?)*)+",
    re.IGNORECASE,
)
SAID = "那就?|就|都|全部?|先|现在|赶紧|快|帮我|给我|你|一?下(?!单)|掉|吧|了|啊|呀|的|呢|please|then|the(?!m)|just|now|and|thanks"
# Words that can only be about an order, and what starts something again that did not work.
ORDERS = "下单|成交|换|卖|价|order|confirm|buy|sell|trade"
AGAIN = re.compile(
    "(?:再|重新?|接着|从头)+(?:去|来|试|问|报|做|看|换)(?:一?[次下遍]|试|价)*(?:吧|了|啊)?"
)
# What takes something out of a plan that is waiting for a yes, and what adds something to it.
OUT = "去掉|拿掉|剔除|删掉|撤掉"
EXCEPT = "除了|除(?=[^,，。]{1,20}外)"
AMENDS = f"(?<![分特级类])别[卖换动]|不[卖换要]|留着|留下|{EXCEPT}|{OUT}|只[卖换要留]"
ADDS = "也|加上|还有|顺便|连同"
# Something stays if this is said after its name, or if the first part of it is said before.
DO_NOT = "(?:(?<![分特级类])别|不)(?:再|用|要)*"
NOT = f"(?:先|都|就|也|全)*(?:{DO_NOT}[卖换要动碰]|{OUT})"
STAYS = f"(?:{NOT}|(?:先|都|就|也|全)*留(?:着|下(?![零一二两三四五六七八九十百千万\\d])))了?"
OTHERS = "(?:别的|其[他它余]的?|剩下的?)"
LEFT = "留下?|剩下?|保留"
# What says nothing about the items.
FILLERS = (
    (
        "(?:去|找|到|在|用|让|跟|给)?(?:PLACE)(?:那里|那儿|那边|这里|里|处)?|TURN|帮我|请|麻烦|给我|替我|能不能|可不可以|"
        "你|我|想要?|需要|(?<!不)要|开始|批量|全部|全都|全|所有|都|一共|统统|一起|分别|一下|一些|现在|仓库里?|背?包里?|身上|手里|手上|这些|那些|"
        "剩下|其他|其余|特别|非常|比较|很|"
        "(?:拿|取|找|翻)出来?|从|把|将|用|拿|去|掉|光|的|之|和|跟|与|以及|还有|但是?|不过|其中|里面|通货|物品|东西|每种|每样|每个|每|种|能|可以|按|市价|行情价|一?点儿?|"
        "怎么样|再说|还是|就行|就好|也|只|才|还|再|就|先|顺便|另外|然后|并且?|那|吧|啊|呢|(?<!除)了|吗|嘛|哦|呀|啦|哈"
    )
    .replace("PLACE", PLACE)
    .replace("TURN", TURN)
)
SPACE = r"[\s,，。.!！?？、“”\"'：:；;]+"
# Words in the names of items that are not written with a capital letter.
SMALL_WORDS = {"of", "the", "and", "to", "in", "a"}


def _word(pattern: str) -> str:
    """An English word or phrase, not touching the letters next to a Chinese translation."""
    return rf"(?<![A-Za-z])(?:{pattern})(?![A-Za-z])"


LEASE = (
    r"(?:can\s+you|could\s+you|would\s+you|will\s+you|help\s+me|"
    r"i\s+(?:want|would\s+like|'d\s+like)\s+to|let'?s|please)"
)
PLACE_EN = (
    _word(
        r"(?:(?:at|through|via|using|with|to|from|by|see|find)\s+)?(?:the\s+)?"
        r"faustus(?:'s)?(?:\s+the\s+\w+)?"
    )
    + "|"
    + _word(
        r"(?:(?:at|through|via|using|with|to|from|by|on|in)\s+)?(?:the\s+)?currency\s+exchange|"
        r"exchange\s+at\s+faustus"
    )
)
SWAP_EN = re.compile(
    r"(?:to\s+)?(?:trade|exchange|swap|convert|turn|change|sell|get\s+rid\s+of)\s+"
    r"(?P<give>.+?)\s+(?:for|into|to|in\s+exchange\s+for)\s+(?P<get>.+)$",
    re.IGNORECASE,
)
BUYS_EN = (
    re.compile(
        r"(?:to\s+)?(?:buy|purchase|get(?!\s+rid)(?:\s+me)?)\s+(?P<get>.+?)\s+(?:with|using|for)\s+(?P<give>.+)$",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:to\s+)?use\s+(?P<give>.+?)\s+to\s+(?:buy|purchase|get)\s+(?P<get>.+)$",
        re.IGNORECASE,
    ),
)
ALSO_EN = re.compile(
    r"(?:to\s+)?(?:trade|sell|exchange|swap|convert|add)\s+(?P<items>.+?)[\s,]+(?:too|also|as\s+well)$",
    re.IGNORECASE,
)
GIVE_EN = re.compile(
    r"(?:to\s+)?(?:trade|sell|exchange|swap|convert|get\s+rid\s+of)\s+(?P<give>.+)$",
    re.IGNORECASE,
)
EN_TIERS = {
    "whispering": "低语", "muttering": "呢喃", "weeping": "啼泣", "wailing": "哀嚎",
    "screaming": "咆哮", "shrieking": "尖啸", "deafening": "破空",
    "horror": "极恐", "hysteria": "浮夸", "insanity": "错乱", "delirium": "谵妄",
}
EN_MOODS = {name.lower(): called.split("|")[0] for name, called in MOODS.items()}
# "Essence of Hatred and Woe": what the essences are of comes first in Chinese.
_MOOD = "|".join(name.lower() for name in MOODS | ALONE)
ESSENCE_OF = re.compile(
    rf"\bessences?\s+of\s+((?:{_MOOD})\b(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+)(?:{_MOOD})\b)*)",
    re.IGNORECASE,
)
# If a plan is waiting, "the hatred ones" and "deafening" are essences. Otherwise they are ordinary words.
_MARK = rf"(?:{_MOOD}|{'|'.join(EN_TIERS)})\b"
ONES = re.compile(
    rf"^(?:(?:the|any|all|my)\s+)*({_MARK}(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+|\s+){_MARK})*)(?:\s+ones?)?$",
    re.IGNORECASE,
)
# The speech recognizer can write numbers as words.
EN_DIGITS = dict(
    zip(
        (
            "zero one two three four five six seven eight nine ten eleven twelve "
            "thirteen fourteen fifteen sixteen seventeen eighteen nineteen"
        ).split(),
        range(20),
    )
) | dict(
    zip(
        "twenty thirty forty fifty sixty seventy eighty ninety".split(),
        range(20, 100, 10),
    )
)
_FIGURE = "|".join((*EN_DIGITS, "hundred", "thousand"))
EN_NUMBER = re.compile(
    rf"\b(?:an?\s+(?=hundred|thousand))?(?:{_FIGURE})\b(?:(?:\s+and\s+|\s+|-)(?:{_FIGURE})\b)*",
    re.IGNORECASE,
)
EN_KINDS = (
    (r"essences?", "精华"), (r"scarabs?", "圣甲虫"), (r"fossils?", "化石"),
    (r"resonators?", "共振器"), (r"oils?", "圣油"), (r"catalysts?", "催化剂"),
    (r"tattoos?", "纹身"), (r"omens?", "预兆"),
)
# What orders have brought, a question for a price, and the exchange itself.
COLLECT_EN = re.compile(
    r"(?:collect|claim|grab|fetch|pick\s+up)\b(?!.*\b(?:trade|sell|exchange|swap|convert)\b.*\b(?:for|into|to)\b)"
    r".*\b(?:orders?|trades?|sold|bought|faustus|exchange)\b",
    re.IGNORECASE,
)
WORTH = r"(?:\s+(?:worth|cost|bring|(?:sell|go|trade)\s+for))?"
ASKS_EN = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        rf"how\s+many\s+(?P<get>.+?)\s+(?:for|per|is|are|does|do|(?:can|do|would)\s+i\s+get\s+for)\s+(?P<give>.+?){WORTH}$",
        rf"how\s+much\s+(?:is|are|does|do|for)\s+(?P<give>.+?){WORTH}(?:\s+in\s+(?P<get>.+))?$",
        r"(?:.*\s)?the\s+(?:price|rate|ratio|value)\s+(?:of|for)\s+(?P<give>.+?)(?:\s+(?:in|to)\s+(?P<get>.+))?$",
    )
]
OPEN_EN = re.compile(r"(?:open|visit|find|see|(?:go|walk|run|talk)\s+to)\b", re.IGNORECASE)
# What takes something out of a waiting plan, and what adds something to it.
AMENDS_EN = [
    (re.compile(rf"(?:(?:but|and|ok|okay|yes|then)[\s,]+)*(?:{pattern})\s+(?P<items>.+)$", re.IGNORECASE), chinese)
    for pattern, chinese in (
        (
            r"(?:do\s+not|don't|dont|never)\s+(?:trade|sell|exchange|swap|convert|touch|include)|"
            r"without|except(?:\s+for)?|excluding|(?:but\s+)?not|leave\s+out|skip|remove|drop|take\s+out",
            "别卖",
        ),
        (r"(?:only|just)(?:\s+(?:trade|sell|exchange|swap|convert))?", "只卖"),
        (r"(?:keep|leave)(?=\s+(?:at\s+least\s+)?\d)(?:\s+at\s+least)?", "留"),
        (r"keep", "别卖"),
        (r"(?:also|add|plus)(?:\s+(?:trade|sell|exchange|swap|convert|add))?", "也卖"),
    )
]
# How much of them is given, and what is not.
EN_LIMITS = (
    (r"half(?:\s+of)?", "一半"), (r"(?:but\s+)?(?:keep|leave)(?=\s+\d)", "留"),
    (r"except(?:\s+for)?|excluding|but\s+not|without", "除了"),
)
EN_ITEMS = (
    (r"mirrors?\s+of\s+kalandra", "卡兰德的魔镜"),
    (r"chaos\s+orbs?", "混沌石"), (r"chaos", "混沌石"),
    (r"divine\s+orbs?", "神圣石"), (r"divine", "神圣石"),
    (r"exalted\s+orbs?", "崇高石"), (r"exalted", "崇高石"),
    (r"annulment\s+orbs?", "剥离石"), (r"alchemy\s+orbs?", "点金石"),
    (r"vaal\s+orbs?", "瓦尔宝珠"), (r"regal\s+orbs?", "富豪石"),
    (r"orb\s+of\s+fusing", "链结石"), (r"orbs?\s+of\s+[a-z]+", "通货"),
)


def in_digits(text: str) -> str:
    """The same text with its English numbers in digits: "two thousand five hundred", "1,000" and "2k"."""

    def digits(match: re.Match) -> str:
        whole = part = 0
        for word in re.findall("[a-z]+", match[0].lower()):
            if word == "hundred":
                part = (part or 1) * 100
            elif word == "thousand":
                whole, part = whole + (part or 1) * 1000, 0
            else:
                part += EN_DIGITS.get(word, 0)
        return str(whole + part)

    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)
    text = re.sub(r"\b(\d+)\s?k\b", r"\g<1>000", text, flags=re.IGNORECASE)
    return EN_NUMBER.sub(digits, text)


def in_chinese(text: str) -> str:
    """The same text with the English names of kinds and items as players of the Chinese client call them."""
    for pattern, chinese in EN_KINDS + EN_ITEMS:
        text = re.sub(_word(pattern), chinese, text, flags=re.IGNORECASE)
    return text


def asked_for(text: str) -> str:
    """An English request without the polite words around it."""
    plain = re.sub(
        _word(r"please|now|thanks|thank\s+you|for\s+me"),
        " ", text.replace("’", "'"), flags=re.IGNORECASE,
    )
    plain = re.sub(rf"^\s*(?:{LEASE}\s+)+", "", plain, flags=re.IGNORECASE)
    return plain.strip().rstrip(",.!?。！？ ")


def _essence_words(text: str) -> str:
    """The same Chinese sentence with the English names of essences in it as the rules know them: "把 Deafening 精华换成
    混沌石". One that is misspelled counts too."""
    if not re.search("[\u4e00-\u9fff]", text) or not re.search(rf"{KINDS[ESSENCES][0]}|essence", text, re.IGNORECASE):
        return text

    def called(match: re.Match) -> str:
        word = match[0].lower()
        close = difflib.get_close_matches(word, names, 1, MISSPELLED) if len(word) > SHORT_WORD + 1 else []
        return names.get(word) or next((names[one] for one in close), match[0])

    names = EN_TIERS | EN_MOODS | {"essence": ESSENCES, "essences": ESSENCES, "and": "和"}
    # Python takes "把Essence" for one word.
    text = re.sub("(?<=[\u4e00-\u9fff])(?=[A-Za-z])|(?<=[A-Za-z])(?=[\u4e00-\u9fff])", " ", text)
    return re.sub("[A-Za-z]+", called, ESSENCE_OF.sub(r"\1 essences", text))


def _english(text: str, waiting: bool = False) -> str:
    """Common English trade requests rewritten into the Chinese words the rules already know.

    `waiting` says that they are about a plan that was told.
    """
    text = _essence_words(text)
    if not re.search(r"[A-Za-z]", text):
        return text
    text = in_digits(text)
    has_place = bool(re.search(PLACE_EN, text, re.IGNORECASE))
    request = asked_for(text)
    plain = asked_for(re.sub(PLACE_EN, " ", text, flags=re.IGNORECASE))
    if COLLECT_EN.match(request):
        return "收一下浮士德那里换好的"
    asked = next(filter(None, (pattern.match(plain) for pattern in ASKS_EN)), None)
    swap = asked or SWAP_EN.match(plain)
    bought = next(filter(None, (pattern.match(plain) for pattern in BUYS_EN)), None)
    if not swap and bought and find(translated(bought["get"]))[0]:
        # Anything else is bought from a merchant or another player.
        swap = bought
    if not swap and (also := ALSO_EN.match(plain)):
        return f"也卖{translated(also['items'])}"
    give_only = None if swap else GIVE_EN.match(plain)
    if not swap and not give_only:
        for pattern, chinese in AMENDS_EN:
            if (found := pattern.match(plain)) and (named := _amended(found, waiting)):
                return f"{chinese}{named}"
        if has_place and OPEN_EN.match(request):
            return "打开浮士德的交易所"
        return text

    if asked:
        result = f"{translated(asked['give'])}能换多少{translated(asked['get'] or 'chaos orbs')}"
    elif swap:
        result = f"把{translated(swap['give'])}换成{translated(swap['get'])}"
    else:
        result = f"把{translated(give_only['give'])}换了"
    if has_place:
        result += "在浮士德那里"
    # "Trade all ..." is a request to go ahead without a separate price plan.
    if re.search(_word(r"(?:trade|sell|exchange|convert)\s+all\b"), text, re.IGNORECASE):
        result += "直接"
    return result


def translated(phrase: str) -> str:
    """What an English phrase names, in the Chinese words the rules know."""
    phrase = re.sub(
        _word(r"all(?:\s+of)?(?:\s+(?:the|my|it|them))?|everything"), "全部", phrase, flags=re.IGNORECASE
    )
    phrase = re.sub(
        _word(
            r"high[- ]tier|high[- ]value|highly?\s+valuable|valuable|expensive|"
            r"top[- ]tier|best"
        ),
        "高价值", phrase, flags=re.IGNORECASE,
    )
    phrase = ESSENCE_OF.sub(r"\1 essences", phrase)
    for pattern, chinese in EN_LIMITS:
        phrase = re.sub(_word(pattern), chinese, phrase, flags=re.IGNORECASE)
    phrase = re.sub(
        _word(r"my|the|an?|some|those|these|that|this|it|them|of|each|tier|kinds?"), " ", phrase, flags=re.IGNORECASE
    )
    if re.search(_word(r"essences?|" + "|".join(EN_TIERS)), phrase, re.IGNORECASE):
        # Otherwise these are ordinary words.
        for english, chinese in EN_MOODS.items():
            phrase = re.sub(_word(english), chinese, phrase, flags=re.IGNORECASE)
    for english, chinese in EN_TIERS.items():
        phrase = re.sub(_word(english), chinese, phrase, flags=re.IGNORECASE)
    phrase = re.sub(_word("and"), "和", phrase, flags=re.IGNORECASE)
    phrase = in_chinese(phrase)
    return re.sub(r"[^A-Za-z0-9\u4e00-\u9fff]+", "", phrase) or "通货"


def _amended(found: re.Match, waiting: bool) -> str:
    """What an English sentence takes out of a waiting plan or adds to it. Empty if it seems to be about something else.

    "Only one enemy is left" is no request, but only the model knows what is meant by "don't sell the winged ones".
    """
    items = found["items"]
    named = translated(ONES.sub(r"\1 essences", items) if waiting else items)
    trades = re.search(_word("trade|sell|exchange|swap|convert"), found[0], re.IGNORECASE)
    return named if trades or re.search(_known(), named) or named.isdigit() else ""


class Essences(NamedTuple):
    """Some of the essences: only those of these tiers, and only those of these moods. Without any it is all of them."""

    tiers: Sequence[str] = ()
    moods: Sequence[str] = ()

    def has(self, name: str, unsure: bool = False) -> bool:
        """Whether an item is one of them, or `unsure` if its name was not read well enough to tell that."""
        parts = (self.tiers, tier(name)), (self.moods, mood(name))
        return belongs(name, ESSENCES) and all(
            part in some if part else unsure for some, part in parts if some
        )


class Wish(NamedTuple):
    # "sell", "ask" for the price, "collect" what was sold, or "open" the exchange.
    what: str
    # The words themselves.
    text: str
    # What is given: items by their English names, and kinds. The model has to choose if there are neither.
    items: Sequence[str] = ()
    kinds: Sequence[str] = ()
    # If some of the essences are named, only these.
    essences: Sequence[Essences] = ()
    # What stays in any case: items, kinds and essences.
    without: Sequence[str | Essences] = ()
    valuable: bool = False
    # Words about what is given that no rule knows.
    rest: str = ""
    # What is wanted, which is Chaos Orbs if nothing is named. If its English name is not known, `called` is what the
    # player said.
    get: str = ""
    called: str = ""
    # How many pieces of each are given, or stay, or whether it is half of them.
    amount: int | None = None
    keep: int = 0
    half: bool = False
    # How many of the wanted item are enough, and how many of them a single piece has to bring.
    enough: int = 0
    least: float = 0
    # Go on without asking, and whatever it brings.
    at_once: bool = False
    any_price: bool = False
    # Tell the prices before anything is sold.
    prices_first: bool = False

    @property
    def plans(self) -> bool:
        """Whether orders come of it. A question about single items is only answered."""
        return self.what == "sell" or self.what == "ask" and not self.items

    @property
    def sure(self) -> bool:
        """Whether the rules know all of the words, so that the model does not have to choose anything."""
        return bool(self.items or self.kinds) and not (self.rest or self.called)

    def means(self, name: str) -> bool:
        """Whether an item is one of those that are named."""
        return name in self.items or any(
            fits(name, kind, self.essences) for kind in self.kinds
        )


def names_nothing(wish: Wish) -> bool:
    """Whether a request does not say what is to be given."""
    return not (wish.items or wish.kinds or wish.rest or wish.valuable)


def valued(wish: Wish) -> Wish:
    """The same request, with the tiers that are meant if the player wants to give valuable essences."""
    tiers = any(some.tiers for some in wish.essences)
    if tiers or not wish.valuable or ESSENCES not in wish.kinds:
        return wish
    best = BEST_TIER, SPECIAL
    groups = wish.essences or (Essences(),)
    return wish._replace(essences=tuple(some._replace(tiers=best) for some in groups))


def count(text: str) -> int:
    """A number in digits or in Chinese."""
    if text.isdigit():
        return int(text)
    whole = part = digit = 0
    for sign in text:
        if sign in DIGITS:
            digit = DIGITS[sign]
        elif sign == "万":
            whole, part, digit = (whole + part + digit) * UNITS[sign], 0, 0
        else:
            part, digit = part + (digit or 1) * UNITS[sign], 0
    if digit and text[-2:-1] in ("百", "千", "万"):
        # 一千五 is 1500, and 一千零五 is 1005.
        digit *= UNITS[text[-2]] // 10
    return whole + part + digit


def answer(text: str) -> bool | None:
    """Whether the player agrees to a plan. None if they say something else."""
    plain = re.sub(SAID, "", re.sub(SPACE, "", text), flags=re.IGNORECASE)
    if NO.fullmatch(plain):
        return False
    return True if YES.fullmatch(plain) else None


def orders(text: str) -> bool:
    """Whether the words can only be about an order."""
    return bool(re.search(ORDERS, text, re.IGNORECASE))


def places(text: str) -> bool:
    """Whether the words tell the companion to place an order, whatever it may be."""
    return bool(
        "下单" in text
        or re.search(
            r"(?<![A-Za-z])(?:order|place\s+(?:the\s+)?order|confirm|buy|do\s+it)(?![A-Za-z])",
            text,
            re.IGNORECASE,
        )
    ) and answer(text) is True


def again(text: str) -> bool:
    """Whether the last request is to be tried again."""
    return bool(AGAIN.fullmatch(re.sub(SPACE, "", text)))


def amends(text: str) -> bool:
    """Whether the words take something out of a waiting plan."""
    return bool(re.search(AMENDS, _english(text, waiting=True)))


def whole(text: str) -> bool:
    """Whether the words are a request of their own, even if they could also be about a waiting plan."""
    return bool(re.search(INTO, text)) and not re.search(OTHERS, text)


def adds(text: str) -> bool:
    """Whether a new request is meant together with a waiting plan."""
    return bool(re.search(ADDS, _english(text, waiting=True)))


def change(text: str) -> Wish | None:
    """What the words ask for if they are about a plan that is waiting."""
    return None if turns(text) else hear(HERE + _english(text, waiting=True))


def limits(text: str) -> bool:
    """Whether the words only say how many pieces are to be given, or how much they have to bring."""
    wish = change(text)
    if not wish or not wish.plans or not names_nothing(wish):
        return False
    return bool(
        wish.amount
        or wish.keep
        or wish.half
        or wish.enough
        or wish.least
        or wish.any_price
    )


def hear(text: str, open_already: bool = False) -> Wish | None:
    """What is wanted from the exchange. None if the words are about something else.

    `open_already` says that the exchange can be seen, so that a question for a price is meant for it.
    """
    if turns(text):
        return None
    plain, first = PRICES_FIRST.subn(" ", text)
    wish = _hear(_english(plain.strip(" ,，。.;；:：!！") if first else text), open_already)
    if wish is None:
        return None
    return wish._replace(text=text, prices_first=bool(first), at_once=wish.at_once and not first)


def turns(text: str) -> bool:
    """Whether the words ask for another tab of the stash, and for nothing else that could be an exchange."""
    rest = TURNS.sub(" ", text)
    return rest != text and not re.search(f"{TURN}|{PLACE}", _english(rest), re.IGNORECASE)


def _hear(text: str, open_already: bool = False) -> Wish | None:
    bought = re.search(BUYS, text)
    if bought and find(bought["get"])[0]:
        text = f"{text[: bought.start()]}用{bought['give']}换{bought['get']}"
    here = open_already or bool(re.search(PLACE, text, re.IGNORECASE))
    if _collects(text):
        return Wish("collect", text)
    if re.search(f"{OTHER}|{ADVICE}", text):
        return None
    any_price = bool(re.search(ANY_PRICE, text))
    at_once = bool(re.search(AT_ONCE, text))
    plain = re.sub(ESSENCE_SCARAB, "精", text)
    plain = re.sub(ALL_THERE_IS, r"全\1", plain)
    plain = re.sub(f"{AT_ONCE}|{ANY_PRICE}(?:钱|格|少)?", " ", plain)
    asks = bool(re.search(ASKS, plain))
    if asks and re.search(THIS, text):
        return None
    without, plain = left_out(plain)
    if not re.search(TURN, re.sub(PLACE, "", plain, flags=re.IGNORECASE)):
        named = re.search(PLACE, text, re.IGNORECASE)
        if named and re.search("打开|开一?下|去|找", plain) and not asks:
            return Wish("open", text)
        if not (asks and re.search(PRICE, plain)):
            return None
    give, get, called, enough = _sides(re.sub(ASKS, " ", plain))
    wish = _given(Wish("ask" if asks else "sell", text, without=without), give)
    if wish.essences and not wish.kinds:
        # Their names are ordinary words, and some are those of skills: "把愤怒换成憎恨".
        kinds = (ESSENCES,) if get or here else ()
        wish = wish._replace(kinds=kinds)
    unknown = wish.rest and not re.search(f"吗|没|完|{AMENDS}|{ELSEWHERE}", text, re.IGNORECASE)
    named = wish.items or wish.kinds or without or get or "通货" in give
    if not (named or re.search(PLACE, text, re.IGNORECASE) or here and unknown):
        # Something else is sold or changed, or nothing is said about what.
        return None
    if asks and not here:
        # In the middle of a fight nobody wants to go to Faustus because of a question.
        return None
    return wish._replace(
        get=get,
        called=called,
        enough=enough,
        at_once=at_once,
        any_price=any_price,
    )


def collected(text: str) -> tuple[bool, str]:
    """Whether the words are about something that still lies at Faustus, and what else they say."""
    rest, takes = re.subn(TAKES, " ", text)
    there = re.search(THERE, rest, re.IGNORECASE)
    gets = re.search(GETS, rest)
    brought = gets or re.search(GAINED, rest) or there and there[0].endswith("的")
    if not (takes or there and brought or gets and re.search(ORDERED, rest)):
        return False, text
    for words in (THERE, GAINED, GETS):
        rest = re.sub(words, " ", rest, flags=re.IGNORECASE)
    return True, rest


def _collects(text: str) -> bool:
    """Whether the player wants what the orders have brought."""
    if COLLECT.search(text):
        return True
    if re.search(TAKES, text) and not re.search(f"{ADVICE}|{ASKED}|仓库", text):
        if not about(collected(text)[1]).rest:
            return True
    rest = re.sub(PLACE, " ", text, flags=re.IGNORECASE)
    gives = re.search(f"(?:{TURN})(?!好|到|完|成的|来的|的)", rest)
    return bool(FETCH.search(text)) and not gives


@functools.cache
def _known() -> str:
    """A pattern for a list of kinds, essences and items."""
    names = [called for called, *_ in KINDS.values()]
    names += [words.replace("石", STONE) for _, words in ITEMS.values()]
    names += [re.escape(name) for name in ITEMS]
    marks = [*TIERS.values(), *MOODS.values(), *ALONE.values(), KINDS[ESSENCES][0]]
    marks = "|".join(marks)
    one = f"(?:(?:{marks})(?:{marks}|的|级|之|及|以上|以下|往上)*|(?:{'|'.join(names)})的?)"
    return f"{one}(?:\\s*(?:和|跟|与|、|以及|还有)\\s*{one})*"


def left_out(text: str) -> tuple[tuple[str | Essences, ...], str]:
    """What the player does not want to give, as far as the rules know it, and the rest of the text."""
    kinds = "|".join(called for called, *_ in KINDS.values())
    text = re.sub(f"{OTHERS}(?:{kinds})?{STAYS}", " ", text)
    # "不要换成混沌石，换成神圣石"
    text = re.sub(f"{DO_NOT}{INTO}{_known()}了?", " ", text, flags=re.IGNORECASE)
    found: list[str | Essences] = []

    def cut(match: re.Match) -> str:
        before = match.string[: match.start()]
        if match.start(1) == match.start() and _other(before):
            # The word before it is left for the model.
            return " "
        items, words = find(match[1])
        essences, words = _essences(words)
        # "咆哮精华" is not every essence.
        named = _kinds(match[1])
        found.extend(items)
        found.extend(essences)
        found.extend(kind for kind in named if kind != ESSENCES or not essences)
        return " "

    for pattern in (
        f"(?:{EXCEPT})({_known()})(?:之外|以?外)?的?",
        f"({_known()})(?:之外|以外)的?",
        f"{NOT}({_known()})了?",
        f"({_known()}){STAYS}",
    ):
        text = re.sub(pattern, cut, text, flags=re.IGNORECASE)
    return tuple(dict.fromkeys(found)), text


def _other(before: str) -> bool:
    """Whether a word that no rule knows stands right before an item. 裂隙圣甲虫 are not all of the 圣甲虫."""
    known = f"(?:^|{SPACE}|{FILLERS}|{INTO}|{_known()})$"
    return not re.search(known, before.removesuffix("的"), re.IGNORECASE)


def _sides(text: str) -> tuple[str, str, str, int]:
    """What is given, the item that is wanted if one is named, what the player calls that item if it is not known, and
    how many of it are enough."""
    for words in (INTO, SWAP):
        if not (found := re.search(words, text)):
            continue
        give, get, enough = text[: found.start()], text[found.end() :], 0
        if counted := re.match(f"\\s*{NUMBER}{COUNTED}\\s*", get):
            after = get[counted.end() :]
            # "换一些" is no number.
            if re.match(_known(), after, re.IGNORECASE) or (
                words == INTO and re.search("[个颗块枚张]", counted[0])
            ):
                get, enough = after, count(counted[1])
        items, rest = find(get)
        if items:
            # "换成神圣石，留一百个" goes on about what is given.
            return f"{give} {rest}", items[0], "", enough
        clause, *others = re.split(SPACE, get.strip(), maxsplit=1)
        if words == INTO and _plain(clause):
            called = re.sub("(?:吧|了|啊|呢|吗|嘛)+$", "", clause)
            called = "" if re.fullmatch("钱|货币", called) else called
            if get := SHORT_NAMES.get(called.lower()):
                return f"{give} {' '.join(others)}", get, "", enough
            return f"{give} {' '.join(others)}", "", called, enough
    return text, "", "", 0


def about(text: str) -> Wish:
    """What a text says about items, if it is no request to the exchange."""
    without, plain = left_out(text)
    return _given(Wish("name", text, without=without), plain)


def known(name: str) -> str:
    """The right spelling of an item's English name that was read, if it is one of those above."""
    return next((one for one in ITEMS if ocr.same(one, name)), name)


def written(name: str) -> str:
    """A name as it is written everywhere else. The descriptions of the game have it in capitals."""
    return " ".join(
        word if word in SMALL_WORDS else word.capitalize()
        for word in name.lower().split()
    )


def find(text: str) -> tuple[list[str], str]:
    """The items a text names, and the rest of it."""
    found = []
    for name, (_, words) in ITEMS.items():
        words = f"{words.replace('石', STONE)}|{re.escape(name)}s?"
        text, times = re.subn(words, " ", text, flags=re.IGNORECASE)
        if times:
            found.append(name)
    return found, text


def _kinds(text: str) -> list[str]:
    return [kind for kind, (called, *_) in KINDS.items() if re.search(called, text)]


def _plain(text: str) -> str:
    """A text without the words that say nothing about the items."""
    return re.sub(SPACE, "", re.sub(FILLERS, " ", text, flags=re.IGNORECASE))


def on_page(text: str) -> bool:
    """Whether the words name a page of the stash. The exchange does not know what lies on it."""
    return bool(ON_PAGE.search(text))


def _off_page(text: str) -> str:
    """The same text without the pages of the stash that it names, unless all that is there is meant."""

    def page(match: re.Match) -> str:
        return f" {match['name'] or ''} " if re.match(ALL_ON_IT, text[match.end() :]) else " "

    return ON_PAGE.sub(page, text)


def _given(wish: Wish, text: str) -> Wish:
    """Takes in what is said about the items that are given."""
    text = _off_page(text)

    def take(pattern: str) -> re.Match | None:
        """Cuts the first match out of the text."""
        nonlocal text
        if found := re.search(pattern, text, re.IGNORECASE):
            text = f"{text[: found.start()]} {text[found.end() :]}"
        return found

    # "单价两个混沌石以上的" comes first, because it names an item that is not given.
    money = f"\\s*{NUMBER}{COUNTED}\\s*(?:混沌{STONE}?|c)"
    price = "(?:单价|每个|一个|价格|价值|值)*"
    if found := take(f"{price}{money}\\s*(?:及?以上|起|往上)") or take(
        f"{price}(?:超过|大于|高于|不低于|至少){money}"
    ):
        wish = wish._replace(least=count(found[1]))
    if found := take(f"(?:{LEFT}){NUMBER}(?!半){COUNTED}"):
        wish = wish._replace(keep=count(found[1]))
    half = take(f"(?:{LEFT})?(?:一半|半数)")
    items, text = find(text)
    kinds, (essences, others) = _kinds(text), _essences(text)
    more = re.sub(f"{VALUABLE}|{NUMBER}{COUNTED}", " ", others)
    if (
        ESSENCES in kinds
        or any(some.tiers for some in essences)
        or not (kinds or items or _plain(more))
    ):
        text = others
    else:
        # 凡人的愤怒 is no essence, and neither is 贪婪圣甲虫.
        essences = []
    text = re.sub("|".join(KINDS[kind][0] for kind in kinds) or "$^", " ", text)
    if ESSENCES not in kinds and (
        any(some.tiers for some in essences)
        or not (kinds or items)
        and any(isinstance(one, Essences) for one in wish.without)
    ):
        # Nothing else has tiers.
        kinds.append(ESSENCES)
    valuable = 0
    if not re.search(WORTHLESS, text):
        text, valuable = re.subn(VALUABLE, " ", text)
    text = re.sub(FILLERS, " ", text, flags=re.IGNORECASE)
    if found := take(f"(?<!第){NUMBER}{COUNTED}"):
        wish = wish._replace(amount=count(found[1]))
    return wish._replace(
        items=tuple(items),
        kinds=tuple(kinds),
        essences=tuple(essences),
        valuable=bool(valuable),
        half=bool(half),
        rest=_plain(text),
    )


@functools.cache
def _marks() -> re.Pattern:
    """Finds what tells essences apart: a tier, which can be the first or the last of several, or a mood. The names of
    the groups say what it is."""
    tiers = [
        f"(?P<{name}>{called}|(?:T|第)?[{place}{'零一二三四五六七'[place]}](?:级|阶))"
        for place, (name, called) in enumerate(TIERS.items(), 1)
    ]
    tiers.append(f"(?P<{SPECIAL}>特殊|(?:无|没有?)等级|腐化)")
    moods = [f"(?P<{name}>{called})" for name, called in (MOODS | ALONE).items()]
    # What is behind the word for all of them belongs to the next ones.
    several = (
        f"(?:{'|'.join(tiers)})(?:级|之)?(?:(?P<up>及?以上|往上|起)|(?P<down>及?以下))?"
    )
    return re.compile(f"{several}|{'|'.join(moods)}|(?P<all>{KINDS[ESSENCES][0]})")


def _essences(text: str) -> tuple[list[Essences], str]:
    """The essences that a text names, and the rest of it.

    "破空憎恨和尖啸悲痛" names two of them, and so does "破空的憎恨和悲痛". "憎恨之破空精华" is a single one.
    """
    names, groups, rest, end = list(TIERS), [], "", 0
    # Whether the first and the last thing that was said of a group is a mood, and whether it is complete.
    first = last = closed = False
    for match in _marks().finditer(text):
        said = [name for name, part in match.groupdict().items() if part]
        between, end = text[end : match.start()], match.end()
        rest += f"{between} "
        if said == ["all"]:
            closed = True
            continue
        is_mood = said[0] in MOODS or said[0] in ALONE
        if is_mood:
            closed |= first and not last
        else:
            closed |= last and not (first and re.fullmatch("[的之\\s]*", between))
        if closed or not groups:
            groups.append(([], []))
            first, closed = is_mood, False
        last, (tiers, moods) = is_mood, groups[-1]
        if is_mood:
            moods.append(said[0])
        elif "up" in said:
            # What has no tier is worth more than most of them.
            tiers += [*names[names.index(said[0]) :], SPECIAL]
        elif "down" in said:
            tiers += names[: names.index(said[0]) + 1]
        else:
            tiers.append(said[0])
    found = []
    for tiers, moods in groups:
        tiers = tuple(name for name in (*names, SPECIAL) if name in tiers)
        if alone := tuple(mood for mood in moods if mood in ALONE):
            # "破空和极恐精华" are those of a tier and one that has none.
            found.append(Essences((), alone))
            tiers = tuple(name for name in tiers if name != SPECIAL)
        moods = tuple(mood for mood in moods if mood in MOODS)
        if tiers or moods:
            found.append(Essences(tiers, moods))
    return found, rest + text[end:]


def tier(name: str) -> str:
    """The tier of an essence, by its English name. Empty if that cannot be told.

    What has no tier is worth a lot, so a letter that was read wrong must not look like that.
    """
    first = "".join(ocr.words(name)[:1])
    if ocr.same(first, KINDS[ESSENCES][1]):
        return SPECIAL
    return next((tier for tier in TIERS if ocr.same(first, tier)), "")


def mood(name: str) -> str:
    """What an essence is of, by its English name. Empty if that cannot be told."""
    last = "".join(ocr.words(name)[-1:])
    return next((mood for mood in MOODS | ALONE if ocr.same(last, mood)), "")


def belongs(name: str, kind: str) -> bool:
    """Whether an item is of a kind. An Essence Scarab is a scarab, so the last word that tells a kind counts.

    But Maven's Chisel of Scarabs is none.
    """
    kinds = [
        known
        for part in ocr.words(name)
        for known, (_, word, _) in KINDS.items()
        if _is_word(part, word)
    ]
    return kinds[-1:] == [kind]


def kind(name: str) -> str:
    """The kind that an item is of. Empty for all that is ordinary currency."""
    return next((kind for kind in KINDS if belongs(name, kind)), "")


def _is_word(part: str, word: str) -> bool:
    if len(word) <= SHORT_WORD or part.endswith("s"):
        return part.lower() == word.lower()
    return ocr.same(part, word)


def fits(name: str, kind: str, essences: Sequence[Essences] = ()) -> bool:
    """Whether an item is of a kind. An essence also has to be one of `essences`, if there are some."""
    some = kind == ESSENCES and essences
    return belongs(name, kind) and (not some or any(one.has(name) for one in some))


def distinctive(essences: Sequence[Essences]) -> list[str]:
    """Words that together are in the names of all of these essences, but not in those of all others. Empty if there
    are none."""
    words: list[str] = []
    for some in essences:
        if not some.moods and (not some.tiers or SPECIAL in some.tiers):
            return []
        words += some.moods or some.tiers
    return list(dict.fromkeys(words))


def stays(name: str, without: Sequence[str | Essences]) -> bool:
    """Whether an item is one of those that are not to be given. In doubt it is."""
    return any(
        (
            one.has(name, unsure=True)
            if isinstance(one, Essences)
            else name == one or one in KINDS and belongs(name, one)
        )
        for one in without
    )


def spoken(name: str) -> str:
    """What to call an item when it is read aloud."""
    if name in ITEMS:
        return ITEMS[name][0]
    level = tier(name)
    called = (MOODS | ALONE).get(mood(name)) if belongs(name, ESSENCES) else ""
    if not (called and level):
        return name
    called = called.split("|")[0]
    return (
        f"{called}{'' if level == SPECIAL else '之' + TIERS[level].split('|')[0]}精华"
    )
