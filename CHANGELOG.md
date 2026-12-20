# Changelog

本项目重要功能交付、架构演进、设计迭代与实测验证记录均归档于此，格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。

---

## [Unreleased]

### Changed（周复盘历史记录展示优化）
- **优化「历史练习与微自省」列表信息密度与可读性（[evaluator.py](prototype-py/app/evaluator.py)、[db.py](prototype-py/app/db.py)、[test_support.py](prototype-py/app/test_support.py)、[app.js](prototype-py/app/static/app.js)、[styles.css](prototype-py/app/static/styles.css)、[design.md](./design.md)、[iTALK_MVP_Tech_Architecture.md](./iTALK_MVP_Tech_Architecture.md)）**：
  - **高分维度蓝色高亮**：四维评分中严格 `> 90` 分的维度（如 `气场 92`）使用石板青蓝（`--slate-ink`）加粗文本突出展示，昼/夜双模式自动适配对比度。
  - **单行 AI 总结短标题**：标题统一显示为 `实战模式大类 · AI 总结短语（≤10 字）`（模式大类如 `随机词 / 结构框架 / 先热爱 / 突发词 / 打断控场`），`PRACTICE_SYSTEM_PROMPT` 零额外请求同步生成 `ai_feedback.summary_title`，周报接口自动为旧记录做一次性批量 AI 补全并落库缓存（含规则兜底）；前端采用 `13.5px` 单行省略排版，常规手机宽度可完整单行展示。
  - **亮点与提升项分行排布**：微自省「亮点：」与「下次：」拆分为独立两行展示并弱化前缀标签，提升纵览扫读体验。

### Fixed（OMNI 长音频转写漏句四层兜底与切片防退化）
- **定位并修复 90s 长音频偶发漏转导致双切片退化为完整录音的问题（[audio_dsp.py](prototype-py/app/audio_dsp.py)、[ai_clients.py](prototype-py/app/ai_clients.py)、[evaluator.py](prototype-py/app/evaluator.py)、[app.js](prototype-py/app/static/app.js)）**：
  - 排查沙盒实录 `8d3607ae`（`89.9s` / 有效发声 `52.3s` / 51 段人声）：`qwen3.8-omni-flash` 兜底转写在捆绑“逐字转写 + 估算时间戳 + 声音诊断”且 `max_tokens=2200` 时仅返回 1 句（32 字 / `36 字/分`），导致单句映射为整段 `[3.66s, 89.8s]` 且高光/优化双双导出 86.4s 完整音频。
  - **层 1（减负 + 扩容）**：移除 OMNI 兜底 Prompt 的时间戳估算要求（由本地 VAD 负责精准对齐），`max_tokens` 提至 `4096`，记录 `finish_reason` 与 `usage`。
  - **层 2（多信号完整性校验门）**：新增 `check_asr_completeness()`，基于纯有效发声时长 `effective_speech_ms` 拦截输出截断、空文本、中/英过低语速覆盖率（中文 `<105 字/分` / 英文 `<65 WPM`）及 `>=25s` 单句塌缩。
  - **层 3（VAD 分段并发重试）**：新增 `split_wav_on_pauses()` 与 `transcribe_wav_chunked_omni()`，命中校验门时按真实停顿谷底切为 `2~4` 段并发纯转写并择优合并；双失败时标记 `asr_quality_warning: true` 并在反馈页展示温和提醒卡片。
  - **层 4（切片硬护栏）**：新增 `_guard_degraded_slice_bounds()`，杜绝单句塌缩或异常超长段导出两段相同的完整录音。

