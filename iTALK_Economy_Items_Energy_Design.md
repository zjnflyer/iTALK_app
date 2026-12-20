# 即席（iTALK）道具、紫水晶与能量系统设计文档

> **文档角色**：道具与轻量游戏化经济体系单一事实源（SSOT） | **最后更新**：`2026-12-20` | **对应实现**：`db.py` / `main.py` / `app.js`  
> **关联文档**：[项目总览](./README.md) | [MVP 产品文档](./iTALK_MVP.md) | [评分与等级系统](./iTALK_Scoring_XP_Level_Design.md) | [成就树系统](./iTALK_Achievement_System_Design.md) | [界面设计规范](./design.md)

---

## 1. 经济系统设计目标与核心循环

即席（iTALK）的经济系统参照 **Duolingo 的“红心/能量 + 宝石 + 连胜冰冻”最小闭环** 设计，但刻意保持**零氪金焦虑、零复杂商城**的克制风格，只服务两个核心产品目标：

1. **仪式感与反跳过（Energy Sink）**：通过 `5/5` 每日自动充满的能量值与“点击开始即扣 5 点”的承诺机制，让用户珍惜每次 3 分钟专注开口（减少点开就退、反复刷题的习惯），同时自然兜底 AI 语音推理成本。
2. **习惯正循环与容错安全网（Amethyst → Shield / Extra Energy）**：通过认真练习提升「即席能力值」免费产出 **紫水晶**，用户可自由决定将其兑换为 **免断签盾牌**（保护连续打卡心理资产）或 **额外能量值**（想多练一轮时立即加练）。

```mermaid
flowchart TD
    Gift["开局启动礼包\n5 枚紫水晶 · 1 个盾牌 · 5/5 能量"] --> Daily["每日 24:00 自动充满\n能量恢复至 5/5"]
    Daily --> Start["点击开始 3 分钟练习\nPOST /api/practice/start\n原子扣除 5 点能量（不退还）"]
    Start --> Loop["完成 30s 热身 + 90s 实战 + 微自省"]
    Loop --> XP["获得三维 XP\n即席能力值上升（约 +0.2 / 场）"]
    XP -->|"整数部分每升 1 级\n(如 1.x → 2.0)"| Gem["自动获赠 +5 紫水晶"]
    Gem --> Shop["「我的」道具兑换\nPOST /api/shop/purchase"]
    Shop -->|"1 紫水晶 = +1 能量\n(上限 5/5)"| ExtraEnergy["补充能量值\n解锁当日加练"]
    Shop -->|"5 紫水晶 = 1 个盾牌\n(最多持有 2 个)"| Shield["免断签盾牌\n遗漏打卡日自动守护连胜"]
    ExtraEnergy --> Start
```

---

## 2. 核心资产与道具规格明细

全部核心经济常量集中定义于 `prototype-py/app/db.py`：

| 资产 / 道具 | 代码常量与字段 | 初始赠送 | 持有上限 | 获取方式（Source） | 消耗 / 作用（Sink） |
| :--- | :--- | :-: | :-: | :--- | :--- |
| **紫水晶 (`amethyst`)** | `profiles.amethysts`<br>`AMETHYST_START_GIFT = 5`<br>`AMETHYST_LEVEL_UP_REWARD = 5` | **`5` 枚** | 无上限 | ① 新用户开局默认赠送 `5` 枚；<br>② 每次「即席能力值」整数部分上升（`floor(ability_score) > ability_reward_level`）自动获赠 **`+5` 枚/级** | 唯一交换媒介：兑换能量值（`1:1`）或免断签盾牌（`5:1`） |
| **能量值 (`energy`)** | `profiles.energy`<br>`ENERGY_MAX = 5`<br>`PRACTICE_ENERGY_COST = 5`<br>`ENERGY_PRICE_PER_POINT = 1` | **`5 / 5`** | **`5` 点** | ① 每天 `24:00` 跨日自动充满至 `5/5`；<br>② 可用紫水晶 **`1:1`** 步进购买补充（不可超上限） | 每次点击开始 3 分钟练习**立即扣除 `5` 点**（不论中途退出与否均不退还）；`< 5` 点时禁止开练 |
| **免断签盾牌 (`streak_shield`)** | `profiles.streak_freeze_left`<br>`SHIELD_START_GIFT = 1`<br>`SHIELD_MAX = 2`<br>`SHIELD_PRICE = 5` | **`1` 个** | **`2` 个** | ① 新用户开局默认赠送 `1` 个；<br>② 可用 **`5` 枚紫水晶**购入 1 个（达 `2/2` 上限不可再买） | 遗漏打卡日**自动触发**消耗（每漏 1 个完整日消耗 1 个），保住当前 `current_streak` 不清零 |

