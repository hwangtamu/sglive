# 流放之路副驾驶

你打图，它读游戏日志记账。按住一个键提问，它看一眼游戏画面，用语音回答。

打开 `companion_control` 后，它也能按模型给出的动作行操作鼠标和键盘（走位、放技能、捡东西、点传送门等）。支持 PoE1 国际服的 Mac 客户端，需要 macOS 14 或更新。

## 第一次用

1. **装依赖。** 网关的桌面模式能跑的话，已经齐了。否则在本目录执行：

   ```bash
   python3 -m venv .venv
   .venv/bin/pip install httpx "pydantic>=2.7" pyyaml websockets pillow anthropic opencv-python-headless \
     pyobjc-framework-Cocoa pyobjc-framework-Quartz pyobjc-framework-ScreenCaptureKit
   xcode-select --install   # 麦克风组件第一次用时要编译
   ```

   语音识别用 Voxt 自带的模型：打开过 Voxt 并启用本地识别就行。

2. **自检。** 先开游戏，再执行下面两行，按提示做：

   ```bash
   ./stop.sh                     # 网关会操作电脑，打游戏时不要开着它
   ./start.sh companion check
   ```

   每一项前面是 ✓ 或 ✗，✗ 后面写着原因。

3. **给权限。** 第一次自检会触发系统的权限请求。麦克风在弹窗里点允许；“输入监听”和“屏幕录制”在 系统设置 → 隐私与安全性 里给你用的终端打开。然后**重启终端**，再自检一次。

## 平时用

```bash
./start.sh companion          # 打图前
./start.sh companion report   # 打完对账
./stop.sh                     # 关掉
```

- **提问：** 在游戏里按住右 Option 说话，松开等回答。说话时照常走位、放技能。
- **问“这个”：** 按键时把鼠标停在那件东西上。它会放大看指针周围。
- **让它闭嘴：** 轻按一下。再次按住提问也会打断它。
- **进新图：** 它报“第几张、图名”。这张图以前死过，会多说一句。
- **让它操作：** 直接说“帮我点传送门进下一张图”“捡地上的东西”“喝药”等。模型会返回动作行（`click`、`key`、`hold`、`type` 等），程序执行后重新截图继续，直到它用 `done` 回答；每轮最多 `companion_max_steps` 步。轻按一下键可随时打断。
- **教它记住东西的外形：** 把鼠标停在仓库等物体上，按住键说“记住这个是仓库”（或 “remember this as stash”）。程序会保存指针周围的一块截图，之后每次截图都用模板匹配找出它，画出红框并把中心坐标告诉模型；以后说“打开仓库”它就能自己找到。窗口大小或分辨率改变后需要重新教一次。

可以问：“这个词缀能打吗”“这件值得捡吗”“刷了几张了，平均多久”“上一张死了几次”。

次数和用时由程序从日志里数，模型只负责念。对画面、机制和价格的回答来自模型，可能出错。

## 设置

写进 `sglive.yaml`，重启生效。

| 设置 | 默认 | 说明 |
|---|---|---|
| `companion_key` | `right_option` | 还可以是 `right_control`、`right_shift`、`mouse4`、`mouse5`、`backtick`、`f1` 到 `f12` |
| `companion_character` | 空 | 你的角色名，多个用逗号分开。**组队，或客户端不是英文时要填**，否则死亡数不准 |
| `companion_log` | 自动找 | `Client.txt` 的路径 |
| `companion_apps` | `Path of Exile` | 游戏程序的名字，只有它在最前面时按键才有用 |
| `companion_announce` | `true` | 进新图时报数 |
| `companion_control` | `false` | 设为 `true` 才允许程序发送鼠标键盘事件操作游戏；需要“辅助功能”权限 |
| `companion_max_steps` | `8` | 一次提问里最多“截图→动作”的轮数 |
| `companion_speech` | `true` | 设为 `false` 就只有字幕 |
| `companion_voice` | 自动选中文 | 声音的名字，见 `say -v '?'` |
| `companion_rate` | 系统默认 | 语速，每分钟多少词 |
| `companion_vocabulary` | 常用词 | 总被听错的词加进来，用逗号分开。会替换默认的那些 |
| `status_bar` | `true` | 设为 `false` 就没有字幕 |
| `dump_dir` | 空 | 填一个文件夹，把发给模型的截图留下来 |

## 怎么数图

- 从传送门反复进出同一张图算一张，一小时内有效。
- 用时只算人在图里的时间，不算藏身处。图里的侧区算在这张图里。
- 塑界者、裂界者这类终局 boss，还有夺宝和矿坑，不算图，在 `report` 里单独列出。
- 死亡只算你自己的。
- 中间停 3 小时以上，算下一次上线。

## 出问题时

先看 `logs/companion.log`。

| 现象 | 怎么办 |
|---|---|
| 按住没反应 | 日志里若有“没有理会按键：前台是 …”，把那个名字填进 `companion_apps` |
| 按住时游戏有别的动作，或触发了听写软件 | 换 `companion_key` |
| “没听到声音” | 检查麦克风权限和系统的输入设备 |
| “语音识别出错了” | 重新执行 `./stop.sh` 和 `./start.sh companion`，再看 `logs/voxt_asr.log` |
| 听得到但看不到字幕 | 把游戏的显示模式改成窗口化全屏 |
| 看得到字幕但没有声音 | 系统设置 → 辅助功能 → 朗读内容，下载一个中文声音 |
| 蓝牙耳机里游戏音质变差 | 系统设置 → 声音 → 输入，改用 Mac 自己的麦克风 |
| 它看错了字 | 指着物品再问一次；用 `dump_dir` 看它到底看到了什么 |
| 死亡数比实际多或少 | 填 `companion_character` |

## 数据去哪

- **声音：** 麦克风一直开着（菜单栏有橙色圆点），但只用你按住键时的那段（前后各多留不到半秒），其余马上丢弃。识别在本机完成，不保存录音。
- **画面：** 只截游戏窗口；提问时截一次，执行动作后再截一张继续判断。平时不存图，自检会在 `results/companion/check` 留下一次的截图。截图和问题发给 `sglive.yaml` 里的模型服务，和网关用的是同一个。地址以 `http://` 开头又不在本机时，传输不加密。
- **文字：** 战绩和问答存在本机的 `results/companion/poe1.sqlite3`，日志在 `logs/companion.log`。教它记住的物体截图存在 `results/companion/landmarks/`。

## 还没在真机上验证的

开发环境是 Linux，Mac 的按键、截图、字幕、朗读和麦克风都是用替身测的，日志是按公开的真实格式造的。模型能不能看清 PoE 的小字也没测过。`./start.sh companion check` 就是用来补这一步的。