### Added（v3.4 原创极简轮廓风 28 枚分级成就徽章与绕口令 3 阶竞速成就）
- **全部 28 枚成就图标统一重构为极简轮廓与负空间剪影矢量 SVG（`prototype-py/app/static/assets/achievements/*.svg`、[app.js](prototype-py/app/static/app.js)、[styles.css](prototype-py/app/static/styles.css)、[design.md](./design.md)）**：
  - 参考 Duolingo 3D 倒角五边形盾牌结构与极简流体轮廓/负空间剪影风格，重新设计并生成全部 **28 枚纯矢量 SVG 徽章**（单枚约 `3.4–5 KB`，昼/夜双模式无损锐利、零白边）。
  - **严格按难度梯度设色（`T1 绿 → T2 蓝 → T3 金 → T4 紫`）**：直接复用 `design.md` 四大暖调色系——`T1 入门` 鼠尾草绿（4 枚）、`T2 进阶` 石板青蓝（10 枚）、`T3 精通` 暖赭鎏金（9 枚）、`T4 传奇` 皇家绛紫配暖金星芒（5 枚），并同步联动底部数字徽标与成就树阶位标签色彩。
  - **吉祥物克制点缀 + 23 枚独立意象图腾**：5 枚标志性里程碑保留极简小狐狸负空间剪影（`初次开口`、`初阶跃升`、`双周铁人`、`绕口令大师`、`即席宗师`），其余 23 枚采用与成就内容一一匹配的极简轮廓图腾（箭矢靶心、单线萌芽、流体火焰、双翼徽记、净水露珠、鸣唱青鸟、月桂奖杯、八芒罗盘、指挥棒、羽翼秒表、六棱紫晶等）。
  - 全面升级「我的」Tab 横向成就滑块、「周复盘」Tab 无框 3×2 徽章网格、成就树底部抽屉（28 节点纵向树链）及即时解锁庆祝弹窗（未解锁态采用低饱和暖石单色剪影 + 统一右上角锁标）。
- **新增「绕口令能手 / 高手 / 大师」3 阶竞速系列成就（[db.py](prototype-py/app/db.py)、[evaluator.py](prototype-py/app/evaluator.py)、[iTALK_Achievement_System_Design.md](./iTALK_Achievement_System_Design.md)）**：
  - 挂入 `实战图鉴（arena）` 分支（全站成就由 25 项扩充至 **28 项**）：`绕口令能手`（T2 进阶 · `≤10s`）、`绕口令高手`（T3 精通 · `≤7s`）、`绕口令大师`（T4 传奇 · `≤5s`），均要求单次 `M02` 绕口令连读 `≥3` 遍且咬字准确率 `≥99%`。
  - `evaluator.py` 升级 `M02` 评分逻辑：支持 `100%` 满分咬字准确率并以 VAD 首尾有效发声跨度 `speech_span_s` 计量真实 3 遍连读耗时（剔除按键前后静默、保留句间真实换气间隙）；达标后即时写入 `profiles.best_twister_3rep_s`（自动幂等迁移）并立即触发成就解锁与热身庆祝链路；未解锁时按 `target / best_s` 展示倒向竞速进度条。

### Added（v3.3 「我的」设置、20 条中英绕口令、25 项 Duolingo 成就树与三份核心设计文档）
- **「我的」Tab 优化与平铺单选设置（[app.js](prototype-py/app/static/app.js)、[styles.css](prototype-py/app/static/styles.css)、[db.py](prototype-py/app/db.py)、[main.py](prototype-py/app/main.py)）**：
  - 顶栏左上角统一为品牌声波图标 + `即席`（与其他 Tab 风格一致），去除多余底边线，右侧保持仅展示紫水晶余额。
  - 文案简化：`我的道具 → 道具`、`成长成就 → 成就`。
  - 新增「设置」区：提供 **外观（浅色 / 深色 / 系统）** 与 **练习语言（中文 / 随机 / 英文）** 两组平铺 3D 单选按钮（每组仅允许一个点亮）；`profiles` 表自动增量迁移新增 `practice_language` 字段，新增 `POST /api/profile/settings` 持久化并实时对齐当日中/英/随机练习组合（不消耗「换一换」次数）。
- **绕口令与双语题库扩充（[curriculum.py](prototype-py/app/curriculum.py)、[evaluator.py](prototype-py/app/evaluator.py)）**：
  - `M02` 绕口令扩充至 **20 条**：包含 **10 条经典中文绕口令**（含“黑化肥发灰，灰化肥发黑。黑化肥发灰会挥发，灰化肥会挥发发黑。”以及扁担板凳、红粉凤凰、刘奶奶买牛奶、石狮涩柿、隔窗撕纸、调到敌岛打特盗等）与 **10 条流传广泛的英文绕口令**（Peter Piper、She Sells Seashells、Woodchuck、Betty Botter、Red Lorry Yellow Lorry、Irish Wristwatch、Unique New York、Fuzzy Wuzzy、Susie's Shoeshine Shop、Sixth Sick Sheikh），并配齐其余热身与实战科目的英文题库；热身舞台支持动态连读圆点与长文本字号自适应。