---

## 3. 核心状态机与防作弊/边界规则

### 3.1 能量值：24:00 自动充满与开练原子扣减

1. **每日 24:00 自动充满（双端协同）**：
   - **后端权威结算（`db._reconcile_daily_state`）**：所有读写用户档案的接口（`/api/bootstrap`、`/api/practice/start`、`/api/shop/purchase`、热身/实战结算）进入前都会校验 `profiles.energy_reset_date != today.isoformat()`；一旦跨日即刻将 `energy` 重置为 `5` 并写回今日日期。
   - **前端零点监听（`app.js: setupMidnightEnergyWatcher`）**：每 60 秒及页面 `visibilitychange` 回到前台时比对本地日期 `state.lastKnownDate`，跨过后自动刷新 `/api/bootstrap` 并轻提示「已过 24:00，今日能量值已自动充满 5/5」。
2. **点击即扣与拦截保护（`POST /api/practice/start` → `db.consume_practice_energy`）**：
   - 用户在首页点击「开始今日 3 分钟」后，先同步调用 `/api/practice/start`；
   - 若 `energy < 5`，后端直接返回 `HTTP 409`，前端不进入热身并直接弹出简洁版**补充能量底部弹窗**；
   - 若 `energy >= 5`，原子执行 `energy = energy - 5` 后放行进入 30s 热身。无论用户是否完成整套闭环，已扣除的 5 点能量均不退还。

### 3.2 免断签盾牌：跨日自动守护算法

在 `db._reconcile_daily_state()` 中按自然日差自动结算，**无需用户手动点击开启**，且严格幂等（同一天多次刷新页面绝不重复扣盾牌）：

- 设锚点日期 $\text{anchor} = \max(\text{last\_practice\_date},\; \text{streak\_protected\_date})$，日期差 $\Delta = (\text{today} - \text{anchor}).\text{days}$。
- **情景 A（$\Delta \le 1$）**：今天已练或昨天刚练 → 连胜正常，不消耗盾牌。
- **情景 B（$\Delta \ge 2$ 且 `streak > 0`）**：实际遗漏的完整日数为 $\text{missed} = \Delta - 1$：
  - 若 `streak_freeze_left >= missed`：**守护成功！** 自动扣减 `missed` 个盾牌，更新 `streak_protected_date = yesterday`，保留原 `current_streak`（例如持有 2 个盾牌时可连续守护 2 个缺席日，第 3 天回来打卡连胜直接续接！）。
  - 若 `streak_freeze_left < missed`：**护盾耗尽且存在未受保护的缺席日** → 盾牌归 `0`、`current_streak` 归 `0`、`streak_protected_date` 置 `NULL`。
- 当用户今日完成实战并落库（`save_practice_session`）时，清空 `streak_protected_date` 并将 `last_practice_date` 推进为今日，若 `today - anchor == 1` 则 `current_streak += 1`。

### 3.3 紫水晶：防重复发放机制

- `profiles.ability_reward_level` 持久化记录最近一次已结算紫水晶的整数能力阶位（初始为 `1`）；
- `_apply_ability_amethyst_reward()` 在热身 XP、实战 XP 及测试台 `xp_delta` 变更后触发：仅当 `floor(ability_score) > ability_reward_level` 时发放 `(new_int - old_int) × 5` 枚紫水晶并同步更新 `ability_reward_level`。
- 即使同一阶位内多次练习（如 `2.0 → 2.2 → 2.4`），绝不会重复发放。

---

## 4. 经济平衡性数值测算

结合 [评分与等级系统设计文档](./iTALK_Scoring_XP_Level_Design.md) 的 XP 产出速度，当前经济循环的收支平衡如下：

