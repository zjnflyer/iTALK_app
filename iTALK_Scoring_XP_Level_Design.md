# 即席（iTALK）练习评分、经验值与等级系统设计文档

> **文档角色**：评分、XP 与能力等级体系单一事实源（SSOT） | **最后更新**：`2026-12-20` | **对应实现**：`audio_dsp.py` / `evaluator.py` / `db.py`  
> **关联文档**：[项目总览](./README.md) | [MVP 产品文档](./iTALK_MVP.md) | [成就树系统](./iTALK_Achievement_System_Design.md) | [道具与能量经济系统](./iTALK_Economy_Items_Energy_Design.md) | [技术架构文档](./iTALK_MVP_Tech_Architecture.md)

---

## 1. 系统设计理念与核心链路

即席（iTALK）的评估与成长系统围绕 **“绝不做背稿打分”** 的产品红线构建，将每一次 3 分钟练习转化为可感知、可量化、正向激励的长期能力增长：

- **客观声学锚定 + AI 语义评审**：先用本地确定性声学 DSP（`audio_dsp.py`）和双语口语规则（`evaluator.py`）锁定物理真值（填充词、有效停顿、净语速、基频起伏、开场预先道歉），再交由多模态与文本大模型做结构与感染力评估，避免“大模型凭感觉打分”。
- **双阶段即时反馈**：30 秒热身结束立即结算单项入门 XP（给即时爽感）；90 秒实战结束后结算三维核心 XP 并推进三维能力等级与 **即席能力值（Impromptu Ability Score）**。
- **成长直连经济激励**：即席能力值每跃升 1 个整数阶位（如 `1.x → 2.0`），自动触发 `+5` 枚紫水晶奖励，驱动下一轮循环。

```mermaid
flowchart LR
    subgraph S1["阶段一：30s 破冰热身"]
        W["M01 / M24 / M02 录音"] --> WScore["热身单项评分 (68~99)"]
        WScore --> WXP["即时热身 XP (+5 ~ +10)"]
    end

    subgraph S2["阶段二：90s 即兴实战"]
        P["16kHz Mono WAV"] --> DSP["本地声学 DSP + 双语规则\n(填充词 / 停顿 / 语速 / F0 / 预先道歉)"]
        P --> OMNI["qwen3.8-omni-flash\n(保真转写 + 听觉活力分)"]
        DSP --> TEXT["deepseek-v4.1-flash\n(结构 / 气场 / 四维综合评定)"]
        OMNI --> TEXT
        TEXT --> Four["四维实战评分 (30~99)\n流畅度 · 结构分 · 气场稳健 · 声音活力"]
        Four --> PXP["实战三维 XP 映射\n(+8~+26 / 维，含题型专项 +6)"]
    end

    subgraph S3["阶段三：三维等级与综合能力值"]
        WXP --> Radar["三维累计 XP\n临场敏捷 / 逻辑结构 / 控场稳健"]
        PXP --> Radar
        Radar --> DimLv["单维等级 Lv = floor(xp/100)+1\n连续等级 = 1.0 + xp/100"]
        DimLv --> AbScore["即席能力值\nround(三项连续等级均值, 1)"]
        AbScore -->|"整数部分 +1"| Gem["自动获赠 +5 紫水晶"]
    end
```

---

## 2. 练习评分体系（Scoring System）

### 2.1 30 秒破冰热身评分（`evaluator.evaluate_warmup`）

热身阶段追求**降低开口门槛与激活临场状态**，三类科目均采用确定性公式计分，并在高下限内以正向激励为主：

| 热身科目 | 核心测量指标 | 真实评分公式（`evaluator.py`） | 分值区间 | 关键判定细节 |
| :--- | :--- | :--- | :-: | :--- |
| **指物乱叫 (`M01`)** | 闪卡平均反应延迟 `avg_latency_ms`、命中原词禁词数 `forbidden_hits` | `clamp(96 - max(0, (avg_latency_ms - 650) // 40) - len(forbidden_hits) * 5, 72, 98)` | `72 ~ 98` | 基于本地 VAD 首个有效发声段相对每张闪卡弹出戳计算反应延迟；中英双语不区分大小写匹配禁词 |
| **“落地收尾”朗读 (`M24`)** | 句尾清晰长停顿次数 `long_pauses`（静音段 `≥ 650ms`）、口语填充词数 `filler_cnt` | `clamp(76 + len(long_pauses) * 6 - filler_cnt * 5, 68, 99)` | `68 ~ 99` | 以本地 VAD 静音段为主判定依据，同步经保真转写核查是否做到零填充词 |
| **绕口令开嗓聚焦 (`M02`)** | 双语分词编辑距离准确率 `accuracy`、估算连读遍数 `reps` | `max(75, round(accuracy * 100))`（其中 `accuracy = clamp(1 - edit_dist / len(expected), 0.55, 0.99)`） | `75 ~ 99` | 中文按单字、英文按小写单词分词（`_tokenize_for_twister`），支持 10 条中文 + 10 条英文绕口令 |