- **Duolingo 风格 25 项成就树（[db.py](prototype-py/app/db.py)、[app.js](prototype-py/app/static/app.js)、[iTALK_Achievement_System_Design.md](./iTALK_Achievement_System_Design.md)）**：
  - 成就总数由 5 项扩充至 **5 大分支 × 5 节点 = 25 项**（习惯连胜 / 气场流畅 / 巅峰表现 / 实战图鉴 / 自省精进），含 `T1 入门` ~ `T4 传奇` 四阶梯度、实时进度条（`progress_current / progress_target / progress_pct`）与完整历史聚合判定；前端新增可按分支筛选的纵向树链成就抽屉（「我的」与「周复盘」均可唤起）。
- **新增三份核心系统设计文档（SSOT）**：
  - [iTALK_Achievement_System_Design.md](./iTALK_Achievement_System_Design.md) — 25 项 Duolingo 风格成就树设计文档；
  - [iTALK_Scoring_XP_Level_Design.md](./iTALK_Scoring_XP_Level_Design.md) — 练习评分、三维经验值与即席能力值等级系统设计文档；
  - [iTALK_Economy_Items_Energy_Design.md](./iTALK_Economy_Items_Energy_Design.md) — 道具、紫水晶与能量值经济系统设计文档。

### Changed（反馈页去示范 TTS 与全站文案精简）
- **暂下线反馈页优化示范 TTS 播报（[app.js](prototype-py/app/static/app.js)、[design.md](./design.md)）**：移除「唯一优化切片」中的「听示范」浏览器 TTS 按钮与朗读逻辑，仅保留清晰易读的「优化示范逐字稿」（待后续引入高质量 TTS 模型后再恢复）；M19 实战语音打断与英文作答的英文逐字稿示范保留优化。
- **首页与弹窗文案精简（[app.js](prototype-py/app/static/app.js)）**：
  - 首页路径第 3 步文案 `双片段自省 → 切片自省`；
  - 能量不足时隐藏首页主按钮下方长提示文案（`开始 3 分钟练习需 5 点能量…`），保持主页简洁；
  - 补充能量底部弹窗移除顶部红色告警框与「每次点击开始 3 分钟练习即消耗 5 点能量；」，仅保留核心标题、图示、当前能量与 24:00 充满、`紫水晶可 1:1 兑换能量值。`、步进器与操作按钮。

### Added（v3.2 「我的」Tab、顶部三属性状态栏、卡通图标与道具经济体系）
- **常驻无边框顶部状态栏与原创卡通 SVG 图标（[app.js](prototype-py/app/static/app.js)、[styles.css](prototype-py/app/static/styles.css)、[design.md](./design.md)）**：
  - 参照 Duolingo 视觉节奏与 `design.md` 暖色克制基调，原创设计 4+1 套多层扁平 cel-shaded 卡通矢量图标：**即席能力值**（翡翠声波皇冠徽章）、**能量值**（暖珊瑚红 3D 闪电电池，支持满格/余量/耗尽三态）、**免断签盾牌**（冰蓝纹章盾 + 暖金火花）、**紫水晶**（六面切割双晶簇）与多层**连胜火焰**。
  - 在「今日 / 周复盘」顶栏常驻展示三大属性：**即席能力值**（三项表达能力均值，保留 1 位小数）、**Streak 连胜天数**与**能量值**（`5/5`）；进入「我的」Tab 时顶栏切换为仅展示标题「我的」与紫水晶余额，隐藏其他全部图标。
- **底部 3-Tab 导航与「我的」页面（绛紫 Amethyst 单主色）**：
  - 底部导航扩展为「今日 / 周复盘 / 我的」3-Tab；「我的」页采用与昼/夜暖色基调统一的绛紫 Amethyst 主色，包含紫水晶与整数进阶奖励进度横幅、**「我的道具」横向可滑动卡片区**（免断签盾牌 `xN`、能量值 `X/5`、紫水晶 `xN`）与**「成长成就」横向可滑动徽章区**。
  - 点击道具唤起 Duolingo 风格**底部购买弹窗**（支持能量值 `1:1` 数量步进兑换与免断签盾牌 `5` 紫水晶购入、上限校验与「暂不需要」关闭）。
