"""What the maps of the Atlas are called in the Chinese versions of the game. The program plays the English one.

The table is a part of the npm package poe-i18n 0.12.0 of 2018, with the names of both Chinese versions, and those of
the traditional one in simplified characters too. Maps that are newer than that are missing. The package has this
licence:

MIT License

Copyright (c) 2017 Sebastian Silbermann

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

from __future__ import annotations

import functools
import re

NAMES = """
Academy: 恶灵学院 惡靈學院
Acid Lakes: 酸湖泥岸 尖酸苛泊
Acton's Nightmare: 轮回的梦魇 輪迴的夢魘
Alleyways: 危城巷弄
Ancient City: 远古之城 遠古危城 远古危城
Arachnid Nest: 异蛛巢穴 異蛛巢穴
Arachnid Tomb: 灵虫墓穴 異蛛墓塚 异蛛墓冢
Arcade: 崩坏长廊 崩壞長廊
Arena: 竞技场 競技場
Arid Lake: 荒芜湖域 乾枯湖岸 干枯湖岸
Armoury: 装备库 軍械庫 军械库
Arsenal: 古兵工厂 古兵工廠
Ashen Wood: 旱木林地
Atoll: 滨海山丘 濱海山丘
Barrows: 山林秘穴 熱林塚墓 热林冢墓
Basilica: 神圣大教堂 聖殿 圣殿
Bazaar: 远古市集 遠古市集
Beach: 危岩海滩 白沙灘頭 白沙滩头
Belfry: 钟楼 雲頂鐘樓 云顶钟楼
Blackguard Salute: 乌旗守卫的致敬 烏旗守衛的致敬
Bog: 瘴气泥沼 瘴氣泥沼
Bone Crypt: 古石陵墓 骨跡陵墓 骨迹陵墓
Burial Chambers: 幽闭墓领 旱地墓室
Caer Blaidd, Wolfpack's Den: 塞尔.布雷德狼穴 塞爾．佈雷德狼穴 塞尔．布雷德狼穴
Cage: 恶念牢笼 羈破牢籠 羁破牢笼
Caldera: 寂灵之渊 火山炎口 寂靈之淵
Canyon: 炙阳峡谷 炙陽峽谷
Carcass: 恶臭死域 惡臭屍域 恶臭尸域
Castle Ruins: 幽影遗址 遺跡廢墟 遗迹废墟 旧城废墟
Cells: 幽魂监牢 幽魂監牢
Cemetery: 晨曦墓地
Channel: 秘密通道
Chateau: 古堡
City Square: 城中广场 危城廣場 危城广场
Colonnade: 激战柱廊 激戰柱廊
Colosseum: 大决斗场 大決鬥場
Conservatory: 古塔内堂 寧逸溫房 宁逸温房
Convent of the Twins' Flame: 双炎修道院 雙炎修道院
Coral Ruins: 珊瑚遗迹 破碎堡礁
Core: 核心
Courthouse: 失序教院
Courtyard: 奇术之庭 奇術之庭
Coves: 疾风峡湾 疾風峽灣
Crimson Temple: 玫红神殿 緋紅神殿 绯红神殿
Crystal Ore: 冰冷通道 紫晶礦山 紫晶矿山
Cursed Crypt: 咒怨陵墓 靜謐陵墓 静谧陵墓 惡咒陵墓 恶咒陵墓
Darbel's Promise: 达贝尔的诺言 達爾柏的承諾 达尔柏的承诺
Dark Forest: 夜语幽林 夜語幽林
Death and Taxes: 亡者之财 亡者之財
Defiled Cathedral: 不洁教堂 不潔教堂
Desert: 贫瘠之地 貧瘠之地
Desert Spring: 荒漠绿洲 硫磺荒漠
Dig: 掘地之牢 違禁掘坑 违禁掘坑
Doryani's Machinarium: 多利亚尼的迷城 多里亞尼的機械迷城 多里亚尼的机械迷城
Dunes: 暮色沙丘
Dungeon: 禁魂炎狱 禁魂炎獄
Estuary: 赤寒河岸 熔火岩灘 熔火岩滩
Excavation: 挖掘场 挖掘場
Factory: 工厂遗迹 鐵鏽工廠 铁锈工厂
Fields: 无边原野 無疆田野 无疆田野
Flooded Mine: 积水矿坑 洪災礦坑 洪灾矿坑
Forge of the Phoenix: 不死鸟锻台 火鳳凰熔核 火凤凰熔核
Gardens: 花园迷宫 迷宮花園 迷宫花园
Geode: 水晶洞穴 詭譎晶洞 诡谲晶洞
Ghetto: 赤贫居所 赤貧居所
Gorge: 烈阳山丘 烈陽山丘
Graveyard: 堕影墓场 墮影墓場
Grotto: 幽暗地穴
Hallowed Ground: 魔诅之域 萬聖之地 万圣之地
Haunted Mansion: 幽魂宅邸
Iceberg: 极寒冰原 極原冰帽 极原冰帽
Infested Valley: 疫源林谷 病疫林谷
Ivory Temple: 白玉神庙 象牙神殿
Jungle Valley: 剧毒林谷 劇毒林谷
Laboratory: 实验密室 實驗居所 实验居所
Lair: 巢穴 餓獸巢穴 饿兽巢穴
Lair of the Hydra: 九头蛇巢穴 九頭蛇寒窟 九头蛇寒窟 九頭蛇冰窟 九头蛇冰窟
Lava Chamber: 熔岩之殿 熔岩之室
Lava Lake: 熔岩之湖 岩漿熔湖 岩浆熔湖
Leyline: 荒凉原野 荒涼牧野 荒凉牧野
Lighthouse: 孤岛灯塔 絕望燈塔 绝望灯塔
Lookout: 危墙之地 如履危牆 如履危墙
Maelström of Chaos: 混沌之渊 混沌之淵
Malformation: 畸形亡域
Mao Kun: 贼窝 賊窩
Marshes: 绝望沼泽 惡臭沼地 恶臭沼地
Mausoleum: 王陵 靜縊陵墓 静缢陵墓
Maze: 冥神之域
Maze of the Minotaur: 牛头人迷宫 牛頭人謎域 牛头人谜域
Mesa: 赤红山地 平頂荒漠 平顶荒漠
Mineral Pools: 废弃矿山 濕地礦山 湿地矿山
Moon Temple: 月影神殿 嬋娟神殿 婵娟神殿
Mud Geyser: 阴晦泥滩 陰晦泥灘
Museum: 古博物馆 古博物館
Necropolis: 魔影墓场 魔影墓場
Oba's Cursed Trove: 欧霸的咒怨宝库 歐霸的咒怨寶庫
Olmec's Sanctum: 远古之印 遠古之印
Orchard: 密林果园 密林果園
Overgrown Ruin: 长草遗迹 長草遺跡
Overgrown Shrine: 密草神殿
Palace: 神域之殿
Park: 寂夜林苑 園林苑 园林苑
Pen: 隐晦牢狱 穢陰獄牢 秽阴狱牢
Peninsula: 干潮林地 乾潮林地
Perandus Manor: 普兰德斯庄园 普蘭德斯莊園
Phantasmagoria: 魔灵幻狱 魔靈幻獄
Pier: 怒浪之港
Pillars of Arun: 阿尔伦神柱 艾倫之柱 艾伦之柱
Pit: 巨坑
Pit of the Chimera: 奇美拉领域 奇美拉魔坑
Plateau: 海风高原 海風高原
Plaza: 广场 廣場
Poorjoy's Asylum: 沉沦之间 沉淪之間
Port: 中转码头 失落城塢 失落城坞
Precinct: 苦行之域
Primordial Pool: 起源之池 血腥沼澤 血腥沼泽
Promenade: 月色回廊 月色迴廊
Racecourse: 巨型竞技场 古競速場 古竞速场
Ramparts: 奇迹之墙 濱海堡壘 滨海堡垒
Reef: 危机海礁 危機海礁
Relic Chambers: 古藏密室 古典密室
Residence: 神主居所
Scriptorium: 破旧书库 墓影書坊 墓影书坊
Sepulchre: 阴暗墓冢 陰暗墓塚
Shipyard: 炽炎船坞 熾炎船塢
Shore: 暮光海滩 暮光海灘
Shrine: 奇术秘殿 奇術秘殿
Siege: 围城 禁斷圍城 禁断围城
Spider Forest: 巨蛛之林
Spider Lair: 巨蛛巢穴
Springs: 奇术之泉 奇術之泉
Strand: 致命岩滩 致命岩灘
Sulphur Vents: 硫磺蚀岸 硫磺蝕岸
Summit: 寒顶之巅 寒頂之巔
Sunken City: 沉沦之城 亞特蘭提斯 亚特兰提斯
Temple: 夺魂之殿 奪魂之殿
Terrace: 海滨台地 露台花園 露台花园
The Coward's Trial: 懦者的试验 懦者的試驗
The Hall of Grandmasters: 元帅殿堂 元帥殿堂 元帅之殿 元帥之殿
The Putrid Cloister: 幽秘博物馆 腐臭迴廊 腐臭回廊
The Twilight Temple: 暮光古庙 暮色神廟 暮色神庙
The Vinktar Square: 维克塔广场 維克塔廣場
Thicket: 惊惧树丛 驚懼樹叢
Torture Chamber: 古拷刑室
Tower: 高塔 闇獄尖塔 暗狱尖塔
Toxic Sewer: 剧毒水道 腐敗下水道 腐败下水道
Tribunal: 喧嚣之庭 喧囂判庭 喧嚣判庭
Tropical Island: 晴空幽岛 晴空幽島
Underground River: 地底之河
Underground Sea: 滨海幽穴 濱海幽穴
Untainted Paradise: 纯净乐园 純淨樂園
Vaal Pyramid: 瓦尔金字塔 瓦爾金字塔
Vaal Temple: 瓦尔密殿 瓦爾密殿
Vault: 机关宝库 魔金寶庫 魔金宝库
Vaults of Atziri: 阿兹里的秘宝库 阿茲里的秘寶庫
Villa: 魅影别墅 魅影別墅
Volcano: 火山炎域
Waste Pool: 死寂泥沟 死寂泥溝
Wasteland: 荒地
Waterways: 危机水道 危機水道
Whakawairua Tuahu: 禁闭祭坛 禁閉祭壇
Wharf: 毒牙海港
Wraeclast Pantheon: 瓦尔克拉斯神殿 瓦爾克拉斯神殿
"""
# So short a name can also be an ordinary word, such as "广场". It only counts if the words are about a map.
SHORT = 2


@functools.cache
def table() -> dict[str, str]:
    """The English name for each Chinese one."""
    lines = (line.split(": ") for line in NAMES.strip().splitlines())
    return {chinese: name for name, others in lines for chinese in others.split()}


def translated(text: str, short: bool = True) -> str:
    """A text with the English names of maps instead of the Chinese ones, and also of `short` ones."""
    usable = [name for name in table() if short or len(name) > SHORT]
    names = "|".join(map(re.escape, sorted(usable, key=len, reverse=True)))
    return re.sub(names, lambda found: table()[found[0]], text)


def kept(text: str) -> str:
    """A text with the Chinese names instead of those English ones that have small words in them, which are left out of
    other English sentences."""
    for chinese, name in table().items():
        if re.search("of|The|the", name):
            text = re.sub(re.escape(name), chinese, text)
    return text


def like(text: str) -> tuple[str, dict[str, str]]:
    """The longest part of a text that belongs to names of maps, and these names with the English ones. "沙丘" is enough
    for "暮色沙丘"."""
    for size in range(len(text), 1, -1):
        for start in range(len(text) - size + 1):
            part = text[start : start + size]
            if found := {name: table()[name] for name in table() if part in name}:
                return part, found
    return "", {}