---

### 2.2 90 秒即兴实战四维评分（`evaluator.evaluate_practice`）

90 秒即兴实战围绕 **流畅度、结构分、气场稳健、声音活力** 四个核心维度评分，所有输出分数经 `_clamp_score()` 统一钳位至 **`[30, 99]`**。

#### 1. 确定性声学与双语规则层（基准锚点）

在调用文本评审 LLM 之前，后端先基于物理波形与逐字保真转写算出两项客观基准分与一项红牌初筛：

- **双语语种自动识别（`detect_speech_language`）**：
  - 英文词数 `≥ 6` 且汉字数 `≤ max(2, 0.15 × 英文词数)` → 判定为英文（`en`），语速单位切换为 **`词/分 (WPM)`**；
  - 其余情况按中文（`zh`）或中英混合（`mixed`）处理，语速单位为 **`字/分 (CPM)`**。
- **流畅度确定性基准分（`rule_fluency`）**：
  $$\text{rule\_fluency} = \text{clamp}\Big(92 - 4 \times N_{\text{fillers}} - P_{\text{low\_pause}} + B_{\text{good\_pause}},\; 45,\; 96\Big)$$
  - $N_{\text{fillers}}$：命中中英文 18 类口语填充词（`那个/然后/就是/其实/怎么说/嗯/呃/啊` 及 `um/uh/er/like/you know/I mean/kind of/sort of/actually/basically`）的总次数；
  - 有效句间停顿占比 `valid_pause_ratio`（处于 `0.45s ~ 1.8s` 的内部自然停顿总时长 ÷ 总音频时长）：
    - 若 `< 0.03`（连珠炮无呼吸留白），罚分 $P_{\text{low\_pause}} = 6$；
    - 若在 `[0.05, 0.22]` 理想区间，加分 $B_{\text{good\_pause}} = 4$。
- **声音活力确定性基准分（`rule_vocal`）**：
  $$\text{rule\_vocal} = \text{clamp}\Big(\text{round}\big(0.55 \times S_{\text{omni\_tone}} + 0.45 \times (84 - P_{\text{rate}} + B_{\text{pitch}})\big),\; 50,\; 96\Big)$$
  - $S_{\text{omni\_tone}}$：`qwen3.8-omni-flash` 基于原生音频听觉给出的 `tone_energy_score`（缺省 `78`）；
  - 净语速罚分 $P_{\text{rate}}$（净语速 = 总字词数 ÷ 有效发声分钟数）：
    - **中文**：理想区 `165 ~ 255 字/分` 罚 `0`；其余非零语速罚 `8`；无有效词罚 `15`；
    - **英文**：理想区 `115 ~ 185 WPM` 罚 `0`；宽容区 `100 ~ 225 WPM` 罚 `6`；超出罚 `10`；无有效词罚 `15`；
  - 基频起伏修正 $B_{\text{pitch}}$（基于 YIN CMNDF 基频四分位距 `f0_iqr_hz` 与前 15 秒音高比 `f0_first_15s_ratio`）：
    - `balanced`（`14Hz ≤ f0_iqr ≤ 85Hz` 且 `f0_first_15s_ratio ≤ 1.16`）→ `+6`；
    - `flat`（`f0_iqr < 14Hz`，平直念稿感）→ `-5`；
    - `high_tense`（开场音高飙升 `> 1.16×` 或 `f0_iqr > 85Hz`）→ `-3`。
- **开场预先道歉红牌初筛（`detect_pre_apology_candidates`）**：
  - 扫描开场前 `18s` 内（或前 2 句）是否命中 26 条中英文预先道歉正则（如 `不好意思/没准备好/有点紧张/随便说说/sorry/apologize/nervous/didn't prepare/winging it` 等）。