- **道具与能量值后端闭环（[db.py](prototype-py/app/db.py)、[main.py](prototype-py/app/main.py)、[evaluator.py](prototype-py/app/evaluator.py)）**：
  - `profiles` 表自动增量迁移新增 `amethysts`、`energy`、`energy_reset_date`、`ability_reward_level`、`streak_protected_date` 字段。
  - **能量值规则**：默认 `5/5`，每日 `24:00` 自动充满 1 次；点击开始 3 分钟练习通过 `POST /api/practice/start` 立即扣除 `5` 点能量（不论是否完成），能量不足时拦截开练并弹出补充引导。
  - **紫水晶与免断签盾牌规则**：开局默认赠送 `5` 枚紫水晶与 `1` 个免断签盾牌；每次即席能力值整数上升自动奖励 `+5` 枚紫水晶（并在热身/闭环奖励弹窗内高亮提示）；免断签盾牌最多持有 `2` 个，遗漏打卡日自动扣减守护连胜；新增 `POST /api/shop/purchase` 统一处理道具兑换校验。
  - 外挂测试台（[test-mode.js](prototype-py/app/static/test-mode.js)）同步支持「我的」视图追踪、能力/能量/紫水晶展示及原子化沙盒经济调试（`POST /api/test/profile-tune`：能量清零/充满、`+5` 紫水晶、盾牌归零、能力 `+0.5` 阶触发升阶奖励，遇未重启旧服务 `404` 给出明确提示）。
- **视觉与交互精修**：
  - 「我的」页道具与成就横向滑块移除负左边距与强吸附，与顶部「能力进阶奖励」横幅严格左对齐且右侧露头提示滑动；补齐桌面端鼠标按住拖拽横滑（防误触弹窗）与边界感知滚轮横滑。
  - 精简顶部能力进阶横幅文案（仅保留 `当前值 → 目标整数` 与 `+5 紫水晶`），移除道具卡底行小字与成就卡下方描述文案，保持清爽视觉节奏。
- **验证**：新增 `test_economy_energy_amethysts_shields_and_migration` 全面覆盖开局赠送、能力值整数升阶发水晶、开练扣能量与 409 拦截、24:00 跨日充满、商城 1:1 能量与 5 水晶盾牌购买上限、多日自动免断签、旧库迁移及测试模式原子调参，全套 pytest `12/12` 通过，并在真实浏览器完成亮/暗双模式像素级左对齐、鼠标拖拽横滑与测试模式全功能实测（`0` 控制台报错、`0` 失败请求）。

### Added（外挂式测试模式 Test Mode）
- **100% 保持用户版 UI 交互一致的外挂测试台（[test-mode.js](prototype-py/app/static/test-mode.js)、[test-mode.css](prototype-py/app/static/test-mode.css)）**：
  - 严格挂载于 `.phone-shell` 外部（桌面端并排展示、支持一键收起为浮标与窄屏抽屉），用户版界面 DOM/样式/交互零入侵，支持通过 `/test`、`/?test=1`、环境变量 `ITALK_TEST_MODE=1`、快捷键 `Ctrl+Shift+T` 或点击首页标题 5 次快速开启/退出。
  - **全量模式与随机项浏览器（`GET /api/test/catalog`、`POST /api/test/build-combo`）**：支持任选 3 项 30s 热身（`M01` 全部 12 张闪卡勾选/置顶首张/自定义切换间隔、`M24` 全部 2 组短句预览、`M02` 全部 3 条绕口令 + 中英自定义绕口令）与 5 项 90s 实战（`M06` / `M07` / `M09` / `M10` / `M19` 全部题库，支持自定义盲盒词、M10 突发词与 5s 快测触发时间、M19 插话人/文案/触发时间及每日贴士库），支持「应用到首页（完整串行）」「直达热身」「直达实战」。
  - **免麦实测与零 API 状态快览（[test_support.py](prototype-py/app/test_support.py)）**：支持本地任意浏览器可解码音频（`.wav/.mp3/.m4a/.webm/.ogg`）前端自动重采样 16kHz WAV 后走真实用户版评估接口；提供 `POST /api/test/synthesize-speech` 按当前所选题目一键合成中/英文语音（支持句间精确静音插顿）并直提真实后端管线；提供 `POST /api/test/mock-preview` 零模型消耗秒验热身弹窗、红牌/纯净反馈页、XP/金色成就弹窗与麦克风异常卡。
  - **实时诊断检视器与沙盒隔离（`X-iTALK-User-Id`）**：内置模型配置状态、EWMA 耗时校准对比、声学 DSP 物理量与逐句音文对齐明细表（标注高光/优化/红牌句与切片吸附边界）及完整响应 JSON 复制；默认隔离在 `test-sandbox-user` 测试沙盒，提供 5 套一键场景预设（含 `streak_2_ready`、`streak_6_ready`、`weekly_rich`）与换一换重置工具，零污染正式本地数据。
  - 新增 3 组测试模式端到端自动化用例（完整题库与自定义负载、沙盒隔离与预设重置、语音合成停顿检测与零 API 预览），总测试套件 `11/11` 通过，并完成真实浏览器全路径验收（0 控制台报错、0 网络失败请求）。