| 经济指标 | 当前数值 | 产品体验含义 |
| :--- | :--- | :--- |
| **每日免费额度** | `1` 场完整 3 分钟闭环（`5` 点免费能量） | 恰好匹配“每天 3 分钟”定位，形成稳定日活节奏 |
| **首日加练能力** | 开局赠送 `5` 枚紫水晶 → 立即够补满 `5` 点能量（多练 1 场）或提前备齐第 2 个盾牌 | 消除新用户首日“想再试一次却没能量”的卡点 |
| **紫水晶自然产出周期** | 约每 **5 场完整练习**（`~300 总 XP`）即席能力值升 `1.0` → **`+5` 紫水晶** | 坚持打卡 5 天，刚好挣回 **1 个免断签盾牌** 或 **1 场加练能量** |
| **连胜容错上限** | 最多同时持有 `2` 个盾牌（开局送 `1` 个） | 允许周末/出差连续缺席 2 天不断签，又不至于因囤积过多盾牌让“连胜”失去意义 |

---

## 5. 数据表、API 契约与界面呈现

### 5.1 数据库字段与旧库迁移

位于 `profiles` 表（`db.init_db()` 对老版本 SQLite 自动执行幂等 `ALTER TABLE` 迁移，不丢失历史数据）：
- `amethysts INT DEFAULT 5`
- `energy INT DEFAULT 5`
- `energy_reset_date TEXT`
- `ability_reward_level INT DEFAULT 1`
- `streak_protected_date TEXT`
- `streak_freeze_left INT DEFAULT 1`

### 5.2 REST API 契约

| 接口 | 方法 | 请求体 / 参数 | 响应与错误码 |
| :--- | :-: | :--- | :--- |
| `/api/bootstrap` | `GET` | — | 返回 `profile`（含 `amethysts`、`energy`、`energy_max`、`streak_freeze_left`、`streak_freeze_max`、`ability_score`、`next_ability_int`、`ability_progress`）与 `shop_items` |
| `/api/practice/start` | `POST` | `{}` | 成功 `200` 扣除 `5` 点能量并返回更新后 `profile`；能量 `< 5` 返回 `409` |
| `/api/shop/purchase` | `POST` | `{"item_key": "energy" \| "streak_shield", "quantity": 1..5}` | 成功 `200` 返回 `purchased`, `cost`, 更新后 `profile` 与 `shop_items`；超上限、数量非法或紫水晶不足返回 `400` |
| `/api/test/profile-tune` | `POST` | `energy`, `amethysts`, `amethysts_delta`, `streak_freeze_left`, `xp_delta` | 测试模式专用，仅操作 `test-sandbox-user` 沙盒账号 |

### 5.3 前端界面呈现规范（对齐 `design.md`）

1. **顶部无边框状态栏**：
   - 「今日 / 周复盘」：右侧展示 **即席能力值**、**连胜火焰**、**能量值 (`X/5`)**（点击能量值直接唤起补充弹窗）；
   - 「我的」：左侧保持品牌标 + `即席`，右侧**仅展示紫水晶余额**。
2. **首页低能量态**：
   - 能量 `< 5` 时主按钮切换为 `能量不足 (X/5) · 点击补充`，点击弹出补充弹窗；**不再在按钮下方堆砌冗余的说明长文案**，保持主页极简。
3. **「我的」Tab 道具区与底部兑换弹窗**：
   - 横向滑块展示 `免断签盾牌 (xN)`、`能量值 (X/5)`、`紫水晶 (xN)`（余量为 `0` 时数值标红）；
   - 补充能量底部弹窗保持极简结构：右上角紫水晶余额 → 标题「补充能量值，随时开启 3 分钟练习」→ 卡通电池图示 → `当前能量 X / 5 · 每天 24:00 自动充满` → `紫水晶可 1:1 兑换能量值。` → 数量步进器 → 兑换按钮 → `暂不需要`。

---

## 6. 后续迭代方向（Stage 2+）

- **紫水晶额外产出渠道**：未来可考虑为高阶成就（`T3/T4`）、连续 7 天满勤宝箱或周复盘阅读完成提供小额紫水晶奖励。
- **更多功能性道具（克制扩展）**：如「额外换一换卡」（允许单日多换 1 次随机题型），仍以低频、不破坏 3 分钟核心闭环为前提。
- **服务端原子事务加固**：迁移至 Stage 2 Supabase PostgreSQL 时，将能量扣减与道具兑换改为单条带 `WHERE` 条件的原子 `UPDATE ... RETURNING`（或 RPC 存储过程），杜绝并发双击扣成负数。