#### 2. 四维最终得分融合与硬性护栏

| 维度 | 权重与决策主体 | 降级兜底默认值 | 硬性护栏规则 |
| :--- | :--- | :-: | :--- |
| **流畅度 (`fluency`)** | `deepseek-v4.1-flash` 锚定 `rule_fluency` 输出 | `rule_fluency` | 钳位 `[30, 99]` |
| **结构分 (`structure`)** | `deepseek-v4.1-flash` 按题型框架（WSN/PSB/PPF/BLUF）评审 | `74`（降级时 `75`） | 同步产出 `bluf_first_10s`、`covered_parts`、`missing_parts` |
| **气场稳健 (`presence`)** | 双语规则初筛 + `deepseek-v4.1-flash` 语境复核 | 命中红牌 `62` / 未命中 `84` | **规则兜底强拦截**：若规则命中明显预先道歉而 LLM 漏判，强制置 `triggered = true` 并将 **`presence` 封顶 `min(presence, 68)`** |
| **声音活力 (`vocal_energy`)** | `deepseek-v4.1-flash` 融合 `rule_vocal`（55% OMNI 听觉 + 45% 本地 DSP） | `rule_vocal` | 钳位 `[30, 99]` |

> **四维均分**（用于成就判定与周复盘横向对比）：$\text{avg\_score} = \frac{\text{fluency} + \text{structure} + \text{presence} + \text{vocal\_energy}}{4}$。

---

## 3. 经验值（XP）产出与维度映射体系

用户的长期成长沉淀在 **三维表达能力雷达** 上：**临场敏捷（`xp_agility`）**、**逻辑结构（`xp_structure`）**、**控场稳健（`xp_composure`）**。

### 3.1 30 秒热身 XP 规则（`db.award_warmup_xp`）

热身完成即刻发放入门 XP，无需等待实战结束：

$$\text{warmup\_xp} = \text{clamp}\Big(\text{round}\big(\frac{\text{score}}{12}\big),\; 5,\; 10\Big)$$

| 热身科目 | 对应能力维度 | 典型 XP 区间 |
| :--- | :--- | :-: |
| **指物乱叫 (`M01`)** / **绕口令 (`M02`)** | 临场敏捷 (`xp_agility`) | `+6 ~ +8 XP`（最高 `+10`） |
| **“落地收尾”朗读 (`M24`)** | 控场稳健 (`xp_composure`) | `+6 ~ +8 XP`（最高 `+10`） |

### 3.2 90 秒即兴实战 XP 规则（`db.save_practice_session`）

实战结束后，四维评分按业务相关性映射为三维能力 XP，并叠加 **当前题型专项 `+6 XP` 奖励**：

| 能力维度 | 基础 XP 公式 | 专项题型加成（`+6 XP`） | 典型单场范围（70~95 分） |
| :--- | :--- | :--- | :-: |
| **临场敏捷 (`xp_agility`)** | $\max\big(8,\; \text{round}(\frac{\text{fluency} + \text{vocal\_energy}}{10})\big)$ | `M06`（随机词盲盒）、`M10`（突发词接入） | `14 ~ 25 XP`（最低 `8`） |
| **逻辑结构 (`xp_structure`)** | $\max\big(8,\; \text{round}(\frac{\text{structure}}{5})\big)$ | `M07`（结构框架卡快答） | `14 ~ 25 XP`（最低 `8`） |
| **控场稳健 (`xp_composure`)** | $\max\big(8,\; \text{round}(\frac{\text{presence} + \text{fluency}}{10})\big)$ | `M09`（先热爱后姓名）、`M19`（AI 打断控场） | `14 ~ 25 XP`（最低 `8`） |

### 3.3 单次完整 3 分钟闭环 XP 产出测算

| 表现档位 | 30s 热身 XP | 90s 实战三项 XP 合计 | 单次闭环总 XP | 三维平均增量（每维） |
| :--- | :-: | :-: | :-: | :-: |
| **新手起步（均分 ~65）** | `+6` | `13 + 13 + 13 + 6 = +45` | **`~51 XP`** | `~17.0 XP/维` |
| **稳步进阶（均分 ~80）** | `+7` | `16 + 16 + 16 + 6 = +54` | **`~61 XP`** | `~20.3 XP/维` |
| **高光发挥（均分 ~92）** | `+8` | `18 + 18 + 18 + 6 = +60` | **`~68 XP`** | `~22.7 XP/维` |