### Changed（EdgeOne Makers 音频管线去 `ffmpeg` 与音文自适应切片）
- **端到端去 `ffmpeg` 纯 `wave` 架构（为 `italk.junnianzheng.cc` 部署就绪）**：
  - 前端新增 [pcm-recorder-worklet.js](prototype-py/app/static/pcm-recorder-worklet.js) 与 Web Audio PCM 采集管线（`AudioWorklet` + `ScriptProcessor` 兜底 + `OfflineAudioContext` 抗混叠重采样），浏览器直接产出 `16kHz / 16-bit / Mono` 标准 PCM WAV（30s ≈ `960 KB`、90s ≈ `2.88 MB`，远低于 EdgeOne Makers Cloud Functions `6 MB` 请求体上限）。
  - 后端 [audio_dsp.py](prototype-py/app/audio_dsp.py) 彻底移除 `ffmpeg` 二进制依赖，改用 Python 标准库 `wave` + `numpy` 完成任意位深/采样率 PCM WAV 归一化与毫秒级帧精确裁剪（内置 `15ms` 淡入淡出防爆音），直接输出跨端原生可播 `.wav` 切片。
- **自适应时长切片 + 音文精准对齐（[evaluator.py](prototype-py/app/evaluator.py)、[ai_clients.py](prototype-py/app/ai_clients.py)）**：
  - 取消原先强制拉齐 4~11s 的固定裁剪窗口，切片时长改为完全跟随所选完整语义句自然伸缩（`_select_adaptive_sentence_span()` 保证句号连续、仅在极短碎片 `< 2.2s` 或超长 `> 16s` 时按整句微调，并同步更新音频与展示文本）。
  - 升级 `split_and_align_sentences()`：使用中英双语音节时长权重映射至**去除句间停顿后的纯有效语音时间轴**，结合 `qwen3.8-omni-flash` 校验后的粗时间戳与真实 VAD 停顿谷底（`pause_gaps >= 180ms`）做单调吸附，并在左右边界增加邻句防串音保护（`prev_end_ms / next_start_ms`）。
  - 反馈页「唯一优化切片」同步展示高亮填充词的原话转录，方便对照音频回听。

### Changed（UI v3.0 单主色克制重塑）
- **设计系统升级至 `v3.0`（[design.md](./design.md)）**：保留 `junnianzheng.cc` 暖象牙白/深炭墨/陶土赤褐同源基调，参考 Duolingo 页面视觉克制语言重构全站配色与版面细节：
  - **单页唯一主色（90/9/1）**：通过 `#app-shell[data-view]` 动态注入页面主色——`今日 / 30s 热身 / 90s 实战` 统一使用陶土赤褐，`表达反馈` 使用鼠尾草绿，`本周复盘` 使用石板青蓝；暖赭金与朱砂红严格收敛为 `< 2%` 语义微点缀（已点亮连胜火焰、`+XP`、突发词/插话警示、填充词微高亮、预先道歉红牌与里程碑解锁弹窗）。
  - **顶栏与图标零边框**：移除顶部品牌标、连胜/盾牌 HUD、课程页返回按钮、倒计时读数、进度条轨道以及「换一换」「听示范」「更新」等行内操作的所有冗余边框与胶囊底框（保留 `>= 44×44px` 触控热区）。
  - **开放画布与触感细节**：用实色单元横幅（首页）、全宽 Hero 顶栏（周复盘）+ `1px` 细分割线替代多层卡片嵌套；主按钮、3D 圆形路径节点与无边框里程碑徽章改用无抖动 `box-shadow` 3D 底边；底部 2-Tab 导航改为纯平实色底配圆角矩形激活框；移除废弃的 `v2.0` 练功房样式规则。
  - **深浅色与无障碍增强**：补齐 `<meta name="color-scheme" content="light dark">`、CSS `color-scheme` 与 `accent-color`（原生 `<audio>` 控件与滚动条自动适配昼夜模式），新增 `@media (prefers-contrast: more)`、`@media (forced-colors: active)` 兜底与弹窗容器自动聚焦，并将全套文字与主色组合校准至 WCAG AA 对比度（`>= 4.59:1`）；同时修复周复盘 7 天打卡条在东八区因 `toISOString()` 导致的“今日”星期偏移 1 天问题，并将麦克风权限提示文案调整为跨平台通用路径。
  - **Figma 同步状态**：已在 `PkdHtlqxR0W29XvOcP9EkQ` 新增 `MVP Mobile UI v3.0`（`8:36`）页面并写入 `iTALK Tokens v3 · Light / Dark` 变量集合、3 组本地组件、12 张双模式画框与 4 张弹窗（`MVP Mobile UI v1` 与旧变量保持原样归档）；因 Starter 计划 MCP 调用限额，最后 1 次渲染收尾（清除嵌套 Auto Layout 默认白底、关闭容器裁切与修复能量环开弧）待额度恢复或升级后补跑。

### Changed（UI v2.1 串行学习流与激励闭环）
- **纯串行 Duolingo 学习路径（[design.md](./design.md)、[iTALK_MVP.md](./iTALK_MVP.md)）**：底部导航收拢为「今日 / 周复盘」2-Tab（移除自由练功房 Tab 与文件上传入口）；30 秒热身移除模式切换与跳过入口，完成后自动隐藏下方录音卡片；90 秒实战移除「换一题」按钮，聚焦当日既定闭环。
- **阶段奖励与 MVP 成就里程碑弹窗**：
  - 30 秒热身结束后立即发放阶段 XP 并弹出 Duolingo 风格激励弹窗（评分 + `+XP` + 一键进入 90 秒实战）。
  - 90 秒实战 + 微自省完成后弹出三维能力经验增长确认弹窗；若达成 `初次开口`、`气场全开`、`高光时刻`、`三日连胜`、`七日习惯养成` 等新里程碑，继续弹出成就解锁弹窗并在周复盘展示徽章墙（后续完整成就系统规划已记录于 [iTALK_MVP.md](./iTALK_MVP.md)）。
- **等待环自校准秒级倒计时**：新增 `analysis_timings` 遥测表与基于引擎先验 + 贝叶斯阻尼 EWMA 的端到端耗时预估模型（`get_latency_model()`），在等待旋转圆环正中央展示动态校准后的秒级倒计时。

### Changed（UI v2.0 视觉重塑）
- **设计系统升级至 v2.0.1（[design.md](./design.md)）**：融合 Duolingo 图标驱动、进度顶栏与 3D 触感交互，以及个人网站（`junnianzheng.cc`）暖象牙白/深炭墨/陶土赤褐三色基调、系统无衬线排印与自动跟随网站/系统主题（`?theme=` / `morning_mist_theme` / `prefers-color-scheme`，移除手动切换按钮）。
- **首页交互与视觉细节打磨**：修复能量环内嵌图标样式冲突与三步路径连线穿底问题；新增每日限 1 次「换一换」按钮（`POST /api/daily-combo/reroll` + `daily_combo_overrides` 表）随机切换 30s 热身与 90s 实战科目；支持隐藏/显示每日表达贴士。
- **全面去技术化与去内部编号**：移除首页 AI 引擎状态卡片、加载遮罩与转写区的底层模型/算法术语，以及全站所有 `M01`–`M28` 内部编号；新增统一线性 SVG 图标库与首页 3 节点任务路径，让练习者更专注于表达本身。

### Fixed
- 麦克风 `Permission denied` 不再只显示英文 Toast：改为持久中文权限引导卡，支持重试、在独立浏览器打开及上传音频降级；覆盖设备缺失/占用，并确保初始化失败时释放音频流。

### Changed（本地运行）
- `uv.lock` 使用阿里云 PyPI 镜像，README 补充国内镜像安装及 Windows 复用本机 `ffmpeg` 的启动方式。