---

## 4. 等级系统与「即席能力值」

### 4.1 单维能力等级（`db._xp_to_level`）

三项表达能力各自采用清晰透明的 **每 `100 XP` 升 1 级** 线性成长体系：

- **离散等级**：$\text{Lv} = \max\big(1,\; \lfloor \text{xp} / 100 \rfloor + 1\big)$（初始 `0 XP` 即为 `Lv.1`）
- **级内进度**：$\text{progress} = \text{round}\big((\text{xp} \bmod 100) / 100,\; 2\big) \in [0.00, 0.99]$
- **单维连续等级**：$L_{\text{dim}} = 1.0 + \frac{\max(0, \text{xp})}{100.0}$

### 4.2 综合指标：即席能力值（`db.compute_ability_metrics`）

顶部状态栏与「我的」页核心展示的 **即席能力值（`ability_score`）** 定义为三项表达能力连续等级的算术均值，保留 **1 位小数**：

$$\text{ability\_score} = \text{round}\left(\frac{L_{\text{agility}} + L_{\text{structure}} + L_{\text{composure}}}{3},\; 1\right) = \text{round}\left(1.0 + \frac{\text{xp\_agility} + \text{xp\_structure} + \text{xp\_composure}}{300.0},\; 1\right)$$

- **整数阶位**：`ability_int = floor(ability_score + 1e-9)`（防浮点精度抖动）
- **下一奖励目标**：`next_ability_int = ability_int + 1`
- **升阶进度**：`ability_progress = round(clamp(ability_score - ability_int, 0.0, 0.99), 2)`
- **升阶激励联动（`_apply_ability_amethyst_reward`）**：
  - 数据库通过 `profiles.ability_reward_level`（初始 `1`）记录已发放过奖励的最高整数阶位；
  - 每次热身或实战累加 XP 后，若 `ability_int > ability_reward_level`，立即发放 `(ability_int - ability_reward_level) × 5` 枚紫水晶并推进 `ability_reward_level`，彻底杜绝重复发放。

### 4.3 长期成长周期测算

按每天完成 1 次 3 分钟闭环（平均总产出 `~60 XP`，即约 `+0.2` 即席能力值/天）测算：

| 目标即席能力值 | 累计所需三维总 XP | 预计坚持天数（1 场/天） | 累计触发紫水晶进阶奖励 | 对应成就树里程碑 |
| :-: | :-: | :-: | :-: | :--- |
| **`1.0`**（初始） | `0 XP` | 第 0 天 | 开局赠送 `5` 枚 | — |
| **`2.0`**（初阶跃升） | `300 XP` | **约 5 天** | `+5` 枚（累计 10 枚） | `初阶跃升`（T2） |
| **`3.0`**（稳定进阶） | `600 XP` | **约 10 天** | `+5` 枚（累计 15 枚） | 接近 `双周铁人` |
| **`5.0`**（即席宗师） | `1,200 XP` | **约 20 天** | `+10` 枚（累计 25 枚） | `即席宗师`（T4） / `开口达人` |
| **`7.0`**（月度常青） | `1,800 XP` | **约 30 天** | `+10` 枚（累计 35 枚） | `月度常青`（T4） |

---

## 5. 现状审视与后续演进建议

1. **当前阶段优势**：线性 `100 XP/级` 公式极易理解，每完成 1 场 3 分钟练习都能看到 `ability_score` 推进 `+0.2`（如 `1.0 → 1.2 → 1.4`），约 5 天就能达成首个整数阶位与 `+5` 紫水晶正反馈，非常契合 Stage 1 验证 7 日留存的目标。
2. **Stage 2+ 可选演进方向**：
   - **中后期缓坡升级曲线**：当 `ability_int ≥ 10` 后可引入轻度分段 XP 需求（如 Lv.1–5 每级 100 XP、Lv.6–10 每级 150 XP），保持长期挑战感；
   - **同日复练衰减系数**：目前靠 `5/5` 能量值自然控制刷分；若未来引入更多能量来源，可对同日第 3 场起的 XP 应用轻微衰减（如 `0.7×`）鼓励“分散到每天练”而非“单日突击刷分”；
   - **历史趋势细化**：在周复盘中增加各维度近 4 周移动均线，平滑单场题目难度波动。