### Verified
- 2026-12-20（ASR 四层兜底）在 Windows / Python 3.11.8 环境运行完整端到端测试套件（`tests/test_mvp_e2e.py`），**`15 passed`**（新增 `test_asr_completeness_chunked_retry_and_slice_guard`，覆盖停顿分段、完整性校验门、分段并发重试合并与双失败切片护栏）；并对真实 86s 录音 `hi_1087aea887.wav` 完成隔离端到端回放：**`reasoning_tokens` 由 `1257` 降至 `271`（-78%）**，`completion_tokens` 仅 `711/4096`，一次完整转写 `282 字` / `6 句` / `296 字/分`，评分由 `{结构 30, 气场 58}` 恢复为 `{流畅 82, 结构 84, 气场 82, 活力 76}`，双切片分离为 `32.8s / 10.4s`。
- 2026-12-20（v3.4 极简轮廓分级 SVG 徽章改版）在 Windows / Python 3.11.8 环境运行完整端到端测试套件（`tests/test_mvp_e2e.py`），**`14 passed`**（严格校验全部 28 枚 `.svg` 资产与 `T1 绿 / T2 蓝 / T3 金 / T4 紫` 色板映射）；并在真实浏览器完成亮/暗双模式验收（「我的」成就横滑、「周复盘」无框 3×2 徽章网格、28 节点成就树抽屉「全部 (28)」与「实战图鉴」分支，**28/28 SVG 加载成功、0 控制台报错、0 失败请求**）。
- 2026-12-20（v3.4 初版）在 Windows / Python 3.11.8 环境运行完整端到端测试套件（`tests/test_mvp_e2e.py`），**`14 passed`**（新增 `test_twister_speed_achievements_and_icon_assets` 覆盖全部 28 枚透明 PNG 静态资源校验、2 遍/<99% 拒绝、12s 倒向进度条、10s/7s/5s 逐阶与单次越阶不卡关解锁及幂等性）；并在真实浏览器完成亮/暗双模式全量验收（「我的」成就横滑、「周复盘」无框 3×2 徽章网格、28 节点成就树抽屉「实战图鉴」分支与「金色成就弹窗」预览，**28/28 徽章图片加载成功、0 控制台报错**）。
- 2026-12-20（v3.3）在 Windows / Python 3.11.8 环境运行完整端到端测试套件（`tests/test_mvp_e2e.py`），**`13 passed`**（新增 `test_settings_language_and_25_achievement_tree` 覆盖练习语言设置接口、双语组合切换、20 条中英绕口令与 5 大分支 25 项成就树全量聚合及幂等性验证）；并在真实浏览器完成主页「切片自省」与低能量去文案、精简版补充能量弹窗、「我的」顶栏/标题/外观与练习语言平铺单选、25 项成就树抽屉筛选、反馈页去 TTS 按钮及 20 条绕口令题库实测（**0 控制台报错、0 失败请求**）。
- 2026-12-19（v3.2）在 Windows / Python 3.11.8 环境运行完整端到端测试套件（`tests/test_mvp_e2e.py`），**`12 passed`**（在原有 11 项基础上新增 `test_economy_energy_amethysts_shields_and_migration`，覆盖旧库增量迁移、开局赠送、即席能力值整数升阶 +5 紫水晶、开练立即扣能量与 409 拦截、24:00 跨日充满、商城 1:1 能量与 5 水晶盾牌购买上限、多日自动免断签与测试台原子调参）；并在真实浏览器完成亮/暗双模式像素级左对齐、桌面鼠标拖拽横滑、底部购买弹窗与测试模式全控件验收（**0 控制台报错、0 失败请求**）。
- 2026-12-19 在 Windows / Python 3.11.8 环境运行完整端到端测试套件（`tests/test_mvp_e2e.py`），**`11 passed`**（含中/英文真实语音闭环、去 `ffmpeg` 纯 `wave` 重采样与音文停顿谷底对齐、测试模式完整题库/沙盒隔离/语音合成停顿/零 API 预览验证）；并在真实浏览器完成正常模式与测试模式全路径验收（`/test` 跳转、亮/暗主题切换、M01/M02/M10 选词与串行、红牌反馈与弹窗预览、音文对齐表检视、沙盒注入/清空、收起浮标重展开与退出恢复），**0 控制台报错、0 网络失败请求**。
- 2026-12-03 在 Windows / Python 3.11.8 环境运行 `uv run pytest -v -s tests/test_mvp_e2e.py`，`5 passed`（含中英文真实语音、OMNI 转写、TEXT 结构化反馈、MP3 切片、自省与周报）。
- 前端 JavaScript 语法检查通过；以 Node 模拟 `NotAllowedError` 与授权恢复，验证权限引导卡和重试状态正确。Windows 当前用户及系统级麦克风隐私开关实测均为 `Allow`；物理设备收音仍需用户授权后实测。

### Planned（阶段二）
- 接入 StepFun `ASR_API_KEY`（`stepaudio-2.5-asr`），将端到端语音分析延迟压缩至 3~6s。
- 迁移前端与云函数至腾讯云 EdgeOne Pages + Supabase，开展种子用户 7 日留存验证。

---

## [0.1.2] - 2026-12-03

### Added
- **项目文档维护机制**：新增 [README.md](./README.md)（项目总览与 SSOT 文档索引）、[AGENTS.md](./AGENTS.md)（Docs-as-Code 变更触发矩阵与提交前检查清单）及本 [CHANGELOG.md](./CHANGELOG.md)。

### Changed
- 同步更新 [iTALK_MVP_Tech_Architecture.md](./iTALK_MVP_Tech_Architecture.md)、[design.md](./design.md)（升至 `v1.1`）与 [iTALK_MVP.md](./iTALK_MVP.md)，全面对齐双语能力、实测数据与标准文档元信息头。

---

## [0.1.1] - 2026-12-03

### Added
- **中英文双语口语规则适配**（`b6f5bf2`）：
  - `evaluator.py` 扩展英文高频填充词词典（`you know`、`I mean`、`kind of`、`sort of`、`actually`、`basically`、`er`）与英文开场预先道歉规则（`sorry`、`apologize`、`nervous`、`didn't prepare` 等）。
  - 新增 `detect_speech_language()`，实现中文 `字/分 (CPM)` 与英文 `词/分 (WPM)` 语速自动分流与声音活力基准分校准。
  - M02 绕口令清晰度升级为中英双语分词对齐（`_tokenize_for_twister`），实测英文绕口令准确率由兜底 `85% / 1 遍` 修正为 `99% / 2 遍`。
  - 新增英文规则单测与真实英文语音（`Microsoft Zira Desktop`）端到端测试（`test_english_rules_bilingual`、`test_english_live_api_loop`），实测 `qwen3.8-omni-flash` 英文逐词准确率 100%、填充词保留率 100%。

### Fixed
- 修复 `db.py` 中 SQLite 连接在退出上下文后未显式 `close()` 导致的 Windows 临时目录清理文件占用问题。
- 前端 [app.js](./prototype-py/app/static/app.js) 同步支持 `WPM/CPM` 动态单位展示与新增英文填充词高亮。

---

## [0.1.0] - 2026-12-03

### Added
- **阶段一本地全功能原型**（`e82045a`）：
  - 实测 `.env` 与 [model_selection.py](./model_selection.py) 模型可用性，建立 `stepaudio-2.5-asr` / `qwen3.8-omni-flash` 双通道 `ASRAdapter` 与 `deepseek-v4.1-flash` JSON 结构化评估管线。
  - 完成 Figma 第一版移动端 UI 设计（[iTALK — Mobile MVP UI v1](https://www.figma.com/design/PkdHtlqxR0W29XvOcP9EkQ)，含 `iTALK Tokens` 与 5 大核心页面）及设计规范 [design.md](./design.md)。
  - 搭建 `prototype-py/` 全栈本地原型（FastAPI + SQLite + `ffmpeg` + YIN CMNDF 基频 `F0` + VAD 静音谷底裁剪 + Mobile-First Web UI），完整打通 3 项 30s 破冰（M01/M24/M02）、5 项 90s 实战（M06/M07/M09/M10/M19）、4 维仪表盘、气场红牌、双段可播放 MP3 切片、20s 微自省与周度 5 分钟成长对比卡。
  - 完成自动化测试与真实浏览器 7 步全链路验收（0 控制台报错）。

### Changed
- 更新 [iTALK_MVP_Tech_Architecture.md](./iTALK_MVP_Tech_Architecture.md) 对齐最新三段式模型配置与实测工程护栏。
- 前端移除国内易阻塞加载的 Google Fonts 外链，固定 412px 手机壳容器内部滚动，使底部 Tab 导航始终固定可见。
